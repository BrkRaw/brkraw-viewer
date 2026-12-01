"""Y-axis control for plot windows: Auto (fit data and band) or manual min/max entries."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Tuple


def parse_range(lo: str, hi: str) -> Optional[Tuple[float, float]]:
    """(min, max) from two entry texts, or None when either is not a finite number or min >= max."""
    try:
        a, b = float(str(lo).strip()), float(str(hi).strip())
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(a) and math.isfinite(b)) or a >= b:
        return None
    return a, b


class YRangeControl(ttk.Frame):
    """Auto / Manual radio plus min and max entries; Apply or Enter commits, bad input is refused."""

    def __init__(self, parent: tk.Misc, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self._ylim: Optional[Tuple[float, float]] = None
        self.mode_var = tk.StringVar(master=self, value="auto")
        self.min_var = tk.StringVar(master=self, value="")
        self.max_var = tk.StringVar(master=self, value="")
        self.message_var = tk.StringVar(master=self, value="")
        ttk.Label(self, text="Y axis:").pack(side=tk.LEFT, padx=(0, 4))
        self.auto_radio = ttk.Radiobutton(self, text="Auto", value="auto", variable=self.mode_var, command=self._auto)
        self.auto_radio.pack(side=tk.LEFT)
        self.manual_radio = ttk.Radiobutton(self, text="Manual", value="manual", variable=self.mode_var, command=self.apply)
        self.manual_radio.pack(side=tk.LEFT, padx=(0, 4))
        self.min_entry = ttk.Entry(self, textvariable=self.min_var, width=9)
        self.min_entry.pack(side=tk.LEFT)
        ttk.Label(self, text="to").pack(side=tk.LEFT, padx=2)
        self.max_entry = ttk.Entry(self, textvariable=self.max_var, width=9)
        self.max_entry.pack(side=tk.LEFT)
        self.apply_button = ttk.Button(self, text="Apply", command=self.apply, width=6)
        self.apply_button.pack(side=tk.LEFT, padx=4)
        ttk.Label(self, textvariable=self.message_var, foreground="#b00020").pack(side=tk.LEFT)
        for entry in (self.min_entry, self.max_entry):
            entry.bind("<Return>", lambda _e: self.apply())

    @property
    def ylim(self) -> Optional[Tuple[float, float]]:
        """None for Auto, else the applied (min, max)."""
        return self._ylim

    def _auto(self) -> None:
        self._ylim = None
        self.message_var.set("")
        self._on_change()

    def set_auto(self) -> None:
        self.mode_var.set("auto")
        self._auto()

    def set_manual(self, lo, hi) -> bool:
        """Fill the entries and apply (what typing then pressing Apply does)."""
        self.min_var.set(str(lo))
        self.max_var.set(str(hi))
        return self.apply()

    def apply(self) -> bool:
        parsed = parse_range(self.min_var.get(), self.max_var.get())
        if parsed is None:
            self.message_var.set("Invalid range")
            return False
        self.message_var.set("")
        self.mode_var.set("manual")
        self._ylim = parsed
        self._on_change()
        return True
