"""Crosshair look: defaults and normalisation (no Tk)."""
from __future__ import annotations

from typing import Optional


DEFAULT_CROSSHAIR_STYLE = {"color": (255, 255, 255), "width": 1, "style": "dashed", "gap": False}
CROSSHAIR_DASH = {"solid": None, "dashed": (6, 4), "dotted": (1, 3)}
CROSSHAIR_GAP_PX = 8


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


def normalize_crosshair_style(style: Optional[dict]) -> dict:
    """A complete, valid crosshair style from a possibly partial or bad one."""
    out = dict(DEFAULT_CROSSHAIR_STYLE)
    if isinstance(style, dict):
        try:
            col = tuple(int(c) for c in style.get("color", out["color"]))
            if len(col) == 3 and all(0 <= c <= 255 for c in col):
                out["color"] = col
        except (TypeError, ValueError):
            pass
        try:
            w = int(style.get("width", out["width"]))
            if 1 <= w <= 3:
                out["width"] = w
        except (TypeError, ValueError):
            pass
        if style.get("style") in CROSSHAIR_DASH:
            out["style"] = style["style"]
        if "gap" in style:
            out["gap"] = bool(style["gap"])
    return out
