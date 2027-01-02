"""The inset that ends the Zoom and Opacity sliders at the same x (F-024). Needs no display.

On a Mac the Configure events of several changes arrive late, so widgets still answer the sizes of an older
layout. The fake widgets here answer fixed sizes, whatever inset was set.
"""

from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD
from brkraw_viewer.ui.tabs.viewer.top_panel import ViewerTopPanel

ENTRY = 48  # the width the Zoom field asks for
FRAME_END = 400


class _Widget:
    def __init__(self, end: int, width: int = 100, mapped: bool = True) -> None:
        self.end, self.width, self.mapped = end, width, mapped

    def winfo_ismapped(self) -> bool:
        return self.mapped

    def winfo_rootx(self) -> int:
        return self.end - self.width

    def winfo_width(self) -> int:
        return self.width

    def winfo_reqwidth(self) -> int:
        return self.width


def _end_for(inset: int) -> int:
    """The right end of the Opacity slider for which ``inset`` is the right one."""
    return FRAME_END - FRAME_PAD[0] - COL_GAP - ENTRY - inset


def _panel(inset: int = 8, present: int = 0):
    changes: list = []
    panel = SimpleNamespace(
        control_frame=_Widget(FRAME_END, 360),
        layers_box=SimpleNamespace(opacity_scale=_Widget(_end_for(inset))),
        _zoom_scale=_Widget(_end_for(inset) + 8),  # stale: still 8 beyond the Opacity slider
        _zoom_entry=_Widget(FRAME_END, ENTRY),
        _zoom_box=SimpleNamespace(grid_configure=lambda **kw: changes.append(kw["padx"])),
        _zoom_inset=present,
    )
    return panel, changes


def _align(panel, times: int = 4) -> list:
    seen = []
    for _ in range(times):
        ViewerTopPanel._align_sliders(panel)
        seen.append(panel._zoom_inset)
    return seen


def test_stale_sizes_give_one_inset_and_one_grid_change():
    panel, changes = _panel()
    assert _align(panel) == [8, 8, 8, 8]
    assert changes == [(0, 8)]


def test_the_inset_already_set_changes_nothing():
    panel, changes = _panel(present=8)
    assert _align(panel) == [8, 8, 8, 8]
    assert changes == []


def test_sliders_not_mapped_change_nothing():
    for name in ("zoom", "opacity"):
        panel, changes = _panel(present=12)
        (panel._zoom_scale if name == "zoom" else panel.layers_box.opacity_scale).mapped = False
        assert _align(panel) == [12, 12, 12, 12]
        assert changes == []


def test_negative_room_gives_no_inset():
    panel, changes = _panel(inset=-30, present=12)
    assert _align(panel) == [0, 0, 0, 0]
    assert changes == [(0, 0)]


def test_a_narrower_and_a_wider_panel_keep_the_inset():
    panel, changes = _panel(present=8)
    for shift in (-120, 200):
        for widget in (panel.control_frame, panel.layers_box.opacity_scale):
            widget.end += shift  # both ends move with the panel; the Zoom slider still answers the old size
        assert _align(panel) == [8, 8, 8, 8]
    assert changes == []


def test_window_closed_in_between_is_quiet():
    panel, changes = _panel()

    def gone():
        raise tk.TclError('bad window path name ".!frame"')

    panel.control_frame.winfo_width = gone
    assert _align(panel) == [0, 0, 0, 0]
    assert changes == []
