"""The "Crosshair" card: the place of the crosshair and, for every visible label layer, what lies under it."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Mapping, Optional, Sequence

from brkraw_viewer.ui.components.column_fit import ellipsize

from .card import BG, GRAY, RULE, TEXT, Card, CardCanvas, draw_head

HEAD = "Crosshair"
OUTSIDE = "\u2013"  # the dash shown outside every label of a layer
SHOWN_ROWS = 4  # more rows scroll inside the card
SELECTED_BG = "#e8edf4"
SELECTED_BAR = "#4a6984"
SQUARE_EDGE = "#555555"
NUMBER_ROOM = "88888"  # the number column does not move while the crosshair does


def label_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict]:
    """The card's rows from the rows of the Layers list: every visible label layer, in that order."""
    out = []
    for row in rows:
        if row.get("kind") != "label" or row.get("base") or not row.get("visible"):
            continue
        number = row.get("number")
        color = row.get("color")
        name = OUTSIDE
        if number is not None:
            name = str(row.get("label_name") or f"label {number}")
        out.append({
            "id": str(row["id"]),
            "number": "" if number is None else str(number),
            "name": name,
            "color": None if number is None or color is None else "#%02x%02x%02x" % tuple(color),
            "layer": str(row.get("name", "")),
            "selected": bool(row.get("labels_tab")),
        })
    return out


