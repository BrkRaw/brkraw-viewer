"""GUI tests of the resizable right panel of the Viewer tab (real ``MainWindow``, Xvfb, BRKRAW_VIEWER_SMOKE=1).

- the panel width is owned by the user: unfolding a section never changes it; a sash (by code or by
  mouse events) sets it within 260 px and what leaves the image area 480 px; close/open restores it; it
  round-trips through the viewer settings; a double-click on the sash resets it;
- a horizontal sash splits the scrolling tools from the Layers box; moving it changes the Layers height
  within the Layers minimum;
- section layouts: one shared label column, one right-aligned row of equal-width buttons, a Zoom slider
  that stretches on the Zoom row.
"""

from __future__ import annotations

import pytest
from tkinter import ttk

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.ui.tabs.viewer.layout import MIN_PANEL_WIDTH
from brkraw_viewer.ui.tabs.viewer.top_panel import ViewerTopPanel
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _panel(gui):
    gui.root.update()
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def _settle(gui, panel=None):
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()


def _expand_all(gui, panel):
    for sec in panel.sections.values():
        sec.set_expanded(True)
    _settle(gui)


def test_unfolding_a_section_leaves_the_width_unchanged(gui):
    panel = _panel(gui)
    width = panel.winfo_width()
    assert width >= MIN_PANEL_WIDTH
    for name in ("Segment tool", "Control"):
        panel.sections[name].set_expanded(True)
        _settle(gui)
        assert panel.winfo_width() == width, name
    for sec in panel.sections.values():
        sec.set_expanded(False)
    _settle(gui)
    assert panel.winfo_width() == width


def test_wide_section_is_clipped_with_a_horizontal_scrollbar(gui):
    panel = _panel(gui)
    panel.set_panel_width(MIN_PANEL_WIDTH, save=False)
    _expand_all(gui, panel)
    assert panel.winfo_width() == MIN_PANEL_WIDTH
    need, have = panel._inner.winfo_reqwidth(), panel._canvas.winfo_width()
    assert need <= have or panel._hscroll.winfo_ismapped()
    panel.set_panel_width(panel.default_width() + 200, save=False)
    _settle(gui)
    assert panel._inner.winfo_width() >= panel._inner.winfo_reqwidth()
    assert panel._inner.winfo_width() >= panel._canvas.winfo_width() - 1  # the contents fill the panel


def test_sash_by_code_sets_the_width_within_limits(gui):
    panel = _panel(gui)
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    assert panel._hsash.winfo_ismapped()
    panel.set_panel_width(420, save=False)
    _settle(gui)
    assert panel.winfo_width() == 420
    panel.set_panel_width(50, save=False)
    _settle(gui)
    assert panel.winfo_width() == MIN_PANEL_WIDTH
    panel.set_panel_width(5000, save=False)
    _settle(gui)
    assert panel.winfo_width() == panel._max_width() < 5000
    assert tab.right.winfo_width() >= panel.MIN_VIEWPORT_WIDTH - 20


def test_sash_drag_with_the_mouse(gui):
    panel = _panel(gui)
    panel.set_panel_width(400, save=False)
    _settle(gui)
    assert str(panel._hsash.cget("cursor")) == "sb_h_double_arrow"
    sash = panel._hsash
    sash.event_generate("<ButtonPress-1>", x=2, y=10, rootx=1000, rooty=300)
    sash.event_generate("<B1-Motion>", x=2, y=10, rootx=950, rooty=300, state=0x100)  # left: wider
    _settle(gui)
    assert panel.winfo_width() == 450
    sash.event_generate("<ButtonRelease-1>", x=2, y=10, rootx=950, rooty=300)
    _settle(gui)
    assert panel.winfo_width() == 450


def test_close_then_open_restores_the_width(gui):
    panel = _panel(gui)
    panel.set_panel_width(430, save=False)
    _settle(gui)
    panel.set_panel_open(False)
    _settle(gui)
    assert panel.winfo_width() < 60 and not panel._hsash.winfo_ismapped()
    panel.set_panel_open(True)
    _settle(gui)
    assert panel.winfo_width() == 430 and panel._hsash.winfo_ismapped()


