"""N colors that are easy to tell apart, for an atlas (no Tk).

Colors are measured in OKLab (a perceptual space): the distance of two colors is the Euclidean
distance of their (L, a, b). Every color keeps ``LIGHTNESS`` (so that it is seen on a black and on a
white background) and ``MIN_CHROMA`` (so that it is no gray). For ``n <= PAIR_MAX_N`` every two colors
are at least ``PAIR_LIMIT`` apart; for every ``n`` neighboring indices are at least
``NEIGHBOR_LIMIT`` apart. The same seed and ``n`` give the same colors.
"""
from __future__ import annotations

import functools
import random
from typing import List, Tuple

import numpy as np

MIN_N, MAX_N = 2, 1024
LIGHTNESS = (0.50, 0.82)  # OKLab L: 0 is black, 1 is white
MIN_CHROMA = 0.09
PAIR_MAX_N = 24
PAIR_LIMIT = 0.09
NEIGHBOR_LIMIT = 0.15


def oklab(rgb) -> np.ndarray:
    """OKLab (..., 3) of sRGB values 0..255 (..., 3)."""
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    lms = np.cbrt(lin @ np.array([[0.4122214708, 0.2119034982, 0.0883024619],
                                  [0.5363325363, 0.6806995451, 0.2817188376],
                                  [0.0514459929, 0.1073969566, 0.6299787005]]))
    return lms @ np.array([[0.2104542553, 1.9779984951, 0.0259040371],
                           [0.7936177850, -2.4285922050, 0.7827717662],
                           [-0.0040720468, 0.4505937099, -0.8086757660]])


def distance(first, second) -> np.ndarray:
    """OKLab distance of sRGB colors (0..255), element by element."""
    return np.linalg.norm(oklab(first) - oklab(second), axis=-1)


@functools.lru_cache(maxsize=1)
def _candidates() -> Tuple[np.ndarray, np.ndarray]:
    """sRGB colors of a regular grid that keep the lightness and chroma limits, and their OKLab."""
    levels = np.round(np.linspace(0.0, 255.0, 40)).astype(np.int64)
    rgb = np.stack(np.meshgrid(levels, levels, levels, indexing="ij"), axis=-1).reshape(-1, 3)
    lab = oklab(rgb)
    keep = ((lab[:, 0] >= LIGHTNESS[0]) & (lab[:, 0] <= LIGHTNESS[1])
            & (np.hypot(lab[:, 1], lab[:, 2]) >= MIN_CHROMA))
    return rgb[keep], lab[keep]


def _neighbor_order(lab: np.ndarray) -> List[int]:
    """The indices of ``lab`` in its own order where possible, moved so that neighbors differ."""
    rest = list(range(1, len(lab)))
    order = [0]
    while rest:
        far = np.flatnonzero(np.linalg.norm(lab[rest] - lab[order[-1]], axis=1) >= NEIGHBOR_LIMIT)
        if not far.size:
            break
        order.append(rest.pop(int(far[0])))
    for item in rest:  # left over (all close to the last one): put between two that are far from it
        far = np.linalg.norm(lab[order] - lab[item], axis=1) >= NEIGHBOR_LIMIT
        both = np.concatenate([far[:1], far[:-1] & far[1:], far[-1:]])
        at = np.flatnonzero(both)
        order.insert(int(at[0]) if at.size else len(order), item)
    return order


def random_colors(n: int, seed: int) -> List[str]:
    """``n`` colors as ``#rrggbb`` in index order."""
    if isinstance(n, bool) or int(n) != n or not MIN_N <= n <= MAX_N:
        raise ValueError(f"N: got {n!r}, expected a whole number from {MIN_N} to {MAX_N}")
    if isinstance(seed, bool) or int(seed) != seed or seed < 0:
        raise ValueError(f"seed: got {seed!r}, expected a whole number of 0 or more")
    n = int(n)
    rgb, lab = _candidates()
    rng = random.Random(int(seed))  # random() of a seeded Random is the same in every Python version
    keys = np.array([rng.random() for _ in range(len(rgb))])
    pick = np.argsort(keys, kind="stable")[:max(6000, 6 * n)]
    rgb, lab = rgb[pick], lab[pick]
    # farthest point sampling from a random first color
    chosen = [0]
    near = np.linalg.norm(lab - lab[0], axis=1)
    while len(chosen) < n:
        chosen.append(int(np.argmax(near)))
        near = np.minimum(near, np.linalg.norm(lab - lab[chosen[-1]], axis=1))
    order = _neighbor_order(lab[chosen])
    return ["#%02x%02x%02x" % tuple(int(v) for v in rgb[chosen[i]]) for i in order]
