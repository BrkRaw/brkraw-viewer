"""Color tables of the display model (own LUT code, no matplotlib).

``lut(name)`` is a (256, 3) uint8 table. The smooth maps below are piecewise-linear through a few
anchor colors; ``labels`` is the automatic discrete table for integer maps (``labels_rgba``): distinct
colors from the label palette, 0 transparent.

Saved maps (made in the colormap editor) are definitions ``{"stops", "low", "steps"}`` kept in a
registry (:func:`set_saved`, :func:`register`); they are listed after the built-in maps. Reading and
writing their files is ``app.services.colormap_store``.

A saved map of kind ``"labels"`` is ``{"kind": "labels", "n", "seed", "colors"}``: N colors in index
order for integer images (:func:`saved_labels_rgba`: the v-th label present takes the v-th color).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np

from . import labeltable
from .randomcolors import MAX_N as MAX_LABELS, MIN_N as MIN_LABELS

#: Colormap names offered for an image layer (the order of the combo).
CMAPS = (
    "gray", "gray_r", "hot", "jet", "red", "green", "blue",
    "viridis", "magma", "inferno", "cividis", "coolwarm", "RdBu", "twilight",
    # white (or near-white) at Low, for a white background and for the positive / negative maps
    "reds-w", "blues-w", "greens-w", "grays-w", "purples-w", "hot-w",
    # MATLAB-style maps with plain formulas (parula is MathWorks' own and is not copied: viridis is the
    # perceptually uniform alternative, CC0)
    "cool", "spring", "summer", "autumn", "winter", "copper", "bone",
)
#: The discrete automatic table for integer maps; offered for image layers next to CMAPS.
LABELS_CMAP = "labels"
ALL_CMAPS = CMAPS + (LABELS_CMAP,)

#: What a saved map shows at Low: its own color, white, or nothing.
LOW_MODES = ("map", "white", "transparent")
MIN_STOPS, MAX_STOPS = 2, 32
MIN_STEPS, MAX_STEPS = 2, 64
_NAME = re.compile(r"[\w \-().+]{1,64}")
_HEX = re.compile(r"#[0-9a-fA-F]{6}")

#: name -> (definition, (256, 3) colors, (256,) alpha in 0..1 or None when opaque)
_SAVED: Dict[str, tuple] = {}
_revision = 0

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
    "reds-w": ((255, 255, 255), (255, 237, 204), (254, 208, 140), (253, 165, 90), (242, 115, 60),
               (220, 60, 42), (180, 20, 38), (135, 0, 38), (85, 0, 30)),
    "blues-w": ((255, 255, 255), (222, 243, 248), (176, 224, 236), (115, 196, 224), (65, 158, 210),
                (40, 112, 190), (35, 74, 165), (28, 44, 126), (12, 20, 75)),
    "greens-w": ((255, 255, 255), (238, 248, 205), (199, 233, 157), (145, 209, 125), (83, 180, 100),
                 (36, 146, 80), (8, 113, 70), (0, 82, 58), (0, 50, 40)),
    "grays-w": ((255, 255, 255), (0, 0, 0)),
    "purples-w": ((255, 255, 255), (242, 232, 246), (220, 200, 235), (192, 162, 220), (163, 122, 200),
                  (136, 82, 175), (112, 44, 145), (84, 16, 112), (52, 0, 75)),
    "hot-w": ((255, 255, 255), (255, 250, 180), (255, 225, 80), (255, 180, 0), (255, 120, 0),
              (240, 55, 0), (195, 0, 0), (130, 0, 0), (60, 0, 0)),
    "cool": ((0, 255, 255), (255, 0, 255)),
    "spring": ((255, 0, 255), (255, 255, 0)),
    "summer": ((0, 128, 102), (255, 255, 102)),
    "autumn": ((255, 0, 0), (255, 255, 0)),
    "winter": ((0, 0, 255), (0, 255, 128)),
}


def _from_anchors(anchors: Tuple[Tuple[int, int, int], ...]) -> np.ndarray:
    pts = np.asarray(anchors, dtype=np.float64)
    x = np.linspace(0.0, 1.0, len(pts))
    t = np.arange(256, dtype=np.float64) / 255.0
    return np.stack([np.interp(t, x, pts[:, c]) for c in range(3)], axis=1)


def check_name(name: Any) -> str:
    """The name of a saved map without outer blanks; ValueError when it cannot be one."""
    text = str(name).strip()
    if not _NAME.fullmatch(text) or text.startswith(".") or text.casefold().endswith(".pair"):
        raise ValueError(
            f"name: got {name!r}, expected 1 to 64 letters, digits, blanks or - _ . ( ) + "
            "(not starting with a dot, not ending in .pair)"
        )
    if text.casefold() in {c.casefold() for c in ALL_CMAPS}:
        raise ValueError(f"name: got {name!r}, a built-in map has this name")
    return text


#: The kind of a map of N colors; a map without a kind has stops.
LABELS_KIND = "labels"


def _check_labels(doc: Mapping) -> dict:
    n, seed, raw = doc.get("n"), doc.get("seed"), doc.get("colors")
    if isinstance(n, bool) or not isinstance(n, int) or not MIN_LABELS <= n <= MAX_LABELS:
        raise ValueError(f"n: got {n!r}, expected {MIN_LABELS} to {MAX_LABELS}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed: got {seed!r}, expected a whole number of 0 or more")
    if not isinstance(raw, (list, tuple)) or len(raw) != n:
        raise ValueError(f"colors: expected a list of {n} colors")
    for color in raw:
        if not isinstance(color, str) or not _HEX.fullmatch(color):
            raise ValueError(f"color: got {color!r}, expected #rrggbb")
    return {"kind": LABELS_KIND, "n": n, "seed": seed, "colors": tuple(c.lower() for c in raw)}


def _rgb_list(colors) -> np.ndarray:
    return np.asarray([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in colors], dtype=np.uint8)


def check_definition(doc: Mapping) -> dict:
    """``{"stops": ((position, "#rrggbb"), ...) by position, "low", "steps"}``, or for ``"kind": "labels"``
    ``{"kind", "n", "seed", "colors"}``; ValueError names the field."""
    if not isinstance(doc, Mapping):
        raise ValueError(f"map: got {type(doc).__name__}, expected an object")
    kind = doc.get("kind")
    if kind == LABELS_KIND:
        return _check_labels(doc)
    if kind not in (None, "stops"):
        raise ValueError(f"kind: got {kind!r}, expected 'stops' or {LABELS_KIND!r}")
    raw = doc.get("stops")
    if not isinstance(raw, (list, tuple)) or not MIN_STOPS <= len(raw) <= MAX_STOPS:
        raise ValueError(f"stops: got {raw!r}, expected {MIN_STOPS} to {MAX_STOPS} [position, color] pairs")
    stops = []
    for item in raw:
        try:
            pos, color = item
            pos = float(pos)
        except (TypeError, ValueError):
            raise ValueError(f"stops: got {item!r}, expected [position, color]") from None
        if not 0.0 <= pos <= 1.0:  # NaN fails here too
            raise ValueError(f"position: got {pos!r}, expected 0.0 to 1.0")
        if not isinstance(color, str) or not _HEX.fullmatch(color):
            raise ValueError(f"color: got {color!r}, expected #rrggbb")
        stops.append((pos, color.lower()))
    low = doc.get("low", "map")
    if low not in LOW_MODES:
        raise ValueError(f"low: got {low!r}, expected one of {list(LOW_MODES)}")
    steps = doc.get("steps")
    if steps is not None and (isinstance(steps, bool) or not isinstance(steps, int)
                              or not MIN_STEPS <= steps <= MAX_STEPS):
        raise ValueError(f"steps: got {steps!r}, expected null (smooth) or {MIN_STEPS} to {MAX_STEPS}")
    return {"stops": tuple(sorted(stops, key=lambda s: s[0])), "low": low, "steps": steps}


def build_table(definition: Mapping) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """Colors (256, 3) uint8 and alpha (256,) in 0..1 (None when opaque) of a definition.

    Smooth: piecewise-linear through the stops; white or transparent sits at Low and runs into the
    first stop. N steps: N equal bands, each the smooth color at its center; with white or transparent
    the first band is that.
    """
    d = check_definition(definition)
    if d.get("kind") == LABELS_KIND:  # N equal bands in index order, where only a ramp can be drawn
        return _rgb_list(d["colors"])[np.arange(256) * d["n"] // 256], None
    pos = [p for p, _c in d["stops"]]
    rgbs = [[int(c[i:i + 2], 16) for i in (1, 3, 5)] for _p, c in d["stops"]]
    alphas = [1.0] * len(pos)
    low, steps = d["low"], d["steps"]
    low_rgb = [255, 255, 255] if low == "white" else rgbs[0]
    low_alpha = 0.0 if low == "transparent" else 1.0
    t = np.arange(256) / 255.0
    if steps is not None:
        band = np.minimum(np.arange(256) * steps // 256, steps - 1)
        t = (band + 0.5) / steps
    elif low != "map" and pos[0] > 0.0:
        pos, rgbs, alphas = [0.0, *pos], [low_rgb, *rgbs], [low_alpha, *alphas]
    colors = np.asarray(rgbs, dtype=np.float64)
    rgb = np.round(np.stack([np.interp(t, pos, colors[:, c]) for c in range(3)], axis=1))
    alpha = np.interp(t, pos, alphas)
    if low != "map":
        first = np.arange(256) < (1 if steps is None else int(np.sum(band == 0)))
        alpha[first] = low_alpha
        if low == "white":
            rgb[first] = 255.0
    return rgb.astype(np.uint8), None if np.all(alpha >= 1.0) else alpha.astype(np.float32)


def set_saved(definitions: Mapping[str, Mapping]) -> None:
    """Replace the saved maps (name -> checked or raw definition)."""
    global _revision
    built = {name: (check_definition(d), *build_table(d)) for name, d in definitions.items()}
    _SAVED.clear()
    _SAVED.update(built)
    _revision += 1


def register(name: str, definition: Mapping) -> None:
    """Add or replace one saved map."""
    global _revision
    _SAVED[check_name(name)] = (check_definition(definition), *build_table(definition))
    _revision += 1


def revision() -> int:
    """Counts changes of the saved maps, so cached pictures of a map with the same name are redrawn."""
    return _revision


def saved_names() -> Tuple[str, ...]:
    return tuple(sorted(_SAVED, key=str.casefold))


def is_labels(name: str) -> bool:
    """True for a saved map of N colors."""
    saved = _SAVED.get(str(name))
    return saved is not None and saved[0].get("kind") == LABELS_KIND


def is_discrete(name: str) -> bool:
    """True for a map of integer values: it has no display range."""
    return name == LABELS_CMAP or is_labels(name)


def label_list(name: str) -> Optional[np.ndarray]:
    """(N, 3) uint8 colors of a saved map of N colors in index order, else None."""
    return _rgb_list(_SAVED[str(name)][0]["colors"]) if is_labels(name) else None


def label_map_names() -> Tuple[str, ...]:
    return tuple(n for n in saved_names() if is_labels(n))


def image_names() -> Tuple[str, ...]:
    """The maps of a side of the Colormap card: built-in, then the saved ones with stops."""
    return CMAPS + tuple(n for n in saved_names() if not is_labels(n))


def all_names() -> Tuple[str, ...]:
    """``ALL_CMAPS``, then the saved maps."""
    return ALL_CMAPS + saved_names()


#: Stop positions of the built-in maps that are not given by anchors (the editor's "Start from").
_BREAKS = {
    "gray": (0.0, 1.0), "gray_r": (0.0, 1.0), "red": (0.0, 1.0), "green": (0.0, 1.0), "blue": (0.0, 1.0),
    "hot": (0.0, 1 / 3, 2 / 3, 1.0), "copper": (0.0, 0.8, 1.0), "bone": (0.0, 0.375, 0.75, 1.0),
    "jet": (0.0, 0.11, 0.125, 0.34, 0.35, 0.375, 0.64, 0.65, 0.66, 0.89, 0.91, 1.0),
}


def definition(name: str) -> dict:
    """The definition of a saved map (of either kind), or color stops that reproduce a built-in map."""
    if name in _SAVED:
        return dict(_SAVED[name][0])
    if name in _ANCHORS:
        positions = tuple(np.linspace(0.0, 1.0, len(_ANCHORS[name])))
    else:
        positions = _BREAKS.get(name, _BREAKS["gray"])
    table = lut(name)
    stops = tuple((float(p), "#%02x%02x%02x" % tuple(int(c) for c in table[int(round(p * 255))])) for p in positions)
    return {"stops": stops, "low": "map", "steps": None}


def table(name: str) -> np.ndarray:
    """:func:`lut`, with a fourth alpha column (256, 4) when the map has transparent parts."""
    rgb = lut(name)
    saved = _SAVED.get(str(name))
    if saved is None or saved[2] is None:
        return rgb
    return np.concatenate([rgb, np.round(saved[2] * 255.0).astype(np.uint8)[:, None]], axis=1)


def alpha(name: str) -> Optional[np.ndarray]:
    """(256,) alpha in 0..1 of a map with transparent parts, else None."""
    saved = _SAVED.get(str(name))
    return None if saved is None else saved[2]


def lut(name: str) -> np.ndarray:
    """(256, 3) uint8 color table for a ``cmap`` name; unknown names give gray."""
    if str(name) in _SAVED:
        return _SAVED[str(name)][1].copy()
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
    elif low == "copper":
        x = ramp / 255.0
        table = np.round(np.stack([np.minimum(1.0, 1.25 * x), 0.7812 * x, 0.4975 * x], axis=1) * 255.0)
    elif low == "bone":
        hot = np.stack([np.clip(ramp * 8 / 3, 0, 255), np.clip(ramp * 8 / 3 - 255, 0, 255),
                        np.clip(ramp * 4 - 765, 0, 255)], axis=1)
        table = np.round((7.0 * ramp[:, None] + hot[:, ::-1]) / 8.0)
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


def label_color_table(n: int) -> np.ndarray:
    """(n, 3) uint8: color of index i is the label palette color of i (row 0 is unused black)."""
    pal = np.asarray(labeltable.PALETTE, dtype=np.uint8)
    idx = np.arange(max(int(n), 1))
    out = pal[(idx - 1) % len(pal)]
    out[0] = (0, 0, 0)
    return out


def _rounded_labels(data) -> np.ndarray:
    """Round finite label values for slices, lists and surfaces. Nonpositive indices are background."""
    a = np.asarray(data)
    if a.dtype.kind in "iub":
        return a
    out = np.rint(a)
    return np.where(np.isfinite(out) & (out > 0), out, 0)


def labels_rgba(values, *, alpha: float = 1.0, visible: bool = True, rules=None):
    """Color and alpha of an integer-valued plane with the automatic table: 0, negative and NaN are
    transparent. Returns ``(rgb float32 (h, w, 3), a float32 (h, w))`` like the other ``*_rgba``."""
    from .composite import transparency_mask

    v = np.asarray(values, dtype=np.float64)
    idx = _rounded_labels(v).astype(np.int64)
    pal = np.asarray(labeltable.PALETTE, dtype=np.float32)
    rgb = pal[(np.maximum(idx, 1) - 1) % len(pal)]
    shown = idx > 0
    if rules:
        shown &= ~transparency_mask(v, rules)
    a = np.where(shown, float(alpha) * (1.0 if visible else 0.0), 0.0).astype(np.float32)
    return rgb.astype(np.float32), a


def is_integer_data(data) -> bool:
    """True for an integer array, or one whose finite values are all whole numbers."""
    a = np.asarray(data)
    if a.dtype.kind in "iub":
        return True
    flat = a.reshape(-1)
    for start in range(0, flat.size, 1 << 20):  # an ordinary image ends at the first part
        part = flat[start:start + (1 << 20)]
        part = part[np.isfinite(part)]
        if not np.array_equal(part, np.rint(part)):
            return False
    return True


def present_labels(data) -> np.ndarray:
    """The label numbers above 0 found in ``data`` (rounded), ascending."""
    values = np.unique(_rounded_labels(data))
    return values[values > 0].astype(np.int64)


def saved_labels_rgba(name: str, values, present: np.ndarray, *, alpha: float = 1.0, rules=None):
    """:func:`labels_rgba` with a saved map of N colors: value v takes the color of the place of v in
    ``present`` (the labels of the whole layer), starting over after the N-th."""
    from .composite import transparency_mask

    colors = label_list(name).astype(np.float32)
    v = np.asarray(values, dtype=np.float64)
    idx = _rounded_labels(v).astype(np.int64)
    rank = np.searchsorted(np.asarray(present, dtype=np.int64), idx)
    shown = idx > 0
    if rules:
        shown &= ~transparency_mask(v, rules)
    a = np.where(shown, float(alpha), 0.0).astype(np.float32)
    return colors[rank % len(colors)], a


def saved_labels_table(name: str, present: np.ndarray) -> np.ndarray:
    """(top label + 1, 3) uint8 table of a saved map of N colors, indexed by label number: each label of
    ``present`` has the color :func:`saved_labels_rgba` gives it (row 0 is unused black)."""
    top = int(present[-1]) if len(present) else 0
    out = saved_labels_rgba(name, np.arange(top + 1), present)[0].astype(np.uint8)
    out[0] = (0, 0, 0)
    return out
