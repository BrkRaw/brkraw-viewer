"""Play / Pause responds to every press: controls that are off in preview, and slow renders.

The player tests use a fake ``after``. The GUI tests press the buttons of a real window (Xvfb,
BRKRAW_VIEWER_SMOKE=1); the preview ones run on the preview phantom of test_preview_fullload.py with a
worker that answers the Full load only when the test says so.
"""

from __future__ import annotations

import contextlib
import time
import tkinter as tk

import pytest

from brkraw_viewer.app.workers.protocol import FullLoadRequest, FullLoadResult
from brkraw_viewer.ui import assets
from brkraw_viewer.ui.main import MainWindow
from brkraw_viewer.ui.tabs.viewer import playback
from test_frame_playback import make_player, store  # noqa: F401
from test_paint_tool_gui import Gui, _destroy_root, gui  # noqa: F401
from test_preview_fullload import penv  # noqa: F401  (fixture: controller on a preview)


# ----- player -----

def test_the_next_tick_counts_the_render_time(monkeypatch):
    sched, state, player = make_player(count=3, fps=10)
    clock = {"t": 0.0}
    monkeypatch.setattr(playback.time, "monotonic", lambda: clock["t"])
    took = {"s": 0.0}
    player._set_frame = lambda f: clock.__setitem__("t", clock["t"] + took["s"])
    player.play()
    for seconds, delay in ((0.0, 100), (0.030, 70), (0.250, playback.MIN_GAP_MS)):
        took["s"] = seconds
        sched.run_next()
        assert abs(sched.delays[-1] - delay) <= 1 and len(sched.jobs) == 1


def test_pause_and_play_inside_a_step_leave_one_tick():
    sched, state, player = make_player(count=3)

    def step(frame):
        player.pause()
        player.play()

    player._set_frame = step
    player.play()
    sched.run_next()
    assert len(sched.jobs) == 1
    player.pause()
    assert not sched.jobs


def test_the_next_tick_is_armed_after_the_redraw(monkeypatch):
    sched, state, player = make_player(count=3, fps=10)
    clock = {"t": 0.0}
    monkeypatch.setattr(playback.time, "monotonic", lambda: clock["t"])
    during = []

    def redraw():
        during.append(len(sched.jobs))
        clock["t"] += 0.040

    sched.update_idletasks = redraw
    player.play()
    sched.run_next()
    assert during == [0] and abs(sched.delays[-1] - 60) <= 1 and len(sched.jobs) == 1
    sched.update_idletasks = player.pause  # a redraw that ends the playback
    sched.run_next()
    assert not player.playing and not sched.jobs


def test_the_next_tick_waits_for_the_server_and_the_event_loop(monkeypatch):
    sched, state, player = make_player(count=3, fps=10)
    clock = {"t": 0.0}
    monkeypatch.setattr(playback.time, "monotonic", lambda: clock["t"])
    idle = []
    sched.winfo_pointerxy = lambda: clock.__setitem__("t", clock["t"] + 0.030)  # the server draws
    sched.after_idle = lambda fn: idle.append(fn) or "idle"
    player.play()
    sched.run_next()
    assert not sched.jobs and len(idle) == 1  # no timer while events are pending
    idle.pop()()
    assert len(sched.jobs) == 1 and abs(sched.delays[-1] - 70) <= 1


# ----- window: a deadline -----

WATCHDOG_MS = 20000


@contextlib.contextmanager
def deadline(g):
    """Playback of that window is ended after a deadline and the test then fails: it never hangs.

    A Tk timer, so it also fires inside an ``update()`` that a tick chain keeps from returning (the
    deadline of ``Gui.pump`` cannot). On the way out playback stops and the timer is cancelled.
    """
    fired = []

    def expire():
        fired.append(1)
        g.right._player.reset()

    job = g.root.after(WATCHDOG_MS, expire)
    try:
        yield g
    finally:
        g.right._player.reset()
        g.root.tk.call("after", "cancel", job)
    assert not fired, "playback hit the test deadline"


@pytest.fixture
def player_gui(gui):  # noqa: F811
    with deadline(gui):
        yield gui


# ----- window: a preview -----

