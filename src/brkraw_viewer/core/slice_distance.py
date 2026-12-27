"""Distance of the slices of a grid from a point, along the slice axis (numpy only, no Tk).

The mosaic tiles show it when a center point is set. The distance is measured along the slice normal in
mm, with the spacing of the affine (slice gap included). Positive is toward the positive world axis
(R, A, S in ``subject_ras``) the slice axis is closest to, whatever the array order.
"""
from __future__ import annotations

import math
from typing import List, Sequence, Tuple

import nibabel as nib
import numpy as np

_TRUE_TO_MM = 0.005  # a shown value is true to 0.01 mm
_EPS = 1e-6


def slice_distances(affine, n: int, axis: int, world: Sequence[float]) -> Tuple[np.ndarray, bool]:
    """``(distances, outside)`` for the ``n`` slices of array ``axis`` of the grid with ``affine``.

    With the point inside the volume (within half a slice of it) the distance counts from the point's own
    slice, which is exactly 0. Outside, it counts from the point itself (the nearest end slice plus its
    distance to the point) and ``outside`` is True.
    """
    aff = np.asarray(affine, dtype=float)
    column = aff[:3, axis]
    a, b = [aff[:3, d] for d in range(3) if d != axis]
    normal = np.cross(a, b)
    spacing = abs(float(np.dot(normal / np.linalg.norm(normal), column)))
    sign = float(nib.orientations.io_orientation(aff)[axis][1])
    at = float((np.linalg.inv(aff) @ np.append(np.asarray(world, dtype=float), 1.0))[axis])
    outside = at < -0.5 - _EPS or at > n - 0.5 + _EPS
    origin = at if outside else float(min(max(math.floor(at + 0.5), 0), n - 1))
    return sign * spacing * (np.arange(n) - origin), outside


def distance_texts(values: Sequence[float]) -> List[str]:
    """``"+1.0 mm"`` texts with one number of decimals for all: the fewest (at least one) that are true to
    0.01 mm and tell neighbors apart."""
    vals = [float(v) for v in values]
    texts: List[str] = []
    for decimals in range(1, 5):
        texts = []
        for v in vals:
            text = f"{v:+.{decimals}f}"
            if float(text) == 0.0:
                text = text[1:]
            texts.append(f"{text} mm")
        exact = all(abs(round(v, decimals) - v) <= _TRUE_TO_MM + 1e-9 for v in vals)
        if exact and all(x != y for x, y in zip(texts, texts[1:])):
            break
    return texts
