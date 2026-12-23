"""Viewer 0.6.0b3 T1 to T4: the Timecourse panel's fold handle, real tabs and status line.

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1; clicks go through the real widgets (``event_generate``).

- T1 a slim handle over the whole width folds and unfolds the panel; folded keeps only the handle; a hand-folded
  panel stays folded when an ROI is added
- T2 the tabs are a ttk.Notebook; the close mark deletes, the rest of the tab selects; "+" adds and never stays
  selected; many tabs stay reachable without a wider window; the caption is not shown twice
- T4 after a drag the status line no longer says "Draw ROI2 on a slice view."
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from brkraw_viewer.ui.tabs.viewer.timecourse_panel import TimecoursePanel
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_windows_gui import _drag, click_tab
from test_viewer_b3_ui_gui import tk_root  # noqa: F401  (fixture)


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


class _Gui:
    """The slice of the window fixture ``click_tab`` needs, for a bare panel."""

    def __init__(self, root, panel):
        self.root = root
        self.right = type("R", (), {"timecourse": panel})()


def _panel(root, width=700, height=300, on_delete=None, on_add=None, on_select=None):
    panel = TimecoursePanel(root, on_delete=on_delete, on_add=on_add, on_select=on_select)
    panel.pack(fill="both", expand=True)
    root.geometry(f"{width}x{height}+0+0")
    root.update()
    return panel


# ----- T1 -----


def test_t1_handle_spans_the_width_and_folded_keeps_only_the_handle(tk_root):
    panel = _panel(tk_root)
    assert panel.folded and str(panel.fold_handle.cget("text")) == "\u25b4"
    assert panel.fold_handle.winfo_width() >= panel.winfo_width() - 4  # the whole width
    assert not panel.tabs.winfo_ismapped() and not panel.body.winfo_ismapped()
    texts = [str(w.cget("text")) for w in _walk(panel) if isinstance(w, (ttk.Button, ttk.Label)) and "text" in w.keys()]
    assert not any("Timecourse" in t for t in texts)  # no "> Timecourse" button, no other row
    assert panel.header_height() <= panel.fold_handle.winfo_reqheight() + 4
    assert panel.fold_tip == "Show timecourse"
    panel.fold_handle.invoke()
    tk_root.update()
    assert not panel.folded and panel.tabs.winfo_ismapped() and str(panel.fold_handle.cget("text")) == "\u25be"
    assert panel.fold_tip == "Hide timecourse"
    panel.fold_handle.invoke()
    tk_root.update()
    assert panel.folded and not panel.tabs.winfo_ismapped()


def test_t1_a_panel_folded_by_hand_stays_folded_when_a_roi_is_added(tk_root):
    panel = _panel(tk_root)
    panel.add_roi("R1", label="ROI1", colour="#ff0000")
    tk_root.update()
    assert not panel.folded  # the first ROI unfolds a folded panel
    panel.fold_handle.invoke()
    panel.add_roi("R2", label="ROI2", colour="#00ff00")
    tk_root.update()
    assert panel.folded and panel.roi_keys() == ["R1", "R2"]


def test_t1_the_old_header_click_is_gone(tk_root):
    panel = _panel(tk_root)
    assert not hasattr(panel, "header") and not hasattr(panel, "tab_row") and not hasattr(panel, "add_button")


# ----- T2 -----


def test_t2_tabs_are_a_notebook_and_the_body_hangs_in_it(tk_root):
    panel = _panel(tk_root)
    panel.add_roi("R1", label="ROI1", colour="#ff0000")
    tk_root.update()
    assert isinstance(panel.tabs, ttk.Notebook) and panel.body.master is panel.tabs
    titles = [panel.tabs.tab(t, "text") for t in panel.tabs.tabs()]
    assert titles[0] == "Voxel" and titles[1].startswith("ROI1") and titles[-1] == "+"
    assert panel.body.winfo_rooty() >= panel.tabs.winfo_rooty() + 10  # below the strip, attached to it


def test_t2_click_on_the_label_selects_and_the_mark_deletes(tk_root):
    deleted, selected = [], []
    panel = _panel(tk_root, on_delete=deleted.append, on_select=selected.append)
    panel.add_roi("R1", label="ROI1", colour="#ff0000")
    panel.add_roi("R2", label="ROI2", colour="#00ff00")
    panel.select("R2", notify=False)
    g = _Gui(tk_root, panel)
    click_tab(g, "R1")  # anywhere but the mark
    assert panel.current == "R1" and selected == ["R1"] and deleted == []
    # just left of the mark's own area: still a selection
    left, right, y = panel.tab_box("R2")
    x = right - panel._mark_w - 3
    panel.tabs.event_generate("<ButtonPress-1>", x=x, y=y)
    tk_root.update()
    assert deleted == [] and panel.current == "R2"
    click_tab(g, "R2", mark=True)
    assert deleted == ["R2"]  # the controller removes the page; here only the request is seen
    assert panel.current == "R2"  # the mark's click did not select it first


def test_t2_the_mark_shows_when_the_pointer_is_over_it(tk_root):
    panel = _panel(tk_root)
    panel.add_roi("R1", label="ROI1", colour="#ff0000")
    tk_root.update()
    frame = panel._tabs["R1"]["frame"]
    before = panel.tabs.tab(frame, "text")
    x, y = panel.close_mark_point("R1")
    panel.tabs.event_generate("<Motion>", x=x, y=y)
    tk_root.update()
    assert panel.tabs.tab(frame, "text") != before and str(panel.tabs.cget("cursor")) == "hand2"
    panel.tabs.event_generate("<Motion>", x=panel.tab_box("R1")[0] + 5, y=y)
    tk_root.update()
    assert panel.tabs.tab(frame, "text") == before


def test_t2_the_plus_tab_adds_and_never_stays_selected(tk_root):
    added = []
    panel = _panel(tk_root, on_add=lambda: added.append(1))
    panel.add_roi("R1", label="ROI1", colour="#ff0000")
    panel.select("R1", notify=False)
    click_tab(_Gui(tk_root, panel), "+")
    assert added == [1] and panel.current == "R1"
    assert panel.tabs.select() == str(panel._tabs["R1"]["frame"])
    # a tab added by the controller lands before "+"
    panel.add_roi("R2", label="ROI2", colour="#00ff00")
    assert panel.tabs.tabs()[-1] == str(panel._plus_frame)


def test_t2_many_tabs_stay_reachable_and_the_window_does_not_grow(tk_root):
    panel = _panel(tk_root, width=420)
    for n in range(1, 21):
        panel.add_roi(f"R{n}", label=f"ROI{n}", colour="#ff0000")
    tk_root.update()
    panel.select("R10", notify=False)
    tk_root.update()
    tk_root.update()
    assert tk_root.winfo_width() <= 430  # the strip did not widen the window
    assert panel.tabs.winfo_reqwidth() <= 430
    # the strip fits: the shown tab and the "+" tab are visible
    assert panel.tab_box("R10") is not None and panel.tab_box("R10")[1] < panel.tabs.winfo_width()
    # every tab is reachable with the wheel
    seen = set()
    for _ in range(30):
        panel._step_tab(-1)
    assert panel.current == "voxel"
    for _ in range(25):
        seen.add(panel.current)
        panel._step_tab(1)
    assert seen >= {"voxel"} | {f"R{n}" for n in range(1, 21)}


def test_t2_voxel_and_labels_stay_in_the_row_among_many_tabs(tk_root):
    panel = _panel(tk_root, width=420)
    panel.add_labels(lambda parent, is_shown: ttk.Frame(parent))
    for n in range(1, 21):
        panel.add_roi(f"R{n}", label=f"ROI{n}", colour="#ff0000")
    for chosen in ("R10", "voxel", "R20", "labels"):
        panel.select(chosen, notify=False)
        tk_root.update()
        tk_root.update()
        assert panel.tab_box("voxel") is not None and panel.tab_box("labels") is not None
        assert panel.tab_box(chosen) is not None and panel.tab_box(chosen)[1] < panel.tabs.winfo_width()
        states = [str(panel.tabs.tab(panel._tabs[k]["frame"], "state")) for k in panel.roi_keys()]
        assert panel.hidden_tabs() == states.count("hidden") > 0
    assert tk_root.winfo_width() <= 430


def test_t2_the_caption_is_not_shown_twice(tk_root):
    panel = _panel(tk_root)
    page = panel.add_roi("R1", label="ROI1", colour="#ff0000")
    page.set_title("R1 - rect - z=3 - 84 voxels")
    panel.select("R1", notify=False)
    tk_root.update()
    for w in _walk(panel):
        if isinstance(w, ttk.Label) and "textvariable" in w.keys():
            assert str(w.cget("textvariable")) != str(panel.caption_var)
    assert not any("84 voxels" in str(w.cget("text")) for w in _walk(panel) if isinstance(w, ttk.Label))


# ----- T3 (unchanged interface) -----


def test_t3_the_controller_interface_keeps_its_meaning(tk_root):
    panel = _panel(tk_root)
    for name in ("pages", "add_roi", "remove_page", "select", "roi_keys", "current", "folded", "fold", "unfold", "toggle", "on_fold"):
        assert hasattr(panel, name), name
    folds = []
    panel.on_fold = folds.append
    panel.unfold()
    panel.fold()
    assert folds == [False, True]
    panel.add_roi("R1", label="ROI1", colour="#ff0000")
    panel.remove_page("R1")
    assert panel.roi_keys() == [] and panel.current == "voxel"


def test_t3_selecting_a_tab_selects_the_roi_and_the_other_way_round(gui):
    ctrl, panel = gui.ctrl, gui.right.timecourse
    _drag(gui)
    _drag(gui, (6, 6), (14, 14), new=True)
    gui.root.update()
    assert panel.current == "R2" and ctrl._active_roi_id == "R2"
    click_tab(gui, "R1")
    assert panel.current == "R1" and ctrl._active_roi_id == "R1"
    click_tab(gui, "R2", mark=True)
    assert [r["id"] for r in ctrl.rois()] == ["R1"] and panel.roi_keys() == ["R1"]


# ----- T4 -----


def test_t4_status_after_a_drag_does_not_ask_for_a_drawing(gui):
    panel = gui.right.timecourse
    _drag(gui)
    click_tab(gui, "+")
    assert "Draw ROI2" in gui.win._status_var.get()  # asked until the drag
    gui.stroke((6, 6), (14, 14))
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None and gui.ctrl._roi["id"] == "R2")
    assert "Draw ROI" not in gui.win._status_var.get()
    assert panel.roi_keys() == ["R1", "R2"]


def test_the_panel_leaves_the_shared_notebook_style_alone(tk_root):
    style = ttk.Style(tk_root)
    style.configure("BrkRaw.TNotebook", padding=3)
    style.configure("BrkRaw.TNotebook.Tab", padding=(11, 5))
    before = (str(style.lookup("BrkRaw.TNotebook", "padding")), str(style.lookup("BrkRaw.TNotebook.Tab", "padding")))
    panel = _panel(tk_root)
    after = (str(style.lookup("BrkRaw.TNotebook", "padding")), str(style.lookup("BrkRaw.TNotebook.Tab", "padding")))
    assert before == after
    assert str(panel.tabs.cget("style")) == "Timecourse.BrkRaw.TNotebook"
