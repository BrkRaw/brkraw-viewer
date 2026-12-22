"""The 3D opacity curve must not widen the side panel (no horizontal scroll bar when the window has room)."""

from __future__ import annotations

import types

from test_control_box_layout_gui import _add_image, _panel, _select, _settle
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _set_mode(gui, lid, mode):
    gui.ctrl.on_viewer_layer_3d(lid, mode=mode)
    _settle(gui, 10)


def _check_fits(gui, panel, curve=None):
    assert not panel._hscroll.winfo_ismapped()
    assert panel._inner.winfo_reqwidth() <= panel._canvas.winfo_width()
    if curve is not None:
        assert curve.winfo_ismapped()
        assert curve.winfo_width() >= 150
        assert curve.winfo_rootx() >= panel._canvas.winfo_rootx()
        assert curve.winfo_rootx() + curve.winfo_width() <= panel._canvas.winfo_rootx() + panel._canvas.winfo_width()


def test_curve_requests_a_small_width(gui):
    from brkraw_viewer.ui.components.opacity_curve import OpacityCurve

    assert OpacityCurve(gui.root).winfo_reqwidth() < 20
    assert OpacityCurve(gui.root, width=200).winfo_reqwidth() >= 200


def test_composite_curve_does_not_widen_the_panel(gui):
    gui.root.winfo_toplevel().geometry("1400x900+0+0")
    panel = _panel(gui)
    _settle(gui)
    lid = _add_image(gui, "img")
    _select(gui, lid)
    panel.reset_panel_width()
    _settle(gui, 10)
    box = gui.layers
    _set_mode(gui, lid, "Composite")
    assert box.curve_frame.winfo_manager() == "grid"
    _check_fits(gui, panel, box.curve)
    _set_mode(gui, lid, "MIP")
    _check_fits(gui, panel)
    _set_mode(gui, lid, "Off")
    _check_fits(gui, panel)


def test_curve_point_can_still_be_dragged(gui):
    lid = _add_image(gui, "img")
    _select(gui, lid)
    _set_mode(gui, lid, "Composite")
    curve = gui.layers.curve
    _settle(gui, 6)
    assert curve.winfo_width() > 20
    x, a = curve.points[-1]
    px, py = curve.to_xy(x, a)
    curve._press(types.SimpleNamespace(x=int(px), y=int(py)))
    assert curve._drag is not None
    nx, ny = curve.to_xy(x, 0.5)
    curve._motion(types.SimpleNamespace(x=int(nx), y=int(ny)))
    curve._release()
    assert abs(curve.points[-1][1] - 0.5) < 0.05
