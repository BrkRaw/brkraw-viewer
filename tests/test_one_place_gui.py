"""Each color setting in one place: the Layer box and the Colormap section (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.ui.components.column_fit import CELL_PAD, style_font

from test_layers_box_gui import _add_image, _add_label, _select, _walk
from test_paint_tool_gui import N, gui  # noqa: F401  (fixture: window on a 4D phantom)

GRAY = "#767676"


@pytest.fixture(autouse=True)
def _no_config_writes(monkeypatch):
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)


def _panel(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _open(gui, name="img"):
    """An image layer, selected, with both sections open."""
    for section in ("Control", "Colormap"):
        _panel(gui).sections[section].set_expanded(True)
    image = _add_image(gui, name)
    _select(gui, image)
    _settle(gui)
    return image


def _texts(widget):
    return [str(w.cget("text")) for w in _walk(widget) if w.winfo_class() in ("TLabel", "TButton", "TCheckbutton")]


def _range(box):
    return box.min_var.get(), box.max_var.get()


def _grays(box):
    return [str(e.cget("foreground")) == GRAY for e in (box.min_entry, box.max_entry)]


def _type(gui, entry, text):
    """The user's typing in an entry (None: nothing typed), then Return."""
    gui.root.focus_force()
    entry.focus_force()
    _settle(gui)
    if text is not None:
        entry.delete(0, "end")
        entry.insert(0, text)
    entry.event_generate("<Return>")
    _settle(gui)


def test_the_layer_box_keeps_the_everyday_settings_without_a_strip(gui):  # noqa: F811
    _open(gui)
    box, control = gui.layers, _panel(gui).sections["Control"].body
    for widget in (box.cmap_combo, box.histogram, box.scope_volume, box.scope_scan, box.min_entry, box.max_entry,
                   box.auto_button, box.opacity_scale, box.mode3d_combo):
        assert str(widget).startswith(str(control) + ".") and widget.winfo_ismapped(), widget
    assert not str(box.cmap_preview).startswith(str(control) + ".")
    assert not box.cmap_preview.winfo_ismapped()  # the image layer's one strip is the section's
    assert box.colormap_card.preview.winfo_ismapped()


def test_the_section_has_no_positive_row(gui):  # noqa: F811
    _open(gui)
    card, body = gui.layers.colormap_card, _panel(gui).sections["Colormap"].body
    texts = _texts(body)
    assert "Positive" not in texts
    for text in ("Negative", "Color bar on the main window", "Edit colormaps..."):
        assert text in texts, text
    combos = [w for w in _walk(body) if w.winfo_class() == "TCombobox"]
    assert combos == [card.neg_combo]


@pytest.mark.parametrize("width", [1100, 1440])
def test_the_negative_rows_show_only_while_negative_is_on(gui, width):  # noqa: F811
    gui.root.geometry(f"{width}x940+0+0")
    image = _open(gui)
    panel, card = _panel(gui), gui.layers.colormap_card
    section = panel.sections["Colormap"]
    rows = (*card.neg_entries, card.copy_to_neg, card.copy_to_pos)

    def widths():
        return (gui.root.winfo_width(), panel.winfo_width(), panel._inner.winfo_reqwidth(), section.winfo_reqwidth())

    before = widths()
    assert card.neg_combo.winfo_ismapped() and not any(w.winfo_ismapped() for w in rows)
    for on in (True, False):
        card.neg_check.invoke()
        _settle(gui)
        assert gui.ctrl._layers.get(image).negative is on
        assert [bool(w.winfo_ismapped()) for w in rows] == [on] * len(rows)
        assert widths() == before


def test_the_labels_say_positive_while_negative_is_on(gui):  # noqa: F811
    image = _open(gui)
    box = gui.layers

    def titles():
        return str(box.cmap_title.cget("text")), str(box.range_title.cget("text"))

    assert titles() == ("Colormap", "Range")
    box.colormap_card.neg_check.invoke()
    _settle(gui)
    assert titles() == ("Colormap (+)", "Range (+)")
    for title in (box.cmap_title, box.range_title):
        assert title.winfo_width() >= title.winfo_reqwidth()
    _select(gui, gui.ctrl._layers.ids()[0])  # another layer, not signed
    _settle(gui)
    assert titles() == ("Colormap", "Range")
    _select(gui, image)
    _settle(gui)
    assert titles() == ("Colormap (+)", "Range (+)")


