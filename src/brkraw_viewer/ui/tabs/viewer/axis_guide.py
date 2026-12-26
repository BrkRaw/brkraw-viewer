"""The axis guide drawn over the picture of the 3D pane: canvas items only, no render."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from typing import Dict, List, Optional, Sequence, Tuple

from brkraw_viewer.core import axisguide as ag
from brkraw_viewer.core.render3d import Camera

TAG = "axis_guide"
COLORS = ("#e5484d", "#4c9a2a", "#3b82f6")  # x, y, z: readable on black and on white
DIM = 0.70  # share of the axis color in a negative end; the rest is the background
GROW = 2  # the letter under the pointer is drawn this many pixels larger


def shade(color: str, background: Sequence[int], share: float = DIM) -> str:
    """``share`` of the ``#rrggbb`` color mixed into the ``(r, g, b)`` background."""
    rgb = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(round(c * share + int(b) * (1.0 - share)) for c, b in zip(rgb, background))


def _font(pixels: int) -> Tuple[str, int, str]:
    return ("TkDefaultFont", -pixels, "bold")


class AxisGuide:
    """Draws the guide in the top left corner of ``canvas`` and says which end is at a point."""

    def __init__(self, canvas: tk.Canvas) -> None:
        self._canvas = canvas
        #: ``[(end, x, y, radius)]`` of the ends whose name is drawn, the farthest first; empty while not shown.
        self.ends: List[Tuple[ag.End, float, float, float]] = []
        self._sizes: Dict[Tuple[str, int], Tuple[int, int]] = {}  # (name, font pixels) -> drawn size

    def _size(self, name: str, pixels: int) -> Tuple[int, int]:
        size = self._sizes.get((name, pixels))
        if size is None:
            font = tkfont.Font(root=self._canvas, font=_font(pixels))
            size = self._sizes[(name, pixels)] = (font.measure(name), font.metrics("linespace"))
        return size

    def clear(self) -> None:
        self._canvas.delete(TAG)
        self.ends = []

    def hit(self, x: float, y: float) -> Optional[ag.End]:
        """The end at ``(x, y)``; of overlapping ends the nearest to the viewer."""
        for end, cx, cy, r in reversed(self.ends):
            if (x - cx) ** 2 + (y - cy) ** 2 <= (r + 1) ** 2:
                return end
        return None

    def draw(self, camera: Camera, names: Dict[ag.End, Tuple[str, bool]], background: Sequence[int],
             size: Tuple[int, int], icons: Tuple[int, int], pointer: Optional[Tuple[int, int]]) -> Optional[ag.End]:
        """Redraw for ``camera``; returns the end under ``pointer`` (marked), if any.

        Each end is a line from the center and its name; a name whose characters would touch a nearer one is left
        out (its end cannot be pressed), and no line enters the box of a drawn name (``core.axisguide``). An end that
        points at the viewer (within ``radius`` of the center) has its name in the full color and hides the opposite
        one. The press area is the disc of ``radius`` around the end.

        ``icons`` is ``(width, bottom edge)`` of the icon row at the top right; a narrow pane puts the guide under it.
        """
        self.clear()
        fit = ag.guide_size(size[0], size[1], icons[0])
        if fit is None:
            return None
        arm, radius, font, below = fit
        c = arm + radius + ag.MARGIN
        cy = c + icons[1] if below else c
        items = ag.projected_ends(camera, (c, cy), arm)
        cv = self._canvas
        centered = ag.centered_end(items, (c, cy), radius)
        # which names are drawn goes by their characters and not by the pointer; the lines keep clear of the text
        # boxes as drawn
        chars = {end: (self._size(names[end][0], font)[0], ag.NAME_HEIGHT * font) for end in ag.ENDS}
        shown = ag.shown_names(items, chars, centered)
        self.ends = [(end, x, y, float(radius)) for end, x, y, _depth in items if end in shown]
        hover = None if pointer is None else self.hit(*pointer)
        pixels = {end: font + GROW if end == hover else font for end in shown}
        boxes = [ag.name_box(x, y, self._size(names[end][0], pixels[end])) for end, x, y, _d in items if end in shown]
        for end, x, y, _depth in items:
            name, positive = names[end]
            color = COLORS[end[0]]
            if not positive and end != hover and end != centered:
                color = shade(color, background)
            tags = (TAG, f"{TAG}_{end[0]}{'p' if end[1] > 0 else 'n'}")
            # at the latest the line stops just before the press center of its end
            line = ag.cut_line((c, cy), (x, y), radius - 1, boxes)
            if line is not None:
                cv.create_line(*line[0], *line[1], fill=color, width=2, tags=tags)
            if end in shown:
                cv.create_text(x, y, text=name, fill=color, font=_font(pixels[end]), tags=tags)
        return hover
