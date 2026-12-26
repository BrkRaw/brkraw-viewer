"""The three layout icons are centered in equal-sized buttons (WI-0658)."""

from __future__ import annotations

import tkinter as tk

import pytest

from brkraw_viewer.ui.tabs.viewer import viewport_layout as vl


@pytest.fixture()
def toggles(gui_gate):
    root = tk.Tk()
    t = vl.LayoutToggles(root, on_select=lambda _k: None)
    t.pack()
    root.update_idletasks()
    yield t
    root.destroy()


def test_icons_centered_and_sizes_stable(toggles):
    base = None
    for sel in vl.LAYOUTS + (vl.LAYOUT_2X2,):
        toggles.select(sel)
        toggles.update_idletasks()
        row = (toggles.winfo_reqwidth(), toggles.winfo_reqheight())
        if base is None:
            base = row
        assert row == base
        for cv in toggles.buttons.values():
            w, h = cv.winfo_reqwidth(), cv.winfo_reqheight()
            assert (w, h) == (25, 21)
            thick = int(cv.cget("highlightthickness"))
            assert (int(cv.cget("width")) + 2 * thick, int(cv.cget("height")) + 2 * thick) == (25, 21)
            items = [cv.coords(i) for i in cv.find_all()]
            assert items
            x0 = min(c[0] for c in items)
            y0 = min(c[1] for c in items)
            x1 = max(c[2] for c in items)
            y1 = max(c[3] for c in items)
            assert (x1 - x0 + 1, y1 - y0 + 1) == (17, 13)
            assert x0 == w - 1 - x1 == 4
            assert y0 == h - 1 - y1 == 4


def test_mosaic_is_one_shared_grid():
    boxes = vl.icon_boxes(vl.LAYOUT_MOSAIC)
    assert len(boxes) == 12
    assert {b[0] for b in boxes} | {b[2] for b in boxes} == {4, 8, 12, 16, 20}
