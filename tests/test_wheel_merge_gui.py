"""The wheel over a slice view: steps that arrive before Tk is idle are drawn once (merged wheel steps).

No clock: events are generated without running the event loop, then the idle jobs are run. Needs a
display and ``BRKRAW_VIEWER_SMOKE=1``.
"""

from __future__ import annotations

import random
import sys
import tkinter as tk

import pytest

from test_mosaic_underlay_gui import _affine, _scan, _show, _underlay
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

VIEW = {"x": "_zy", "y": "_xz", "z": "_xy"}  # the view whose wheel moves the axis


def _right(gui):  # noqa: F811
    return gui.win.tabs.get_tab("Viewer")._tab_instance.right


def _event(gui, axis, up=True):  # noqa: F811
    """One wheel notch over the view of ``axis``, delivered as the running Tk does; no event loop."""
    canvas = getattr(_right(gui), VIEW[axis])._canvas
    x, y = canvas.winfo_width() // 2, canvas.winfo_height() // 2
    if tk.TkVersion >= 8.7 or sys.platform.startswith("win") or sys.platform == "darwin":
        canvas.event_generate("<MouseWheel>", x=x, y=y, delta=120 if up else -120)
    else:
        canvas.event_generate("<Button-4>" if up else "<Button-5>", x=x, y=y)


def _voxel(gui):  # noqa: F811
    st = gui.ctrl.state.viewer
    return (st.x_index, st.y_index, st.z_index)


@pytest.fixture
def env(gui, monkeypatch):  # noqa: F811
    """A shown 24 x 20 x 20 scan and the calls of ``on_viewer_axis_change``."""
    _show(gui, _scan())
    calls: list = []
    real = gui.ctrl.on_viewer_axis_change

    def counted(axis, value):
        calls.append((axis, value))
        real(axis, value)

    monkeypatch.setattr(gui.ctrl, "on_viewer_axis_change", counted)
    for _ in range(3):
        gui.root.update()
    calls.clear()
    assert _voxel(gui) == (12, 10, 10)
    return gui, _right(gui), calls


def test_ten_events_before_idle_are_one_drawing(env):
    gui, right, calls = env  # noqa: F811
    for _ in range(10):
        _event(gui, "x")
    assert right.axis_index("x") == 22 and calls == []
    gui.root.update_idletasks()
    assert calls == [("x", 22)] and _voxel(gui) == (22, 10, 10)


def test_single_events_are_drawn_one_by_one_in_both_directions(env):
    gui, right, calls = env  # noqa: F811
    for up in (True, True, False):
        _event(gui, "x", up)
        gui.root.update_idletasks()
    assert calls == [("x", 13), ("x", 14), ("x", 13)]


def test_merged_steps_stop_at_the_ends_and_opposite_steps_draw_nothing(env):
    gui, right, calls = env  # noqa: F811
    for _ in range(30):
        _event(gui, "x")
    gui.root.update_idletasks()
    assert calls == [("x", 23)]
    _event(gui, "x")  # already at the end
    gui.root.update_idletasks()
    assert calls == [("x", 23)]
    for _ in range(40):
        _event(gui, "x", False)
    gui.root.update_idletasks()
    assert calls == [("x", 23), ("x", 0)]
    _event(gui, "x")
    _event(gui, "x", False)
    gui.root.update_idletasks()
    assert calls == [("x", 23), ("x", 0)] and right.axis_index("x") == 0


def test_steps_on_two_planes_both_arrive(env):
    gui, right, calls = env  # noqa: F811
    _event(gui, "x")
    _event(gui, "z", False)
    _event(gui, "x")
    gui.root.update_idletasks()
    assert calls == [("x", 14), ("z", 9)]
    assert _voxel(gui) == (14, 10, 9) and (right.axis_index("x"), right.axis_index("z")) == (14, 9)


def test_a_click_applies_the_waiting_step_first(env):
    gui, right, calls = env  # noqa: F811
    for _ in range(3):
        _event(gui, "y")
    right._on_view_click("xy", 4, 5)
    assert calls == [("y", 13)] and _voxel(gui) == (5, 4, 10)
    gui.root.update_idletasks()
    assert calls == [("y", 13)] and _voxel(gui) == (5, 4, 10)


def test_a_redraw_keeps_the_step_and_a_newer_move_replaces_it(env):
    gui, right, calls = env  # noqa: F811
    _event(gui, "x")
    gui.ctrl._render_viewer_views()  # another redraw: the position is the same
    assert right.axis_index("x") == 13
    gui.root.update_idletasks()
    assert calls == [("x", 13)]
    _event(gui, "x")
    gui.ctrl.on_viewer_jump(2, 10, 10)
    gui.root.update_idletasks()
    assert calls == [("x", 13)] and _voxel(gui) == (2, 10, 10) and right.axis_index("x") == 2


