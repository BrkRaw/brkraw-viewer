"""Colour tables of the display model (own LUT code, no matplotlib).

``lut(name)`` is a (256, 3) uint8 table. The smooth maps below are piecewise-linear through a few
anchor colours; ``labels`` is the automatic discrete table for integer maps (``labels_rgba``): distinct
colours from the label palette, 0 transparent.
"""
from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

from . import labeltable

#: Colormap names offered for an image layer (the order of the combo).
CMAPS = (
    "gray", "gray_r", "hot", "jet", "red", "green", "blue",
    "viridis", "magma", "inferno", "cividis", "coolwarm", "RdBu", "twilight",
)
#: The discrete automatic table for integer maps; offered for image layers next to CMAPS.
LABELS_CMAP = "labels"
ALL_CMAPS = CMAPS + (LABELS_CMAP,)

_ANCHORS: Dict[str, Tuple[Tuple[int, int, int], ...]] = {
    "viridis": ((68, 1, 84), (71, 44, 122), (59, 81, 139), (44, 113, 142), (33, 144, 141),
                (39, 173, 129), (92, 200, 99), (170, 220, 50), (253, 231, 37)),
    "magma": ((0, 0, 4), (28, 16, 68), (79, 18, 123), (129, 37, 129), (181, 54, 122),
              (229, 80, 100), (251, 135, 97), (254, 194, 135), (252, 253, 191)),
    "inferno": ((0, 0, 4), (31, 12, 72), (85, 15, 109), (136, 34, 106), (186, 54, 85),
                (227, 89, 51), (249, 140, 10), (249, 201, 50), (252, 255, 164)),
    "cividis": ((0, 32, 77), (0, 52, 110), (60, 77, 108), (94, 98, 111), (124, 123, 120),
                (156, 149, 119), (190, 176, 110), (225, 206, 92), (254, 232, 56)),
    "coolwarm": ((59, 76, 192), (98, 130, 234), (141, 176, 254), (184, 208, 249), (221, 221, 221),
                 (245, 196, 173), (244, 154, 123), (222, 96, 77), (180, 4, 38)),
    "RdBu": ((103, 0, 31), (178, 24, 43), (214, 96, 77), (244, 165, 130), (247, 247, 247),
             (146, 197, 222), (67, 147, 195), (33, 102, 172), (5, 48, 97)),
    "twilight": ((226, 217, 226), (156, 181, 205), (104, 129, 196), (98, 76, 170), (47, 20, 55),
                 (125, 39, 66), (182, 95, 70), (205, 170, 148), (226, 217, 226)),
}


def _from_anchors(anchors: Tuple[Tuple[int, int, int], ...]) -> np.ndarray:
    pts = np.asarray(anchors, dtype=np.float64)
    x = np.linspace(0.0, 1.0, len(pts))
    t = np.arange(256, dtype=np.float64) / 255.0
    return np.stack([np.interp(t, x, pts[:, c]) for c in range(3)], axis=1)


def lut(name: str) -> np.ndarray:
    """(256, 3) uint8 colour table for a ``cmap`` name; unknown names give grey."""
    ramp = np.arange(256, dtype=np.float64)
    zero = np.zeros(256)
    key = str(name or "gray")
    low = key.lower()
    if low == "hot":
        r = np.clip(ramp * 3, 0, 255)
        g = np.clip(ramp * 3 - 255, 0, 255)
        b = np.clip(ramp * 3 - 510, 0, 255)
        table = np.stack([r, g, b], axis=1)
    elif low == "jet":
        x = ramp / 255.0
        r = np.interp(x, [0.0, 0.35, 0.66, 0.89, 1.0], [0.0, 0.0, 1.0, 1.0, 0.5])
        g = np.interp(x, [0.0, 0.125, 0.375, 0.64, 0.91, 1.0], [0.0, 0.0, 1.0, 1.0, 0.0, 0.0])
        b = np.interp(x, [0.0, 0.11, 0.34, 0.65, 1.0], [0.5, 1.0, 1.0, 0.0, 0.0])
        table = np.round(np.stack([r, g, b], axis=1) * 255.0)
    elif low in ("red", "green", "blue"):
        chans = [zero, zero, zero]
        chans[("red", "green", "blue").index(low)] = ramp
        table = np.stack(chans, axis=1)
    elif low == "gray_r":
        table = np.stack([255.0 - ramp] * 3, axis=1)
    elif key in _ANCHORS:
        table = np.round(_from_anchors(_ANCHORS[key]))
    elif low in {k.lower() for k in _ANCHORS}:
        k = next(k for k in _ANCHORS if k.lower() == low)
        table = np.round(_from_anchors(_ANCHORS[k]))
    else:
        table = np.stack([ramp, ramp, ramp], axis=1)
    return table.astype(np.uint8)


def label_colour_table(n: int) -> np.ndarray:
    """(n, 3) uint8: colour of index i is the label palette colour of i (row 0 is unused black)."""
    pal = np.asarray(labeltable.PALETTE, dtype=np.uint8)
    idx = np.arange(max(int(n), 1))
    out = pal[(idx - 1) % len(pal)]
    out[0] = (0, 0, 0)
    return out


def labels_rgba(values, *, alpha: float = 1.0, visible: bool = True, rules=None):
    """Colour and alpha of an integer-valued plane with the automatic table: 0, negative and NaN are
    transparent. Returns ``(rgb float32 (h, w, 3), a float32 (h, w))`` like the other ``*_rgba``."""
    from .composite import transparency_mask

    v = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(v)
    idx = np.where(finite, np.rint(np.where(finite, v, 0.0)), 0).astype(np.int64)
    pal = np.asarray(labeltable.PALETTE, dtype=np.float32)
    rgb = pal[(np.maximum(idx, 1) - 1) % len(pal)]
    shown = finite & (idx > 0)
    if rules:
        shown &= ~transparency_mask(v, rules)
    a = np.where(shown, float(alpha) * (1.0 if visible else 0.0), 0.0).astype(np.float32)
    return rgb.astype(np.float32), a