@pytest.fixture
def preview(penv, gui_gate):  # noqa: F811
    """A window on the preview phantom; ``release()`` lets the held Full load answer."""
    held = []
    answer = penv._worker.submit

    def submit(req):
        if isinstance(req, FullLoadRequest):
            penv.submitted.append(req)
            held.append(req)
        else:
            answer(req)

    penv._worker.submit = submit
    penv._worker.check_results = lambda: None
    penv._view = None
    penv._timecourse_plot = penv._timecourse_window = None
    assets._load_icon_cached.cache_clear()
    root = tk.Tk()
    try:
        root.geometry("1310x900+0+0")
        win = MainWindow(root, penv)
        win.tabs.select_tab("Viewer")
        root.update()
        penv._request_viewer_volume()
        g = Gui(root, win, penv)
        assert g.pump(lambda: all(v._render_state is not None for v in g.views.values()), 5.0)
        assert penv._in_preview()
        g.held = held
        g.release = lambda: answer(held.pop(0))
        with deadline(g):
            yield g
    finally:
        _destroy_root(root)


def _press(g, button):
    """Press a button from the event loop, as a click does."""
    g.root.after(1, button.invoke)
    done = []
    g.root.after(5, lambda: done.append(1))
    assert g.pump(lambda: bool(done), 5.0)


def _shows(g):
    return g.right.play_button.cget("text")


def _gated(right):
    """control -> is it off, for every control that needs a Full load."""
    entry, _tips_of_row = right._row_parts[right._frame_scale]
    arrows = next(a for a in right._arrows if a[0] is right._frame_scale)
    return {
        "play": right.play_button.instate(["disabled"]),
        "stop": right.stop_button.instate(["disabled"]),
        "movie": right.save_movie_button.instate(["disabled"]),
        "fps": right.fps_spin.instate(["disabled"]),
        "entry": entry.instate(["disabled"]),
        "scale": str(right._frame_scale.cget("state")) == "disabled",
        "left": str(arrows[2].cget("state")) == "disabled",
        "right": str(arrows[3].cget("state")) == "disabled",
    }


def _tips(right):
    _entry, tips = right._row_parts[right._frame_scale]
    buttons = (right.play_button, right.stop_button, right.save_movie_button)
    return [t.text for t in tips] + [b.tooltip.text for b in buttons] + [right._fps_tip.text]


def test_preview_disables_what_needs_a_full_load_and_the_load_enables_it(store, preview):  # noqa: F811
    g, right = preview, preview.right
    assert all(_gated(right).values()), _gated(right)
    assert set(_tips(right)) == {"needs Full load"}
    _press(g, right.play_button)
    assert not g.held and not right._player.playing  # Play starts no Full load
    right._toggle_play()  # the play command itself, past the disabled button
    assert not g.held and not right._player.playing, "the play command plays or loads in preview"
    g.ctrl.start_full_load()
    assert len(g.held) == 1 and all(_gated(right).values())  # still off while it loads
    g.release()
    assert g.pump(lambda: not right.play_button.instate(["disabled"]), 5.0)
    state = _gated(right)
    assert state.pop("stop")  # nothing is playing yet
    assert not any(state.values()), state
    assert "needs Full load" not in _tips(right)
    g.pump(lambda: False, 0.3)
    assert not right._player.playing and right._frame_var.get() == 0  # nothing starts by itself
    right._fps_var.set(60)
    _press(g, right.play_button)  # one press plays
    assert right._player.playing and _shows(g) == "Pause" and right.stop_button.instate(["!disabled"])
    assert g.pump(lambda: right._frame_var.get() >= 2, 5.0)
    _press(g, right.play_button)
    assert not right._player.playing and _shows(g) == "Play"


def test_a_slice_axis_plays_in_preview(store, preview):  # noqa: F811
    g, right = preview, preview.right
    right.set_play_axis("z")
    assert right.play_button.instate(["!disabled"]) and right.save_movie_button.instate(["!disabled"])
    assert right.save_movie_button.tooltip.text == "Save movie..."
    assert right.play_button.tooltip.text == "Play"
    assert right.fps_spin.instate(["!disabled"]) and right._fps_tip.text == ""
    assert str(right._frame_scale.cget("state")) == "disabled"  # the Frame slider stays off
    _press(g, right.play_button)
    assert right._player.playing and not g.held
    _press(g, right.stop_button)
    assert not right._player.playing
    right.set_play_axis("frame")
    assert right.play_button.instate(["disabled"])


