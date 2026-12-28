"""The Colormap section of the side panel and the Kind column of the Layers box (BRKRAW_VIEWER_SMOKE=1)."""
from __future__ import annotations

import json

import numpy as np

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.services import look_store
from brkraw_viewer.ui.components.column_fit import CELL_PAD, style_font

from test_layers_box_gui import _add_image, _add_label, _select, _walk
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _panel(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def test_section_order_content_and_no_card_button(gui):  # noqa: F811
    _settle(gui)
    panel, box = _panel(gui), gui.layers
    assert list(panel.sections) == ["Control", "Colormap", "ROI tool", "Segment tool"]
    section = panel.sections["Colormap"]
    # Tab order follows the creation order of the sections
    assert [w for w in panel._inner.winfo_children() if w in panel.sections.values()] == list(panel.sections.values())
    card = box.colormap_card
    assert str(card).startswith(str(section.body) + ".")
    for widget in (card.neg_combo, card.neg_check, card.copy_to_neg, card.preview, card.bar_check, card.edit_button):
        assert str(widget).startswith(str(section.body) + ".")
    assert not hasattr(box, "card_button")
    assert not any(str(w.cget("text")).startswith("Card") for w in _walk(panel) if w.winfo_class() == "TButton")


def test_folded_at_first_start_with_the_roi_tool_in_view(gui):  # noqa: F811
    gui.root.geometry("1440x940+0+0")
    _settle(gui)
    panel = _panel(gui)
    assert not panel.sections["Colormap"].expanded
    tool = panel.tool_box
    assert tool.winfo_rooty() + tool.winfo_height() <= panel._canvas.winfo_rooty() + panel._canvas.winfo_height()
    panel.sections["Control"].set_expanded(False)
    _settle(gui)
    assert panel.sections["Colormap"].winfo_ismapped()  # folding Control does not hide it


def test_follows_the_selected_layer_and_keeps_its_height(gui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    panel, box = _panel(gui), gui.layers
    section = panel.sections["Colormap"]
    section.set_expanded(True)
    image, label = _add_image(gui, "scanimg"), _add_label(gui, "atlas")
    _select(gui, image)
    _settle(gui)
    card = box.colormap_card
    height = section.winfo_height()
    assert "scanimg" in str(box.colormap_layer_label.cget("text"))
    assert card.winfo_ismapped() and not box.colormap_reason.winfo_ismapped()
    _select(gui, label)
    _settle(gui)
    assert "atlas" in str(box.colormap_layer_label.cget("text"))
    assert not card.winfo_ismapped() and "label table" in str(box.colormap_reason.cget("text"))
    assert section.winfo_ismapped() and section.winfo_height() == height
    assert box._no_maps_reason({"kind": "rgb"}).startswith("RGB")
    assert box._no_maps_reason({"kind": "underlay"}).startswith("Underlay")
    monkeypatch.setattr(gui.ctrl, "viewer_layer_rows", lambda: [])
    box.refresh()
    _settle(gui)
    assert str(box.colormap_reason.cget("text")) == "No scan is open."
    assert section.winfo_ismapped() and section.winfo_height() == height


def test_the_box_s_map_and_range_are_those_of_the_section(gui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    image = _add_image(gui)
    _select(gui, image)
    box, card = gui.layers, gui.layers.colormap_card
    box.cmap_var.set("hot")
    box.cmap_combo.event_generate("<<ComboboxSelected>>")
    _settle(gui)
    assert card.preview.spec["cmap"] == "hot"
    box.min_var.set("2")
    box.max_var.set("9")
    box.apply_style()
    _settle(gui)
    assert (float(box.min_var.get()), float(box.max_var.get())) == (2.0, 9.0)
    assert card.preview.spec["window"] == (2.0, 9.0)


def test_width_fits_the_open_section_at_the_default_width(gui):  # noqa: F811
    panel = _panel(gui)
    panel.sections["Colormap"].set_expanded(True)
    _select(gui, _add_image(gui))
    _settle(gui)
    assert not panel._hscroll.winfo_ismapped()
    assert panel._inner.winfo_reqwidth() <= panel._canvas.winfo_width()
    width = panel.sections["Colormap"].winfo_reqwidth()
    _select(gui, _add_image(gui, "a layer with a name that is far too long for the side panel of the viewer"))
    _settle(gui)
    assert panel.sections["Colormap"].winfo_reqwidth() == width  # the name is cut, not the panel widened
    shown = str(gui.layers.colormap_layer_label.cget("text"))  # cut in the middle
    assert shown.startswith("Layer: a ") and "..." in shown and shown.endswith("viewer")


def test_state_is_saved_and_an_old_preset_loads(gui, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    section = _panel(gui).sections["Colormap"]
    section.set_expanded(True)
    gui.ctrl.save_viewer_preset("open")
    section.set_expanded(False)
    assert gui.ctrl.apply_viewer_preset("open")
    assert section.expanded
    # a preset of 0.6.0b4: no "Colormap" key (that version never saved the card's state)
    old = {"Control": True, "Orientation": True, "ROI tool": True, "Segment tool": False}
    path = look_store.preset_path("old")
    path.write_text(json.dumps({"version": 1, "look": {"side_panel": {"sections": old}}}), encoding="utf-8")
    assert gui.ctrl.apply_viewer_preset("old")
    assert section.expanded and gui.win.orientation.expanded  # an absent setting stays as it is
    gui.ctrl.reset_viewer_look()
    assert not section.expanded and not gui.win.orientation.expanded


def test_kind_column_shows_every_kind_whole(gui):  # noqa: F811
    image, label = _add_image(gui), _add_label(gui)
    _settle(gui)
    tree = gui.layers.tree
    font = style_font(tree, "Treeview", "TkDefaultFont")
    head = style_font(tree, "Treeview.Heading", "TkHeadingFont")
    widest = max(head.measure("Kind"), *(font.measure(k) for k in ("image", "label", "rgb", "underlay")))
    assert tree.column("kind", "width") == widest + CELL_PAD  # whole, and no needless width
    for iid in (image, label):
        x, _y, width, _h = tree.bbox(iid, "kind")
        assert width >= font.measure("underlay") + CELL_PAD and x + width <= tree.winfo_width()


def test_a_name_that_does_not_fit_ends_in_dots_with_a_tooltip(gui):  # noqa: F811
    names = ["S1 connectivity (t)", "WHS rat atlas", "a layer with a name far too long for the Name column"]
    ids = [_add_image(gui, names[0]), _add_label(gui, names[1]), _add_image(gui, names[2])]
    box, tree = gui.layers, gui.layers.tree
    font = style_font(tree, "Treeview", "TkDefaultFont")
    for iid, name in zip(ids, names):
        tree.see(iid)
        _settle(gui)
        shown, room = str(tree.set(iid, "name")), tree.column("name", "width") - CELL_PAD
        assert font.measure(shown) <= room, (shown, room)
        x, y, width, height = tree.bbox(iid, "name")
        tip = box.cut_name_at(x + width // 2, y + height // 2)
        if font.measure(name) <= room:
            assert shown == name and tip == ""
        else:
            head, dots, end = shown.partition("...")
            assert dots and name.startswith(head) and name.endswith(end) and tip == name
    assert "..." in str(tree.set(ids[2], "name"))


def test_the_underlay_row_is_named_without_the_word_kind_says(gui):  # noqa: F811
    grid = gui.ctrl._display_grid()
    gui.ctrl._ul_choice = (2, 1)
    gui.ctrl._install_underlay(np.full(grid.shape, 42.0, np.float32), grid.affine)
    _settle(gui)
    tree = gui.layers.tree
    assert str(tree.set("__underlay__", "kind")) == "underlay"
    assert str(tree.set("__underlay__", "name")) == "S2 R1"