class CrosshairCard(Card):
    def __init__(self, master: tk.Misc, *, on_select: Optional[Callable[[str], None]] = None) -> None:
        super().__init__(master)
        self.on_select = on_select
        self.place_text = "-"
        self._rows: list[dict] = []
        self._items: dict[str, dict[str, int]] = {}  # layer id -> canvas items, kept while the row lives
        self._head_items: dict = {}
        self.row_height = 1
        self._head_line = 0  # the line height of the head's last layout
        self.head = CardCanvas(self, lambda _x, _y: "", lambda _y: 0)  # the head wraps, it is never cut
        self.head.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.rule = tk.Frame(self, height=1, background=RULE)
        self.rule.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.pad_top = tk.Frame(self, height=1, background=BG)
        self.pad_top.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.body = CardCanvas(self, self._row_tip, self._index_at)
        self.body.grid(row=3, column=0, sticky="ew")
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.body.yview)
        self.bar.grid(row=3, column=1, sticky="ns")
        self.body.configure(yscrollcommand=self.bar.set)
        self.pad_bottom = tk.Frame(self, height=1, background=BG)
        self.pad_bottom.grid(row=4, column=0, columnspan=2, sticky="ew")
        self.body.bind("<ButtonPress-1>", self._on_click, add="+")
        for widget in (self.body, self.bar):
            widget.bind("<MouseWheel>", lambda e: self._wheel(-1 if e.delta > 0 else 1))
            widget.bind("<Button-4>", lambda _e: self._wheel(-1))
            widget.bind("<Button-5>", lambda _e: self._wheel(1))
        self.head.bind("<Configure>", lambda _e: self._layout_head(), add="+")
        self.body.bind("<Configure>", lambda _e: self._layout_rows(), add="+")
        self._layout_head()
        self._show_body()

    # -- content
    @property
    def rows(self) -> list[dict]:
        """The rows now held, whole texts: id, number, name, color, layer, selected."""
        return [dict(r) for r in self._rows]

    def items_of(self, layer_id: str) -> dict[str, int]:
        """Canvas items of a row: back, mark, square, number, name, layer."""
        return dict(self._items[layer_id])

    def set_place(self, text: str) -> None:
        if str(text) != self.place_text or self.line != self._head_line:
            self.place_text = str(text)
            self._layout_head()

    def set_layer_rows(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Take the rows of the Layers list (nothing is computed here)."""
        new = label_rows(rows)
        if new == self._rows and (not new or self.line + self.margin == self.row_height):
            return
        count = len(self._rows)
        self._rows = new
        alive = {r["id"] for r in new}
        for layer_id in [k for k in self._items if k not in alive]:
            for item in self._items.pop(layer_id).values():
                self.body.delete(item)
        if len(new) != count:
            self._show_body()
        self._layout_rows()

    # -- layout
    def _show_body(self) -> None:
        for widget in (self.rule, self.pad_top, self.body, self.pad_bottom):
            if self._rows:
                widget.grid()
            else:
                widget.grid_remove()
        if len(self._rows) > SHOWN_ROWS:
            self.bar.grid()
        else:
            self.bar.grid_remove()

    def _layout_head(self) -> None:
        self.fonts()
        self._head_line = self.line
        height, _cut = draw_head(self.head, self, self._head_items, HEAD, self.place_text,
                                 self.head.card_width(), wrap=True)
        if int(self.head.cget("height")) != height:
            self.head.configure(height=height)

    def _new_items(self) -> dict[str, int]:
        body = self.body
        return {
            "back": body.create_rectangle(0, 0, 0, 0, width=0),
            "mark": body.create_rectangle(0, 0, 0, 0, width=0, fill=SELECTED_BAR),
            "square": body.create_rectangle(0, 0, 0, 0, outline=SQUARE_EDGE),
            "number": body.create_text(0, 0, anchor="e", fill=GRAY),
            "name": body.create_text(0, 0, anchor="w"),
            "layer": body.create_text(0, 0, anchor="e", fill=GRAY),
        }

    def _layout_rows(self) -> None:
        self.fonts()
        m, body, font, small = self.margin, self.body, self.body_font, self.small_font
        width = body.card_width()
        line = self.line
        height = self.row_height = line + m
        for pad in (self.pad_top, self.pad_bottom):
            pad.configure(height=max(m // 2, 1))
        side = max(line - m // 2, 6)  # the color square
        number_right = m + side + m // 2 + max(
            [font.measure(NUMBER_ROOM)] + [font.measure(r["number"]) for r in self._rows])
        name_x = number_right + m
        several = len(self._rows) >= 2
        for k, row in enumerate(self._rows):
            items = self._items.get(row["id"])
            if items is None:
                items = self._items[row["id"]] = self._new_items()
            top, mid = k * height, k * height + height // 2
            selected = several and row["selected"]
            body.coords(items["back"], 0, top, width, top + height)
            body.itemconfigure(items["back"], fill=SELECTED_BG if selected else BG)
            body.coords(items["mark"], 0, top, max(m // 3, 2), top + height)
            body.itemconfigure(items["mark"], state="normal" if selected else "hidden")
            body.coords(items["square"], m, mid - side // 2, m + side, mid - side // 2 + side)
            body.itemconfigure(items["square"], fill=row["color"] or BG,
                               state="normal" if row["color"] else "hidden")
            name, layer = self._cut(row, width - m - name_x)
            body.coords(items["number"], number_right, mid)
            body.itemconfigure(items["number"], text=row["number"], font=font)
            body.coords(items["name"], name_x, mid)
            body.itemconfigure(items["name"], text=name, font=font, fill=TEXT if row["number"] else GRAY)
            body.coords(items["layer"], width - m, mid)
            body.itemconfigure(items["layer"], text=layer, font=small)
        total = len(self._rows) * height
        body.configure(height=max(min(len(self._rows), SHOWN_ROWS) * height, 1),
                       scrollregion=(0, 0, width, total), yscrollincrement=height)
        if len(self._rows) <= SHOWN_ROWS:
            body.yview_moveto(0.0)

    def _cut(self, row: dict, room: int) -> tuple[str, str]:
        """The label's name and the layer's name for ``room`` px; the layer's name is cut first."""
        font, small, gap = self.body_font, self.small_font, self.margin
        name, layer = row["name"], row["layer"]
        name_need, layer_need = font.measure(name), small.measure(layer)
        if name_need + gap + layer_need <= room:
            return name, layer
        least = min(layer_need, small.measure("..."))
        layer = ellipsize(layer, small, max(room - gap - name_need, least))
        name = ellipsize(name, font, max(room - gap - small.measure(layer), 1))
        return name, layer

    # -- events
    def _index_at(self, y: int) -> int:
        return int(self.body.canvasy(y) // max(self.row_height, 1))

    def _row_at(self, y: int) -> Optional[dict]:
        k = self._index_at(y)
        return self._rows[k] if 0 <= k < len(self._rows) else None

    def _row_tip(self, _x: int, y: int) -> str:
        """The whole names of a row that shows one of them cut."""
        row = self._row_at(y)
        if row is None:
            return ""
        items = self._items[row["id"]]
        if (self.body.itemcget(items["name"], "text") == row["name"]
                and self.body.itemcget(items["layer"], "text") == row["layer"]):
            return ""
        return f"{row['name']}\n{row['layer']}"

    def _on_click(self, event: Any) -> None:
        row = self._row_at(event.y)
        if row is not None and self.on_select is not None:
            self.on_select(row["id"])

    def _wheel(self, step: int) -> str:
        if len(self._rows) > SHOWN_ROWS:
            self.body.yview_scroll(step, "units")
        return "break"
