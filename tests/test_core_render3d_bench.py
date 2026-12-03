"""Render time of a 128^3 volume at 256x256 (fast and full path), printed with ``-s``.

Runs only with BRKRAW_VIEWER_BENCH=1 (the work item's benchmark check); it asserts the output shape and
that every timing is finite, never a speed limit.
"""
import os
import time

import numpy as np
import pytest

from brkraw_viewer.core import render3d as r3

pytestmark = pytest.mark.skipif(os.environ.get("BRKRAW_VIEWER_BENCH") != "1", reason="set BRKRAW_VIEWER_BENCH=1")

N = 128
SIZE = (256, 256)


def _volume():
    g = np.indices((N, N, N)).astype(np.float32)
    c = (N - 1) / 2.0
    d = np.sqrt(((g - c) ** 2).sum(axis=0))
    return np.clip(1.0 - d / (N / 2.0), 0.0, 1.0) * 100.0


def _time(scene, quality, camera):
    t0 = time.perf_counter()
    img = r3.render(scene, camera, SIZE, quality)
    return time.perf_counter() - t0, img


def test_render_times_128_cubed():
    vol = _volume()
    mask = (vol > 40).astype(np.uint8)
    atlas = np.zeros_like(mask)
    atlas[: N // 2][mask[: N // 2] > 0] = 1
    atlas[N // 2:][mask[N // 2:] > 0] = 2
    cases = {
        "mip": [r3.Layer3D(vol, "mip", vmin=0.0, vmax=100.0)],
        "composite": [r3.Layer3D(vol, "composite", vmin=0.0, vmax=100.0, tf=r3.TF_PRESETS["Tissue"])],
        "surface": [r3.Layer3D(mask, "surface")],
        "glass surface + mip": [r3.Layer3D(mask, "surface", glass=True), r3.Layer3D(vol, "mip", vmin=0.0, vmax=100.0)],
        "atlas": [r3.Layer3D(atlas, "atlas")],
    }
    camera = r3.Camera().rotated("y", 30.0).rotated("x", 20.0)
    print()
    for name, layers in cases.items():
        scene = r3.Scene(layers)
        for quality in ("fast", "full"):
            secs, img = _time(scene, quality, camera)
            assert img.shape == (SIZE[1], SIZE[0], 4) and np.isfinite(secs)
            print(f"BENCH 128^3 -> 256x256 {name:20s} {quality:5s} {secs * 1000.0:9.1f} ms")
