"""The Crosshair card: a block of two lines per label layer, the layer's name above the label.

Same set-up as tests/test_status_labels.py (a real ``MainWindow``; needs a display and
``BRKRAW_VIEWER_SMOKE=1``). H1 to H8 are the clauses of the work item.
"""

from __future__ import annotations

import statistics
import time
import tkinter as tk
from tkinter import font as tkfont

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.ui.main.crosshair_card import CrosshairCard
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_status_labels import AT, DASH, _card, _draw, _go, _label, _shown

SIZES = [(1100, 700), (1440, 940)]
PARTS = ("layer", "number", "name")


def _size(gui, width, height):
    gui.root.minsize(1, 1)
    gui.root.geometry(f"{width}x{height}")
    assert gui.pump(lambda: (gui.root.winfo_width(), gui.root.winfo_height()) == (width, height))
    _draw(gui)


def _double_font(gui):
    font = tkfont.Font(root=gui.root, name="TkDefaultFont", exists=True)
    size = int(font.cget("size"))
    font.configure(size=2 * size)


def _layers(gui, count, long=False):
    ids = []
    for k in range(count):
        name = f"a layer with a very long name {k} " * 3 if long else f"layer {k}"
        label = "primary somatosensory cortex forelimb area" if long else None
        ids.append(_label(gui, name, value=k + 1 if k % 2 == 0 else 0, index_name=label if k % 2 == 0 else None))
    _draw(gui)
    _go(gui)
    return ids


def _visible_list_rows(gui, tree, less=0):
    """Rows shown whole, or those that would be if the list were ``less`` px lower."""
    old = tree.get_children("")
    added = [tree.insert("", "end", text=str(k)) for k in range(20)]
    gui.root.update()
    tree.yview_moveto(0.0)
    gui.root.update()
    count = 0
    for iid in list(old) + added:
        box = tree.bbox(iid)
        if box and box[1] + box[3] <= tree.winfo_height() - less:
            count += 1
    tree.delete(*added)
    gui.root.update()
    return count


def _assert_whole(gui, panel, image_may_be_cut=False):
    """Both cards at their asked height inside the window; blocks whole; list, cards and texts apart.

    ``image_may_be_cut``: the Image card has to start inside the window only and may end below it.
    """
    gui.root.update()
    card, status = panel.crosshair_card, panel.status_panel
    end = min(w.winfo_rooty() + w.winfo_height() for w in (panel, gui.win._paned, gui.root))
    for part in (card, card.head, card.body, status, status.canvas):
        cut = image_may_be_cut and part in (status, status.canvas)
        last = part.winfo_rooty() + (1 if cut else part.winfo_height())
        sizes = (part.winfo_height(), part.winfo_reqheight(), last, end)
        assert part.winfo_ismapped() and sizes[0] >= sizes[1] and sizes[2] <= sizes[3], (str(part), sizes)
    listed = panel.tree.master
    assert listed.winfo_rooty() + listed.winfo_height() <= card.winfo_rooty()
    assert card.winfo_rooty() + card.winfo_height() <= status.winfo_rooty()
    body, step = card.body, card.row_height
    assert body.winfo_height() == card.shown_blocks * step
    assert bool(card.bar.winfo_ismapped()) == (len(card.rows) > card.shown_blocks)
    for k, row in enumerate(card.rows):
        items = card.items_of(row["id"])
        boxes = {part: body.bbox(items[part]) for part in PARTS}
        for part, box in boxes.items():
            assert box[0] >= 0 and box[2] <= body.winfo_width() + 1, (part, box)
            assert k * step <= box[1] and box[3] <= (k + 1) * step, (part, box, step)
        assert boxes["layer"][3] <= min(boxes["number"][1], boxes["name"][1]) + 2
        assert boxes["number"][2] <= boxes["name"][0] + 2


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("count", [1, 2, 4, 6])
def test_h1_h3_h5_blocks_of_two_lines_are_whole(gui, size, count):
    ids = _layers(gui, count)
    _size(gui, *size)
    card = _card(gui)
    assert [r["id"] for r in card.rows] == ids[::-1]  # H4: the order of the Layers list
    assert card.shown_blocks == min(count, 4)
    body, m = card.body, card.margin
    for row in card.rows:
        items = card.items_of(row["id"])
        layer, name = body.coords(items["layer"]), body.coords(items["name"])
        assert layer[0] == m and layer[1] < name[1]  # H1: the source at the left margin, above
        assert body.itemcget(items["layer"], "anchor") == "w"
        assert body.itemcget(items["layer"], "font") == str(card.small_font)
        assert body.itemcget(items["name"], "font") == str(card.body_font)
    small = card.small_font.metrics("linespace")
    for upper, lower in zip(card.rows, card.rows[1:]):  # H3
        a, b = card.items_of(upper["id"]), card.items_of(lower["id"])
        inner = (body.coords(a["name"])[1] - card.line / 2) - (body.coords(a["layer"])[1] + small / 2)
        between = (body.coords(b["layer"])[1] - small / 2) - (body.coords(a["name"])[1] + card.line / 2)
        assert between >= inner + m / 2 - 1
    _assert_whole(gui, gui.win.sidebar)
    assert _visible_list_rows(gui, gui.win.sidebar.tree) >= 5


