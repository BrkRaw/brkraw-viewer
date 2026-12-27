"""Layer names that can be told apart, and a top bar whose buttons are whole.

The first tests are pure (a font of 7 px per character); the others need a display.
"""

from __future__ import annotations

import statistics
import time
import tkinter as tk
from tkinter import font as tkfont

import numpy as np
import pytest

from brkraw_viewer.app.bootstrap import MIN_HEIGHT
from brkraw_viewer.ui.components.column_fit import (
    CELL_PAD,
    ellipsize,
    middle_ellipsize,
    middle_ellipsize_all,
)
from brkraw_viewer.ui.tabs.viewer import layers_box
from test_layers_box_gui import _add_label
from test_paint_tool_gui import _destroy_root, _open_window, _setup_window, gui  # noqa: F401

ATLAS, EPI = "Rat_CAMRI_400um_ATLAS_v2", "Rat_CAMRI_400um_EPI"
LONG_HOOK = "a_very_long_hook_name_that_cannot_possibly_fit_in_the_slot"
LONG_ID = "Rat_CAMRI_subject_identifier_0001_followup"


class _Font:
    """Every character 7 px wide."""

    def measure(self, text):
        return 7 * len(text)


def _parts(shown):
    head, dots, end = shown.partition("...")
    assert dots, shown
    return head, end


# ---- N1 to N3 ----

@pytest.mark.parametrize("name", (ATLAS, EPI))
def test_a_long_name_keeps_its_start_and_its_end_in_90_px(name):
    font = _Font()
    shown = middle_ellipsize(name, font, 90)
    head, end = _parts(shown)
    assert head and name.startswith(head) and name.endswith(end) and font.measure(shown) <= 90
    assert font.measure(end) >= (90 - font.measure("...")) / 2


def test_the_two_names_are_told_apart_in_90_px():
    a, b = middle_ellipsize_all([ATLAS, EPI], _Font(), [90, 90])
    assert a != b and a.endswith("v2") and b.endswith("EPI")


@pytest.mark.parametrize("ending", (".nii", ".nii.gz", ".NII.GZ"))
def test_a_file_ending_is_not_the_end_of_a_name(ending):
    head, end = _parts(middle_ellipsize(ATLAS + ending, _Font(), 90))
    assert ATLAS.endswith(end) and end.endswith("v2") and head.startswith("Rat")


def test_a_name_that_fits_and_a_room_for_dots_alone():
    assert middle_ellipsize("short.nii", _Font(), 90) == "short.nii"
    assert middle_ellipsize(ATLAS, _Font(), 21) == "..."


def test_the_other_cut_is_unchanged():
    assert ellipsize(ATLAS, _Font(), 90) == "Rat_CAMRI..."


@pytest.mark.parametrize("names", (
    ["sub01_session_task_A_run_one", "sub01_session_task_B_run_one"],
    ["atlas_of_the_rat_brain_left_hemisphere_mask", "atlas_of_the_rat_brain_rght_hemisphere_mask"],
    ["subject_one_A_long_tail_text", "subject_one_B_long_tail_text", "subject_one_C_long_tail_text"],
    ["a_name_that_is_long_enough", "a_name_that_is_long_enough_2"],
    ["the_same_long_stem_of_a_file.nii", "the_same_long_stem_of_a_file.nii.gz"],
))
def test_names_that_differ_are_shown_differently(names):
    font = _Font()
    shown = middle_ellipsize_all(names, font, [105] * len(names))
    assert len(set(shown)) == len(names), shown
    assert all(font.measure(text) <= 105 for text in shown)
    assert middle_ellipsize_all(names, font, [105] * len(names)) == shown  # the same texts again


def test_equal_names_stay_equal_and_marks_stay_after_the_cut():
    font = _Font()
    assert len(set(middle_ellipsize_all([ATLAS, ATLAS], font, [90, 90]))) == 1
    shown = middle_ellipsize_all([ATLAS], font, [90], [" (base)"])[0]
    assert shown.endswith("v2 (base)") and shown.startswith("Rat")


def test_no_room_to_tell_apart_keeps_the_dots():
    assert middle_ellipsize_all([ATLAS, EPI], _Font(), [21, 21]) == ["...", "..."]


