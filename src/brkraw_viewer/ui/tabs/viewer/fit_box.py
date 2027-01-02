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
        self._trim = getattr(callbacks, "on_viewer_trim", None)
        self._fill = getattr(callbacks, "on_viewer_fill_holes", None)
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
        self.width_var = tk.StringVar(self, f"{self._saved['width']:g}")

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
            (self.three_d, "Turn off 3D to fit and fill holes separately in each slice."),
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
        self.width = ttk.Spinbox(self, textvariable=self.width_var, width=4,
                                 from_=0.05, to=5, increment=0.05)
        trim_tip = ("Remove parts thinner than Width outside the main part of the label. "
                    "Thin parts of the brain can be removed too.")
        for row, (title, widget, tip) in enumerate((
            ("Distance (mm)", self.distance, "Set how far the label edge can move in millimeters."),
            ("Direction", self.direction, "Choose whether the label can grow, shrink, or do both."),
            ("Smoothness", self.smoothness, "Use a higher value for a smoother edge."),
            ("Width (mm)", self.width, trim_tip),
        ), 1):
            label = ttk.Label(self, text=title)
            label.grid(row=row, column=0, sticky="w", padx=(0, COL_GAP))
            if widget is self.width:
                label.tooltip = Tooltip(label, tip)
            widget.grid(row=row, column=1, sticky="ew", pady=(ROW_GAP, 0))
            widget.tooltip = Tooltip(widget, tip)

        cleanup = ttk.Frame(self)
        cleanup.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        cleanup.columnconfigure((0, 1), weight=1, uniform="cleanup")
        self.trim = ttk.Button(cleanup, text="Trim outside", command=lambda: self._apply(self._trim))
        self.trim.grid(row=0, column=0, sticky="ew", padx=(0, COL_GAP // 2))
        self.trim.tooltip = Tooltip(self.trim, trim_tip)
        self.fill = ttk.Button(cleanup, text="Fill holes", command=lambda: self._apply(self._fill))
        self.fill.grid(row=0, column=1, sticky="ew", padx=(COL_GAP // 2, 0))
        self.fill.tooltip = Tooltip(self.fill, "Fill enclosed holes. With 3D off, holes open to adjacent "
                                               "slices are filled too.")

        slot = ttk.Frame(self)
        slot.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.progress = ttk.Progressbar(slot, mode="indeterminate")
        slot.configure(height=self.progress.winfo_reqheight())
        self._progress_timer = None
        for var in (self.distance_var, self.direction_var, self.smoothness_var, self.three_d_var):
            var.trace_add("write", self._changed)
        self.width_var.trace_add("write", self._save_options)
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

    def _save_options(self, *_args) -> None:
        options = self.options()
        if options != self._saved and callable(self._save):
            self._saved = options
            self._save(options)

    def _changed(self, *_args) -> None:
        self._save_options()
        if self.preview_var.get():
            self._show()

    def _show(self) -> None:
        if callable(self._preview):
            self._preview(self.options() if self.preview_var.get() else None)
        self.refresh()

    def _apply(self, command=None) -> None:
        command = self._press if command is None else command
        if callable(command):
            command(self.options())
            self.refresh()

    def _start_progress(self) -> None:
        self._progress_timer = None
        if callable(self._state) and self._state().get("working"):
            self.progress.place(x=0, y=0, relwidth=1)
            self.progress.start()

    def _update_progress(self, working) -> None:
        if working:
            if self._progress_timer is None and not self.progress.winfo_manager():
                self._progress_timer = self.after(300, self._start_progress)
        else:
            if self._progress_timer is not None:
                self.after_cancel(self._progress_timer)
                self._progress_timer = None
            if self.progress.winfo_manager():
                self.progress.stop()
                self.progress.place_forget()

    def refresh(self) -> None:
        state = self._state() if callable(self._state) else {}
        self._update_progress(state.get("working"))
        enabled = state.get("enabled") and callable(self._press)
        for widget in (self.distance, self.smoothness, self.three_d, self.width):
            widget.configure(state="normal" if enabled else "disabled")
        self.direction.configure(state="readonly" if enabled else "disabled")
        self.preview.configure(state="normal" if enabled and callable(self._preview) else "disabled")
        for button, command in ((self.button, self._press), (self.trim, self._trim), (self.fill, self._fill)):
            available = enabled and callable(command) and not state.get("busy")
            button.configure(state="normal" if available else "disabled")
