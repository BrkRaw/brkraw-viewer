"""The content of the Colormap section of the side panel: the negative map of the selected layer, the color
strip and the color bar switch. The positive map and range are those of the Layer box (layers_box)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components.color_bar import PreviewStrip
from brkraw_viewer.ui.windows.colormap_editor import ColormapEditor


def _fmt(value: float) -> str:
    return f"{float(value):.6g}"


class ColormapCard(ttk.Frame):
    """Thin widgets over the controller's colormap callbacks; ``show`` fills them from its info dict."""

    def __init__(self, parent: tk.Misc, *, callbacks, on_changed: Callable[[], None],
                 on_save: Optional[Callable[[], None]] = None,
                 on_resized: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent, padding=(4, 2))
        self._callbacks = callbacks
        self._on_save = on_save
        self._on_resized = on_resized
        self._on_changed = on_changed
        self.info: Optional[dict] = None
        self._synced: Optional[tuple] = None
        self.editor: Optional[ColormapEditor] = None
        self.columnconfigure(0, weight=1)
        self.neg_cmap = tk.StringVar(master=self, value="blues-w")
        self.negative = tk.BooleanVar(master=self, value=False)
        self.colorbar = tk.BooleanVar(master=self, value=False)
        self.neg_low, self.neg_high = (tk.StringVar(master=self, value="") for _ in range(2))
        self.error_var = tk.StringVar(master=self, value="")

        neg_head = ttk.Frame(self)
        neg_head.grid(row=0, column=0, sticky="ew")
        neg_head.columnconfigure(1, weight=1)
        self.neg_check = ttk.Checkbutton(neg_head, text="Negative", variable=self.negative, command=self._on_negative)
        self.neg_check.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.neg_combo = ttk.Combobox(neg_head, textvariable=self.neg_cmap, state="disabled", width=9)
        self.neg_combo.grid(row=0, column=1, sticky="e")
        self.neg_combo.bind("<<ComboboxSelected>>", lambda _e: self._change(neg_cmap=self.neg_cmap.get()))
        self.neg_range, self.neg_entries = self._range_row(1, self.neg_low, self.neg_high)

        self.copy_row = ttk.Frame(self)
        self.copy_row.grid(row=2, column=0, sticky="ew", pady=(3, 0))
        self.copy_to_neg = ttk.Button(self.copy_row, text="Copy range + to -", command=lambda: self._copy("+-"))
        self.copy_to_neg.pack(side=tk.LEFT)
        self.copy_to_pos = ttk.Button(self.copy_row, text="- to +", width=6, command=lambda: self._copy("-+"))
        self.copy_to_pos.pack(side=tk.LEFT, padx=(4, 0))
        self.neg_range.grid_remove()  # shown only while Negative is on
        self.copy_row.grid_remove()
        self.preview = PreviewStrip(self)
        self.preview.grid(row=3, column=0, sticky="ew", pady=(3, 0))
        self.bar_check = ttk.Checkbutton(self, text="Color bar on the main window", variable=self.colorbar,
                                         command=self._on_colorbar)
        self.bar_check.grid(row=4, column=0, sticky="w")
        # Side by side where the section is wide enough, else one under the other. Placed, so that the frame
        # asks for the wider button only and never makes the side panel wider.
        self.actions = ttk.Frame(self)
        self.actions.grid(row=5, column=0, sticky="ew", pady=(2, 0))
        self.edit_button = ttk.Button(self.actions, text="Edit colormaps...", command=self._on_edit)
        self.save_button = ttk.Button(self.actions, text="Save color bar...", command=self._save_bar)
        for widget in (self.actions, self.edit_button, self.save_button):
            widget.bind("<Configure>", lambda _e: self._arrange_actions(), add="+")
        self._action_size: tuple = ()
        self._arrange_actions()
        self._sync_edit()
        self._sync_save()
        ttk.Label(self, textvariable=self.error_var, foreground="#b00020", wraplength=240).grid(
            row=6, column=0, sticky="w")
        self.after_idle(self._hold_width)

    def _arrange_actions(self) -> None:
        first, second = self.edit_button, self.save_button
        widths = (first.winfo_reqwidth(), second.winfo_reqwidth())
        heights = (first.winfo_reqheight(), second.winfo_reqheight())
        beside = widths[0] + 4 + widths[1] <= self.actions.winfo_width()
        first.place(x=0, y=0)
        second.place(x=widths[0] + 4 if beside else 0, y=0 if beside else heights[0] + 2)
        size = (max(widths), max(heights) if beside else heights[0] + 2 + heights[1])
        if size != self._action_size:
            self._action_size = size
            self.actions.configure(width=size[0], height=size[1])
            if self._on_resized is not None:
                self._on_resized()

    def _range_row(self, row: int, low: tk.StringVar, high: tk.StringVar) -> tuple:
        frame = ttk.Frame(self)
        frame.grid(row=row, column=0, sticky="ew", pady=(2, 0))
        entries = []
        for text, var in (("Low", low), ("High", high)):
            ttk.Label(frame, text=text).pack(side=tk.LEFT, padx=(0, 3))
            entry = ttk.Entry(frame, textvariable=var, width=6)
            entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
            entry.bind("<Return>", lambda _e: self.apply_range())
            entry.bind("<FocusOut>", lambda _e: self._focus_out())
            entries.append(entry)
        return frame, tuple(entries)

    def _hold_width(self) -> None:
        """The column keeps the width of the hidden rows, so that switching Negative never moves the panel."""
        try:
            self.columnconfigure(0, minsize=max(self.neg_range.winfo_reqwidth(), self.copy_row.winfo_reqwidth()))
        except tk.TclError:
            pass

    # ----- controller to widgets -----

    def show(self, info: Optional[dict], colorbar: bool) -> None:
        self.info = info
        self.colorbar.set(bool(colorbar))
        if info is None:
            self._synced = None
            self.preview.set_spec(None)
            self._sync_save()
            return
        self._sync_save()
        self.preview.set_spec({k: info[k] for k in ("cmap", "window", "negative", "neg_cmap", "neg_window")})
        key = (info["id"], info["neg_cmap"], info["negative"], info["neg"], info["cmaps"])
        if key == self._synced:  # unrelated redraws keep what the user is typing
            return
        self._synced = key
        self.error_var.set("")
        self.neg_combo.configure(values=info["cmaps"])
        self.neg_cmap.set(info["neg_cmap"])
        self.negative.set(bool(info["negative"]))
        for var, value in zip((self.neg_low, self.neg_high), info["neg"]):
            var.set(_fmt(value))
        self.sync_states()

    def sync_states(self) -> None:
        """Put the disabled widgets back after all controls of the panel were switched on."""
        self._sync_edit()
        self._sync_save()
        on = bool(self.info and self.info["negative"])
        self.neg_combo.configure(state="readonly" if on else "disabled")
        for widget in (*self.neg_entries, self.copy_to_neg, self.copy_to_pos):
            widget.configure(state="normal" if on else "disabled")
        for row in (self.neg_range, self.copy_row):
            if on:
                row.grid()
            else:
                row.grid_remove()
        self._hold_width()

    def _sync_edit(self) -> None:
        usable = callable(getattr(self._callbacks, "on_viewer_save_colormap", None))
        self.edit_button.configure(state="normal" if usable else "disabled")

    def _sync_save(self) -> None:
        """The bar can be saved for a row with a map, with the bar on the main window or not."""
        self.save_button.configure(state="normal" if self.info and self._on_save else "disabled")

    # ----- user actions -----

    def _save_bar(self) -> None:
        if self._on_save is not None:
            self._on_save()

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

    def _on_negative(self) -> None:
        if self.info is not None:
            self._run("on_viewer_negative", self.info["id"], bool(self.negative.get()))

    def _copy(self, direction: str) -> None:
        if self.info is not None:
            self._run("on_viewer_copy_range", self.info["id"], direction)

    def _on_colorbar(self) -> None:
        self._run("on_viewer_colorbar_change", bool(self.colorbar.get()))

    def _on_edit(self) -> None:
        self.open_editor()

    def open_editor(self, *, layer_id: Optional[str] = None) -> None:
        """Open the editor window (one at a time), starting from the Colormap of the Layer box; with a
        ``layer_id`` it opens on N colors for that label layer."""
        if self.editor is not None and self.editor.winfo_exists():
            self.editor.deiconify()
            self.editor.lift()
        else:
            start = self.info["cmap"] if self.info is not None else "reds-w"
            self.editor = ColormapEditor(self, callbacks=self._callbacks, start=start, on_saved=self._on_changed)
        if layer_id is not None:
            self.editor.use_layer(layer_id)

    def _focus_out(self) -> None:
        if self.info is None:
            return
        shown = self.info["neg"]
        if (self.neg_low.get(), self.neg_high.get()) != (_fmt(shown[0]), _fmt(shown[1])):
            self.apply_range()

    def apply_range(self) -> None:
        """Send Low and High of the negative side."""
        if self.info is None:
            return
        low, high = self.neg_low.get(), self.neg_high.get()
        try:
            lo, hi = float(low), float(high)
        except ValueError:
            self.error_var.set(f"Low and High: got {low!r} and {high!r}, expected two numbers")
            return
        self._run("on_viewer_signed_range", self.info["id"], "-", lo, hi)
