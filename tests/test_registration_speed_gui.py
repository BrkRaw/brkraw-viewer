"""Registration mode: the picture rate while a handle is dragged (acceptance A9), drawing included.

A real window (Xvfb, ``BRKRAW_VIEWER_SMOKE=1``) on an int16 cube scan with a uint8 label layer with borders,
the same cube. A move handle is dragged through the real canvas bindings; a move is timed from the event to
the finished picture of the three slice views. The 512 cube needs about 2 GB (scan 0.27 GB, labels 0.13 GB
and the copies made while loading).
What is drawn is tested by default; the limit on the time is a ``speed`` test (``-m speed``).
When the ``slowtk`` plugin is loaded (every Tk callback late on purpose), the move times are reported but
the limit on their median is not applied.
"""
from __future__ import annotations

import resource
import statistics
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import ImageTk

import test_paint_tool_gui as paint
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.core import registration as reg
from conftest import REPORT_LINES

MOVES = 30
#: edge of the cube -> longest median time of one move in seconds (A9: 20 and 10 pictures per second)
TARGETS = {128: 0.05, 256: 0.05, 512: 0.1}


class _Cube:
    image_info = {1: {"num_cycles": 1, "dataobj": None}}

    def __init__(self, data):
        self._data = data
        self.avail = {1: SimpleNamespace(file_visu_pars={})}

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        return self._data


def _volume(n):
    data = np.zeros((n, n, n), np.int16)
    ramp = np.add.outer(np.arange(n, dtype=np.int16), np.arange(n, dtype=np.int16))
    for k in range(n):
        data[:, :, k] = (ramp + k) % 997
    return data


def _labels(n):
    data = np.zeros((n, n, n), np.uint8)
    q = n // 4
    data[q : 2 * q, q : 3 * q, q : 3 * q] = 1
    data[2 * q : 3 * q, q : 3 * q, q : 3 * q] = 2
    return data


@pytest.fixture
def cube(request, monkeypatch, tmp_path, gui_gate):
    n = request.param
    stores = paint._setup_window(monkeypatch, tmp_path)
    scan = _Cube(_volume(n))
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scan)
    monkeypatch.setattr(paint, "N", 1)
    g = paint._open_window(tmp_path)
    try:
        yield n, g
    finally:
        paint._destroy_root(g.root)
        for store in stores:
            store.clear()


def _shown(gui):
    """The picture on each slice view."""
    return {plane: np.array(ImageTk.getimage(view._tk_img).convert("RGB")) for plane, view in gui.views.items()}


def _same(a, b):
    return all(np.array_equal(a[plane], b[plane]) for plane in a)


def _settle(gui):
    for _ in range(3):
        gui.root.update()


def _drag_a_layer(n, gui, monkeypatch):
    """Drag the move handle and check the pictures; returns (time of each move, of the release, canvas)."""
    ctrl = gui.ctrl
    lid = ctrl._add_array_layer(_labels(n), np.eye(4), name="atlas", kind="label")
    ctrl.on_viewer_label_style(lid, borders=True)
    ctrl.on_viewer_jump(n // 2, n // 2, n // 2)
    _settle(gui)
    ctrl.enter_registration(lid)
    _settle(gui)
    turned = reg.with_numbers(np.eye(4), ctrl.registration_box()[0], turn=(3.0, 4.0, 5.0))
    ctrl.set_layer_transform(lid, turned)  # turned: no sampling by plain indexing
    _settle(gui)

    handles = gui.right._registration
    _view, frame, _places = handles.geometry("xy")
    x, y = (int(round(float(v))) for v in frame.center)
    canvas = gui.views["xy"]._canvas
    canvas.event_generate("<ButtonPress-1>", x=x, y=y, state=0)
    _settle(gui)
    start = dict(handles._drag)

    def move(i):
        canvas.event_generate("<B1-Motion>", x=x + i, y=y + i // 2, state=0x100)

    def wanted(i):
        return reg.drag("move", start["matrix"], start["box"], start["view"], start["start"],
                        (x + i, y + i // 2))

    times = []
    pictures = _shown(gui)
    for i in range(1, MOVES + 1):
        began = time.perf_counter()
        move(i)
        gui.root.update_idletasks()
        gui.root.update()
        times.append(time.perf_counter() - began)
        now = _shown(gui)
        if i > 2:
            assert not _same(now, pictures), f"the picture did not follow move {i}"
        pictures = now

    # many moves before the next drawing: one drawing, of the last position
    calls = []
    real = ctrl.registration_drag
    monkeypatch.setattr(ctrl, "registration_drag", lambda m: (calls.append(1), real(m))[1])
    for i in range(MOVES + 1, MOVES + 11):
        move(i)
    gui.root.update()
    assert 1 <= len(calls) <= 2
    last = wanted(MOVES + 10)
    assert np.allclose(ctrl.layer_transform(lid), last)
    shown = _shown(gui)
    real(last)
    _settle(gui)
    assert _same(shown, _shown(gui)), "the picture lags behind the pointer"

    began = time.perf_counter()
    canvas.event_generate("<ButtonRelease-1>", x=x + MOVES + 10, y=y + (MOVES + 10) // 2, state=0x100)
    _settle(gui)
    released = time.perf_counter() - began
    after = _shown(gui)
    ctrl._render_viewer_views()
    _settle(gui)
    assert _same(after, _shown(gui)), "the release does not draw in full quality"
    return times, released, canvas


@pytest.mark.parametrize("cube", sorted(TARGETS), indirect=True)
def test_picture_follows_while_a_layer_is_dragged(cube, monkeypatch):
    n, gui = cube
    _drag_a_layer(n, gui, monkeypatch)


@pytest.mark.speed
@pytest.mark.parametrize("cube", sorted(TARGETS), indirect=True)
def test_picture_rate_while_a_layer_is_dragged(cube, monkeypatch):
    n, gui = cube
    times, released, canvas = _drag_a_layer(n, gui, monkeypatch)
    median = statistics.median(times)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20
    numbers = (f"A9 {n}^3 labels with borders: median {median * 1000:.1f} ms a move "
               f"({1 / median:.1f} pictures/s, target {1 / TARGETS[n]:.0f}), worst {max(times) * 1000:.1f} ms, "
               f"release {released * 1000:.0f} ms, peak memory {peak:.2f} GB, canvas "
               f"{canvas.winfo_width()}x{canvas.winfo_height()}")
    slow = "slowtk" in sys.modules  # loaded with -p slowtk; SLOWTK_MS alone delays nothing
    if slow:
        numbers += "; limit not applied: the slowtk plugin makes every Tk callback late on purpose"
    REPORT_LINES.append(numbers)
    if not slow:
        assert median <= TARGETS[n], numbers
