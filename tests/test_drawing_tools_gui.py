"""GUI tests of the drawing tools: the crosshair follows the release, a tool is easy to leave, no stroke gaps.

Same set-up as tests/test_paint_tool_gui.py (real ``MainWindow``, synthetic 4D phantom, mouse input by
``event_generate``); runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).
"""

from __future__ import annotations

from tkinter import ttk

import numpy as np
import pytest

from test_mosaic import _setup, _tgen, _tile, wait_views_settled
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)

PAINT = ("brush", "eraser", "fill", "lasso")
HINT = "Press again or Esc to leave"


def _press_button(gui, tool):
    gui.box.all_tool_buttons[tool].invoke()
    gui.root.update()


def _labels(gui):
    return [i for i in gui.ctrl._layers.ids() if gui.ctrl._layers.get(i).kind == "label"]


def _base(gui):
    return gui.ctrl._layers.ids()[0]


def _top(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def _select(gui, layer_id):
    gui.layers.tree.selection_set(layer_id)
    gui.root.update()


def _paint(gui, start=(5, 4), end=(5, 14)):
    gui.paint.brush_var.set(1)
    gui.stroke(start, end)


# ----- the crosshair goes to the release point -----


@pytest.mark.parametrize("tool,button", [("square", 1)] + [(t, b) for t in PAINT for b in (1, 3)])
def test_the_release_moves_the_crosshair_and_the_drag_does_not(gui, tool, button):
    _press_button(gui, tool)
    before = gui.idx()
    gui.btn = button
    gui.press(5, 4)
    gui.motion(9, 9)
    assert gui.idx() == before  # during the drag the crosshair stays
    gui.motion(12, 14)
    gui.release(12, 14)
    assert gui.idx() == (14, 12, before[2])
    assert gui.box.all_tool_buttons[tool].instate(["selected"])


def test_a_click_moves_the_crosshair_and_leaves_no_roi(gui):
    _press_button(gui, "square")
    z = gui.idx()[2]
    gui.press(7, 9)
    gui.release(7, 9)
    assert gui.idx() == (9, 7, z) and gui.ctrl.rois() == []
    assert gui.ctrl.state.viewer.zoom == 1.0


def test_a_release_outside_uses_the_last_voxel_inside(gui):
    _press_button(gui, "brush")
    z = gui.idx()[2]
    gui.press(5, 4)
    gui.motion(8, 11)
    gui.views["xy"]._canvas.event_generate("<ButtonRelease-1>", x=-30, y=10)
    gui.root.update()
    assert gui.idx() == (11, 8, z)


def test_an_open_polygon_and_the_selected_roi_stay(gui):
    _press_button(gui, "square")
    gui.stroke((5, 4), (12, 14))
    _press_button(gui, "lasso")
    z = gui.idx()[2]
    gui.press(3, 3)
    gui.release(3, 3)
    gui.press(3, 12)
    gui.release(3, 12)
    assert gui.idx() == (12, 3, z)
    assert gui.paint.polygon_open and len(gui.paint.lasso_points()) == 2
    assert gui.views["xy"]._canvas.find_withtag("lasso")  # still drawn after the redraw
    assert [r["active"] for r in gui.box.roi_rows()] == [True]


@pytest.mark.parametrize("tool", ["square", "brush"])
def test_esc_and_a_dropped_drag_do_not_move_the_crosshair(gui, tool):
    right = gui.right
    before = gui.idx()
    drops = [
        lambda: gui.key("<Escape>"),
        lambda: gui.box.set_tool("fill"),
        lambda: right._layout.set_layout("single"),
    ]
    if tool == "brush":
        drops.append(lambda: gui.key("<Control-z>"))
    for drop in drops:
        right._layout.set_layout("2x2")
        gui.box.set_tool(tool)
        assert wait_views_settled(gui)
        gui.press(5, 4)
        gui.motion(9, 9)
        drop()
        gui.root.update()
        gui.release(9, 9)
        assert gui.idx() == before


def test_a_window_drag_does_not_move_the_crosshair(gui):
    _press_button(gui, "square")
    before = gui.idx()
    gui.btn = 3
    gui.stroke((5, 4), (12, 14))
    assert gui.idx() == before


def test_the_release_on_a_mosaic_tile(gui):
    right = _setup(gui)
    gui.box.set_tool("square")
    gui.root.update()
    tile = _tile(right, 3)
    index = right._mosaic.shown[3][0]
    before = gui.idx()
    _tgen(gui, tile, "<ButtonPress-1>", 5, 4)
    assert gui.idx() == (before[0], before[1], index)  # the press only selects the tile's slice
    _tgen(gui, tile, "<B1-Motion>", 12, 14, state=0x100)
    _tgen(gui, tile, "<ButtonRelease-1>", 12, 14)
    assert gui.idx() == (14, 12, index)
    (roi,) = gui.ctrl.rois()
    assert roi["index"] == index


def test_the_release_with_an_underlay(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(np.full(grid.shape, 1.0, np.float32), grid.affine)
    gui.pump(lambda: False, limit=0.3)
    gui.gen("xy", "<ButtonPress-1>", 9, 11)  # the Crosshair tool
    wanted = gui.idx()
    gui.gen("xy", "<ButtonRelease-1>", 9, 11)
    gui.gen("xy", "<ButtonPress-1>", 2, 2)
    gui.gen("xy", "<ButtonRelease-1>", 2, 2)
    assert gui.idx() != wanted
    _press_button(gui, "square")
    gui.stroke((5, 4), (9, 11))
    assert gui.idx() == wanted


# ----- leaving a tool -----


@pytest.mark.parametrize("tool", PAINT)
def test_a_second_press_ends_a_paint_tool(gui, tool):
    _press_button(gui, tool)
    assert gui.box.mode == "drawing"
    _press_button(gui, tool)
    assert gui.box.mode == "crosshair" and not gui.paint.active
    assert not gui.box.all_tool_buttons[tool].instate(["selected"])


@pytest.mark.parametrize("tool", ["square", "brush"])
def test_esc_ends_the_tool_from_the_side_panel(gui, tool):
    _press_button(gui, tool)
    tree = gui.layers.tree
    gui.root.focus_force()
    tree.focus_force()
    gui.root.update()
    tree.event_generate("<Escape>")
    gui.root.update()
    assert gui.box.mode == "crosshair"


def test_esc_in_a_text_field_keeps_the_tool(gui):
    _press_button(gui, "brush")
    top = _top(gui)
    top.sections["Segment tool"].set_expanded(True)
    gui.root.update()
    entry = gui.paint._brush
    gui.root.focus_force()
    entry.focus_force()
    gui.root.update()
    entry.event_generate("<Escape>")
    gui.root.update()
    assert gui.box.mode == "drawing"


def test_the_hint_shows_while_a_tool_is_on(gui):
    seg, box = gui.box.segment, gui.box
    assert str(seg.hint.cget("text")) == "" and str(box.hint.cget("text")) == ""
    _press_button(gui, "brush")
    assert str(seg.hint.cget("text")) == HINT and str(box.hint.cget("text")) == ""
    _press_button(gui, "square")
    assert str(seg.hint.cget("text")) == "" and str(box.hint.cget("text")) == HINT
    assert isinstance(box.hint, ttk.Label) and box.hint.winfo_ismapped()
    _press_button(gui, "square")
    assert str(box.hint.cget("text")) == "" and box.hint.winfo_ismapped()  # the line keeps its place


@pytest.mark.parametrize("title,tool", [("Segment tool", "brush"), ("ROI tool", "square")])
def test_folding_a_section_ends_its_tool(gui, title, tool):
    section = _top(gui).sections[title]
    section.set_expanded(True)
    _press_button(gui, tool)
    section.set_expanded(False)
    gui.root.update()
    assert gui.box.mode == "crosshair"


def test_leaving_selects_the_scan_and_removes_an_empty_layer_of_the_tool(gui):
    _press_button(gui, "brush")
    assert len(_labels(gui)) == 1
    _press_button(gui, "brush")
    assert _labels(gui) == []
    assert gui.layers.selected_layer == _base(gui)


@pytest.mark.parametrize("leave", ["button", "esc", "roi"])
def test_a_painted_layer_stays_and_the_scan_is_selected(gui, leave):
    _press_button(gui, "brush")
    lid = gui.ctrl._selected_layer_id
    _paint(gui)
    if leave == "esc":
        gui.key("<Escape>")
        gui.root.update()
    else:
        _press_button(gui, "brush" if leave == "button" else "square")
    assert _labels(gui) == [lid] and gui.ctrl._layers.get(lid).visible
    assert gui.ctrl._selected_layer_id is None and gui.layers.selected_layer == _base(gui)


def test_a_layer_of_the_user_is_never_removed(gui):
    lid, _data = _new_layer(gui)
    _press_button(gui, "brush")
    _press_button(gui, "brush")
    assert _labels(gui) == [lid]


def test_a_tool_goes_on_with_the_layer_painted_last(gui):
    _press_button(gui, "brush")
    lid = gui.ctrl._selected_layer_id
    _paint(gui)
    second = gui.ctrl.add_label_index(lid)
    _press_button(gui, "brush")
    _press_button(gui, "eraser")
    assert gui.ctrl._selected_layer_id == lid and _labels(gui) == [lid]
    assert gui.ctrl.active_label_index(lid) == second


def test_the_box_keeps_the_layer_and_ctrl_z_undoes(gui):
    _press_button(gui, "brush")
    lid = gui.ctrl._selected_layer_id
    data = gui.ctrl._layer_data[lid]
    _paint(gui)
    _press_button(gui, "brush")
    state = gui.ctrl.viewer_paint_state()
    assert state["layer"] == lid and state["can_undo"] and state["can_save"]
    assert str(gui.paint.layer_label.cget("text")).startswith("Layer: ")
    assert [r["index"] for r in gui.paint.table_rows()] == [1]
    assert str(gui.box.segment.plot_button.cget("state")) == "normal"
    gui.key("<Control-z>")
    assert not data.any()


def test_undo_takes_back_applied_colors_before_the_stroke(gui):
    _press_button(gui, "brush")
    painted = gui.ctrl._selected_layer_id
    _paint(gui)
    _press_button(gui, "brush")
    grid = gui.ctrl._display_grid()
    atlas = np.zeros(grid.shape, np.uint8)
    atlas.flat[:3] = (1, 2, 3)
    lid = gui.ctrl._add_array_layer(atlas, grid.affine, name="atlas", kind="label", editable=False)
    gui.ctrl.select_layer(lid)
    old = gui.ctrl.label_table(lid)
    gui.ctrl.on_viewer_apply_label_colors(lid, ["#010203"])
    gui.root.update()
    data = gui.ctrl._layer_data[painted]
    assert gui.ctrl.viewer_paint_state()["can_undo"]
    gui.key("<Control-z>")
    assert gui.ctrl.label_table(lid) == old and data.any()
    assert gui.ctrl.viewer_paint_state()["can_undo"]
    gui.key("<Control-z>")
    assert not data.any()
    assert not gui.ctrl.viewer_paint_state()["can_undo"]


@pytest.mark.parametrize("unavailable", ["held", "removed"])
def test_undo_skips_an_unavailable_last_painted_label(gui, unavailable):
    ctrl = gui.ctrl
    _press_button(gui, "brush")
    painted = ctrl._selected_layer_id
    data = ctrl._layer_data[painted]
    _paint(gui)
    stroke = data.copy()
    _press_button(gui, "brush")
    ctrl.select_layer(None)
    state = ctrl.viewer_paint_state()
    assert state["layer"] is None and state["can_undo"]
    if unavailable == "held":
        ctrl._layer_held[painted] = (ctrl._layers.get(painted).space, True)
    else:
        ctrl._layer_dirty.discard(painted)  # no unsaved-work dialog
        assert ctrl.on_viewer_layer_delete(painted)
    assert not ctrl.viewer_paint_state()["can_undo"]
    assert not ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, stroke)


def test_another_row_ends_the_tool_and_stays_chosen(gui):
    grid = gui.ctrl._display_grid()
    image = gui.ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="img")
    _press_button(gui, "brush")
    _select(gui, image)
    assert gui.box.mode == "crosshair" and gui.layers.selected_layer == image
    assert _labels(gui) == []  # the empty layer of the tool went


