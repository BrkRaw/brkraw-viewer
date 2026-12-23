"""The Colormap card and the colour bar in a real window (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

from brkraw_viewer.app.controller import viewer as viewer_module

from test_layers_box_gui import _add_image, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def test_card_switches_the_negative_map_and_the_colour_bar(gui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    img = _add_image(gui)
    _select(gui, img)
    box, card = gui.layers, gui.layers.colormap_card
    assert card.grid_info() and card.info["id"] == img  # open by default
    box.card_button.invoke()
    gui.root.update()
    assert not card.grid_info()
    box.card_button.invoke()
    gui.root.update()
    assert card.grid_info()
    card.neg_check.invoke()
    gui.root.update()
    assert gui.ctrl._layers.get(img).negative is True and str(card.copy_to_neg.cget("state")) == "normal"
    right = gui.win.viewer_right_panel()
    assert not right.colour_bar.grid_info()
    card.bar_check.invoke()
    gui.root.update()
    assert right.colour_bar.grid_info() and right.colour_bar.tick_values
    card.bar_check.invoke()
    gui.root.update()
    assert not right.colour_bar.grid_info()


def test_on_white_a_picked_map_is_kept_and_the_colour_bar_follows(gui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    _select(gui, gui.ctrl._layers.ids()[0])
    card, right = gui.layers.colormap_card, gui.win.viewer_right_panel()
    card.bar_check.invoke()
    gui.root.update()
    assert str(right.colour_bar.cget("background")) == "#111111"
    gui.ctrl.on_viewer_background_change("white")
    gui.root.update()
    bar = right.colour_bar
    assert str(bar.cget("background")) == "#ffffff"
    texts = {str(bar.itemcget(i, "fill")) for i in bar.find_all() if bar.type(i) == "text"}
    assert texts == {"#222222"}
    assert bar.spec["cmap"] == "gray_r"  # not chosen: follows the background
    card.pos_cmap.set("gray")
    card.pos_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert gui.ctrl.state.viewer.style.cmap == "gray"
