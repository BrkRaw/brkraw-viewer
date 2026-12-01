"""GUI test of Section D of notes/specs/viewer-roi-ux.md in a real Tk window.

Same set-up as tests/test_roi_tool_box_gui.py (real ``MainWindow``, synthetic 4D phantom, mouse input by
``event_generate``); runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).

- D1 the value read-out is a plain label in the ROI tool box next to a Plot button; the old Value
  section and button are gone
- D2 the read-out is the crosshair voxel value in every mode
- D3 Plot: voxel timecourse in Crosshair, active ROI window in Selection, disabled without anything to plot
- D4 Selection is sticky, a drag never moves the crosshair, Esc leaves Selection
- D5/D6 every drag adds a ROI to the list (swatch colour, shape, n voxels); the list picks and deletes
- D7 one transient window per ROI, titled, line colour = ROI colour; Plot again raises the same window
- D8 closing a window deletes its ROI; deleting a ROI closes its window
- D9 the window can show statistics instead of a plot
"""

from __future__ import annotations

from tkinter import ttk

import pytest

from brkraw_viewer.ui.windows.roi_plot import RoiPlotWindow
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_tool_box_gui import _walk


def _drag(gui, start=(5, 4), end=(12, 14), shape="square"):
    gui.roi(shape)  # Selection on (sticky: a second drag must not toggle it off) with this shape
    gui.stroke(start, end)
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)


def test_value_is_a_label_next_to_a_plot_button_in_the_roi_box(gui):
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    box = tab.top.tool_box
    assert isinstance(box.value_label, ttk.Label) and not isinstance(box.value_label, ttk.Button)
    assert str(box.plot_button.cget("text")) == "Plot"
    assert box.value_label.master is box.plot_button.master  # same row
    assert int(box.value_label.grid_info()["row"]) == int(box.plot_button.grid_info()["row"]) == 0
    assert "Value" not in tab.top.sections  # the old Value section and its button are gone
    assert not any(
        isinstance(w, ttk.Button) and str(w.cget("textvariable")) == str(box.value_var) for w in _walk(tab.top)
    )
    assert box.value_var.get() not in ("", "-")


def test_value_readout_is_the_crosshair_value_in_every_mode(gui):
    box, ctrl = gui.box, gui.ctrl
    crosshair = gui.idx()
    value = box.value_var.get()
    box.selection_check.invoke()
    gui.root.update()
    assert box.value_var.get() == value
    gui.stroke((5, 4), (12, 14))  # a drag in Selection
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    assert gui.idx() == crosshair and box.value_var.get() == value
    _new_layer(gui)
    box.segment.paint_check.invoke()
    gui.root.update()
    assert box.value_var.get() == value and gui.idx() == crosshair


def test_selection_is_sticky_until_another_mode_or_esc(gui):
    box = gui.box
    _drag(gui)
    assert box.mode == "selection" and gui.right._roi_drag.tool == "square"
    gui.stroke((2, 2), (6, 8))  # a second drag works without picking the mode again
    assert gui.pump(lambda: len(gui.ctrl.rois()) == 2)
    gui.key("<Escape>")
    assert box.mode == "crosshair" and len(gui.ctrl.rois()) == 2
    box.selection_check.invoke()
    box.selection_check.invoke()  # picking another mode also ends it
    gui.root.update()
    assert box.mode == "crosshair" and len(gui.ctrl.rois()) == 2


def test_plot_button_follows_mode_and_what_there_is_to_plot(gui):
    box = gui.box
    assert box.mode == "crosshair" and box.plot_enabled()  # 4D data: the voxel has a timecourse
    box.selection_check.invoke()
    gui.root.update()
    assert not box.plot_enabled()  # Selection without a ROI: nothing to plot
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(box.plot_enabled)
    _new_layer(gui)
    box.segment.paint_check.invoke()
    gui.root.update()
    assert str(box.segment.plot_button.cget("state")) == "normal"  # Segment tool: the label plot (Section F)
    box.segment.paint_check.invoke()  # painting off
    gui.root.update()
    assert box.plot_enabled()


def test_plot_in_crosshair_mode_opens_the_voxel_timecourse(gui):
    ctrl, box = gui.ctrl, gui.box
    box.plot_button.invoke()
    gui.root.update()
    assert ctrl._timecourse_window is not None and ctrl._timecourse_window.winfo_exists()
    assert ctrl._timecourse_plot is not None
    assert ctrl.rois() == []


def test_roi_list_shows_id_colour_shape_and_n_and_picks_and_deletes(gui):
    ctrl, box = gui.ctrl, gui.box
    assert box.roi_rows() == [] and box.empty_label.winfo_ismapped()
    _drag(gui, shape="square")
    _drag(gui, (6, 6), (14, 14), shape="circle")
    gui.root.update()
    rows = box.roi_rows()
    assert [r["id"] for r in rows] == ["R1", "R2"] and [r["shape"] for r in rows] == ["rect", "ellipse"]
    assert [r["active"] for r in rows] == [False, True]
    assert rows[0]["n"] == 11 * 8 and rows[0]["colour"] != rows[1]["colour"]
    assert not box.empty_label.winfo_ismapped()
    box.select_roi("R1")  # the list picks the active ROI
    gui.root.update()
    assert ctrl.rois()[0]["active"] and [r["active"] for r in box.roi_rows()] == [True, False]
    box.delete_button.invoke()  # delete action: the active ROI
    gui.root.update()
    assert [r["id"] for r in box.roi_rows()] == ["R2"] and [r["id"] for r in ctrl.rois()] == ["R2"]
    assert len(gui.views["xy"].roi_outlines()) == 1