def test_a_load_that_fails_leaves_the_controls_off(store, preview):  # noqa: F811
    g, right = preview, preview.right
    g.ctrl.start_full_load()
    g.ctrl._on_full_load_result(FullLoadResult(job_id=g.ctrl._full_job_id, error="boom"))
    g.root.update()
    assert all(_gated(right).values()), _gated(right)


@pytest.mark.parametrize("change", ["tab", "layout"])
def test_a_tab_or_layout_change_keeps_the_controls_off(store, preview, change):  # noqa: F811
    g, right = preview, preview.right
    if change == "tab":
        g.win.tabs.select_tab("Convert")
        g.root.update()
        g.win.tabs.select_tab("Viewer")
    else:
        right.viewport_layout().set_layout("mosaic")
    g.root.update()
    assert all(_gated(right).values()), _gated(right)


# ----- window: the frames are loaded -----

@pytest.mark.parametrize("change", ["tab", "layout"])
def test_play_and_pause_stay_correct_after_a_tab_or_layout_change(store, player_gui, change):  # noqa: F811
    gui = player_gui
    right = gui.right
    _press(gui, right.play_button)
    assert right._player.playing
    if change == "tab":
        gui.win.tabs.set_tabs_enabled(True)  # no dataset is "open" here: select() ignores a disabled tab
        gui.win.tabs.select_tab("Convert")
        gui.root.update()
        assert gui.win.tabs.get_selected_title() == "Convert"
        gui.win.tabs.select_tab("Viewer")
    else:
        right.viewport_layout().set_layout("mosaic")
    gui.pump(lambda: False, 0.3)
    assert right._player.playing == (change == "layout")  # leaving the tab pauses
    assert _shows(gui) == ("Pause" if right._player.playing else "Play")
    if right._player.playing:
        _press(gui, right.play_button)
    assert not right._player.playing and _shows(gui) == "Play"
    _press(gui, right.play_button)
    assert right._player.playing and _shows(gui) == "Pause"
    _press(gui, right.stop_button)
    assert not right._player.playing and _shows(gui) == "Play"


# ----- window: events left behind by a redraw -----

def test_update_returns_when_a_redraw_leaves_slow_events(store, player_gui, monkeypatch):  # noqa: F811
    """As on a slow X server with Xft: the work after a tick lasts longer than the gap to the next one."""
    gui = player_gui
    right = gui.right
    steps = []
    step = right._goto_axis
    right.bind("<<Redrawn>>", lambda _e: time.sleep(0.03))

    def noisy(axis, index):
        step(axis, index)
        steps.append(index)
        time.sleep(0.02)  # the step overruns its interval: the next gap is the shortest one
        right.event_generate("<<Redrawn>>", when="tail")

    monkeypatch.setattr(right, "_goto_axis", noisy)
    right._fps_var.set(60)
    _press(gui, right.play_button)
    assert gui.pump(lambda: len(steps) >= 3, 10.0)
    assert right._player.playing
    before = len(steps)
    gui.root.update()
    assert len(steps) - before <= 1  # update() came back instead of staying in the tick chain
    _press(gui, right.play_button)
    assert not right._player.playing


# ----- window: a render slower than the frame interval -----

@pytest.mark.parametrize("name", ["play_button", "stop_button"])
def test_a_click_is_handled_at_once_while_renders_are_slow(store, player_gui, monkeypatch, name):  # noqa: F811
    gui = player_gui
    right = gui.right
    steps = []
    step = right._goto_axis

    def slow(axis, index):
        step(axis, index)
        steps.append(index)
        time.sleep(0.1)  # six frame intervals
        gui.root.after_idle(time.sleep, 0.02)  # and a redraw longer than the gap between two ticks

    monkeypatch.setattr(right, "_goto_axis", slow)
    right._fps_var.set(60)
    _press(gui, right.play_button)
    assert gui.pump(lambda: len(steps) >= 2, 5.0)
    at_click = []

    def click():
        at_click.append(len(steps))
        getattr(right, name).invoke()

    asked = len(steps)
    gui.root.after(10, click)
    assert gui.pump(lambda: bool(at_click), 5.0)
    assert at_click[0] - asked <= 1  # not behind a queue of ticks
    assert not right._player.playing and right.play_button.cget("text") == "Play"
    done = len(steps)
    gui.pump(lambda: False, 0.4)
    assert len(steps) == done  # no tick after the click
