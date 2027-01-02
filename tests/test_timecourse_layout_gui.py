"""Viewer 0.6.0b3: the Timecourse panel keeps plot, statistics, Y axis and Export CSV in one column (T1 to T7).

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1; each destroys its Tk root.
"""

from __future__ import annotations

from tkinter import ttk

from brkraw_viewer.ui.tabs.viewer.timecourse_panel import (
    STAT_TIPS,
    TimecoursePanel,
    format_stat_value,
    parse_stat_line,
)
from test_timecourse_tabs_gui import _panel, _walk
from test_viewer_b3_ui_gui import tk_root  # noqa: F401  (fixture)

STATS = (
    "n voxels: 77\ntemporal mean: 169961.4\ntemporal SD: 1179.83\nmin (of mean): 166769\n"
    "max (of mean): 173702\ntSNR: 144.1"
)


def _filled(root, width=900, height=420, text=STATS, band=False):
    panel = _panel(root, width=width, height=height)
    panel.unfold()
    page = panel.voxel
    ys = [[10.0, 20.0, 30.0, 25.0]]
    page.set_lines([0, 1, 2, 3], ys, band=([9.0] * 4, [31.0] * 4) if band else None)
    page.set_panel(text)
    root.update()
    root.update()
    return panel, page


# ----- T1 -----


def test_t1_plot_takes_the_whole_body_height_and_half_of_the_width(tk_root):
    panel, _page = _filled(tk_root)
    assert abs(panel.plot.winfo_height() - panel.body.winfo_height()) <= 2
    assert abs(panel.plot.winfo_rooty() - panel.body.winfo_rooty()) <= 2
    assert panel.plot.winfo_width() * 2 >= panel.body.winfo_width()
    assert panel.bar.winfo_rootx() >= panel.plot.winfo_rootx() + panel.plot.winfo_width() - 2


# ----- T2 -----


def test_t2_format_and_parse_of_statistic_values():
    assert format_stat_value("169961") == "169,961"
    assert format_stat_value("1.23457e+06") == "1,234,570"
    assert format_stat_value("1179.83") == "1,179.83"
    assert format_stat_value("0.123456789") == "0.123457"
    assert format_stat_value("-") == "-" and format_stat_value("4 to 5") == "4 to 5"
    assert parse_stat_line("temporal mean: 169961.4") == ("Mean", "169,961")
    assert parse_stat_line("min (of mean): 3") == ("Min", "3")
    assert parse_stat_line("frames: 10 of 20 available (statistics use the available frames)") is None
    assert parse_stat_line("just a sentence") is None


def test_t2_names_left_numbers_right_aligned_with_separators(tk_root):
    panel, _page = _filled(tk_root)
    names = [str(n.cget("text")) for n, _v in panel._stat_cells]
    values = [str(v.cget("text")) for _n, v in panel._stat_cells]
    assert names == ["Voxels", "Mean", "SD", "Min", "Max", "tSNR"]
    assert values == ["77", "169,961", "1,179.83", "166,769", "173,702", "144.1"]
    rights = {v.winfo_rootx() + v.winfo_width() for _n, v in panel._stat_cells}
    assert len(rights) == 1  # right-aligned column
    assert all(str(n.cget("anchor")) == "w" for n, _v in panel._stat_cells)
    assert all(str(v.grid_info()["sticky"]) == "e" for _n, v in panel._stat_cells)
    assert {"Voxels", "Mean", "SD", "Min", "Max", "tSNR"} <= set(STAT_TIPS)
    assert "temporal mean" in STAT_TIPS["Mean"].lower() and "tSNR" in STAT_TIPS


def test_t2_a_line_that_is_not_name_value_spans_both_columns(tk_root):
    panel, page = _filled(tk_root)
    page.set_panel("n voxels: 5\nframes: 10 of 20 available (statistics use the available frames)")
    tk_root.update()
    assert [str(n.cget("text")) for n, _v in panel._stat_cells] == ["Voxels"]
    assert len(panel._free_labels) == 1
    assert "frames: 10 of 20" in str(panel._free_labels[0].cget("text"))
    assert int(panel._free_labels[0].grid_info()["columnspan"]) == 2
    assert panel.panel_var.get().startswith("n voxels: 5")  # the page API keeps the raw text


