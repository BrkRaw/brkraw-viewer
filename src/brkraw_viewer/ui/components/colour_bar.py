"""Widgets of the signed colour maps: the preview strip of the Colormap card and the colour bar."""
from __future__ import annotations

import tkinter as tk
from typing import Mapping, Optional

import numpy as np

from brkraw_viewer.core import background as bg
from brkraw_viewer.core import colorbar as cb
from brkraw_viewer.core import colormaps

BAR_WIDTH = 14
DARK_HEX = "#111111"  # the canvas colour of the slice views on Black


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


class ColourBar(tk.Canvas):
    """Vertical colour bar (High at the top) with tick labels, right of the views.

    Its canvas, the transparent gap, the ticks and the texts follow the Black / White background.
    """

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, width=64, height=1, highlightthickness=0, background=DARK_HEX)
        self.background_hex = DARK_HEX
        self.spec: Optional[dict] = None
        self._img: Optional[tk.PhotoImage] = None
        self.tick_values: list = []
        self.bind("<Configure>", lambda _e: self._draw())

    def set_spec(self, spec: Optional[Mapping]) -> None:
        spec = None if spec is None else dict(spec, revision=colormaps.revision())
        if spec != self.spec:
            self.spec = spec
            self.tick_values = [] if spec is None else cb.bar_ticks(spec)
            self._draw()

    def set_background(self, name: str) -> None:
        """``"black"`` or ``"white"``, as the views."""
        colour = bg.WHITE_HEX if bg.normalize_background(name) == bg.WHITE else DARK_HEX
        if colour != self.background_hex:
            self.background_hex = colour
            self.configure(background=colour)
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        height = int(self.winfo_height()) - 16  # half a text line above and below
        if self.spec is None or height <= 8:
            return
        ink = bg.text_colour(self.background_hex)
        gap = tuple(int(self.background_hex[i:i + 2], 16) for i in (1, 3, 5))
        rgb = cb.bar_image(self.spec, height, BAR_WIDTH, gap=gap).transpose(1, 0, 2)[::-1]
        self._img = _photo(self, rgb)
        self.create_image(2, 8, anchor="nw", image=self._img)
        # an outline keeps an end of the map that matches the background visible
        self.create_rectangle(1, 7, 2 + BAR_WIDTH, 8 + height, outline=ink)
        lo, hi = cb.bar_axis(self.spec)
        last_top = 1e9
        for value in self.tick_values:
            y = 8 + (1.0 - (value - lo) / ((hi - lo) or 1.0)) * (height - 1)
            if last_top - y < 11:
                continue
            last_top = y
            self.create_line(BAR_WIDTH + 2, y, BAR_WIDTH + 5, y, fill=ink)
            self.create_text(BAR_WIDTH + 7, y, text=cb.format_tick(value), anchor="w", fill=ink,
                             font="TkSmallCaptionFont")
