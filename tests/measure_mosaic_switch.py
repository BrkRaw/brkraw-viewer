"""Time of the switch 1x3 -> mosaic and back, and of one crosshair move in the mosaic. Not a test.

Run it as a job, under Xvfb, with the ``src`` directory to measure first on PYTHONPATH (the version before and
the one after), from any directory::

    PYTHONPATH=<checkout>/src xvfb-run -a python <this repository>/tests/measure_mosaic_switch.py [repeats]

The window is the one of the GUI tests. Each line has the median and the range of the repeats in milliseconds.
"""
from __future__ import annotations

import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

import brkraw_viewer
from test_paint_tool_gui import _destroy_root, _open_window, _setup_window


def _centered(shape, step):
    out = np.diag([step, step, step, 1.0])
    out[:3, 3] = [-(n - 1) * step / 2.0 for n in shape]
    return out


def _settled(gui) -> None:
    """Run until every shown view or tile is drawn at its size."""
    end = time.monotonic() + 300.0
    while True:
        gui.root.update()
        views = gui.right._shown_views()
        if views and not gui.right._refit.due and not any(v._render_state is None or v.stale() for v in views):
            return
        if time.monotonic() > end:
            raise RuntimeError("the layout never came to rest")


def _show(gui, raw, step) -> None:
    ctrl = gui.ctrl
    ctrl._viewer_raw_volume, ctrl._viewer_raw_affine = raw, _centered(raw.shape, step)
    ctrl._viewer_volume = ctrl._reorient_viewer_volume()
    ctrl._viewer_shape, ctrl._viewer_frames = ctrl._viewer_volume.shape, 1
    st = ctrl.state.viewer
    st.frame_index = 0
    st.x_index, st.y_index, st.z_index = (n // 2 for n in raw.shape)
    ctrl._render_viewer_views()
    _settled(gui)


def _label(gui) -> None:
    grid = gui.ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    nx, ny, _nz = grid.shape
    data[nx // 4:3 * nx // 4, ny // 4:3 * ny // 4] = 1
    data[nx // 2:3 * nx // 4, ny // 2:3 * ny // 4] = 2
    gui.ctrl._add_array_layer(data, grid.affine, name="label", kind="label", alpha=0.5)


def _timed(gui, change) -> float:
    began = time.perf_counter()
    change()
    _settled(gui)
    return (time.perf_counter() - began) * 1000.0


def _measure(gui, name, repeats) -> None:
    layout = gui.right.viewport_layout()
    layout.set_layout("1x3")
    _settled(gui)
    times: dict = {"to the mosaic, first": [_timed(gui, lambda: layout.set_layout("mosaic"))],
                   "to 1x3": [], "to the mosaic, again": [], "crosshair in the mosaic": []}
    st = gui.ctrl.state.viewer
    for _ in range(repeats):
        times["to 1x3"].append(_timed(gui, lambda: layout.set_layout("1x3")))
        times["to the mosaic, again"].append(_timed(gui, lambda: layout.set_layout("mosaic")))
        times["crosshair in the mosaic"].append(_timed(
            gui, lambda: gui.ctrl.set_crosshair_data(st.x_index + 1, st.y_index, st.z_index)))
    for what, found in times.items():
        print(f"{name:46s} {what:26s} {statistics.median(found):9.1f} ms "
              f"({min(found):.1f} to {max(found):.1f}, n={len(found)}, tiles={len(gui.right._mosaic.shown)})")


def main(repeats: int) -> None:
    print("brkraw_viewer from", Path(brkraw_viewer.__file__).parent)
    rng = np.random.default_rng(0)
    for case in ("64x64x20 over an underlay of 240x240x240", "1024x1024x40 without an underlay"):
        for labels in (False, True):
            with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as folder:
                _setup_window(patch, Path(folder))
                gui = _open_window(Path(folder))
                try:
                    if case.startswith("64"):
                        _show(gui, (rng.random((64, 64, 20)) * 1000.0).astype(np.float32), 0.75)
                        gui.ctrl._ul_choice = (2, 1)
                        shape = (240, 240, 240)
                        gui.ctrl._install_underlay((rng.random(shape) * 1000.0).astype(np.float32),
                                                   _centered(shape, 0.2))
                    else:
                        _show(gui, (rng.random((1024, 1024, 40)) * 1000.0).astype(np.float32), 0.05)
                    if labels:
                        _label(gui)
                    _settled(gui)
                    _measure(gui, f"{case}, {'with' if labels else 'no'} label", repeats)
                finally:
                    _destroy_root(gui.root)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 5)
