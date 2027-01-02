"""GUI test of the "ROI tool" box of the Viewer tab in a real Tk window.

Same set-up as tests/test_paint_tool_gui.py (a real ``MainWindow``, a synthetic 4D phantom loaded
through the faked worker, mouse input by ``event_generate`` on the view canvases). Runs only with a
display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb, docs/dev/gui.md).

- the box sits in the side panel between Colormap and the end of the list; the axis bar above the views has no
  ROI or Paint boxes;
- the modes Crosshair (default), Selection and Drawing; the shape row shows only in Selection;
- Selection is sticky: each drag adds a ROI (R1, R2, ...), the mode stays until another mode or Esc;
- Drawing: the left button paints, the right button erases (voxel values asserted);
- the color button of the painted label: callback, new color, Cancel, bad rgb;
- leaving Drawing ends a stroke, leaving Selection drops a drag (the ROIs stay);
"""

from __future__ import annotations

from tkinter import ttk

from brkraw_viewer.ui.components import color_picker

import numpy as np
import pytest

from brkraw_viewer.core.roi import RoiDrag
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


def _frame_by_text(root, text):
    found = [w for w in _walk(root) if isinstance(w, ttk.LabelFrame) and str(w.cget("text")) == text]
    assert len(found) == 1, f"LabelFrame {text!r}: found {len(found)}"
    return found[0]


def test_box_sits_after_colormap(gui):
    gui.root.update()
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    sections = tab.top.sections
    assert list(sections) == ["Control", "Colormap", "ROI tool", "Segment tool"]  # Layers is pinned below
    box = tab.top.tool_box
    assert box.master is sections["ROI tool"].body
    assert box.winfo_ismapped()
    ys = [sections[n].winfo_rooty() for n in sections]
    assert ys == sorted(ys) and len(set(ys)) == len(ys)  # stacked top to bottom, in this order
    assert not any(w is box for w in _walk(tab.right))


def test_axis_bar_has_no_roi_or_paint_boxes(gui):
    texts = set()
    for w in _walk(gui.right):
        if isinstance(w, (ttk.Radiobutton, ttk.Button, ttk.Label)):
            texts.add(str(w.cget("text")))
    assert not texts & {"ROI", "Paint", "Erase", "Off", "Brush", "Undo", "Square", "Circle", "Color"}
    assert {"X", "Y", "Z"} <= texts  # the axis boxes stay


def _pressed(box):
    return [t for t, b in box.all_tool_buttons.items() if b.instate(["selected"])]


def test_one_roi_toggle_and_the_crosshair_default(gui):
    box = gui.box
    # the ROI toggle and the paint tools are shown; the crosshair state has a hidden radio (no tool pressed)
    assert list(box.all_tool_buttons) == ["crosshair", "square", "brush", "eraser", "fill", "lasso"]
    tips = {t: str(b.tooltip.text) for t, b in box.all_tool_buttons.items() if hasattr(b, "tooltip")}
    assert tips == {
        "square": "ROI (press again or Esc to leave)", "brush": "Brush (press again or Esc to leave)",
        "eraser": "Eraser (press again or Esc to leave)", "fill": "Fill (press again or Esc to leave)",
        "lasso": "Lasso / polygon (double-click closes; press again or Esc to leave)",
    }
    assert not box.all_tool_buttons["crosshair"].winfo_ismapped()
    assert "circle" not in box.all_tool_buttons and str(box.add_button.cget("text")) == "+ Add ROI"
    assert not hasattr(box, "selection_check") and not hasattr(box, "value_var") and not hasattr(box, "shape_row")
    assert _pressed(box) == ["crosshair"]  # exactly one state, the default
    assert box.mode == "crosshair" and box.shape == "square"
    assert gui.right._roi_tool_var.get() == "off" and gui.right._roi_drag.tool == "off"
    assert not gui.paint.active
    start = gui.idx()
    row, col = (start[1] + 5) % 28, (start[0] + 7) % 32
    gui.press(row, col)
    gui.release(row, col)
    assert gui.idx()[:2] == (col, row)  # no tool: a click moves the crosshair

    box.all_tool_buttons["square"].invoke()
    gui.root.update()
    assert box.mode == "selection" and box.shape == "square" and _pressed(box) == ["square"]
    assert gui.right._roi_drag.tool == "square" and gui.right._roi_tool_var.get() == "square"
    box.all_tool_buttons["square"].invoke()  # pressing the toggle again ends the ROI tool
    gui.root.update()
    assert _pressed(box) == ["crosshair"] and gui.right._roi_drag.tool == "off"


