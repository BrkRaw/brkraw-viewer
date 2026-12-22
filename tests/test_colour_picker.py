"""Shared colour picker dialog: palette pick, RGB/hex validation, OK/Cancel (needs a display)."""
from __future__ import annotations

import tkinter as tk

import pytest

from brkraw_viewer.core import labeltable
from brkraw_viewer.ui.components import colour_picker
from brkraw_viewer.ui.components.colour_picker import ColourPicker, parse_colour, to_hex


@pytest.fixture
def root(gui_gate):
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    yield r
    r.destroy()


def test_parse_and_hex():
    assert parse_colour("#0ac81e") == (10, 200, 30)
    assert parse_colour("0AC81E") == (10, 200, 30)
    assert parse_colour("#12345") is None and parse_colour("#gggggg") is None and parse_colour(None) is None
    assert parse_colour((1, 2, 300)) is None and parse_colour((1, 2)) is None
    assert to_hex((10, 200, 30)) == "#0ac81e"


def test_palette_grid_and_pick(root):
    dlg = ColourPicker(root, (1, 2, 3))
    assert len(dlg.palette_buttons) == len(labeltable.PALETTE)
    rows = {b.grid_info()["row"] for b in dlg.palette_buttons}
    assert rows == {0, 1}
    dlg.palette_buttons[3].invoke()
    assert dlg.rgb == labeltable.PALETTE[3]
    assert dlg.new_swatch.cget("bg") == to_hex(labeltable.PALETTE[3])
    assert dlg.old_swatch.cget("bg") == "#010203"
    dlg.ok_button.invoke()
    assert dlg.result == labeltable.PALETTE[3]


def test_rgb_and_hex_validation(root):
    dlg = ColourPicker(root, "#102030")
    assert dlg.set_channel(0, "255") and dlg.rgb == (255, 0x20, 0x30)
    assert not dlg.set_channel(1, "256") and dlg.rgb == (255, 0x20, 0x30)
    assert not dlg.set_channel(2, "abc") and dlg.rgb == (255, 0x20, 0x30)
    assert not dlg.set_channel(2, "-1")
    assert dlg._entry_vars[1].get() == str(0x20)  # reverted
    assert dlg.set_hex("#0a0b0c") and dlg.rgb == (10, 11, 12)
    assert not dlg.set_hex("#zzz") and dlg.rgb == (10, 11, 12)
    assert dlg._hex_var.get() == "#0a0b0c"
    dlg.scales[2].set(100)
    assert dlg.rgb[2] == 100 and dlg._entry_vars[2].get() == "100"
    dlg.destroy()


def test_cancel_and_transient(root):
    dlg = ColourPicker(root, (5, 6, 7))
    assert str(dlg.transient()) == str(root)
    dlg.palette_buttons[0].invoke()
    dlg.cancel_button.invoke()
    assert dlg.result is None


def test_ask_colour_returns_result(root, monkeypatch):
    # Never block: replace the modal wait with an immediate OK/Cancel on the dialog.
    action = {"name": "ok"}
    monkeypatch.setattr(tk.Misc, "wait_window", lambda self, w=None: getattr(w, action["name"])())
    assert colour_picker.ask_colour(root, (9, 9, 9)) == (9, 9, 9)
    action["name"] = "cancel"
    assert colour_picker.ask_colour(root, (9, 9, 9)) is None
