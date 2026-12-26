"""The Layers list never decides the width of the side panel (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.ui.components.column_fit import CELL_PAD, style_font

from test_layers_box_gui import _add_image, _add_label, _select
from test_underlay_row_gui import _install_underlay
from test_window_fits_gui import sized_gui  # noqa: F401  (fixture: the window at font sizes 9, 10 and 13)

MARKS = "(base) [3D]"


@pytest.fixture(autouse=True)
def _no_config_writes(monkeypatch):
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)


def _panel(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _assert_not_the_widest(gui, state):
    _settle(gui)
    panel = _panel(gui)
    above = panel._inner.winfo_reqwidth() + panel._scroll.winfo_reqwidth()
    assert gui.layers.winfo_reqwidth() <= above, state


def _base_in_3d(gui):
    base = gui.ctrl._layers.ids()[0]
    gui.ctrl.on_viewer_layer_3d(base, mode="MIP")
    gui.layers.refresh()
    _settle(gui)
    return base


def test_layers_box_is_never_wider_than_the_sections_above(sized_gui, monkeypatch):  # noqa: F811
    gui = sized_gui
    _base_in_3d(gui)
    _assert_not_the_widest(gui, "base in 3D")
    _select(gui, _add_label(gui))
    _assert_not_the_widest(gui, "label layer")
    _select(gui, _add_image(gui, "a layer with a name far too long for the Name column"))
    _assert_not_the_widest(gui, "added image layer")
    monkeypatch.setattr(gui.ctrl, "viewer_layer_rows", lambda: [])
    gui.layers.refresh()
    assert not gui.layers.tree.get_children()
    _assert_not_the_widest(gui, "empty list")


def test_marks_of_the_base_in_3d_are_whole(sized_gui):  # noqa: F811
    gui = sized_gui
    base = _base_in_3d(gui)
    box, tree = gui.layers, gui.layers.tree
    font = style_font(tree, "Treeview", "TkDefaultFont")
    shown, room = str(tree.set(base, "name")), tree.column("name", "width") - CELL_PAD
    assert shown.endswith(MARKS) and font.measure(shown) <= room, (shown, room)
    # every column is inside the list: the kind and the value stay in sight
    assert sum(tree.column(c, "width") for c in ("#0", "name", "kind", "value")) <= tree.winfo_width()
    # a column with room for the marks only: they stand alone, the tooltip gives the whole name
    tree.column("name", width=font.measure(MARKS) + CELL_PAD)
    box._show_values()
    assert str(tree.set(base, "name")) == MARKS
    x, y, width, height = tree.bbox(base, "name")
    assert box.cut_name_at(x + width // 2, y + height // 2) == box._display_name(box._row(base))


@pytest.mark.parametrize("underlay", (False, True), ids=("no underlay", "underlay"))
def test_no_shown_text_is_wider_than_its_column(sized_gui, underlay):  # noqa: F811
    gui = sized_gui
    _base_in_3d(gui)
    _add_label(gui)
    _add_image(gui, "a layer with a name far too long for the Name column")
    if underlay:
        _install_underlay(gui)
    gui.layers.refresh()
    _settle(gui)
    tree = gui.layers.tree
    font = style_font(tree, "Treeview", "TkDefaultFont")
    rows = tree.get_children()
    assert any(str(tree.set(iid, "kind")) == "underlay" for iid in rows) is underlay
    for iid in rows:
        tree.see(iid)
        _settle(gui)
        for column in ("name", "kind", "value"):
            text, room = str(tree.set(iid, column)), tree.column(column, "width") - CELL_PAD
            assert font.measure(text) <= room, (column, text, room)
        x, _y, width, _h = tree.bbox(iid, "value")
        assert x + width <= tree.winfo_width(), iid
