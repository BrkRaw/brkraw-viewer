"""Exit 0 only if the installed viewer renders 3D with the accelerator (used by the installer builds).

Run with the python of the installed tool environment. One small render is done, because a broken
accelerator falls back to numpy only when it is first used.
"""
import sys

import numpy as np

from brkraw_viewer.core import render3d


def main() -> int:
    volume = np.linspace(0.0, 1.0, 16 ** 3, dtype=np.float32).reshape(16, 16, 16)
    scene = render3d.Scene([render3d.Layer3D(volume=volume, mode="mip")])
    image = render3d.render(scene, size=(32, 32))
    engine = render3d.engine()
    print("3D engine: %s" % engine)
    if image is None or engine != "accel":
        print("expected the accelerator", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
