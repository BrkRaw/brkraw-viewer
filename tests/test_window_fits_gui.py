"""Nothing is cut or covered in the real window at font sizes 9, 10 and 13 (BRKRAW_VIEWER_SMOKE=1, a display).

- colormap editor: every label and button is whole, at the first and at the smallest size;
- slice views: the title and the direction labels never overlap;
- side panel: its content asks for no more width than it has, with a base, image or label layer selected.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import numpy as np
import pytest

from brkraw_viewer.core import colormaps
from brkraw_viewer.ui.components.column_fit import style_font
from brkraw_viewer.ui.components.viewport import TITLE_XY, ViewportCanvas

from test_layers_box_gui import _add_image, _add_label, _select, _walk
from test_paint_tool_gui import _destroy_root, _open_window, _setup_window

FONTS = ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkSmallCaptionFont", "TkFixedFont", "TkMenuFont")
SIZES = (9, 10, 13)


def _sized_tk(size):
    class SizedTk(tk.Tk):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            for name in FONTS:  # before any widget: as with a system font of this size
                self.tk.call("font", "configure", name, "-size", size)

    return SizedTk


@pytest.fixture(params=SIZES)
def sized_gui(request, monkeypatch, tmp_path, gui_gate):
    stores = _setup_window(monkeypatch, tmp_path)
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(tk, "Tk", _sized_tk(request.param))
    colormaps.set_saved({})
    g = _open_window(tmp_path)
    try:
        yield g
    finally:
        _destroy_root(g.root)
        colormaps.set_saved({})
        for store in stores:
            store.clear()


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _assert_editor_whole(editor):
    right = editor.winfo_rootx() + editor.winfo_width()
    bottom = editor.winfo_rooty() + editor.winfo_height()
    table = editor.table
    assert editor._stops_canvas.winfo_width() >= table.winfo_reqwidth(), "the stop rows are cut"
    for widget in _walk(editor):
        if not isinstance(widget, (ttk.Label, ttk.Button, ttk.Radiobutton, tk.Button)) or not widget.winfo_ismapped():
            continue
        if str(widget).startswith(str(table) + "."):
            continue  # the rows scroll; their width is checked above
        text = str(widget.cget("text")) or str(widget.cget("textvariable"))
        assert widget.winfo_rootx() + widget.winfo_width() <= right, text
        assert widget.winfo_rooty() + widget.winfo_height() <= bottom, text
        assert widget.winfo_width() >= widget.winfo_reqwidth(), text
        assert widget.winfo_height() >= widget.winfo_reqheight(), text


def test_colormap_editor_shows_every_text_whole(sized_gui):
    gui = sized_gui
    _select(gui, _add_image(gui))
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    card = gui.layers.colormap_card
    card.edit_button.invoke()
    _settle(gui)
    editor = card.editor
    _assert_editor_whole(editor)
    if editor.winfo_height() < editor.winfo_screenheight():  # the first size shows every stop row
        assert editor._stops_canvas.winfo_height() >= editor.table.winfo_reqheight()
    width, height = editor.minsize()
    editor.geometry(f"{width}x{height}")
    _settle(gui)
    assert editor.winfo_width() == width
    _assert_editor_whole(editor)
    editor.geometry(f"1300x{height}")  # wide: the note stands beside the Name field
    _settle(gui)
    assert int(editor.note_label.grid_info()["row"]) == 0
    _assert_editor_whole(editor)


def _overlapping(canvas, a, b):
    a, b = canvas.bbox(a), canvas.bbox(b)
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _assert_title_clear(view):
    canvas = view._canvas
    labels = view.direction_label_items()
    assert view._title_id is not None and labels
    for side, item in labels.items():
        assert not _overlapping(canvas, view._title_id, item), side


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("width", (160, 210, 300, 600))
def test_title_and_direction_labels_do_not_overlap(tk_roots, size, width):
    root = tk_roots()
    for name in FONTS:
        root.tk.call("font", "configure", name, "-size", size)
    root.geometry("700x500+0+0")
    root.deiconify()
    view = ViewportCanvas(root)
    view.place(x=0, y=0, width=width, height=400)
    root.update()
    view.set_direction_labels({"left": "x-", "right": "x+", "top": "z+", "bottom": "z-"})
    view.set_view(base=np.zeros((32, 32), np.float32), title="X-Z (y=16)")
    root.update()
    _assert_title_clear(view)
    moved = tuple(int(v) for v in view._canvas.coords(view._title_id))
    assert view._title_xy == moved  # the saved picture draws the title at the same place
    assert view.snapshot_image() is not None
    if width >= 300:
        assert moved == TITLE_XY  # a wide view is as before
    if width == 160:
        assert moved[1] > view._canvas.bbox(view.direction_label_items()["top"])[3]


def test_titles_of_the_slice_views_are_clear(sized_gui):
    gui = sized_gui
    _settle(gui)
    for view in gui.views.values():
        _assert_title_clear(view)


def test_side_panel_asks_for_no_more_width_than_it_has(sized_gui):
    gui = sized_gui
    panel = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    base = gui.layers.tree.get_children()[-1]
    image, label = _add_image(gui), _add_label(gui)
    for kind, layer in (("base", base), ("image", image), ("label", label)):
        _select(gui, layer)
        _settle(gui)
        need, have = panel._inner.winfo_reqwidth(), panel._canvas.winfo_width()
        assert need <= have, f"{kind}: the panel content asks for {need} px of {have}"
        assert not panel._hscroll.winfo_ismapped(), kind
    source, button = gui.layers.cmap_source_label, gui.layers.lut_button
    assert gui.layers.source_tip.text == gui.layers.source_var.get() != ""
    assert button.winfo_width() >= button.winfo_reqwidth()
    assert source.winfo_height() >= source.winfo_reqheight()  # wrapped, not cut
    assert source.winfo_rootx() + source.winfo_width() <= button.winfo_rootx()


def test_label_source_text_breaks_no_word(sized_gui):
    gui = sized_gui
    _select(gui, _add_label(gui))
    _settle(gui)
    source = gui.layers.cmap_source_label
    text = gui.layers.source_var.get()
    assert source.winfo_ismapped() and source.winfo_width() > 1
    assert text and gui.layers.source_tip.text == text
    font = style_font(source, "TLabel", "TkDefaultFont")
    cut = [word for word in text.split() if font.measure(word) > source.winfo_width()]
    assert not cut, f"words wider than the {source.winfo_width()} px of the label: {cut}"
