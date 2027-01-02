"""Tests for per-label timecourse means."""

import numpy as np
import pytest

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.core import labelstats
from brkraw_viewer.core.labelstats import label_timecourse
from brkraw_viewer.utils.orientation import reorient_to_ras
from test_label_index_table import _Win
from test_preview_fullload import SCALED, penv  # noqa: F401  (fixture: a scan with a Full load)


def _ref(data, labels, value):
    d = data if data.ndim == 4 else data[..., None]
    return np.nanmean(d[labels == value], axis=0)


def test_label_zero_skipped_and_absent_not_reported():
    labels = np.zeros((2, 2, 2), dtype=np.int32)
    labels[0, 0, 0] = 1
    labels[1, 1, 1] = 3
    out = label_timecourse(np.ones((2, 2, 2)), labels)
    assert list(out) == [1, 3]
    assert 0 not in out and 2 not in out
    assert all(type(k) is int for k in out)


def test_all_background_gives_empty_dict():
    assert label_timecourse(np.ones((2, 2, 2)), np.zeros((2, 2, 2), dtype=int)) == {}


def test_3d_gives_length_one():
    rng = np.random.default_rng(0)
    data = rng.random((4, 4, 4))
    labels = rng.integers(0, 3, size=(4, 4, 4))
    out = label_timecourse(data, labels)
    assert out
    for k, v in out.items():
        assert v.shape == (1,)
        assert abs(v[0] - data[labels == k].mean()) < 1e-12


def test_4d_matches_mask_mean():
    rng = np.random.default_rng(1)
    data = rng.random((5, 4, 3, 7))
    labels = rng.integers(0, 4, size=(5, 4, 3))
    out = label_timecourse(data, labels)
    assert list(out) == [1, 2, 3]
    for k in (1, 2, 3):
        assert out[k].shape == (7,)
        assert np.max(np.abs(out[k] - _ref(data, labels, k))) < 1e-12


def test_nan_ignored_and_all_nan_frame_is_nan():
    data = np.ones((2, 2, 1, 3))
    labels = np.ones((2, 2, 1), dtype=int)
    data[..., 0] = 2.0
    data[0, 0, 0, 0] = np.nan
    data[..., 1] = np.nan
    out = label_timecourse(data, labels)[1]
    assert out[0] == 2.0
    assert np.isnan(out[1])
    assert out[2] == 1.0


def test_sparse_large_label_values():
    rng = np.random.default_rng(2)
    data = rng.random((3, 3, 3, 4))
    labels = np.zeros((3, 3, 3), dtype=np.int64)
    labels[:2] = 7
    labels[2, :2] = 60000
    out = label_timecourse(data, labels)
    assert list(out) == [7, 60000]
    for k in out:
        assert np.max(np.abs(out[k] - _ref(data, labels, k))) < 1e-12


def test_error_messages():
    data = np.ones((2, 2, 2))
    with pytest.raises(ValueError, match=r"labels\.dtype: got float64, expected"):
        label_timecourse(data, np.ones((2, 2, 2)))
    neg = np.zeros((2, 2, 2), dtype=int)
    neg[0, 0, 0] = -1
    with pytest.raises(ValueError, match=r"labels: got minimum -1, expected"):
        label_timecourse(data, neg)
    with pytest.raises(ValueError, match=r"labels\.shape: got \(2, 2, 3\), expected \(2, 2, 2\)"):
        label_timecourse(data, np.zeros((2, 2, 3), dtype=int))
    with pytest.raises(ValueError, match=r"data\.ndim: got 2, expected 3 or 4"):
        label_timecourse(np.ones((2, 2)), np.zeros((2, 2), dtype=int))
    with pytest.raises(ValueError, match=r"data\.ndim: got 5, expected 3 or 4"):
        label_timecourse(np.ones((2, 2, 2, 2, 2)), np.zeros((2, 2, 2), dtype=int))


def test_large_4d_case():
    rng = np.random.default_rng(3)
    data = rng.random((64, 64, 32, 200), dtype=np.float32)
    labels = rng.integers(0, 20, size=(64, 64, 32))
    out = label_timecourse(data, labels)
    assert len(out) == 19
    assert out[5].shape == (200,)
    ref = data[labels == 5].astype(np.float64).mean(axis=0)
    assert np.max(np.abs(out[5] - ref)) < 1e-9