def test_width_round_trips_through_the_settings(gui, monkeypatch):
    saved = []
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: saved.append(cfg))
    panel = _panel(gui)
    panel.set_panel_width(400)
    panel.set_layers_height(panel.layers_min_height() + 30)
    assert saved and saved[-1]["ui"]["viewer_panel"]["width"] == 400
    assert saved[-1]["ui"]["viewer_panel"]["layers_height"] == panel.layers_min_height() + 30
    assert gui.ctrl.viewer_ui_prefs()["width"] == 400
    other = ViewerTopPanel(gui.root, callbacks=gui.ctrl)  # the next start reads the saved width
    other.place(x=0, y=0)
    _settle(gui)
    assert other.panel_width() == 400 and other.winfo_width() == 400
    assert other._layers_height == panel.layers_min_height() + 30
    other.destroy()


def test_double_click_on_the_sash_resets_the_width(gui, monkeypatch):
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: None)
    panel = _panel(gui)
    default = panel.default_width()
    panel.set_panel_width(default + 120, save=False)
    _settle(gui)
    assert panel.winfo_width() != default
    panel._on_hsash_reset()
    _settle(gui)
    assert panel.winfo_width() == default and panel._width is None


def test_vertical_sash_between_tools_and_layers(gui):
    panel = _panel(gui)
    assert panel._vsash.winfo_ismapped()
    assert str(panel._vsash.cget("cursor")) == "sb_v_double_arrow"
    tools_bottom = panel._tools.winfo_rooty() + panel._tools.winfo_height()
    assert tools_bottom <= panel._vsash.winfo_rooty()
    assert panel._vsash.winfo_rooty() + panel._vsash.winfo_height() <= panel.layers_frame.winfo_rooty()
    low = panel.layers_min_height()
    assert panel.layers_frame.winfo_height() >= low
    panel.set_layers_height(low + 80, save=False)
    _settle(gui)
    assert panel.layers_frame.winfo_height() == low + 80
    panel.set_layers_height(5, save=False)  # not below what Layers needs
    _settle(gui)
    assert panel.layers_frame.winfo_height() == low
    sash = panel._vsash
    sash.event_generate("<ButtonPress-1>", x=10, y=2, rootx=1000, rooty=500)
    sash.event_generate("<B1-Motion>", x=10, y=2, rootx=1000, rooty=470, state=0x100)  # up: taller Layers
    _settle(gui)
    assert panel.layers_frame.winfo_height() == low + 30
    sash.event_generate("<ButtonRelease-1>", x=10, y=2, rootx=1000, rooty=470)


def _col0_width(frame) -> int:
    return int(frame.grid_bbox(0, 0)[2])


