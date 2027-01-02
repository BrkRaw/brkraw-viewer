"""Files of the saved look: the last session and the named presets (no Tk).

Both live in the BrkRaw config folder (``BRKRAW_CONFIG_HOME`` or ``~/.brkraw``):
``viewer/last_session.json`` and ``viewer/presets/<name>.json`` (one file per preset, so it can be copied
to another computer). A file holds ``{"version": 1, "look": {...}}``. The look is about appearance only;
dataset paths are never part of it. A file that cannot be read, is not such a document, or has another
version is ignored with a warning; a single unusable value is dropped with a warning.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from brkraw.core.config import resolve_root

from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.core.colormaps import all_names
from brkraw_viewer.core.crosshair import normalize_crosshair_style
from brkraw_viewer.core.position import MODES as POSITION_MODES
from brkraw_viewer.core.layers import DEFAULT_NEG_CMAP, STYLE_CHECKS
from brkraw_viewer.core.movie import DEFAULT_FPS, clamp_fps

logger = logging.getLogger("brkraw.viewer")

VERSION = 1
SPACES = ("raw", "scanner", "subject_ras")
BACKGROUNDS = ("black", "white")
MOSAIC_ORIENTATIONS = ("Axial", "Coronal", "Sagittal")
MOSAIC_MAX_COLUMNS = 12
# "Orientation" is the section of the left panel; the others are in the side panel.
SECTION_DEFAULTS = {"Control": True, "Colormap": False, "Orientation": False, "ROI tool": True, "Segment tool": False}
_NAME = re.compile(r"[\w \-().+]{1,64}")


def default_look() -> Dict[str, Any]:
    """The look of a first start; a ``None`` size means "the default size"."""
    return {
        "window": None,
        "layout": {"layout": "1x3", "single": "z", "labels": True},
        "left_panel": {"open": True, "width": None},
        "side_panel": {"open": True, "width": None, "layers_height": None, "sections": dict(SECTION_DEFAULTS)},
        "timecourse": {"folded": True, "height": None},
        "orientation": {"space": "scanner", "flip": [False, False, False]},
        "crosshair": {"show": True, "style": _crosshair(None)},
        "position": "number",
        "display": {
            "base": {"cmap": "gray", "chosen": False, "window": None, "alpha": 1.0, "interpolation": "nearest",
                     "negative": False, "neg_cmap": DEFAULT_NEG_CMAP, "neg_window": None},
            "underlay": {"cmap": "gray", "chosen": False, "window": None, "alpha": 0.6, "interpolation": "nearest",
                         "negative": False, "neg_cmap": DEFAULT_NEG_CMAP, "neg_window": None},
            "image": None,
            "label": None,
        },
        "view3d": {"mode": r3d.OFF, "tf": None, "glass": False, "quality": "full", "axis_guide": True},
        "fps": DEFAULT_FPS,
        "background": "black",
        "colorbar": False,
        # per mosaic orientation: the direction of the tiles ("+" world positive, "-"); None: low index first
        "mosaic_order": {name: None for name in MOSAIC_ORIENTATIONS},
        # the last orientation, and per orientation the values set by hand (``_mosaic_kept``); None: the default
        "mosaic_range": {"orientation": MOSAIC_ORIENTATIONS[0], "kept": {name: None for name in MOSAIC_ORIENTATIONS}},
    }


def _crosshair(raw: Any) -> Dict[str, Any]:
    style = normalize_crosshair_style(raw)
    return {**style, "color": list(style["color"])}


# ----- validation -----

def _bool(v: Any) -> bool:
    if not isinstance(v, bool):
        raise ValueError(f"got {v!r}, expected true or false")
    return v


def _size(v: Any) -> Optional[int]:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 100000:
        raise ValueError(f"got {v!r}, expected a size in pixels or null")
    return int(v)


def _one_of(values: tuple) -> Callable[[Any], Any]:
    def check(v: Any) -> Any:
        if v not in values:
            raise ValueError(f"got {v!r}, expected one of {list(values)}")
        return v

    return check


def _fields(raw: Any, checks: Dict[str, Callable[[Any], Any]], where: str) -> Dict[str, Any]:
    """The keys of ``raw`` that pass their check; the others are dropped with a warning."""
    if not isinstance(raw, dict):
        raise ValueError(f"got {type(raw).__name__}, expected an object")
    out: Dict[str, Any] = {}
    for key, check in checks.items():
        if key not in raw:
            continue
        try:
            out[key] = check(raw[key])
        except Exception as exc:
            logger.warning("Saved viewer look: %s.%s ignored (%s)", where, key, exc)
    return out


def _sub(checks: Dict[str, Callable[[Any], Any]], where: str) -> Callable[[Any], Any]:
    return lambda raw: _fields(raw, checks, where)


def _optional(check: Callable[[Any], Any]) -> Callable[[Any], Any]:
    return lambda v: None if v is None else check(v)


def _window_size(v: Any) -> Dict[str, int]:
    width, height = _size(v["width"]), _size(v["height"])
    if not width or not height:
        raise ValueError(f"got {v!r}, expected a width and a height")
    return {"width": width, "height": height}


def _sections(v: Any) -> Dict[str, bool]:
    return _fields(v, {name: _bool for name in SECTION_DEFAULTS}, "side_panel.sections")


def _flip(v: Any) -> list:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise ValueError(f"got {v!r}, expected three true/false values")
    return [_bool(x) for x in v]


def _tf(v: Any) -> list:
    pts = [[float(x), float(a)] for x, a in v]
    if len(pts) < 2 or any(not (0.0 <= x <= 1.0 and 0.0 <= a <= 1.0) for x, a in pts):
        raise ValueError(f"got {v!r}, expected at least 2 points inside 0..1")
    return pts


def _window(v: Any) -> Optional[list]:
    got = STYLE_CHECKS["window"](None if v is None else tuple(v))
    return None if got is None else [float(got[0]), float(got[1])]


def _neg_window(v: Any) -> Optional[list]:
    got = STYLE_CHECKS["neg_window"](None if v is None else tuple(v))
    return None if got is None else [float(got[0]), float(got[1])]


def _fps(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"got {v!r}, expected frames per second")
    return clamp_fps(v)


def _mosaic_kept(v: Any) -> Dict[str, Any]:
    """Start, End, Step and Columns of a mosaic, the slice count ``n`` they belong to, and whether Step or Columns
    were set by hand."""
    out = {key: v[key] for key in ("n", "start", "end", "step", "columns")}
    if any(type(value) is not int for value in out.values()):
        raise ValueError(f"got {v!r}, expected whole numbers")
    n = out["n"]
    if not (n >= 1 and 0 <= out["start"] <= out["end"] < n and 1 <= out["step"] <= n
            and 1 <= out["columns"] <= MOSAIC_MAX_COLUMNS):
        raise ValueError(f"got {v!r}, expected slices inside the {n} of the scan")
    return {**out, "by_hand": _bool(v["by_hand"])}


def _cmap(v: Any) -> Any:
    return _one_of(all_names())(v)  # asked each time: the saved maps are loaded after import


def _default_missing_maps(raw: Any, look: Dict[str, Any]) -> None:
    """A file that names a map this computer does not have gets the default map, with a log line."""
    display = raw.get("display") if isinstance(raw, dict) else None
    if not isinstance(display, dict):
        return
    known = all_names()
    for kind in ("base", "underlay", "image"):
        fields = display.get(kind)
        if not isinstance(fields, dict):
            continue
        for key, default in (("cmap", "gray"), ("neg_cmap", DEFAULT_NEG_CMAP)):
            name = fields.get(key)
            if not isinstance(name, str) or name in known:
                continue
            logger.warning("Saved viewer look: display.%s.%s: colormap %r is not on this computer; "
                           "the default %r is used", kind, key, name, default)
            out = look.setdefault("display", {}).get(kind) or {}
            out[key] = default
            if key == "cmap" and kind != "image":
                out["chosen"] = False  # the default follows the background
            look["display"][kind] = out


def _style_checks(*names: str) -> Dict[str, Callable[[Any], Any]]:
    checks = {
        "cmap": _cmap,
        "chosen": _bool,
        "window": _window,
        "alpha": STYLE_CHECKS["alpha"],
        "interpolation": STYLE_CHECKS["interpolation"],
        "negative": _bool,
        "neg_cmap": _cmap,
        "neg_window": _neg_window,
        "fill": STYLE_CHECKS["fill"],
        "borders": STYLE_CHECKS["borders"],
        "border_color": STYLE_CHECKS["border_color"],
        "threshold": STYLE_CHECKS["threshold"],
        "below": STYLE_CHECKS["below"],
        "outline": STYLE_CHECKS["outline"],
    }
    return {n: checks[n] for n in names}


_SIGNED = ("negative", "neg_cmap", "neg_window")

_DISPLAY = {
    "base": _sub(_style_checks("cmap", "chosen", "window", "alpha", "interpolation", *_SIGNED), "display.base"),
    "underlay": _sub(_style_checks("cmap", "chosen", "window", "alpha", "interpolation", *_SIGNED), "display.underlay"),
    "image": _optional(_sub(_style_checks("cmap", "window", "alpha", "interpolation", *_SIGNED, "threshold",
                                          "below", "outline", "border_color"), "display.image")),
    "label": _optional(_sub(_style_checks("alpha", "fill", "borders", "border_color"), "display.label")),
    # the scan's opacity over an underlay; kept also when saved again before an underlay is chosen
    "alpha_over_underlay": STYLE_CHECKS["alpha"],
}

_LOOK: Dict[str, Callable[[Any], Any]] = {
    "window": _optional(_window_size),
    "layout": _sub({"layout": _one_of(("1x3", "2x2", "single", "mosaic")),
                    "single": _one_of(("y", "z", "x", "3d")), "labels": _bool}, "layout"),
    "left_panel": _sub({"open": _bool, "width": _size}, "left_panel"),
    "side_panel": _sub({"open": _bool, "width": _size, "layers_height": _size, "sections": _sections}, "side_panel"),
    "timecourse": _sub({"folded": _bool, "height": _size}, "timecourse"),
    "orientation": _sub({"space": _one_of(SPACES), "flip": _flip}, "orientation"),
    "crosshair": _sub({"show": _bool, "style": _crosshair}, "crosshair"),
    "position": _one_of(POSITION_MODES),
    "display": _sub(_DISPLAY, "display"),
    "view3d": _sub({"mode": _one_of((r3d.OFF, *r3d.CHOICE_MODES)), "tf": _optional(_tf), "glass": _bool,
                    "quality": _one_of(tuple(r3d.QUALITIES)), "axis_guide": _bool}, "view3d"),
    "fps": _fps,
    "background": _one_of(BACKGROUNDS),
    "colorbar": _bool,
    "mosaic_order": _sub({name: _optional(_one_of(("+", "-"))) for name in MOSAIC_ORIENTATIONS}, "mosaic_order"),
    "mosaic_range": _sub({"orientation": _one_of(MOSAIC_ORIENTATIONS),
                          "kept": _sub({name: _optional(_mosaic_kept) for name in MOSAIC_ORIENTATIONS},
                                       "mosaic_range.kept")}, "mosaic_range"),
}


def sanitize(look: Any) -> Dict[str, Any]:
    """The usable part of a look; keys that are absent stay absent (that setting is left as it is)."""
    return _fields(look, _LOOK, "look")


# ----- files -----

def viewer_dir() -> Path:
    return resolve_root(None) / "viewer"


def session_path() -> Path:
    return viewer_dir() / "last_session.json"


def presets_dir() -> Path:
    return viewer_dir() / "presets"


def check_name(name: str) -> str:
    """The preset name without outer blanks; ValueError when it cannot be a file name."""
    text = str(name).strip()
    if not _NAME.fullmatch(text) or text.startswith("."):
        raise ValueError(
            f"name: got {name!r}, expected 1 to 64 letters, digits, blanks or - _ . ( ) + (not starting with a dot)"
        )
    return text


def preset_path(name: str) -> Path:
    return presets_dir() / f"{check_name(name)}.json"


def read_look(path: Path) -> Optional[Dict[str, Any]]:
    """The look in ``path``; None when there is no such file or it cannot be used (logged)."""
    try:
        if not path.is_file():
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("version") != VERSION or not isinstance(doc.get("look"), dict):
            raise ValueError(f"not a viewer look of version {VERSION}")
        look = sanitize(doc["look"])
        _default_missing_maps(doc["look"], look)
        look.setdefault("mosaic_range", default_look()["mosaic_range"])  # a file of an earlier version
        return look
    except Exception as exc:
        logger.warning("Ignoring the saved viewer look %s: %s", path, exc)
        return None


def write_look(path: Path, look: Dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"version": VERSION, "look": look}, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def preset_names() -> List[str]:
    """The presets in the folder (files whose name is a usable preset name), sorted."""
    try:
        names = [p.stem for p in presets_dir().glob("*.json") if p.is_file()]
    except OSError:
        return []
    good = [n for n in names if _NAME.fullmatch(n) and n == n.strip() and not n.startswith(".")]
    return sorted(good, key=str.casefold)
