"""GUI test of the foldable side panel of the Viewer tab (real ``MainWindow``, Xvfb, BRKRAW_VIEWER_SMOKE=1).

- ``CollapsibleSection`` toggles its body;
- default fold state: Control and ROI tool open, Orientation and Segment tool folded; the ROI tool box fits at 1380x900;
- folding the panel and restoring it keeps widget identity and variable values;
- the ROI tool box and the Layers box still work after a fold / unfold cycle;
- the panel scrolls when the boxes are taller than the window.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import pytest

from brkraw_viewer.ui.components.collapsible import CollapsibleSection
from test_layers_box_gui import _add_image, _listed  # noqa: F401
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _panel(gui):
    gui.root.update()
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def test_section_toggles_its_body(tk_roots):
    root = tk_roots()
    root.deiconify()
    try:
        calls = []
        sec = CollapsibleSection(root, "Demo", expanded=False, on_toggle=calls.append)
        sec.pack()
        ttk.Label(sec.body, text="inside").pack()
        root.update()
        assert sec.title == "Demo" and not sec.expanded and not sec.body.winfo_ismapped()
        assert "Demo" in str(sec.header.cget("text"))
        sec.toggle()
        root.update()
        assert sec.expanded and sec.body.winfo_ismapped()
        sec.header.event_generate("<Button-1>")
        root.update()
        assert not sec.expanded and not sec.body.winfo_ismapped()
        sec.set_expanded(False)  # no change, no callback
        sec.set_expanded(True)
        assert calls == [True, False, True]
    finally:
        tk_roots.destroy(root)


def test_default_fold_state(gui):
    panel = _panel(gui)
    open_now = {name: sec.expanded for name, sec in panel.sections.items()}
    assert open_now == {
        "Control": True, "Orientation": False, "ROI tool": True, "Segment tool": False}
    for name, sec in panel.sections.items():
        assert sec.body.winfo_ismapped() == open_now[name], name
    assert panel.panel_open
    # the whole ROI tool box is visible without scrolling in a 1380x900 window
    gui.win.winfo_toplevel().geometry("1380x900+0+0")
    gui.pump(lambda: panel._canvas.winfo_height() > 300)
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()
    box = panel.tool_box
    cut = (box.winfo_rooty() + box.winfo_height()) - (panel._canvas.winfo_rooty() + panel._canvas.winfo_height())
    assert cut <= 0, f"ROI tool box is cut by {cut} px"


def test_each_section_toggles(gui):
    panel = _panel(gui)
    for name, sec in panel.sections.items():
        before = sec.expanded
        sec.toggle()
        gui.root.update()
        assert sec.body.winfo_ismapped() == (not before), name
        sec.toggle()
        gui.root.update()
        assert sec.body.winfo_ismapped() == before, name


def test_panel_collapse_restore_keeps_widgets_and_values(gui):
    panel = _panel(gui)
    views = [gui.views[k] for k in ("xz", "xy", "zy")]
    wide = gui.views["xy"].winfo_width()
    tool_box, layers_box = panel.tool_box, panel.layers_box
    zoom_scale, crosshair = panel._zoom_scale, panel._crosshair_var
    panel._zoom_entry_var.set("2.50")
    crosshair.set(False)
    panel.sections["Control"].set_expanded(True)
    panel.set_panel_open(False)
    gui.root.update()
    assert not panel.panel_open and not panel._wrap.winfo_ismapped()
    assert panel.winfo_width() < 60
    assert gui.pump(lambda: gui.views["xy"].winfo_width() > wide)  # the views take the freed width
    panel.set_panel_open(True)
    gui.root.update()
    assert panel.panel_open and panel._wrap.winfo_ismapped()
    assert panel.tool_box is tool_box and panel.layers_box is layers_box and panel._zoom_scale is zoom_scale
    assert [gui.views[k] for k in ("xz", "xy", "zy")] == views
    assert panel._zoom_entry_var.get() == "2.50" and crosshair.get() is False
    assert panel.sections["Control"].expanded


def test_roi_tool_and_layers_work_after_fold_cycle(gui):
    panel = _panel(gui)
    panel.sections["ROI tool"].toggle()
    panel.set_panel_open(False)
    panel.set_panel_open(True)
    panel.sections["ROI tool"].toggle()
    gui.root.update()
    gui.box.set_mode("selection")
    gui.root.update()
    assert gui.box.mode == "selection"
    gui.box.tool_buttons["crosshair"].invoke()
    assert gui.box.mode == "crosshair"
    before = _listed(gui)
    lid = _add_image(gui)
    assert _listed(gui)[0] == lid and len(_listed(gui)) == len(before) + 1


def test_panel_scrolls_when_boxes_overflow(gui):
    panel = _panel(gui)
    for sec in panel.sections.values():
        sec.set_expanded(True)
    gui.win.winfo_toplevel().geometry("1100x520")
    gui.pump(lambda: panel._canvas.winfo_height() < panel._inner.winfo_reqheight())
    assert panel._inner.winfo_reqheight() > panel._canvas.winfo_height()
    assert panel._canvas.yview()[1] < 1.0
    assert panel._scroll.winfo_ismapped()
    panel._canvas.yview_scroll(3, "units")
    gui.root.update()
    assert panel._canvas.yview()[0] > 0.0


def test_fold_runs_the_viewport_refit(gui):
    panel = _panel(gui)
    right = gui.win.tabs.get_tab("Viewer")._tab_instance.right
    calls = []
    right._callbacks = type("CB", (), {"on_viewer_resize": staticmethod(lambda: calls.append(1))})()

    def _settle():
        gui.root.update()
        gui.root.after(150, gui.root.quit)
        gui.root.mainloop()
        gui.root.update()

    panel.sections["Control"].toggle()
    _settle()
    assert len(calls) >= 1
    panel.toggle_panel()
    _settle()
    assert len(calls) >= 2
    panel.toggle_panel()
    _settle()
    assert len(calls) >= 3


def test_layers_pinned_below_scroll_region(gui):
    panel = _panel(gui)
    assert "Layers" not in panel.sections
    assert panel.layers_frame.winfo_ismapped()
    assert panel.layers_box.winfo_ismapped()
    # outside the scrolling inner frame, below the canvas
    w = panel.layers_box
    while w is not None and w is not panel._inner and w is not panel:
        w = w.master
    assert w is panel
    gui.root.update()
    assert panel.layers_frame.winfo_rooty() >= panel._canvas.winfo_rooty() + panel._canvas.winfo_height()
    # stays put at a small window height with every section open
    for sec in panel.sections.values():
        sec.set_expanded(True)
    gui.win.winfo_toplevel().geometry("1100x420")
    gui.pump(lambda: panel._canvas.winfo_height() < panel._inner.winfo_reqheight())
    gui.root.update()
    assert panel.layers_frame.winfo_ismapped()
    assert panel.layers_frame.winfo_rooty() >= panel._canvas.winfo_rooty() + panel._canvas.winfo_height()


def _fit_check(panel, root):
    for name, sec in panel.sections.items():
        sec_w = sec.winfo_width()
        for child in sec.body.winfo_children():
            assert child.winfo_reqwidth() <= sec_w, (name, child, child.winfo_reqwidth(), sec_w)
    assert panel.layers_frame.winfo_reqwidth() <= panel.winfo_width()
    # the width belongs to the user: a section wider than the panel is clipped with a horizontal scrollbar
    assert panel._inner.winfo_reqwidth() <= panel._canvas.winfo_width() or panel._hscroll.winfo_ismapped()
    assert panel._inner.winfo_width() >= panel._inner.winfo_reqwidth()


def test_section_order_and_layers_pinned(gui):
    panel = _panel(gui)
    assert list(panel.sections) == ["Control", "Orientation", "ROI tool", "Segment tool"]
    rows = [int(sec.grid_info()["row"]) for sec in panel.sections.values()]
    assert rows == sorted(rows)
    # Layers sits below the scrolling sections, outside the scroll region
    assert panel.layers_frame.master is panel._wrap
    assert int(panel.layers_frame.grid_info()["row"]) > int(panel._canvas.grid_info()["row"])


def test_children_fit_section_width_default_and_1280x800(gui):
    panel = _panel(gui)
    for sec in panel.sections.values():
        sec.set_expanded(True)
    gui.root.update()
    _fit_check(panel, gui.root)
    gui.win.winfo_toplevel().geometry("1280x800+0+0")
    gui.root.update()
    gui.root.update_idletasks()
    _fit_check(panel, gui.root)


def test_row_buttons_share_one_width(gui):
    panel = _panel(gui)
    lb = panel.layers_box
    widths = {str(b.cget("width")) for b in (lb.new_button, lb.up_button, lb.down_button, lb.delete_button)}
    assert len(widths) == 1


def test_control_is_first_and_open_at_the_start(gui):
    panel = _panel(gui)
    gui.root.update()
    first = next(iter(panel.sections))
    assert first == "Control" and panel.sections["Control"].expanded
    check = panel.direction_labels_check
    assert check.winfo_ismapped() and check.winfo_viewable()
    ys = [panel.sections[n].winfo_rooty() for n in panel.sections]
    assert ys == sorted(ys)
