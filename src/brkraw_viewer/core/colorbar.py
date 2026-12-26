"""Color bar and preview strip of the signed colormaps (no GUI).

A ``spec`` is ``{"cmap", "window", "negative", "neg_cmap", "neg_window"}`` with the window in use.
The colors come from :func:`~brkraw_viewer.core.composite.signed_rgba`, so the bar shows what is drawn.
"""
from __future__ import annotations

from typing import List, Mapping, Optional, Tuple

import numpy as np

from . import colormaps
from .composite import effective_ranges, signed_rgba

CHECKER = ((255, 255, 255), (190, 190, 190))


def bar_axis(spec: Mapping) -> Tuple[float, float]:
    """The value range of the bar: with the negative map on it is symmetric, so 0 is in the center."""
    pos, neg = effective_ranges(spec["window"], spec["negative"], spec.get("neg_window"))
    if not spec["negative"]:
        return pos  # type: ignore[return-value]
    top = max([r[1] for r in (pos, neg) if r is not None] or [1.0])
    return -top, top


def bar_ticks(spec: Mapping) -> List[float]:
    """Tick values, rising: Low, middle, High; with the negative map both ranges and 0."""
    pos, neg = effective_ranges(spec["window"], spec["negative"], spec.get("neg_window"))
    if not spec["negative"]:
        lo, hi = pos  # type: ignore[misc]
        return [lo, (lo + hi) / 2.0, hi]
    ticks = {0.0}
    if pos is not None:
        ticks.update(pos)
    if neg is not None:
        ticks.update((-neg[0], -neg[1]))
    return sorted(float(t) + 0.0 for t in ticks)


def format_tick(value: float) -> str:
    return f"{float(value) + 0.0:.3g}"


def bar_colors(spec: Mapping, n: int) -> Tuple[np.ndarray, np.ndarray]:
    """``(rgb uint8 (n, 3), shown bool (n,))`` of ``n`` values rising along :func:`bar_axis`."""
    rgb, a = _bar_rgba(spec, n)
    return rgb.astype(np.uint8), a > 0


def _bar_rgba(spec: Mapping, n: int) -> Tuple[np.ndarray, np.ndarray]:
    values = np.linspace(*bar_axis(spec), int(n))
    lo, hi = spec["window"]
    return signed_rgba(
        values, lut=colormaps.table(spec["cmap"]), vmin=lo, vmax=hi, negative=spec["negative"],
        neg_lut=colormaps.table(spec.get("neg_cmap") or "gray"), neg_window=spec.get("neg_window"),
    )


def bar_rgba(spec: Mapping, n: int) -> np.ndarray:
    """``(n, 4)`` uint8 colors and alpha of ``n`` values rising along :func:`bar_axis`."""
    rgb, a = _bar_rgba(spec, n)
    return np.dstack([rgb[None, :, :], np.floor(a[None, :, None] * 255.0 + 0.5)])[0].astype(np.uint8)


def bar_image(
    spec: Mapping, length: int, thickness: int, cell: int = 4, gap: Optional[Tuple[int, int, int]] = None
) -> np.ndarray:
    """``(thickness, length, 3)`` uint8 strip, values rising to the right; transparent parts are checkered,
    or filled with the color ``gap``."""
    rgb, a = _bar_rgba(spec, length)
    yy, xx = np.mgrid[0:int(thickness), 0:int(length)]
    if gap is None:
        under = np.asarray(CHECKER, dtype=np.uint8)[((yy // cell) + (xx // cell)) % 2]
    else:
        under = np.broadcast_to(np.asarray(gap, dtype=np.uint8), yy.shape + (3,))
    weight = a[None, :, None]
    return np.floor(weight * rgb[None, :, :] + (1.0 - weight) * under + 0.5).astype(np.uint8)