def _twenty_long_names(root):
    font = tkfont.nametofont("TkDefaultFont", root=root)
    names = [f"Rat_CAMRI_400um_{i:02d}_".ljust(60, "x") for i in range(20)]  # they differ in the middle
    return font, names


def test_twenty_long_names_are_cut_to_their_room(tk_roots):
    font, names = _twenty_long_names(tk_roots())
    assert all(len(n) == 60 for n in names)
    shown = middle_ellipsize_all(names, font, [90] * len(names))
    assert all(font.measure(t) <= 90 for t in shown)


@pytest.mark.speed
def test_twenty_long_names_are_cut_in_under_20_ms(tk_roots):
    font, names = _twenty_long_names(tk_roots())
    times = []
    for _ in range(15):
        start = time.perf_counter()
        middle_ellipsize_all(names, font, [90] * len(names))
        times.append(time.perf_counter() - start)
    assert statistics.median(times) < 0.020, sorted(times)


# ---- the list in the window ----

def test_layer_names_in_the_list_keep_their_ends_and_their_tooltips(gui):  # noqa: F811
    grid = gui.ctrl._display_grid()
    ids = [gui.ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name=n) for n in (ATLAS, EPI)]
    gui.root.update()
    box, tree = gui.layers, gui.layers.tree
    tree.column("name", width=90 + CELL_PAD)
    box._show_values()
    shown = [str(tree.set(i, "name")) for i in ids]
    assert shown[0] != shown[1] and all("..." in s for s in shown), shown
    tree.see(ids[0])
    gui.root.update()
    x, y, width, height = tree.bbox(ids[0], "name")
    assert box.cut_name_at(x + width // 2, y + height // 2) == ATLAS


def test_an_unchanged_list_asks_tk_for_no_measure(gui, monkeypatch):  # noqa: F811
    grid = gui.ctrl._display_grid()
    ids = [gui.ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name=n) for n in (ATLAS, EPI)]
    gui.root.update()
    box, tree = gui.layers, gui.layers.tree
    tree.column("name", width=90 + CELL_PAD)
    box._show_values()
    shown = [str(tree.set(i, "name")) for i in ids]
    measured = []
    measure = tkfont.Font.measure

    def counted(font, *args, **kwargs):
        measured.append(args)
        return measure(font, *args, **kwargs)

    monkeypatch.setattr(tkfont.Font, "measure", counted)
    box._show_values()
    assert measured == [] and [str(tree.set(i, "name")) for i in ids] == shown
    tree.column("name", width=60 + CELL_PAD)  # another room: cut again
    box._show_values()
    assert [str(tree.set(i, "name")) for i in ids] != shown


def test_a_changed_label_value_cuts_only_that_value(gui, monkeypatch):  # noqa: F811
    _add_label(gui)
    _add_label(gui)
    gui.root.update()
    box = gui.layers
    box._show_values()
    labels = [row for row in box._rows if row["kind"] == "label"]
    assert len(labels) >= 2
    values, names = [], []
    cut_value, cut_names = layers_box.ellipsize, layers_box.middle_ellipsize_all
    monkeypatch.setattr(layers_box, "ellipsize", lambda text, *a: (values.append(text), cut_value(text, *a))[1])
    monkeypatch.setattr(layers_box, "middle_ellipsize_all", lambda n, *a: (names.append(n), cut_names(n, *a))[1])
    labels[0]["value"] = "another label under the crosshair"
    box._show_values()
    assert values == ["another label under the crosshair"] and names == []
    assert str(box.tree.set(labels[0]["id"], "value")).endswith("...")


def test_a_text_that_tk_finds_too_wide_loses_a_character():
    class Wider(_Font):
        """A whole text is 1 px wider than the sum of its characters."""

        def measure(self, text):
            return 7 * len(text) + (len(text) > 1)

    font = Wider()
    for width in (21, 49, 90, 7 * len(ATLAS)):
        shown = middle_ellipsize(ATLAS, font, width)
        assert shown == "..." or font.measure(shown) <= width, (width, shown)


# ---- N4 to N7: the top bar ----

