"""Viewer 0.6.0b3 U1, U2 and U3: timecourse panel layout, plot ticks and the ROI tool box.

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1; each destroys its Tk root.

- U1 the statistics column sits to the right of the plot (Export CSV in it); the first unfold gives the
  plot at least 160 px in a 1440x900 window; a narrow body keeps the plot at half of its width
- U2 y tick labels do not overlap and are distinct; a frame axis shows whole frames
- U3 the ROI toggle shows the word ROI and is visibly pressed; the list cells hold the whole mean
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import pytest

from brkraw_viewer.ui.components.plotter import PlotCanvas, PlotMeta, distinct_labels, whole_frame_ticks
from brkraw_viewer.ui.tabs.viewer.timecourse_panel import TimecoursePanel
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_windows_gui import _drag


@pytest.fixture
def tk_root(gui_gate):
    root = tk.Tk()
    try:
        yield root
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
        if getattr(tk, "_default_root", None) is root:
            tk._default_root = None


# ----- U1 -----


def test_statistics_column_is_right_of_the_plot_and_the_plot_has_the_body_height(tk_root):
    panel = TimecoursePanel(tk_root)
    panel.pack(fill="both", expand=True)
    tk_root.geometry("900x400")
    panel.unfold()
    page = panel.voxel
    page.set_lines([0, 1, 2], [[1.0, 2.0, 3.0]])
    page.set_panel("n voxels: 1\ntemporal mean: 2\ntemporal SD: 1")
    tk_root.update()
    assert panel.bar.winfo_rootx() >= panel.plot.winfo_rootx() + panel.plot.winfo_width()
    assert panel.export_button.master is panel.bar
    # nothing stands above or under the plot: it takes the whole body height
    assert abs(panel.plot.winfo_height() - panel.body.winfo_height()) <= 2
    assert panel.yrange.master is panel.bar


def test_narrow_body_keeps_half_of_the_width_for_the_plot(tk_root):
    panel = TimecoursePanel(tk_root)
    panel.pack(fill="both", expand=True)
    tk_root.geometry("320x300")
    panel.unfold()
    panel.voxel.set_lines([0, 1, 2], [[1.0, 2.0, 3.0]])
    panel.voxel.set_panel("n voxels: 12345\ntemporal mean: 123456.789\ntemporal SD: 1.5\nmin: 1\nmax: 2\ntSNR: 3")
    tk_root.update()
    assert panel.plot.winfo_width() * 2 >= panel.body.winfo_width()


def test_first_unfold_gives_the_plot_160_px_in_a_1440x900_window(gui):
    gui.root.geometry("1440x900+0+0")
    assert gui.pump(lambda: all(v._render_state is not None for v in gui.views.values()))
    _drag(gui)  # the first ROI unfolds the Timecourse panel
    panel = gui.right.timecourse
    assert not panel.folded
    gui.pump(lambda: all(v._render_state is not None for v in gui.views.values()))
    gui.pump(lambda: panel.plot.winfo_height() >= 160)
    assert panel.plot.winfo_height() >= 160, (
        f"plot {panel.plot.winfo_width()}x{panel.plot.winfo_height()} px (need height >= 160)"
    )
    assert all(v.winfo_height() > 100 for v in gui.views.values())  # the slice views stay usable
    # the chosen height survives a fold and an unfold
    gui.right._split.sashpos(0, gui.right._split.winfo_height() - 340)
    gui.root.update()
    panel.fold()
    gui.root.update()
    panel.unfold()
    gui.root.update()
    assert abs((gui.right._split.winfo_height() - gui.right._split.sashpos(0)) - 340) <= 3


# ----- U2 -----


def test_distinct_labels_show_more_digits_when_two_values_collide():
    fmt = lambda v: f"{v:.1E}"  # noqa: E731
    values = [168460.0, 168900.0, 176830.0]
    assert len(set(fmt(v) for v in values)) < 3  # 0.6.0b2 printed two of them alike
    labels = distinct_labels(values, fmt)
    assert len(set(labels)) == 3
    assert distinct_labels([1.0, 2.0], fmt) == ["1.0E+00", "2.0E+00"]  # no collision: the format is kept


def test_whole_frame_ticks_are_integers_without_repeats():
    ticks = whole_frame_ticks(0.0, 899.0, 4)
    assert all(float(t).is_integer() for t in ticks) and len(ticks) == len(set(ticks))
    assert whole_frame_ticks(0.0, 2.0, 4) == [0.0, 1.0, 2.0]


def _tick_texts(canvas, side):
    out = []
    for item in canvas._canvas.find_all():
        if canvas._canvas.type(item) != "text":
            continue
        anchor = canvas._canvas.itemcget(item, "anchor")
        if anchor == side:
            out.append((item, canvas._canvas.itemcget(item, "text")))
    return out


def test_plot_y_ticks_do_not_overlap_and_are_distinct(tk_root):
    plot = PlotCanvas(tk_root)
    plot.pack(fill="both", expand=True)
    tk_root.geometry("500x110")
    values = [168460.0 + i * 50 for i in range(40)]
    plot.set_lines(
        list(range(40)), [values], meta=PlotMeta(x_label="Frame"), y_fmt=lambda v: f"{v:.1E}", ylim=(168460.0, 176830.0)
    )
    tk_root.update()
    plot._do_redraw()
    tk_root.update()
    c = plot._canvas
    ys = [(c.bbox(i), t) for i, t in _tick_texts(plot, "e")]
    ys = [(b, t) for b, t in ys if b is not None and not t == ""]
    labels = [t for _b, t in ys]
    assert len(set(labels)) == len(labels)
    boxes = sorted((b for b, _t in ys), key=lambda b: b[1])
    for upper, lower in zip(boxes, boxes[1:]):
        assert upper[3] <= lower[1], "y tick labels overlap"


def test_frame_axis_x_ticks_are_whole_frames(tk_root):
    plot = PlotCanvas(tk_root)
    plot.pack(fill="both", expand=True)
    tk_root.geometry("500x300")
    plot.set_lines(list(range(900)), [[float(i) for i in range(900)]], meta=PlotMeta(x_label="Frame"))
    tk_root.update()
    plot._do_redraw()
    tk_root.update()
    texts = [t for _i, t in _tick_texts(plot, "n") if t]
    assert texts and all(t.lstrip("-").isdigit() for t in texts), texts


def test_other_x_axes_keep_their_format(tk_root):
    plot = PlotCanvas(tk_root)
    plot.pack(fill="both", expand=True)
    tk_root.geometry("500x300")
    plot.set_lines([0.0, 0.5, 1.0, 1.5], [[1.0, 2.0, 3.0, 4.0]], meta=PlotMeta(x_label="Time (s)"))
    tk_root.update()
    plot._do_redraw()
    tk_root.update()
    texts = [t for _i, t in _tick_texts(plot, "n") if t]
    assert "0.5" in texts or "0.375" in texts, texts


# ----- U3 -----


def test_roi_toggle_shows_the_word_roi_and_looks_pressed_when_on(gui):
    box = gui.box
    btn = box.tool_buttons["square"]
    assert str(btn.cget("text")) == "ROI" and str(btn.cget("compound")) == "left"
    gui.root.update()
    assert not btn.instate(["selected"])
    btn.invoke()
    gui.root.update()
    assert btn.instate(["selected"]) and box.mode == "selection"
    style = ttk.Style(box)
    name = str(btn.cget("style"))
    assert str(style.lookup(name, "relief", ["selected"])) == "sunken"
    assert str(style.lookup(name, "background", ["selected"])) not in ("", str(style.lookup(name, "background")))


def _tol(text):
    """Relative tolerance of the digits shown: one unit of the last significant digit."""
    mant = text.lower().split("e")[0].lstrip("-")
    digits = len(mant.replace(".", "").lstrip("0")) or 1
    return 10.0 ** (1 - digits)


def test_fmt_mean_shows_most_digits_that_fit_nine_characters():
    from brkraw_viewer.ui.tabs.viewer.roi_tool_box import _fmt_mean

    assert _fmt_mean(169243.4) == "169243"
    assert _fmt_mean(-169243.4) == "-169243"
    assert _fmt_mean(-1234.5678) == "-1234.57"
    assert _fmt_mean(-0.000123457) == "-0.000123"
    assert _fmt_mean(-1234567.0) == "-1.23e+06"
    assert _fmt_mean(1.23457e-05) == "1.235e-05"
    assert _fmt_mean(0.0) == "0"
    assert _fmt_mean(None) == "-"
    assert _fmt_mean(float("nan")) == "nan"
    assert _fmt_mean(float("inf")) == "inf" and _fmt_mean(float("-inf")) == "-inf"
    for v in (169243.4, -169243.4, -0.000123457, -1234567.0, 1.23457e-05, 123456.7, -9.99999e-10):
        assert len(_fmt_mean(v)) <= 9


def test_roi_list_cells_hold_only_the_numbers_and_columns_fit_six_digits(gui):
    box = gui.box
    box.set_roi_list([("R1", "#ff0000", "square", 84, 169243.4)], "R1")
    gui.root.update()
    assert box.tree.item("R1", "values") == ("R1", "square", "84", "169243")
    for mean in (-1234567.0, 1.23457e-05, -0.000123457, 123456.7):
        box.set_roi_list([("R1", "#ff0000", "square", 84, mean)], "R1")
        gui.root.update()
        text = str(box.tree.item("R1", "values")[3])
        assert "mean=" not in text and float(text) == pytest.approx(mean, rel=_tol(text))
        name = str(ttk.Style(box).lookup("Treeview", "font") or "TkDefaultFont")
        from tkinter import font as tkfont

        try:
            font = tkfont.Font(root=box, name=name, exists=True)
        except tk.TclError:
            font = tkfont.Font(root=box, name="TkDefaultFont", exists=True)
        assert int(box.tree.column("mean", "width")) >= font.measure(text)
        assert int(box.tree.column("mean", "minwidth")) >= font.measure(text)


def test_roi_list_fits_the_default_side_panel_width_without_scrolling(gui):
    from tkinter import font as tkfont

    gui.root.geometry("1440x900+0+0")
    gui.root.update()
    box = gui.box
    box.set_roi_list(
        [("R1", "#ff0000", "ellipse", 84, 169243.4), ("R2", "#00ff00", "square", 12345, -1234567.0)], "R1"
    )
    gui.pump(lambda: True)
    gui.root.update()
    right = gui.box
    while not hasattr(right, "_hscroll"):  # the tab's top panel: the parent chain of the ROI box
        right = right.master
    canvas, inner = right._canvas, right._inner
    assert int(inner.winfo_reqwidth()) <= int(canvas.winfo_width()), (
        f"content needs {inner.winfo_reqwidth()} px, canvas shows {canvas.winfo_width()} px"
    )
    assert not right._hscroll.winfo_ismapped()
    font = tkfont.Font(root=box, name=str(ttk.Style(box).lookup("Treeview", "font") or "TkDefaultFont"), exists=True)
    for iid in box.tree.get_children():
        for col, text in zip(("id", "shape", "n", "mean"), box.tree.item(iid, "values")):
            assert font.measure(str(text)) <= int(box.tree.column(col, "width")), (col, text)
    style = ttk.Style(box)
    hfont = tkfont.Font(root=box, name=str(style.lookup("Treeview.Heading", "font") or "TkDefaultFont"), exists=True)
    for col in ("#0", "id", "shape", "n", "mean"):
        head = str(box.tree.heading(col, "text"))
        assert hfont.measure(head) <= int(box.tree.column(col, "width")), (col, head)
    assert str(box.tree.heading("mean", "text")) == "Mean" and str(box.tree.heading("n", "text")) == "Voxels"
