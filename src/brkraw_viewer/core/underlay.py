"""Underlay display geometry: numpy only, no Tk.

An underlay is an image of another scan shown below the functional scan, for display only. Each image
keeps its own grid: the *render grid* R is the underlay's display grid cut finer (an integer factor per
axis) so that one functional voxel covers several render pixels when it is coarser than the underlay.
Both images are read at the voxel containing each render pixel (nearest, on that image's own grid).

Index conventions follow ``core/resample``: ``A`` maps voxel index -> world mm, display arrays are in
RAS-permuted order, and a slice of axis ``a`` keeps the other two axes in ascending order.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

import numpy as np

from .resample import SNAP_TOL, Grid, display_to_layer_matrix, map_indices, sample_nearest
from .roi import roi_mask

#: Longest side of a render grid in pixels (the subdivision is lowered to stay within it).
MAX_RENDER_DIM = 1024
_EPS = 1e-9


def subdivision(under: Grid, shown: Grid, max_dim: Optional[int] = MAX_RENDER_DIM) -> Tuple[int, int, int]:
    """Integer factor ``n_k`` per underlay axis: pixels per underlay voxel so that a render pixel is no
    larger than a voxel of the shown scan (1 when the underlay voxel is not larger than the scan's). With
    ``max_dim`` it is lowered, never below 1, to keep a side within that many pixels."""
    m = display_to_layer_matrix(under.affine, shown.affine)  # underlay index -> shown index
    out = []
    for k in range(3):
        per_voxel = float(np.linalg.norm(m[:3, k]))  # shown voxels spanned by one underlay voxel
        n = 1 if per_voxel <= 1.0 + 1e-6 else int(math.ceil(per_voxel - 1e-6))
        if max_dim is not None:
            n = min(n, max(1, int(max_dim) // int(under.shape[k])))
        out.append(max(1, n))
    return out[0], out[1], out[2]


def render_grid(under: Grid, shown: Grid, max_dim: int = MAX_RENDER_DIM) -> Tuple[Grid, Tuple[int, int, int]]:
    """``(R, n)``: the underlay grid with every voxel cut into ``n[k]`` pixels along axis ``k``.

    Pixel ``j`` of voxel ``i`` is render index ``i * n + j``; its center is the underlay index
    ``i + (j + 0.5) / n - 0.5``, so voxel borders coincide with pixel borders."""
    n = subdivision(under, shown, max_dim)
    return _cut(under, n), n


def _cut(under: Grid, n: Sequence[int]) -> Grid:
    """``under`` with every voxel cut into ``n[k]`` pixels along axis ``k``."""
    a = np.array(under.affine, dtype=np.float64)
    lin = a[:3, :3] / np.asarray(n, dtype=np.float64)[None, :]
    origin = a[:3, 3] - (a[:3, :3] * (0.5 - 0.5 / np.asarray(n, dtype=np.float64))[None, :]).sum(axis=1)
    r = np.eye(4)
    r[:3, :3] = lin
    r[:3, 3] = origin
    shape = tuple(int(under.shape[k]) * n[k] for k in range(3))
    return Grid(shape, r, under.space)


#: Longest side in pixels of a mosaic tile over an underlay whose whole plane is made: a movie or mosaic picture
#: file, a tile with border lines or an outline. Without a limit such planes would cost memory and time (the slice
#: views have :data:`MAX_RENDER_DIM`). So for a scan of more than 1024 pixels per side over a finer underlay, a
#: movie and a bordered tile show the underlay along that side at the scan's resolution (the slices and the scan's
#: values are unchanged). A scan with more voxels than the limit keeps its own. A tile of which only the pixels on
#: the screen are made has no limit.
MAX_TILE_DIM = 2048


def tile_grid(shown: Grid, under: Grid, axis: int,
              max_dim: Optional[int] = None) -> Tuple[Grid, Tuple[int, int, int]]:
    """``(T, n)``: the grid of the mosaic tiles along ``axis``. It has the slices of the shown scan; within
    the slice every scan voxel is cut into ``n[k]`` pixels, none larger than a voxel of the underlay unless
    ``max_dim`` (:data:`MAX_TILE_DIM` for a whole plane) allows fewer."""
    cut = list(subdivision(shown, under, max_dim))
    cut[axis] = 1
    n = (cut[0], cut[1], cut[2])
    return _cut(shown, n), n


def nearest_underlay_slice(tile: Grid, under: Grid, axis: int, index: int) -> Tuple[int, int]:
    """``(underlay axis, slice)`` of a tile: along the underlay axis closest to the slice axis of the scan,
    the slice whose center lies nearest to the center of scan slice ``index`` (halfway: the higher one).
    It is outside ``0 .. n - 1`` where the underlay has no slice there."""
    m = _index_map(tile.affine, under.affine)
    along = int(np.argmax(np.abs(m[:3, axis]) * np.linalg.norm(under.affine[:3, :3], axis=0)))
    middle = [(n - 1) / 2.0 for n in tile.shape]
    middle[axis] = float(index)
    return along, int(np.floor(map_indices(m, np.asarray(middle))[along] + 0.5))


def tile_underlay(data: np.ndarray, tile: Grid, under: Grid, axis: int, index: int,
                  pick: Tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    """The underlay behind scan slice ``index`` at the picked tile pixels, laid out as ``data.take(i, axis)``:
    the one slice of :func:`nearest_underlay_slice`, read at the underlay voxel each pixel center lies in;
    NaN where the underlay has nothing."""
    vol = np.asarray(data)
    along, at = nearest_underlay_slice(tile, under, axis, index)
    shape = (len(pick[0]), len(pick[1]))
    if not 0 <= at < vol.shape[along]:
        return np.full(shape, np.nan)
    m = _index_map(tile.affine, under.affine)
    m[along, :3], m[along, 3] = 0.0, float(at)
    grid = np.empty(shape + (3,), dtype=np.float64)
    a, b = _others(axis)
    grid[..., a] = np.asarray(pick[0])[:, None]
    grid[..., b] = np.asarray(pick[1])[None, :]
    grid[..., axis] = float(index)
    return sample_nearest(vol, map_indices(m, grid), np.nan)


def underlay_plane(data: np.ndarray, n: Sequence[int], axis: int, index: int) -> np.ndarray:
    """The render slice ``index`` of ``axis`` of a 3D underlay: the underlay voxel slice, each voxel
    repeated ``n`` times along the two slice axes. Laid out as ``data.take(i, axis)``."""
    vol = np.asarray(data)
    u = min(max(int(index) // int(n[axis]), 0), vol.shape[axis] - 1)
    plane = vol[(slice(None),) * axis + (u,)]  # a view: np.take copies a whole non-C-contiguous volume first
    others = [d for d in range(3) if d != axis]
    plane = np.repeat(plane, int(n[others[0]]), axis=0)
    return np.repeat(plane, int(n[others[1]]), axis=1)


#: per plane: the slice axis, the (row, column) axes of a 2D array of that plane of the shown grid, and
#: whether the sampled render slice is transposed for display
OVERLAY_PLANES = {"xy": (2, (1, 0), True), "xz": (1, (2, 0), True), "zy": (0, (1, 2), False)}


def overlay_coords(render: Grid, shown: Grid, plane: str, index: int) -> list:
    """Shown-grid index of every pixel of render slice ``index`` of ``plane``: one array per shown axis,
    laid out as the view draws it.

    The arrays broadcast to the plane's shape: where a shown axis does not change along a render axis
    (aligned grids) that dimension has length 1, so the work is done once per row or column."""
    axis, _, transpose = OVERLAY_PLANES[plane]
    m = _index_map(render.affine, shown.affine)
    a, b = _others(axis)
    u = np.arange(render.shape[a], dtype=np.float64)[:, None]
    v = np.arange(render.shape[b], dtype=np.float64)[None, :]
    out = []
    for c in range(3):
        coord = np.full((1, 1), m[c, axis] * float(index) + m[c, 3])
        for k, steps in ((a, u), (b, v)):
            if abs(m[c, k]) * render.shape[k] >= SNAP_TOL:  # else rounding noise of an aligned grid
                coord = coord + m[c, k] * steps
        half = np.round(coord * 2.0) / 2.0
        coord = np.where(np.abs(coord - half) < SNAP_TOL, half, coord)  # as resample.map_indices
        out.append(coord.T if transpose else coord)
    return out


def sample_overlay(
    array: np.ndarray, coords: list, plane: str, slice_index: int, shown_shape: Sequence[int], linear: bool
) -> Tuple[np.ndarray, np.ndarray]:
    """``(values, inside)``: ``array`` (a 2D plane of the shown grid, optionally with channels) read at
    ``coords`` (:func:`overlay_coords`). ``inside`` is True where the pixel lies in a voxel of slice
    ``slice_index`` of the shown scan; elsewhere the values are meaningless and must stay transparent.
    ``linear`` (finite arrays only) is bilinear within the slice, else nearest."""
    axis, (ra, ca), _ = OVERLAY_PLANES[plane]
    arr = np.asarray(array)
    rows, cols = arr.shape[:2]
    r, c = coords[ra], coords[ca]
    ri = np.floor(r + 0.5).astype(np.intp)
    ci = np.floor(c + 0.5).astype(np.intp)
    inside = (ri >= 0) & (ri < rows) & (ci >= 0) & (ci < cols)
    inside = inside & (np.floor(coords[axis] + 0.5) == int(slice_index))
    inside &= 0 <= int(slice_index) < int(shown_shape[axis])
    shape = inside.shape
    # one contiguous (rows * cols) array per channel, read by flat index: several times faster than
    # indexing the (rows, cols, channels) array with two index planes
    channels = np.moveaxis(arr.reshape(rows, cols, -1), 2, 0).reshape(-1, rows * cols)
    if not linear:
        flat = np.clip(ri, 0, rows - 1) * cols + np.clip(ci, 0, cols - 1)
        flat = np.broadcast_to(flat, shape).ravel()
        out = np.empty((flat.size, channels.shape[0]), dtype=arr.dtype)
        for k, channel in enumerate(channels):
            out[:, k] = channel.take(flat)
        return out.reshape(shape + arr.shape[2:]), inside
    r = np.clip(r, 0, rows - 1)
    c = np.clip(c, 0, cols - 1)
    r0 = np.minimum(r.astype(np.intp), max(rows - 2, 0))  # not negative: the cast rounds down
    c0 = np.minimum(c.astype(np.intp), max(cols - 2, 0))
    tr = np.broadcast_to((r - r0).astype(np.float32), shape).ravel()
    tc = np.broadcast_to((c - c0).astype(np.float32), shape).ravel()
    i00 = np.broadcast_to(r0 * cols + c0, shape).ravel()
    i01 = i00 + (1 if cols > 1 else 0)
    i10 = i00 + (cols if rows > 1 else 0)
    i11 = i10 + (1 if cols > 1 else 0)
    sr, sc = 1 - tr, 1 - tc
    out = np.empty((i00.size, channels.shape[0]), dtype=np.float32)
    for k, channel in enumerate(channels):
        top = channel.take(i00) * sc
        top += channel.take(i01) * tc
        top *= sr
        bottom = channel.take(i10) * sc
        bottom += channel.take(i11) * tc
        bottom *= tr
        top += bottom
        out[:, k] = top
    return out.reshape(shape + arr.shape[2:]), inside


def _index_map(src_affine: np.ndarray, dst_affine: np.ndarray) -> np.ndarray:
    return display_to_layer_matrix(src_affine, dst_affine)


def shown_index_of(
    render_affine: np.ndarray, render_index: Sequence[float], shown_affine: np.ndarray, shown_shape: Sequence[int]
) -> Tuple[int, int, int]:
    """The voxel of the shown scan containing render pixel ``render_index`` (clamped to the volume)."""
    m = _index_map(render_affine, shown_affine)
    s = m[:3, :3] @ np.asarray(render_index, dtype=np.float64) + m[:3, 3]
    idx = np.floor(s + 0.5 + _EPS).astype(np.int64)
    idx = np.minimum(np.maximum(idx, 0), np.asarray(shown_shape, dtype=np.int64) - 1)
    return int(idx[0]), int(idx[1]), int(idx[2])


def view_index_of(
    shown_affine: np.ndarray, shown_index: Sequence[float], render_affine: np.ndarray, render_shape: Sequence[int]
) -> Tuple[int, int, int]:
    """The render pixel containing the center of shown voxel ``shown_index`` (clamped to the grid)."""
    m = _index_map(shown_affine, render_affine)
    r = m[:3, :3] @ np.asarray(shown_index, dtype=np.float64) + m[:3, 3]
    idx = np.floor(r + 0.5 + _EPS).astype(np.int64)
    idx = np.minimum(np.maximum(idx, 0), np.asarray(render_shape, dtype=np.int64) - 1)
    return int(idx[0]), int(idx[1]), int(idx[2])


def _extent(grid: Grid) -> Tuple[np.ndarray, np.ndarray]:
    shape = np.asarray(grid.shape, dtype=np.float64)
    corners = np.array(
        [[x, y, z] for x in (-0.5, shape[0] - 0.5) for y in (-0.5, shape[1] - 0.5) for z in (-0.5, shape[2] - 0.5)]
    )
    world = corners @ grid.affine[:3, :3].T + grid.affine[:3, 3]
    return world.min(axis=0), world.max(axis=0)


def overlaps(a: Grid, b: Grid) -> bool:
    """True when the world bounding boxes of two grids intersect."""
    alo, ahi = _extent(a)
    blo, bhi = _extent(b)
    return bool(np.all(alo <= bhi) and np.all(blo <= ahi))


def axis_map(matrix: np.ndarray, tol: float = 1e-3) -> Optional[Tuple[int, int, int]]:
    """``perm[k]``: the destination axis of source axis ``k`` when ``matrix`` (index -> index) only
    permutes, flips and scales axes (within ``tol`` of that); None for an oblique mapping."""
    lin = np.abs(np.asarray(matrix, dtype=np.float64)[:3, :3])
    perm = []
    for k in range(3):
        col = lin[:, k]
        top = int(np.argmax(col))
        if col[top] <= 0 or np.any(np.delete(col, top) > tol * col[top]):
            return None
        perm.append(top)
    if sorted(perm) != [0, 1, 2]:
        return None
    return perm[0], perm[1], perm[2]


def _others(axis: int) -> list:
    return [d for d in range(3) if d != axis]


def map_roi_geometry(
    shape: str, geometry: Sequence[float], axis: int, index: float, matrix: np.ndarray
) -> Tuple[Tuple[float, ...], int, int]:
    """A ROI of one slice expressed on another grid (``matrix``: source index -> destination index).

    Returns ``(geometry, axis, index)`` in the destination's slice layout. A rectangle keeps the
    pixels whose centers fall inside it; ValueError when the grids are not axis-aligned."""
    m = np.asarray(matrix, dtype=np.float64)
    perm = axis_map(m)
    if perm is None:
        raise ValueError("the underlay and the scan are not aligned along their axes (oblique); ROIs need aligned axes")
    g = [float(v) for v in geometry]
    if shape not in ("rect", "ellipse") or len(g) != 4:
        raise ValueError(f"ROI shape {shape!r} with geometry {geometry!r} is not valid")
    src_axes = _others(int(axis))
    scale = {k: float(m[perm[k], k]) for k in range(3)}
    offset = {k: float(m[perm[k], 3]) for k in range(3)}
    dst_axis = perm[int(axis)]
    dst_index = int(math.floor(scale[int(axis)] * float(index) + offset[int(axis)] + 0.5 + _EPS))
    dst_axes = _others(dst_axis)
    per_axis: dict = {}  # destination axis -> (center or lo, radius or hi)
    if shape == "rect":
        bounds = {src_axes[0]: (min(g[0], g[1]), max(g[0], g[1])), src_axes[1]: (min(g[2], g[3]), max(g[2], g[3]))}
        for k, (lo, hi) in bounds.items():
            e0 = scale[k] * (lo - 0.5) + offset[k]
            e1 = scale[k] * (hi + 0.5) + offset[k]
            elo, ehi = min(e0, e1), max(e0, e1)
            first = int(math.ceil(elo + 0.5 - _EPS))
            last = int(math.floor(ehi - 0.5 + _EPS))
            if last < first:
                first = last = int(math.floor(0.5 * (elo + ehi) + 0.5))
            per_axis[perm[k]] = (float(first), float(last))
        out = (per_axis[dst_axes[0]][0], per_axis[dst_axes[0]][1], per_axis[dst_axes[1]][0], per_axis[dst_axes[1]][1])
    else:
        centers = {src_axes[0]: g[0], src_axes[1]: g[1]}
        radii = {src_axes[0]: g[2], src_axes[1]: g[3]}
        for k in centers:
            per_axis[perm[k]] = (scale[k] * centers[k] + offset[k], abs(scale[k]) * radii[k])
        out = (per_axis[dst_axes[0]][0], per_axis[dst_axes[1]][0], per_axis[dst_axes[0]][1], per_axis[dst_axes[1]][1])
    return out, dst_axis, dst_index


def roi_mask_from_view(
    shape: str,
    geometry: Sequence[float],
    axis: int,
    index: int,
    render_affine: np.ndarray,
    shown_affine: np.ndarray,
    shown_shape: Sequence[int],
    render_shape: Sequence[int],
) -> Tuple[np.ndarray, Tuple[float, ...], int, int]:
    """A ROI drawn on render slice ``index`` of ``axis`` as a mask of the shown scan's voxels.

    The mask covers the voxels of the shown scan's slice whose centers fall inside the ROI. Returns
    ``(mask, geometry on the shown grid, shown axis, shown slice index)``; ValueError for a bad ROI,
    oblique axes, or when the render slice does not meet the shown volume."""
    # validates shape and geometry; the render slice itself may be too large to be made
    roi_mask(shape, tuple(min(int(n), 1) for k, n in enumerate(render_shape) if k != int(axis)), geometry)
    m_rs = _index_map(render_affine, shown_affine)  # render index -> shown index
    geom_s, axis_s, index_s = map_roi_geometry(shape, geometry, axis, index, m_rs)
    n_axis = int(shown_shape[axis_s])
    if not 0 <= index_s < n_axis:
        raise ValueError("the underlay slice is outside the scan; nothing to measure there")
    m_sr = _index_map(shown_affine, render_affine)  # shown index -> render index
    b0, b1 = _others(axis_s)
    ii, jj = np.meshgrid(np.arange(int(shown_shape[b0])), np.arange(int(shown_shape[b1])), indexing="ij")
    s = np.zeros(ii.shape + (3,), dtype=np.float64)
    s[..., b0], s[..., b1], s[..., axis_s] = ii, jj, float(index_s)
    r = s @ m_sr[:3, :3].T + m_sr[:3, 3]
    a0, a1 = _others(int(axis))
    u, v = r[..., a0], r[..., a1]
    g = [float(x) for x in geometry]
    if shape == "rect":
        ulo, uhi, vlo, vhi = min(g[0], g[1]), max(g[0], g[1]), min(g[2], g[3]), max(g[2], g[3])
        mask = (u >= ulo - 0.5 - _EPS) & (u <= uhi + 0.5 + _EPS) & (v >= vlo - 0.5 - _EPS) & (v <= vhi + 0.5 + _EPS)
    else:
        mask = ((u - g[0]) / g[2]) ** 2 + ((v - g[1]) / g[3]) ** 2 <= 1.0 + _EPS
    return mask, geom_s, axis_s, index_s
