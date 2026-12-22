"""GUI test of the ROI timecourse panel (Section D of notes/specs/viewer-roi-ux.md, F1 of viewer 0.6.0b2).

Same set-up as tests/test_roi_tool_box_gui.py (real ``MainWindow``, synthetic 4D phantom, mouse input by
``event_generate``); runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).

- D1 the value read-out is a plain label in the ROI tool box next to a Plot button; the old Value
  section and button are gone
- D2 the read-out is the crosshair voxel value in every mode
- D3 Plot: voxel timecourse in Crosshair, active ROI window in Selection, disabled without anything to plot
- D4 Selection is sticky, a drag never moves the crosshair, Esc leaves Selection
- D5/D6 the first drag adds R1, a drag redraws the selected ROI, "+ Add ROI" makes the next drag add the next
  one; the list (swatch colour, shape, n voxels) picks and deletes
- D7 one tab per ROI in the Timecourse panel under the viewports (no popup), line colour = ROI colour
- D8 a tab's delete button deletes its ROI (selection falls back to Voxel); deleting a ROI removes its tab
- D9 the plot area can show statistics instead of a plot
- the panel is folded until the first ROI, folds and unfolds with its header button
"""

from __future__ import annotations

from tkinter import ttk

import pytest

from brkraw_viewer.ui.windows.roi_plot import RoiPlotWindow
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_tool_box_gui import _walk


def _drag(gui, start=(5, 4), end=(12, 14), shape="square", new=False):
    gui.roi(shape)  # the ROI tool on (sticky)
    if new:
        gui.box.add_button.invoke()  # "+ Add ROI": this drag adds the next ROI instead of redrawing
        gui.root.update()
    gui.stroke(start, end)
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)


def test_value_readout_is_gone_and_plot_sits_in_the_tool_row(gui):
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    box = tab.top.tool_box
    assert not hasattr(box, "value_var") and not hasattr(box, "value_label")
    assert str(box.plot_button.cget("text")) == "Plot"
    assert box.plot_button.master is box.delete_button.master  # one row with the tools
    assert "Value" not in tab.top.sections
    assert not any(isinstance(w, ttk.Label) and str(w.cget("text")) == "Value" for w in _walk(box))
    crosshair = gui.idx()
    box.all_tool_buttons["square"].invoke()
    gui.root.update()
    gui.stroke((5, 4), (12, 14))  # a drag in a ROI tool
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)
    assert gui.idx() == crosshair


def test_selection_is_sticky_until_another_mode_or_esc(gui):
    box = gui.box
    _drag(gui)
    assert box.mode == "selection" and gui.right._roi_drag.tool == "square"
    gui.stroke((2, 2), (6, 8))  # a second drag works without picking the mode again and redraws R1
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)
    assert len(gui.ctrl.rois()) == 1
    gui.key("<Escape>")
    assert box.mode == "crosshair" and len(gui.ctrl.rois()) == 1
    box.all_tool_buttons["square"].invoke()
    box.all_tool_buttons["square"].invoke()  # pressing the toggle again also ends it
    gui.root.update()
    assert box.mode == "crosshair" and len(gui.ctrl.rois()) == 1


def test_plot_follows_the_list_selection_and_its_enabled_state(gui):
    box, ctrl = gui.box, gui.ctrl
    assert box.mode == "crosshair" and box.plot_enabled()  # 4D data: the voxel has a timecourse
    assert box.plot_button.tooltip.text == "Plot voxel timecourse"
    box.all_tool_buttons["square"].invoke()
    gui.root.update()
    assert box.plot_enabled()  # the target follows the list, not the tool: still the voxel
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)
    assert box.plot_enabled() and "R1" in box.plot_button.tooltip.text  # the new ROI is selected
    box.plot_button.invoke()
    gui.root.update()
    assert ctrl._roi["win"] is not None and ctrl._timecourse_window is None  # ROI tab, the voxel plot is not used
    box.all_tool_buttons["crosshair"].invoke()
    assert box.plot_enabled() and "R1" in box.plot_button.tooltip.text  # still the ROI: the tool does not matter
    assert box.clear_selection() and not box.clear_selection()  # deselect: the voxel plot is back
    gui.root.update()
    assert [r["active"] for r in box.roi_rows()] == [False] and box.plot_enabled()
    assert box.plot_button.tooltip.text == "Plot voxel timecourse"
    box.plot_button.invoke()
    gui.root.update()
    assert ctrl._timecourse_window is not None and ctrl._timecourse_window.winfo_exists()
    assert gui.right.timecourse.current == "voxel"
    box.set_voxel_plot(False)  # no voxel timecourse (3D data) and no selected ROI: nothing to plot
    assert not box.plot_enabled()
    box.select_roi("R1")
    gui.root.update()
    assert box.plot_enabled()
    _new_layer(gui)
    box.all_tool_buttons["brush"].invoke()
    gui.root.update()
    assert str(box.segment.plot_button.cget("state")) == "normal"  # Segment tool: the label plot (Section F)