def test_h2_without_a_label_the_block_keeps_both_lines(gui):
    lid = _label(gui, "atlas", value=3)
    _draw(gui)
    _go(gui)
    card = _card(gui)
    height = card.body.winfo_height()
    _go(gui, (1, 1, 1))
    assert card.body.winfo_height() == height
    assert _shown(card, lid, "layer") == "atlas" and _shown(card, lid, "number") == DASH
    assert _shown(card, lid, "name") == "no label here"
    assert card.body.itemcget(card.items_of(lid)["square"], "state") == "hidden"


def test_h4_the_mark_covers_the_block_and_either_line_selects(gui):
    a = _label(gui, "a", value=1, editable=True)
    b = _label(gui, "b", value=2, editable=True)
    _draw(gui)
    _go(gui)
    card = _card(gui)
    items = card.items_of(b)
    for part, other in (("layer", a), ("name", a)):
        gui.ctrl.select_layer(other)
        gui.root.update()
        y = int(card.body.coords(items[part])[1])
        card.body.event_generate("<ButtonPress-1>", x=30, y=y)
        gui.root.update()
        assert gui.layers.selected_layer == b
    mark = card.body.coords(items["mark"])
    assert (mark[1], mark[3]) == (0, card.row_height)


def test_h5_with_less_room_fewer_blocks_show_and_scroll_by_whole_blocks(gui):
    _layers(gui, 6)
    card = _card(gui)
    real = card.room
    assert card.shown_blocks == 4
    around = card.winfo_reqheight() - card.body.winfo_reqheight()
    card.room = lambda: around + 2 * card.row_height + card.row_height // 2
    card.refit()
    gui.root.update()
    assert card.shown_blocks == 2 and card.bar.winfo_ismapped()
    assert card.body.winfo_height() == 2 * card.row_height
    card.body.event_generate("<Button-5>")
    gui.root.update()
    assert card.body.canvasy(0) == card.row_height
    card.room = lambda: 0
    card.refit()
    gui.root.update()
    assert card.shown_blocks == 1 and card.body.winfo_height() == card.row_height
    card.room = real
    card.refit()
    gui.root.update()
    assert card.shown_blocks == 4


def test_h5_the_smallest_height_keeps_the_list_and_both_cards(gui):
    _layers(gui, 6)
    _size(gui, 1100, 600)
    _assert_whole(gui, gui.win.sidebar)
    assert _visible_list_rows(gui, gui.win.sidebar.tree) >= 5


@pytest.mark.parametrize("size", SIZES)
def test_h5_the_nifti_tab(gui, tmp_path, size):
    data = np.zeros((10, 10, 6), np.float32)
    nib.save(nib.Nifti1Image(data, np.eye(4)), str(tmp_path / "image.nii"))
    gui.ctrl.open_nifti_file(tmp_path / "image.nii")
    gui.ctrl.nifti_show(tmp_path / "image.nii")
    gui.root.update()
    for k in range(6):
        _label(gui, f"layer {k}", value=1)
    _draw(gui)
    _go(gui)
    _size(gui, *size)
    nav = gui.win.nifti_nav
    card = nav.crosshair_card
    _assert_whole(gui, nav)
    assert _visible_list_rows(gui, nav.tree) >= 5
    if size == (1440, 940):
        assert card.shown_blocks == 4
    # as many as fit: one block more would leave the list fewer than 5 rows
    if card.shown_blocks < 4:
        assert _visible_list_rows(gui, nav.tree, less=card.row_height) < 5, card.shown_blocks


