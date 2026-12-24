"""Size ttk.Treeview columns to their content."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Dict

PAD = 20
TREE_PAD = 28  # the #0 column also holds the item indicator
CELL_PAD = 8  # inner cell margin; text wider than this allows is shown cut
MIN_WIDTH = 48
MAX_WIDTH = 480
FLEX_MIN = 120
FLEX_PREFERRED = 420


def ellipsize(text: str, font: tkfont.Font, width: int) -> str:
    """``text``, or its longest start that fits ``width`` px with "..." after it (whole characters only)."""
    if font.measure(text) <= width:
        return text
    low, high = 0, len(text) - 1
    while low < high:
        mid = (low + high + 1) // 2
        if font.measure(text[:mid].rstrip() + "...") <= width:
            low = mid
        else:
            high = mid - 1
    return text[:low].rstrip() + "..."


def style_font(tree: tk.Misc, style: str, default: str) -> tkfont.Font:
    """The font a ttk ``style`` draws with (``default`` when the style names none)."""
    name = str(ttk.Style(tree).lookup(style, "font") or default)
    try:
        # not nametofont(): it takes no root before Python 3.10
        return tkfont.Font(root=tree, name=name, exists=True)
    except tk.TclError:
        return tkfont.Font(root=tree, font=name)


def content_widths(tree: ttk.Treeview, pad: int = PAD) -> Dict[str, int]:
    """Width each column needs: the longest cell or the heading, plus padding (no maximum)."""
    body = style_font(tree, "Treeview", "TkDefaultFont")
    head = style_font(tree, "Treeview.Heading", "TkHeadingFont")
    out: Dict[str, int] = {}
    for col in ("#0", *tree.cget("columns")):
        widest = head.measure(str(tree.heading(col, "text"))) + pad
        for item in tree.get_children():
            value = tree.item(item, "text") if col == "#0" else tree.set(item, col)
            widest = max(widest, body.measure(str(value)) + (TREE_PAD if col == "#0" else pad))
        out[str(col)] = max(widest, MIN_WIDTH)
    return out


def cut_text_at(tree: ttk.Treeview, x: int, y: int) -> str:
    """Full text of the cell at (x, y) when its column is too narrow for it, else an empty string."""
    item, column = tree.identify_row(y), tree.identify_column(x)
    if not item or not column:
        return ""
    index = int(column.lstrip("#"))
    col = "#0" if index == 0 else str(tree.cget("columns")[index - 1])
    text = str(tree.item(item, "text") if col == "#0" else tree.set(item, col))
    body = style_font(tree, "Treeview", "TkDefaultFont")
    need = body.measure(text) + (TREE_PAD if col == "#0" else CELL_PAD)
    return text if need > int(tree.column(col, "width")) else ""


def fitted_width(tree: ttk.Treeview, flex: str) -> int:
    """Tree width that shows the columns; the flexible column counts up to FLEX_PREFERRED."""
    total = 0
    for col, need in content_widths(tree).items():
        total += min(max(need, FLEX_MIN), FLEX_PREFERRED) if col == flex else min(need, MAX_WIDTH)
    return total + 4


def fit_columns(tree: ttk.Treeview, flex: str, keep_content: bool = False) -> None:
    """Fixed columns get their content width; ``flex`` takes what is left of the tree.

    With ``keep_content`` the flexible column is never narrower than its content.
    """
    widths = content_widths(tree)
    need = widths.pop(flex)
    fixed = 0
    for col, width in widths.items():
        width = min(width, MAX_WIDTH)
        fixed += width
        tree.column(col, width=width, minwidth=width, stretch=False)
    floor = min(need, MAX_WIDTH) if keep_content else FLEX_MIN
    rest = max(tree.winfo_width() - fixed - 2, floor)
    tree.column(flex, width=rest, minwidth=floor, stretch=True)


def attach_xscroll(tree: ttk.Treeview) -> ttk.Scrollbar:
    """Horizontal scroll bar along the bottom of ``tree``, shown only when columns do not fit."""
    bar = ttk.Scrollbar(tree, orient="horizontal", command=tree.xview)

    def _set(first: str, last: str) -> None:
        if float(first) <= 0.0 and float(last) >= 1.0:
            bar.place_forget()
        else:
            bar.place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")
        bar.set(first, last)

    tree.configure(xscrollcommand=_set)
    return bar
