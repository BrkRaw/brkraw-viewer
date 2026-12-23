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
SLOW_PUMP_LIMIT_S = 20.0
MAX_PLACEMENTS = 10  # placements per window width
MAX_MOVES = 5  # changes of place of the box before it is held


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


def _count_moves(right) -> list:
    """Record every change of the load box between pack, grid and hidden."""
    moves: list = []
    original = right._place_load_box

    def counted():
        before = right._load_box.winfo_manager()
        original()
        after = right._load_box.winfo_manager()
        if after != before:
            moves.append(after)

    right._place_load_box = counted
    return moves


def _rest(root, right) -> None:
    """Run the event loop until the panel has seen its layout at rest."""
    end = time.monotonic() + PUMP_LIMIT_S
    while right._rest_job is not None or right._place_job is not None:
        if time.monotonic() > end:
            pytest.fail("the layout never came to rest")
        root.tk.dooneevent(_tkinter.DONT_WAIT)
        time.sleep(0.005)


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


def test_many_configure_events_lead_to_one_placement(gui):
    right = gui.right
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    right.set_load_state({"mode": "preview", "frames": 900})
    _pump(gui.root)
    counter = _count_placements(right)
    for _ in range(30):
        right._schedule_place_load_box()
    assert right._place_job is not None
    _pump(gui.root)
    assert len(counter) == 1
    assert right._place_job is None


def test_pending_placement_is_cancelled_when_the_panel_is_destroyed(gui):
    right = gui.right
    right.set_load_state({"mode": "preview", "frames": 900})
    _pump(gui.root)
    right._schedule_place_load_box()
    assert right._place_job is not None
    right._returns = [(0, (), 0)]
    right._watch_for_rest()
    assert right._rest_job is not None
    right.destroy()
    assert right._place_job is None
    assert right._rest_job is None
    _pump(gui.root)


@pytest.mark.parametrize("wide_gap", [-150, 50])
def test_bar_that_gets_narrower_with_the_box_on_its_own_line_still_ends(gui, wide_gap):
    """A fake of the panes: the bar is narrower while the box is on its own line and wider while it is on the line."""
    root = gui.root
    right = gui.right
    root.geometry("1280x900+0+0")
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    right.set_extra_dims([], [])
    right.set_load_state({"mode": "preview", "frames": 900})
    _pump(root)
    bar = right._bottom_bar
    need = (
        right._frame_line_need() + int(right._load_box.winfo_reqwidth()) + 8
    )
    wide = need + wide_gap
    narrow = need - 400

    def fake_width():
        return narrow if right._load_box.winfo_manager() == "grid" else wide

    bar.winfo_width = fake_width
    counter = _count_placements(right)
    for _ in range(3):
        right._schedule_place_load_box()
        _pump(root)
        root.geometry("1281x900+0+0")
        _pump(root)
        root.geometry("1280x900+0+0")
        _pump(root)
    assert len(counter) <= 3 * 2 * MAX_PLACEMENTS
    first = right._load_box.winfo_manager()
    before = len(counter)
    _pump(root)
    right._place_load_box()
    right._place_load_box()
    assert right._load_box.winfo_manager() == first
    assert len(counter) - before <= 4


def _prepared(gui):
    root = gui.root
    right = gui.right
    root.geometry("1280x900+0+0")
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    right.set_extra_dims([], [])
    right.set_load_state({"mode": "preview", "frames": 900})
    _pump(root)
    return root, right


def test_bar_that_gets_wider_with_the_box_on_its_own_line_still_ends(gui):
    """A fake of the panes: the bar is wide enough while the box is on its own line, too narrow while it is on the line."""
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    wide = need + 5
    narrow = need - 400  # wraps (the slider cannot shrink enough)

    def fake_width():
        return wide if right._load_box.winfo_manager() == "grid" else narrow

    right._bottom_bar.winfo_width = fake_width
    moves = _count_moves(right)
    right._schedule_place_load_box()
    _pump(root)
    for _ in range(3):
        right._schedule_place_load_box()
        _pump(root)
    assert len(moves) <= MAX_MOVES, moves
    assert right._load_box.winfo_manager() == "grid"
    before = len(moves)
    right._schedule_place_load_box()
    _pump(root)
    assert right._load_box.winfo_manager() == "grid"
    assert len(moves) == before


