"""Fit preview on cached mosaic tiles in a real Tk window."""

import numpy as np
import pytest

from brkraw_viewer.core import fit
from test_fit_button import _ready, fit_settings  # noqa: F401
from test_mosaic import _setup
from test_mosaic_underlay_gui import _check_fresh, _every, _fine, _pictures, _scan, _settle, _show
from test_paint_tool_gui import _new_layer, gui  # noqa: F401


@pytest.mark.parametrize("underlay", [False, True])
def test_mosaic_follows_fit_preview_at_fixed_zoom(gui, monkeypatch, underlay):  # noqa: F811
    _show(gui, _scan())
    _setup(gui)
    _every(gui, 4)
    lid, data = _new_layer(gui)
    data[4:8, 6:12, :] = 1
    gui.ctrl.layers_api.set_overlay(lid)
    if underlay:
        _fine(gui)

    def expand(mask, *args, distance, **kwargs):
        result = mask.copy()
        result[8:8 + int(distance), 6:12, :] = True
        return result

    def pictures():
        _settle(gui)
        _check_fresh(gui)
        return _pictures(gui)

    monkeypatch.setattr(fit, "fit_mask", expand)
    box = gui.box.segment.fit
    box.distance_var.set("2")
    before = pictures()
    box.preview.invoke()
    _ready(gui)
    first = pictures()
    box.distance_var.set("6")
    _ready(gui)
    second = pictures()
    box.preview.invoke()
    after = pictures()
    assert len(before) == len(first) == len(second) == len(after) > 1
    for original, near, far, cleared in zip(before, first, second, after):
        assert np.any(near != original)
        assert np.any(far != near)
        np.testing.assert_array_equal(cleared, original)
