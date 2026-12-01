"""Index table of a label layer: palette, validation and the ``.labels.json`` sidecar (no GUI)."""

import json
from pathlib import Path
from typing import Dict, Optional, Tuple, Union

PALETTE: Tuple[Tuple[int, int, int], ...] = (
    (230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200), (245, 130, 48), (145, 30, 180),
    (70, 240, 240), (240, 50, 230), (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40),
)
SIDECAR_SUFFIX = ".labels.json"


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
