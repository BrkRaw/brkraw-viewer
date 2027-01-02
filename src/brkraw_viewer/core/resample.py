"""Grids and on-demand slice resampling.

A layer's grid is ``(shape[:3], A)``: ``A`` maps voxel index -> world mm in one named
space, integer indices are voxel centers. The display grid ``D = (S_D, A_D)`` is the base
layer after ``reorient_to_ras`` (axis permutation and flips only). A pixel of a display
slice with display index ``d`` reads the layer at ``l = M d`` with
``M = inv(A_L) @ A_D``. Only the displayed slice is sampled; nothing resampled is kept.

numpy only; no Tk.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence, Tuple

import numpy as np

#: Components of ``M d`` within this distance of a multiple of 0.5 are snapped to it, and
#: matrix entries within it of an integer count as integers for the fast path.
SNAP_TOL = 1e-6

INTERPOLATIONS = ("linear", "nearest")


class SpaceMismatchError(ValueError):
    """A layer is in another coordinate space than the base (no silent conversion)."""


@dataclass(frozen=True)
class Grid:
    """Voxel grid of a layer: 3D shape, 4x4 index->world affine and the space name."""

    shape: Tuple[int, int, int]
    affine: np.ndarray = field(repr=False)
    space: str = "scanner"

    def __post_init__(self) -> None:
        shape = tuple(int(n) for n in self.shape)
        if len(shape) != 3 or min(shape) < 1:
            raise ValueError(f"grid shape must be three positive ints, got {self.shape!r}")
        aff = np.array(self.affine, dtype=np.float64)
        if aff.shape != (4, 4):
            raise ValueError(f"grid affine must be 4x4, got {aff.shape}")
        if not np.all(np.isfinite(aff)):
            raise ValueError("grid affine must be finite")
        if abs(np.linalg.det(aff[:3, :3])) < 1e-12:
            raise ValueError("grid affine is singular")
        aff.setflags(write=False)
        object.__setattr__(self, "shape", shape)
        object.__setattr__(self, "affine", aff)
        object.__setattr__(self, "space", str(self.space))

    @property
    def voxel_volume_mm3(self) -> float:
        return float(abs(np.linalg.det(self.affine[:3, :3])))


def display_to_layer_matrix(display_affine: np.ndarray, layer_affine: np.ndarray) -> np.ndarray:
    """``M = inv(A_L) @ A_D``: display index -> layer index."""
    return np.linalg.inv(np.asarray(layer_affine, dtype=np.float64)) @ np.asarray(
        display_affine, dtype=np.float64
    )


def grid_matrix(display: Grid, layer: Grid) -> np.ndarray:
    """``M`` for a layer on the display grid; refuses a layer in another space."""
    if display.space != layer.space:
        raise SpaceMismatchError(
            f"layer is in space {layer.space!r} but the display is in {display.space!r}; "
            "convert it explicitly first"
        )
    return display_to_layer_matrix(display.affine, layer.affine)


def slice_index_grid(display_shape: Sequence[int], axis: int, index: int) -> np.ndarray:
    """Display indices of one slice, shape ``(a, b, 3)`` float64.

    The two remaining axes keep their order, so the result lines up with
    ``np.take(display_volume, index, axis=axis)``.
    """
    if axis not in (0, 1, 2):
        raise ValueError(f"axis must be 0, 1 or 2, got {axis!r}")
    others = [d for d in range(3) if d != axis]
    a, b = (int(display_shape[d]) for d in others)
    g = np.empty((a, b, 3), dtype=np.float64)
    u, v = np.meshgrid(np.arange(a), np.arange(b), indexing="ij")
    g[..., others[0]] = u
    g[..., others[1]] = v
    g[..., axis] = float(index)
    return g


def _picked_grid(axis: int, index: int, pick: Tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    """:func:`slice_index_grid` at the picked positions only."""
    if axis not in (0, 1, 2):
        raise ValueError(f"axis must be 0, 1 or 2, got {axis!r}")
    a, b = (d for d in range(3) if d != axis)
    g = np.empty((len(pick[0]), len(pick[1]), 3), dtype=np.float64)
    g[..., a] = np.asarray(pick[0])[:, None]
    g[..., b] = np.asarray(pick[1])[None, :]
    g[..., axis] = float(index)
    return g


def map_indices(matrix: np.ndarray, ijk: np.ndarray) -> np.ndarray:
    """Apply ``M`` to ``(..., 3)`` indices; snap components within SNAP_TOL of k/2 to k/2."""
    m = np.asarray(matrix, dtype=np.float64)
    out = np.asarray(ijk, dtype=np.float64) @ m[:3, :3].T + m[:3, 3]
    half = np.round(out * 2.0) / 2.0
    return np.where(np.abs(out - half) < SNAP_TOL, half, out)


def signed_permutation(matrix: np.ndarray) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """``(R, t)`` with integer ``R`` (signed permutation) and integer ``t`` when ``M`` is one
    within SNAP_TOL (the same-grid fast path), else None."""
    m = np.asarray(matrix, dtype=np.float64)
    lin = m[:3, :3]
    r = np.round(lin)
    if np.any(np.abs(lin - r) >= SNAP_TOL) or not np.all(np.isin(r, (-1.0, 0.0, 1.0))):
        return None
    if not (np.all(np.abs(r).sum(axis=0) == 1) and np.all(np.abs(r).sum(axis=1) == 1)):
        return None
    t = np.round(m[:3, 3])
    if np.any(np.abs(m[:3, 3] - t) >= SNAP_TOL):
        return None
    return r.astype(np.int64), t.astype(np.int64)


def _fill_dtype(volume: np.ndarray, fill: object) -> np.dtype:
    f = np.asarray(fill)
    if f.dtype.kind == "f" and np.isnan(f) and volume.dtype.kind not in "fc":
        return np.dtype(np.float64)
    return volume.dtype


def sample_nearest(volume: np.ndarray, coords: np.ndarray, fill: object = 0) -> np.ndarray:
    """Nearest-neighbor sampling: ``idx = floor(l + 0.5)`` (round half up), valid when
    ``0 <= idx <= n - 1`` on every axis, else ``fill``. Keeps the volume dtype unless the
    fill is NaN and the volume is integer (then float64)."""
    vol = np.asarray(volume)
    n = np.asarray(vol.shape[:3])
    idx = np.floor(np.asarray(coords, dtype=np.float64) + 0.5).astype(np.int64)
    valid = np.all((idx >= 0) & (idx <= n - 1), axis=-1)
    safe = np.where(valid[..., None], idx, 0)
    dtype = _fill_dtype(vol, fill)
    out = vol[safe[..., 0], safe[..., 1], safe[..., 2]].astype(dtype, copy=False)
    return np.where(valid, out, np.asarray(fill).astype(dtype))


def sample_linear(volume: np.ndarray, coords: np.ndarray, fill: float = np.nan) -> np.ndarray:
    """Trilinear sampling (float64). Valid on the half-open box ``-0.5 <= l < n - 0.5`` (the
    nearest footprint), coordinates clamped to ``[0, n - 1]``; a corner with weight 0 never
    contributes, so a NaN next to an exactly hit voxel does not spread; outside -> ``fill``."""
    vol = np.asarray(volume)
    c = np.asarray(coords, dtype=np.float64)
    n = np.asarray(vol.shape[:3])
    valid = np.all((c >= -0.5) & (c < n - 0.5), axis=-1)
    c = np.clip(c, 0, n - 1)
    i0 = np.minimum(np.floor(c), np.maximum(n - 2, 0)).astype(np.int64)
    t = np.where(n == 1, 0.0, c - i0)
    i1 = np.where(n == 1, i0, i0 + 1)
    acc = np.zeros(c.shape[:-1], dtype=np.float64)
    for k0 in (0, 1):
        for k1 in (0, 1):
            for k2 in (0, 1):
                w = np.ones(c.shape[:-1], dtype=np.float64)
                ix = []
                for d, k in enumerate((k0, k1, k2)):
                    w = w * (t[..., d] if k else 1.0 - t[..., d])
                    ix.append(i1[..., d] if k else i0[..., d])
                val = vol[ix[0], ix[1], ix[2]].astype(np.float64)
                acc = acc + np.where(w != 0, w * val, 0.0)
    return np.where(valid, acc, fill)


def _fast_slice(volume: np.ndarray, rt: Tuple[np.ndarray, np.ndarray],
                display_shape: Sequence[int], axis: int, index: int,
                fill: object, dtype: np.dtype) -> np.ndarray:
    """One display slice for a signed permutation: each layer axis follows one display axis,
    so the voxels inside the layer are a view of the volume, copied into a filled plane."""
    if axis not in (0, 1, 2):
        raise ValueError(f"axis must be 0, 1 or 2, got {axis!r}")
    r, t = rt
    others = [d for d in range(3) if d != axis]
    a, b = (int(display_shape[d]) for d in others)
    along = {others[0]: np.arange(a), others[1]: np.arange(b),
             axis: np.array([int(float(index))])}
    out = np.full((a, b), np.asarray(fill).astype(dtype), dtype=dtype.newbyteorder("="))
    key: list = [None, None, None]  # per layer axis: an integer or a slice of the volume
    region = {}  # per display axis of the plane: the positions inside the layer
    order = []  # display axes of the plane, in the order of the layer axes
    for i in range(3):
        j = int(np.flatnonzero(r[i])[0])
        step = int(r[i, j])
        idx = step * along[j] + int(t[i])
        valid = (idx >= 0) & (idx < volume.shape[i])
        hit = np.flatnonzero(valid)  # one run: idx changes by 1 from position to position
        if hit.size == 0:
            return out
        first, last = int(hit[0]), int(hit[-1])
        if j == axis:
            key[i] = int(idx[first])
            continue
        stop = int(idx[last]) + step
        key[i] = slice(int(idx[first]), stop if stop >= 0 else None, step)
        region[j] = slice(first, last + 1)
        order.append(j)
    plane = volume[tuple(key)]
    p = plane if order == others else plane.T
    if abs(p.strides[0]) < abs(p.strides[1]):
        # out is written row by row; a source that lies the other way is slow to read so.
        p = p.copy(order="K")
    out[region[others[0]], region[others[1]]] = p
    return out


def _picked_slice(volume: np.ndarray, rt: Tuple[np.ndarray, np.ndarray], axis: int, index: int,
                  pick: Tuple[np.ndarray, np.ndarray], fill: object, dtype: np.dtype) -> np.ndarray:
    """:func:`_fast_slice` at the picked positions only."""
    if axis not in (0, 1, 2):
        raise ValueError(f"axis must be 0, 1 or 2, got {axis!r}")
    r, t = rt
    a, b = (d for d in range(3) if d != axis)
    along = {a: np.asarray(pick[0])[:, None], b: np.asarray(pick[1])[None, :], axis: np.array([[int(float(index))]])}
    key, valid = [], np.ones((len(pick[0]), len(pick[1])), dtype=bool)
    for i in range(3):
        j = int(np.flatnonzero(r[i])[0])
        idx = int(r[i, j]) * along[j] + int(t[i])
        ok = (idx >= 0) & (idx < volume.shape[i])
        valid &= ok
        key.append(np.where(ok, idx, 0))
    out = volume[tuple(key)].astype(dtype.newbyteorder("="), copy=False)
    return np.where(valid, out, np.asarray(fill).astype(out.dtype))


def sample_slice(
    volume: np.ndarray,
    matrix: np.ndarray,
    display_shape: Sequence[int],
    axis: int,
    index: int,
    *,
    interpolation: str = "linear",
    fill: Optional[object] = None,
    fast: bool = True,
    pick: Optional[Tuple[np.ndarray, np.ndarray]] = None,
) -> np.ndarray:
    """One display slice of a 3D layer volume.

    ``pick``: index arrays along the two remaining axes (ascending); only the pixels where they cross are
    read. The result equals the whole slice taken at them.

    ``interpolation``: ``"linear"`` (images, float64, default fill NaN) or ``"nearest"``
    (labels, default fill 0, dtype kept). When ``M`` is a signed permutation with integer
    offset (same grid up to flips/permutation) the values are indexed directly; the result
    equals the general path, including the fill outside the layer.
    """
    vol = np.asarray(volume)
    if vol.ndim != 3:
        raise ValueError(f"sample_slice takes one 3D frame, got ndim={vol.ndim}")
    if interpolation not in INTERPOLATIONS:
        raise ValueError(f"interpolation must be one of {INTERPOLATIONS}, got {interpolation!r}")
    if fill is None:
        fill = np.nan if interpolation == "linear" else 0
    rt = signed_permutation(matrix) if fast else None
    if rt is not None:
        if interpolation == "linear":
            dtype = np.dtype(np.float64)
        else:
            dtype = _fill_dtype(vol, fill)
        if pick is not None:
            return _picked_slice(vol, rt, axis, index, pick, fill, dtype)
        return _fast_slice(vol, rt, display_shape, axis, index, fill, dtype)
    grid = slice_index_grid(display_shape, axis, index) if pick is None else _picked_grid(axis, index, pick)
    coords = map_indices(matrix, grid)
    if interpolation == "nearest":
        return sample_nearest(vol, coords, fill)
    return sample_linear(vol, coords, fill=float(fill))
