"""Opacity curve of the Composite 3D mode: value bands to opacity, edited with the mouse.

Drag a control point to move it, double-click empty space to add one, right-click a point to remove it.
The curve spans the layer's Range (x = 0 is the lower, x = 1 the upper end); values outside the first
and last point are fully transparent. ``on_change(points)`` fires after a drag ends and after an add or
a remove; ``on_preview(points)`` while dragging.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional, Sequence, Tuple

from brkraw_viewer.core import render3d as r3d

_PAD = 6
_R = 4


class OpacityCurve(tk.Canvas):
    def __init__(self, parent: tk.Misc, *, on_change: Optional[Callable[[Tuple], None]] = None,
                 on_preview: Optional[Callable[[Tuple], None]] = None, height: int = 56,
                 width: int = 1) -> None:
        # A small requested width keeps the side panel narrow; the grid cell stretches the canvas.
        super().__init__(parent, width=width, height=height, highlightthickness=1, highlightbackground="#999999",
                         background="#f4f4f4", cursor="crosshair")
        self._on_change = on_change
        self._on_preview = on_preview
        self.points: Tuple[Tuple[float, float], ...] = r3d.TF_PRESETS["Linear"]
        self._drag: Optional[int] = None
        self.bind("<Configure>", lambda _e: self.redraw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._double)
        self.bind("<ButtonPress-3>", self._right)
        self.bind("<ButtonPress-2>", self._right)

    # ----- coordinates -----

    def _box(self) -> Tuple[float, float, float, float]:
        w, h = max(self.winfo_width(), 20), max(self.winfo_height(), 20)
        return _PAD, _PAD, w - _PAD, h - _PAD

    def to_xy(self, x: float, a: float) -> Tuple[float, float]:
        x0, y0, x1, y1 = self._box()
        return x0 + x * (x1 - x0), y1 - a * (y1 - y0)

    def from_xy(self, px: float, py: float) -> Tuple[float, float]:
        x0, y0, x1, y1 = self._box()
        x = (px - x0) / max(x1 - x0, 1.0)
        a = (y1 - py) / max(y1 - y0, 1.0)
        return min(max(x, 0.0), 1.0), min(max(a, 0.0), 1.0)

    # ----- state -----

    def set_points(self, points: Sequence[Tuple[float, float]]) -> None:
        if self._drag is not None:
            return  # do not fight a drag in progress
        self.points = tuple((float(x), float(a)) for x, a in points)
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        x0, y0, x1, y1 = self._box()
        self.create_rectangle(x0, y0, x1, y1, outline="#cccccc")
        if not self.points:
            return
        first, last = self.points[0], self.points[-1]
        line = []
        for x, a in self.points:
            line.extend(self.to_xy(x, a))
        self.create_line(*line, fill="#3478f6", width=2)
        for x, a in self.points:
            px, py = self.to_xy(x, a)
            self.create_oval(px - _R, py - _R, px + _R, py + _R, fill="#ffffff", outline="#3478f6", width=2)
        _ = (first, last)

    def _hit(self, event: tk.Event) -> Optional[int]:
        x, a = self.from_xy(event.x, event.y)
        radius = _R * 2.5 / max(self._box()[2] - self._box()[0], 1.0)
        return r3d.tf_nearest(self.points, x, a, radius=max(radius, 0.04))

    # ----- mouse -----

    def _press(self, event: tk.Event) -> None:
        self._drag = self._hit(event)

    def _motion(self, event: tk.Event) -> None:
        if self._drag is None:
            return
        x, a = self.from_xy(event.x, event.y)
        self.points = r3d.tf_move_point(self.points, self._drag, x, a)
        self.redraw()
        if self._on_preview is not None:
            self._on_preview(self.points)

    def _release(self, _event: Optional[tk.Event] = None) -> None:
        if self._drag is None:
            return
        self._drag = None
        self._emit()

    def _double(self, event: tk.Event) -> None:
        if self._hit(event) is not None:
            return
        x, a = self.from_xy(event.x, event.y)
        self.points = r3d.tf_add_point(self.points, x, a)
        self._drag = None
        self.redraw()
        self._emit()

    def _right(self, event: tk.Event) -> None:
        idx = self._hit(event)
        if idx is None:
            return
        self.points = r3d.tf_remove_point(self.points, idx)
        self._drag = None
        self.redraw()
        self._emit()

    def _emit(self) -> None:
        if self._on_change is not None:
            self._on_change(self.points)