@pytest.mark.parametrize("change", ["stop_playback", "scan", "range"])
def test_a_waiting_step_is_dropped_for_another_scan_or_range(env, change):
    gui, right, calls = env  # noqa: F811
    _event(gui, "x")
    if change == "stop_playback":
        right.stop_playback()
    elif change == "scan":
        gui.ctrl.state.dataset.selected_scan_id = 2
    else:
        right.set_ranges(x=30, y=20, z=20, frames=1, slicepacks=1)
    gui.root.update_idletasks()
    assert calls == []


def test_closing_the_window_leaves_no_waiting_callback(env):
    gui, right, calls = env  # noqa: F811
    errors: list = []
    gui.root.report_callback_exception = lambda *exc: errors.append(exc)
    _event(gui, "x")
    job = right._wheel_job._job
    assert job is not None
    gui.win.destroy()
    assert job not in gui.root.tk.splitlist(gui.root.tk.call("after", "info"))
    gui.root.update()
    assert calls == [] and errors == []


def test_merged_steps_over_a_coarse_underlay_end_where_single_steps_do(env):
    gui, right, calls = env  # noqa: F811
    data = _scan((12, 10, 10))
    _underlay(gui, data, _affine((2.0, 2.0, 2.0)))  # one underlay slice is two render pixels
    assert gui.ctrl._ul_n == (2, 2, 2)
    start = tuple(gui.ctrl._ul_cursor)
    calls.clear()
    for _ in range(3):
        _event(gui, "x")
        gui.root.update_idletasks()
    single = tuple(gui.ctrl._ul_cursor)
    assert len(calls) == 3 and single[0] // 2 == start[0] // 2 + 3
    for _ in range(3):
        _event(gui, "x", False)
    gui.root.update_idletasks()
    calls.clear()
    for _ in range(3):
        _event(gui, "x")
    gui.root.update_idletasks()
    assert len(calls) == 1 and tuple(gui.ctrl._ul_cursor) == single