def test_one_shared_label_column(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    gui.win.orientation.set_expanded(True)
    _settle(gui)
    frames = [gui.win.orientation.frame, panel.tool_box, panel.segment_box.paint.frame, panel.control_frame]
    widths = [_col0_width(f) for f in frames]
    assert len(set(widths)) == 1 and widths[0] > 20, widths


def _row_of(widgets):
    return {int(w.grid_info()["row"]) for w in widgets}, {w.winfo_y() for w in widgets}


def test_segment_buttons_one_right_aligned_row_of_equal_width(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    seg = panel.segment_box
    buttons = [seg.paint.add_button, seg.paint.remove_button, seg.paint.rename_button, seg.plot_button, seg.paint._import, seg.paint._save]
    rows, ys = _row_of(buttons)
    assert len(rows) == 1 and len(ys) == 1
    assert len({b.winfo_width() for b in buttons}) == 1
    bar = seg.paint.bar
    assert bar.winfo_width() - (buttons[-1].winfo_x() + buttons[-1].winfo_width()) <= 1
    assert buttons[0].winfo_x() > 0 or bar.winfo_width() <= sum(b.winfo_width() for b in buttons) + 20
    # the table is the full width and sits above the buttons
    table = seg.paint.table
    assert table.winfo_rooty() + table.winfo_height() <= bar.winfo_rooty()
    assert int(table.cget("height")) == 5


def test_roi_and_orientation_buttons_right_aligned(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    gui.win.orientation.set_expanded(True)
    _settle(gui)
    for button in (panel.tool_box.delete_button, gui.win.orientation._reset_button):
        row = button.master
        assert row.winfo_width() - (button.winfo_x() + button.winfo_width()) <= 1, button
    assert not hasattr(panel.tool_box, "plot_button")
    assert int(panel.tool_box.tree.cget("height")) == 4


def test_roi_tools_and_plot_share_one_row(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    box = panel.tool_box
    _settle(gui)
    ys = {b.winfo_rooty() for b in (*box.tool_buttons.values(), box.delete_button)}
    assert max(ys) - min(ys) <= 2


def test_reset_sits_on_the_flip_row(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    gui.win.orientation.set_expanded(True)
    _settle(gui)
    reset = gui.win.orientation._reset_button
    flips = [w for w in reset.master.winfo_children() if isinstance(w, ttk.Checkbutton)]
    assert [str(w.cget("text")) for w in flips] == ["X", "Y", "Z"]
    assert reset.master is flips[0].master  # the Flip row holds the three checks and RESET
    assert reset.winfo_rootx() > max(w.winfo_rootx() for w in flips)  # RESET at the right end
    assert abs(reset.winfo_rooty() - flips[0].winfo_rooty()) <= 8
    assert int(reset.master.grid_info()["row"]) == 3  # no separate button row below Flip
    assert gui.win.orientation.frame.grid_slaves(row=4) == []  # Direction labels moved to Control (WI-0673)
    assert panel.direction_labels_check.master is panel.control_frame
    assert int(panel.direction_labels_check.grid_info()["row"]) == 1
    assert int(panel._zoom_entry.master.grid_info()["row"]) == 2


def test_zoom_slider_sits_on_the_zoom_row_and_stretches(gui):
    panel = _panel(gui)
    panel.sections["Control"].set_expanded(True)
    _settle(gui)
    entry, scale = panel._zoom_entry, panel._zoom_scale
    assert int(entry.cget("width")) == 6
    assert int(entry.grid_info()["row"]) == int(scale.grid_info()["row"])
    assert abs(entry.winfo_rooty() + entry.winfo_height() // 2 - scale.winfo_rooty() - scale.winfo_height() // 2) <= 12
    zoom_box = scale.master
    assert int(zoom_box.grid_columnconfigure(0)["weight"]) == 1
    sticky = str(scale.grid_info()["sticky"])
    assert "e" in sticky and "w" in sticky
    assert scale.winfo_rootx() + scale.winfo_width() <= entry.winfo_rootx() + 1  # the field is at the right end
    assert entry.winfo_x() + entry.winfo_width() >= zoom_box.winfo_width() - 2
    assert scale.winfo_width() > entry.winfo_width()
    # the RGB indicator is hidden until the data is RGB
    assert not panel._rgb_check.winfo_ismapped()


def test_sections_are_framed_cards(gui):
    panel = _panel(gui)
    for name, sec in panel.sections.items():
        assert sec.header.master is sec, name  # the header sits inside the card's border
        assert str(sec.winfo_class()) == "TLabelframe", name
    sec = panel.sections["Control"]
    sec.set_expanded(False)
    _settle(gui)
    assert sec.header.winfo_ismapped() and sec.header.winfo_rooty() >= sec.winfo_rooty()


# ---- compact default width and icon buttons (WI-0246) ----


def test_default_width_is_compact_and_fits_all_sections_open(gui):
    from brkraw_viewer.ui.tabs.viewer.layout import DEFAULT_PANEL_WIDTH, scaled

    panel = _panel(gui)
    _expand_all(gui, panel)
    want = panel.default_width()
    assert want >= max(scaled(panel, DEFAULT_PANEL_WIDTH), MIN_PANEL_WIDTH)
    if float(panel.tk.call("tk", "scaling")) <= 96.0 / 72.0 + 0.01:
        assert panel.default_width() <= 360
    assert panel.reset_panel_width() == panel.default_width()
    _settle(gui)
    assert panel.winfo_width() == want


@pytest.mark.parametrize("size", ["1380x900", "1920x1080"])
def test_no_horizontal_bar_at_the_start_width(gui, size):
    from test_control_box_layout_gui import _add_image, _select

    gui.root.geometry(size)
    panel = _panel(gui)
    _settle(gui)
    _select(gui, _add_image(gui, "img"))
    panel.reset_panel_width()
    _expand_all(gui, panel)
    _settle(gui)
    assert not panel._hscroll.winfo_ismapped()
    assert panel._inner.winfo_reqwidth() <= panel._canvas.winfo_width()


def test_each_section_requests_no_more_than_the_default_width(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    for name, sec in panel.sections.items():
        assert sec.body.winfo_reqwidth() <= panel.default_width(), name
    assert panel.layers_box.winfo_reqwidth() <= panel.default_width()


def test_saved_width_is_honored_and_an_overwide_one_is_replaced(gui, monkeypatch):
    saved = []
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: saved.append(cfg))
    panel = _panel(gui)
    panel.set_panel_width(420)
    other = ViewerTopPanel(gui.root, callbacks=gui.ctrl)
    other.place(x=0, y=0)
    _settle(gui)
    assert other.winfo_width() == 420
    other._width = int(0.8 * gui.root.winfo_width()) + 100  # wider than 60 % of the window
    other._saved_checked = False
    other._check_saved_width()
    assert other._width is None
    other.destroy()


def test_tool_buttons_are_icons_with_tooltips(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)
    seg, roi = panel.segment_box, panel.tool_box
    names = {
        "Add": seg.paint.add_button, "Remove": seg.paint.remove_button, "Rename": seg.paint.rename_button,
        "Plot": seg.plot_button, "Import labels...": seg.paint._import, "Save label...": seg.paint._save,
        "Undo": seg.paint._undo_btn, "Delete ROI": roi.delete_button,
    }
    for name, btn in names.items():
        assert str(btn.cget("compound")) == "image", name
        assert btn.cget("image"), name
        assert str(btn.cget("text")), name
        assert getattr(btn, "tooltip", None) is not None, name
    row = [seg.paint.add_button, seg.paint.remove_button, seg.paint.rename_button, seg.plot_button,
           seg.paint._import, seg.paint._save]
    assert len({b.winfo_y() for b in row}) == 1
    assert len({b.winfo_width() for b in row}) == 1
    bar = seg.paint.bar
    assert bar.winfo_width() - (row[-1].winfo_x() + row[-1].winfo_width()) <= 1


def test_reset_button_still_calls_the_subject_reset(gui, monkeypatch):
    _panel(gui)
    calls = []
    monkeypatch.setattr(gui.ctrl, "on_viewer_subject_reset", lambda: calls.append(1), raising=False)
    gui.win.orientation._reset_button.invoke()
    assert calls == [1]


def test_each_section_stays_within_default_width_with_larger_fonts(gui):
    import tkinter.font as tkfont

    families = set(tkfont.families())
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        font = tkfont.nametofont(name)
        font.configure(size=abs(int(font.cget("size"))) + 3)
        if "DejaVu Sans" in families:
            font.configure(family="DejaVu Sans")
    panel = _panel(gui)
    _expand_all(gui, panel)
    _settle(gui)
    for name, sec in panel.sections.items():
        assert sec.body.winfo_reqwidth() <= panel.default_width(), name
def test_layer_card_fills_the_control_frame_width(gui):
    panel = _panel(gui)
    _expand_all(gui, panel)

    def _check():
        _settle(gui)
        frame = panel.control_frame
        raw = frame.tk.splitlist(frame.cget("padding"))
        pad = [float(frame.winfo_fpixels(str(p))) for p in raw]
        inner = panel.control_frame.winfo_width() - 2 * int(pad[0])
        assert abs(panel.layer_style_frame.winfo_width() - inner) <= 2
        for entry in (panel.layers_box.min_entry, panel.layers_box.max_entry):
            assert entry.winfo_width() > 60

    _check()
    panel.set_panel_width(panel.panel_width() + 120, save=False)
    _check()
