"""The colormap editor in a real window (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

import json
from tkinter import ttk

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.core import colormaps
from brkraw_viewer.ui.windows import colormap_editor

from test_layers_box_gui import _add_image, _select, _walk
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


@pytest.fixture
def home(monkeypatch, tmp_path):
    config = tmp_path / "config"
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(config))
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    colormaps.set_saved({})
    yield config
    colormaps.set_saved({})


def _open(gui):
    img = _add_image(gui)
    _select(gui, img)
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    card = gui.layers.colormap_card
    assert str(card.edit_button.cget("state")) == "normal"
    card.edit_button.invoke()
    gui.root.update()
    return img, card, card.editor


def test_the_button_opens_one_editor_with_the_rows_of_the_mockup(home, gui):  # noqa: F811
    _img, card, editor = _open(gui)
    assert editor.title() == "Colormap editor"
    texts = [str(w.cget("text")) for w in _walk(editor)
             if isinstance(w, (ttk.Label, ttk.Button, ttk.Radiobutton))]
    for text in ("Start from", "Name", "Low (0.0)",
                 "High (1.0)", "#", "Position", "Color", "Remove", "+ Add stop", "Reverse", "At Low", "Map color",
                 "White", "Transparent", "Steps", "Smooth", "Cancel", "Save as pair\u2026"):
        assert text in texts, text
    assert not any("one-direction map" in text or "A signed layer" in text for text in texts)
    assert "Low to High" in editor._stops_tip.text
    assert "signed layer" in editor._pair_tip.text
    assert editor.path_var.get().endswith("my-map.json")
    card.edit_button.invoke()
    assert card.editor is editor
    editor.cancel_button.invoke()
    assert not editor.winfo_exists() and not home.joinpath("viewer", "colormaps").exists()


def test_label_color_help_is_on_the_controls(home, gui):  # noqa: F811
    _img, _card, editor = _open(gui)
    editor.labels_radio.invoke()
    gui.root.update()
    assert "index order" in editor._labels_tip.text
    assert "Click a color" in editor._swatches_tip.text
    assert not editor.swatches.master.grid_slaves(row=2)
    assert not editor.name_entry.master.grid_slaves(row=1)
    editor.destroy()


def test_edit_stops_and_save_lists_the_map(home, gui, monkeypatch):  # noqa: F811
    img, card, editor = _open(gui)
    editor.load("hot")
    assert len(editor.rows) == 4
    editor.add_button.invoke()
    assert len(editor.rows) == 5
    editor.rows[2]["remove"].invoke()
    editor.reverse_button.invoke()
    monkeypatch.setattr(colormap_editor.color_picker, "ask_color", lambda *a, **k: (0, 255, 0))
    editor.rows[0]["swatch"].invoke()
    editor.rows[0]["var"].set("0.1")
    editor.low_var.set("transparent")
    editor.mode_var.set("steps")
    editor.steps_var.set("6")
    editor.name_var.set("mine")
    editor.save_button.invoke()
    gui.root.update()
    assert not editor.winfo_exists()
    doc = json.loads((home / "viewer" / "colormaps" / "mine.json").read_text(encoding="utf-8"))
    assert doc["low"] == "transparent" and doc["steps"] == 6 and doc["stops"][0] == [0.1, "#00ff00"]
    assert "mine" in card.neg_combo.cget("values") and "mine" in gui.layers.cmap_combo.cget("values")
    gui.layers.cmap_var.set("mine")
    gui.layers.cmap_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert gui.ctrl._layers.get(img).cmap == "mine"


def test_save_as_pair_and_replace_question(home, gui, monkeypatch):  # noqa: F811
    _img, card, editor = _open(gui)
    editor.name_var.set("act")
    editor.pair_button.invoke()
    editor.pair_save_button.invoke()
    gui.root.update()
    folder = home / "viewer" / "colormaps"
    assert sorted(p.name for p in folder.iterdir()) == ["act-neg.json", "act-pos.json", "act.pair.json"]
    card.edit_button.invoke()
    editor = card.editor
    editor.load("act-pos")
    assert editor.name_var.get() == "act-pos"
    asked = []
    monkeypatch.setattr(colormap_editor.messagebox, "askyesno", lambda *a, **k: asked.append(a) or False)
    editor.save_button.invoke()
    assert asked and editor.winfo_exists()
    editor.name_var.set("gray")
    editor.save_button.invoke()
    assert "built-in" in editor.error_var.get()
    editor.destroy()