@pytest.mark.parametrize("size", SIZES)
def test_h6_long_names_are_cut_line_by_line(gui, size):
    ids = _layers(gui, 4, long=True)
    _size(gui, *size)
    card = _card(gui)
    _assert_whole(gui, gui.win.sidebar)
    lid = ids[2]
    assert _shown(card, lid, "layer").endswith("...")
    row = next(r for r in card.rows if r["id"] == lid)
    full = next(k for k, r in enumerate(card.rows) if r["id"] == lid)
    tip = card._row_tip(5, full * card.row_height + 2)
    assert row["layer"] in tip and row["name"] in tip
    # the label name is cut by its own room only
    name_x = card.body.coords(card.items_of(lid)["name"])[0]
    if card.body_font.measure(row["name"]) <= card.body.winfo_width() - card.margin - name_x:
        assert _shown(card, lid, "name") == row["name"]


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("count", [1, 2, 4, 6])
def test_h8_a_font_twice_as_large(gui, size, count):
    _double_font(gui)
    _layers(gui, count)
    _size(gui, *size)
    _go(gui)
    # at 1100 x 700 the list, one block and the Image card are together higher than the window
    short = size == (1100, 700)
    if short:
        assert _card(gui).shown_blocks == 1
    _assert_whole(gui, gui.win.sidebar, image_may_be_cut=short)
    assert _visible_list_rows(gui, gui.win.sidebar.tree) >= 5


def _moves(gui):
    """Move 60 times between a label and none; returns (card, items before, the time of each move)."""
    _layers(gui, 4)
    card = _card(gui)
    there = [dict(r) for r in gui.win._layer_rows]
    empty = [dict(r, number=None) for r in there]
    items = card.body.find_all()
    times = []
    for k in range(60):
        rows = empty if k % 2 == 0 else there
        start = time.perf_counter()
        card.set_layer_rows(rows)
        times.append(time.perf_counter() - start)
    return card, items, times


def test_h7_a_move_makes_no_items(gui):
    card, items, _times = _moves(gui)
    assert card.body.find_all() == items


@pytest.mark.speed
def test_h7_a_move_takes_under_2_ms(gui):
    times = _moves(gui)[2]
    assert statistics.median(times) < 0.002, statistics.median(times)


def _rows(numbers, selected=0):
    """Rows of the Layers list, one label layer per number (None: no label under the crosshair)."""
    return [{
        "id": f"l{k}", "kind": "label", "visible": True, "name": f"a layer with a long name {k} " * 2,
        "number": number, "color": (10 * k, 20, 30), "label_name": "primary somatosensory cortex",
        "labels_tab": k == selected,
    } for k, number in enumerate(numbers)]


def _placed_card(gui, top, width, rows):
    card = CrosshairCard(top)
    card.place(x=0, y=0, width=width)
    gui.root.update()
    card.set_layer_rows(rows)
    assert gui.pump(lambda: card.body.winfo_ismapped() and card.body.winfo_width() > 1)
    gui.root.update()
    return card


def _picture(card):
    body = card.body
    out = [body.cget("height"), body.cget("scrollregion"), bool(card.bar.winfo_ismapped())]
    for row in card.rows:
        for part, item in card.items_of(row["id"]).items():
            options = ["fill", "state"]
            if part in PARTS:
                options = ["fill", "text", "font"]
            values = [body.itemcget(item, o) for o in options]
            # each card has a small font of its own, under its own name
            values = ["small" if v == str(card.small_font) else v for v in values]
            out.append((row["id"], part, body.coords(item), values))
    return out


def test_h7_after_a_move_a_change_lays_out_as_a_new_card(gui):
    top = tk.Toplevel(gui.root)
    top.geometry("500x600")
    card = _placed_card(gui, top, 320, _rows([1, None, 3, None, 5]))

    def same_as_new(width, rows):
        gui.root.update()
        new_top = tk.Toplevel(gui.root)
        new_top.geometry("500x600")
        new = _placed_card(gui, new_top, width, rows)
        assert _picture(card) == _picture(new)
        new_top.destroy()

    moved = _rows([None, 123456789, None, 4, 5])  # a number wider than the column's least room
    card.set_layer_rows(moved)
    same_as_new(320, moved)
    card.set_layer_rows(_rows([1, 2, 3, 4, 5]))
    card.set_layer_rows(moved)
    card.place_configure(width=240)
    same_as_new(240, moved)
    _double_font(gui)
    card.set_layer_rows(moved)
    same_as_new(240, moved)
    selected = _rows([None, 2, None, 4, None], selected=2)
    card.set_layer_rows(selected)
    same_as_new(240, selected)
