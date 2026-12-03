"""Small square icon buttons for the side panel tool rows (Segment tool, ROI tool).

The icons are drawn with pixel puts (no font glyphs, no asset files), like the Layers box row. A
button keeps the action name as its text (tests, accessibility) and shows only the image
(compound="image"); a hover tooltip names the action.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Sequence

from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP

ICON_SIZE = 13
_NORMAL = "#222222"
_DISABLED = "#a0a0a0"


def _rects(kind: str) -> list[tuple[int, int, int, int]]:
    """Filled rectangles (x0, y0, x1, y1; end exclusive) that draw ``kind`` on a 13x13 grid."""
    n = ICON_SIZE
    r: list[tuple[int, int, int, int]] = []
    if kind in ("plus", "minus"):
        r.append((1, 5, n - 1, 8))
        if kind == "plus":
            r.append((5, 1, 8, n - 1))
    elif kind == "rename":  # a pencil along the diagonal
        r += [(i, n - 2 - i, i + 3, n - 1 - i) for i in range(1, 10)]
        r.append((1, 10, 4, 12))
    elif kind == "plot":  # axes and a rising line
        r += [(1, 1, 3, n - 1), (1, n - 3, n - 1, n - 1)]
        r += [(3 + i, 8 - i, 5 + i, 9 - i) for i in range(0, 7)]
    elif kind == "import":  # a down arrow into a tray
        r += [(5, 1, 8, 6), (1, n - 3, n - 1, n - 1), (1, 8, 3, n - 3), (n - 3, 8, n - 1, n - 3)]
        r += [(6 - i, 5 + i, 7 + i, 6 + i) for i in range(0, 4)]
    elif kind == "save":  # a floppy disk
        r += [(1, 1, n - 1, 2), (1, n - 2, n - 1, n - 1), (1, 1, 2, n - 1), (n - 2, 1, n - 1, n - 1)]
        r += [(3, 1, 10, 5), (3, 8, 10, n - 1)]
    elif kind == "undo":  # an arrow turning left
        r += [(2, 6, 11, 8), (10, 6, 12, 10), (9, 9, 12, 11)]
        r += [(2 + i, 6 - i, 3 + i, 7 + i) for i in range(1, 4)]
    elif kind == "crosshair":  # a cross with a gap in the middle
        r += [(6, 1, 7, 5), (6, 8, 7, n - 1), (1, 6, 5, 7), (8, 6, n - 1, 7)]
    elif kind == "square":  # an outlined square
        r += [(2, 2, n - 2, 3), (2, n - 3, n - 2, n - 2), (2, 2, 3, n - 2), (n - 3, 2, n - 2, n - 2)]
    elif kind == "circle":  # an outlined circle
        r += [(4, 1, 9, 2), (4, n - 2, 9, n - 1), (1, 4, 2, 9), (n - 2, 4, n - 1, 9)]
        r += [(2, 2, 4, 4), (9, 2, 11, 4), (2, 9, 4, 11), (9, 9, 11, 11)]
    elif kind == "gear":  # a ring with four teeth
        r += [(3, 3, 10, 5), (3, 8, 10, 10), (3, 3, 5, 10), (8, 3, 10, 10)]
        r += [(5, 1, 8, 3), (5, 10, 8, 12), (1, 5, 3, 8), (10, 5, 12, 8)]
    elif kind == "brush":  # a brush: handle and a thick tip
        r += [(1 + i, 10 - i, 3 + i, 12 - i) for i in range(0, 5)]
        r += [(6, 3, 11, 8), (8, 1, 12, 5)]
    elif kind == "eraser":  # a slanted block with a base line
        r += [(2 + i, 8 - i, 8 + i, 10 - i) for i in range(0, 4)]
        r += [(5, 3, 11, 4), (1, n - 2, n - 1, n - 1)]
    elif kind == "fill":  # a bucket with a drop
        r += [(2, 5, 10, 11), (4, 3, 8, 5), (10, 8, 12, 11), (11, 11, 12, 12)]
    elif kind == "lasso":  # a loop with a tail
        r += [(4, 1, 9, 2), (2, 2, 4, 3), (9, 2, 11, 3), (1, 3, 2, 6), (11, 3, 12, 6)]
        r += [(2, 6, 4, 7), (9, 6, 11, 7), (4, 7, 9, 8), (6, 8, 8, 11), (5, 11, 7, 12)]
    elif kind == "play":  # a right-pointing triangle
        r += [(3, 1 + i, 3 + (i + 1 if i < 6 else 12 - i), 2 + i) for i in range(0, 11)]
    elif kind == "delete":  # a cross
        r += [(1 + i, 1 + i, 3 + i, 3 + i) for i in range(0, 10)]
        r += [(10 - i, 1 + i, 12 - i, 3 + i) for i in range(0, 10)]
    else:
        raise ValueError(f"unknown icon {kind!r}")
    return r


def make_icon(master: tk.Misc, kind: str, color: str = _NORMAL) -> tk.PhotoImage:
    img = tk.PhotoImage(master=master, width=ICON_SIZE, height=ICON_SIZE)
    for x0, y0, x1, y1 in _rects(kind):
        img.put(color, to=(max(x0, 0), max(y0, 0), min(x1, ICON_SIZE), min(y1, ICON_SIZE)))
    return img


def icon_button(
    parent: tk.Misc, kind: str, tip: str, command: Optional[Callable[[], None]], *, state: str = "normal"
) -> ttk.Button:
    """A small square ttk button: icon only, the action name as text, a tooltip naming the action."""
    normal = make_icon(parent, kind, _NORMAL)
    disabled = make_icon(parent, kind, _DISABLED)
    btn = ttk.Button(parent, text=tip, image=(normal, "disabled", disabled), compound="image", command=command, width=2)
    btn._icons = (normal, disabled)  # type: ignore[attr-defined]  # keep the images alive
    btn.tooltip = Tooltip(btn, tip)  # type: ignore[attr-defined]
    if state != "normal":
        btn.configure(state=state)
    return btn


def icon_row(parent: tk.Misc, buttons: Sequence[tk.Misc], *, gap: int = COL_GAP // 2) -> None:
    """Put ``buttons`` into ONE right-aligned row of ``parent`` (all the same size by construction)."""
    for child in parent.grid_slaves(row=0):
        child.grid_forget()
    parent.columnconfigure(0, weight=1)
    for idx, btn in enumerate(buttons, start=1):
        btn.grid(row=0, column=idx, sticky="ns", padx=(0 if idx == 1 else gap, 0))
        parent.columnconfigure(idx, weight=0)


def icon_toggle(
    parent: tk.Misc, kind: str, tip: str, *, variable: tk.Variable, value: str, command: Optional[Callable[[], None]]
) -> ttk.Radiobutton:
    """A small square icon toggle (a toolbutton radio): pressed while ``variable`` equals ``value``."""
    normal = make_icon(parent, kind, _NORMAL)
    disabled = make_icon(parent, kind, _DISABLED)
    btn = ttk.Radiobutton(
        parent, text=tip, image=(normal, "disabled", disabled), compound="image", style="Toolbutton",
        variable=variable, value=value, command=command, width=2,
    )
    btn._icons = (normal, disabled)  # type: ignore[attr-defined]
    btn.tooltip = Tooltip(btn, tip)  # type: ignore[attr-defined]
    return btn


def icon_check(
    parent: tk.Misc, kind: str, tip: str, *, variable: tk.Variable, command: Optional[Callable[[], None]],
    state: str = "normal",
) -> ttk.Checkbutton:
    """A small square icon toggle button (a toolbutton check): pressed while ``variable`` is true."""
    normal = make_icon(parent, kind, _NORMAL)
    disabled = make_icon(parent, kind, _DISABLED)
    btn = ttk.Checkbutton(
        parent, text=tip, image=(normal, "disabled", disabled), compound="image", style="Toolbutton",
        variable=variable, command=command, width=2,
    )
    btn._icons = (normal, disabled)  # type: ignore[attr-defined]
    btn.tooltip = Tooltip(btn, tip)  # type: ignore[attr-defined]
    if state != "normal":
        btn.configure(state=state)
    return btn
