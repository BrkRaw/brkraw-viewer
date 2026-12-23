"""Black or white background of the 2D views and the 3D view (no Tk).

One viewer setting switches both. With white, the area outside the data is
white, texts and a light crosshair turn dark, and a gray image that the user did not choose a colour
map for is drawn with ``gray_r``.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

import numpy as np

from .composite import window_to_index

BLACK = "black"
WHITE = "white"
CHOICES: Tuple[str, ...] = (BLACK, WHITE)
WHITE_HEX = "#ffffff"
TEXT_LIGHT = "#dddddd"
TEXT_DARK = "#222222"
DARK_CROSSHAIR = (16, 16, 16)


def normalize_background(value: Any) -> str:
    """``white`` or ``black`` (the default, also for bad values)."""
    return WHITE if str(value).strip().lower() == WHITE else BLACK


def is_light(rgb: Any) -> bool:
    try:
        r, g, b = (float(c) for c in rgb)
    except (TypeError, ValueError):
        return False
    return 0.299 * r + 0.587 * g + 0.114 * b > 180.0


def text_colour(background_hex: str) -> str:
    """Label colour that reads on a ``#rrggbb`` canvas background."""
    text = str(background_hex).lstrip("#")
    try:
        rgb = [int(text[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return TEXT_LIGHT
    return TEXT_DARK if is_light(rgb) else TEXT_LIGHT


def drawn_crosshair_colour(colour: Any, background: str) -> Any:
    """The crosshair colour as drawn: a light colour turns dark on white."""
    if normalize_background(background) == WHITE and is_light(colour):
        return DARK_CROSSHAIR
    return colour


def default_cmap(cmap: str, background: str) -> str:
    """The colour map of an image whose map the user did not choose: gray on black, gray_r on white."""
    if normalize_background(background) == WHITE:
        return "gray_r" if cmap == "gray" else cmap
    return "gray" if cmap == "gray_r" else cmap


def inverted_gray(plane: Any, window: Optional[Tuple[float, float]], visible: bool = True) -> np.ndarray:
    """``(h, w, 3)`` uint8 ``gray_r`` picture of a raw plane; NaN (outside the data) and hidden are white."""
    arr = np.asarray(plane)
    if np.iscomplexobj(arr):
        arr = np.abs(arr)
    if not visible or window is None:
        return np.full(arr.shape[:2] + (3,), 255, dtype=np.uint8)
    u8 = 255 - window_to_index(arr, window[0], window[1])
    return np.stack([u8, u8, u8], axis=2)
