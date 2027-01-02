"""The Labels tab shows its texts whole, plot tick numbers are true, a movie export pauses playback.

Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).
"""

from __future__ import annotations

from tkinter import font as tkfont
from tkinter import ttk

import pytest

from brkraw_viewer.ui.components.plotter import PlotCanvas, PlotMeta, tick_labels
from brkraw_viewer.ui.tabs.viewer.labels_view import PLOT_MIN_WIDTH, SHORT_LEGEND, format_statistic
from brkraw_viewer.ui.windows.label_plot import LEGEND
from test_frame_playback import store  # noqa: F401  (fixture)
from test_paint_tool_gui import _destroy_root, _new_layer, _open_window, _setup_window, gui  # noqa: F401

FONTS = ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont")
FRAMES = 90


@pytest.fixture(params=[9, 13], ids=lambda s: f"font-{s}")
def sized_gui(request, monkeypatch, tmp_path, gui_gate):
    stores = _setup_window(monkeypatch, tmp_path)

    def fonts(ctrl):
        root = ctrl._view.winfo_toplevel()
        for name in FONTS:
            tkfont.nametofont(name, root=root).configure(size=request.param)

    g = _open_window(tmp_path, before_load=fonts)
    try:
        yield g
    finally:
        _destroy_root(g.root)
    for store_ in stores:
        store_.clear()


def _entries():
    out = []
    for value, mean, sd, tsnr in ((1, 187548.2, 867.6731, 216.153), (2, 158728.4, 897.6984, 176.812),
                                  (3, 145123.9, 631.8461, 229.684)):
        out.append({
            "value": value, "color": "#ff0000", "n_voxels": 2592, "mean": [mean + i for i in range(FRAMES)],
            "sd": [sd] * FRAMES, "sem": [5.0] * FRAMES,
            "stats": {"mean": mean, "sd": sd, "tsnr": tsnr},
        })
    return out


def _labels_tab(gui, geometry):
    if geometry:
        gui.root.geometry(geometry)
    _new_layer(gui)
    assert gui.ctrl.plot_labels()
    gui.pump(lambda: False, limit=0.6)
    view = gui.ctrl.label_window()
    view.set_data(_entries(), list(range(FRAMES)), single_frame=False)
    gui.pump(lambda: False, limit=0.6)
    return view


def _inside(widget, view):
    assert widget.winfo_ismapped(), f"{widget} is not shown"
    x = widget.winfo_rootx() - view.winfo_rootx()
    assert x >= 0 and x + widget.winfo_width() <= view.winfo_width(), \
        f"{widget} sticks out of the Labels tab: x {x}, width {widget.winfo_width()}, tab {view.winfo_width()}"


GEOMETRIES = pytest.mark.parametrize("geometry", [None, "1380x640", "1440x940"])


def _check_table(view):
    table = view.table
    style = ttk.Style(table)
    head = tkfont.Font(root=table, name=str(style.lookup("Treeview.Heading", "font") or "TkHeadingFont"), exists=True)
    body = tkfont.Font(root=table, name=str(style.lookup("Treeview", "font") or "TkDefaultFont"), exists=True)
    total = 0
    for col in table["columns"]:
        width = int(table.column(col, "width"))
        total += width
        assert head.measure(table.heading(col, "text")) <= width, f"the heading of column {col} is cut"
        for item in table.get_children():
            assert body.measure(str(table.set(item, col))) <= width, \
                f"a value of column {col} is cut: {table.set(item, col)}"
    if table.winfo_width() < total:  # narrowed beside the plot: the rest is reached with the scroll bar
        assert view.table_xscroll.winfo_ismapped(), "the narrowed table has no horizontal scroll bar"
        _inside(view.table_xscroll, view)
    _inside(table, view)
    _inside(view.export_button, view)


def _check_control_line(gui, view):
    yrange = view.yrange
    for widget in (view._bar, yrange, view.legend):
        assert widget.winfo_reqwidth() <= widget.winfo_width(), f"{widget} is narrower than it asks for"
        _inside(widget, view)
    radios = [*view._mode_radios.values(), yrange.auto_radio, yrange.manual_radio]
    fields = [yrange.min_entry, yrange.max_entry, yrange.apply_button]
    assert not any(w.winfo_ismapped() for w in fields), "Auto shows range fields"

    def whole(widgets):
        for widget in widgets:
            _inside(widget, view)
            assert widget.winfo_width() >= widget.winfo_reqwidth(), f"{widget} is cut in width"
            assert widget.winfo_rooty() + widget.winfo_height() <= view._bar.winfo_rooty() + view._bar.winfo_height(), \
                f"{widget} sticks out below the control line"

    whole(radios)
    assert view.plots()[0].winfo_width() >= PLOT_MIN_WIDTH, "the plot is narrower than its minimum"
    assert view.legend.cget("text") == SHORT_LEGEND, "the legend line is not the short legend"
    assert view.legend_tip.text == LEGEND, "the legend tooltip is not the full legend"
    yrange.manual_radio.invoke()
    gui.pump(lambda: False, limit=0.3)
    whole(radios + fields)
    assert not yrange.set_manual("x", 1), "a wrong range is accepted"  # the refusal text is shown whole as well
    gui.pump(lambda: False, limit=0.3)
    assert yrange.winfo_reqwidth() <= yrange.winfo_width(), "the refusal text of the y range is cut"