def _coarse(gui, factor):  # noqa: F811
    """An underlay whose slices are ``factor`` render pixels thick; returns the cursor."""
    data = _scan((24 // factor, 30 // factor, 30 // factor))
    _underlay(gui, data, _affine((float(factor),) * 3))
    assert gui.ctrl._ul_n == (factor,) * 3
    return tuple(gui.ctrl._ul_cursor)


@pytest.mark.parametrize("factor", [2, 3])
@pytest.mark.parametrize("up", [True, False])
def test_merged_steps_to_an_end_over_a_coarse_underlay_match_single_steps(env, factor, up):
    gui, right, calls = env  # noqa: F811
    _coarse(gui, factor)
    for _ in range(40):
        _event(gui, "x", up)
        gui.root.update_idletasks()
    single = tuple(gui.ctrl._ul_cursor)
    assert single[0] == (gui.ctrl._ul_grid.shape[0] - 1 if up else 0)  # as before: on to the end pixel
    for _ in range(40):
        _event(gui, "x", not up)
    gui.root.update_idletasks()
    for _ in range(40):
        _event(gui, "x", up)
    gui.root.update_idletasks()
    assert tuple(gui.ctrl._ul_cursor) == single and right.axis_index("x") == single[0]


def test_steps_forth_and_back_over_a_coarse_underlay_end_where_single_steps_do(env):
    gui, right, calls = env  # noqa: F811
    cursor = _coarse(gui, 3)
    ends = []
    for single in (True, False):
        gui.ctrl.on_viewer_jump(9, cursor[1], cursor[2])  # the first pixel of a slice, not its middle
        gui.root.update()
        for up in (True, False):
            _event(gui, "x", up)
            if single:
                gui.root.update_idletasks()
        gui.root.update_idletasks()
        ends.append((gui.ctrl._ul_cursor[0], right.axis_index("x")))
    assert ends == [(10, 10), (10, 10)]


def test_a_one_pixel_slider_move_over_a_coarse_underlay_starts_from_the_waiting_step(env):
    gui, right, calls = env  # noqa: F811
    start = _coarse(gui, 2)
    calls.clear()
    _event(gui, "x")
    wanted = right.axis_index("x")
    right._on_axis(gui.ctrl, "x", str(wanted + 1))  # an arrow key on the slider
    gui.root.update_idletasks()
    assert [a for a, _v in calls] == ["x", "x"]
    assert gui.ctrl._ul_cursor[0] // 2 == start[0] // 2 + 2


def test_a_typed_slice_number_comes_after_a_waiting_step(env):
    gui, right, calls = env  # noqa: F811
    start = _coarse(gui, 2)
    _event(gui, "x")
    typed = right.axis_index("x") + 1
    right._axis_texts["x"].set(str(typed))
    right._on_number_entry("x", lambda v: right._on_axis(gui.ctrl, "x", str(v)))
    gui.root.update_idletasks()
    assert gui.ctrl._ul_cursor[0] // 2 == start[0] // 2 + 2 and right.axis_index("x") == gui.ctrl._ul_cursor[0]


def test_an_api_position_replaces_a_waiting_step_also_when_it_names_the_old_index(env):
    gui, right, calls = env  # noqa: F811
    _event(gui, "x")
    gui.ctrl.set_crosshair_data(12, 5, 10)
    gui.root.update_idletasks()
    assert _voxel(gui) == (12, 5, 10) and right.axis_index("x") == 12


def _stepped(cur, up, n, hi):
    """``_ul_axis`` for a move by one render pixel: one underlay slice (``n`` pixels), clamped."""
    nxt = min(max(cur + (1 if up else -1), 0), hi)
    if nxt == cur or n == 1:
        return nxt
    return min(max((cur // n + (1 if up else -1)) * n + n // 2, 0), hi)


def _sequence(rng, start, hi, n, scan, length=40):
    """Mixed events near both ends and in between, each with the position it has to leave."""
    pos, out = list(start), []
    for _ in range(length):
        kind = rng.choice(["wheel"] * 6 + ["step", "far", "click", "api"])
        axis = rng.choice("xz")
        a = "xyz".index(axis)
        if kind == "wheel":
            up = rng.random() < 0.5
            for _ in range(rng.choice([1, 1, 2, 3])):  # a short run, sometimes reversed by the next one
                pos[a] = _stepped(pos[a], up, n, hi[a])
                out.append(((kind, axis, up), tuple(pos)))
            continue
        if kind == "step":
            value = min(max(pos[a] + rng.choice([-1, 1]), 0), hi[a])
            if value != pos[a]:
                pos[a] = _stepped(pos[a], value > pos[a], n, hi[a])
            event = (kind, axis, value)
        elif kind == "far":
            value = rng.choice([0, 1, hi[a] - 1, hi[a], rng.randint(0, hi[a])])
            if abs(value - pos[a]) == 1:
                pos[a] = _stepped(pos[a], value > pos[a], n, hi[a])
            else:
                pos[a] = value
            event = (kind, axis, value)
        elif kind == "click":  # on the axial view: row is y, column is x
            row, col = rng.randint(0, hi[1]), rng.choice([0, 1, hi[0] - 1, hi[0], rng.randint(0, hi[0])])
            pos[0], pos[1] = col, row
            event = (kind, row, col)
        else:
            pos = [rng.choice([0, 1, size - 2, size - 1, rng.randrange(size)]) for size in scan]
            event = (kind, *pos)
        out.append((event, tuple(pos)))
    return out


def _do(gui, event):  # noqa: F811
    kind, *args = event
    if kind == "wheel":
        _event(gui, *args)
    elif kind in ("step", "far"):
        _right(gui)._on_axis(gui.ctrl, args[0], str(args[1]))  # what the slider and its number box call
    elif kind == "click":
        _right(gui)._on_view_click("xy", *args)
    else:
        gui.ctrl.set_crosshair_data(*args)


@pytest.mark.parametrize("factor", [0, 1, 2, 3])  # 0: no underlay; else underlay slices of this many pixels
def test_mixed_events_end_where_they_do_when_each_is_handled_at_once(env, factor):
    gui, right, _calls = env  # noqa: F811
    if factor:
        _coarse(gui, factor)

    def position():
        cursor = tuple(gui.ctrl._ul_cursor) if factor else _voxel(gui)
        return cursor, tuple(right.axis_index(a) for a in "xyz")

    start = (12, 10, 10)
    hi = tuple(int(float(s.cget("to"))) for s in (right._x_scale, right._y_scale, right._z_scale))
    for seed in range(8):
        events = _sequence(random.Random(seed), start, hi, max(factor, 1), (24, 20, 20))
        ends = []
        for at_once in (True, False):
            gui.ctrl.set_crosshair_data(*start)
            gui.root.update()
            assert position() == (start, start)
            for i, (event, expected) in enumerate(events):
                _do(gui, event)
                if at_once:
                    gui.root.update_idletasks()
                    assert position() == (expected, expected), (seed, i, event)
            gui.root.update_idletasks()
            ends.append(position())
        last = events[-1][1]
        assert ends == [(last, last), (last, last)], (seed, events)