def test_another_label_layer_keeps_the_tool_on(gui):
    first, _a = _new_layer(gui)
    second, _b = _new_layer(gui)
    _press_button(gui, "brush")
    _select(gui, first)
    assert gui.box.mode == "drawing" and gui.ctrl._selected_layer_id == first != second


def test_deleting_the_target_ends_the_tool(gui):
    lid, _data = _new_layer(gui)
    _press_button(gui, "brush")
    assert gui.ctrl.on_viewer_layer_delete(lid)
    gui.root.update()
    assert gui.box.mode == "crosshair"


def test_another_scan_ends_the_tool(gui):
    lid, _data = _new_layer(gui)
    _press_button(gui, "brush")
    gui.ctrl.state.dataset.selected_scan_id = 2
    gui.ctrl._render_viewer_views()
    gui.root.update()
    assert gui.box.mode == "crosshair" and gui.layers.selected_layer == _base(gui)
    assert _labels(gui) == [lid]


def test_leaving_the_roi_tool_keeps_the_roi_and_the_view(gui):
    _press_button(gui, "square")
    gui.stroke((5, 4), (12, 14))
    state = gui.ctrl.state.viewer
    before = (state.zoom, state.frame_index, gui.right._layout.layout)
    _press_button(gui, "square")
    assert [r["active"] for r in gui.box.roi_rows()] == [True]
    assert (state.zoom, state.frame_index, gui.right._layout.layout) == before


# ----- no gaps on a tilted layer -----


def test_a_fast_stroke_on_a_tilted_layer_has_no_gaps(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    c, s = np.cos(np.radians(40.0)), np.sin(np.radians(40.0))
    # layer index = P @ display index: the display rows cross the layer's slices
    p = np.array([[1, 0, 0, 0], [0, c, -s, 8], [0, s, c, 2], [0, 0, 0, 1]], float)
    affine = np.array(grid.affine, dtype=float) @ np.linalg.inv(p)
    lid = ctrl._add_array_layer(np.zeros((32, 40, 32), np.uint8), affine, name="tilted", kind="label", editable=True)
    ctrl.select_layer(lid)
    gui.root.update()
    data = ctrl._layer_data[lid]
    z = gui.idx()[2]
    _press_button(gui, "brush")
    gui.paint.brush_var.set(1)
    gui.press(3, 10)
    gui.motion(24, 10)  # one fast move
    gui.release(24, 10)
    for row in range(3, 25):
        voxel = np.floor((p @ np.array([10, row, z, 1.0]))[:3] + 0.5).astype(int)
        assert data[tuple(voxel)] == 1, row
    gui.key("<Control-z>")  # one undo step
    assert not data.any()
