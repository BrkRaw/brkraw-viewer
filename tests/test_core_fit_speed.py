"""Opt-in end-to-end timing of one fit, including coil shading."""
import multiprocessing
import os
import time

import numpy as np
import pytest


def _time_fit():
    from brkraw_viewer.core import fit

    def failed(*args):
        raise AssertionError("The speed check requires the Rust fit kernels")

    # A stale wheel or runtime failure must fail this check immediately.
    fit._Numpy.walk = staticmethod(failed)
    fit._Numpy.distance = staticmethod(failed)
    x, y, z = np.ogrid[-120:120, -120:120, -105:105]
    level = (x / 81) ** 2 + (y / 73) ** 2 + (z / 65) ** 2
    mask = level <= 1
    assert mask.shape == (240, 240, 210)
    assert 1_550_000 <= mask.sum() <= 1_650_000
    truth = level <= 1.05
    image = np.where(truth, 1.0, 0.15).astype(np.float32)
    image *= 1 + 0.5 * x / 120
    image += np.random.default_rng(4).standard_normal(image.shape, dtype=np.float32) * 0.03
    times = []
    for _ in range(3):
        start = time.perf_counter()
        result = fit.fit_mask(mask, image, (1, 1, 1), distance=3)
        elapsed = time.perf_counter() - start
        times.append(elapsed)
        print(f"Rust mask fit on 4 threads took {elapsed:.3f} s", flush=True)
        assert np.count_nonzero(result ^ truth) < np.count_nonzero(mask ^ truth)
    assert min(times) <= 3.0


@pytest.mark.skipif(os.environ.get("BRKRAW_VIEWER_SPEED") != "1", reason="set BRKRAW_VIEWER_SPEED=1")
def test_fit_four_threads(monkeypatch):
    # Rayon reads its environment once. Other tests may already have started it.
    monkeypatch.setenv("RAYON_NUM_THREADS", "4")
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "1")
    monkeypatch.setenv("MKL_NUM_THREADS", "1")
    worker = multiprocessing.get_context("spawn").Process(target=_time_fit)
    worker.start()
    worker.join()
    assert worker.exitcode == 0
