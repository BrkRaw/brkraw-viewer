"""How a position is written: voxel number, scanner mm or mm from a zero point (numpy only, no Tk).

A *frame* matrix maps a voxel index of the shown grid to the coordinates that are written: scanner (or NIfTI
world) coordinates, or world coordinates relative to the zero point. In a tilted scan the planes do not lie
along the frame's axes: a plane is then written by its distance along its normal (``d``).
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import nibabel as nib
import numpy as np

MODES = ("number", "scanner", "zero")
AXIS_NAMES = "xyz"
_ALIGNED = 1.0 - 1e-6  # |cosine| above this: the plane normal is a frame axis


def check_mode(value: object) -> str:
    if value not in MODES:
        raise ValueError(f"position: got {value!r}, expected one of {list(MODES)}")
    return str(value)


def decimals(frame) -> int:
    """One decimal for voxels of 1 mm and more, two for smaller ones."""
    spacing = np.linalg.norm(np.asarray(frame, dtype=float)[:3, :3], axis=0)
    return 1 if float(spacing.min()) >= 1.0 - 1e-6 else 2


def format_mm(value: float, places: int) -> str:
    """``"+1.50"``; zero has no sign."""
    text = f"{float(value):+.{places}f}"
    return text[1:] if float(text) == 0.0 else text


def frame_axes(frame) -> Tuple[int, int, int]:
    """For each array axis the frame axis closest to it (a permutation)."""
    ornt = nib.orientations.io_orientation(np.asarray(frame, dtype=float))
    a, b, c = (int(ornt[k, 0]) for k in range(3))
    return a, b, c


def coords(frame, voxel: Sequence[float]) -> np.ndarray:
    return (np.asarray(frame, dtype=float) @ np.append(np.asarray(voxel, dtype=float), 1.0))[:3]


def voxel_at(frame, shape: Sequence[int], point: Sequence[float]) -> Tuple[int, int, int]:
    """The voxel nearest to frame coordinates ``point``, clamped to ``shape``."""
    at = (np.linalg.inv(np.asarray(frame, dtype=float)) @ np.append(np.asarray(point, dtype=float), 1.0))[:3]
    a, b, c = (int(min(max(np.floor(v + 0.5), 0), n - 1)) for v, n in zip(at, shape))
    return a, b, c


def plane_normal(frame, axis: int) -> Tuple[np.ndarray, Optional[int]]:
    """``(unit normal, frame axis)`` of the planes of array ``axis``; the normal points toward the positive
    frame axis closest to it, and the frame axis is None for a tilted plane."""
    aff = np.asarray(frame, dtype=float)
    a, b = [aff[:3, d] for d in range(3) if d != axis]
    normal = np.cross(a, b)
    normal = normal / np.linalg.norm(normal)
    if normal[frame_axes(aff)[axis]] < 0:
        normal = -normal
    best = int(np.argmax(np.abs(normal)))
    return normal, best if abs(normal[best]) >= _ALIGNED else None


def plane_values(frame, n: int, axis: int) -> List[float]:
    """For every slice of array ``axis``: the coordinate along the plane normal (for a plane along the
    frame's axes, that coordinate)."""
    aff = np.asarray(frame, dtype=float)
    normal, _ = plane_normal(aff, axis)
    return [float(np.dot(normal, aff[:3, 3] + aff[:3, axis] * i)) for i in range(int(n))]


def plane_name(frame, axis: int) -> str:
    """``"x"``, ``"y"`` or ``"z"``; ``"d"`` for a tilted plane."""
    _, along = plane_normal(frame, axis)
    return "d" if along is None else AXIS_NAMES[along]