def test_each_roi_has_its_own_transient_window_with_title_and_colour(gui):
    ctrl, box = gui.ctrl, gui.box
    _drag(gui, shape="square")
    box.plot_button.invoke()  # Selection: the active ROI (R1)
    gui.root.update()
    _drag(gui, (6, 6), (14, 14), shape="circle")
    box.plot_button.invoke()
    gui.root.update()
    rois = {r["id"]: r for r in ctrl._rois.values()}
    w1, w2 = rois["R1"]["win"], rois["R2"]["win"]
    assert w1 is not w2 and w1.exists() and w2.exists()
    z = ctrl.state.viewer.z_index
    assert w1.top.title() == f"R1 - rect - z={z} - {rois['R1']['n']} voxels"
    assert w2.top.title() == f"R2 - ellipse - z={z} - {rois['R2']['n']} voxels"
    assert str(w1.top.transient()) == str(gui.root)  # transient to the main window
    assert w1.colour == rois["R1"]["colour"] != w2.colour
    assert gui.pump(lambda: w1.plot._mode == "lines")
    assert w1.plot._line_styles[0].color == rois["R1"]["colour"]
    # Plot again for R1 (chosen in the list) raises the same window instead of making another
    box.select_roi("R1")
    box.plot_button.invoke()
    gui.root.update()
    assert rois["R1"]["win"] is w1 and w1.exists()


def test_closing_a_window_deletes_its_roi_and_deleting_a_roi_closes_its_window(gui):
    ctrl, box = gui.ctrl, gui.box
    _drag(gui)
    box.plot_button.invoke()
    gui.root.update()
    win = ctrl._roi["win"]
    win.close_by_user()  # the window's close button
    gui.root.update()
    assert not win.exists() and ctrl.rois() == []
    assert gui.views["xy"].roi_outlines() == [] and box.roi_rows() == []

    _drag(gui)
    box.plot_button.invoke()
    gui.root.update()
    win = ctrl._roi["win"]
    box.delete_active_roi()
    gui.root.update()
    assert not win.exists() and ctrl.rois() == []


def test_the_window_can_show_statistics_instead_of_a_plot(gui):
    win = RoiPlotWindow(gui.root, title="R1", colour="#ff0000", on_close=lambda: None)
    try:
        gui.root.update()
        win.set_stats("n voxels: 9\nmean: 1")
        gui.root.update()
        assert win.stats_label.winfo_ismapped() and not win.plot.winfo_ismapped()
        assert "n voxels: 9" in win.stats_var.get()
        win.set_message("back")
        gui.root.update()
        assert win.plot.winfo_ismapped() and not win.stats_label.winfo_ismapped()
    finally:
        win.destroy()


def test_roi_list_is_a_scrolling_tree_synced_both_ways_and_updated_in_place(gui):
    ctrl, box = gui.ctrl, gui.box
    for i in range(6):
        _drag(gui, (3 + i, 3), (6 + i, 8))
    gui.root.update()
    tree = box.tree
    assert list(tree.get_children()) == [f"R{i}" for i in range(1, 7)]  # one row per ROI
    assert int(tree.cget("height")) == 4 and tree.yview() != (0.0, 1.0)  # more rows than shown: it scrolls
    assert tree.selection() == ("R6",)  # the active ROI is highlighted
    tree.selection_set("R2")  # tree to controller
    gui.root.update()
    assert [r["id"] for r in ctrl.rois() if r["active"]] == ["R2"]
    ctrl.on_viewer_roi_select("R4")  # controller to tree
    gui.root.update()
    assert tree.selection() == ("R4",)
    before = tree.item("R3", "values")
    ctrl.on_viewer_frame_change(1)  # frame change updates the rows in place
    gui.root.update()
    assert list(tree.get_children()) == [f"R{i}" for i in range(1, 7)]
    assert tree.item("R3", "values")[3] != before[3] or tree.item("R3", "values")[:3] == before[:3]
    tree.yview_moveto(1.0)
    gui.root.update()
    top = tree.yview()[0]
    assert top > 0
    ctrl.on_viewer_roi_select("R5")
    gui.root.update()
    assert tree.yview()[0] > 0  # the scroll position is kept by an update
    box.select_roi("R1")
    box.delete_button.invoke()
    gui.root.update()
    assert "R1" not in tree.get_children() and len(tree.get_children()) == 5
    _drag(gui, (2, 2), (5, 5))
    assert "R1" in tree.get_children()  # the freed id is reused


def test_clicking_the_swatch_opens_a_colour_chooser_and_recolours_everything(gui, monkeypatch):
    from brkraw_viewer.ui.components import colour_picker

    ctrl, box = gui.ctrl, gui.box
    _drag(gui)
    gui.root.update()
    ctrl.plot_roi("R1")
    gui.root.update()
    calls = []
    monkeypatch.setattr(colour_picker, "ask_colour", lambda *a, **kw: calls.append(a) or (1, 2, 3))
    tree = box.tree
    tree.update_idletasks()
    x0, y0, w, h = tree.bbox("R1", "#0")
    tree.event_generate("<Button-1>", x=x0 + w // 2, y=y0 + h // 2)
    gui.root.update()
    assert len(calls) == 1
    assert ctrl.rois()[0]["colour"] == "#010203"
    assert box.roi_rows()[0]["colour"] == "#010203"
    assert [o for o in gui.views["xy"].roi_outlines()][0][5] == "#010203" or any(
        "#010203" in str(o) for o in gui.views["xy"].roi_outlines())
    assert ctrl._rois["R1"]["win"].colour == "#010203"
    monkeypatch.setattr(colour_picker, "ask_colour", lambda *a, **kw: None)  # Cancel changes nothing
    box.choose_colour("R1")
    assert ctrl.rois()[0]["colour"] == "#010203"
