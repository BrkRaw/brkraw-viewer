"""One real click on Play starts playback (ButtonPress-1 / ButtonRelease-1 at the button's centre).

Xvfb, BRKRAW_VIEWER_SMOKE=1; the 4D phantom window of test_paint_tool_gui.py (every frame loaded).
"""

from __future__ import annotations

import pytest

from test_frame_playback import store  # noqa: F401
from test_paint_tool_gui import _destroy_root, gui  # noqa: F401
from test_playback_responds import player_gui  # noqa: F401

AXES = ["frame", "x", "y", "z"]


def _click(button):
    button.update_idletasks()
    x, y = button.winfo_width() // 2, button.winfo_height() // 2
    button.event_generate("<Enter>", x=x, y=y)
    button.event_generate("<ButtonPress-1>", x=x, y=y)
    button.event_generate("<ButtonRelease-1>", x=x, y=y)


def _plays_after_one_click(g, axis):
    right = g.right
    start = right.axis_index(axis)
    _click(right.play_button)
    g.pump(lambda: False, 0.5)
    assert right._player.playing and right.play_button.cget("text") == "Pause"
    assert right.axis_index(axis) != start or g.pump(lambda: right.axis_index(axis) != start, 3.0)
    assert right._player.playing
    _click(right.play_button)
    g.root.update()
    assert not right._player.playing and right.play_button.cget("text") == "Play"


@pytest.mark.parametrize("axis", AXES)
def test_one_click_starts_playback(store, player_gui, axis):  # noqa: F811
    gui = player_gui
    gui.right.set_play_axis(axis)
    gui.root.update()
    _plays_after_one_click(gui, axis)


@pytest.mark.parametrize("axis", AXES)
def test_one_click_before_the_slider_redraws_after_a_push(store, player_gui, axis):  # noqa: F811
    """The controller set the sliders and the click is handled before Tk redraws them."""
    gui = player_gui
    right = gui.right
    right.set_play_axis(axis)
    gui.root.update()
    values = {name: right.axis_index(name) for name in AXES}
    values[axis] = (values[axis] + 1) % right.axis_count(axis)
    right.set_indices(slicepack=0, **values)
    _plays_after_one_click(gui, axis)
