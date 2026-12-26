#!/usr/bin/env python3
"""Benchmark the 3D renderer: numpy vs the optional Rust accelerator.

128^3 synthetic volume, 256x256 output, fast and full quality, every mode. Prints an aligned table
(mode, quality, numpy ms, accel ms, speed-up). Without brkraw_viewer_accel the accel columns show "n/a".
"""
from __future__ import annotations

import argparse
import time

import numpy as np

from brkraw_viewer.core import render3d as r3


def make_volume(n: int = 128) -> np.ndarray:
    ax = np.linspace(-1.0, 1.0, n, dtype=np.float32)
    z, y, x = np.meshgrid(ax, ax, ax, indexing="ij")
    rad = np.sqrt(x * x + y * y + z * z)
    vol = np.clip(1.0 - rad, 0, None) + 0.25 * np.sin(8 * x) * np.cos(6 * y) * np.exp(-rad)
    return vol.astype(np.float32)


def make_scene(mode: str, vol: np.ndarray) -> "r3.Scene":
    if mode == "atlas":
        lab = np.zeros(vol.shape, dtype=np.int32)
        lab[vol > 0.3] = 1
        lab[vol > 0.6] = 2
        lab[:, :, : vol.shape[2] // 2][vol[:, :, : vol.shape[2] // 2] > 0.45] = 3
        lay = r3.Layer3D(lab, mode="atlas", vmin=0.0, vmax=3.0)
    elif mode == "surface":
        lay = r3.Layer3D((vol > 0.4).astype(np.float32), mode="surface", vmin=0.0, vmax=1.0)
    elif mode == "composite":
        lay = r3.Layer3D(vol, mode="composite", vmin=float(vol.min()), vmax=float(vol.max()),
                         tf=((0.0, 0.0), (0.4, 0.05), (1.0, 0.8)))
    else:
        lay = r3.Layer3D(vol, mode="mip", vmin=float(vol.min()), vmax=float(vol.max()))
    return r3.Scene([lay])


def time_ms(renderer, scene, camera, size, quality, repeats: int) -> float:
    renderer.render(scene, camera, size, quality, None)  # warm-up
    best = float("inf")
    for _ in range(repeats):
        t0 = time.perf_counter()
        renderer.render(scene, camera, size, quality, None)
        best = min(best, (time.perf_counter() - t0) * 1000.0)
    return best


def load_accel():
    """The accelerator renderer, or None when brkraw_viewer_accel is not installed."""
    try:
        import brkraw_viewer_accel  # noqa: F401
    except Exception:
        return None
    try:
        from brkraw_viewer.core import render3d_accel as mod
        return mod.AccelRenderer()
    except Exception:
        pass
    eng = r3.get_renderer()
    return eng if type(eng).__name__ != "NumpyRenderer" else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--size", type=int, default=256)
    ap.add_argument("--volume", type=int, default=128)
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()

    vol = make_volume(args.volume)
    size = (args.size, args.size)
    cam = r3.Camera(rot=r3.rotation_matrix("y", 30.0) @ r3.rotation_matrix("x", 20.0))
    numpy_r = r3.NumpyRenderer()
    accel_r = load_accel()
    print(f"volume {args.volume}^3, image {args.size}x{args.size}, best of {args.repeats}; "
          f"accel: {'yes' if accel_r else 'not installed'}")
    rows = [("mode", "quality", "numpy ms", "accel ms", "speed-up")]
    for mode in r3.MODES:
        scene = make_scene(mode, vol)
        for quality in r3.QUALITIES:
            tn = time_ms(numpy_r, scene, cam, size, quality, args.repeats)
            if accel_r is not None:
                ta = time_ms(accel_r, scene, cam, size, quality, args.repeats)
                rows.append((mode, quality, f"{tn:.1f}", f"{ta:.1f}", f"{tn / ta:.1f}x"))
            else:
                rows.append((mode, quality, f"{tn:.1f}", "n/a", "n/a"))
    widths = [max(len(r[i]) for r in rows) for i in range(5)]
    for i, r in enumerate(rows):
        print("  ".join(c.ljust(widths[j]) if j < 2 else c.rjust(widths[j]) for j, c in enumerate(r)))
        if i == 0:
            print("  ".join("-" * w for w in widths))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
