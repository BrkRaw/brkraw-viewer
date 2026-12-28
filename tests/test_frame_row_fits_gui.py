"""The row under the views is whole in a narrow window (BRKRAW_VIEWER_SMOKE=1, a display; use Xvfb).

Clauses: P1 test_every_control_of_the_row_is_whole, test_extra_dimension_rows_are_whole;
P2 test_wide_again_gives_the_first_picture.
"""
from __future__ import annotations

import tkinter as tk

import pytest

from brkraw_viewer.ui.tabs.viewer.right_panel import FRAME_SLIDER_FULL, FRAME_SLIDER_MIN
from conftest import REPORT_LINES
from test_paint_tool_gui import _destroy_root, _open_window, _setup_window

FONTS = ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkSmallCaptionFont", "TkFixedFont", "TkMenuFont")
FACTORS = (1.0, 1.5)
SIZES = ("1100x700", "smallest", "1440x940")
STATES = {
    "preview": {"mode": "preview", "frames": 900},
    "loading": {"mode": "loading", "frames": 900, "percent": 40.0},
    "loaded": {"mode": "none", "frames": 900},
}


def _scaled_tk(factor):
    class ScaledTk(tk.Tk):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            for name in FONTS:  # before any widget: as with a system font of this size
                size = int(self.tk.call("font", "configure", name, "-size"))
                self.tk.call("font", "configure", name, "-size", round(size * factor))

    return ScaledTk


@pytest.fixture(params=FACTORS, ids=lambda f: f"font-x{f}")
def scaled_gui(request, monkeypatch, tmp_path, gui_gate):
    stores = _setup_window(monkeypatch, tmp_path)
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(tk, "Tk", _scaled_tk(request.param))
    g = _open_window(tmp_path)
    try:
        # The controller would put the scan's own ranges and load state back at every redraw: in these tests
        # the panel keeps what the test asks for.
        for name in ("set_viewer_ranges", "set_viewer_load_state", "set_viewer_frame_groups"):
            monkeypatch.setattr(g.win, name, lambda *args, **kwargs: None)
        yield g
    finally:
        _destroy_root(g.root)
        for store in stores:
            store.clear()


def _settle(gui):
    for _ in range(8):
        gui.root.update_idletasks()
        gui.root.update()


def _resize(gui, size):
    if size == "smallest":
        width, height = gui.root.minsize()
    else:
        width, height = (int(v) for v in size.split("x"))  # the window's minimum width still holds
    gui.root.geometry(f"{width}x{height}+0+0")
    _settle(gui)


def _show(gui, state, slicepacks, extra=()):
    right = gui.right
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=slicepacks)
    right.set_extra_dims(list(extra), [0] * len(extra))
    right.set_load_state(STATES[state])
    _settle(gui)


def _leaves(widget):
    children = widget.winfo_children()
    if not children:
        yield widget
    for child in children:
        yield from _leaves(child)


def _controls(right):
    """The controls the row shows now."""
    parts = [right._frame_row, right._play_box, right._load_box, right._extra_frame_ref, right._slicepack_ref]
    out = []
    for part in parts:
        if not part.winfo_manager():
            continue
        out.extend(leaf for leaf in _leaves(part)
                   if leaf.winfo_manager() and leaf.winfo_class() != "Toplevel")  # tooltips are windows
    return out


def _assert_asked(gui, where, state, slicepacks, extra=()):
    """The panel still has the values of the case, and each part that belongs to it is on the screen."""
    right = gui.right
    mode = STATES[state]["mode"]
    assert right._frames_count == STATES[state]["frames"], where
    assert right._slicepacks_count == slicepacks, where
    assert len(right._extra_dim_scales) == len(extra), where
    assert right._load_mode == mode, where
    parts = [right._frame_row, right._play_box]
    if mode != "none":
        parts.append(right._load_box)
    if slicepacks > 1:
        parts.append(right._slicepack_ref)
    if extra:
        parts.append(right._extra_frame_ref)
    for part in parts:
        assert part.winfo_ismapped(), (where, str(part))


def _assert_whole(gui, where, state, slicepacks, extra=()):
    _assert_asked(gui, where, state, slicepacks, extra)
    right = gui.right
    bar, root = right._bottom_bar, gui.root
    low, high = bar.winfo_rootx(), bar.winfo_rootx() + bar.winfo_width()
    assert high <= root.winfo_rootx() + root.winfo_width(), (where, "the row is wider than the window")
    controls = _controls(right)
    assert right.save_movie_button in controls and right.axis_combo in controls
    for widget in controls:
        what = (where, str(widget), widget.winfo_rootx() - low, widget.winfo_width(), bar.winfo_width())
        assert widget.winfo_ismapped(), what
        assert low <= widget.winfo_rootx(), what
        assert widget.winfo_rootx() + widget.winfo_width() <= high, what
        assert widget.winfo_width() >= widget.winfo_reqwidth(), what
        assert widget.winfo_rooty() + widget.winfo_height() <= bar.winfo_rooty() + bar.winfo_height(), what
        assert widget.winfo_height() >= widget.winfo_reqheight(), what
    assert FRAME_SLIDER_MIN <= int(right._frame_scale.cget("length")) <= FRAME_SLIDER_FULL, where


@pytest.mark.parametrize("slicepacks", [1, 3])
@pytest.mark.parametrize("size", SIZES)
def test_every_control_of_the_row_is_whole(scaled_gui, size, slicepacks):
    gui = scaled_gui
    _resize(gui, size)
    for state in ("preview", "loading", "loaded"):
        _show(gui, state, slicepacks)
        right = gui.right
        REPORT_LINES.append(
            f"frame row {size} packs={slicepacks} {state}: width {right._bar_room.winfo_width()}, slider "
            f"{right._frame_scale.cget('length')}, play {right._play_box.winfo_manager()}, load "
            f"{right._load_box.winfo_manager() or '-'}, window {gui.root.winfo_width()}"
        )
        _assert_whole(gui, (size, slicepacks, state), state, slicepacks)


@pytest.mark.parametrize("size", SIZES)
def test_extra_dimension_rows_are_whole(scaled_gui, size):
    gui = scaled_gui
    _resize(gui, size)
    _show(gui, "preview", 3, extra=(4, 5))
    _assert_whole(gui, size, "preview", 3, extra=(4, 5))


def _picture(right):
    return (
        int(right._frame_scale.cget("length")), right._play_box.winfo_manager(), right._load_box.winfo_manager(),
        right._slicepack_ref.winfo_manager(), str(right._slicepack_ref.grid_info().get("row")),
        right._play_box.winfo_rooty() - right._frame_row.winfo_rooty(),
    )


@pytest.mark.parametrize("slicepacks", [1, 3])
def test_wide_again_gives_the_first_picture(scaled_gui, slicepacks):
    gui = scaled_gui
    _resize(gui, "1700x940")
    state = "loaded" if slicepacks == 1 else "preview"
    _show(gui, state, slicepacks)
    _assert_asked(gui, "first", state, slicepacks)
    first = _picture(gui.right)
    calls = []
    original = gui.right._place_load_box
    gui.right._place_load_box = lambda: (calls.append(1), original())[1]
    for size in ("1100x700", "smallest", "1700x940"):
        del calls[:]
        _resize(gui, size)
        assert len(calls) <= 10, (size, len(calls))
        _assert_asked(gui, size, state, slicepacks)
    assert _picture(gui.right) == first
    if slicepacks == 1:  # the short row: room for the full slider at both font sizes
        assert first[0] == FRAME_SLIDER_FULL
