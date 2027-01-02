"""Fit controls below the Segment tool's drawing controls."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from brkraw_viewer.app.controller.fit_label import DIRECTIONS, RANGES, fit_options
from brkraw_viewer.ui.components.tooltip import Tooltip
from .layout import COL_GAP, ROW_GAP
from .paint_tool import _number


class FitBox(ttk.Frame):
    def __init__(self, parent, *, callbacks) -> None:
        super().__init__(parent)
        self._press = getattr(callbacks, "on_viewer_fit", None)
        self._preview = getattr(callbacks, "on_viewer_fit_preview", None)
        self._state = getattr(callbacks, "viewer_fit_state", None)
        self._save = getattr(callbacks, "on_fit_prefs_change", None)
        getter = getattr(callbacks, "fit_prefs", None)
        saved = getter() if callable(getter) else {}
        self._saved = fit_options(saved if isinstance(saved, dict) else {}, saved=True)
        self.distance_var = tk.StringVar(self, f"{self._saved['distance']:g}")
        self.direction_var = tk.StringVar(self, DIRECTIONS[self._saved["direction"]])
        self.smoothness_var = tk.StringVar(self, f"{self._saved['smoothness']:g}")
        self.three_d_var = tk.BooleanVar(self, self._saved["three_d"])
        self.preview_var = tk.BooleanVar(self, False)

        self.columnconfigure(1, weight=1)
        actions = ttk.Frame(self)
        actions.grid(row=0, column=0, columnspan=2, sticky="ew")
        actions.columnconfigure(0, weight=1)
        self.button = ttk.Button(actions, text="Fit to image", command=self._apply)
        self.preview = ttk.Checkbutton(actions, text="Preview", variable=self.preview_var, command=self._show)
        self.three_d = ttk.Checkbutton(actions, text="3D", variable=self.three_d_var)
        for column, (widget, tip) in enumerate((
            (self.button, "Fit the active label to the chosen image."),
            (self.preview, "Show the fitted edge in white before changing the label."),
            (self.three_d, "Turn off 3D to fit each slice separately."),
        )):
            widget.grid(row=0, column=column, sticky="ew", padx=(COL_GAP if column else 0, 0))
            widget.tooltip = Tooltip(widget, tip)

        ttk.Style(self).configure("FitBad.TSpinbox", foreground="#b00020", fieldbackground="#fde8ea")
        self.distance = ttk.Spinbox(self, textvariable=self.distance_var, width=5,
                                    from_=0.01, to=10, increment=0.05)
        self.direction = ttk.Combobox(self, textvariable=self.direction_var, width=12,
                                      values=tuple(DIRECTIONS.values()), state="readonly")
        self.smoothness = ttk.Spinbox(self, textvariable=self.smoothness_var, width=5,
                                      from_=0.1, to=10, increment=0.1)
        for row, (title, widget, tip) in enumerate((
            ("Distance (mm)", self.distance, "Set how far the label edge can move in millimeters."),
            ("Direction", self.direction, "Choose whether the label can grow, shrink, or do both."),
            ("Smoothness", self.smoothness, "Use a higher value for a smoother edge."),
        ), 1):
            ttk.Label(self, text=title).grid(row=row, column=0, sticky="w", padx=(0, COL_GAP))
            widget.grid(row=row, column=1, sticky="ew", pady=(ROW_GAP, 0))
            widget.tooltip = Tooltip(widget, tip)

        for var in (self.distance_var, self.direction_var, self.smoothness_var, self.three_d_var):
            var.trace_add("write", self._changed)
        self.refresh()

    def options(self) -> dict:
        options = {"three_d": self.three_d_var.get(),
                   "direction": next((k for k, v in DIRECTIONS.items() if v == self.direction_var.get()), None)}
        for key, (_, low, high) in RANGES.items():
            value = _number(getattr(self, key + "_var").get())
            valid = value is not None and low <= value <= high
            getattr(self, key).configure(style="TSpinbox" if valid else "FitBad.TSpinbox")
            options[key] = value
        return options

    def _changed(self, *_args) -> None:
        options = self.options()
        if options != self._saved and callable(self._save):
            self._saved = options
            self._save(options)
        if self.preview_var.get():
            self._show()

    def _show(self) -> None:
        if callable(self._preview):
            self._preview(self.options() if self.preview_var.get() else None)
        self.refresh()

    def _apply(self) -> None:
        if callable(self._press):
            self._press(self.options())
            self.refresh()

    def refresh(self) -> None:
        state = self._state() if callable(self._state) else {}
        enabled = state.get("enabled") and callable(self._press)
        for widget in (self.distance, self.smoothness, self.three_d):
            widget.configure(state="normal" if enabled else "disabled")
        self.direction.configure(state="readonly" if enabled else "disabled")
        self.preview.configure(state="normal" if enabled and callable(self._preview) else "disabled")
        self.button.configure(state="normal" if enabled and not state.get("busy") else "disabled")
