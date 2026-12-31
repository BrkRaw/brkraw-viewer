"""The colormap editor window, opened from the Colormap section.

The rows, texts and their order are the approved ColormapEditor mockup; the second kind of map, N colors
for labels, takes the place of the stop rows. The maps and their files are the
controller's (``viewer_colormap_*`` and ``on_viewer_save_colormap*``); the pictures use
``core.colormaps.build_table``, so the editor shows what a layer draws.
"""
from __future__ import annotations

import random
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Optional

import numpy as np

from brkraw_viewer.core import colormaps, randomcolors
from brkraw_viewer.ui.assets import apply_window_icon
from brkraw_viewer.ui.components import color_picker
from brkraw_viewer.ui.components.color_bar import _photo

ONE_WAY_NOTE = "one-direction map: Low at the left, High at the right"
LOW_LABELS = (("map", "Map color"), ("white", "White"), ("transparent", "Transparent"))
NOTE = "A signed layer uses two of these maps, one per side, chosen in the Colormap section."
NEW_STOP = (0.5, "#c2410c")
STOPS_KIND = "stops"
LABELS_TITLE = "Labels (N colors)"
LABELS_NOTE = "each label takes one color, in index order"
DEFAULT_N = 24
_PAD = 8  # room for the stop triangles at Low and High
_BAR_HEIGHT = 44


