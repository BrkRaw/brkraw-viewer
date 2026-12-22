"""Vector icons for the Viewer, rasterised with Pillow (anti-aliased, display-scaling aware).

Every icon is defined once as vector geometry in a 24x24 unit box (strokes with round caps and joins,
filled polygons, circles, arcs) and drawn supersampled, then reduced with LANCZOS into an RGBA
``ImageTk.PhotoImage``. Tk 8.6 has no SVG, and no new dependency is needed. The designs are original line
icons in the common 24 px outline style (2 unit stroke); no third-party path data is used.

``get_icon(master, name, color=..., size=None)`` returns a cached image; the default size is 16 px at 100%
display scaling (96 dpi) and follows ``tk scaling`` / the screen dpi.
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageTk

BASE_SIZE = 16
NORMAL = "#222222"
DISABLED = "#a0a0a0"
ACCENT = "#3478f6"
_SUPERSAMPLE = 8
_STROKE = 2.0

Point = Tuple[float, float]
# ("stroke", points, closed, width) | ("fill", points) | ("dot", cx, cy, r)
Op = Tuple[Any, ...]


def arc(cx: float, cy: float, r: float, a0: float, a1: float, steps: int = 24, ry: Optional[float] = None) -> List[Point]:
    """Points of an arc (degrees, y down: increasing angle runs clockwise on screen)."""
    ry = r if ry is None else ry
    out: List[Point] = []
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        out.append((cx + r * math.cos(a), cy + ry * math.sin(a)))
    return out


def _bezier(ctrl: Sequence[Point], steps: int = 16) -> List[Point]:
    out: List[Point] = []
    n = len(ctrl) - 1
    for s in range(1, steps + 1):
        t = s / steps
        x = sum(math.comb(n, k) * (1 - t) ** (n - k) * t ** k * ctrl[k][0] for k in range(n + 1))
        y = sum(math.comb(n, k) * (1 - t) ** (n - k) * t ** k * ctrl[k][1] for k in range(n + 1))
        out.append((x, y))
    return out


def flatten_path(commands: str) -> List[Point]:
    """Flatten a small absolute SVG path (M, L, H, V, Q, C, Z) to one polyline."""
    tok = commands.replace(",", " ")
    for c in "MLHVQCZ":
        tok = tok.replace(c, f" {c} ")
    parts = tok.split()
    pts: List[Point] = []
    cur: Point = (0.0, 0.0)
    start = cur
    i = 0
    cmd = ""

    def num() -> float:
        nonlocal i
        i += 1
        return float(parts[i - 1])

    while i < len(parts):
        if parts[i] in tuple("MLHVQCZ"):
            cmd = parts[i]
            i += 1
            if cmd == "Z":
                pts.append(start)
                cur = start
                continue
        if cmd in ("M", "L"):
            cur = (num(), num())
            if cmd == "M":
                start = cur
                cmd = "L"
            pts.append(cur)
        elif cmd == "H":
            cur = (num(), cur[1])
            pts.append(cur)
        elif cmd == "V":
            cur = (cur[0], num())
            pts.append(cur)
        elif cmd == "Q":
            c1, e = (num(), num()), (num(), num())
            pts.extend(_bezier([cur, c1, e]))
            cur = e
        elif cmd == "C":
            c1, c2, e = (num(), num()), (num(), num()), (num(), num())
            pts.extend(_bezier([cur, c1, c2, e]))
            cur = e
        else:
            raise ValueError(f"bad path {commands!r}")
    return pts


def _line(a: Point, b: Point, w: float = _STROKE) -> Op:
    return ("stroke", [a, b], False, w)


def _poly(pts: Sequence[Point], w: float = _STROKE) -> Op:
    return ("stroke", list(pts), True, w)


def _open(pts: Sequence[Point], w: float = _STROKE) -> Op:
    return ("stroke", list(pts), False, w)


def _solid(pts: Sequence[Point]) -> Op:
    return ("fill", list(pts))


def _ring(cx: float, cy: float, r: float, w: float = _STROKE) -> Op:
    return ("stroke", arc(cx, cy, r, 0, 360, 48), True, w)


def _head(tip: Point, direction: Point, size: float = 4.0) -> Op:
    """A filled arrow head with its tip at ``tip`` pointing along ``direction``."""
    d = math.hypot(*direction) or 1.0
    ux, uy = direction[0] / d, direction[1] / d
    nx, ny = -uy, ux
    bx, by = tip[0] - ux * size * 1.2, tip[1] - uy * size * 1.2
    return _solid([tip, (bx + nx * size * 0.8, by + ny * size * 0.8), (bx - nx * size * 0.8, by - ny * size * 0.8)])


def _gear() -> List[Op]:
    teeth = 8
    pts: List[Point] = []
    for k in range(teeth):
        base = 360.0 * k / teeth
        for a, r in ((-12, 7.2), (-8, 10.4), (8, 10.4), (12, 7.2)):
            ang = math.radians(base + a)
            pts.append((12 + r * math.cos(ang), 12 + r * math.sin(ang)))
    return [_poly(pts, 1.8), _ring(12, 12, 3.2, 1.8)]


def _reload() -> List[Op]:
    a_end = 255.0
    t = math.radians(a_end)
    tangent = (-math.sin(t), math.cos(t))
    tip = (12 + 8 * math.cos(t) + 3.2 * tangent[0], 12 + 8 * math.sin(t) + 3.2 * tangent[1])
    return [_open(arc(12, 12, 8, -45, a_end, 40)), _head(tip, tangent, 4.2)]


def _lasso() -> List[Op]:
    loop = arc(12, 9, 9, 0, 360, 48, ry=5.8)
    tail = flatten_path("M 9 14.2 Q 7 18 10 20 Q 13 21.5 14 18.5")
    return [_poly(loop), _open(tail), ("dot", 14, 17.5, 1.4)]


def _brush() -> List[Op]:
    bristles = flatten_path("M 9 11 L 13 15 Q 13 19 9 20.5 Q 5 22 3.5 20.5 Q 4 18 5.5 16 Q 6 12.5 9 11 Z")
    return [_solid(bristles), _line((11, 13), (20, 4), 3.0), _line((9.2, 10.6), (13.4, 14.8), 2.2)]


def _eraser() -> List[Op]:
    return [
        _poly([(4, 16), (13, 7), (19, 13), (10, 22)]),
        _line((8.5, 11.5), (14.5, 17.5)),
        _line((14, 22), (21, 22)),
    ]


def _fill() -> List[Op]:
    return [
        _poly([(11, 3), (20, 12), (12, 20), (3, 11)]),
        _line((3, 11), (20, 11)),
        _solid([(21, 14.5), (23, 18), (22, 20.5), (20, 20.5), (19, 18)]),
    ]


def _movie() -> List[Op]:
    """A film strip (a frame with perforations on both sides) with a small down arrow below, centred."""
    ops: List[Op] = [
        _poly([(3, 2.5), (21, 2.5), (21, 14.5), (3, 14.5)], 1.8),
        _line((7.5, 2.5), (7.5, 14.5), 1.4),
        _line((16.5, 2.5), (16.5, 14.5), 1.4),
    ]
    for y in (4.2, 7.9, 11.6):  # perforations
        ops.append(_solid([(4.6, y), (6.2, y), (6.2, y + 1.6), (4.6, y + 1.6)]))
        ops.append(_solid([(17.8, y), (19.4, y), (19.4, y + 1.6), (17.8, y + 1.6)]))
    ops += [_line((12, 17), (12, 21.5), 1.8), _open([(8.6, 18.6), (12, 22), (15.4, 18.6)], 1.8)]
    return ops


_GEOMETRY: Dict[str, List[Op]] = {
    "plus": [_line((12, 5), (12, 19)), _line((5, 12), (19, 12))],
    "minus": [_line((5, 12), (19, 12))],
    "delete": [_line((5, 5), (19, 19)), _line((19, 5), (5, 19))],
    "up": [_line((12, 19), (12, 5)), _open([(6, 11), (12, 5), (18, 11)])],
    "down": [_line((12, 5), (12, 19)), _open([(6, 13), (12, 19), (18, 13)])],
    "rename": [_poly([(16, 4), (20, 8), (8, 20), (3, 21), (4, 16)]), _line((13, 7), (17, 11))],
    "plot": [_open([(3, 3), (3, 21), (21, 21)]), _open([(7, 15), (11, 10), (15, 13), (20, 6)])],
    "import": [
        _open([(4, 15), (4, 20), (20, 20), (20, 15)]),
        _line((12, 4), (12, 15)),
        _open([(7, 10), (12, 15), (17, 10)]),
    ],
    "save": [
        _poly([(4, 4), (17, 4), (20, 7), (20, 20), (4, 20)]),
        _open([(8, 4), (8, 9), (15, 9), (15, 4)]),
        _open([(7, 20), (7, 13), (17, 13), (17, 20)]),
    ],
    "undo": [
        _open([(9, 14), (4, 9), (9, 4)]),
        _open([(4, 9), (14.5, 9)] + arc(14.5, 14.5, 5.5, -90, 90, 16) + [(11, 20)]),
    ],
    "crosshair": [
        _line((12, 2.5), (12, 8)), _line((12, 16), (12, 21.5)),
        _line((2.5, 12), (8, 12)), _line((16, 12), (21.5, 12)),
        ("dot", 12, 12, 1.6),
    ],
    "square": [_poly([(4.5, 4.5), (19.5, 4.5), (19.5, 19.5), (4.5, 19.5)])],
    "circle": [_ring(12, 12, 8)],
    "gear": _gear(),
    "brush": _brush(),
    "eraser": _eraser(),
    "fill": _fill(),
    "lasso": _lasso(),
    "play": [_solid([(7, 4), (20, 12), (7, 20)]), _poly([(7, 4), (20, 12), (7, 20)], 1.5)],
    "pause": [_solid([(6, 4), (10, 4), (10, 20), (6, 20)]), _solid([(14, 4), (18, 4), (18, 20), (14, 20)])],
    "stop": [_solid([(6, 6), (18, 6), (18, 18), (6, 18)])],
    "reload": _reload(),
    "movie": _movie(),
}

ICON_NAMES: Tuple[str, ...] = tuple(_GEOMETRY)


DENSE_SIZE = 13  # base size at 100% for dense rows (side panel tool rows, Layers box): keeps the panel as narrow as before


def pixel_size(master: tk.Misc, base: int = BASE_SIZE) -> int:
    """Icon size in pixels: ``base`` at 100% (96 dpi), scaled with the display (``tk scaling``)."""
    try:
        dpi = float(master.winfo_fpixels("1i"))
    except Exception:
        dpi = 96.0
    return max(8, int(round(base * dpi / 96.0)))


def render(name: str, size: int, color: str = NORMAL) -> Image.Image:
    """The icon as an anti-aliased RGBA image of ``size`` x ``size`` pixels."""
    try:
        ops = _GEOMETRY[name]
    except KeyError:
        raise ValueError(f"unknown icon {name!r}") from None
    rgb = ImageColor.getrgb(color)[:3]
    k = _SUPERSAMPLE
    big = size * k
    u = big / 24.0
    img = Image.new("RGBA", (big, big), rgb + (0,))
    d = ImageDraw.Draw(img)
    fg = rgb + (255,)

    def sc(pts: Sequence[Point]) -> List[Point]:
        return [(x * u, y * u) for x, y in pts]

    for op in ops:
        kind = op[0]
        if kind == "fill":
            d.polygon(sc(op[1]), fill=fg)
        elif kind == "dot":
            cx, cy, r = op[1] * u, op[2] * u, op[3] * u
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fg)
        else:
            _, pts, closed, w = op
            p = sc(pts)
            wpx = max(w * u, 1.0)
            seq = p + [p[0]] if closed else p
            d.line(seq, fill=fg, width=int(round(wpx)), joint="curve")
            r = wpx / 2.0  # round caps and joins
            for x, y in seq:
                d.ellipse([x - r, y - r, x + r, y + r], fill=fg)
    return img.resize((size, size), Image.LANCZOS)


def get_icon(master: tk.Misc, name: str, color: str = NORMAL, size: Optional[int] = None) -> ImageTk.PhotoImage:
    """A cached ``PhotoImage`` of icon ``name`` (cached per root by name, size and colour)."""
    px = int(size) if size else pixel_size(master)
    root = master.winfo_toplevel()
    cache: Dict[Any, ImageTk.PhotoImage] = root.__dict__.setdefault("_brkraw_vector_icons", {})
    key = (name, px, color.lower())
    if key not in cache:
        cache[key] = ImageTk.PhotoImage(render(name, px, color), master=root)
    return cache[key]


def contact_sheet(
    sizes: Sequence[int] = (16, 32), cols: int = 8, colors: Sequence[str] = (NORMAL, DISABLED, ACCENT)
) -> Image.Image:
    """All icons at each size and colour on a white sheet, for a visual check."""
    names = ICON_NAMES
    rows: List[Tuple[int, str, List[str]]] = []
    for s in sizes:
        for c in colors:
            for i in range(0, len(names), cols):
                rows.append((s, c, list(names[i:i + cols])))
    sheet = Image.new("RGBA", (cols * 48 + 16, len(rows) * 48 + 16), (255, 255, 255, 255))
    for r, (s, c, chunk) in enumerate(rows):
        for j, n in enumerate(chunk):
            sheet.alpha_composite(render(n, s, c), (8 + j * 48 + (48 - s) // 2, 8 + r * 48 + (48 - s) // 2))
    return sheet
