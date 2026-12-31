"""``viewer_api.get_series()`` and ``viewer_api.repetition_time`` (spec viewer-series-api).

The controller and the worker run in one process on the 4D stub scan of test_hook_frames
(8 frames of 64x64x32); no Tk window.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from brkraw import api as brkapi

from test_hook_frames import env, FULL, N, SHAPE, _hook_on, _loads  # noqa: F401  (fixture: controller + worker)
from test_volume_tr import _scan
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest
from brkraw_viewer.utils.orientation import reorient_to_ras

_RESOLVE = brkapi.shape_resolver.resolve  # kept: tests below replace it in the viewer


def _stack_of_shown_frames(ctrl):
    frames = []
    for i in range(N):
        ctrl.on_viewer_frame_change(i)
        frames.append(np.array(ctrl._viewer_volume)[..., 0])
    return np.stack(frames, axis=-1)


def test_series_equals_the_frames_shown_one_by_one(env):
    env._request_viewer_volume()
    shown = _stack_of_shown_frames(env)
    got, affine = env.viewer_api.get_series()
    assert got.shape == shown.shape == (SHAPE[0], SHAPE[1], SHAPE[2], N)
    assert got.dtype.kind == "f"
    assert np.array_equal(got, shown)
    expected, _ = reorient_to_ras(FULL, np.eye(4))
    assert np.array_equal(got, expected)
    assert np.allclose(affine, env._display_grid().affine)
    assert affine.shape == (4, 4)


def test_series_asks_the_worker_for_every_frame_and_keeps_nothing(env):
    env._request_viewer_volume()
    shown_before = env._viewer_volume
    n_before = len(_loads(env))
    env.viewer_api.get_series()
    req = _loads(env)[-1]
    assert len(_loads(env)) == n_before + 1
    assert (req.frame_start, req.frame_count) == (None, None)
    assert req.job_id.startswith("viewer-series-")
    assert env._viewer_volume is shown_before  # the shown volume was not replaced
    assert env._series_jobs == {}  # nothing kept by the viewer
    assert "Loading series..." in env._view.status


def test_series_with_a_hook_on_uses_the_hook_state(env):
    _hook_on(env)
    env._request_viewer_volume()
    got, _ = env.viewer_api.get_series()
    req = _loads(env)[-1]
    assert req.hook_name == "sordino" and (req.frame_start, req.frame_count) == (None, None)
    assert got.shape[3] == N


def test_series_of_a_3d_scan_has_one_frame(env, monkeypatch):
    env.scan.data = FULL[..., 0].copy()
    got, _ = env.viewer_api.get_series()
    assert got.ndim == 4 and got.shape[3] == 1


def test_series_without_a_scan_raises(env):
    env.state.dataset.selected_scan_id = None
    with pytest.raises(ValueError, match="no shown scan"):
        env.viewer_api.get_series()


def test_series_timeout(env):
    env._worker = SimpleNamespace(submit=lambda req: None, log_queue=None, check_results=lambda: None)
    with pytest.raises(TimeoutError):
        env.viewer_api.get_series(timeout=0.05)


def test_series_load_error_raises(env):

    def boom(*a, **k):
        raise RuntimeError("disk gone")

    env.scan.get_dataobj = boom
    with pytest.raises(ValueError, match="series: load failed"):
        env.viewer_api.get_series()


def test_repetition_time_from_visu_pars(env):
    env.scan.avail[1].file_visu_pars = {"VisuAcqRepetitionTime": [1500.0]}
    env.dataset.get_scan = lambda sid: env.scan
    assert env.viewer_api.repetition_time == pytest.approx(1.5)
    env.scan.avail[1].file_visu_pars = {}
    assert env.viewer_api.repetition_time is None
    env.state.dataset.selected_scan_id = None
    assert env.viewer_api.repetition_time is None


def test_external_series_returns_the_held_array_and_tr(env):
    api = env.viewer_api
    data = np.arange(6 * 5 * 4 * 3, dtype=np.float32).reshape(6, 5, 4, 3)
    api.open_external(data, np.diag([2.0, 2.0, 2.0, 1.0]), name="x.nii.gz", tr=2.5)
    got, affine = api.get_series()
    shown, shown_affine = api.layers.get_image()
    assert np.array_equal(got, data) and np.array_equal(got, shown)
    assert np.allclose(affine, shown_affine)
    assert api.repetition_time == 2.5
    got[:] = -1  # the caller owns it
    assert np.array_equal(api.layers.get_image()[0], data)
    api.open_external(data[..., 0], np.eye(4), name="y")
    assert api.get_series()[0].shape == (6, 5, 4, 1)
    assert api.repetition_time is None


def _cycle_info(num, step):
    """What brkraw's real resolver returns for ``num`` cycles of ``step`` ms."""
    return _RESOLVE(_scan({}, scan_time=num * step, cycles=num), reco_id=1)


