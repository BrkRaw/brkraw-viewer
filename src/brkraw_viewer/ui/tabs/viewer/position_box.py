"""The position choice of the slice row: one small drop-down and one button (zero here / clear)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from brkraw_viewer.core.position import MODES
from brkraw_viewer.ui.components.tooltip import Tooltip

CHOICES = {"number": "No.", "scanner": "Scan", "zero": "Zero"}
NAMES = {"number": "Number (voxel)", "scanner": "Scanner (mm)", "zero": "From zero (mm)"}


class PositionBox(ttk.Frame):
    """``on_mode`` gets "number", "scanner" or "zero"; ``on_zero`` is the button."""

    def __init__(self, parent: tk.Misc, *, on_mode: Callable[[str], None], on_zero: Callable[[], None]) -> None:
        super().__init__(parent)
        self._on_mode = on_mode
        self.var = tk.StringVar(master=self, value=CHOICES["number"])
        self.combo = ttk.Combobox(self, textvariable=self.var, state="readonly", width=5,
                                  values=[CHOICES[m] for m in MODES])
        self.combo.pack(side=tk.LEFT)
        self.combo.bind("<<ComboboxSelected>>", lambda _e: self._chosen())
        self.button = tk.Button(self, text="0", width=1, padx=2, pady=0, takefocus=0, command=on_zero,
                                state=tk.DISABLED)
        self.button.pack(side=tk.LEFT, padx=(2, 0), fill=tk.Y)
        self.combo_tip = Tooltip(self.combo, "")
        self.button_tip = Tooltip(self.button, "")
        self.show({})

    def _chosen(self) -> None:
        for mode, text in zip(MODES, self.combo.cget("values")):
            if text == self.var.get():
                self.combo.selection_clear()
                self._on_mode(mode)
                return

    def show(self, state: dict) -> None:
        """Follow ``state`` (``mode``, ``world``, ``has_zero``, ``ready``, ``space``)."""
        mode = state.get("mode", "number")
        nifti = state.get("world") == "World"
        choices = dict(CHOICES, scanner="World") if nifti else CHOICES
        names = dict(NAMES, scanner="World of the NIfTI affine (mm)") if nifti else NAMES
        self.combo.configure(values=[choices[m] for m in MODES])
        self.var.set(choices[mode])
        tip = f"Position: {names[mode]}. Choices: " + ", ".join(names[m] for m in MODES)
        if mode == "zero" and state.get("space") == "subject_ras":
            tip += ". + is toward R (x), A (y), S (z)"
        self.combo_tip.text = tip
        has_zero = bool(state.get("has_zero"))
        self.button.configure(text="\u00d7" if has_zero else "0",
                              state=tk.NORMAL if state.get("ready") else tk.DISABLED)
        self.button_tip.text = "Clear the zero point" if has_zero else "Set the zero point at the crosshair"