def test_tool_row_layout_delete_at_the_right_end(gui):
    box = gui.box
    gui.root.update()
    row = box.delete_button.master
    assert not hasattr(box, "plot_button")  # no Plot button in the ROI tool box (B2)
    roi = box.all_tool_buttons["square"]
    assert box.delete_button.master is row and roi.master is row and box.add_button.master is row
    xs = [roi.winfo_x(), box.add_button.winfo_x()]
    assert xs == sorted(xs) and len(set(xs)) == 2
    assert xs[-1] < box.delete_button.winfo_x()
    assert {int(b.grid_info()["row"]) for b in (box.delete_button, box.add_button, roi)} == {0}
    assert box.tree.winfo_rooty() > row.winfo_rooty() + row.winfo_height() - 2  # the list sits below the row


def test_a_drag_redraws_the_selected_roi_and_add_roi_makes_the_next(gui):
    ctrl, box = gui.ctrl, gui.box
    gui.roi("square")  # the tool stays on between drags
    gui.stroke((5, 4), (12, 14))
    assert [r["id"] for r in ctrl.rois()] == ["R1"]
    assert ctrl._roi["shape"] == "rect" and ctrl._roi["axis"] == 2
    ref = RoiDrag()
    ref.set_tool("square")
    ref.press("xy", 5, 4)
    _axis, _shape, geometry = ref.release("xy", 12, 14)
    assert ctrl._roi["geometry"] == tuple(geometry)  # same path as the former tools
    assert box.mode == "selection" and gui.right._roi_drag.tool == "square"  # sticky
    assert gui.views["xy"]._shape_data is not None  # the ROI stays shown
    gui.stroke((2, 2), (6, 8))  # a second drag redraws R1
    assert [r["id"] for r in ctrl.rois()] == ["R1"] and ctrl.rois()[0]["geometry"] != tuple(geometry)
    assert len(gui.views["xy"].roi_outlines()) == 1
    box.add_button.invoke()  # + Add ROI: the next drag draws R2
    gui.root.update()
    assert box.mode == "selection"
    gui.stroke((3, 3), (9, 9))
    assert [r["id"] for r in ctrl.rois()] == ["R1", "R2"] and ctrl._roi["id"] == "R2"
    gui.stroke((4, 4), (8, 12))  # and then drags redraw the selected R2
    assert [r["id"] for r in ctrl.rois()] == ["R1", "R2"]
    assert gui.idx()[:2] == (12, 8)  # the release of the last drag moved the crosshair
    assert len(gui.views["xy"].roi_outlines()) == 2
    gui.key("<Escape>")  # Esc returns to the crosshair tool; the ROIs stay
    assert box.mode == "crosshair" and _pressed(box) == ["crosshair"] and len(ctrl.rois()) == 2
    assert len(gui.views["xy"].roi_outlines()) == 2