@GEOMETRIES
def test_the_table_the_control_line_and_the_legend_are_whole(sized_gui, geometry):
    view = _labels_tab(sized_gui, geometry)
    _check_table(view)
    _check_control_line(sized_gui, view)


def _plot_height(gui, view, manual):
    (view.yrange.set_manual(100000, 200000) if manual else view.yrange.set_auto())
    gui.pump(lambda: False, limit=0.5)
    return view.plots()[0].winfo_height()


# Least plot heights in px as (Auto, Manual). Measured at 0cffca3, where the space does not allow more:
# font 10, smallest window: Manual 87; font 13: 1310x900 Manual 114, 1380x640 Auto 115, smallest window
# Auto 75. At b3be1b7 font 13 Manual had 52 px at 1380x640 and 12 px at the smallest window (1200x600).
# The desk accepts these: the user can drag the panel higher there. Font 13 Manual at the smallest window
# is not tested (None): at 12 px there is no room for the range fields and the plot; Auto keeps 75 px.
SMALL_FONT_HEIGHTS = {"1310x900": (150, 120), "1380x640": (150, 120), "smallest": (60, 40)}
LARGE_FONT_HEIGHTS = {"1310x900": (150, 110), "1380x640": (110, 45), "smallest": (60, None)}


@pytest.mark.parametrize("geometry", ["1310x900", "1380x640", "smallest"])
def test_the_plot_keeps_its_height(sized_gui, geometry):
    size = tkfont.nametofont("TkDefaultFont", root=sized_gui.root).cget("size")
    least = (LARGE_FONT_HEIGHTS if size == 13 else SMALL_FONT_HEIGHTS)[geometry]
    if geometry == "smallest":
        geometry = "{}x{}".format(*sized_gui.root.minsize())
    view = _labels_tab(sized_gui, geometry)
    for manual in (False, True):
        if least[manual] is None:
            continue
        height = _plot_height(sized_gui, view, manual)
        assert height >= least[manual], (size, geometry, manual, height)


def test_the_plot_is_190_px_high_at_1440x940(gui):
    view = _labels_tab(gui, "1440x940")
    assert _plot_height(gui, view, False) >= 190


def test_table_numbers_have_few_digits():
    assert format_statistic("mean", 187548.2) == "187550"
    assert format_statistic("sd", 867.6731) == "867.67"
    assert format_statistic("tsnr", 216.153) == "216.2"
    assert format_statistic("mean", 0.0) == "0"
    assert format_statistic("sd", 1.234567e-06) == "1.2346E-06"
    assert format_statistic("tsnr", None) == "-"


RANGES = [(141000.0, 189000.0), (0.0, 1.0), (1e-6, 3e-6), (-5.0, 5.0)]


def _assert_true_ticks(texts, lo, hi):
    step = (hi - lo) / (len(texts) - 1)
    for i, text in enumerate(texts):
        assert abs(float(text) - (lo + step * i)) <= 0.05 * step, texts
    assert len({len(t.partition("E")[0].partition(".")[2]) for t in texts}) == 1, texts


@pytest.mark.parametrize("lo,hi", RANGES)
@pytest.mark.parametrize("fmt", [None, lambda v: f"{v:.1E}"], ids=["plain", "exponent"])
def test_tick_numbers_are_true_to_their_position(lo, hi, fmt):
    for n in (1, 2, 3, 4):
        _assert_true_ticks(tick_labels([lo + (hi - lo) * j / n for j in range(n + 1)], fmt), lo, hi)


@pytest.mark.parametrize("lo,hi", RANGES)
def test_the_plot_draws_true_tick_numbers(tk_roots, lo, hi):
    root = tk_roots()
    root.deiconify()
    root.geometry("420x300")
    plot = PlotCanvas(root)
    plot.pack(fill="both", expand=True)
    plot.set_lines([0, 1], [[lo, hi]], meta=PlotMeta(x_label="Frame"), y_fmt=lambda v: f"{v:.1E}", ylim=(lo, hi))
    root.update()
    c = plot._canvas
    _assert_true_ticks([c.itemcget(i, "text") for i in c.find_withtag("ytick")], lo, hi)


def test_export_movie_pauses_the_playback(store, gui, tmp_path):  # noqa: F811
    player = gui.right._player
    gui.right.play_button.invoke()
    assert player.playing
    assert gui.ctrl.viewer_api.movie.export(tmp_path / "m.png", view="xy", axis="frame") == 3
    assert not player.playing
