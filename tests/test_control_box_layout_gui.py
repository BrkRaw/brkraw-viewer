"""The tighter Control box (notes/G-beta/viewer-b3-control.md, C1 to C7).

Same set-up as tests/test_paint_tool_gui.py (a real ``MainWindow`` on a 4D phantom). Runs only with a
display and BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.core.window import WINDOW_PRESETS
from brkraw_viewer.ui.tabs.viewer import layers_box, top_panel
from brkraw_viewer.ui.tabs.viewer.layout import MIN_PANEL_WIDTH
from test_paint_tool_gui import _Scan, gui  # noqa: F401  (fixture: window on a 4D phantom)


def _panel(gui):
    gui.root.update()
    panel = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    panel.sections["Control"].set_expanded(True)
    _settle(gui)
    return panel


def _settle(gui, n=6):
    for _ in range(n):
        gui.root.update_idletasks()
        gui.root.update()


def _right(w) -> int:
    return w.winfo_rootx() + w.winfo_width()


def _mid(w) -> int:
    return w.winfo_rooty() + w.winfo_height() // 2


def _add_image(gui, name="img"):
    grid = gui.ctrl._display_grid()
    data = np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape)
    lid = gui.ctrl._add_array_layer(data, grid.affine, name=name)
    gui.root.update()
    return lid


def _select(gui, layer_id):
    gui.layers.tree.selection_set(layer_id)
    gui.root.update()
    assert gui.layers.selected_layer == layer_id


def _crosshair_widgets(panel):
    return [panel._ch_check, panel._ch_swatch, panel._ch_style, panel._ch_width, panel._ch_gap]


# ----- C1 -----

def test_crosshair_settings_are_on_one_line_in_order(gui):
    panel = _panel(gui)
    widgets = _crosshair_widgets(panel)
    assert all(w.winfo_ismapped() for w in widgets)
    ys = [_mid(w) for w in widgets]
    assert max(ys) - min(ys) <= 6, ys
    xs = [w.winfo_rootx() for w in widgets]
    assert xs == sorted(xs) and len(set(xs)) == len(xs)
    assert panel._ch_gap.cget("text") == "Gap"
    assert _right(panel._checks_row) <= _right(panel.control_frame)
    assert _right(widgets[-1]) <= _right(panel.control_frame)
    # nothing is stretched: the line ends well before the right edge of the box
    assert _right(panel._checks_row) < _right(panel.control_frame) - 20


def test_crosshair_swatch_is_a_small_square_and_combos_are_narrow(gui):
    panel = _panel(gui)
    sw, style = panel._ch_swatch, panel._ch_style
    assert sw.winfo_width() <= sw.winfo_height()
    assert abs(sw.winfo_height() - style.winfo_height()) <= 6
    assert int(style.cget("width")) == max(len(v) for v in ("solid", "dashed", "dotted"))
    assert int(panel._ch_width.cget("width")) == 1
    assert tuple(style.cget("values")) == ("solid", "dashed", "dotted")


def test_crosshair_tooltips(gui):
    panel = _panel(gui)
    by_widget = {t.widget: t.text for t in panel._ch_tips}
    assert by_widget == {
        panel._ch_swatch: "Crosshair color",
        panel._ch_style: "Line style",
        panel._ch_width: "Line width in pixels",
        panel._ch_gap: "Leave the center of the crosshair open",
    }


# ----- C2 -----

def test_settings_follow_the_crosshair_check(gui):
    panel = _panel(gui)
    style_before = panel.crosshair_style()

    def states():
        return (
            str(panel._ch_swatch.cget("state")),
            str(panel._ch_style.cget("state")),
            str(panel._ch_width.cget("state")),
            str(panel._ch_gap.cget("state")),
        )

    assert panel._crosshair_var.get() is True  # the start state
    assert states() == ("normal", "readonly", "readonly", "normal")
    panel._crosshair_var.set(False)  # as the controller or the API does
    assert states() == ("disabled", "disabled", "disabled", "disabled")
    assert panel.crosshair_style() == style_before
    panel.set_controls_enabled(True)  # a general enable does not wake them
    assert states() == ("disabled", "disabled", "disabled", "disabled")
    panel._ch_check.invoke()
    assert states() == ("normal", "readonly", "readonly", "normal")
    assert panel.crosshair_style() == style_before


# ----- C3 -----

def test_direction_labels_and_rgb_share_a_line(gui):
    panel = _panel(gui)
    assert not panel._rgb_check.winfo_ismapped()  # the phantom is not RGB
    panel.set_rgb_state(enabled=True, active=False)
    _settle(gui)
    d, r = panel.direction_labels_check, panel._rgb_check
    assert r.winfo_ismapped()
    assert abs(_mid(d) - _mid(r)) <= 4
    assert d.winfo_rootx() < r.winfo_rootx()
    assert _right(r) >= _right(panel.control_frame) - 12  # at the right
    assert d.winfo_rootx() <= panel.control_frame.winfo_rootx() + 12  # at the left
    panel.set_rgb_state(enabled=False, active=False)
    _settle(gui)
    assert not r.winfo_ismapped()


# ----- C4 -----

def test_zoom_row(gui):
    panel = _panel(gui)
    entry, scale = panel._zoom_entry, panel._zoom_scale
    assert int(entry.cget("width")) == 6, "the zoom field is not 6 characters wide"
    assert int(entry.grid_info()["row"]) == int(scale.grid_info()["row"]), "slider and field are on two rows"
    assert abs(entry.winfo_rooty() + entry.winfo_height() // 2
               - scale.winfo_rooty() - scale.winfo_height() // 2) <= 12, "slider and field are not level"
    zoom_box = scale.master
    assert int(zoom_box.grid_columnconfigure(0)["weight"]) == 1, "the slider column does not grow"
    sticky = str(scale.grid_info()["sticky"])
    assert "e" in sticky and "w" in sticky, f"the slider does not stretch: sticky {sticky!r}"
    assert scale.winfo_rootx() + scale.winfo_width() <= entry.winfo_rootx() + 1, "the field is not right of the slider"
    assert entry.winfo_x() + entry.winfo_width() >= zoom_box.winfo_width() - 2, "the field is not at the right end"
    assert scale.winfo_width() > entry.winfo_width(), "the slider is not wider than the field"
    assert scale.winfo_width() > 3 * entry.winfo_width() or scale.winfo_width() > 80, "the slider is too short"
    assert not panel._rgb_check.winfo_ismapped(), "the RGB box shows without RGB data"
    gui.root.focus_force()
    entry.focus_force()
    gui.root.update()
    panel._zoom_entry_var.set("2.5")
    entry.event_generate("<Return>")
    _settle(gui)
    assert float(scale.get()) == pytest.approx(2.5), "a typed zoom does not move the slider"
    scale.set(3.0)
    _settle(gui, 10)
    assert panel._zoom_entry_var.get() == "3.00", "the field does not follow the slider"


# ----- C5 -----

def test_opacity_field_empty_and_disabled_without_a_layer(gui):
    panel = _panel(gui)
    box = gui.layers
    box._selected = None
    box._refresh_opacity()
    _settle(gui)
    entry = box.opacity_entry
    assert entry.winfo_ismapped()  # visible
    assert str(entry.cget("state")) == "disabled"
    assert box.opacity_text_var.get() == ""
    assert int(entry.cget("width")) == int(panel._zoom_entry.cget("width")) == 6
    panel.set_controls_enabled(True)  # a general enable does not wake it
    assert str(entry.cget("state")) == "disabled"


def test_opacity_field_types_and_follows_the_slider(gui):
    panel = _panel(gui)
    box, ctrl = gui.layers, gui.ctrl
    img = _add_image(gui, "img")
    _select(gui, img)
    entry = box.opacity_entry
    assert str(entry.cget("state")) == "normal"
    assert box.opacity_text_var.get() == "100 %"

    def type_in(text):
        gui.root.focus_force()
        entry.focus_force()
        gui.root.update()
        box.opacity_text_var.set(text)
        entry.event_generate("<Return>")
        gui.root.update()

    type_in("40")
    assert ctrl._layers.get(img).alpha == pytest.approx(0.4)
    assert box.opacity_text_var.get() == "40 %" and float(box.opacity_var.get()) == pytest.approx(40.0)
    type_in("60 %")
    assert ctrl._layers.get(img).alpha == pytest.approx(0.6)
    type_in("40%")
    assert ctrl._layers.get(img).alpha == pytest.approx(0.4)
    type_in("abc")  # the present value comes back
    assert ctrl._layers.get(img).alpha == pytest.approx(0.4)
    assert box.opacity_text_var.get() == "40 %"
    type_in("150")  # limited to 100
    assert ctrl._layers.get(img).alpha == pytest.approx(1.0)
    assert box.opacity_text_var.get() == "100 %"
    box.opacity_text_var.set("25")  # focus out takes it too
    entry.event_generate("<FocusOut>")
    gui.root.update()
    assert ctrl._layers.get(img).alpha == pytest.approx(0.25)
    box.opacity_scale.set(30)  # slider and field agree
    box._on_opacity_move()
    box._flush_opacity()
    gui.root.update()
    assert box.opacity_text_var.get() == "30 %"
    assert ctrl._layers.get(img).alpha == pytest.approx(0.3)


def test_redraw_does_not_overwrite_typing(gui, monkeypatch):
    _panel(gui)
    box = gui.layers
    img = _add_image(gui, "img")
    _select(gui, img)
    monkeypatch.setattr(box, "focus_get", lambda: box.opacity_entry)
    box.opacity_text_var.set("7")
    box._refresh_opacity()
    assert box.opacity_text_var.get() == "7"
    monkeypatch.setattr(box, "focus_get", lambda: None)
    box._refresh_opacity()
    assert box.opacity_text_var.get() == "100 %"


def test_opacity_and_zoom_sliders_end_at_the_same_x(gui):
    panel = _panel(gui)
    box = gui.layers
    _select(gui, _add_image(gui, "img"))
    _settle(gui, 10)
    assert box.opacity_scale.winfo_ismapped()
    assert abs(_right(box.opacity_scale) - _right(panel._zoom_scale)) <= 2
    assert abs(_right(box.opacity_entry) - _right(panel._zoom_entry)) <= 2


def _assert_slider_ends_together(gui, panel):
    _settle(gui, 10)
    scale, zoom = gui.layers.opacity_scale, panel._zoom_scale
    assert scale.winfo_ismapped() and zoom.winfo_ismapped()
    assert abs(_right(scale) - _right(zoom)) <= 2, (_right(scale), _right(zoom), panel._zoom_inset)


@pytest.fixture
def dense_layout(monkeypatch):
    """The tighter layout of large fonts; request it before ``gui`` so the window is built with it."""
    for module in (top_panel, layers_box):
        monkeypatch.setattr(module, "compact", lambda _widget: True)


def test_slider_ends_in_the_dense_layout(dense_layout, gui):
    panel = _panel(gui)
    _select(gui, _add_image(gui, "img"))
    _assert_slider_ends_together(gui, panel)


def test_slider_ends_follow_a_narrow_and_a_wide_panel(gui):
    panel = _panel(gui)
    _select(gui, _add_image(gui, "img"))
    start = panel.panel_width()
    for width in (MIN_PANEL_WIDTH, start + 160, start):
        panel.set_panel_width(width, save=False)
        _assert_slider_ends_together(gui, panel)


# ----- C6 -----

def test_auto_row_combo_takes_the_width_button_at_the_right_end(gui):
    panel = _panel(gui)
    box = gui.layers
    _select(gui, _add_image(gui, "img"))
    _settle(gui)
    combo, auto = box.preset_combo, box.auto_button
    assert combo.winfo_ismapped() and auto.winfo_ismapped()
    row = combo.master
    assert auto.master is row
    assert _right(auto) >= _right(row) - 2
    assert combo.winfo_width() > auto.winfo_width()
    assert _right(combo) <= auto.winfo_rootx() + 1


# ----- C7 -----

def test_narrow_panel_wraps_gap_and_comes_back(gui):
    panel = _panel(gui)
    box = gui.layers
    _select(gui, _add_image(gui, "img"))
    wide_width = panel.panel_width()
    calls = []
    orig = panel._ch_gap.grid_configure
    panel._ch_gap.grid_configure = lambda *a, **k: (calls.append(k), orig(*a, **k))[1]
    try:
        panel.set_panel_width(MIN_PANEL_WIDTH, save=False)
        _settle(gui, 10)
        gap, sw, chk = panel._ch_gap, panel._ch_swatch, panel._ch_check
        assert gap.winfo_rooty() >= chk.winfo_rooty() + chk.winfo_height() - 2  # a second line
        assert abs(gap.winfo_rootx() - sw.winfo_rootx()) <= 8  # under the color button
        limit = _right(panel.control_frame)
        for w in _crosshair_widgets(panel) + [panel.direction_labels_check, panel._zoom_entry,
                                              box.opacity_entry, box.auto_button, box.preset_combo]:
            assert w.winfo_ismapped()
            assert _right(w) <= limit + 1, (w, _right(w), limit)
        assert panel._inner.winfo_reqwidth() <= panel._canvas.winfo_width() or panel._hscroll.winfo_ismapped()  # what does not fit is reached by the scroll bar
        n = len(calls)
        _settle(gui, 10)  # a pass that changes nothing starts nothing
        assert len(calls) == n
        panel.set_panel_width(wide_width, save=False)
        _settle(gui, 10)
        assert abs(_mid(gap) - _mid(chk)) <= 6  # back on the first line
        n = len(calls)
        _settle(gui, 10)
        assert len(calls) == n
    finally:
        del panel._ch_gap.grid_configure


def _two_layers(gui):
    a = _add_image(gui, "a")
    b = _add_image(gui, "b")
    _select(gui, a)
    return a, b


def test_typed_opacity_goes_to_its_own_layer_on_selection_change(gui):
    _panel(gui)
    box, ctrl = gui.layers, gui.ctrl
    a, b = _two_layers(gui)
    b_before = ctrl._layers.get(b).alpha
    box.opacity_text_var.set("40")
    _select(gui, b)  # no FocusOut before the selection changes
    assert ctrl._layers.get(a).alpha == pytest.approx(0.4)
    assert ctrl._layers.get(b).alpha == pytest.approx(b_before)
    assert box.opacity_text_var.get() == f"{round(b_before * 100)} %"
    box.opacity_entry.event_generate("<FocusOut>")  # the late FocusOut changes nothing
    gui.root.update()
    assert ctrl._layers.get(a).alpha == pytest.approx(0.4)
    assert ctrl._layers.get(b).alpha == pytest.approx(b_before)
    assert box.opacity_text_var.get() == f"{round(b_before * 100)} %"


def test_invalid_typed_opacity_changes_neither_layer(gui):
    _panel(gui)
    box, ctrl = gui.layers, gui.ctrl
    a, b = _two_layers(gui)
    a_before, b_before = ctrl._layers.get(a).alpha, ctrl._layers.get(b).alpha
    box.opacity_text_var.set("abc")
    _select(gui, b)
    box.opacity_entry.event_generate("<FocusOut>")
    gui.root.update()
    assert ctrl._layers.get(a).alpha == pytest.approx(a_before)
    assert ctrl._layers.get(b).alpha == pytest.approx(b_before)
    assert box.opacity_text_var.get() == f"{round(b_before * 100)} %"


def test_deleting_the_layer_being_typed_for_does_not_fail(gui):
    _panel(gui)
    box, ctrl = gui.layers, gui.ctrl
    a, b = _two_layers(gui)
    b_before = ctrl._layers.get(b).alpha
    box.opacity_text_var.set("40")
    box.delete()
    gui.root.update()
    box.opacity_entry.event_generate("<FocusOut>")
    gui.root.update()
    assert ctrl._layers.get(b).alpha == pytest.approx(b_before)


# ----- the fields of the Layer box follow the chosen row (0.6.1rc2) -----

def _change_to_other_scan(gui, monkeypatch):
    """A second scan (the phantom, three times as bright) is chosen, as in the list of scans."""
    first, second = _Scan(), _Scan()
    read = second.get_dataobj
    second.get_dataobj = lambda *a, **k: read(*a, **k) * 3.0
    scans = {1: first, 2: second}
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scans[sid])
    monkeypatch.setattr(gui.ctrl.dataset, "get_scan", lambda sid: scans[sid])
    monkeypatch.setattr(gui.ctrl.dataset, "reco_entries", lambda sid: [(1, "")])
    gui.ctrl.action_select_scan(2)
    _settle(gui)
    assert gui.ctrl.state.dataset.selected_scan_id == 2


def _layer_fields(box):
    """State and text of every field of the Layer box and its Colormap card."""
    card = box.colormap_card
    widgets = {
        "cmap": box.cmap_combo, "volume": box.scope_volume, "scan": box.scope_scan, "min": box.min_entry,
        "max": box.max_entry, "preset": box.preset_combo, "auto": box.auto_button, "opacity": box.opacity_entry,
        "neg": card.neg_combo, "neg_low": card.neg_entries[0], "neg_high": card.neg_entries[1],
        "to_neg": card.copy_to_neg, "to_pos": card.copy_to_pos,
    }
    states = {name: str(widget.cget("state")) for name, widget in widgets.items()}
    states["slider"] = box.opacity_scale.instate(["disabled"])
    texts = (box.cmap_var.get(), box.min_var.get(), box.max_var.get(), box.preset_var.get(),
             box.opacity_text_var.get())
    return states, texts


def _switch_keeps(panel, gui):
    """The general enable leaves what the box gave for the chosen row; returns it."""
    before = _layer_fields(gui.layers)
    panel.set_controls_enabled(True)
    _settle(gui)
    assert _layer_fields(gui.layers) == before
    return before


def _assert_all_off(box):
    states, texts = _layer_fields(box)
    assert states.pop("slider") is True
    assert states == {name: "disabled" for name in states}
    assert texts == ("gray", "", "", next(iter(WINDOW_PRESETS)), "")


def test_switch_with_no_row_chosen_leaves_the_fields_off(gui, monkeypatch):
    panel = _panel(gui)
    box = gui.layers
    _select(gui, _add_image(gui, "img"))
    box.preset_var.set(list(WINDOW_PRESETS)[-1])  # no text of an earlier row may stay
    box._choose(None)
    _change_to_other_scan(gui, monkeypatch)
    assert box.selected_layer is None
    _assert_all_off(box)
    panel.set_controls_enabled(True)
    _settle(gui)
    _assert_all_off(box)


def test_switch_with_the_base_row_chosen(gui, monkeypatch):
    panel = _panel(gui)
    box = gui.layers
    _change_to_other_scan(gui, monkeypatch)
    box.select_base()
    _settle(gui)
    states, texts = _switch_keeps(panel, gui)
    assert states["min"] == states["max"] == states["auto"] == "normal"
    assert states["cmap"] == states["preset"] == "readonly"
    assert states["opacity"] == "normal" and states["slider"] is False and texts[-1] == "100 %"
    assert texts[1] and texts[2]


def test_switch_with_an_image_layer_chosen_keeps_typing(gui, monkeypatch):
    panel = _panel(gui)
    box = gui.layers
    _change_to_other_scan(gui, monkeypatch)
    _select(gui, _add_image(gui, "img"))
    states, texts = _switch_keeps(panel, gui)
    assert states["min"] == states["max"] == states["opacity"] == "normal"
    assert states["slider"] is False and texts[-1] == "100 %"
    assert states["neg"] == states["neg_low"] == states["to_neg"] == "disabled"  # Negative is off
    monkeypatch.setattr(box, "focus_get", lambda: box.min_entry)
    box.min_var.set("7")
    panel.set_controls_enabled(True)
    assert box.min_var.get() == "7"


def test_switch_with_a_label_layer_chosen(gui, monkeypatch):
    panel = _panel(gui)
    box = gui.layers
    _change_to_other_scan(gui, monkeypatch)
    grid = gui.ctrl._display_grid()
    lid = gui.ctrl._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name="lab", kind="label")
    gui.root.update()
    _select(gui, lid)
    panel.set_controls_enabled(False)
    panel.set_controls_enabled(True)
    _settle(gui)
    assert not box.range_frame.winfo_ismapped() and not box.cmap_combo.winfo_ismapped()
    assert str(box.opacity_entry.cget("state")) == "normal" and not box.opacity_scale.instate(["disabled"])
    assert box.opacity_text_var.get() == f"{round(gui.ctrl._layers.get(lid).alpha * 100)} %"
    assert box.min_var.get() == box.max_var.get() == ""
