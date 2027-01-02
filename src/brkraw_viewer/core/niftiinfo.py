"""NIfTI header reading for the file navigator and the world-space alignment (no Tk, data is not read).

World coordinates are RAS mm. A NIfTI maps voxel index -> world by its sform when ``sform_code > 0``, else by
its qform when ``qform_code > 0``, else by the header's base (scaling-only) affine. A display pixel reads the
image at ``inv(A_image) . world``; nothing is resampled.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple, Union

import numpy as np

NIFTI_SUFFIXES = (".nii.gz", ".nii")
_MAX_FILES = 5000
_MAX_DEPTH = 8


def is_nifti_name(name: str) -> bool:
    low = str(name).lower()
    return any(low.endswith(s) for s in NIFTI_SUFFIXES)


def stem_of(name: str) -> str:
    low = str(name).lower()
    for s in NIFTI_SUFFIXES:
        if low.endswith(s):
            return str(name)[: -len(s)]
    return str(name)


def is_dseg_name(name: str) -> bool:
    return is_nifti_name(name) and stem_of(name).lower().endswith("_dseg")


def affine_source(header: Any) -> str:
    """Which header field gives the world affine: ``"sform"``, ``"qform"`` or ``"default"``."""
    try:
        if int(header["sform_code"]) > 0:
            return "sform"
        if int(header["qform_code"]) > 0:
            return "qform"
    except Exception:
        pass
    return "default"


def world_affine(header: Any) -> np.ndarray:
    """4x4 voxel -> world (RAS mm) affine of a nibabel NIfTI header (sform > qform > default)."""
    src = affine_source(header)
    if src == "sform":
        aff = np.array(header.get_sform(), dtype=float)
    elif src == "qform":
        aff = np.array(header.get_qform(), dtype=float)
    else:
        aff = np.array(header.get_base_affine(), dtype=float)
    if aff.shape != (4, 4) or not np.all(np.isfinite(aff)):
        raise ValueError(f"affine: got {aff.shape} with non-finite values, expected a finite 4x4 affine")
    if abs(np.linalg.det(aff[:3, :3])) < 1e-12:
        raise ValueError("affine: got a singular matrix, expected an invertible voxel-to-world affine")
    return aff


def sidecar_tr(path: Union[str, Path]) -> Optional[float]:
    """RepetitionTime (s) of the JSON sidecar beside a NIfTI, or None."""
    p = Path(path)
    side = p.with_name(stem_of(p.name) + ".json")
    if not side.is_file():
        return None
    try:
        value = json.loads(side.read_text(encoding="utf-8")).get("RepetitionTime")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not float(value) > 0:
        return None
    return float(value)


@dataclass(frozen=True)
class NiftiInfo:
    path: str
    name: str
    shape: Tuple[int, ...]
    voxel: Tuple[float, float, float]
    tr: Optional[float]
    tr_source: Optional[str]  # "sidecar", "pixdim[4]" or None
    affine_source: str
    affine: np.ndarray = field(repr=False, compare=False)

    @property
    def frames(self) -> int:
        return int(self.shape[3]) if len(self.shape) >= 4 else 1

    @property
    def dims_text(self) -> str:
        return " x ".join(str(int(n)) for n in self.shape[:3])

    @property
    def voxel_text(self) -> str:
        return " x ".join(f"{v:.3g}" for v in self.voxel) + " mm"


def read_info(path: Union[str, Path]) -> NiftiInfo:
    """Header-only facts of a NIfTI file (ValueError for a file that is not a readable NIfTI)."""
    import nibabel as nib

    p = Path(path)
    if not is_nifti_name(p.name):
        raise ValueError(f"path: got {p.name!r}, expected a name ending in .nii or .nii.gz")
    if not p.is_file():
        raise ValueError(f"path: got {str(p)!r}, expected an existing file")
    try:
        img = nib.load(str(p))
        hdr = img.header
        shape = tuple(int(n) for n in img.shape)
        aff = world_affine(hdr)
        zooms = tuple(float(z) for z in hdr.get_zooms())
    except Exception as exc:
        raise ValueError(f"path: got {str(p)!r} that is not a readable NIfTI ({exc})") from exc
    voxel = tuple(zooms[:3]) + (1.0,) * max(0, 3 - len(zooms))
    tr = sidecar_tr(p)
    tr_src: Optional[str] = "sidecar" if tr is not None else None
    if tr is None and len(shape) >= 4 and len(zooms) >= 4 and zooms[3] > 0:
        unit = hdr.get_xyzt_units()[1]
        # Headers with no time unit have historically been read as seconds.
        divisor = {"unknown": 1, "sec": 1, "msec": 1000, "usec": 1000000}.get(unit)
        if divisor is not None:
            tr, tr_src = zooms[3] / divisor, "pixdim[4]"
    return NiftiInfo(str(p), p.name, shape, voxel, tr, tr_src, affine_source(hdr), aff)  # type: ignore[arg-type]


def load_volume(
    path: Union[str, Path], *, flatten: bool = False, extra_indices: Optional[Sequence[int]] = None
) -> Tuple[np.ndarray, np.ndarray]:
    """``(data as float, world affine)`` of a NIfTI file (3D or 4D).

    A file of more than 4 dimensions (a scan converted without ``-F`` that has several frame groups) is returned as
    4D: ``flatten`` joins the frame axes (4 on) into one, the first running fastest, which is the order
    ``brkraw convert -F`` writes for data in file order; otherwise the 4th axis is kept and the later axes are fixed at
    ``extra_indices`` (0 where not given). Fewer than 3 dimensions is a ValueError.
    """
    import nibabel as nib

    info = read_info(path)
    img = nib.load(info.path)
    data = np.asarray(img.dataobj, dtype=float)
    if data.ndim < 3:
        raise ValueError(f"data: got {data.ndim}-D, expected 3-D or more")
    if data.ndim > 4:
        if flatten:
            data = data.reshape(data.shape[:3] + (-1,), order="F")
        else:
            extras = list(extra_indices or [])
            cut: list = [slice(None)] * 4
            for i, n in enumerate(data.shape[4:]):
                cut.append(min(max(int(extras[i]) if i < len(extras) else 0, 0), int(n) - 1))
            data = np.asarray(data[tuple(cut)])
    return data, np.array(info.affine, dtype=float)


@dataclass
class TreeNode:
    """A folder (``info`` None, ``children``) or a NIfTI file (``info``)."""

    path: str
    name: str
    info: Optional[NiftiInfo] = None
    error: str = ""
    children: List["TreeNode"] = field(default_factory=list)

    @property
    def is_dir(self) -> bool:
        return self.info is None and not self.error


def scan_folder(root: Union[str, Path]) -> TreeNode:
    """Tree of ``root``: sub-folders that hold NIfTI files (at any depth) and the ``.nii``/``.nii.gz`` files.

    Only headers are read. Hidden entries are skipped; at most 5000 files and 8 levels are listed.
    """
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"path: got {str(base)!r}, expected an existing folder")
    budget = [_MAX_FILES]

    def walk(folder: Path, depth: int) -> TreeNode:
        node = TreeNode(str(folder), folder.name or str(folder))
        try:
            entries = sorted(folder.iterdir(), key=lambda q: (not q.is_dir(), q.name.lower()))
        except OSError:
            return node
        for ent in entries:
            if ent.name.startswith("."):
                continue
            if ent.is_dir():
                if depth < _MAX_DEPTH:
                    sub = walk(ent, depth + 1)
                    if sub.children:
                        node.children.append(sub)
            elif is_nifti_name(ent.name) and budget[0] > 0:
                budget[0] -= 1
                try:
                    node.children.append(TreeNode(str(ent), ent.name, info=read_info(ent)))
                except ValueError as exc:
                    node.children.append(TreeNode(str(ent), ent.name, error=str(exc)))
        return node

    return walk(base, 0)
