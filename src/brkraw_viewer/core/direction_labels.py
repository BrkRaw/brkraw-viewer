"""Direction labels of the slice views: which world direction lies at each edge of a drawn plane.

The direction comes from the affine of the grid that is drawn (never from a fixed table): for every
array axis the closest world axis and its sign (``nibabel.aff2axcodes`` logic, via ``io_orientation``).
Screen convention of a slice view: columns run left (index 0) to right; rows are drawn flipped, so the
top edge is the HIGH row index.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

# (negative, positive) label of the world x, y and z axis, per space.
_RAS = (("L", "R"), ("P", "A"), ("I", "S"))
_XYZ = (("x-", "x+"), ("y-", "y+"), ("z-", "z+"))

# plane -> (array axis of the columns, array axis of the rows)
PLANE_AXES: Dict[str, Tuple[int, int]] = {"xy": (0, 1), "xz": (0, 2), "zy": (2, 1)}


def space_names(space: str) -> Sequence[Tuple[str, str]]:
    return _RAS if str(space) == "subject_ras" else _XYZ


def axis_direction_labels(affine, space: str) -> Optional[List[Tuple[str, str]]]:
    """``[(low, high)] * 3``: the label at the low and the high index end of array axes 0, 1 and 2.

    ``None`` when the affine is missing or unusable.
    """
    if affine is None:
        return None
    try:
        import nibabel as nib

        aff = np.asarray(affine, dtype=float)
        if aff.shape != (4, 4) or not np.all(np.isfinite(aff)):
            return None
        ornt = nib.orientations.io_orientation(aff)
    except Exception:
        return None
    names = space_names(space)
    out: List[Tuple[str, str]] = []
    for world_axis, sign in ornt[:3]:
        if not np.isfinite(world_axis):
            return None
        neg, pos = names[int(world_axis)]
        out.append((neg, pos) if sign > 0 else (pos, neg))
    return out


def plane_direction_labels(affine, space: str) -> Optional[Dict[str, Dict[str, str]]]:
    """Per plane ('xy', 'xz', 'zy') the labels of its ``left``, ``right``, ``top`` and ``bottom`` edge."""
    axes = axis_direction_labels(affine, space)
    if axes is None:
        return None
    out: Dict[str, Dict[str, str]] = {}
    for plane, (col_axis, row_axis) in PLANE_AXES.items():
        out[plane] = {
            "left": axes[col_axis][0],
            "right": axes[col_axis][1],
            "top": axes[row_axis][1],
            "bottom": axes[row_axis][0],
        }
    return out
