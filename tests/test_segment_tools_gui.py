"""Segment tool section A: tool buttons (brush, eraser, fill), brush settings and flood fill.

Core tests of LabelEditor.fill run headless; the GUI tests reuse the window fixture of
tests/test_paint_tool_gui.py (xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.core.painter import LabelEditor
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)

PAINT_TOOLS = ("brush", "eraser", "fill")
SHAPE_Z = 6  # z slices of the phantom of test_paint_tool_gui


# ---- core: flood fill ----


def _ring_volume():
    data = np.zeros((12, 12, 3), dtype=np.uint8)
    data[3:9, 3, 1] = 1  # a closed square ring in slice 1
    data[3:9, 8, 1] = 1
    data[3, 3:9, 1] = 1
    data[8, 3:9, 1] = 1
    return data


def test_fill_inside_a_ring_stays_inside():
    data = _ring_volume()
    ed = LabelEditor(data)
    ed.label = 2
    n = ed.fill(2, 1, 5, 5)  # axis 2: slice 1, row/col over the first two axes
    assert n == 4 * 4
    assert (data[4:8, 4:8, 1] == 2).all() and (data == 2).sum() == 16
    assert (data[:, :, 0] == 0).all() and (data[:, :, 2] == 0).all()  # only the current slice


def test_fill_outside_a_ring_takes_the_rest_of_the_slice():
    data = _ring_volume()
    ed = LabelEditor(data)
    ed.label = 3
    n = ed.fill(2, 1, 0, 0)
    assert n == 12 * 12 - 6 * 6  # the slice without the ring and its inside
    assert (data[4:8, 4:8, 1] == 0).all() and data[0, 0, 1] == 3 and data[3, 3, 1] == 1


def test_fill_is_four_connected():
    data = np.zeros((5, 5, 1), dtype=np.uint8)
    data[1, 2, 0] = data[2, 1, 0] = data[2, 3, 0] = data[3, 2, 0] = 1  # a diamond: the centre is diagonal-only
    ed = LabelEditor(data)
    ed.label = 2
    assert ed.fill(2, 0, 2, 2) == 1  # the centre voxel alone: no leak through the diagonal gaps
    assert data[2, 2, 0] == 2 and (data == 2).sum() == 1


def test_fill_undo_is_one_step_and_same_value_is_a_noop():
    data = _ring_volume()
    before = data.copy()
    ed = LabelEditor(data)
    ed.label = 2
    assert ed.fill(2, 1, 5, 5) == 16
    assert ed.can_undo() and ed.undo()
    np.testing.assert_array_equal(data, before)
    assert not ed.can_undo()
    ed.label = 1
    assert ed.fill(2, 1, 3, 3) == 0  # the seed already holds the label
    assert not ed.can_undo()
    assert ed.fill(2, 1, 99, 0) == 0 and ed.fill(2, 7, 0, 0) == 0  # outside the slice / volume


def test_fill_erase_mode_writes_zero_and_other_axes_work():
    data = np.ones((6, 7, 8), dtype=np.uint8)
    ed = LabelEditor(data)
    ed.mode = "erase"
    assert ed.fill(0, 2, 3, 4) == 7 * 8  # axis 0: rows over axis 1, cols over axis 2
    assert (data[2] == 0).all() and (data == 0).sum() == 7 * 8
    ed.mode = "paint"
    ed.label = 5
    assert ed.fill(1, 3, 0, 0) == 2 * 8  # the erased row 2 of the slice splits it: only rows 0..1 connect
    assert (data[0:2, 3, :] == 5).all() and (data[3:, 3, :] == 1).all() and (data[2, 3, :] == 0).all()


def test_set_shape_validates():
    ed = LabelEditor(np.zeros((4, 4, 4), dtype=np.uint8))
    ed.set_shape("square")
    assert ed.shape == "square"
    with pytest.raises(ValueError, match="shape: got 'star'"):
        ed.set_shape("star")


# ---- GUI ----


def _pressed(box):
    return [t for t, b in box.all_tool_buttons.items() if b.instate(["selected"])]


def test_paint_check_is_gone_and_undo_shares_the_tool_row(gui):
    box = gui.box
    seg = box.segment
    assert not hasattr(seg, "paint_check") and not hasattr(seg, "paint_var")
    gui.root.update()
    row = seg.paint._undo_btn.master
    assert all(seg.tool_buttons[t].master is row for t in PAINT_TOOLS)
    xs = [seg.tool_buttons[t].winfo_x() for t in PAINT_TOOLS]
    assert xs == sorted(xs) and xs[-1] < seg.paint._undo_btn.winfo_x()
    assert {int(seg.tool_buttons[t].grid_info()["row"]) for t in PAINT_TOOLS} == {0}
    assert box.all_tool_buttons["brush"] is seg.tool_buttons["brush"]
    assert box.tool_var is seg.tool_var  # one shared group


def test_exactly_one_of_six_tools_is_pressed_and_esc_returns_to_crosshair(gui):
    box = gui.box
    _new_layer(gui)
    order = ["crosshair", "square", "circle", "brush", "eraser", "fill", "circle", "fill"]
    for tool in order:
        box.all_tool_buttons[tool].invoke()
        gui.root.update()
        assert _pressed(box) == [tool]
    assert box.mode == "drawing" and gui.paint.tool == "fill"
    gui.key("<Escape>")
    assert _pressed(box) == ["crosshair"] and box.mode == "crosshair" and not gui.paint.active
    box.all_tool_buttons["eraser"].invoke()
    gui.root.update()
    gui.key("<Escape>")
    assert _pressed(box) == ["crosshair"]


@pytest.mark.parametrize("tool", ["brush", "fill"])
def test_pressing_a_paint_tool_without_a_label_layer_creates_one_with_index_1(gui, tool):
    ctrl = gui.ctrl
    assert not ctrl.viewer_paint_state()["enabled"] and ctrl._selected_layer_id is None
    before = len(ctrl._layers.ids())
    gui.box.all_tool_buttons[tool].invoke()
    gui.root.update()
    lid = ctrl._selected_layer_id
    assert lid is not None and len(ctrl._layers.ids()) == before + 1
    layer = ctrl._layers.get(lid)
    assert layer.kind == "label" and layer.editable and ctrl.active_label_index(lid) == 1
    assert ctrl.viewer_paint_state()["enabled"] and gui.paint.active and gui.paint.tool == tool
    gui.box.all_tool_buttons["eraser"].invoke()  # a layer exists now: no second one
    assert len(ctrl._layers.ids()) == before + 1


def test_brush_size_slider_entry_and_bracket_keys(gui):
    paint = gui.paint
    _new_layer(gui)
    gui.mode("paint")
    paint.brush_var.set(5)
    gui.root.update()
    assert int(float(paint._scale.get())) == 5  # the slider follows the entry
    paint._on_scale("12.4")  # the slider's command
    gui.root.update()
    assert paint.brush_size() == 12  # and the entry follows the slider
    gui.key("<bracketleft>")
    assert paint.brush_size() == 11
    gui.key("<bracketright>")
    gui.key("<bracketright>")
    assert paint.brush_size() == 13
    paint.brush_var.set(1)
    gui.key("<bracketleft>")
    assert paint.brush_size() == 1  # never below 1
    paint.brush_var.set(99)
    gui.key("<bracketright>")
    assert paint.brush_size() == 99 and paint.adjust_brush(5) == 99
    paint.brush_var.set(500)
    assert paint.brush_size() == 99  # the entry is clamped to 1..99 when read
    assert str(paint._brush.cget("from")) in ("1", "1.0") and str(paint._brush.cget("to")) in ("99", "99.0")


def test_brush_shape_disc_and_square(gui):
    ctrl, paint = gui.ctrl, gui.paint
    _lid, data = _new_layer(gui)
    gui.mode("paint")
    z = gui.idx()[2]
    paint.brush_var.set(5)
    paint.shape_var.set("square")
    gui.press(12, 14)
    gui.release(12, 14)
    assert int((data[:, :, z] != 0).sum()) == 25
    gui.key("<Control-z>")
    paint.shape_var.set("disc")
    gui.press(12, 14)
    gui.release(12, 14)
    disc = int((data[:, :, z] != 0).sum())
    assert 0 < disc < 25 and data[14, 12, z] == 1


def test_brush_outline_follows_the_pointer_while_a_paint_tool_is_pressed(gui):
    view = gui.views["xy"]
    _new_layer(gui)
    gui.box.all_tool_buttons["crosshair"].invoke()
    gui.gen("xy", "<Motion>", 10, 10)
    assert view._brush_preview_img_id is None  # not while the crosshair owns the mouse
    gui.mode("paint")
    gui.paint.brush_var.set(5)
    gui.gen("xy", "<Motion>", 10, 10)
    assert view._brush_preview_img_id is not None
    first = view._canvas.coords(view._brush_preview_img_id)
    gui.gen("xy", "<Motion>", 14, 18)
    assert view._canvas.coords(view._brush_preview_img_id) != first
    gui.gen("xy", "<Leave>", 14, 18)
    assert view._brush_preview_img_id is None
    gui.paint.tool = "fill"  # a fill has no brush cursor
    gui.gen("xy", "<Motion>", 10, 10)
    assert view._brush_preview_img_id is None


def test_eraser_tool_erases_with_the_left_button(gui):
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    z = gui.idx()[2]
    gui.mode("paint")
    gui.stroke((5, 4), (5, 14))
    assert data[4:15, 5, z].tolist() == [1] * 11
    gui.box.all_tool_buttons["eraser"].invoke()
    gui.btn = 1
    gui.stroke((5, 8), (5, 10))
    assert data[4:15, 5, z].tolist() == [1] * 4 + [0] * 3 + [1] * 4
    gui.key("<Control-z>")
    assert data[4:15, 5, z].tolist() == [1] * 11


def _ring(gui, data, z):
    """A closed ring of label 1 in the shown slice: rows/cols 6..16 of the axial view."""
    for k in range(6, 17):
        data[k, 6, z] = data[k, 16, z] = data[6, k, z] = data[16, k, z] = 1  # data[x, y, z]


def test_fill_tool_fills_inside_a_ring_into_the_active_index_and_undo_covers_it(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    _ring(gui, data, z)
    ctrl.add_label_index(lid)  # index 2 becomes the active one
    assert ctrl.active_label_index(lid) == 2
    gui.box.all_tool_buttons["fill"].invoke()
    gui.root.update()
    gui.btn = 1
    gui.press(10, 10)  # rows = y, cols = x of the axial view
    gui.release(10, 10)
    assert (data[7:16, 7:16, z] == 2).all() and int((data == 2).sum()) == 81
    assert (data[:, :, [i for i in range(SHAPE_Z) if i != z]] == 0).all()  # the current slice only
    assert data[6, 6, z] == 1  # the ring is untouched
    assert lid in ctrl._layer_dirty
    assert gui.paint._undo_btn.instate(["!disabled"])
    gui.key("<Control-z>")  # undo covers the fill
    assert int((data == 2).sum()) == 0 and int((data == 1).sum()) == 40  # the ring is back as it was
    assert (data[7:16, 7:16, z] == 0).all()
    assert ctrl._paint_stroke is None  # a fill starts no stroke



def test_fill_with_the_right_button_erases_the_region(gui):
    _lid, data = _new_layer(gui)
    z = gui.idx()[2]
    _ring(gui, data, z)
    data[8:12, 8:12, z] = 1
    gui.box.all_tool_buttons["fill"].invoke()
    gui.btn = 3
    gui.press(10, 10)
    gui.release(10, 10)
    assert (data[8:12, 8:12, z] == 0).all() and data[6, 6, z] == 1


def test_viewer_api_paint_press_keeps_the_old_signature(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    assert ctrl.on_viewer_paint_press("xy", 5, 4, "paint", 1) is True  # five positional arguments, as before
    ctrl.on_viewer_paint_release()
    assert data[4, 5, z] == 1
    with pytest.raises(ValueError, match="mode: got 'spray'"):
        ctrl.on_viewer_paint_press("xy", 5, 4, "spray", 1)
