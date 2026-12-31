"""Study scan flips keep the two images registered at the same raw underlay voxel."""
from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.core.composite import window_to_index
from test_roi_timecourse import PHANTOM, _Scan, env  # noqa: F401
from test_underlay import _affine, uenv  # noqa: F401


@pytest.fixture
def offset(uenv, monkeypatch):
    # A world-axis mirror moves the origin as well as reversing the samples.
    origin = _affine(1.0, (13.0, -21.0, 7.0))

    def affine(scan, *, flip_x, flip_y, flip_z, **kwargs):
        return np.diag([-1.0 if f else 1.0 for f in (flip_x, flip_y, flip_z)] + [1.0]) @ origin

    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", affine)
    monkeypatch.setattr(uenv.dataset, "get_scan", lambda sid: _Scan())
    convert_worker._meta_cache.clear()
    uenv.on_viewer_space_change("subject_ras")
    uenv.set_viewer_window((0.0, 320.0))
    return uenv


def _aligned(ctrl, axis=None):
    data = PHANTOM[..., 0]
    cursor = [1, 2, 0]
    value = data[tuple(cursor)]
    if axis is not None:
        k = "xyz".index(axis)
        cursor[k] = data.shape[k] - 1 - cursor[k]
        data = np.flip(data, axis=k)
    under, affine = ctrl.underlay_data()
    np.testing.assert_array_equal(under, data)
    np.testing.assert_array_equal(affine, ctrl._display_grid().affine)
    assert ctrl._ul_cursor_key == (1, 2, 0)
    assert ctrl._ul_cursor == tuple(cursor) == ctrl.viewer_mosaic_scan()[1]
    values = ctrl._layer_values()
    assert float(values["base"]) == float(values[UNDERLAY_ROW_ID]) == value
    assert f"{value:.3f}" in ctrl._view.value
    for i, plane in enumerate(("zy", "xz", "xy")):
        expected = np.take(data, cursor[i], axis=i)
        if i != 0:
            expected = expected.T
        tile, = ctrl.viewer_mosaic_tiles("xyz"[i], [cursor[i]])
        for base, layers in ((ctrl._view.views[plane], ctrl._view.kw["layers"][plane]),
                             (tile["base"], tile["layers"])):
            np.testing.assert_array_equal(base, expected)
            rgb, alpha = layers[0]
            assert np.all(alpha > 0)
            np.testing.assert_array_equal(rgb[..., 0], window_to_index(expected, 0.0, 320.0))


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_flip_loaded_scan_and_replace_while_flipped(offset, axis):
    ctrl = offset
    ctrl.set_underlay(2)
    ctrl.on_viewer_jump(1, 2, 0)
    _aligned(ctrl)
    ctrl.on_viewer_flip_change(axis, True)
    _aligned(ctrl, axis)
    ctrl.set_underlay(1)
    _aligned(ctrl, axis)
    ctrl.on_viewer_flip_change(axis, False)
    _aligned(ctrl)


def test_flip_supersedes_pending_underlay_request(offset, monkeypatch):
    ctrl = offset
    ctrl.on_viewer_jump(1, 2, 3)
    replies = []
    with monkeypatch.context() as patch:
        patch.setattr(ctrl, "_on_underlay_result", replies.append)
        ctrl.set_underlay(2)
        ctrl.on_viewer_flip_change("z", True)
    old, current = replies
    ctrl._on_underlay_result(old)
    assert ctrl.underlay_data() is None
    ctrl._on_underlay_result(current)
    _aligned(ctrl, "z")
