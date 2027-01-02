"""Remove narrow strips and disconnected parts from a drawn mask."""

from __future__ import annotations

from itertools import product
from math import hypot, nextafter

import numpy as np

from .brainmask import largest_component
from .fit import _box, _number


def _ball(mask, spacing, radius, combine):
    """Intersect (erosion) or unite (dilation) shifts within a physical ball."""
    result = mask.copy()
    limits = np.minimum(np.floor(radius / spacing), np.array(mask.shape) - 1).astype(int)
    for offset in product(*(range(-n, n + 1) for n in limits)):
        if not any(offset) or hypot(*(offset * spacing)) > radius:
            continue
        # Only compare overlapping slices. Outside the array there is no
        # background to erode against, and no foreground to grow from.
        source = tuple(slice(max(0, step), size + min(0, step))
                       for size, step in zip(mask.shape, offset))
        target = tuple(slice(max(0, -step), size - max(0, step))
                       for size, step in zip(mask.shape, offset))
        combine(result[target], mask[source], out=result[target])
    return result


def _restore_corners(opened, mask):
    """Restore one layer supported by two faces, without following a thin spur."""
    neighbors = np.zeros(opened.shape, dtype=np.uint8)
    for axis in range(3):
        counts = np.moveaxis(neighbors, axis, 0)
        values = np.moveaxis(opened, axis, 0)
        counts[1:] += values[:-1]
        counts[:-1] += values[1:]
    return mask & (opened | (neighbors >= 2))


def trim_mask(mask, voxel_size, *, width) -> np.ndarray:
    """Keep the largest core and restore its rim inside the original 3D mask.

    Width and the three voxel sizes in array axis order are in mm. A ball of
    radius width / 2 removes thin connections. If it cannot reach another
    voxel, only disconnected parts are removed. The input is never modified.
    """
    mask = np.asarray(mask)
    if mask.ndim != 3 or mask.dtype != bool:
        raise ValueError("Use a three-dimensional boolean mask.")
    spacing = np.asarray(voxel_size)
    if (spacing.shape != (3,) or spacing.dtype.kind not in "iuf"
            or not np.isfinite(spacing).all() or (spacing <= 0).any()):
        raise ValueError("Voxel size must have three positive finite lengths in mm.")
    spacing = spacing.astype(float)
    width = _number(width, "Width")
    if width <= 0:
        raise ValueError("Width must be positive.")
    if not mask.any():
        raise ValueError("The mask is empty.")

    # One background voxel on each internal box face is enough to mark
    # the edge, even for a larger ball. Stop at the actual array faces.
    box = _box(mask, (1, 1, 1))
    drawing = np.ascontiguousarray(mask[box])
    # Include offsets on the ball despite rounding, e.g. 3 * 0.1 vs 0.3 mm.
    radius = nextafter(width / 2, np.inf)
    core = drawing
    if radius >= spacing.min():
        core = _ball(drawing, spacing, radius, np.logical_and)
        if not core.any():
            raise ValueError("The whole mask is too narrow. Try a smaller width.")

    trimmed = largest_component(core)
    if radius >= spacing.min():
        opened = _ball(trimmed, spacing, radius, np.logical_or)
        trimmed = _restore_corners(opened, drawing)

    result = np.zeros(mask.shape, dtype=bool)
    result[box] = trimmed
    return result
