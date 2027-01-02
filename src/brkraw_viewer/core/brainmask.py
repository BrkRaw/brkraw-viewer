"""Rough brain mask for the 3D view: Otsu threshold, largest connected component, holes filled (numpy only)."""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np


def otsu_threshold(values: np.ndarray, bins: int = 256) -> Optional[float]:
    """Otsu's threshold of the finite ``values``; None when they do not span two levels."""
    v = np.asarray(values, dtype=np.float64).reshape(-1)
    v = v[np.isfinite(v)]
    if v.size == 0 or not v.max() > v.min():
        return None
    counts, edges = np.histogram(v, bins=bins)
    centers = (edges[:-1] + edges[1:]) / 2.0
    w0 = np.cumsum(counts).astype(np.float64)
    w1 = w0[-1] - w0
    s0 = np.cumsum(counts * centers)
    with np.errstate(divide="ignore", invalid="ignore"):
        between = w0 * w1 * (s0 / w0 - (s0[-1] - s0) / w1) ** 2
    between = np.nan_to_num(between[:-1], nan=0.0, posinf=0.0)
    return float(edges[int(np.argmax(between)) + 1])


def _components(mask: np.ndarray, *, three_d: bool = True) -> Tuple[List[Tuple[int, int, int, int]], List[int]]:
    """Runs ``(i, j, start, stop)`` of True voxels along axis 2 and the component id of each (6-connected)."""
    nx, ny, nz = mask.shape
    pad = np.zeros((nx, ny, nz + 2), dtype=np.int8)
    pad[:, :, 1:-1] = mask
    d = np.diff(pad, axis=2)
    si, sj, sk = np.nonzero(d == 1)
    ek = np.nonzero(d == -1)[2]  # same (i, j) order as the starts
    runs = list(zip(si.tolist(), sj.tolist(), sk.tolist(), ek.tolist()))
    parent = list(range(len(runs)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    columns: dict = {}
    for n, (i, j, _a, _b) in enumerate(runs):
        columns.setdefault((i, j), []).append(n)
    for (i, j), here in columns.items():
        # In slice mode axis 0 indexes independent planes.
        for other in (columns.get((i - 1, j)) if three_d else None, columns.get((i, j - 1))):
            if not other:
                continue
            p = q = 0
            while p < len(here) and q < len(other):
                _, _, a0, b0 = runs[here[p]]
                _, _, a1, b1 = runs[other[q]]
                if a0 < b1 and a1 < b0:
                    ra, rb = find(here[p]), find(other[q])
                    if ra != rb:
                        parent[ra] = rb
                if b0 < b1:
                    p += 1
                else:
                    q += 1
    return runs, [find(n) for n in range(len(runs))]


def largest_component(mask: np.ndarray) -> np.ndarray:
    """The largest 6-connected component of a 3D boolean mask."""
    mask = np.asarray(mask, dtype=bool)
    out = np.zeros(mask.shape, dtype=bool)
    runs, ids = _components(mask)
    if not runs:
        return out
    size: dict = {}
    for (_i, _j, a, b), c in zip(runs, ids):
        size[c] = size.get(c, 0) + (b - a)
    best = max(size, key=size.__getitem__)
    for (i, j, a, b), c in zip(runs, ids):
        if c == best:
            out[i, j, a:b] = True
    return out


def fill_holes(mask: np.ndarray, *, three_d: bool = True) -> np.ndarray:
    """Fill enclosed background in the volume or independently in each last-axis slice."""
    mask = np.asarray(mask, dtype=bool)
    if not three_d:
        mask = np.moveaxis(mask, 2, 0)
    out = np.ones(mask.shape, dtype=bool)
    nx, ny, nz = mask.shape
    runs, ids = _components(~mask, three_d=three_d)
    outside = {c for (i, j, a, b), c in zip(runs, ids)
               if (three_d and i in (0, nx - 1)) or j in (0, ny - 1) or a == 0 or b == nz}
    for (i, j, a, b), c in zip(runs, ids):
        if c in outside:
            out[i, j, a:b] = False
    return out if three_d else np.moveaxis(out, 0, 2)


def brain_mask(volume: np.ndarray) -> Optional[np.ndarray]:
    """Rough mask of the brain (the largest bright object) in a 3D volume; None when there is no contrast."""
    vol = np.asarray(volume)
    if vol.ndim != 3:
        return None
    threshold = otsu_threshold(vol)
    if threshold is None:
        return None
    with np.errstate(invalid="ignore"):
        bright = vol > threshold
    out = largest_component(bright)
    return fill_holes(out) if out.any() else None