def test_clicking_the_selected_row_and_esc_deselect_the_roi(gui):
    box = gui.box
    _drag(gui)
    gui.root.update()
    assert [r["active"] for r in box.roi_rows()] == [True]
    gui.root.update()
    x, y, w, h = box.tree.bbox("R1", "id")
    assert box.tree.identify_column(x + w // 2) != "#0"  # the id cell, not the colour swatch
    box.tree.event_generate("<ButtonPress-1>", x=x + w // 2, y=y + h // 2)
    box.tree.event_generate("<ButtonRelease-1>", x=x + w // 2, y=y + h // 2)
    gui.root.update()
    assert [r["active"] for r in box.roi_rows()] == [False] and len(gui.ctrl.rois()) == 1
    box.select_roi("R1")
    gui.root.update()
    assert box.mode == "selection"
    gui.key("<Escape>")  # first Esc: back to the crosshair tool, the ROI stays selected
    assert box.mode == "crosshair" and [r["active"] for r in box.roi_rows()] == [True]
    gui.key("<Escape>")  # second Esc clears the selection
    assert [r["active"] for r in box.roi_rows()] == [False]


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
    _drag(gui)
    _drag(gui, (6, 6), (14, 14), new=True)
    gui.root.update()
    rows = box.roi_rows()
    assert [r["id"] for r in rows] == ["R1", "R2"] and [r["shape"] for r in rows] == ["rect", "rect"]
    assert [r["active"] for r in rows] == [False, True]
    assert rows[0]["n"] == 11 * 8 and rows[0]["colour"] != rows[1]["colour"]
    assert not box.empty_label.winfo_ismapped()
    box.select_roi("R1")  # the list picks the active ROI
    gui.root.update()
    assert ctrl.rois()[0]["active"] and [r["active"] for r in box.roi_rows()] == [True, False]
    assert gui.right.timecourse.current == "R1"  # and its tab
    box.delete_button.invoke()  # delete action: the active ROI
    gui.root.update()
    assert [r["id"] for r in box.roi_rows()] == ["R2"] and [r["id"] for r in ctrl.rois()] == ["R2"]
    assert len(gui.views["xy"].roi_outlines()) == 1


def test_first_drag_creates_r1_and_fills_the_timecourse_panel(gui):
    ctrl, panel = gui.ctrl, gui.right.timecourse
    gui.root.update()
    assert panel.folded and not panel.body.winfo_ismapped() and panel.roi_keys() == []  # folded until a ROI
    assert panel.master.master is gui.right and panel.header.winfo_ismapped()  # under the viewports
    _drag(gui)
    gui.root.update()
    assert [r["id"] for r in ctrl.rois()] == ["R1"]
    assert not panel.folded and panel.body.winfo_ismapped()
    assert panel.roi_keys() == ["R1"] and panel.current == "R1"
    page = ctrl._rois["R1"]["win"]
    assert page is panel.pages["R1"] and page.colour == ctrl._rois["R1"]["colour"]
    assert gui.pump(lambda: panel.plot._mode == "lines")  # the timecourse is shown at once: no popup window
    assert panel.plot._line_styles[0].color == page.colour
    z = ctrl.state.viewer.z_index
    assert panel.plot._meta.title == f"R1 - rect - z={z} - {ctrl._rois['R1']['n']} voxels"
    assert panel.panel_var.get()  # the statistics line


def test_a_second_drag_redraws_r1_and_plus_then_drag_adds_r2(gui):
    ctrl, panel = gui.ctrl, gui.right.timecourse
    _drag(gui)
    first = ctrl.rois()[0]["geometry"]
    gui.stroke((2, 2), (6, 8))  # the ROI tool is still on: this drag redraws R1
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    assert [r["id"] for r in ctrl.rois()] == ["R1"] and ctrl.rois()[0]["geometry"] != first
    assert panel.roi_keys() == ["R1"] and panel.current == "R1"
    assert ctrl.rois()[0]["n_mask"] == 5 * 7  # the new mask, not the old one
    assert len(gui.views["xy"].roi_outlines()) == 1
    panel.add_button.invoke()  # "+" in the panel: the next drag draws the next ROI
    gui.root.update()
    assert gui.box.mode == "selection"  # the ROI tool is on
    # "+" made the empty ROI2 and its selected tab at once, before any drag
    assert panel.roi_keys() == ["R1", "R2"] and panel.current == "R2" and ctrl._active_roi_id == "R2"
    assert ctrl.rois()[1]["n_mask"] == 0 and len(gui.views["xy"].roi_outlines()) == 1
    gui.stroke((6, 6), (14, 14))
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None and ctrl._roi["id"] == "R2")
    assert ctrl.rois()[1]["n_mask"] > 0  # the drag filled ROI2
    assert [r["id"] for r in ctrl.rois()] == ["R1", "R2"]
    assert panel.roi_keys() == ["R1", "R2"] and panel.current == "R2"
    gui.stroke((3, 3), (9, 9))  # R2 is selected: it is redrawn
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    assert [r["id"] for r in ctrl.rois()] == ["R1", "R2"] and ctrl._roi["id"] == "R2"
    panel.select("R1")  # picking a tab selects the ROI; the next drag redraws R1
    gui.root.update()
    assert ctrl._roi["id"] == "R1"
    gui.stroke((4, 4), (7, 7))
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    assert [r["id"] for r in ctrl.rois()] == ["R1", "R2"] and ctrl.rois()[0]["n_mask"] == 4 * 4


def test_deleting_a_tab_deletes_the_roi_and_selects_voxel(gui):
    ctrl, panel = gui.ctrl, gui.right.timecourse
    _drag(gui)
    _drag(gui, (6, 6), (14, 14), new=True)
    gui.root.update()
    assert panel.roi_keys() == ["R1", "R2"] and panel.current == "R2"
    panel._tabs["R2"]["close"].invoke()  # the tab's delete button
    gui.root.update()
    assert [r["id"] for r in ctrl.rois()] == ["R1"] and panel.roi_keys() == ["R1"]
    assert panel.current == "voxel" and ctrl._active_roi_id is None  # falls back to the Voxel tab
    assert [r["active"] for r in gui.box.roi_rows()] == [False]
    assert len(gui.views["xy"].roi_outlines()) == 1
    panel.pages["R1"].close_by_user()
    gui.root.update()
    assert ctrl.rois() == [] and panel.roi_keys() == [] and panel.current == "voxel"


def test_the_panel_folds_and_unfolds_with_its_header_button(gui):
    panel = gui.right.timecourse
    gui.root.update()
    assert panel.folded and not panel.body.winfo_ismapped()
    panel.fold_button.invoke()
    gui.root.update()
    assert not panel.folded and panel.body.winfo_ismapped()
    panel.fold_button.invoke()
    gui.root.update()
    assert panel.folded and not panel.body.winfo_ismapped() and panel.header.winfo_ismapped()
    _drag(gui)  # a ROI unfolds it again
    gui.root.update()
    assert not panel.folded and panel.body.winfo_ismapped()


def test_the_voxel_tab_shows_the_crosshair_timecourse_next_to_the_roi_tabs(gui):
    ctrl, panel = gui.ctrl, gui.right.timecourse
    _drag(gui)
    panel.voxel.raise_and_focus()  # unfold + select the Voxel tab
    panel.select("voxel")
    gui.root.update()
    assert ctrl._active_roi_id is None and panel.current == "voxel"
    assert gui.pump(lambda: panel.plot._mode == "lines" and "ROI" not in panel.plot._meta.title)
    assert ctrl.rois()[0]["id"] == "R1" and panel.roi_keys() == ["R1"]  # the ROI stays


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
        _drag(gui, (3 + i, 3), (6 + i, 8), new=i > 0)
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
    _drag(gui, (2, 2), (5, 5), new=True)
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
