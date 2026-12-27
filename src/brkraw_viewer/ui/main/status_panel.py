"""The "Image" card under the Crosshair card: name and value pairs of the shown image."""
from __future__ import annotations

import tkinter as tk
from typing import Optional, Sequence, Union

from .card import GRAY, RULE, TEXT, Card, CardCanvas, draw_head

WARN_COLOR = "#b45309"
HEAD = "Image"  # the row of this name is the head line: what image is shown
#: The pairs every image has, in two columns row by row; the card has one column when one of them does not fit.
CORE = ("Matrix", "Frames", "Voxel", "TR", "Space", "Zoom")

Row = Union[tuple[str, str], tuple[str, str, bool], tuple[str, str, bool, str]]


class StatusPanel(Card):
    """Name/value rows in one or two aligned columns; a warning row is a line of its own in a warning color.

    A fourth item of a row is the tooltip of its value. Long texts wrap; only the head line is cut.
    """

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self._rows: list[tuple[str, str, bool]] = []
        self._tips: list[str] = []  # one per row; an empty text shows nothing
        self._head_items: dict = {}
        self._items: dict[str, tuple[int, int]] = {}  # name -> (name item, value item)
        self._boxes: list[tuple[int, int, int, int, str]] = []  # x0, y0, x1, y1, tooltip
        self.columns_shown = 1
        self._laid_line = 0  # the line height of the last layout: a new font size lays out again
        self.canvas = CardCanvas(self, self._tip_text, lambda y: y)
        self.canvas.grid(row=0, column=0, sticky="ew")
        self._rule = self.canvas.create_line(0, 0, 0, 0, fill=RULE)
        self.canvas.bind("<Configure>", lambda _e: self._layout(), add="+")
        self._layout()

    @property
    def rows(self) -> list[tuple[str, str, bool]]:
        """The rows now shown as (name, value, warning)."""
        return list(self._rows)

    def value_of(self, name: str) -> Optional[str]:
        for n, v, _w in self._rows:
            if n == name:
                return v
        return None

    def tooltip_of(self, name: str) -> str:
        """Tooltip text of the value of row ``name`` ("" without one)."""
        for (n, _v, _w), tip in zip(self._rows, self._tips):
            if n == name:
                return tip
        return ""

    def items_of(self, name: str) -> tuple[int, int]:
        """Canvas items (name, value) of a pair."""
        return self._items[name]

    def set_rows(self, rows: Sequence[Row]) -> None:
        norm: list[tuple[str, str, bool]] = []
        tips: list[str] = []
        for row in rows:
            name, value = str(row[0]), str(row[1])
            warn = bool(row[2]) if len(row) > 2 else False  # type: ignore[misc]
            norm.append((name, value, warn))
            tips.append(str(row[3]) if len(row) > 3 else "")  # type: ignore[misc]
        if norm == self._rows and tips == self._tips and self.line == self._laid_line:
            return
        self._rows, self._tips = norm, tips
        alive = {n for n, _v, _w in norm if n != HEAD}
        for name in [n for n in self._items if n not in alive]:
            for item in self._items.pop(name):
                self.canvas.delete(item)
        self._layout()

    # -- layout
    def _place(self, row: tuple, tip: str, x: int, y: int, name_w: int, right: int, color: str) -> int:
        """Draw one pair at (x, y) up to ``right``; returns the height of its wrapped lines below the first."""
        canvas, font, m = self.canvas, self.body_font, self.margin
        name, value = row[0], row[1]
        if name not in self._items:
            self._items[name] = (canvas.create_text(0, 0, anchor="nw", fill=GRAY),
                                 canvas.create_text(0, 0, anchor="nw"))
        label, text = self._items[name]
        canvas.coords(label, x, y)
        canvas.itemconfigure(label, text=name, font=font)
        vx = x + name_w + m
        canvas.coords(text, vx, y)
        canvas.itemconfigure(text, text=value, font=font, fill=color, width=max(right - vx, m))
        box = canvas.bbox(text)
        bottom = max(box[3] if box else 0, y + self.line)
        if tip:
            self._boxes.append((x, y, right, bottom, tip))
        return bottom - y - self.line

    def _layout(self) -> None:
        self.fonts()
        self._laid_line = self.line
        canvas, font, m = self.canvas, self.body_font, self.margin
        width = canvas.card_width()
        title = next((v for n, v, _w in self._rows if n == HEAD), "-")
        head_h, cut = draw_head(canvas, self, self._head_items, HEAD, title, width, wrap=False)
        self._boxes = [(0, 0, width, head_h, title)] if cut else []
        canvas.coords(self._rule, 0, head_h, width, head_h)
        pairs = [(r, t) for r, t in zip(self._rows, self._tips) if r[0] != HEAD]
        plain = [(r, t) for r, t in pairs if not r[2]]
        warns = [(r, t) for r, t in pairs if r[2]]
        between = 2 * m
        column = (width - 2 * m - between) // 2

        def name_width(names: list) -> int:
            return max([font.measure(n) for n in names] or [0])

        def fits(pair: tuple, name_w: int) -> bool:
            return name_w + m + font.measure(pair[1]) <= column

        # the core pairs go row by row into the two columns
        core = [r for r, _t in plain if r[0] in CORE]
        widths = [name_width([r[0] for r in core[k::2]]) for k in (0, 1)]
        two = all(fits(r, widths[i % 2]) for i, r in enumerate(core))
        if not two:
            widths = [name_width([r[0] for r, _t in pairs])] * 2
        self.columns_shown = 2 if two else 1
        step = self.line + max(m // 2, 2)
        y = head_h + 1 + m
        col, used = 0, 0
        for row, tip in plain:
            if two and fits(row, widths[col]):
                x = m + col * (column + between)
                used = max(used, self._place(row, tip, x, y, widths[col], x + column, TEXT))
                col += 1
                if col == 2:
                    y, col, used = y + step + used, 0, 0
            else:  # a line of its own
                if col:
                    y, col = y + step + used, 0
                y += step + self._place(row, tip, m, y, widths[0], width - m, TEXT)
                used = 0
        if col:
            y += step + used
        for row, tip in warns:
            y += step + self._place(row, tip, m, y, widths[0], width - m, WARN_COLOR)
        height = y - (step - self.line) + m if pairs else head_h + 1
        if int(canvas.cget("height")) != height:
            canvas.configure(height=height)

    def _tip_text(self, x: int, y: int) -> str:
        for x0, y0, x1, y1, tip in self._boxes:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return tip
        return ""