# ----- T3 -----


def _focus(root, widget):
    root.focus_force()
    widget.focus_force()
    root.update()


def test_t3_auto_shows_the_range_disabled_manual_applies_on_return_and_focus_out(tk_root):
    panel, _page = _filled(tk_root)
    y = panel.yrange
    assert not any(isinstance(w, ttk.Button) and str(w.cget("text")) == "Apply" for w in _walk(y))
    assert y.ylim is None and str(y.combo.get()) == "Auto"
    assert (y.min_var.get(), y.max_var.get()) == ("10", "30")
    assert str(y.min_entry.cget("state")) == "disabled" and str(y.max_entry.cget("state")) == "disabled"
    y.combo.set("Manual")
    y.combo.event_generate("<<ComboboxSelected>>")
    tk_root.update()
    assert str(y.min_entry.cget("state")) == "normal" and str(y.max_entry.cget("state")) == "normal"
    assert y.ylim == (10.0, 30.0) and panel.plot._ylim == (10.0, 30.0)  # starts with the range in use
    _focus(tk_root, y.min_entry)
    y.min_var.set("0")
    y.min_entry.event_generate("<Return>")
    tk_root.update()
    assert y.ylim == (0.0, 30.0) and panel.plot._ylim == (0.0, 30.0)
    y.max_var.set("50")
    y.max_entry.event_generate("<FocusOut>")
    tk_root.update()
    assert y.ylim == (0.0, 50.0) and panel.plot._ylim == (0.0, 50.0)
    for lo, hi in (("abc", "50"), ("60", "50")):
        _focus(tk_root, y.min_entry)
        y.min_var.set(lo)
        y.max_var.set(hi)
        y.min_entry.event_generate("<Return>")
        tk_root.update()
        assert y.ylim == (0.0, 50.0) and y.message_var.get()  # refused and marked
        assert str(y.min_entry.cget("style")) == "YBad.TEntry"
    y.combo.set("Auto")
    y.combo.event_generate("<<ComboboxSelected>>")
    tk_root.update()
    assert y.ylim is None and panel.plot._ylim is None
    assert str(y.min_entry.cget("state")) == "disabled" and (y.min_var.get(), y.max_var.get()) == ("10", "30")


def test_t3_the_page_api_still_sets_the_range(tk_root):
    panel, page = _filled(tk_root)
    assert page.yrange.set_manual(0, 100) and panel.plot._ylim == (0.0, 100.0)
    assert not page.yrange.set_manual("x", 3)
    page.yrange.set_auto()
    assert page.yrange.ylim is None and panel.plot._ylim is None


# ----- T4 -----


def test_t4_mean_sem_stands_small_at_the_lower_right_only_with_a_band(tk_root):
    panel, page = _filled(tk_root, band=False)
    assert not panel.legend_label.winfo_ismapped()
    page.set_lines([0, 1, 2, 3], [[10.0, 20.0, 30.0, 25.0]], band=([9.0] * 4, [31.0] * 4))
    tk_root.update()
    tk_root.update()
    lab = panel.legend_label
    assert lab.winfo_ismapped() and "\u00b1" in panel.legend_var.get() and "SEM" in panel.legend_var.get()
    assert "1 SEM" in panel._legend_tip.text()  # the formula is the tooltip
    canvas = panel.plot._canvas
    assert lab.winfo_x() + lab.winfo_width() <= canvas.winfo_width()
    assert lab.winfo_y() + lab.winfo_height() <= canvas.winfo_height()
    btn = panel.plot._capture_btn
    assert btn is not None and lab.winfo_x() + lab.winfo_width() <= btn.winfo_x() + 1  # left of the screenshot icon
    page.set_lines([0, 1, 2, 3], [[10.0, 20.0, 30.0, 25.0]])
    tk_root.update()
    assert not lab.winfo_ismapped()