def test_label_series_mean_sd_n_match_numpy_and_ignore_nan():
    from brkraw_viewer.core.labelstats import label_series

    rng = np.random.default_rng(1)
    data = rng.random((3, 3, 2, 4))
    data[0, 0, 0, 1] = np.nan
    labels = np.zeros((3, 3, 2), dtype=np.int32)
    labels[0, 0, 0] = 1
    labels[1, 1, :] = 1
    labels[2, 2, 1] = 5  # a single voxel: SD 0
    out = label_series(data, labels)
    assert list(out) == [1, 5]
    sel = data[labels == 1]
    np.testing.assert_allclose(out[1]["mean"], np.nanmean(sel, axis=0))
    np.testing.assert_allclose(out[1]["sd"], np.nanstd(sel, axis=0, ddof=1))
    assert out[1]["n"].tolist() == [3, 2, 3, 3] and out[1]["n_voxels"].tolist() == [3]
    assert out[5]["sd"].tolist() == [0.0] * 4 and out[5]["n_voxels"].tolist() == [1]


def test_label_series_3d_and_csv_text():
    from brkraw_viewer.core.labelstats import label_series, labels_csv_text

    data = np.arange(8, dtype=float).reshape(2, 2, 2)
    labels = np.zeros((2, 2, 2), dtype=np.uint8)
    labels[0, 0, :] = 2
    s = label_series(data, labels)
    assert s[2]["mean"].shape == (1,) and s[2]["n"].tolist() == [2]
    text = labels_csv_text(layer="L", scan=3, reco=1, values=[2], series=s)
    lines = text.splitlines()
    assert lines[0] == "# label layer: L" and "# label 2: n voxels 2" in lines
    assert lines[-2] == "frame,mean_2,sd_2,sem_2,n_2" and lines[-1].startswith("0,0.5,")


def test_api_and_labels_csv_agree_over_every_frame_of_a_full_load(penv, monkeypatch):
    assert penv.start_full_load()
    grid = penv._display_grid()
    shifted = grid.affine.copy()
    shifted[0, 3] += 1
    monkeypatch.setattr(penv, "_refresh_underlay", lambda: None)  # no underlay scan to read
    penv._ul_choice = (2, 1)
    penv._ul_visible = True
    penv._install_underlay(np.ones(grid.shape, np.float32), shifted)
    penv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = penv.on_viewer_paint_new_layer()
    data = penv._layer_data[lid]
    assert penv.on_viewer_label_add() == 1
    data[1:4, 1:4, 1:3] = 1
    penv._paint_refresh(lid)
    penv._label_win = _Win()
    penv._label_win.shown = True
    penv._update_label_plot()
    ras, _ = reorient_to_ras(SCALED, np.eye(4))
    on_scan = penv._labels_on_scan(penv._layers.get(lid), data)
    truth = ras[on_scan == 1].astype(np.float64).mean(axis=0)
    assert len(set(np.round(truth, 6))) == ras.shape[3]  # the frame means differ
    for frame in (0, 3):
        penv.on_viewer_frame_change(frame)
        api = penv.viewer_api.rois.label_timecourse(lid)[1]
        rows = [line.split(",") for line in penv.labels_csv().splitlines() if not line.startswith("#")]
        assert api == pytest.approx(truth)
        assert [float(r[1]) for r in rows[1:]] == pytest.approx(api)
    # the API reads the full series a few frames at a time, as the Labels tab does
    seen = []
    real_series, real_chunked = labelstats.label_series, labelstats.label_series_chunked
    voxels = int(np.prod(ras.shape[:3]))

    def spy(series, labels):
        seen.append(series.shape[3])
        return real_series(series, labels)

    monkeypatch.setattr(labelstats, "label_series", spy)
    monkeypatch.setattr(labelstats, "label_series_chunked",
                        lambda d, l: real_chunked(d, l, chunk_bytes=8 * voxels * 2))
    assert penv.viewer_api.rois.label_timecourse(lid)[1] == pytest.approx(truth)
    assert seen and max(seen) <= 2 and sum(seen) == ras.shape[3]
