"""The plot's axis labels are never cut and never overlap, whatever the default font is.

Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).
"""

from __future__ import annotations

from itertools import combinations
from tkinter import font as tkfont

import pytest

from brkraw_viewer.ui.components.plotter import PlotCanvas, PlotMeta
from test_timecourse_layout_gui import _filled

N = 900
SERIES = {
    "large": [168000.0 + 9.0 * i for i in range(N)],  # around 176000
    "tiny": [-0.000123 - 1e-8 * i for i in range(N)],
    "huge": [1.8e8 + 1e4 * i for i in range(N)],
}
SIZES = pytest.mark.parametrize("size", [None, 14], ids=["default-font", "size-14"])


def _root(tk_roots, size):
    root = tk_roots()
    if size is not None:
        tkfont.nametofont("TkDefaultFont", root=root).configure(size=size)
    root.deiconify()
    return root


def _plot(tk_roots, size, width=420, height=300, capture=False):
    root = _root(tk_roots, size)
    root.geometry(f"{width}x{height}")
    plot = PlotCanvas(root)
    plot.pack(fill="both", expand=True)
    if capture:
        plot.enable_capture(lambda: None)
    root.update()
    return root, plot


def _draw(root, plot, values, **kw):
    kw.setdefault("meta", PlotMeta(x_label="Frame", y_label="Signal"))
    plot.set_lines(list(range(N)), [values], y_fmt=lambda v: f"{v:.1E}", **kw)
    root.update()


def _boxes(plot):
    """(name, box) of every text of the plot and of every widget placed on its canvas."""
    c = plot._canvas
    out = [(c.itemcget(i, "text"), c.bbox(i)) for i in c.find_all() if c.type(i) == "text" and c.itemcget(i, "text")]
    for child in c.place_slaves():
        x, y = child.winfo_x(), child.winfo_y()
        out.append((str(child), (x, y, x + child.winfo_width(), y + child.winfo_height())))
    return out


def _assert_fit(plot):
    c = plot._canvas
    w, h = c.winfo_width(), c.winfo_height()
    boxes = _boxes(plot)
    assert len(boxes) >= 5, boxes
    for name, (x0, y0, x1, y1) in boxes:
        assert x0 >= 0 and y0 >= 0 and x1 <= w and y1 <= h, (name, (x0, y0, x1, y1), (w, h))
    for (na, a), (nb, b) in combinations(boxes, 2):
        apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        assert apart, (na, a, nb, b)


@SIZES
@pytest.mark.parametrize("name", sorted(SERIES))
def test_axis_labels_are_inside_the_canvas_and_apart(tk_roots, size, name):
    root, plot = _plot(tk_roots, size, capture=True)
    _draw(root, plot, SERIES[name])
    _assert_fit(plot)
    assert {"Frame", "Signal"} <= {text for text, _box in _boxes(plot)}


@SIZES
def test_the_y_title_is_rotated_in_its_own_column(tk_roots, size):
    root, plot = _plot(tk_roots, size)
    _draw(root, plot, SERIES["large"])
    c = plot._canvas
    title = next(i for i in c.find_all() if c.type(i) == "text" and c.itemcget(i, "text") == "Signal")
    assert float(c.itemcget(title, "angle")) == 90.0
    assert c.bbox(title)[2] <= min(c.bbox(i)[0] for i in c.find_withtag("ytick"))


@SIZES
def test_labels_fit_with_a_title_and_a_narrow_plot(tk_roots, size):
    root, plot = _plot(tk_roots, size, width=260, height=220, capture=True)
    _draw(root, plot, SERIES["large"], meta=PlotMeta(title="ROI", x_label="Frame", y_label="Mean"))
    _assert_fit(plot)


@SIZES
def test_the_sem_note_and_the_capture_button_touch_no_label(tk_roots, size):
    root = _root(tk_roots, size)
    panel, page = _filled(root, band=True)
    page.set_lines(
        list(range(N)),
        [SERIES["large"]],
        meta=PlotMeta(x_label="Frame", y_label="Signal"),
        band=(SERIES["large"], SERIES["large"]),
        y_fmt=lambda v: f"{v:.1E}",
    )
    root.update()
    root.update()
    assert panel.legend_label.winfo_ismapped() and panel.plot._capture_btn.winfo_ismapped()
    _assert_fit(panel.plot)


@pytest.mark.parametrize("size,width", [(None, 115), (14, 150)], ids=["default-font", "size-14"])
def test_a_plot_too_narrow_for_two_x_ticks_draws_the_first(tk_roots, size, width):
    root, plot = _plot(tk_roots, size, width=width, height=300)
    _draw(root, plot, SERIES["large"])
    _assert_fit(plot)
    c = plot._canvas
    assert [c.itemcget(i, "text") for i in c.find_withtag("xtick")] == ["0"]


@SIZES
@pytest.mark.parametrize("height", [95, 150])
def test_a_y_title_longer_than_a_low_plot_is_shortened_or_left_out(tk_roots, size, height):
    title = "Mean signal intensity of the selected region"
    root, plot = _plot(tk_roots, size, height=height)
    _draw(root, plot, SERIES["large"], meta=PlotMeta(x_label="Frame", y_label=title))
    _assert_fit(plot)
    drawn = [text for text, _box in _boxes(plot) if text.startswith("Mea")]
    assert title not in drawn
    if height == 150:
        assert len(drawn) == 1 and drawn[0].endswith("\u2026"), drawn


def test_click_maps_through_the_drawn_margins(tk_roots):
    root, plot = _plot(tk_roots, 14)
    got = []
    plot.set_on_click(got.append)
    _draw(root, plot, SERIES["large"])
    left, top, right, _bottom = plot._last_plot_bounds
    c = plot._canvas
    border = next(i for i in c.find_all() if c.type(i) == "rectangle")
    assert c.coords(border)[0] == left and c.coords(border)[2] == right
    assert left > 64  # the margin grew with the labels
    for x in (left, right):
        plot._on_click_event(type("E", (), {"x": x, "y": top + 5})())
    assert got == [0.0, float(N - 1)]