@pytest.mark.parametrize("delay", [0.05, 0.3])
def test_slow_placements_still_come_to_rest_on_own_line(gui, delay):
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    right._bottom_bar.winfo_width = lambda: need + 5 if right._load_box.winfo_manager() == "grid" else need - 400
    moves = _count_moves(right)
    original = right._place_load_box

    def slow():
        time.sleep(delay)
        original()

    right._place_load_box = slow
    for _ in range(4):
        right._schedule_place_load_box()
        _pump(root, SLOW_PUMP_LIMIT_S)
    assert len(moves) <= MAX_MOVES, moves
    assert right._load_box.winfo_manager() == "grid"


def test_returns_of_separate_actions_are_not_counted_together(gui):
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    state = {"w": need + 100}
    right._bottom_bar.winfo_width = lambda: state["w"]

    def two_returns():
        for _ in range(2):
            for width in (need - 400, need + 100):
                state["w"] = width
                right._place_load_box()

    two_returns()
    _rest(root, right)
    two_returns()
    assert right._load_box.winfo_manager() == "pack"
    assert right._wrap_ref is None


def test_wrap_then_wider_narrower_and_wide_again_ends_on_the_frame_line(gui):
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    state = {"w": need - 400}
    right._bottom_bar.winfo_width = lambda: state["w"]
    top = right.winfo_toplevel()
    top.winfo_width = lambda: state["w"] + 100  # the window follows the bar here: a change by the user
    right._place_load_box()
    assert right._load_box.winfo_manager() == "grid"
    for width in (need + 300, need - 400, need + 300):
        state["w"] = width
        right._place_load_box()
    assert right._load_box.winfo_manager() == "pack"
    assert not right._load_wrapped


def test_two_placements_in_a_row_without_update_agree(gui):
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    for width in (need - 60, need - 400, need + 100):
        right._bottom_bar.winfo_width = lambda w=width: w
        right._place_load_box()
        first = (right._load_box.winfo_manager(), int(right._frame_scale.cget("length")))
        right._place_load_box()
        second = (right._load_box.winfo_manager(), int(right._frame_scale.cget("length")))
        assert first == second


def test_changed_toplevel_width_brings_the_box_back_to_the_frame_line(gui):
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    wide = need + 5
    narrow = need - 400
    top = right.winfo_toplevel()
    state = {"top": 1280}
    top.winfo_width = lambda: state["top"]
    right._bottom_bar.winfo_width = lambda: wide if right._load_box.winfo_manager() == "grid" else narrow
    for _ in range(8):
        right._place_load_box()
    assert right._load_box.winfo_manager() == "grid"
    assert right._wrap_ref is not None
    for _ in range(3):
        right._place_load_box()
    assert right._load_box.winfo_manager() == "grid"
    state["top"] = 1300  # the user changes the window; the bar has room but is not wider than the reference
    right._bottom_bar.winfo_width = lambda: need + 2
    right._place_load_box()
    assert right._load_box.winfo_manager() == "pack"
    assert not right._load_wrapped


def test_one_narrow_moment_then_enough_room_ends_on_the_frame_line(gui):
    root, right = _prepared(gui)
    need = right._frame_line_need() + right._leaf_need(right._load_box) + 8
    state = {"w": need - 400}
    right._bottom_bar.winfo_width = lambda: state["w"]
    right._place_load_box()
    assert right._load_box.winfo_manager() == "grid"
    state["w"] = need + 5
    right._place_load_box()
    assert right._load_box.winfo_manager() == "pack"
    right._place_load_box()
    assert right._load_box.winfo_manager() == "pack"
    assert not right._load_wrapped
