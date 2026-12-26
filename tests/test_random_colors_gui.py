"""N colors for an atlas in a real window (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

import json

import numpy as np

from brkraw_viewer.core import colormaps, randomcolors
from brkraw_viewer.ui.windows import colormap_editor

from test_colormap_editor_gui import home  # noqa: F401  (fixture)
from test_layers_box_gui import _add_image, _add_label, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _settle(gui):  # noqa: F811
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _atlas(gui, count=5):  # noqa: F811
    lid = _add_label(gui, "atlas")
    data = gui.ctrl._layer_data[lid]
    data.flat[:count] = np.arange(count) * 3 + 2
    gui.ctrl._paint_refresh(lid)
    _select(gui, lid)
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    _settle(gui)
    return lid


def test_the_section_of_a_label_layer_opens_the_editor_on_n_colors(home, gui):  # noqa: F811
    image = _add_image(gui)
    _select(gui, image)
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    _settle(gui)
    section = gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"]
    height = section.winfo_height()
    assert not gui.layers.random_button.winfo_ismapped()
    lid = _atlas(gui)
    box = gui.layers
    assert box.random_button.winfo_ismapped() and "atlas" in str(box.colormap_layer_label.cget("text"))
    assert section.winfo_height() == height
    box.random_button.invoke()
    _settle(gui)
    editor = box.colormap_card.editor
    assert editor.kind_var.get() == "labels" and editor.layer_id == lid
    assert editor.n_var.get() == "5" and len(editor.colors) == 5
    assert editor.apply_button.winfo_ismapped() and not editor.add_button.winfo_ismapped()
    assert len(editor.swatches.find_all()) == 5
    editor.destroy()


def test_random_seed_swatch_save_apply_and_undo(home, gui, monkeypatch):  # noqa: F811
    lid = _atlas(gui)
    gui.layers.random_button.invoke()
    _settle(gui)
    editor = gui.layers.colormap_card.editor
    first = list(editor.colors)
    editor.random_button.invoke()
    assert editor.colors != first
    editor.seed_var.set("42")
    editor.random_button.invoke()
    assert editor.colors == randomcolors.random_colors(5, 42)
    monkeypatch.setattr(colormap_editor.color_picker, "ask_color", lambda *a, **k: (0, 255, 0))
    columns, width, height = editor._grid()
    index = editor.swatch_index(1.5 * width, height / 2) if columns > 1 else editor.swatch_index(1, 1.5 * height)
    assert index == 1
    editor.pick_label_color(index)
    assert editor.colors[1] == "#00ff00"
    old = gui.ctrl.label_table(lid)
    editor.apply_button.invoke()
    _settle(gui)
    assert gui.ctrl.label_table(lid)[sorted(old)[1]]["rgb"] == (0, 255, 0)
    assert gui.ctrl.on_viewer_paint_undo()
    assert gui.ctrl.label_table(lid) == old
    editor.name_var.set("rats")
    editor.save_button.invoke()
    _settle(gui)
    doc = json.loads((home / "viewer" / "colormaps" / "rats.json").read_text(encoding="utf-8"))
    assert doc["kind"] == "labels" and doc["seed"] == 42 and doc["colors"][1] == "#00ff00"
    assert colormaps.is_labels("rats")


def test_a_saved_labels_map_is_edited_again_and_offered_to_integer_layers(home, gui):  # noqa: F811
    gui.ctrl.on_viewer_save_colormap(
        "rats", {"kind": "labels", "n": 6, "seed": 1, "colors": randomcolors.random_colors(6, 1)})
    grid = gui.ctrl._display_grid()
    lid = gui.ctrl._add_array_layer(np.ones(grid.shape, np.int16), grid.affine, name="seg")
    _settle(gui)
    _select(gui, lid)
    gui.layers.cmap_var.set("rats")
    assert "rats" in gui.layers.cmap_combo.cget("values")
    gui.layers.cmap_combo.event_generate("<<ComboboxSelected>>")
    _settle(gui)
    assert gui.ctrl._layers.get(lid).cmap == "rats"
    card = gui.layers.colormap_card
    card.open_editor()
    _settle(gui)
    editor = card.editor
    editor.load("rats")
    assert editor.kind_var.get() == "labels" and editor.seed_var.get() == "1" and len(editor.colors) == 6
    assert "rats" not in gui.ctrl.viewer_colormap_names()
    editor.stops_radio.invoke()
    assert editor.kind_var.get() == "stops" and editor.add_button.winfo_manager()
    editor.destroy()
