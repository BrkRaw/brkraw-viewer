"""Histogram with two draggable handles: the display range of the Layer box."""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional, Tuple

import numpy as np

HANDLE_GRAB = 7  # px around a handle that grabs it


class HistogramRange(tk.Canvas):
    """Log-count histogram (``set_data``) with a (min, max) window drawn as two handles.

    ``on_change(vmin, vmax)`` is called while a handle is dragged (throttled) and once at the end; the
    owner applies it at once. ``set_window`` moves the handles without calling it.
    """

    def __init__(self, parent: tk.Misc, *, on_change: Optional[Callable[[float, float], None]] = None,
                 height: int = 56, width: int = 220) -> None:
        super().__init__(parent, height=height, width=width, highlightthickness=1, highlightbackground="#a0a0a0",
                         background="#f4f4f4")
        self._on_change = on_change
        self._counts: Optional[np.ndarray] = None
        self._lo, self._hi = 0.0, 1.0
        self._bins: Tuple[float, float] = (0.0, 1.0)  # the range the counts were binned over
        self._win: Tuple[float, float] = (0.0, 1.0)
        self._grab: Optional[int] = None  # 0 = min handle, 1 = max handle
        self._job: Optional[str] = None
        self._pending: Optional[Tuple[float, float]] = None
        self._enabled = True
        self._message = ""
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_motion)
        self.bind("<ButtonRelease-1>", self._on_release)

    # ----- data and window -----

    def set_data(self, counts, lo: float, hi: float, bins: Optional[Tuple[float, float]] = None) -> None:
        """``lo`` and ``hi`` end the axis; ``bins`` is the range of ``counts`` (None: the whole axis)."""
        self._counts = None if counts is None else np.asarray(counts, dtype=np.float64)
        self._lo, self._hi = float(lo), float(hi)
        if not self._hi > self._lo:
            self._hi = self._lo + 1.0
        self._bins = (self._lo, self._hi) if bins is None else (float(bins[0]), float(bins[1]))
        self._message = ""
        self._draw()

    def set_message(self, text: str) -> None:
        """A note shown in place of the histogram (cleared by ``set_data``)."""
        self._message = str(text)
        self._draw()

    @property
    def message(self) -> str:
        return self._message

    def set_window(self, vmin: float, vmax: float) -> None:
        if self._grab is not None:  # do not fight a drag in progress
            return
        self._win = (float(vmin), float(vmax))
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._draw()

    @property
    def window(self) -> Tuple[float, float]:
        return self._win

    @property
    def span(self) -> Tuple[float, float]:
        return (self._lo, self._hi)

    # ----- geometry -----

    def _width(self) -> int:
        w = int(self.winfo_width())
        return w if w > 1 else int(self.cget("width"))

    def x_for(self, value: float) -> float:
        w = self._width()
        t = (float(value) - self._lo) / (self._hi - self._lo)
        return min(max(t, 0.0), 1.0) * (w - 1)

    def value_for(self, x: float) -> float:
        w = self._width()
        t = min(max(float(x) / max(w - 1, 1), 0.0), 1.0)
        return self._lo + t * (self._hi - self._lo)

    def handle_xs(self) -> Tuple[float, float]:
        return (self.x_for(self._win[0]), self.x_for(self._win[1]))

    # ----- drawing -----

    def _draw(self) -> None:
        self.delete("all")
        w = self._width()
        h = max(int(self.winfo_height()), 2) if self.winfo_height() > 1 else int(self.cget("height"))
        x0, x1 = self.handle_xs()
        if self._counts is not None and self._counts.size:
            c = self._counts
            top = float(c.max()) or 1.0
            n = int(c.size)
            per_unit = w / (self._hi - self._lo)
            start = (self._bins[0] - self._lo) * per_unit
            step = (self._bins[1] - self._bins[0]) * per_unit / n
            for i, v in enumerate(c):
                bx0 = start + i * step
                bx1 = start + (i + 1) * step
                bh = (float(v) / top) * (h - 4)
                inside = x0 <= (bx0 + bx1) / 2 <= x1
                self.create_rectangle(bx0, h - 2 - bh, max(bx1 - 1, bx0 + 1), h - 2,
                                      fill="#4a7fb5" if inside else "#b8c4d0", outline="")
        if self._message:
            self.create_text(w / 2, h / 2, text=self._message, fill="#606060")
        color = "#c0392b" if self._enabled else "#9a9a9a"
        for x in (x0, x1):
            self.create_line(x, 0, x, h, fill=color, width=2)
            self.create_polygon(x - 4, 0, x + 4, 0, x, 6, fill=color, outline="")

    # ----- mouse -----

    def _nearest(self, x: float) -> Optional[int]:
        xs = self.handle_xs()
        d = [abs(x - xs[0]), abs(x - xs[1])]
        k = 0 if d[0] <= d[1] else 1
        if xs[0] == xs[1]:  # both on one spot: the side of the click decides
            k = 0 if x < xs[0] else 1
        return k if d[k] <= HANDLE_GRAB else None

    def _on_press(self, event) -> None:
        if not self._enabled:
            return
        self._grab = self._nearest(float(event.x))
        if self._grab is None:  # a click away from both handles moves the nearer one there
            xs = self.handle_xs()
            self._grab = 0 if abs(event.x - xs[0]) <= abs(event.x - xs[1]) else 1
        self._move_to(float(event.x))

    def _on_motion(self, event) -> None:
        if self._grab is not None:
            self._move_to(float(event.x))

    def _on_release(self, event) -> None:
        if self._grab is None:
            return
        self._move_to(float(event.x))
        self._grab = None
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        self._flush()

    def _move_to(self, x: float) -> None:
        v = self.value_for(x)
        lo, hi = self._win
        eps = (self._hi - self._lo) * 1e-4
        if self._grab == 0:
            lo = min(v, hi - eps)
        else:
            hi = max(v, lo + eps)
        self._win = (lo, hi)
        self._draw()
        self._pending = self._win
        if self._job is None:
            self._flush()
            self._job = self.after(40, self._tick)

    def _tick(self) -> None:
        self._job = None
        if self._pending is not None and self._grab is not None:
            self._flush()
            self._job = self.after(40, self._tick)

    def _flush(self) -> None:
        pending, self._pending = self._pending, None
        if pending is not None and self._on_change is not None:
            self._on_change(float(pending[0]), float(pending[1]))
