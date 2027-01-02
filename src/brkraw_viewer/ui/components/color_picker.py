"""Shared color picker: a fixed palette grid plus an RGB editor (sliders, entries, hex, old/new preview)."""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk
from typing import Optional, Sequence, Tuple, Union

from brkraw_viewer.core import labeltable
from brkraw_viewer.ui.assets import apply_window_icon

RGB = Tuple[int, int, int]
PALETTE_COLUMNS = 6  # 12 palette colors -> 2 rows
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_color(value: Union[str, Sequence[float], None]) -> Optional[RGB]:
    """``#rrggbb`` text or an (r, g, b) sequence to an int tuple; None when invalid."""
    if value is None:
        return None
    if isinstance(value, str):
        m = _HEX_RE.match(value.strip())
        if not m:
            return None
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    try:
        rgb = tuple(int(round(float(c))) for c in value)
    except (TypeError, ValueError):
        return None
    if len(rgb) != 3 or any(not 0 <= c <= 255 for c in rgb):
        return None
    return rgb  # type: ignore[return-value]


def to_hex(rgb: Sequence[int]) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


class ColorPicker(tk.Toplevel):
    """Modal-style dialog; ``result`` is an (r, g, b) tuple after OK, None after Cancel or close."""

    def __init__(self, parent: tk.Misc, initial: Union[str, Sequence[float], None] = None, title: str = "Color") -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.title(title)
        self.result: Optional[RGB] = None
        self._old: RGB = parse_color(initial) or (255, 0, 0)
        self._rgb: RGB = self._old
        self._busy = False
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.resizable(False, False)

        body = ttk.Frame(self, padding=8)
        body.grid(row=0, column=0)
        pal = ttk.Frame(body)
        pal.grid(row=0, column=0, columnspan=3, sticky="w")
        self.palette_buttons = []
        for i, rgb in enumerate(labeltable.PALETTE):
            b = tk.Button(pal, bg=to_hex(rgb), activebackground=to_hex(rgb), width=3, height=1,
                          relief="raised", command=lambda c=rgb: self.pick_palette(c))
            b.grid(row=i // PALETTE_COLUMNS, column=i % PALETTE_COLUMNS, padx=1, pady=1)
            self.palette_buttons.append(b)

        self.scales = []
        self.entries = []
        self._entry_vars = [tk.StringVar(value=str(c)) for c in self._old]
        for k, (name, evar) in enumerate(zip("RGB", self._entry_vars)):
            row = k + 1
            pady = (6, 0) if k == 0 else 0
            ttk.Label(body, text=name).grid(row=row, column=0, sticky="w", pady=pady)
            sc = ttk.Scale(body, from_=0, to=255, orient="horizontal", length=200,
                           command=lambda v, ch=k: self._on_scale(ch, v))
            sc.set(self._old[k])
            sc.grid(row=row, column=1, sticky="ew", pady=pady)
            en = ttk.Entry(body, textvariable=evar, width=5)
            en.grid(row=row, column=2, padx=(6, 0), pady=pady)
            en.bind("<Return>", lambda _e, ch=k: self.set_channel(ch, self._entry_vars[ch].get()))
            en.bind("<FocusOut>", lambda _e, ch=k: self.set_channel(ch, self._entry_vars[ch].get()))
            self.scales.append(sc)
            self.entries.append(en)

        ttk.Label(body, text="Hex").grid(row=4, column=0, sticky="w", pady=(6, 0))
        self._hex_var = tk.StringVar(value=to_hex(self._old))
        self.hex_entry = ttk.Entry(body, textvariable=self._hex_var, width=10)
        self.hex_entry.grid(row=4, column=1, sticky="w", pady=(6, 0))
        self.hex_entry.bind("<Return>", lambda _e: self.set_hex(self._hex_var.get()))
        self.hex_entry.bind("<FocusOut>", lambda _e: self.set_hex(self._hex_var.get()))

        prev = ttk.Frame(body)
        prev.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Label(prev, text="Old").grid(row=0, column=0)
        ttk.Label(prev, text="New").grid(row=0, column=1)
        self.old_swatch = tk.Frame(prev, width=90, height=24, bg=to_hex(self._old), relief="sunken", bd=1)
        self.new_swatch = tk.Frame(prev, width=90, height=24, bg=to_hex(self._old), relief="sunken", bd=1)
        self.old_swatch.grid(row=1, column=0, padx=2)
        self.new_swatch.grid(row=1, column=1, padx=2)

        btns = ttk.Frame(body)
        btns.grid(row=6, column=0, columnspan=3, sticky="e", pady=(10, 0))
        self.ok_button = ttk.Button(btns, text="OK", command=self.ok)
        self.cancel_button = ttk.Button(btns, text="Cancel", command=self.cancel)
        self.ok_button.grid(row=0, column=0, padx=4)
        self.cancel_button.grid(row=0, column=1)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda _e: self.cancel())

    @property
    def rgb(self) -> RGB:
        return self._rgb

    def _apply(self, rgb: RGB) -> None:
        self._rgb = rgb
        self._busy = True
        try:
            for k, c in enumerate(rgb):
                self.scales[k].set(c)
                self._entry_vars[k].set(str(c))
            self._hex_var.set(to_hex(rgb))
            self.new_swatch.configure(bg=to_hex(rgb))
        finally:
            self._busy = False

    def _on_scale(self, k: int, value) -> None:
        if self._busy:
            return
        rgb = list(self._rgb)
        rgb[k] = max(0, min(255, int(round(float(value)))))
        if tuple(rgb) != self._rgb:
            self._apply(tuple(rgb))  # type: ignore[arg-type]

    def pick_palette(self, rgb: Sequence[int]) -> None:
        self._apply(tuple(int(c) for c in rgb))  # type: ignore[arg-type]

    def set_channel(self, k: int, text) -> bool:
        """Set channel k from entry text; invalid input is reverted and returns False."""
        try:
            val = int(str(text).strip())
        except ValueError:
            val = -1
        if not 0 <= val <= 255:
            self._apply(self._rgb)
            return False
        rgb = list(self._rgb)
        rgb[k] = val
        self._apply(tuple(rgb))  # type: ignore[arg-type]
        return True

    def set_hex(self, text: str) -> bool:
        rgb = parse_color(text)
        if rgb is None:
            self._apply(self._rgb)
            return False
        self._apply(rgb)
        return True

    def ok(self) -> None:
        self.result = self._rgb
        self.destroy()

    def cancel(self) -> None:
        self.result = None
        self.destroy()


def ask_color(parent: tk.Misc, initial: Union[str, Sequence[float], None] = None, title: str = "Color") -> Optional[RGB]:
    """Show the picker modally; the chosen (r, g, b), or None on Cancel."""
    dlg = ColorPicker(parent, initial, title)
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(dlg)
    return dlg.result
