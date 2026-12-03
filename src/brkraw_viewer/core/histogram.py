"""Log-count histogram behind the Layer box's range control (no GUI)."""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from .window import MAX_WINDOW_SAMPLES, window_sample

BINS = 64
#: Volumes larger than this are read through a strided subsample (see ``window_sample``).
MAX_HISTOGRAM_SAMPLES = min(MAX_WINDOW_SAMPLES, 200_000)


def log_histogram(
    frame, *, bins: int = BINS, value_range: Optional[Tuple[float, float]] = None,
    max_samples: int = MAX_HISTOGRAM_SAMPLES,
) -> Tuple[np.ndarray, Tuple[float, float]]:
    """(``log10(1 + count)`` per bin, (lo, hi)) over the finite values of ``frame``.

    The values come from a deterministic strided subsample of at most ``max_samples`` voxels.
    ``value_range`` fixes (lo, hi); by default it is the data min and max (hi = lo + 1 when constant).
    No finite value gives zero counts over (0.0, 1.0).
    """
    sample = window_sample(frame, max_samples)
    finite = sample[np.isfinite(sample)]
    if value_range is None:
        if finite.size == 0:
            value_range = (0.0, 1.0)
        else:
            lo, hi = float(finite.min()), float(finite.max())
            value_range = (lo, hi if hi > lo else lo + 1.0)
    lo, hi = float(value_range[0]), float(value_range[1])
    if not hi > lo:
        hi = lo + 1.0
    counts, _ = np.histogram(finite, bins=int(bins), range=(lo, hi))
    return np.log10(1.0 + counts.astype(np.float64)), (lo, hi)
