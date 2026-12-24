"""Files of the saved colormaps (no Tk).

``<BrkRaw config folder>/viewer/colormaps/`` (``BRKRAW_CONFIG_HOME`` or ``~/.brkraw``) holds one JSON
file per map, ``<name>.json`` with ``{"version": 1, "stops": [[position, "#rrggbb"], ...], "low", "steps"}``;
a map of N colors (for labels) holds
``{"version": 1, "kind": "labels", "n", "seed", "colors": ["#rrggbb", ...]}`` instead;
the file name is the name of the map, so a file copied to another computer appears there. A pair saved
together adds ``<name>.pair.json`` with ``{"version": 1, "positive": name, "negative": name}``.
A file that cannot be used is skipped with a warning.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import List, Mapping

from brkraw.core.config import resolve_root

from brkraw_viewer.core import colormaps

logger = logging.getLogger("brkraw.viewer")

VERSION = 1
PAIR_SUFFIX = ".pair.json"


def colormaps_dir() -> Path:
    return resolve_root(None) / "viewer" / "colormaps"


def _write(path: Path, doc: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def write_map(name: str, definition: Mapping) -> Path:
    name = colormaps.check_name(name)
    d = colormaps.check_definition(definition)
    if d.get("kind") == colormaps.LABELS_KIND:
        doc = {"version": VERSION, **d, "colors": list(d["colors"])}
    else:
        doc = {"version": VERSION, "stops": [list(s) for s in d["stops"]], "low": d["low"], "steps": d["steps"]}
    return _write(colormaps_dir() / f"{name}.json", doc)


def write_pair(name: str, positive: str, negative: str) -> Path:
    path = colormaps_dir() / f"{colormaps.check_name(name)}{PAIR_SUFFIX}"
    return _write(path, {"version": VERSION, "positive": positive, "negative": negative})


def _read(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        raise ValueError(f"not a colormap file of version {VERSION}")
    return doc


def load_saved_maps() -> List[str]:
    """Read the folder into ``core.colormaps``; returns the names of the maps."""
    found = {}
    try:
        paths = sorted(p for p in colormaps_dir().glob("*.json") if p.is_file())
    except OSError as exc:
        logger.warning("Saved colormaps not read: %s", exc)
        paths = []
    for path in paths:
        try:
            doc = _read(path)
            if path.name.endswith(PAIR_SUFFIX):
                if not all(isinstance(doc.get(k), str) for k in ("positive", "negative")):
                    raise ValueError("a pair file needs the names of a positive and a negative map")
                continue
            if colormaps.check_name(path.stem) != path.stem:
                raise ValueError("the file name has outer blanks")
            found[path.stem] = colormaps.check_definition(doc)
        except Exception as exc:
            logger.warning("Skipping the colormap file %s: %s", path, exc)
    colormaps.set_saved(found)
    return list(colormaps.saved_names())
