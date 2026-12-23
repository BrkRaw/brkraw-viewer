"""The Colormap card of the side panel: positive and negative maps of the selected layer."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components.colour_bar import PreviewStrip
from brkraw_viewer.ui.windows.colormap_editor import ColormapEditor


def _fmt(value: float) -> str:
    return f"{float(value):.6g}"


class ColormapCard(ttk.LabelFrame):
    """Thin widgets over the controller's colour map callbacks; ``show`` fills them from its info dict."""

    def __init__(self, parent: tk.Misc, *, callbacks, on_changed: Callable[[], None]) -> None:
        super().__init__(parent, text="Colormap", padding=(4, 2))
        self._callbacks = callbacks
        self._on_changed = on_changed
        self.info: Optional[dict] = None
        self._synced: Optional[tuple] = None
        self.editor: Optional[ColormapEditor] = None
        self.columnconfigure(0, weight=1)
        self.pos_cmap = tk.StringVar(master=self, value="gray")
        self.neg_cmap = tk.StringVar(master=self, value="blues-w")
        self.negative = tk.BooleanVar(master=self, value=False)
        self.colorbar = tk.BooleanVar(master=self, value=False)
        self.pos_low, self.pos_high, self.neg_low, self.neg_high = (
            tk.StringVar(master=self, value="") for _ in range(4))
        self.error_var = tk.StringVar(master=self, value="")

        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="Positive").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.pos_combo = ttk.Combobox(head, textvariable=self.pos_cmap, state="readonly", width=9)
        self.pos_combo.grid(row=0, column=1, sticky="e")
        self.pos_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_pos_cmap())
        self.pos_entries = self._range_row(1, "+", self.pos_low, self.pos_high)

        neg_head = ttk.Frame(self)
        neg_head.grid(row=2, column=0, sticky="ew", pady=(3, 0))
        neg_head.columnconfigure(1, weight=1)
        self.neg_check = ttk.Checkbutton(neg_head, text="Negative", variable=self.negative, command=self._on_negative)
        self.neg_check.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.neg_combo = ttk.Combobox(neg_head, textvariable=self.neg_cmap, state="disabled", width=9)
        self.neg_combo.grid(row=0, column=1, sticky="e")
        self.neg_combo.bind("<<ComboboxSelected>>", lambda _e: self._change(neg_cmap=self.neg_cmap.get()))
        self.neg_entries = self._range_row(3, "-", self.neg_low, self.neg_high)

        copy = ttk.Frame(self)
        copy.grid(row=4, column=0, sticky="ew", pady=(3, 0))
        self.copy_to_neg = ttk.Button(copy, text="Copy range + to -", command=lambda: self._copy("+-"))
        self.copy_to_neg.pack(side=tk.LEFT)
        self.copy_to_pos = ttk.Button(copy, text="- to +", width=6, command=lambda: self._copy("-+"))
        self.copy_to_pos.pack(side=tk.LEFT, padx=(4, 0))
        self.preview = PreviewStrip(self)
        self.preview.grid(row=5, column=0, sticky="ew", pady=(3, 0))
        self.bar_check = ttk.Checkbutton(self, text="Colour bar on the main window", variable=self.colorbar,
                                         command=self._on_colorbar)
        self.bar_check.grid(row=6, column=0, sticky="w")
        self.edit_button = ttk.Button(self, text="Edit colour maps...", command=self._on_edit)
        self.edit_button.grid(row=7, column=0, sticky="w", pady=(2, 0))
        self._sync_edit()
        ttk.Label(self, textvariable=self.error_var, foreground="#b00020", wraplength=240).grid(
            row=8, column=0, sticky="w")

    def _range_row(self, row: int, side: str, low: tk.StringVar, high: tk.StringVar) -> tuple:
        frame = ttk.Frame(self)
        frame.grid(row=row, column=0, sticky="ew", pady=(2, 0))
        entries = []
        for text, var in (("Low", low), ("High", high)):
            ttk.Label(frame, text=text).pack(side=tk.LEFT, padx=(0, 3))
            entry = ttk.Entry(frame, textvariable=var, width=6)
            entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            entry.bind("<Return>", lambda _e, s=side: self.apply_range(s))
            entry.bind("<FocusOut>", lambda _e, s=side: self._focus_out(s))
            entries.append(entry)
        return tuple(entries)

    # ----- controller to widgets -----

    def show(self, info: Optional[dict], colorbar: bool) -> None:
        self.info = info
        self.colorbar.set(bool(colorbar))
        if info is None:
            self._synced = None
            self.preview.set_spec(None)
            return
        self.preview.set_spec({k: info[k] for k in ("cmap", "window", "negative", "neg_cmap", "neg_window")})
        key = (info["id"], info["cmap"], info["neg_cmap"], info["negative"], info["pos"], info["neg"], info["cmaps"])
        if key == self._synced:  # unrelated redraws keep what the user is typing
            return
        self._synced = key
        self.error_var.set("")
        self.pos_combo.configure(values=info["cmaps"])
        self.neg_combo.configure(values=info["cmaps"])
        self.pos_cmap.set(info["cmap"])
        self.neg_cmap.set(info["neg_cmap"])
        self.negative.set(bool(info["negative"]))
        for var, value in zip((self.pos_low, self.pos_high, self.neg_low, self.neg_high), (*info["pos"], *info["neg"])):
            var.set(_fmt(value))
        self.sync_states()

    def sync_states(self) -> None:
        """Put the disabled widgets back after all controls of the panel were switched on."""
        self._sync_edit()
        on = bool(self.info and self.info["negative"])
        self.neg_combo.configure(state="readonly" if on else "disabled")
        for widget in (*self.neg_entries, self.copy_to_neg, self.copy_to_pos):
            widget.configure(state="normal" if on else "disabled")

    def _sync_edit(self) -> None:
        usable = callable(getattr(self._callbacks, "on_viewer_save_colormap", None))
        self.edit_button.configure(state="normal" if usable else "disabled")

    # ----- user actions -----

    def _run(self, name: str, *args, **kwargs) -> None:
        handler = getattr(self._callbacks, name, None)
        if not callable(handler):
            return
        try:
            handler(*args, **kwargs)
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self.error_var.set("")
        self._on_changed()

    def _change(self, **fields) -> None:
        if self.info is not None:
            self._run("on_viewer_style_change", self.info["id"], **fields)

    def _on_pos_cmap(self) -> None:
        """A picked map is kept on either background; marked first, as the change redraws at once."""
        if self.info is None:
            return
        chosen = getattr(self._callbacks, "on_viewer_cmap_chosen", None)
        if callable(chosen):
            chosen(self.info["id"])
        self._change(cmap=self.pos_cmap.get())

    def _on_negative(self) -> None:
        if self.info is not None:
            self._run("on_viewer_negative", self.info["id"], bool(self.negative.get()))

    def _copy(self, direction: str) -> None:
        if self.info is not None:
            self._run("on_viewer_copy_range", self.info["id"], direction)

    def _on_colorbar(self) -> None:
        self._run("on_viewer_colorbar_change", bool(self.colorbar.get()))

    def _on_edit(self) -> None:
        """Open the editor window (one at a time), starting from the positive map of the selected layer."""
        if self.editor is not None and self.editor.winfo_exists():
            self.editor.deiconify()
            self.editor.lift()
            return
        start = self.info["cmap"] if self.info is not None else "reds-w"
        self.editor = ColormapEditor(self, callbacks=self._callbacks, start=start, on_saved=self._on_changed)

    def _focus_out(self, side: str) -> None:
        if self.info is None:
            return
        low, high = (self.pos_low, self.pos_high) if side == "+" else (self.neg_low, self.neg_high)
        shown = self.info["pos"] if side == "+" else self.info["neg"]
        if (low.get(), high.get()) != (_fmt(shown[0]), _fmt(shown[1])):
            self.apply_range(side)

    def apply_range(self, side: str) -> None:
        if self.info is None:
            return
        low, high = (self.pos_low, self.pos_high) if side == "+" else (self.neg_low, self.neg_high)
        try:
            lo, hi = float(low.get()), float(high.get())
        except ValueError:
            self.error_var.set(f"Low and High: got {low.get()!r} and {high.get()!r}, expected two numbers")
            return
        self._run("on_viewer_signed_range", self.info["id"], side, lo, hi)
