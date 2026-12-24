"""The color bar as a picture of a chosen size, drawn with Pillow (no GUI).

Wider than high gives a horizontal bar with the low end at the left, else a vertical one with the high end at
the top. The colors are those of :mod:`brkraw_viewer.core.colorbar` at the full length of the bar in pixels.
With numbers the bar has an outline, ticks and values; without, the colors alone fill the picture.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from . import colorbar as cb

SIZE_MIN, SIZE_MAX = 8, 10000
OFFERED_SIZE = (64, 512)  # width and height when the bar is not on the screen
FONT_MIN = 8


class NumbersNeedRoom(ValueError):
    """The picture is too small for the ticks and their values."""


def parse_size(text: str, what: str) -> int:
    """A width or height typed by the user."""
    value = str(text).strip()
    if not (value.isascii() and value.isdigit() and SIZE_MIN <= int(value) <= SIZE_MAX):
        raise ValueError(f"{what}: got {text!r}, expected a whole number from {SIZE_MIN} to {SIZE_MAX}")
    return int(value)


def file_name(layer: str) -> str:
    """The file name offered for the bar of a layer."""
    stem = re.sub(r"[^\w.-]+", "_", str(layer)).strip("._")
    return f"{stem}_colorbar.png" if stem else "colorbar.png"


@dataclass(frozen=True)
class Layout:
    """Where the parts of a picture with numbers go."""

    line: int  # of the outline and the ticks, in pixels
    tick: int
    thickness: int  # of the colors, inside the outline
    font: object
    labels: tuple  # (position of the tick along the bar, text, x, y of the text's box, box left, box top)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before 10.1 has one size only
        return ImageFont.load_default()


def _fit(spec: Mapping, width: int, height: int, size: int) -> Optional[Layout]:
    """The layout with a font of ``size`` pixels, None when the numbers do not fit."""
    horizontal = width > height
    long, short = (width, height) if horizontal else (height, width)
    font = _font(size)
    line = max(1, int(round(size / 11.0)))
    tick, gap = max(3, int(round(size * 0.3))), max(2, int(round(size * 0.2)))
    values = sorted(set(cb.bar_ticks(spec)))
    texts = [cb.format_tick(v) for v in values]
    boxes = [tuple(int(c) for c in font.getbbox(t)) for t in texts]
    widest = max(r - l for l, _t, r, _b in boxes)
    tallest = max(b - t for _l, t, _r, b in boxes)
    length = long - 2 * line
    thickness = short - 2 * line - tick - gap - (tallest if horizontal else widest)
    if thickness < 4 or length < 2 or (widest if horizontal else tallest) > long:
        return None
    lo, hi = cb.bar_axis(spec)
    placed: list = []  # (start, end) along the bar of the labels kept
    labels = []
    ends = [0] if len(values) == 1 else [0, len(values) - 1]
    for i in ends + [i for i in range(len(values)) if i not in ends]:
        frac = (values[i] - lo) / ((hi - lo) or 1.0)
        along = line + (frac if horizontal else 1.0 - frac) * (length - 1)
        left, top, right, bottom = boxes[i]
        extent = right - left if horizontal else bottom - top
        start = min(max(int(round(along - extent / 2.0)), 0), long - extent)
        if any(start < e + gap and s < start + extent + gap for s, e in placed):
            if i in ends:
                return None
            continue
        placed.append((start, start + extent))
        cross = line * 2 + thickness + tick + gap
        x, y = (start, cross) if horizontal else (cross, start)
        labels.append((int(round(along)), texts[i], x, y, left, top))
    return Layout(line, tick, thickness, font, tuple(labels))


def layout(spec: Mapping, width: int, height: int) -> Layout:
    """The largest font up to the size that suits the picture; :class:`NumbersNeedRoom` when none fits."""
    size = max(FONT_MIN, int(round(min(min(width, height) * 0.17, max(width, height) / 20.0))))
    while True:
        found = _fit(spec, width, height, size)
        if found is not None:
            return found
        if size <= FONT_MIN:
            raise NumbersNeedRoom(f"Numbers need more room than {width} x {height} pixels")
        size = max(FONT_MIN, min(size - 1, int(size * 0.9)))


def _strip(spec: Mapping, length: int, thickness: int, horizontal: bool, under: Optional[tuple]) -> Image.Image:
    """The colors: composited over ``under``, or with their own alpha when ``under`` is None."""
    pixels = cb.bar_rgba(spec, length) if under is None else cb.bar_image(spec, length, 1, gap=under)[0]
    if horizontal:
        return Image.fromarray(np.ascontiguousarray(pixels[None, :, :])).resize((length, thickness), Image.NEAREST)
    return Image.fromarray(np.ascontiguousarray(pixels[::-1, None, :])).resize((thickness, length), Image.NEAREST)


def render(spec: Mapping, width: int, height: int, *, numbers: bool, background: Optional[str],
           ink: str) -> Image.Image:
    """A picture of exactly ``width`` x ``height``: RGB on ``background`` (``#rrggbb``), RGBA when it is None."""
    under = None if background is None else ImageColor.getrgb(background)[:3]
    horizontal = width > height
    long, short = (width, height) if horizontal else (height, width)
    if not numbers:
        return _strip(spec, long, short, horizontal, under)
    found = layout(spec, width, height)
    color = ImageColor.getrgb(ink)[:3]
    if under is None:  # the ink's color under the alpha keeps the edges of the texts clean
        picture = Image.new("RGBA", (width, height), color + (0,))
        solid = color + (255,)
    else:
        picture = Image.new("RGB", (width, height), under)
        solid = color
    line, thickness = found.line, found.thickness
    length = long - 2 * line
    picture.paste(_strip(spec, length, thickness, horizontal, under), (line, line))
    draw = ImageDraw.Draw(picture)
    across = thickness + 2 * line
    corner = (width - 1, across - 1) if horizontal else (across - 1, height - 1)
    draw.rectangle((0, 0) + corner, outline=solid, width=line)
    for along, text, x, y, left, top in found.labels:
        first = min(max(along - line // 2, 0), long - line)
        if horizontal:
            draw.rectangle((first, across, first + line - 1, across + found.tick - 1), fill=solid)
        else:
            draw.rectangle((across, first, across + found.tick - 1, first + line - 1), fill=solid)
        draw.text((x - left, y - top), text, font=found.font, fill=solid)
    return picture


def preview(picture: Image.Image, box: Tuple[int, int]) -> Image.Image:
    """The picture shrunk into ``box`` (never enlarged); transparent parts are checkered."""
    scale = min(1.0, box[0] / picture.width, box[1] / picture.height)
    size = (max(1, int(round(picture.width * scale))), max(1, int(round(picture.height * scale))))
    small = picture.resize(size, Image.LANCZOS) if size != picture.size else picture
    if small.mode != "RGBA":
        return small
    yy, xx = np.mgrid[0:size[1], 0:size[0]]
    checker = np.asarray(cb.CHECKER, np.uint8)[((yy // 6) + (xx // 6)) % 2]
    under = Image.fromarray(np.ascontiguousarray(checker)).convert("RGBA")
    return Image.alpha_composite(under, small).convert("RGB")
