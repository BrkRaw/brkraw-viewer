from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Optional, Sequence, Union

WARN_COLOUR = "#b45309"

Row = Union[tuple[str, str], tuple[str, str, bool]]


class StatusPanel(ttk.Frame):
    """Name/value rows under the scan tree; a row flagged as warning is drawn in a warning colour."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, padding=(0, 6, 0, 0))
        self.columnconfigure(1, weight=1)
        self._widgets: list[tuple[ttk.Label, ttk.Label]] = []
        self._rows: list[tuple[str, str, bool]] = []

    @property
    def rows(self) -> list[tuple[str, str, bool]]:
        """The rows now shown as (name, value, warning)."""
        return list(self._rows)

    def value_of(self, name: str) -> Optional[str]:
        for n, v, _w in self._rows:
            if n == name:
                return v
        return None

    def set_rows(self, rows: Sequence[Row]) -> None:
        norm: list[tuple[str, str, bool]] = []
        for row in rows:
            name, value = str(row[0]), str(row[1])
            warn = bool(row[2]) if len(row) > 2 else False  # type: ignore[misc]
            norm.append((name, value, warn))
        while len(self._widgets) < len(norm):
            i = len(self._widgets)
            a = ttk.Label(self, anchor="w")
            b = ttk.Label(self, anchor="w")
            a.grid(row=i, column=0, sticky="w", padx=(0, 8))
            b.grid(row=i, column=1, sticky="ew")
            self._widgets.append((a, b))
        for i, (a, b) in enumerate(self._widgets):
            if i < len(norm):
                name, value, warn = norm[i]
                a.configure(text=name)
                b.configure(text=value, foreground=WARN_COLOUR if warn else "")
                a.grid()
                b.grid()
            else:
                a.grid_remove()
                b.grid_remove()
        self._rows = norm
