"""Import of colour look-up-table files into a label index table (no GUI).

Formats (colour and name per index): ITK-SNAP label description (.txt), FreeSurfer ColorLUT
(``idx name r g b a``), BIDS ``dseg.tsv`` (``index``, ``name``, optional ``color`` hex), 3D Slicer
``.ctbl`` (``idx name r g b a``), and the viewer's own ``.json`` table. The result is
``{index: {"name", "rgb", "visible"}}`` for indices >= 1 (index 0 is background).
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Dict, Optional, Union

from . import labeltable

LUT_SUFFIXES = (".txt", ".tsv", ".ctbl", ".json", ".lut")
_FS_ROW = re.compile(r"^\s*(\d+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def _read_text(src: Path) -> str:
    try:
        return src.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError(f"path: got {str(src)!r} that cannot be read ({exc}), expected a colour table file") from exc


def read_freesurfer_lut(path: Union[str, Path]) -> Dict[int, dict]:
    """FreeSurfer ColorLUT or Slicer .ctbl: ``idx name r g b a`` per line, ``#`` comments."""
    src = Path(path)
    out: Dict[int, dict] = {}
    rows = 0
    for line in _read_text(src).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _FS_ROW.match(line)
        if m is None:
            continue
        rows += 1
        idx, r, g, b, a = int(m.group(1)), int(m.group(3)), int(m.group(4)), int(m.group(5)), int(m.group(6))
        if idx < 1 or max(r, g, b) > 255:
            continue
        out[idx] = {"name": m.group(2), "rgb": (r, g, b), "visible": a > 0}
    if rows == 0:
        raise ValueError(f"path: got {str(src)!r} with no colour rows, expected 'index name r g b a' lines")
    return out


def read_dseg_tsv(path: Union[str, Path]) -> Dict[int, dict]:
    """BIDS dseg.tsv: columns ``index`` and ``name``; ``color`` (hex) is optional (palette colour if absent)."""
    src = Path(path)
    rows = list(csv.DictReader(_read_text(src).splitlines(), delimiter="\t"))
    if not rows or "index" not in rows[0]:
        raise ValueError(f"path: got {str(src)!r} without an 'index' column, expected a BIDS dseg.tsv")
    out: Dict[int, dict] = {}
    for row in rows:
        try:
            idx = int(float(str(row.get("index", "")).strip()))
        except ValueError:
            continue
        if idx < 1:
            continue
        name = str(row.get("name", "") or "").strip()
        m = _HEX.match(str(row.get("color", "") or "").strip())
        rgb = tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if m else labeltable.palette_color(idx)
        out[idx] = {"name": name, "rgb": rgb, "visible": True}
    if not out:
        raise ValueError(f"path: got {str(src)!r} with no rows, expected a BIDS dseg.tsv with index >= 1")
    return out


def read_lut_file(path: Union[str, Path]) -> Dict[int, dict]:
    """Read a colour table file by suffix and content; ValueError names a file that fits no format."""
    src = Path(path)
    suffix = src.suffix.lower()
    if suffix == ".tsv":
        return read_dseg_tsv(src)
    if suffix == ".json":
        return {k: {**v, "visible": True} for k, v in labeltable.read_json_table(src).items()}
    if suffix == ".ctbl":
        return read_freesurfer_lut(src)
    try:
        return labeltable.read_itksnap(src)
    except ValueError:
        pass
    try:
        return read_freesurfer_lut(src)
    except ValueError:
        raise ValueError(
            f"path: got {str(src)!r}, expected an ITK-SNAP label file, FreeSurfer ColorLUT, BIDS dseg.tsv or Slicer .ctbl"
        ) from None


def dseg_beside(nifti_path: Union[str, Path]) -> Optional[Path]:
    """The ``dseg.tsv`` beside a ``*_dseg.nii[.gz]`` file (same stem, ``.tsv``), or None."""
    p = Path(nifti_path)
    name = p.name
    for ext in (".nii.gz", ".nii"):
        if name.endswith(ext):
            cand = p.with_name(name[: -len(ext)] + ".tsv")
            return cand if cand.is_file() else None
    return None
