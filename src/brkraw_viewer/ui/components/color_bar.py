"""Widgets of the signed colormaps: the preview strip of the Colormap section and the color bar."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Mapping, Optional

import numpy as np

from brkraw_viewer.core import background as bg
from brkraw_viewer.core import colorbar as cb
from brkraw_viewer.core import colormaps
from brkraw_viewer.ui.assets import load_icon
from brkraw_viewer.ui.components.icon_button import IconButton
from brkraw_viewer.ui.components.tooltip import Tooltip

BAR_WIDTH = 14
BAR_CANVAS_WIDTH = 64  # wider only when a value would reach the icon
ICON_ROOM = 16


def _photo(master: tk.Misc, rgb: np.ndarray) -> tk.PhotoImage:
    """A PhotoImage of an (h, w, 3) uint8 array."""
    h, w = rgb.shape[:2]
    img = tk.PhotoImage(master=master, width=w, height=h)
    img.put(" ".join("{" + " ".join("#%02x%02x%02x" % tuple(px) for px in row) + "}" for row in rgb.tolist()))
    return img


class PreviewStrip(tk.Canvas):
    """Horizontal strip with ticks under it; the transparent part is checkered."""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, width=1, height=26, highlightthickness=0)
        self.spec: Optional[dict] = None
        self._img: Optional[tk.PhotoImage] = None
        self.bind("<Configure>", lambda _e: self._draw())

    def set_spec(self, spec: Optional[Mapping]) -> None:
        spec = None if spec is None else dict(spec, revision=colormaps.revision())
        if spec != self.spec:
            self.spec = spec
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = int(self.winfo_width())
        if self.spec is None or width <= 1:
            return
        self._img = _photo(self, cb.bar_image(self.spec, width, 10, cell=5))
        self.create_image(0, 0, anchor="nw", image=self._img)
        lo, hi = cb.bar_axis(self.spec)
        last_right = -1e9
        for value in cb.bar_ticks(self.spec):
            x = (value - lo) / ((hi - lo) or 1.0) * (width - 1)
            self.create_line(x, 10, x, 13)
            anchor = "nw" if x < 12 else ("ne" if x > width - 12 else "n")
            item = self.create_text(x, 13, text=cb.format_tick(value), anchor=anchor, font="TkSmallCaptionFont")
            box = self.bbox(item)
            if box is not None and box[0] < last_right + 2:
                self.delete(item)  # a label that would overlap the one before it is left out
            elif box is not None:
                last_right = box[2]


def window_colors(widget: tk.Misc) -> tuple:
    """``(background, text)`` of the GUI window as ``#rrggbb``: the ttk frame and its label text."""
    style = ttk.Style(widget)

    def hex_of(value: str, fallback: str) -> str:
        r, g, b = widget.winfo_rgb(str(value) or fallback)
        return "#%02x%02x%02x" % (r // 257, g // 257, b // 257)

    return (hex_of(style.lookup("TFrame", "background"), "#d9d9d9"),
            hex_of(style.lookup("TLabel", "foreground"), "#000000"))


class ColorBar(tk.Canvas):
    """Vertical color bar (High at the top) with tick labels, right of the views and as high as they are.

    Its canvas, the transparent gap, the ticks and the texts take the colors of the GUI window. The icon
    at its lower right corner asks to save it.
    """

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, width=BAR_CANVAS_WIDTH, height=1, highlightthickness=0, borderwidth=0)
        self.background_hex, self.ink_hex = window_colors(self)
        self.configure(background=self.background_hex)
        self.spec: Optional[dict] = None
        self._img: Optional[tk.PhotoImage] = None
        self.tick_values: list = []
        self._save_command: Optional[Callable[[], None]] = None
        self._place_icon()
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<<ThemeChanged>>", lambda _e: self._take_colors(), add="+")

    def _place_icon(self) -> None:
        light = bg.text_color(self.background_hex) == bg.TEXT_LIGHT  # a dark window takes the light icon
        icon = load_icon("viewport-capture.png", size=(12, 12), invert=light, master=self)
        if icon is not None:
            button: tk.Widget = IconButton(self, image=icon, command=self._save_clicked, bg=self.background_hex)
        else:
            button = tk.Button(self, text="\u25c9", width=1, height=1, bg=self.background_hex, fg=self.ink_hex,
                               highlightthickness=0, borderwidth=0, command=self._save_clicked)
        self.save_button = button
        button.place(relx=1.0, rely=1.0, x=-1, y=-1, anchor="se")
        Tooltip(button, "Save color bar...")

    def set_save_command(self, command: Optional[Callable[[], None]]) -> None:
        self._save_command = command

    def _save_clicked(self) -> None:
        if self._save_command is not None:
            self._save_command()

    def set_spec(self, spec: Optional[Mapping]) -> None:
        spec = None if spec is None else dict(spec, revision=colormaps.revision())
        if spec != self.spec:
            self.spec = spec
            self.tick_values = [] if spec is None else cb.bar_ticks(spec)
            self._fit_width()
            self._draw()

    def _fit_width(self) -> None:
        font = "TkSmallCaptionFont"
        widest = max((int(self.tk.call("font", "measure", font, "-displayof", self, cb.format_tick(v)))
                      for v in self.tick_values), default=0)
        width = max(BAR_CANVAS_WIDTH, BAR_WIDTH + 7 + widest + ICON_ROOM)
        if width != int(float(self.cget("width"))):
            self.configure(width=width)

    def _take_colors(self) -> None:
        colors = window_colors(self)
        if colors == (self.background_hex, self.ink_hex):
            return
        self.background_hex, self.ink_hex = colors
        self.configure(background=self.background_hex)
        self.save_button.destroy()
        self._place_icon()
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        height = int(self.winfo_height())
        length = height - 2  # inside the outline, which takes the first and the last row
        if self.spec is None or length <= 8:
            return
        ink = self.ink_hex
        gap = tuple(int(self.background_hex[i:i + 2], 16) for i in (1, 3, 5))
        rgb = cb.bar_image(self.spec, length, BAR_WIDTH, gap=gap).transpose(1, 0, 2)[::-1]
        self._img = _photo(self, rgb)
        self.create_image(2, 1, anchor="nw", image=self._img)
        # an outline keeps an end of the map that matches the background visible
        self.create_rectangle(1, 0, 2 + BAR_WIDTH, height - 1, outline=ink)
        lo, hi = cb.bar_axis(self.spec)
        line = int(self.tk.call("font", "metrics", "TkSmallCaptionFont", "-displayof", self, "-linespace"))
        half = (line + 1) // 2
        last = 1e9
        for value in self.tick_values:
            y = 1 + (1.0 - (value - lo) / ((hi - lo) or 1.0)) * (length - 1)
            text_y = min(max(y, half), height - half)  # the values at the ends stay whole
            if last - text_y < max(11, line - 2):
                continue
            last = text_y
            self.create_line(BAR_WIDTH + 2, y, BAR_WIDTH + 5, y, fill=ink)
            self.create_text(BAR_WIDTH + 7, text_y, text=cb.format_tick(value), anchor="w", fill=ink,
                             font="TkSmallCaptionFont")
