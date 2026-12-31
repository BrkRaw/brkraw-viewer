"""Generate icon.png (256x256) and icon.ico from one pixel-font description.

Run: python -m brkraw_viewer.assets.make_icons [--out DIR] [--preview DIR]
Not imported at runtime. Needs Pillow.

The glyphs are drawn from a 5x7 bitmap font scaled by an integer factor and
placed on whole pixels for every frame size; only the rounded corner is
antialiased (the shape is rendered at 4x and reduced).
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw

BG = (11, 31, 42, 255)
FG = (86, 209, 198, 255)
BORDER = (30, 66, 84, 255)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
PNG_SIZE = 256
RADIUS = 0.18
_SS = 4

GLYPHS = {
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
}


def _layout(size: int) -> tuple[list[str], int]:
    """Text lines and integer pixel scale for a frame size."""
    if size <= 16:
        return ["BR"], 1
    if size <= 20:
        return ["B"], 2
    return ["BRK", "RAW"], max(1, int(size * 0.84) // 17)


def _text_mask(size: int) -> Image.Image:
    lines, scale = _layout(size)
    cols = max(len(t) for t in lines) * 6 - 1
    rows = len(lines) * 8 - 1
    w, h = cols * scale, rows * scale
    x0, y0 = (size - w) // 2, (size - h) // 2
    mask = Image.new("L", (size, size), 0)
    px = mask.load()
    for li, text in enumerate(lines):
        for ci, ch in enumerate(text):
            for gy, row in enumerate(GLYPHS[ch]):
                for gx, bit in enumerate(row):
                    if bit != "#":
                        continue
                    bx = x0 + (ci * 6 + gx) * scale
                    by = y0 + (li * 8 + gy) * scale
                    for dy in range(scale):
                        for dx in range(scale):
                            px[bx + dx, by + dy] = 255
    return mask


def _rounded(size: int, inset: float, fill: int) -> Image.Image:
    big = size * _SS
    m = Image.new("L", (big, big), 0)
    d = ImageDraw.Draw(m)
    a = inset * _SS
    d.rounded_rectangle(
        (a, a, big - 1 - a, big - 1 - a), radius=RADIUS * big - a * 0.5, fill=fill
    )
    return m.resize((size, size), Image.Resampling.LANCZOS)


def render(size: int) -> Image.Image:
    outer = _rounded(size, 0, 255)
    inner = _rounded(size, 1, 255) if size >= 24 else outer
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(Image.new("RGBA", (size, size), BORDER), (0, 0), outer)
    img.paste(Image.new("RGBA", (size, size), BG), (0, 0), inner)
    img.paste(Image.new("RGBA", (size, size), FG), (0, 0), _text_mask(size))
    alpha = outer
    img.putalpha(alpha)
    return img


def make(out: Path, preview: Path | None = None, sizes: Sequence[int] = ICO_SIZES) -> None:
    out.mkdir(parents=True, exist_ok=True)
    frames = {s: render(s) for s in sizes}
    render(PNG_SIZE).save(out / "icon.png")
    base = frames[max(sizes)]
    base.save(
        out / "icon.ico",
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=[frames[s] for s in sizes if s != max(sizes)],
    )
    if preview is not None:
        preview.mkdir(parents=True, exist_ok=True)
        for s in (16, 32, 48, 256):
            frames[s].save(preview / f"icon-{s}.png")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    ap.add_argument("--preview", type=Path, default=None)
    args = ap.parse_args()
    make(args.out, args.preview)


if __name__ == "__main__":
    main()