# ----- T5 -----


def test_t5_export_sits_under_the_y_axis_as_wide_as_the_column(tk_root):
    panel, _page = _filled(tk_root)
    ex, y = panel.export_button, panel.yrange
    assert y.master is panel.bar, "the Y axis control is not in the column beside the plot"
    assert ex.master is panel.bar and ex.winfo_rooty() >= y.winfo_rooty() + y.winfo_height() - 1
    assert abs(ex.winfo_width() - y.winfo_width()) <= 2
    assert str(ex.cget("state")) == "disabled"  # the page has no export
    calls = []
    panel.add_roi("R1", label="ROI1", color="#ff0000", on_export=lambda: calls.append(1))
    panel.select("R1", notify=False)
    tk_root.update()
    assert str(ex.cget("state")) == "normal"
    ex.invoke()
    assert calls == [1]


# ----- T6 -----


def _set_body_height(root, panel, width, target_body_h):
    delta = panel.body.winfo_height() - target_body_h
    root.geometry(f"{width}x{root.winfo_height() - delta}+0+0")
    root.update()
    root.update()


def _nothing_cut(panel):
    body_bottom = panel.body.winfo_rooty() + panel.body.winfo_height()
    for w in (panel.export_button, panel.yrange):
        assert w.winfo_rooty() + w.winfo_height() <= body_bottom + 1, f"{w} is cut"
    for n, v in panel._stat_cells:
        if n.winfo_ismapped():
            assert n.winfo_rooty() + n.winfo_height() <= panel.yrange.winfo_rooty() + 1, "a statistic row is cut"


def test_t6_enough_height_keeps_one_column(tk_root):
    panel, _page = _filled(tk_root, width=900, height=520)
    assert not panel.stats_compact()
    assert panel.stats_rows_shown() == 6
    assert len({int(n.grid_info()["row"]) for n, _v in panel._stat_cells}) == 6
    _nothing_cut(panel)


def test_t6_low_and_wide_gives_two_pairs_of_columns_and_back(tk_root):
    panel, _page = _filled(tk_root, width=900, height=520)
    row_h = panel._stat_cells[0][0].winfo_reqheight()
    _set_body_height(tk_root, panel, 900, int(panel.bar.winfo_reqheight()) - 2 * row_h)
    assert panel.stats_compact()
    assert panel.stats_rows_shown() == 6
    rows = {int(n.grid_info()["row"]) for n, _v in panel._stat_cells}
    cols = {int(n.grid_info()["column"]) for n, _v in panel._stat_cells}
    assert rows == {0, 1, 2} and len(cols) == 2
    _nothing_cut(panel)
    assert panel.plot.winfo_width() * 2 >= panel.body.winfo_width()
    tk_root.geometry("900x520+0+0")
    tk_root.update()
    tk_root.update()
    assert not panel.stats_compact()
    assert panel.stats_rows_shown() == 6
    assert len({int(n.grid_info()["row"]) for n, _v in panel._stat_cells}) == 6


def test_t6_low_and_narrow_shows_whole_rows_in_order_with_a_full_tooltip(tk_root):
    panel, _page = _filled(tk_root, width=420, height=520)
    row_h = panel._stat_cells[0][0].winfo_reqheight()
    _set_body_height(tk_root, panel, 420, int(panel.bar.winfo_reqheight()) - 2 * row_h - 2)
    assert not panel.stats_compact()
    shown = panel.stats_rows_shown()
    assert 0 < shown < 6
    mapped = [n.cget("text") for n, _v in panel._stat_cells if n.winfo_ismapped()]
    assert mapped == ["Voxels", "Mean", "SD", "Min", "Max", "tSNR"][:shown]
    _nothing_cut(panel)
    tip = panel._stats_tip_text
    for name in ("Voxels", "Mean", "SD", "Min", "Max", "tSNR"):
        assert name in tip
    tk_root.geometry("420x520+0+0")
    tk_root.update()
    tk_root.update()
    assert panel.stats_rows_shown() == 6
    assert panel._stats_tip_text == ""


