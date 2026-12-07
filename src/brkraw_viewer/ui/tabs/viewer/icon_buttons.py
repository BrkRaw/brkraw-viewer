"""Small square icon buttons for the side panel tool rows (Segment tool, ROI tool).

The icons are anti-aliased vector icons (ui/icons.py). A
button keeps the action name as its text (tests, accessibility) and shows only the image
(compound="image"); a hover tooltip names the action.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Sequence

from brkraw_viewer.ui import icons
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP

_NORMAL = icons.NORMAL
_DISABLED = icons.DISABLED
_SELECTED = icons.ACCENT


def make_icon(master: tk.Misc, kind: str, color: str = _NORMAL):
    """A vector icon (see ``brkraw_viewer.ui.icons``), sized to the display scaling."""
    return icons.get_icon(master, kind, color, size=icons.pixel_size(master, icons.DENSE_SIZE))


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