def test_volume_tr_from_scan_time_over_cycles(env, monkeypatch):
    from brkraw_viewer.app.controller import viewer as viewer_mod

    env.scan.avail[1].file_visu_pars = {"VisuAcqRepetitionTime": [10.0]}
    env.dataset.get_scan = lambda sid: env.scan
    monkeypatch.setattr(viewer_mod.brkapi.shape_resolver, "resolve", lambda scan, reco_id: _cycle_info(8, 2000.0))
    env._volume_tr_cache = {}
    assert env.viewer_api.repetition_time == pytest.approx(2.0)
    assert env.viewer_api.repetition_time_source() == "scan time / cycles"


def test_volume_tr_one_cycle_uses_visu_acq_repetition_time(env, monkeypatch):
    from brkraw_viewer.app.controller import viewer as viewer_mod

    env.scan.avail[1].file_visu_pars = {"VisuAcqRepetitionTime": [1500.0]}
    env.dataset.get_scan = lambda sid: env.scan
    monkeypatch.setattr(viewer_mod.brkapi.shape_resolver, "resolve", lambda scan, reco_id: _cycle_info(1, 1500.0))
    env._volume_tr_cache = {}
    assert env.viewer_api.repetition_time == pytest.approx(1.5)
    assert env.viewer_api.repetition_time_source() == "VisuAcqRepetitionTime"


def test_volume_tr_external_source(env):
    api = env.viewer_api
    api.open_external(np.zeros((4, 4, 4, 2), dtype=np.float32), np.eye(4), name="x", tr=2.5)
    assert api.repetition_time == 2.5
    assert api.repetition_time_source() == "external"


def test_volume_tr_cache_is_dropped_when_the_dataset_closes(env, monkeypatch):
    from brkraw_viewer.app.controller import viewer as viewer_mod

    env.scan.avail[1].file_visu_pars = {"VisuAcqRepetitionTime": [10.0]}
    env.dataset.get_scan = lambda sid: env.scan
    steps = {"v": (8, 2000.0)}
    monkeypatch.setattr(viewer_mod.brkapi.shape_resolver, "resolve",
                        lambda scan, reco_id: _cycle_info(*steps["v"]))
    env._volume_tr_cache = {}
    assert env.viewer_api.repetition_time == pytest.approx(2.0)
    # dataset B: same scan id and reco id, different cycle timing
    steps["v"] = (8, 4000.0)
    assert env.viewer_api.repetition_time == pytest.approx(2.0)  # cached within one dataset
    env.state.dataset.selected_scan_id = 1
    env.state.dataset.selected_reco_id = 1
    env.dataset.close_dataset = lambda: None
    env.action_close_dataset()
    assert env._volume_tr_cache == {}
    env.state.dataset.selected_scan_id = 1
    env.state.dataset.selected_reco_id = 1
    assert env.viewer_api.repetition_time == pytest.approx(4.0)


def test_status_panel_tr_uses_controller_repetition_time(env, monkeypatch):
    from brkraw_viewer.app.controller import viewer as viewer_mod

    env.scan.avail[1].file_visu_pars = {"VisuAcqRepetitionTime": [10.0]}
    env.dataset.get_scan = lambda sid: env.scan
    monkeypatch.setattr(viewer_mod.brkapi.shape_resolver, "resolve", lambda scan, reco_id: _cycle_info(8, 2000.0))
    env._volume_tr_cache = {}
    assert env._tr_status() == ("2000 ms", "scan time / cycles")
