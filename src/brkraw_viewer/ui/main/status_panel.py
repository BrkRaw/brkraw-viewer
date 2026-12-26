from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Optional, Sequence, Union

from brkraw_viewer.ui.components.tooltip import Tooltip

WARN_COLOR = "#b45309"

Row = Union[tuple[str, str], tuple[str, str, bool], tuple[str, str, bool, str]]


class StatusPanel(ttk.Frame):
    """Name/value rows under the scan tree; a row flagged as warning is drawn in a warning color.

    A fourth item of a row is the tooltip of its value.
    """

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, padding=(0, 6, 0, 0))
        self.columnconfigure(1, weight=1)
        self._widgets: list[tuple[ttk.Label, ttk.Label]] = []
        self._rows: list[tuple[str, str, bool]] = []
        self._tips: list[Tooltip] = []  # one per value label; an empty text shows nothing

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
                return tip.text
        return ""

    def set_rows(self, rows: Sequence[Row]) -> None:
        norm: list[tuple[str, str, bool]] = []
        tips: list[str] = []
        for row in rows:
            name, value = str(row[0]), str(row[1])
            warn = bool(row[2]) if len(row) > 2 else False  # type: ignore[misc]
            norm.append((name, value, warn))
            tips.append(str(row[3]) if len(row) > 3 else "")  # type: ignore[misc]
        while len(self._widgets) < len(norm):
            i = len(self._widgets)
            a = ttk.Label(self, anchor="w")
            b = ttk.Label(self, anchor="w")
            a.grid(row=i, column=0, sticky="w", padx=(0, 8))
            b.grid(row=i, column=1, sticky="ew")
            self._widgets.append((a, b))
            self._tips.append(Tooltip(b, ""))
        for i, (a, b) in enumerate(self._widgets):
            if i < len(norm):
                name, value, warn = norm[i]
                a.configure(text=name)
                b.configure(text=value, foreground=WARN_COLOR if warn else "")
                self._tips[i].text = tips[i]
                a.grid()
                b.grid()
            else:
                a.grid_remove()
                b.grid_remove()
        self._rows = norm
