"""What the two cards at the lower left share: the white frame with its gray line, colors, fonts and spacing."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from typing import Any, Callable

from brkraw_viewer.ui.components.column_fit import ellipsize
from brkraw_viewer.ui.components.tooltip import CellTip
from brkraw_viewer.ui.tabs.viewer.layout import scaled

BG = "white"
LINE = "#a8a8a8"  # the frame
RULE = "#d0d0d0"  # the thin line under a head line
TEXT = "#111111"
GRAY = "#6b6b6b"
NARROW = 240  # px taken as the width of a card that has none yet


class Card(tk.Frame):
    """A white box with one thin gray frame. It asks for no width: the list above decides the panel's."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, background=BG, borderwidth=0, highlightthickness=1,
                         highlightbackground=LINE, highlightcolor=LINE)
        self.columnconfigure(0, weight=1)
        self.body_font = tkfont.Font(root=self, name="TkDefaultFont", exists=True)  # no nametofont(root=) in 3.9
        self.small_font = tkfont.Font(root=self)

    def fonts(self) -> None:
        """The small font follows the theme's font (called before a layout)."""
        actual = self.body_font.actual()
        size = int(self.body_font.cget("size"))
        if size:  # points when positive, pixels when negative: one step smaller either way
            size = size - 1 if size > 0 else size + 1
        self.small_font.configure(family=actual["family"], size=size)

    @property
    def margin(self) -> int:
        """The inner margin, equal on all sides."""
        return scaled(self, 8)

    @property
    def line(self) -> int:
        return int(self.body_font.metrics("linespace"))


class CardCanvas(tk.Canvas):
    """A borderless white canvas; ``tip_at(x, y)`` (widget coordinates) gives its hover text."""

    def __init__(self, master: tk.Misc, tip_at: Callable[[int, int], str],
                 row_at: Callable[[int], Any]) -> None:
        super().__init__(master, background=BG, borderwidth=0, highlightthickness=0, width=1, height=1)
        self._row_at = row_at
        self.tip = CellTip(self, tip_at)  # type: ignore[arg-type]

    def identify_row(self, y: int) -> Any:
        """The row at widget coordinate ``y`` (what CellTip asks, to move its tip with the row)."""
        return self._row_at(y)

    def card_width(self) -> int:
        width = int(self.winfo_width())
        return width if width > 1 else NARROW


def draw_head(canvas: tk.Canvas, card: Card, items: dict, name: str, value: str, width: int, *,
              wrap: bool) -> tuple[int, bool]:
    """Head line: ``name`` in gray at the left, ``value`` at the right. Returns (height, value was cut).

    A value without room beside the name is wrapped onto lines of its own (``wrap``) or cut with "...".
    ``items`` keeps the two canvas items between calls.
    """
    m, font = card.margin, card.body_font
    if not items:
        items["name"] = canvas.create_text(0, 0, anchor="nw", fill=GRAY)
        items["value"] = canvas.create_text(0, 0, anchor="ne", fill=TEXT, justify="right")
    canvas.coords(items["name"], m, m)
    canvas.itemconfigure(items["name"], text=name, font=font)
    room = width - 2 * m - font.measure(name) - m
    y, shown, cut = m, value, False
    if font.measure(value) > room:
        if wrap:
            y = m + card.line
        else:
            shown = ellipsize(value, font, max(room, 1))
            cut = True
    canvas.coords(items["value"], width - m, y)
    canvas.itemconfigure(items["value"], text=shown, font=font,
                         width=max(width - 2 * m, 1) if wrap else 0)
    box = canvas.bbox(items["value"])
    bottom = max(y + card.line, box[3] if box else 0)
    return bottom + m, cut
