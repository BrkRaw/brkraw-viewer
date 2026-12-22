"""Frame groups of a scan with more than one frame axis (numpy only, no GUI).

A ParaVision scan can hold several frame groups after the slice axis (``echo``, ``cycle``, ``diffusion`` ...): the
2dseq is then a 5-D (or higher) array ``(x, y, z, g1, g2, ...)``. The viewer shows one volume at a time: either the
volume ``(g1, g2, ...)`` named by one index per group, or, flattened, the volume of frame ``f`` of one frame axis in
exactly the order ``brkraw convert -F`` writes them.

Where the order comes from: brkraw flattens with order "F" when the data as read are only Fortran-contiguous and "C"
otherwise (brkraw ``apps/loader/helper.py`` ``convert``: ``flatten_orders``, and ``_flatten_like``, which derives the same
choice from the flattened data). ``flatten_order`` applies that one rule to an array that has the layout of the data
as brkraw reads them; nothing else decides the order here. The axis names are the ones brkraw resolves
(``brkraw.api.shape_resolver`` / ``image_resolver.normalized_layout``: ``echo``, ``cycle``, ...), never guessed here.
"""

from __future__ import annotations

from typing import Optional, Sequence, Tuple

import numpy as np

__all__ = [
    "flatten_order",
    "flat_count",
    "ravel_groups",
    "unravel_frame",
    "frame_text",
    "flatten_tail",
    "reduce_tail",
    "axis_label",
]


def flatten_order(arr: object) -> str:
    """"F" when ``arr`` is only Fortran-contiguous, else "C": brkraw's rule for ``convert(..., flatten_fg=True)``."""
    flags = getattr(arr, "flags", None)
    if flags is None:
        return "C"
    return "F" if (flags.f_contiguous and not flags.c_contiguous) else "C"


def flat_count(fg_shape: Sequence[int]) -> int:
    """Number of frames of the flattened frame axis."""
    return int(np.prod([int(n) for n in fg_shape], dtype=np.int64)) if len(fg_shape) else 1


def ravel_groups(index: Sequence[int], fg_shape: Sequence[int], order: str) -> int:
    """Flat frame number of the group indices ``index`` (clipped into range) in ``order``."""
    shape = tuple(int(n) for n in fg_shape)
    idx = tuple(min(max(int(i), 0), n - 1) for i, n in zip(index, shape))
    if len(idx) < len(shape):
        idx = idx + (0,) * (len(shape) - len(idx))
    return int(np.ravel_multi_index(idx, shape, order=order))


def unravel_frame(frame: int, fg_shape: Sequence[int], order: str) -> Tuple[int, ...]:
    """Group indices of flat frame ``frame`` (clipped into range) in ``order``."""
    shape = tuple(int(n) for n in fg_shape)
    n = flat_count(shape)
    f = min(max(int(frame), 0), max(n - 1, 0))
    return tuple(int(v) for v in np.unravel_index(f, shape, order=order))


def axis_label(name: str) -> str:
    """Name of an axis as the slider label (``echo`` -> ``Echo``); an empty name is a generic dimension."""
    text = str(name or "").strip().replace("_", " ")
    return text[:1].upper() + text[1:] if text else "Dim"


def frame_text(frame: int, names: Sequence[str], index: Sequence[int]) -> str:
    """``frame 17 = echo 2, cycle 6``: the frame number and the 1-based group indices of that frame."""
    parts = []
    for i, idx in enumerate(index):
        name = str(names[i]).strip() if i < len(names) and str(names[i]).strip() else f"dim {i + 4}"
        parts.append(f"{name} {int(idx) + 1}")
    return f"frame {int(frame) + 1} = " + ", ".join(parts)


def flatten_tail(arr: np.ndarray, n_tail: int, order: str) -> np.ndarray:
    """Join the last ``n_tail`` axes of ``arr`` into one frame axis, the first of them running fastest for "F".

    The leading axes are kept. ``arr`` is the picked values (a fresh array), so a copy is fine.
    """
    a = np.asarray(arr)
    if n_tail <= 1:
        return a
    lead = a.shape[: a.ndim - n_tail]
    if order == "F":
        a = np.moveaxis(a, range(a.ndim - n_tail, a.ndim), range(a.ndim - 1, a.ndim - n_tail - 1, -1))
    return a.reshape(lead + (-1,))


def reduce_tail(shape: Sequence[int], flatten: bool, extras: Optional[Sequence[int]]) -> list:
    """Index list for the axes after the spatial ones: every frame group (flatten) or the frame axis with the
    other group indices fixed at ``extras`` (clipped; missing ones are 0)."""
    dims = [int(n) for n in shape]
    if flatten or len(dims) <= 1:
        return [slice(None)] * len(dims)
    out: list = [slice(None)]
    ex = list(extras or [])
    for i, n in enumerate(dims[1:]):
        out.append(min(max(int(ex[i]) if i < len(ex) else 0, 0), max(n - 1, 0)))
    return out
