"""The "Crosshair" card: the place of the crosshair and, for every visible label layer, what lies under it."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Mapping, Optional, Sequence

from brkraw_viewer.ui.components.column_fit import ellipsize

from .card import BG, GRAY, RULE, TEXT, Card, CardCanvas, draw_head

HEAD = "Crosshair"
OUTSIDE = "\u2013"  # the dash shown outside every label of a layer
NO_LABEL = "no label here"
SHOWN_ROWS = 4  # blocks of two lines; more scroll inside the card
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
        name = NO_LABEL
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
        #: Gives the px the whole card may take (None: not known); set by the panel that holds the card.
        self.room: Optional[Callable[[], Optional[int]]] = None
        self.shown_blocks = 0
        self.place_text = "-"
        self._rows: list[dict] = []
        self._items: dict[str, dict[str, int]] = {}  # layer id -> canvas items, kept while the row lives
        self._head_items: dict = {}
        self.row_height = 1  # one block with its share of the gaps
        self._head_line = 0  # the line height of the head's last layout
        self._font_key: Optional[tuple] = None  # the theme's font the small font was last set from
        self._geometry: Optional[tuple] = None  # all that the last layout of the blocks depended on
        self._shows: dict[int, dict[str, Any]] = {}  # canvas item -> the options last set on it
        self._widths: dict[str, int] = {}  # px of a text in the body font
        self._cuts: dict[tuple, str] = {}  # (text, small font, room) -> the text that fits
        self._measured_for: Optional[tuple] = None  # font and width of the two stores above
        self.head = CardCanvas(self, lambda _x, _y: "", lambda _y: 0)  # the head wraps, it is never cut
        self.head.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.rule = tk.Frame(self, height=1, background=RULE)
        self.rule.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.pad_top = tk.Frame(self, height=1, background=BG)
        self.pad_top.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.body = CardCanvas(self, self._row_tip, self._index_at)
        self.body.grid(row=3, column=0, sticky="ew")
        # the bar is placed in a holder of no height of its own: one block may be lower than a scroll bar asks
        self.bar_holder = tk.Frame(self, width=1, height=1, background=BG)
        self.bar_holder.grid(row=3, column=1, sticky="ns")
        self.bar = ttk.Scrollbar(self.bar_holder, orient="vertical", command=self.body.yview)
        self.bar_holder.grid_remove()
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
        """Canvas items of a block: back, mark, square, number, name, layer."""
        return dict(self._items[layer_id])

    def fonts(self) -> None:
        """Set the small font only when the theme's font differs: setting it lays out its texts again."""
        key = (tuple(self.body_font.actual().items()), self.body_font.cget("size"))
        if key != self._font_key:
            self._font_key = key
            super().fonts()

    def set_place(self, text: str) -> None:
        if str(text) != self.place_text or self.line != self._head_line:
            self.place_text = str(text)
            self._layout_head()

    def set_layer_rows(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Take the rows of the Layers list (nothing is computed here)."""
        new = label_rows(rows)
        self.fonts()
        laid = None if self._geometry is None else self._geometry[0]  # the style of the last layout
        if new == self._rows and (not new or self._style() == laid):
            return
        count = len(self._rows)
        self._rows = new
        alive = {r["id"] for r in new}
        for layer_id in [k for k in self._items if k not in alive]:
            for item in self._items.pop(layer_id).values():
                self.body.delete(item)
                self._shows.pop(item, None)
        if len(new) != count:
            self._show_body()
        self._layout_rows()

    def refit(self) -> None:
        """The room for the card changed: show as many blocks as it holds."""
        self._layout_rows()

    # -- layout
    def _show_body(self) -> None:
        for widget in (self.rule, self.pad_top, self.body, self.pad_bottom):
            if self._rows:
                widget.grid()
            else:
                widget.grid_remove()

    def _layout_head(self) -> None:
        self.fonts()
        self._head_line = self.line
        height, _cut = draw_head(self.head, self, self._head_items, HEAD, self.place_text,
                                 self.head.card_width(), wrap=True)
        if int(self.head.cget("height")) != height:
            self.head.configure(height=height)
            if self._rows:
                self._layout_rows()

    def _new_items(self) -> dict[str, int]:
        body = self.body
        return {
            "back": body.create_rectangle(0, 0, 0, 0, width=0),
            "mark": body.create_rectangle(0, 0, 0, 0, width=0, fill=SELECTED_BAR),
            "square": body.create_rectangle(0, 0, 0, 0, outline=SQUARE_EDGE),
            "number": body.create_text(0, 0, anchor="e", fill=GRAY),
            "name": body.create_text(0, 0, anchor="w"),
            "layer": body.create_text(0, 0, anchor="w", fill=GRAY),
        }

    def _block(self) -> tuple[int, int, int, int]:
        """(height of a block with its share of the gaps, that share above, first line, gap of its two lines)."""
        small_line = int(self.small_font.metrics("linespace"))
        inner = max(self.margin // 8, 1)
        gap = inner + (self.margin + 1) // 2  # between two blocks: clearly more than inside one
        return small_line + inner + self.line + gap, gap // 2, small_line, inner

    def _blocks_that_fit(self, step: int, pad: int) -> int:
        """Up to SHOWN_ROWS whole blocks, fewer when the panel has no room for them (at least one)."""
        shown = min(len(self._rows), SHOWN_ROWS)
        room = None if self.room is None else self.room()
        if room is None or not shown:
            return shown
        around = int(self.head.cget("height")) + 1 + 2 * pad + 2  # head, rule, pads, frame
        return max(1, min(shown, (room - around) // step))

    def _style(self) -> tuple:
        """What the fonts and the display's scaling give a layout."""
        return self._font_key, self._block(), self.margin

    def _layout_rows(self) -> None:
        """Place the blocks only when something their places depend on changed; then fill them."""
        self.fonts()
        style = self._style()
        width = self.body.card_width()
        if (style, width) != self._measured_for:
            self._measured_for = (style, width)
            self._widths.clear()
            self._cuts.clear()
        _font_key, block, m = style
        step = self.row_height = block[0]
        pad = max(m // 2, 1)
        side = max(self.line - m // 2, 6)  # the color square
        number_right = m + side + m // 2 + max(
            [self._measure(NUMBER_ROOM)] + [self._measure(r["number"]) for r in self._rows])
        shown = self._blocks_that_fit(step, pad)
        several = len(self._rows) >= 2
        geometry = (style, width, number_right, shown,
                    tuple((r["id"], r["layer"], several and r["selected"]) for r in self._rows))
        if geometry != self._geometry:
            self._place_blocks(width, number_right, shown, side, pad)
            self._geometry = geometry
        self._fill_blocks(width - m - (number_right + m))

    def _place_blocks(self, width: int, number_right: int, shown: int, side: int, pad: int) -> None:
        """Coordinates, fonts, marking, layer names, scrolled region, height and scroll bar."""
        m, body, font, small = self.margin, self.body, self.body_font, self.small_font
        line = self.line
        step, above, small_line, inner = self._block()
        for frame in (self.pad_top, self.pad_bottom):
            frame.configure(height=pad)
        name_x = number_right + m
        several = len(self._rows) >= 2
        for k, row in enumerate(self._rows):
            items = self._items.get(row["id"])
            if items is None:
                items = self._items[row["id"]] = self._new_items()
            top = k * step
            first = top + above + small_line // 2  # the middle of the layer's name
            mid = top + above + small_line + inner + line // 2  # the middle of the label's line
            selected = several and row["selected"]
            body.coords(items["back"], 0, top, width, top + step)
            self._show(items["back"], fill=SELECTED_BG if selected else BG)
            body.coords(items["mark"], 0, top, max(m // 3, 2), top + step)
            self._show(items["mark"], state="normal" if selected else "hidden")
            body.coords(items["layer"], m, first)
            body.itemconfigure(items["layer"], text=self._cut(row["layer"], small, max(width - 2 * m, 1)),
                               font=small)
            body.coords(items["square"], m, mid - side // 2, m + side, mid - side // 2 + side)
            body.coords(items["number"], number_right, mid)
            body.itemconfigure(items["number"], font=font)
            body.coords(items["name"], name_x, mid)
            body.itemconfigure(items["name"], font=font)
        count = len(self._rows)
        self.shown_blocks = shown
        body.configure(height=max(shown * step, 1), scrollregion=(0, 0, width, count * step),
                       yscrollincrement=step)
        if count > shown:
            need = self.bar.winfo_reqwidth()
            if need <= 1:
                self.bar.update_idletasks()
                need = self.bar.winfo_reqwidth()
            self.bar_holder.configure(width=need)
            self.bar_holder.grid()
            self.bar.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        else:
            self.bar.place_forget()
            self.bar_holder.grid_remove()
            body.yview_moveto(0.0)

    def _fill_blocks(self, name_room: int) -> None:
        """What a move of the crosshair changes: number, label name, color square, gray or black."""
        for row in self._rows:
            items = self._items[row["id"]]
            self._show(items["square"], fill=row["color"] or BG, state="normal" if row["color"] else "hidden")
            self._show(items["number"], text=row["number"] or OUTSIDE)
            self._show(items["name"], text=self._cut(row["name"], self.body_font, max(name_room, 1)),
                       fill=TEXT if row["number"] else GRAY)

    def _show(self, item: int, **options: Any) -> None:
        """Set the options that differ from what the item shows."""
        shows = self._shows.setdefault(item, {})
        changed = {k: v for k, v in options.items() if shows.get(k) != v}
        if changed:
            self.body.itemconfigure(item, **changed)
            shows.update(changed)

    def _measure(self, text: str) -> int:
        width = self._widths.get(text)
        if width is None:
            width = self._widths[text] = self.body_font.measure(text)
        return width

    def _cut(self, text: str, font: Any, room: int) -> str:
        key = (text, font is self.small_font, room)
        cut = self._cuts.get(key)
        if cut is None:
            cut = self._cuts[key] = ellipsize(text, font, room)
        return cut

    # -- events
    def _index_at(self, y: int) -> int:
        return int(self.body.canvasy(y) // max(self.row_height, 1))

    def _row_at(self, y: int) -> Optional[dict]:
        k = self._index_at(y)
        return self._rows[k] if 0 <= k < len(self._rows) else None

    def _row_tip(self, _x: int, y: int) -> str:
        """The whole layer name and label name of a block that shows one of them cut."""
        row = self._row_at(y)
        if row is None:
            return ""
        items = self._items[row["id"]]
        if (self.body.itemcget(items["name"], "text") == row["name"]
                and self.body.itemcget(items["layer"], "text") == row["layer"]):
            return ""
        return f"{row['layer']}\n{row['name']}"

    def _on_click(self, event: Any) -> None:
        row = self._row_at(event.y)
        if row is not None and self.on_select is not None:
            self.on_select(row["id"])

    def _wheel(self, step: int) -> str:
        if len(self._rows) > self.shown_blocks:
            self.body.yview_scroll(step, "units")
        return "break"
