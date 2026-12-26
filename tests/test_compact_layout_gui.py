"""The compact layout for large fonts (X11 with Xft), whatever fonts this Tk has.

Runs only with a display and BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

from tkinter import font as tkfont

import pytest

from brkraw_viewer.ui.tabs.viewer import right_panel
from brkraw_viewer.ui.tabs.viewer.layout import compact
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


@pytest.fixture
def dense(monkeypatch):
    monkeypatch.setattr(right_panel, "compact", lambda widget: True)


def test_compact_follows_the_height_of_the_default_font(tk_roots):
    root = tk_roots()
    font = tkfont.Font(root=root, name="TkDefaultFont", exists=True)
    size = font.cget("size")
    x11 = root.tk.call("tk", "windowingsystem") == "x11"
    try:
        font.configure(size=-40)  # pixels
        assert compact(root) is x11
        font.configure(size=-6)
        assert compact(root) is False
    finally:
        font.configure(size=size)


def test_single_layout_slider_takes_the_row_when_compact(dense, gui):
    right = gui.win.tabs.get_tab("Viewer")._tab_instance.right
    layout = right.viewport_layout()

    def span(axis):
        return int(right._axis_boxes[axis].grid_info()["columnspan"])

    layout.set_layout("single")
    gui.root.update()
    assert span(layout.single) == 3
    gui.root.geometry("1920x1080+0+0")  # wide: the three boxes sit side by side
    layout.set_layout("1x3")
    for _ in range(6):
        gui.root.update()
    assert [span(a) for a in "yzx"] == [1, 1, 1]
    assert [int(right._axis_boxes[a].grid_info()["column"]) for a in "yzx"] == [0, 1, 2]


def test_label_column_width_is_measured_from_the_font(tk_roots):
    """Python 3.9 has no ``root`` in ``nametofont``: the fallback width must not be what is used."""
    from tkinter import font as tkfont

    from brkraw_viewer.ui.tabs.viewer import layout

    root = tk_roots()
    font = tkfont.Font(root=root, name="TkDefaultFont", exists=True)
    assert layout.label_minsize(root) == font.measure("0" * layout.LABEL_CHARS)