@pytest.fixture(params=(1.0, 1.5), ids=("font", "font-x1.5"))
def bar_gui(request, monkeypatch, tmp_path, gui_gate):
    stores = _setup_window(monkeypatch, tmp_path)
    old: list = []

    def fonts(ctrl):
        root = ctrl._view.winfo_toplevel()
        for name in ("TkDefaultFont", "TkTextFont"):
            font = tkfont.nametofont(name, root=root)
            size = int(font.cget("size"))
            old.append((name, size))
            font.configure(size=int(round(size * request.param)))

    g = _open_window(tmp_path, before_load=fonts)
    try:
        yield g
    finally:
        for name, size in old:
            tkfont.nametofont(name, root=g.root).configure(size=size)
        _destroy_root(g.root)
        for store in stores:
            store.clear()


def _settle(g):
    for _ in range(6):
        g.root.update_idletasks()
        g.root.update()


def _resize(g, width, height):
    g.root.geometry(f"{width}x{height}")
    _settle(g)


def _long_texts(g):
    g.win.set_subject_summary(study_id=LONG_ID, subject_id=LONG_ID, study_date="2026-12-27 08:00:00")
    g.win.set_viewer_hook_state(LONG_HOOK, False, None)


def _picture(bar):
    """Place and size of every part of the bar, and the hook name as shown."""
    parts = [*bar.pack_slaves(), *bar.hook_frame.pack_slaves()]
    return [(str(w), w.winfo_x(), w.winfo_width()) for w in parts] + [bar._hook_display_var.get()]


def _buttons_are_whole(g):
    bar = g.win.subject
    left, right = bar.winfo_rootx(), bar.winfo_rootx() + bar.winfo_width()
    for button in (bar.extensions_button, bar.study_info_button, bar._hook_check, bar._hook_options_button):
        assert button.winfo_ismapped(), button
        assert button.winfo_width() >= button.winfo_reqwidth(), (button, button.winfo_width())
        x = button.winfo_rootx()
        assert left <= x and x + button.winfo_width() <= right, (button, x, button.winfo_width(), right)


@pytest.mark.parametrize("size", ((1100, 700), (1440, 940), None), ids=("1100", "1440", "minimum"))
def test_the_buttons_of_the_bar_are_whole(bar_gui, size):
    g = bar_gui
    bar = g.win.subject
    _long_texts(g)
    _settle(g)
    minimum = max(g.win._required_width(), 800)
    g.root.minsize(minimum, MIN_HEIGHT)
    width, height = size or (minimum, MIN_HEIGHT)
    _resize(g, max(width, minimum), height)
    _buttons_are_whole(g)
    assert g.win._required_width() >= bar.min_width()
    for entry, var, full, tip in bar._entries:
        chars = int(str(entry.cget("width")))
        assert min(8, full) <= chars <= full
        font = tkfont.Font(root=entry, name="TkTextFont", exists=True)
        assert tip.text == (var.get() if font.measure(var.get()) > bar._char_px(entry) * chars else "")


def test_the_hook_name_gives_way_before_the_entries(gui):  # noqa: F811
    bar = gui.win.subject
    _long_texts(gui)
    _settle(gui)
    full = [e[2] for e in bar._entries]
    natural = bar._needed_width(bar._hook_slot_full, full)
    bar._arrange(natural)
    assert bar._hook_slot_width == bar._hook_slot_full
    assert [int(str(e[0].cget("width"))) for e in bar._entries] == full
    bar._arrange(natural - 20)
    assert bar._hook_slot_width == bar._hook_slot_full - 20
    assert [int(str(e[0].cget("width"))) for e in bar._entries] == full
    bar._arrange(bar.min_width())
    assert bar._hook_slot_width == bar._slot_floor()
    assert [int(str(e[0].cget("width"))) for e in bar._entries] == [8, 8, 8]
    assert bar._hook_display_var.get() != LONG_HOOK


def test_narrow_and_wide_again_gives_the_first_picture(gui):  # noqa: F811
    bar = gui.win.subject
    _long_texts(gui)
    gui.root.minsize(400, MIN_HEIGHT)
    _resize(gui, 1440, 940)
    first = _picture(bar)
    layouts = []
    arrange = bar._arrange
    bar._arrange = lambda width: (layouts.append(width), arrange(width))
    _resize(gui, bar.min_width(), 940)
    assert len(layouts) == 1 and _picture(bar) != first
    _resize(gui, 1440, 940)
    assert len(layouts) == 2 and _picture(bar) == first