def test_min_and_max_show_the_automatic_range_in_gray_and_follow_the_frame(gui):  # noqa: F811
    for section in ("Control", "Colormap"):
        _panel(gui).sections[section].set_expanded(True)
    grid = gui.ctrl._display_grid()
    data = np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape)
    frames = np.stack([data * (1.0 + 6.0 * i) + 3.0 * i for i in range(N)], axis=-1)  # one per scan frame
    image = gui.ctrl._add_array_layer(frames, grid.affine, name="4d")
    _settle(gui)
    _select(gui, image)
    _settle(gui)
    box = gui.layers

    def used():
        return gui.ctrl.viewer_style_info(image)["used"]

    def text():
        return tuple(f"{v:g}" for v in used())

    first = text()
    assert _range(box) == first and _grays(box) == [True, True]
    gui.ctrl.on_viewer_frame_change(1, immediate=True)
    gui.pump(lambda: _range(box) != first, limit=2.0)
    assert text() != first and _range(box) == text() and _grays(box) == [True, True]
    box.scope_scan.invoke()  # the window in use stays the automatic one of the shown frame
    _settle(gui)
    assert _range(box) == text() and _grays(box) == [True, True]

    _type(gui, box.max_entry, None)  # Return on an untouched field: still Auto
    assert gui.ctrl._layers.get(image).window is None and _grays(box) == [True, True]

    low = used()[0]
    _type(gui, box.max_entry, "500")  # a typed value leaves Auto; the other end keeps its exact value
    assert gui.ctrl._layers.get(image).window == (low, 500.0)
    assert _range(box)[1] == "500" and _grays(box) == [False, False]

    box.auto_button.invoke()
    _settle(gui)
    assert gui.ctrl._layers.get(image).window is None
    assert _range(box) == text() and _grays(box) == [True, True]

    box.min_var.set("")  # both fields emptied: Auto, and the fields are filled again
    box.max_var.set("")
    _type(gui, box.max_entry, None)
    assert gui.ctrl._layers.get(image).window is None and _range(box) == text()

    box.preset_var.set("0.5-99.5 %")  # a percentile preset is a window of its own, shown in black
    box.preset_combo.event_generate("<<ComboboxSelected>>")
    _settle(gui)
    assert _range(box) == text() and _grays(box) == [False, False]
    box.preset_var.set("Auto (1-99 %)")
    box.preset_combo.event_generate("<<ComboboxSelected>>")
    _settle(gui)
    assert _range(box) == text() and _grays(box) == [True, True]


def test_min_and_max_of_the_base_scan_show_the_range_in_use(gui):  # noqa: F811
    base = gui.ctrl._layers.ids()[0]
    _select(gui, base)
    _settle(gui)
    used = gui.ctrl.viewer_style_info(base)["used"]
    assert _range(gui.layers) == tuple(f"{v:g}" for v in used) and _grays(gui.layers) == [True, True]


def test_a_row_without_the_card_has_its_strip_in_the_section(gui):  # noqa: F811
    _panel(gui).sections["Colormap"].set_expanded(True)
    label = _add_label(gui)
    _select(gui, label)
    _settle(gui)
    box, body = gui.layers, _panel(gui).sections["Colormap"].body
    assert str(box.cmap_preview).startswith(str(body) + ".") and box.cmap_preview.winfo_ismapped()
    assert box.cmap_preview.find_all()


def test_a_cut_name_keeps_its_marks(gui):  # noqa: F811
    names = ["S1 connectivity of the first session", "a layer with a name far too long for the Name column"]
    ids = [_add_image(gui, name) for name in names]
    base = gui.ctrl._layers.ids()[0]
    gui.ctrl.on_viewer_layer_3d(ids[0], mode="MIP")
    gui.ctrl.on_viewer_layer_3d(base, mode="MIP")
    gui.layers.refresh()
    box, tree = gui.layers, gui.layers.tree
    font = style_font(tree, "Treeview", "TkDefaultFont")
    for iid, marks in ((ids[0], " [3D]"), (ids[1], ""), (base, " (base) [3D]")):
        tree.see(iid)
        _settle(gui)
        whole = box._display_name(box._row(iid))
        assert whole.endswith(marks)
        shown, room = str(tree.set(iid, "name")), tree.column("name", "width") - CELL_PAD
        assert font.measure(shown) <= room, (shown, room)
        x, y, width, height = tree.bbox(iid, "name")
        tip = box.cut_name_at(x + width // 2, y + height // 2)
        if shown == whole:
            assert tip == "" and iid == base
            continue
        assert shown.endswith(marks), shown
        head, dots, end = shown[:len(shown) - len(marks)].partition("...")
        name = whole[:len(whole) - len(marks)]
        assert dots and name.startswith(head) and name.endswith(end) and tip == whole, shown
    cut = str(tree.set(ids[0], "name"))
    assert "..." in cut and cut.endswith(" [3D]")