class ColormapEditor(tk.Toplevel):
    """Start from a map, edit its color stops, save it (alone or as one side of a pair)."""

    def __init__(self, parent: tk.Misc, *, callbacks, start: str = "reds-w",
                 on_saved: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.title("Colormap editor")
        self.geometry("780x640")
        self.minsize(680, 560)
        self._callbacks = callbacks
        self._on_saved = on_saved
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.stops: list = []
        self.rows: list = []
        self.pair_dialog: Optional[tk.Toplevel] = None
        self.colors: list = []  # of the kind "labels", in index order
        self.seed = 0
        self.layer_id: Optional[str] = None  # the label layer "Apply to labels" colors
        self.kind_var = tk.StringVar(master=self, value=STOPS_KIND)
        self.n_var = tk.StringVar(master=self, value=str(DEFAULT_N))
        self.seed_var = tk.StringVar(master=self, value="")
        self._img: Optional[tk.PhotoImage] = None
        self.start_var = tk.StringVar(master=self, value="")
        self.name_var = tk.StringVar(master=self, value="my-map")
        self.low_var = tk.StringVar(master=self, value="map")
        self.mode_var = tk.StringVar(master=self, value="smooth")
        self.steps_var = tk.StringVar(master=self, value="8")
        self.path_var = tk.StringVar(master=self, value="")
        self.error_var = tk.StringVar(master=self, value="")
        self._build()
        self.load(start)
        self.name_var.trace_add("write", lambda *_: self._sync_path())
        for var in (self.low_var, self.mode_var, self.steps_var):
            var.trace_add("write", lambda *_: self._draw())
        self._sync_path()
        self._fit_window()
        self.bind("<Escape>", lambda _e: self.destroy())

    # ----- layout -----

    def _fit_window(self) -> None:
        """First and smallest size: 780x640 and 680x560, larger where the fonts ask for more. The first height
        also holds every stop row of the map it opens with, as far as the screen allows."""
        self.update_idletasks()
        self._stops_canvas.configure(width=self.table.winfo_reqwidth())
        self.update_idletasks()
        line = int(self.tk.call("font", "metrics", "TkSmallCaptionFont", "-displayof", self, "-linespace"))
        # one more line than asked for now: the saved path may wrap once the window is shown
        width, height = max(680, self.winfo_reqwidth()), max(560, self.winfo_reqheight() + line)
        self.minsize(width, height)
        # the stop rows scroll, so they ask for no height: ask for it once to get the height that shows them all
        self._stops_canvas.configure(height=self.table.winfo_reqheight())
        self.update_idletasks()
        rows = min(self.winfo_reqheight() + line, self.winfo_screenheight())
        self._stops_canvas.configure(height=1)
        self.geometry(f"{max(780, width)}x{max(640, height, rows)}")

    def _place_note(self, width: int) -> None:
        """The note stands beside the Name field, or on a line of its own when there is no room there."""
        row = self._top_row
        padding = 6 + 16 + 6 + 8  # the padx between the widgets of the first line
        need = sum(w.winfo_reqwidth() for w in row) + padding + self.note_label.winfo_reqwidth()
        if need <= width:
            self.note_label.grid_configure(row=0, column=len(row), columnspan=1, padx=(8, 0), pady=0)
        else:
            self.note_label.grid_configure(row=1, column=0, columnspan=len(row) + 1, padx=0, pady=(4, 0))

    def _place_foot(self) -> None:
        """The saved path stands left of the buttons, or above them (wrapped) when both do not fit."""
        width = self._foot.winfo_width()
        if width <= 1:
            return
        text = int(self.tk.call("font", "measure", "TkSmallCaptionFont", "-displayof", self, self.path_var.get()))
        buttons = self._buttons.winfo_reqwidth()
        beside = text + 8 + buttons <= width
        self.path_label.grid_configure(columnspan=1 if beside else 2)
        self._buttons.grid_configure(row=0 if beside else 1)
        self.path_label.configure(wraplength=max(width - buttons if beside else width, 1))

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        body = ttk.Frame(self, padding=12)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(3, weight=1)

        head = ttk.Frame(body)
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="Colormap editor", font="TkHeadingFont").pack(side=tk.LEFT)
        ttk.Label(head, text="brkraw-viewer").pack(side=tk.RIGHT)
        self.stops_radio = ttk.Radiobutton(head, text="Stops", value=STOPS_KIND, variable=self.kind_var,
                                           command=self._sync_kind)
        self.stops_radio.pack(side=tk.LEFT, padx=(16, 0))
        self.labels_radio = ttk.Radiobutton(head, text=LABELS_TITLE, value=colormaps.LABELS_KIND,
                                            variable=self.kind_var, command=self._sync_kind)
        self.labels_radio.pack(side=tk.LEFT, padx=(8, 0))

        top = ttk.Frame(body)
        top.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        start_label = ttk.Label(top, text="Start from")
        start_label.grid(row=0, column=0, padx=(0, 6))
        self.start_combo = ttk.Combobox(top, textvariable=self.start_var, state="readonly", width=12,
                                        values=tuple(self._callbacks.viewer_colormap_names()))
        self.start_combo.grid(row=0, column=1)
        self.start_combo.bind("<<ComboboxSelected>>", lambda _e: self.load(self.start_var.get()))
        name_label = ttk.Label(top, text="Name")
        name_label.grid(row=0, column=2, padx=(16, 6))
        self.name_entry = ttk.Entry(top, textvariable=self.name_var, width=18)
        self.name_entry.grid(row=0, column=3)
        top.columnconfigure(4, weight=1)
        self.note_label = ttk.Label(top, text=ONE_WAY_NOTE)
        self.note_label.grid(row=1, column=0, columnspan=5, sticky="w", pady=(4, 0))
        self._top_row = (start_label, self.start_combo, name_label, self.name_entry)
        top.bind("<Configure>", lambda e: self._place_note(int(e.width)))

        box = self._ramp_box = ttk.Frame(body, relief="solid", borderwidth=1, padding=8)
        box.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        box.columnconfigure(0, weight=1)
        self.bar = tk.Canvas(box, width=1, height=_BAR_HEIGHT, highlightthickness=0)
        self.bar.grid(row=0, column=0, sticky="ew")
        self.marks = tk.Canvas(box, width=1, height=22, highlightthickness=0)
        self.marks.grid(row=1, column=0, sticky="ew")
        self.bar.bind("<Configure>", lambda _e: self._draw())
        ends = ttk.Frame(box)
        ends.grid(row=2, column=0, sticky="ew")
        ttk.Label(ends, text="Low (0.0)", font="TkSmallCaptionFont").pack(side=tk.LEFT)
        ttk.Label(ends, text="High (1.0)", font="TkSmallCaptionFont").pack(side=tk.RIGHT)

        middle = self._middle = ttk.Frame(body)
        middle.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(0, weight=1)
        self._build_stops(middle)
        self._build_options(middle)
        self._build_labels(body)

        error = ttk.Label(body, textvariable=self.error_var, foreground="#b00020", width=1)
        error.grid(row=4, column=0, sticky="ew")
        error.bind("<Configure>", lambda e: error.configure(wraplength=max(int(e.width), 1)))
        ttk.Separator(body).grid(row=5, column=0, sticky="ew", pady=(4, 8))
        foot = ttk.Frame(body)
        foot.grid(row=6, column=0, sticky="ew")
        foot.columnconfigure(0, weight=1)
        self._foot = foot
        self.path_label = ttk.Label(foot, textvariable=self.path_var, font="TkSmallCaptionFont", width=1,
                                    justify=tk.LEFT)
        self.path_label.grid(row=0, column=0, columnspan=2, sticky="ew")
        buttons = self._buttons = ttk.Frame(foot)
        buttons.grid(row=1, column=1, sticky="e")
        foot.bind("<Configure>", lambda _e: self._place_foot())
        self.save_button = tk.Button(buttons, text="Save", command=self.save, background="#1d4ed8", foreground="#ffffff",
                                     activebackground="#1e3a8a", activeforeground="#ffffff", padx=10)
        self.save_button.pack(side=tk.RIGHT)
        self.pair_button = ttk.Button(buttons, text="Save as pair\u2026", command=self.open_pair_dialog)
        self.pair_button.pack(side=tk.RIGHT, padx=(0, 8))
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.destroy)
        self.cancel_button.pack(side=tk.RIGHT, padx=(0, 8))
        self.apply_button = ttk.Button(buttons, text="Apply to labels", command=self.apply_to_labels)

    def _build_labels(self, body: ttk.Frame) -> None:
        box = self._labels_box = ttk.Frame(body, relief="solid", borderwidth=1, padding=8)
        box.grid(row=2, column=0, rowspan=2, sticky="nsew", pady=(10, 0))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        line = ttk.Frame(box)
        line.grid(row=0, column=0, sticky="ew")
        ttk.Label(line, text="N").pack(side=tk.LEFT)
        self.n_entry = ttk.Entry(line, textvariable=self.n_var, width=6)
        self.n_entry.pack(side=tk.LEFT, padx=(4, 0))
        ttk.Label(line, text="Seed").pack(side=tk.LEFT, padx=(12, 0))
        self.seed_entry = ttk.Entry(line, textvariable=self.seed_var, width=9)
        self.seed_entry.pack(side=tk.LEFT, padx=(4, 0))
        self.random_button = ttk.Button(line, text="Random colors", command=self.roll)
        self.random_button.pack(side=tk.LEFT, padx=(12, 0))
        for entry in (self.n_entry, self.seed_entry):
            entry.bind("<Return>", lambda _e: self._commit_labels())
        self.swatches = tk.Canvas(box, width=1, height=1, highlightthickness=0)
        self.swatches.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.swatches.bind("<Configure>", lambda _e: self._draw_swatches())
        self.swatches.bind("<Button-1>", self._on_swatch_click)
        ttk.Label(box, text="Index order, left to right. Click a color to change it.",
                  font="TkSmallCaptionFont").grid(row=2, column=0, sticky="w", pady=(4, 0))
        box.grid_remove()

    def _build_stops(self, parent: ttk.Frame) -> None:
        box = ttk.Frame(parent, relief="solid", borderwidth=1, padding=8)
        box.grid(row=0, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        canvas = self._stops_canvas = tk.Canvas(box, width=1, height=1, highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(box, orient="vertical", command=canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)
        self.table = ttk.Frame(canvas)
        canvas.create_window(0, 0, anchor="nw", window=self.table)
        self.table.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        self.table.columnconfigure(0, minsize=30)
        self.table.columnconfigure(1, minsize=78)
        self.table.columnconfigure(2, minsize=150)
        for col, text in enumerate(("#", "Position", "Color")):
            ttk.Label(self.table, text=text).grid(row=0, column=col, sticky="w", padx=(0, 6))
        tools = ttk.Frame(box)
        tools.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.add_button = ttk.Button(tools, text="+ Add stop", command=self.add_stop)
        self.add_button.pack(side=tk.LEFT)
        self.reverse_button = ttk.Button(tools, text="Reverse", command=self.reverse)
        self.reverse_button.pack(side=tk.LEFT, padx=(6, 0))

    def _build_options(self, parent: ttk.Frame) -> None:
        box = ttk.Frame(parent, relief="solid", borderwidth=1, padding=8)
        box.grid(row=0, column=1, sticky="ns", padx=(12, 0))
        ttk.Label(box, text="At Low", font="TkHeadingFont").grid(row=0, column=0, sticky="w")
        self.low_radios = []
        for row, (value, text) in enumerate(LOW_LABELS, start=1):
            radio = ttk.Radiobutton(box, text=text, value=value, variable=self.low_var)
            radio.grid(row=row, column=0, sticky="w")
            self.low_radios.append(radio)
        ttk.Label(box, text="Steps", font="TkHeadingFont").grid(row=4, column=0, sticky="w", pady=(10, 0))
        self.smooth_radio = ttk.Radiobutton(box, text="Smooth", value="smooth", variable=self.mode_var)
        self.smooth_radio.grid(row=5, column=0, sticky="w")
        line = ttk.Frame(box)
        line.grid(row=6, column=0, sticky="w")
        self.steps_radio = ttk.Radiobutton(line, text="Steps", value="steps", variable=self.mode_var)
        self.steps_radio.pack(side=tk.LEFT)
        self.steps_entry = ttk.Entry(line, textvariable=self.steps_var, width=4)
        self.steps_entry.pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(box, text=NOTE, wraplength=230, justify=tk.LEFT).grid(row=7, column=0, sticky="w", pady=(10, 0))

    # ----- the stops -----

    def load(self, name: str) -> None:
        """Start from a map; a saved one brings its name, so saving again changes it."""
        definition = self._callbacks.viewer_colormap_definition(name)
        if definition.get("kind") == colormaps.LABELS_KIND:
            self.kind_var.set(colormaps.LABELS_KIND)
            self.colors = list(definition["colors"])
            self.seed = int(definition["seed"])
            self.n_var.set(str(definition["n"]))
            self.seed_var.set(str(self.seed))
            self.name_var.set(name)
            self.error_var.set("")
            self._sync_kind()
            self.start_var.set(name)
            self._draw_swatches()
            return
        self.kind_var.set(STOPS_KIND)
        self._sync_kind()
        self.start_var.set(name)
        self.stops = [[float(p), c] for p, c in definition["stops"]]
        self.low_var.set(definition["low"])
        self.mode_var.set("smooth" if definition["steps"] is None else "steps")
        if definition["steps"] is not None:
            self.steps_var.set(str(definition["steps"]))
        if self._callbacks.viewer_colormap_saved_name(name) == name:
            self.name_var.set(name)
        self.error_var.set("")
        self._sync_rows()

    def _new_row(self, index: int) -> dict:
        number = ttk.Label(self.table)
        var = tk.StringVar(master=self)
        entry = ttk.Entry(self.table, textvariable=var, width=7)
        entry.bind("<Return>", lambda _e, i=index: self.commit_position(i))
        entry.bind("<FocusOut>", lambda _e, i=index: self.commit_position(i))
        cell = ttk.Frame(self.table)
        swatch = tk.Button(cell, width=2, command=lambda i=index: self.pick_color(i))
        swatch.pack(side=tk.LEFT)
        text = ttk.Label(cell, font="TkFixedFont")
        text.pack(side=tk.LEFT, padx=(6, 0))
        remove = ttk.Button(self.table, text="Remove", command=lambda i=index: self.remove_stop(i))
        widgets = (number, entry, cell, remove)
        for col, widget in enumerate(widgets):
            widget.grid(row=index + 1, column=col, sticky="w", padx=(0, 6), pady=1)
        return {"number": number, "var": var, "entry": entry, "swatch": swatch, "text": text,
                "remove": remove, "widgets": widgets}

    def _sync_rows(self) -> None:
        """Fill the rows from ``self.stops``; widgets are reused, so the focus stays where it is."""
        while len(self.rows) > len(self.stops):
            for widget in self.rows.pop()["widgets"]:
                widget.destroy()
        while len(self.rows) < len(self.stops):
            self.rows.append(self._new_row(len(self.rows)))
        for i, (row, (pos, color)) in enumerate(zip(self.rows, self.stops)):
            row["number"].configure(text=str(i + 1))
            row["var"].set(f"{pos:.2f}")
            row["swatch"].configure(background=color, activebackground=color)
            row["text"].configure(text=color)
            row["remove"].configure(state="normal" if len(self.stops) > colormaps.MIN_STOPS else "disabled")
        self.add_button.configure(state="normal" if len(self.stops) < colormaps.MAX_STOPS else "disabled")
        self._draw()

    def _set_stops(self, stops: list) -> None:
        self.stops = sorted(stops, key=lambda s: s[0])
        self.error_var.set("")
        self._sync_rows()

    def commit_position(self, index: int) -> bool:
        """Take the typed position of a stop; False (and the old text back) for an unusable one."""
        if index >= len(self.stops):
            return True
        text = self.rows[index]["var"].get()
        if text == f"{self.stops[index][0]:.2f}":
            return True  # untouched: keep the exact value behind the two decimals
        try:
            value = float(text)
        except ValueError:
            value = -1.0
        if not 0.0 <= value <= 1.0:
            self._sync_rows()
            self.error_var.set(f"Position: got {text!r}, expected a number from 0 to 1")
            return False
        stops = [list(s) for s in self.stops]
        stops[index][0] = value
        self._set_stops(stops)
        return True

    def _commit_all(self) -> bool:
        return all([self.commit_position(i) for i in range(len(self.rows))])

    def add_stop(self) -> None:
        if self._commit_all() and len(self.stops) < colormaps.MAX_STOPS:
            self._set_stops([*self.stops, list(NEW_STOP)])

    def remove_stop(self, index: int) -> None:
        if self._commit_all() and len(self.stops) > colormaps.MIN_STOPS:
            self._set_stops([s for i, s in enumerate(self.stops) if i != index])

    def reverse(self) -> None:
        if self._commit_all():
            self._set_stops([[round(1.0 - p, 4), c] for p, c in reversed(self.stops)])

    def pick_color(self, index: int) -> None:
        rgb = color_picker.ask_color(self, self.stops[index][1], f"Color of stop {index + 1}")
        if rgb is None or index >= len(self.stops):
            return
        self.stops[index][1] = color_picker.to_hex(rgb)
        self._sync_rows()

    # ----- N colors -----

    def _labels(self) -> bool:
        return self.kind_var.get() == colormaps.LABELS_KIND

    def _sync_kind(self) -> None:
        """Show the widgets of the chosen kind."""
        labels = self._labels()
        for widget in (self._ramp_box, self._middle):
            widget.grid_remove() if labels else widget.grid()
        self._labels_box.grid() if labels else self._labels_box.grid_remove()
        getter = getattr(self._callbacks, "viewer_label_map_names" if labels else "viewer_colormap_names", None)
        names = tuple(getter()) if callable(getter) else ()
        self.start_combo.configure(values=names)
        if self.start_var.get() not in names:
            self.start_var.set("")
        self.note_label.configure(text=LABELS_NOTE if labels else ONE_WAY_NOTE)
        self.pair_button.configure(state="disabled" if labels else "normal")
        if labels and self.layer_id is not None:
            self.apply_button.pack(side=tk.RIGHT, padx=(0, 8))
        else:
            self.apply_button.pack_forget()
        self.error_var.set("")
        if labels and not self.colors:
            self.roll()
        self._place_foot()

    def use_layer(self, layer_id: str) -> None:
        """N colors for a label layer: N starts at the number of its labels."""
        info = self._callbacks.viewer_label_layer_info(layer_id)
        if info is None:
            return
        self.layer_id = layer_id
        count = min(max(int(info["count"]), colormaps.MIN_LABELS), colormaps.MAX_LABELS)
        self.title(f"Colormap editor - {info['name']}")
        self.kind_var.set(colormaps.LABELS_KIND)
        self.n_var.set(str(count))
        self._sync_kind()
        self._commit_labels()

    def _typed_labels(self) -> Optional[tuple]:
        """(N, seed or None) of the two fields; None (with the reason shown) when one is unusable."""
        n_text, seed_text = self.n_var.get().strip(), self.seed_var.get().strip()
        if not n_text.isdecimal() or not colormaps.MIN_LABELS <= int(n_text) <= colormaps.MAX_LABELS:
            self.error_var.set(f"N: got {n_text!r}, expected a whole number from "
                               f"{colormaps.MIN_LABELS} to {colormaps.MAX_LABELS}")
            return None
        if seed_text and not seed_text.isdecimal():
            self.error_var.set(f"Seed: got {seed_text!r}, expected a whole number of 0 or more")
            return None
        return int(n_text), int(seed_text) if seed_text else None

    def _generate(self, n: int, seed: int) -> None:
        self.colors = randomcolors.random_colors(n, seed)
        self.seed = seed
        self.seed_var.set(str(seed))
        self.error_var.set("")
        self._draw_swatches()

    def roll(self) -> None:
        """"Random colors": the colors of a typed seed, else of a new one."""
        typed = self._typed_labels()
        if typed is None:
            return
        n, seed = typed
        if seed is None or (self.colors and seed == self.seed):
            seed = random.randrange(1, 1000000)
            if seed == self.seed:
                seed += 1
        self._generate(n, seed)

    def _commit_labels(self) -> bool:
        """Make the colors those of the typed N and seed; untouched fields keep colors changed by hand."""
        typed = self._typed_labels()
        if typed is None:
            return False
        n, seed = typed
        seed = self.seed if seed is None else seed
        if not self.colors:
            self.roll()
        elif (n, seed) != (len(self.colors), self.seed):
            self._generate(n, seed)
        return True

    def _grid(self) -> tuple:
        """(columns, cell width, cell height) of the swatches in the canvas."""
        width, height = max(int(self.swatches.winfo_width()), 1), max(int(self.swatches.winfo_height()), 1)
        n = max(len(self.colors), 1)
        columns = min(n, max(1, int(np.ceil(np.sqrt(n * width / height)))))
        rows = -(-n // columns)
        return columns, width / columns, min(height / rows, 48.0)

    def _draw_swatches(self) -> None:
        self.swatches.delete("all")
        if self.swatches.winfo_width() <= 1:
            return
        columns, width, height = self._grid()
        gap = 1 if min(width, height) > 6 else 0
        for i, color in enumerate(self.colors):
            x, y = (i % columns) * width, (i // columns) * height
            self.swatches.create_rectangle(x, y, x + width - gap, y + height - gap, fill=color, width=0)

    def swatch_index(self, x: float, y: float) -> Optional[int]:
        """The index of the color drawn at a point of the preview."""
        columns, width, height = self._grid()
        column, row = int(x // width), int(y // height)
        index = row * columns + column
        return index if 0 <= column < columns and row >= 0 and index < len(self.colors) else None

    def _on_swatch_click(self, event: tk.Event) -> None:
        index = self.swatch_index(event.x, event.y)
        if index is not None:
            self.pick_label_color(index)

    def pick_label_color(self, index: int) -> None:
        rgb = color_picker.ask_color(self, self.colors[index], f"Color of index {index + 1}")
        if rgb is None or index >= len(self.colors):
            return
        self.colors[index] = color_picker.to_hex(rgb)
        self._draw_swatches()

    def apply_to_labels(self) -> None:
        """Color the label table of the layer the editor was opened for."""
        if self.layer_id is None or not self._commit_labels():
            return
        try:
            self._callbacks.on_viewer_apply_label_colors(self.layer_id, list(self.colors))
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self.error_var.set("")
        if self._on_saved is not None:
            self._on_saved()

    # ----- preview -----

    def definition(self) -> dict:
        """What the window shows, as a map definition; ValueError names an unusable field."""
        if self._labels():
            return colormaps.check_definition({"kind": colormaps.LABELS_KIND, "n": len(self.colors),
                                               "seed": self.seed, "colors": self.colors})
        steps = None
        if self.mode_var.get() == "steps":
            text = self.steps_var.get()
            try:
                steps = int(text)
            except ValueError:
                raise ValueError(f"Steps: got {text!r}, expected a whole number") from None
        return colormaps.check_definition({"stops": self.stops, "low": self.low_var.get(), "steps": steps})

    def _draw(self) -> None:
        width = int(self.bar.winfo_width()) - 2 * _PAD
        if width <= 1 or not self.stops:
            return
        try:
            rgb, alpha = colormaps.build_table(self.definition())
        except ValueError:
            return  # half-typed number of steps: the last picture stays
        idx = (np.arange(width) * 256) // width
        yy, xx = np.mgrid[0:_BAR_HEIGHT, 0:width]
        under = np.asarray((255, 207), dtype=np.float64)[((yy // 8) + (xx // 8)) % 2][..., None]
        weight = 1.0 if alpha is None else alpha[idx][None, :, None]
        picture = weight * rgb[idx][None, :, :].astype(np.float64) + (1.0 - weight) * under
        self._img = _photo(self.bar, np.floor(picture + 0.5).astype(np.uint8))
        self.bar.delete("all")
        self.bar.create_image(_PAD, 0, anchor="nw", image=self._img)
        self.marks.delete("all")
        for pos, color in self.stops:
            x = _PAD + pos * (width - 1)
            self.marks.create_polygon(x, 2, x + 7, 14, x - 7, 14, fill=color, outline="#222222")

    # ----- save -----

    def _sync_path(self) -> None:
        name = self.name_var.get().strip()
        self.path_var.set(f"saves {self._callbacks.viewer_colormap_path(name)}" if name else "")
        self._place_foot()

    def _confirm_replace(self, names: list) -> bool:
        earlier = [n for n in names if self._callbacks.viewer_colormap_saved_name(n) == n]
        if not earlier:
            return True
        return bool(messagebox.askyesno("Colormap editor", f"Replace the saved map {', '.join(earlier)}?",
                                        parent=self))

    def _finish(self) -> None:
        done = self._on_saved
        self.destroy()
        if done is not None:
            done()

    def save(self) -> None:
        if not (self._commit_labels() if self._labels() else self._commit_all()):
            return
        try:
            name = colormaps.check_name(self.name_var.get())
            definition = self.definition()
            if not self._confirm_replace([name]):
                return
            self._callbacks.on_viewer_save_colormap(name, definition)
        except (ValueError, OSError) as exc:
            self.error_var.set(str(exc))
            return
        self._finish()

    def open_pair_dialog(self) -> None:
        """Ask for the negative side; the map in the window is the positive one."""
        if self._labels() or not self._commit_all():
            return
        try:
            name = colormaps.check_name(self.name_var.get())
            self.definition()
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        if self.pair_dialog is not None and self.pair_dialog.winfo_exists():
            self.pair_dialog.destroy()
        dialog = self.pair_dialog = tk.Toplevel(self)
        apply_window_icon(dialog)
        dialog.title("Save as pair")
        dialog.resizable(False, False)
        dialog.transient(self)
        body = ttk.Frame(dialog, padding=10)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text=f"Saves {name}-pos (this map) and {name}-neg.").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(body, text="Negative side from").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.negative_var = tk.StringVar(master=dialog, value="blues-w")
        self.negative_combo = ttk.Combobox(body, textvariable=self.negative_var, state="readonly", width=14,
                                           values=tuple(self._callbacks.viewer_colormap_names()))
        self.negative_combo.grid(row=1, column=1, sticky="w", padx=(6, 0), pady=(8, 0))
        buttons = ttk.Frame(body)
        buttons.grid(row=2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        self.pair_cancel_button = ttk.Button(buttons, text="Cancel", command=dialog.destroy)
        self.pair_cancel_button.pack(side=tk.LEFT, padx=(0, 6))
        self.pair_save_button = ttk.Button(buttons, text="Save pair", command=self.save_pair)
        self.pair_save_button.pack(side=tk.LEFT)

    def save_pair(self) -> None:
        source = self.negative_var.get()
        try:
            name = colormaps.check_name(self.name_var.get())
            positive = self.definition()
            negative = self._callbacks.viewer_colormap_definition(source)
            if self._callbacks.viewer_colormap_saved_name(source) != source:
                # a built-in map takes the Low and Steps of this window, so the two sides match
                negative.update(low=positive["low"], steps=positive["steps"])
            if not self._confirm_replace([f"{name}-pos", f"{name}-neg"]):
                return
            self._callbacks.on_viewer_save_colormap_pair(name, positive, negative)
        except (ValueError, OSError) as exc:
            self.error_var.set(str(exc))
            if self.pair_dialog is not None:
                self.pair_dialog.destroy()
            return
        self._finish()
