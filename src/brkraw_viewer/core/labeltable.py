"""Index table of a label layer: palette, validation and the ``.labels.json`` sidecar (no GUI)."""

import json
import re
from pathlib import Path
from typing import Dict, Optional, Tuple, Union

PALETTE: Tuple[Tuple[int, int, int], ...] = (
    (230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200), (245, 130, 48), (145, 30, 180),
    (70, 240, 240), (240, 50, 230), (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40),
)
SIDECAR_SUFFIX = ".labels.json"
ITKSNAP_SUFFIX = "_itksnap.txt"


def palette_color(index: int) -> Tuple[int, int, int]:
    """The default colour of label index >= 1."""
    return PALETTE[(int(index) - 1) % len(PALETTE)]


def _is_int(value) -> bool:
    return hasattr(value, "__index__") and not isinstance(value, bool)


def check_index(index) -> int:
    if not _is_int(index) or int(index) < 1:
        raise ValueError(f"index: got {index!r}, expected an integer >= 1")
    return int(index)


def check_rgb(rgb) -> Tuple[int, int, int]:
    ok = isinstance(rgb, (tuple, list)) and len(rgb) == 3 and all(_is_int(c) and 0 <= int(c) <= 255 for c in rgb)
    if not ok:
        raise ValueError(f"rgb: got {rgb!r}, expected three ints in 0..255")
    return (int(rgb[0]), int(rgb[1]), int(rgb[2]))


def check_name(name) -> str:
    if not isinstance(name, str) or "\n" in name or "\r" in name:
        raise ValueError(f"name: got {name!r}, expected a single-line str")
    return name.strip()


def sidecar_path(nifti_path: Union[str, Path]) -> Path:
    """``<stem>.labels.json`` next to a ``.nii.gz`` or ``.nii`` file."""
    p = Path(nifti_path)
    name = p.name
    for ext in (".nii.gz", ".nii"):
        if name.endswith(ext):
            name = name[: -len(ext)]
            break
    return p.with_name(name + SIDECAR_SUFFIX)


def write_sidecar(path: Union[str, Path], table: Dict[int, dict]) -> Path:
    """Write ``{index: {name, rgb}}`` next to ``path`` from a ``{index: {name, rgb, ...}}`` table."""
    out = sidecar_path(path)
    body = {
        str(int(k)): {"name": str(v.get("name", "")), "rgb": [int(c) for c in v["rgb"]]}
        for k, v in sorted(table.items())
    }
    out.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    return out


def read_sidecar(path: Union[str, Path]) -> Optional[Dict[int, dict]]:
    """Read the sidecar of a label NIfTI; None when absent, ValueError when malformed."""
    src = sidecar_path(path)
    if not src.is_file():
        return None
    return read_json_table(src)


def read_json_table(src: Union[str, Path]) -> Dict[int, dict]:
    """Read a ``{index: {name, rgb}}`` json file; ValueError when malformed."""
    src = Path(src)
    try:
        raw = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("not an object")
        out: Dict[int, dict] = {}
        for key, entry in raw.items():
            out[check_index(int(key))] = {"name": check_name(entry.get("name", "")), "rgb": check_rgb(entry["rgb"])}
        return out
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError(
            f"sidecar: got {str(src)!r} that cannot be read ({exc}), expected {{index: {{name, rgb}}}}"
        ) from exc


def _stem(nifti_path: Union[str, Path]) -> str:
    name = Path(nifti_path).name
    for ext in (".nii.gz", ".nii"):
        if name.endswith(ext):
            return name[: -len(ext)]
    return name


def itksnap_path(nifti_path: Union[str, Path]) -> Path:
    """``<stem>_itksnap.txt`` next to a ``.nii.gz`` or ``.nii`` file."""
    p = Path(nifti_path)
    return p.with_name(_stem(p) + ITKSNAP_SUFFIX)


_ITKSNAP_HEADER = """################################################
# ITK-SnAP Label Description File
# File format:
# IDX   -R-  -G-  -B-  -A--  VIS MSH  LABEL
# Fields:
#    IDX:   Zero-based index
#    -R-:   Red color component (0..255)
#    -G-:   Green color component (0..255)
#    -B-:   Blue color component (0..255)
#    -A-:   Label transparency (0.00 .. 1.00)
#    VIS:   Label visibility (0 or 1)
#    MSH:   Label mesh visibility (0 or 1)
#  LABEL:   Label description
################################################
"""
_ITKSNAP_ROW = re.compile(
    r'^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+([0-9.]+)\s+(\d+)\s+(\d+)\s*(?:"(.*)"|(.*?))\s*$'
)


def write_itksnap(path: Union[str, Path], table: Dict[int, dict]) -> Path:
    """Write an ITK-SNAP label description file from a ``{index: {name, rgb, ...}}`` table."""
    lines = [_ITKSNAP_HEADER + '    0     0    0    0        0  0  0    "Clear Label"']
    for k, v in sorted(table.items()):
        r, g, b = (int(c) for c in v["rgb"])
        name = str(v.get("name", "")).replace('"', "'")
        vis = 1 if v.get("visible", True) else 0
        lines.append(f'{int(k):5d}  {r:4d} {g:4d} {b:4d}        1  {vis}  1    "{name}"')
    out = Path(path)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def read_itksnap(path: Union[str, Path]) -> Dict[int, dict]:
    """Read an ITK-SNAP label description file as ``{index: {name, rgb, visible}}``.

    Index 0 is ignored; a row is visible unless its alpha is 0 or VIS is 0. ValueError when the
    file has no parsable row at all.
    """
    src = Path(path)
    try:
        text = src.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError(f"path: got {str(src)!r} that cannot be read ({exc}), expected an ITK-SNAP label file") from exc
    out: Dict[int, dict] = {}
    rows = 0
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _ITKSNAP_ROW.match(line)
        if m is None:
            continue
        rows += 1
        idx, r, g, b = (int(m.group(i)) for i in range(1, 5))
        if idx < 1 or max(r, g, b) > 255:
            continue
        alpha = float(m.group(5)) if re.fullmatch(r"\d+(\.\d*)?|\.\d+", m.group(5)) else 1.0
        name = m.group(8) if m.group(8) is not None else (m.group(9) or "")
        out[idx] = {"name": name.strip(), "rgb": (r, g, b), "visible": int(m.group(6)) != 0 and alpha > 0}
    if rows == 0:
        raise ValueError(f"path: got {str(src)!r} with no label rows, expected an ITK-SNAP label description")
    return out


def read_table_file(path: Union[str, Path]) -> Dict[int, dict]:
    """Read a label table from a ``.json`` sidecar or an ITK-SNAP description by content."""
    src = Path(path)
    if src.suffix.lower() == ".json":
        return read_json_table(src)
    return read_itksnap(src)


def read_label_table(nifti_path: Union[str, Path]) -> Optional[Dict[int, dict]]:
    """Names and colours of a label NIfTI: ``.labels.json``, else an ITK-SNAP file, else None (palette)."""
    table = read_sidecar(nifti_path)
    if table is not None:
        return table
    for cand in (itksnap_path(nifti_path), Path(nifti_path).with_name(_stem(nifti_path) + ".txt")):
        if cand.is_file():
            try:
                return read_itksnap(cand)
            except ValueError:
                continue
    return None
