"""Viewer 0.6.0b3: the Preview / Full load box must never lay out without end.

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1. Events are pumped with a time limit, so a loop fails the
test and never hangs it.
"""

from __future__ import annotations

import time

import _tkinter
import pytest

from test_paint_tool_gui import gui  # noqa: F401  (fixture)

WIDTHS = list(range(1000, 1701, 20)) + list(range(1700, 999, -20))
PUMP_LIMIT_S = 5.0
MAX_PLACEMENTS = 10  # placements per window width


def _pump(root, limit: float = PUMP_LIMIT_S) -> None:
    """Handle events until none is left; fail when that takes longer than ``limit`` seconds."""
    end = time.monotonic() + limit
    while root.tk.dooneevent(_tkinter.DONT_WAIT):
        if time.monotonic() > end:
            pytest.fail("the layout did not settle: events are still handled after %.0f s" % limit)


def _count_placements(right) -> list:
    counter = []
    original = right._place_load_box

    def counted():
        counter.append(1)
        return original()

    right._place_load_box = counted
    return counter


def _check_final(right) -> None:
    box = right._load_box
    manager = box.winfo_manager()
    assert manager in ("pack", "grid")
    if manager == "pack":
        assert not right._load_wrapped
        bar = right._bottom_bar
        button = right.save_movie_button
        assert button.winfo_rootx() + button.winfo_width() <= bar.winfo_rootx() + bar.winfo_width()
    else:
        assert right._load_wrapped


def _sweep(gui, state, slicepacks=1):
    root = gui.root
    right = gui.right
    root.geometry("1280x900+0+0")
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=slicepacks)
    right.set_extra_dims([], [])
    right.set_load_state(state)
    _pump(root)
    counter = _count_placements(right)
    for width in WIDTHS:
        del counter[:]
        root.geometry(f"{width}x900+0+0")
        _pump(root)
        assert len(counter) <= MAX_PLACEMENTS, (width, len(counter))
        _check_final(right)


def test_resize_sweep_in_preview_state_settles(gui):
    _sweep(gui, {"mode": "preview", "frames": 900})


def test_resize_sweep_in_loading_state_settles(gui):
    _sweep(gui, {"mode": "loading", "percent": 20.0})


def test_resize_sweep_with_a_slicepack_slider_settles(gui):
    _sweep(gui, {"mode": "preview", "frames": 900}, slicepacks=3)


def test_many_marks_lead_to_one_placement(gui):
    right = gui.right
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    right.set_load_state({"mode": "preview", "frames": 900})
    _pump(gui.root)
    counter = _count_placements(right)
    for _ in range(30):
        right._refit.mark()
    _pump(gui.root)
    assert len(counter) == 1
    assert not right._refit.due


def test_pending_refit_is_cancelled_when_the_panel_is_destroyed(gui):
    right = gui.right
    _pump(gui.root)
    counter = _count_placements(right)
    right._refit.mark()
    right.destroy()
    _pump(gui.root)
    assert counter == []


def _prepared(gui):
    root = gui.root
    right = gui.right
    root.geometry("1280x900+0+0")
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    right.set_extra_dims([], [])
    right.set_load_state({"mode": "preview", "frames": 900})
    _pump(root)
    return root, right


def _need(right) -> int:
    return right._frame_line_need() + right._leaf_need(right._load_box) + 8


def test_requested_width_does_not_depend_on_the_place_of_the_box(gui):
    root, right = _prepared(gui)
    need = _need(right)
    asked = {}
    for width in (need + 100, need - 400):
        right._bar_room.winfo_width = lambda w=width: w
        right._place_load_box()
        _pump(root)  # the real layout follows, with the fake width
        asked[right._load_box.winfo_manager()] = right._bar_room.winfo_reqwidth()
    assert set(asked) == {"pack", "grid"}
    assert asked["pack"] == asked["grid"]


def test_wrap_then_wider_narrower_and_wide_again_ends_on_the_frame_line(gui):
    root, right = _prepared(gui)
    need = _need(right)
    state = {"w": need - 400}
    right._bar_room.winfo_width = lambda: state["w"]
    right._place_load_box()
    assert right._load_box.winfo_manager() == "grid"
    for width in (need + 300, need - 400, need + 300):
        state["w"] = width
        right._place_load_box()
    assert right._load_box.winfo_manager() == "pack"
    assert not right._load_wrapped


def test_two_placements_in_a_row_without_update_agree(gui):
    root, right = _prepared(gui)
    need = _need(right)
    for width in (need - 60, need - 400, need + 100):
        right._bar_room.winfo_width = lambda w=width: w
        right._place_load_box()
        first = (right._load_box.winfo_manager(), int(right._frame_scale.cget("length")))
        right._place_load_box()
        second = (right._load_box.winfo_manager(), int(right._frame_scale.cget("length")))
        assert first == second
