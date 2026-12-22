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


#: Voxels one step of :class:`ScanHistogram` reads at least (whole volumes; the window stays responsive between steps).
STEP_VOXELS = 4_000_000


class ScanHistogram:
    """Span and histogram over every volume of a scan, computed in steps.

    ``get(i)`` returns volume ``i`` of ``count``. The span is the exact min and max over every finite value of
    every volume (complex values: magnitude); the counts come from a strided subsample of each volume, at most
    about ``max_samples`` values together.
    """

    def __init__(self, count: int, get, *, bins: int = BINS, max_samples: int = MAX_HISTOGRAM_SAMPLES) -> None:
        self.count = max(int(count), 0)
        self._get = get
        self._bins = int(bins)
        self._quota = max(1, -(-int(max_samples) // max(self.count, 1)))
        self._next = 0
        self._lo, self._hi = np.inf, -np.inf
        self._samples: list = []

    def step(self, max_voxels: int = STEP_VOXELS) -> bool:
        """Read further volumes until ``max_voxels`` values were seen; True when all volumes are done."""
        seen = 0
        while self._next < self.count and seen < max_voxels:
            vol = np.asarray(self._get(self._next))
            if np.iscomplexobj(vol):
                vol = np.abs(vol)
            finite = vol[np.isfinite(vol)]
            if finite.size:
                self._lo = min(self._lo, float(finite.min()))
                self._hi = max(self._hi, float(finite.max()))
            sample = window_sample(vol, self._quota)
            self._samples.append(sample[np.isfinite(sample)])
            seen += int(vol.size)
            self._next += 1
        return self._next >= self.count

    def result(self) -> dict:
        """``{"counts", "lo", "hi"}`` like :func:`log_histogram` (no finite value: zero counts over (0, 1))."""
        lo, hi = (self._lo, self._hi) if self._lo <= self._hi else (0.0, 1.0)
        if not hi > lo:
            hi = lo + 1.0
        sample = np.concatenate(self._samples) if self._samples else np.empty(0)
        counts, _ = np.histogram(sample, bins=self._bins, range=(lo, hi))
        return {"counts": np.log10(1.0 + counts.astype(np.float64)), "lo": lo, "hi": hi}
