"""viewer_api.show_derived / close_derived / derived_name (spec viewer-derived-image)."""
from __future__ import annotations

import numpy as np
import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)
from test_external_image import _Spy

AFFINE = np.diag([2.0, 2.0, 2.0, 1.0])


def _arr(shape=(6, 5, 4, 3), offset=1000.0):
    return offset + np.arange(int(np.prod(shape)), dtype=np.float32).reshape(shape)


def _scan_shape(api):
    return api.layers.get_image()[0].shape


def test_show_derived_4d_replaces_image_and_keeps_dataset(env):
    api = env.viewer_api
    spy = env._view = _Spy()
    scan_before, _ = api.layers.get_image()
    sid = env.state.dataset.selected_scan_id
    api.show_derived(_arr((6, 5, 4, 2)), AFFINE, name="ALFF", tr=2.0)
    assert api.derived_name == "ALFF"
    assert "ALFF (derived)" in spy.status
    assert spy.ranges[-1]["frames"] == 2
    got, _ = api.layers.get_image()
    assert got.shape == (6, 5, 4, 2) and got.min() >= 1000
    assert api.repetition_time == 2.0
    assert env.state.dataset.selected_scan_id == sid and env.state.dataset.path is not None
    api.close_derived()
    assert api.derived_name is None
    again, _ = api.layers.get_image()
    assert np.array_equal(again, scan_before)


def test_show_derived_3d_and_replace(env):
    api = env.viewer_api
    api.show_derived(_arr((6, 5, 4, 1))[..., 0], AFFINE, name="a")
    assert api.layers.get_image()[0].shape == (6, 5, 4)
    api.show_derived(_arr((3, 3, 3)), AFFINE, name="b")
    assert api.derived_name == "b"
    assert api.layers.get_image()[0].shape == (3, 3, 3)
    api.close_derived()
    assert api.layers.get_image()[0].shape != (3, 3, 3)
    api.close_derived()  # no-op


def test_get_series_stays_the_scan_while_derived(env):
    api = env.viewer_api
    base, _ = api.get_series()
    api.show_derived(_arr(offset=1e6), AFFINE, name="d")
    series, _ = api.get_series()
    assert np.array_equal(series, base)
    assert series.max() < 1e6


def test_derived_events(env):
    api = env.viewer_api
    seen = []
    for n in ("derived_shown", "derived_closed"):
        api.events.subscribe(n, lambda _n=n, **kw: seen.append((_n, kw)))
    api.show_derived(_arr(), AFFINE, name="x")
    api.close_derived()
    assert seen == [("derived_shown", {"name": "x"}), ("derived_closed", {"name": "x"})]


def test_scan_change_closes_derived(env):
    api = env.viewer_api
    seen = []
    api.events.subscribe("derived_closed", lambda **kw: seen.append(kw))
    api.show_derived(_arr(), AFFINE, name="x")
    env.action_select_reco(1)
    assert api.derived_name is None
    assert seen == [{"name": "x"}]


def test_roi_timecourse_uses_derived(env, monkeypatch):
    monkeypatch.setattr(env, "_ensure_roi_window", lambda roi: None)
    api = env.viewer_api
    data = _arr((6, 5, 4, 3))
    api.show_derived(data, AFFINE, name="x")
    env.set_roi("rect", (0, 6, 0, 5), axis=2)
    tc = env.roi_timecourse()
    assert tc is not None and len(tc["values"]) == 3
    assert min(tc["values"]) >= 1000


def test_bad_input_raises(env):
    api = env.viewer_api
    with pytest.raises(ValueError, match="name"):
        api.show_derived(_arr(), AFFINE, name=" ")
    with pytest.raises(ValueError, match="dimensions"):
        api.show_derived(np.zeros((3, 3)), AFFINE, name="x")
    with pytest.raises(ValueError, match="affine"):
        api.show_derived(_arr(), np.eye(3), name="x")
    with pytest.raises(ValueError, match="tr"):
        api.show_derived(_arr(), AFFINE, name="x", tr=-1)
    assert api.derived_name is None


def test_show_derived_without_image_raises(env):
    api = env.viewer_api
    env.action_close_dataset()
    with pytest.raises(ValueError, match="no shown image|got no shown image"):
        api.show_derived(_arr(), AFFINE, name="x")


def test_derived_on_external_image(env):
    api = env.viewer_api
    ext = _arr((4, 4, 4, 2), offset=0.0)
    api.open_external(ext, AFFINE, name="e")
    api.show_derived(_arr((4, 4, 4, 3)), AFFINE, name="d")
    assert api.external_mode is True and api.derived_name == "d"
    assert np.array_equal(api.get_series()[0], ext)
    api.close_derived()
    assert np.array_equal(api.layers.get_image()[0], ext)
