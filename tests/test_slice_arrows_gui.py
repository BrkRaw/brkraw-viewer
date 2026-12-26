"""Both arrows of the Y, Z and X slice sliders always show (notes/G-beta/viewer-b3-arrows.md, A1 to A3).

Real ``MainWindow`` on a 4D phantom; runs only with a display and BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

import pytest

from brkraw_viewer.ui.tabs.viewer.viewport_layout import visible_axes
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

SIZES = ("1400x900", "1180x800", "1920x1080")


def _settle(gui, n=8):
    for _ in range(n):
        gui.root.update_idletasks()
        gui.root.update()


def _right(w) -> int:
    return w.winfo_rootx() + w.winfo_width()


def _setup(gui, size, layout):
    gui.root.update()
    top = gui.win.winfo_toplevel()
    right = gui.win.tabs.get_tab("Viewer")._tab_instance.right
    top.geometry(f"{size}+0+0")
    _settle(gui)
    right.viewport_layout().set_layout(layout)
    _settle(gui)
    return right


def _parts(right, axis):
    scale = {"x": right._x_scale, "y": right._y_scale, "z": right._z_scale}[axis]
    for sc, _var, left, rgt in right._arrows:
        if sc is scale:
            return right._axis_boxes[axis], left, scale, rgt
    raise AssertionError(f"no arrows for {axis}")


def _entry_of(box):
    row = box.winfo_children()[0]
    for w in row.winfo_children():
        if w.winfo_class() == "TEntry":
            return w
    raise AssertionError("no entry")


def _check_axis(right, axis):
    box, left, scale, rgt = _parts(right, axis)
    entry = _entry_of(box)
    for w in (left, rgt, scale, entry):
        assert w.winfo_ismapped(), (axis, w)
    for b in (left, rgt):
        assert b.winfo_width() >= b.winfo_reqwidth(), (axis, b.winfo_width(), b.winfo_reqwidth())
    xs = [w.winfo_rootx() for w in (entry, left, scale, rgt)]
    assert xs == sorted(xs) and len(set(xs)) == 4, (axis, xs)
    assert _right(rgt) <= _right(box), (axis, _right(rgt), _right(box))
    return scale.winfo_width()


@pytest.mark.parametrize("layout", ["1x3", "2x2"])
def test_both_arrows_show_in_every_window(gui, layout):
    widths = {}
    for size in SIZES:
        right = _setup(gui, size, layout)
        axes = visible_axes(layout)
        assert axes
        sw = {a: _check_axis(right, a) for a in axes}
        box = right._axis_boxes["x"]
        icons = right.viewport_layout().toggles
        # left of the layout icons, or (a narrow bar) on the line below them
        below = box.winfo_rooty() >= icons.winfo_rooty() + icons.winfo_height()
        assert below or _right(box) <= icons.winfo_rootx(), (size, _right(box), icons.winfo_rootx())
        if size != "1180x800":
            assert all(w >= 40 for w in sw.values()), (size, sw)
        widths[size] = min(sw.values())
    assert widths["1920x1080"] > widths["1180x800"], widths


def test_single_layout_shown_axis_passes_the_check(gui):
    right = _setup(gui, "1400x900", "single")
    shown = visible_axes("single", right.viewport_layout().single)
    assert shown
    for axis in shown:
        assert _check_axis(right, axis) >= 40
