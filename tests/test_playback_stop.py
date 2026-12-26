"""Stop button of the playback: FramePlayer.stop / active / reset and the Frame row (Xvfb, BRKRAW_VIEWER_SMOKE=1)."""

from __future__ import annotations

import _tkinter
import time

from brkraw_viewer.ui.tabs.viewer.playback import FramePlayer
from test_frame_playback import FakeAfter, make_player, store  # noqa: F401
from test_paint_tool_gui import SHAPE, gui  # noqa: F401


def test_start_is_kept_over_pause_and_resume_and_stop_returns_to_it():
    sched, state, player = make_player(count=6)
    state["frame"] = 2
    assert not player.active
    player.play()
    assert player.active
    sched.run_next()
    sched.run_next()
    player.pause()
    assert player.active and state["frame"] == 4
    player.play()
    sched.run_next()
    assert state["frame"] == 5
    player.stop()
    assert not player.active and not player.playing and state["frame"] == 2 and not sched.jobs


def test_stop_twice_and_stop_without_playback_do_nothing():
    sched, state, player = make_player(count=4)
    state["frame"] = 1
    player.stop()
    assert state["frame"] == 1 and state["playing"] == []
    player.play()
    sched.run_next()
    player.stop()
    assert state["frame"] == 1
    state["frame"] = 3
    player.stop()
    assert state["frame"] == 3


def test_reset_forgets_the_start_without_moving():
    sched, state, player = make_player(count=4)
    player.play()
    sched.run_next()
    player.reset()
    assert not player.active and not player.playing and state["frame"] == 1
    player.stop()
    assert state["frame"] == 1


def test_start_beyond_a_shorter_axis_goes_to_the_last_index():
    sched, state, player = make_player(count=6)
    state["frame"] = 5
    player.play()
    state["count"] = 3
    player.stop()
    assert state["frame"] == 2


def test_wrap_then_stop():
    sched, state, player = make_player(count=3)
    state["frame"] = 1
    player.play()
    for _ in range(3):
        sched.run_next()
    assert state["frame"] == 1
    sched.run_next()
    player.stop()
    assert state["frame"] == 1


def test_on_active_reports_changes():
    sched = FakeAfter()
    seen = []
    st = {"f": 0}
    player = FramePlayer(sched, get_frame=lambda: st["f"], get_count=lambda: 3,
                         set_frame=lambda f: st.__setitem__("f", f), get_fps=lambda: 10, on_active=seen.append)
    player.play()
    player.pause()
    player.stop()
    assert seen == [True, False]


# ----- window -----

def test_stop_button_is_right_of_play_and_as_high(store, gui):
    right = gui.right
    right.update_idletasks()
    play, stop = right.play_button, right.stop_button
    assert stop.winfo_rootx() >= play.winfo_rootx() + play.winfo_width()
    assert stop.winfo_height() == play.winfo_height()
    assert stop.tooltip.text == "Stop"


def test_stop_enabled_only_while_active(store, gui):
    right = gui.right
    assert not right.stop_button.instate(["!disabled"])
    right.play_button.invoke()
    assert right.stop_button.instate(["!disabled"])
    right.play_button.invoke()  # pause
    assert right._player.active and right.stop_button.instate(["!disabled"])
    right.stop_button.invoke()
    assert not right._player.active and not right.stop_button.instate(["!disabled"])


def test_stop_goes_back_to_the_start_frame(store, gui):
    right = gui.right
    right._goto_axis("frame", 1)
    right.play_button.invoke()
    right._player._tick()
    assert right._frame_var.get() == 2
    right.stop_button.invoke()
    assert right._frame_var.get() == 1 and not right._player.playing
    assert gui.pump(lambda: gui.ctrl.state.viewer.frame_index == 1, 2.0)


def _wait(gui, cond, limit=10.0) -> bool:
    """One event at a time: ``update()`` does not return during playback when callbacks are slow."""
    end = time.monotonic() + limit
    while not cond():
        if time.monotonic() > end:
            return False
        if not gui.root.tk.dooneevent(_tkinter.DONT_WAIT):
            time.sleep(0.002)
    return True


def test_stop_moves_the_vertical_line_of_the_timecourse_plot_back(store, gui):
    right = gui.right
    gui.ctrl.on_viewer_timecourse_open()  # the Timecourse panel, Voxel tab
    panel = right.timecourse
    assert _wait(gui, lambda: not panel.folded and panel.current == "voxel")
    right._goto_axis("frame", 1)
    assert _wait(gui, lambda: panel.voxel._vline == 1.0)
    right.play_button.invoke()
    right._player._tick()
    assert _wait(gui, lambda: panel.voxel._vline == 2.0 and panel.plot._vline_x == 2.0)
    right.stop_button.invoke()
    assert _wait(gui, lambda: panel.voxel._vline == 1.0 and panel.plot._vline_x == 1.0)


def test_stop_goes_back_to_the_start_slice(store, gui):
    right = gui.right
    right.set_play_axis("z")
    right._goto_axis("z", 1)
    right.play_button.invoke()
    right._player._tick()
    assert right._z_var.get() != 1 or SHAPE[2] == 1
    right.stop_button.invoke()
    assert right._z_var.get() == 1
    assert gui.pump(lambda: gui.ctrl.state.viewer.z_index == 1, 2.0)


def test_manual_move_and_axis_change_while_paused_disable_stop(store, gui):
    right = gui.right
    right.play_button.invoke()
    right.play_button.invoke()
    assert right.stop_button.instate(["!disabled"])
    right._on_frame(gui.ctrl, "1")
    assert not right._player.active and not right.stop_button.instate(["!disabled"])
    right.play_button.invoke()
    right.play_button.invoke()
    assert right.stop_button.instate(["!disabled"])
    right.set_play_axis("x")
    assert not right.stop_button.instate(["!disabled"])