def test_left_drag_paints_right_drag_erases_and_escape_drops_a_stroke(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.box.all_tool_buttons["brush"].invoke()
    gui.root.update()
    assert gui.box.mode == "drawing" and gui.paint.active, "the brush button does not start drawing"
    assert gui.right._roi_drag.tool == "off", "the ROI tool is on beside the brush"
    z, crosshair = gui.idx()[2], gui.idx()
    assert not data.any(), "a new label layer is not empty"

    gui.btn = 1
    gui.stroke((5, 4), (5, 14))  # rows = y, cols = x of the axial view
    assert data[4:15, 5, z].tolist() == [1] * 11, "a left drag does not paint its line"
    crosshair = (14, 5, z)  # the release moved the crosshair; the slice stays
    assert gui.idx() == crosshair, "the release does not move the crosshair inside the slice"

    gui.btn = 3
    gui.stroke((5, 8), (5, 10))  # the right button erases
    assert data[4:15, 5, z].tolist() == [1] * 4 + [0] * 3 + [1] * 4, "a right drag does not erase its part"
    assert set(np.unique(data)) == {0, 1}, "erasing writes another value than 0"
    assert gui.idx() == (10, 5, z), "the release of an erase drag does not move the crosshair"
    gui.key("<Control-z>")  # an erase stroke is one undo step, as before
    assert data[4:15, 5, z].tolist() == [1] * 11, "one undo does not bring the erased part back"

    gui.mode("paint")  # Esc drops a stroke in progress
    gui.press(10, 10)
    gui.motion(12, 12)
    assert data[10, 10, z] == 1 and data[12, 12, z] == 1, "the stroke in progress is not painted"
    gui.key("<Escape>")
    assert data[10, 10, z] == 0 and data[12, 12, z] == 0, "Esc does not drop the stroke in progress"
    gui.release(12, 12)  # the release after the cancel is harmless
    assert data[4:15, 5, z].tolist() == [1] * 11, "Esc or the late release changes the earlier line"
    gui.key("<Control-z>")
    assert not data.any(), "the dropped stroke left an undo step or a voxel"
    assert lid in ctrl._layers.ids(), "the label layer is gone"


def test_a_stroke_of_one_button_ignores_the_other_button(gui):
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.box.all_tool_buttons["brush"].invoke()
    z = gui.idx()[2]
    gui.btn = 1
    gui.press(5, 4)
    gui.btn = 3
    gui.press(5, 6)  # a second press while the left stroke runs is ignored
    gui.motion(5, 8)
    gui.release(5, 8)
    gui.btn = 1
    gui.motion(5, 5)
    gui.release(5, 5)
    assert data[4, 5, z] == 1 and data[5, 5, z] == 1 and data[6, 5, z] == 0 and data[8, 5, z] == 0


def test_color_button_sets_the_label_color(gui, monkeypatch):
    ctrl, paint = gui.ctrl, gui.paint
    assert str(paint.color_button.cget("state")) == "disabled"  # no paint target
    assert ctrl.viewer_paint_color() is None
    lid, data = _new_layer(gui)
    assert str(paint.color_button.cget("state")) == "normal"
    default = ctrl.viewer_paint_color()
    assert default is not None and paint.color == default
    assert str(paint.color_button.cget("bg")) == "#%02x%02x%02x" % default

    seen = []

    def fake(*a, **kw):
        seen.append(kw)
        return (10, 200, 30)

    monkeypatch.setattr(color_picker, "ask_color", fake)
    paint.color_button.invoke()
    gui.root.update()
    assert len(seen) == 1
    assert ctrl._layer_label_colors[lid][1] == (10, 200, 30)
    assert ctrl.viewer_paint_color() == (10, 200, 30) and paint.color == (10, 200, 30)
    assert str(paint.color_button.cget("bg")) == "#0ac81e"

    gui.paint.brush_var.set(1)  # the color survives painting
    gui.box.all_tool_buttons["brush"].invoke()
    gui.btn = 1
    gui.press(5, 4)
    gui.release(5, 4)
    assert data.any() and ctrl._layer_label_colors[lid][1] == (10, 200, 30)
    z = gui.idx()[2]
    assert data[4, 5, z] == 1
    planes = ctrl._layer_planes(ctrl._display_grid(), gui.idx(), ctrl.state.viewer.frame_index)
    rgb = np.asarray(planes["xy"][0][0])
    assert tuple(int(round(float(c))) for c in rgb[5, 4][:3]) == (10, 200, 30)  # drawn in the chosen color

    monkeypatch.setattr(color_picker, "ask_color", lambda *a, **kw: None)  # Cancel
    paint.color_button.invoke()
    gui.root.update()
    assert ctrl.viewer_paint_color() == (10, 200, 30)
    assert str(paint.color_button.cget("bg")) == "#0ac81e"


def test_on_viewer_paint_color_rejects_a_bad_rgb(gui):
    ctrl = gui.ctrl
    assert ctrl.on_viewer_paint_color((1, 2, 3)) is False  # no paint target
    _new_layer(gui)
    assert ctrl.on_viewer_paint_color((1, 2, 3)) is True
    for bad in ((1, 2), (1, 2, 3, 4), (0, 0, 256), (-1, 0, 0), (1.5, 2, 3), (1, 2, "3"), "red", None):
        with pytest.raises(ValueError, match="rgb: got .* expected three ints in 0..255"):
            ctrl.on_viewer_paint_color(bad)
    assert ctrl.viewer_paint_color() == (1, 2, 3)  # unchanged


def test_leaving_drawing_ends_a_stroke_and_leaving_selection_clears_a_drag(gui):
    ctrl, box = gui.ctrl, gui.box
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    box.all_tool_buttons["brush"].invoke()
    gui.btn = 1
    gui.press(10, 10)
    assert ctrl._paint_stroke is not None
    box.all_tool_buttons["crosshair"].invoke()  # painting off
    gui.root.update()
    assert ctrl._paint_stroke is None and not gui.paint.active
    assert not data.any()  # switching tools drops the stroke in progress

    box.all_tool_buttons["square"].invoke()
    gui.press(5, 4)
    gui.motion(9, 9)
    assert gui.right._roi_drag.dragging
    box.all_tool_buttons["brush"].invoke()
    gui.root.update()
    assert not gui.right._roi_drag.dragging and ctrl._roi is None
    assert gui.right._roi_drag.tool == "off" and box.mode == "drawing"


def test_segment_tool_is_its_own_foldable_section(gui):
    box = gui.box
    sections = gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections
    assert "ROI tool" in sections and "Segment tool" in sections
    seg = sections["Segment tool"]
    assert box.segment.master is seg.body and not seg.expanded  # folded by default
    seg.toggle()
    assert seg.expanded
    roi_widgets = {str(w) for w in _walk(box)}
    assert str(box.segment) not in roi_widgets  # the paint widgets are not inside the ROI tool box
    assert str(box.segment.tool_buttons["brush"].cget("text")) == "Brush"
    assert str(box.segment.plot_button.cget("text")) == "Plot"
    texts = {str(w.cget("text")) for w in _walk(box) if isinstance(w, ttk.Radiobutton)}
    assert "ROI" in texts and not texts & {"Brush", "Eraser", "Fill"}  # brush, eraser, fill sit in the Segment tool


def test_painting_unpresses_the_tools_and_a_tool_turns_painting_off(gui):
    box = gui.box
    _new_layer(gui)
    box.all_tool_buttons["square"].invoke()
    gui.root.update()
    assert box.mode == "selection" and not box.segment.painting and _pressed(box) == ["square"]
    box.all_tool_buttons["brush"].invoke()  # painting on: exactly the brush shows pressed
    gui.root.update()
    assert box.mode == "drawing" and _pressed(box) == ["brush"] and gui.paint.active
    for tool, mode in (("square", "selection"), ("crosshair", "crosshair")):
        for paint_tool in ("brush", "eraser", "fill"):
            if paint_tool not in _pressed(box):  # a press on the pressed button leaves the tool
                box.all_tool_buttons[paint_tool].invoke()
                gui.root.update()
            assert _pressed(box) == [paint_tool] and box.mode == "drawing" and gui.paint.tool == paint_tool
        box.all_tool_buttons[tool].invoke()  # the ROI tool or the crosshair state turns painting off
        gui.root.update()
        assert box.mode == mode and not box.segment.painting and not gui.paint.active
        assert _pressed(box) == [tool]


def test_roi_list_is_always_shown_with_a_fixed_height(gui):
    box = gui.box
    gui.root.update()
    assert box.roi_frame.winfo_ismapped() and box.empty_label.winfo_ismapped()
    assert str(box.empty_label.cget("text")) and box.roi_rows() == []
    height = box.roi_frame.winfo_height()
    box.all_tool_buttons["square"].invoke()
    gui.root.update()
    gui.stroke((5, 4), (12, 14))
    gui.root.update()
    assert len(box.roi_rows()) == 1 and not box.empty_label.winfo_ismapped()
    assert box.roi_frame.winfo_height() == height


def _resolved_field(tree) -> str:
    """The color the empty hint must use: Treeview fieldbackground, else its background, else white."""
    style = ttk.Style(tree)
    return str(style.lookup("Treeview", "fieldbackground") or style.lookup("Treeview", "background") or "white")


def test_roi_list_keeps_headings_and_hint_inside_body_when_empty(gui):
    box = gui.box
    gui.root.update()
    assert "headings" in str(box.tree.cget("show"))
    heads = [str(box.tree.heading(c, "text")) for c in ("#0", "id", "shape", "n", "mean")]
    assert heads == ["", "ID", "Shape", "Voxels", "Mean"]
    assert box.roi_rows() == [] and box.empty_label.winfo_ismapped()
    assert str(box.empty_label.cget("text")) == "No ROIs yet"
    assert box.empty_label.winfo_y() > box.tree.winfo_y() + 10  # under the headings, not over them
    assert _resolved_field(box.tree) == str(ttk.Style(box.tree).lookup(str(box.empty_label.cget("style")), "background"))


def test_segment_box_keeps_rows_and_table_headings_without_data(gui):
    paint = gui.box.paint
    # The Segment tool section starts collapsed; expand it so mapping can be checked.
    widget = paint.table
    while widget is not None and not hasattr(widget, "set_expanded"):
        widget = widget.master
    assert widget is not None
    widget.set_expanded(True)
    gui.root.update()
    assert [str(paint.table.heading(c, "text")) for c in ("#0", "index", "name", "voxels", "visible")] == [
        "Color", "Index", "Name", "Voxels", "Show"]
    assert paint.table.winfo_ismapped() and paint.empty_label.winfo_ismapped()
    assert str(paint.add_button.cget("state")) == "disabled"
    assert _resolved_field(paint.table) == str(
        ttk.Style(paint.table).lookup(str(paint.empty_label.cget("style")), "background"))
