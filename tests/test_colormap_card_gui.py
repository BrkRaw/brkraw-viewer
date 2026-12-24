"""The controls of the Colormap section and the color bar in a real window (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

from tkinter import ttk

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module

from test_layers_box_gui import _add_image, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _section(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"]


def _window_colors(widget):
    """Background and text of the GUI window as #rrggbb."""
    style = ttk.Style(widget)
    colors = (style.lookup("TFrame", "background"), style.lookup("TLabel", "foreground") or "#000000")
    return tuple("#%02x%02x%02x" % tuple(c // 257 for c in widget.winfo_rgb(str(v))) for v in colors)


@pytest.mark.parametrize("opened", [True, False], ids=["open", "folded"])
def test_section_switches_the_negative_map_and_the_color_bar(gui, monkeypatch, opened):  # noqa: F811
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    img = _add_image(gui)
    _select(gui, img)
    card = gui.layers.colormap_card
    _section(gui).set_expanded(opened)
    gui.root.update()
    assert card.grid_info() and card.info["id"] == img and bool(card.winfo_ismapped()) == opened
    card.neg_check.invoke()
    gui.root.update()
    assert gui.ctrl._layers.get(img).negative is True and str(card.copy_to_neg.cget("state")) == "normal"
    right = gui.win.viewer_right_panel()
    assert not right.color_bar.grid_info()
    card.bar_check.invoke()  # the bar works the same with the section folded
    gui.root.update()
    assert right.color_bar.grid_info() and right.color_bar.tick_values
    card.bar_check.invoke()
    gui.root.update()
    assert not right.color_bar.grid_info()


def test_on_white_a_picked_map_is_kept_and_the_color_bar_follows(gui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    _select(gui, gui.ctrl._layers.ids()[0])
    _section(gui).set_expanded(True)
    card, right = gui.layers.colormap_card, gui.win.viewer_right_panel()
    card.bar_check.invoke()
    gui.root.update()
    window, ink = _window_colors(right)
    assert str(right.color_bar.cget("background")) == window
    gui.ctrl.on_viewer_background_change("white")
    gui.root.update()
    bar = right.color_bar
    assert str(bar.cget("background")) == window  # the views' background does not change the bar
    texts = {str(bar.itemcget(i, "fill")) for i in bar.find_all() if bar.type(i) == "text"}
    assert texts == {ink}
    assert bar.spec["cmap"] == "gray_r"  # not chosen: follows the background
    gui.layers.cmap_var.set("gray")
    gui.layers.cmap_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert gui.ctrl.state.viewer.style.cmap == "gray"
