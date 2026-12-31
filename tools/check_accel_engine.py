"""Exit 0 only if the installed viewer renders 3D with the engine inside its own package.

Used by the installer builds and by accel-wheels.yml, with the python of the environment that holds the
viewer (``python -I``, so that no checkout is on the path). One small render is done, because a broken
engine falls back to numpy only when it is first used. The engine must also have the version of the viewer,
so an engine left over from another version does not pass.
"""
import sys
from importlib.metadata import version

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
    from brkraw_viewer import _accel

    print("%s %s" % (_accel.__file__, _accel.__version__))
    if _accel.__version__ != version("brkraw-viewer"):
        print("the viewer is %s" % version("brkraw-viewer"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