def test_stats_are_not_rebuilt_when_the_text_is_the_same_and_updated_in_place(tk_root):
    panel, page = _filled(tk_root)
    cells = list(panel._stat_cells)
    page.set_panel(STATS)
    tk_root.update()
    assert all(a is b for a, b in zip(cells, panel._stat_cells))
    page.set_panel(STATS.replace("169961.4", "170000.2"))
    tk_root.update()
    assert all(a[0] is b[0] and a[1] is b[1] for a, b in zip(cells, panel._stat_cells))
    assert cells[1][1].cget("text") == "170,000"


# ----- T7 -----


def _hidden_keys(panel):
    return [k for k in ["voxel"] + panel.roi_keys() if str(panel.tabs.tab(panel._tabs[k]["frame"], "state")) == "hidden"]


def test_t7_three_rois_need_no_button(tk_root):
    panel = _panel(tk_root, width=700)
    for n in range(1, 4):
        panel.add_roi(f"R{n}", label=f"ROI{n}", color="#ff0000")
    panel.unfold()
    tk_root.update()
    tk_root.update()
    assert panel.hidden_tabs() == 0 and not panel.more_button.winfo_ismapped()


def test_t7_many_rois_show_the_hidden_count_and_a_menu_that_selects(tk_root):
    panel = _panel(tk_root, width=420)
    pages = {}
    for n in range(1, 26):
        pages[f"R{n}"] = panel.add_roi(f"R{n}", label=f"ROI{n}", color="#ff0000")
    panel.unfold()
    tk_root.update()
    tk_root.update()
    hidden = _hidden_keys(panel)
    assert hidden and panel.more_button.winfo_ismapped()
    assert str(panel.more_button.cget("text")) == f"\u25be {len(hidden)}" and panel.hidden_tabs() == len(hidden)
    menu = panel.more_menu
    assert int(menu.index("end")) + 1 == 26  # Voxel and 25 ROIs
    keys = ["voxel"] + panel.roi_keys()
    assert [menu.entrycget(i, "label") for i in range(26)] == ["Voxel"] + [f"ROI{n}" for n in range(1, 26)]
    assert panel._more_choice.get() == panel.current  # the present one is marked
    # "+" stays reachable, left of the button
    plus = int(panel.tabs.index(panel._plus_frame))
    xs = [x for x in range(panel.tabs.winfo_width()) if panel._index_at(x, 8) == plus]
    assert xs and max(xs) < panel.more_button.winfo_x()
    # choose a hidden one: its tab shows, and its plot
    key = hidden[-1] if hidden[-1] != "voxel" else hidden[0]
    pages[key].set_lines([0, 1, 2], [[5.0, 6.0, 7.0]])
    menu.invoke(keys.index(key))
    tk_root.update()
    tk_root.update()
    assert panel.current == key and key not in _hidden_keys(panel)
    assert panel.tab_box(key) is not None
    assert panel.plot._mode == "lines" and [list(y) for y in panel.plot._ys] == [[5.0, 6.0, 7.0]]
    assert panel._more_choice.get() == key


def test_t7_a_menu_taller_than_the_screen_breaks_into_columns(tk_root):
    panel = _panel(tk_root, width=420)
    for n in range(1, 41):
        panel.add_roi(f"R{n}", label=f"ROI{n}", color="#ff0000")
    panel.unfold()
    tk_root.update()
    panel.winfo_screenheight = lambda: 300  # type: ignore[method-assign]
    panel._rebuild_more()
    menu = panel.more_menu
    assert int(menu.index("end")) + 1 == 41
    assert any(int(menu.entrycget(i, "columnbreak")) == 1 for i in range(41))
