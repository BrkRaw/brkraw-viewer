"""GUI test of the label plot (notes/specs/viewer-roi-ux.md Section F) as the "Labels" tab of the Timecourse panel.

Same set-up as tests/test_paint_tool_gui.py; runs only with a display and ``BRKRAW_VIEWER_SMOKE=1``.

- the tab appears when a label layer exists and goes with the last one; there is no separate window
- F1 Plot in Drawing mode selects the Labels tab; the value read-out stays the crosshair value
- F2 entering Drawing keeps the ROIs and their tabs
- F3 one trace per label > 0, colour from the layer's colour table
- F4 Overlay / Stack toggle, kept across refreshes
- F5 per-label on/off list; labels on the image stay
- F6 statistics table (label, n, mean, SD, tSNR) and CSV of the checked labels
- F7 refresh after a stroke ends (debounced); new labels appear, emptied labels disappear
- F8 3D data: statistics table only
"""

from __future__ import annotations

from itertools import combinations
from tkinter import font as tkfont

import numpy as np
import pytest

from brkraw_viewer.app.controller.viewer import _LABEL_PALETTE
from brkraw_viewer.ui.tabs.viewer.labels_view import LabelsView
from test_plot_labels_fit import _boxes
from test_paint_tool_gui import PHANTOM, _new_layer, gui  # noqa: F401  (fixture)


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


def _open(gui, labels=((1, (slice(0, 4), slice(0, 4), slice(0, 2))), (2, (slice(10, 14), slice(10, 14), slice(2, 4))))):
    lid, data = _new_layer(gui)
    for value, sl in labels:
        data[sl] = value
    gui.box.all_tool_buttons["brush"].invoke()
    gui.root.update()
    assert str(gui.box.segment.plot_button.cget("state")) == "normal"  # the label Plot is in the Segment tool
    gui.box.segment.plot_button.invoke()
    gui.root.update()
    gui.pump(lambda: False, limit=0.4)  # the panel unfolded: let the viewports settle
    win = gui.ctrl.label_window()
    assert win is not None and win.shown
    return lid, data, win


def _drag_roi(gui):
    gui.roi("square")
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)


def _tab_titles(panel):
    return [panel.tabs.tab(t, "text") for t in panel.tabs.tabs()]


def test_tab_appears_with_a_label_layer_and_goes_with_it(gui):
    panel = gui.right.timecourse
    assert "Labels" not in _tab_titles(panel) and gui.ctrl.label_window() is None
    lid, _data = _new_layer(gui)
    gui.root.update()
    assert _tab_titles(panel) == ["Voxel", "Labels", "+"]
    assert panel.folded and panel.current == "voxel"  # the tab alone neither unfolds nor selects
    assert panel.roi_keys() == []
    assert gui.ctrl._remove_layer(lid)
    gui.root.update()
    assert _tab_titles(panel) == ["Voxel", "+"] and gui.ctrl.label_window() is None


def test_plot_in_drawing_selects_the_labels_tab_with_a_trace_per_label(gui):
    crosshair = gui.idx()
    panel = gui.right.timecourse
    lid, data, win = _open(gui)
    assert gui.idx() == crosshair  # F1
    assert not panel.folded and panel.current == "labels"
    assert win.winfo_toplevel() is gui.win.winfo_toplevel()  # in the main window, no window of its own
    assert [r["value"] for r in win.list_rows()] == [1, 2]
    assert [r["n"] for r in win.list_rows()] == [int((data == 1).sum()), int((data == 2).sum())]
    assert [r["colour"] for r in win.list_rows()] == [_hex(_LABEL_PALETTE[0]), _hex(_LABEL_PALETTE[1])]  # F3
    assert len(win.plots()) == 1 and len(win.plots()[0]._ys) == 2
    assert [tuple(r)[0] for r in win.table_rows()] == ["1", "2"]
    assert [win.table.heading(c, "text") for c in win.table["columns"]] == ["Label", "n voxels", "Mean", "SD", "tSNR"]
    gui.box.segment.plot_button.invoke()  # Plot again: the same tab
    gui.root.update()
    assert gui.ctrl.label_window() is win
    panel.select("voxel")
    gui.root.update()
    assert not win.shown and panel.body.winfo_manager() == "place"
    panel.select("labels")
    gui.root.update()
    assert win.shown and panel.body.winfo_manager() == ""  # the shared plot makes way for the tab


def test_selecting_the_tab_draws_it(gui):
    lid, data = _new_layer(gui)
    data[0:4, 0:4, 0:2] = 1
    panel = gui.right.timecourse
    gui.root.update()
    panel.unfold()
    panel.select("labels")
    gui.root.update()
    assert [r["value"] for r in gui.ctrl.label_window().list_rows()] == [1]


def test_custom_colour_of_a_label_is_used(gui):
    lid, data = _new_layer(gui)
    data[0:4, 0:4, 0:2] = 1
    assert gui.ctrl.on_viewer_paint_color((10, 20, 30))
    gui.box.all_tool_buttons["brush"].invoke()
    gui.box.segment.plot_button.invoke()
    gui.root.update()
    assert gui.ctrl.label_window().list_rows()[0]["colour"] == "#0a141e"


def test_entering_drawing_keeps_the_rois_and_their_timecourse_tabs(gui):
    ctrl = gui.ctrl
    _drag_roi(gui)
    assert ctrl.plot_roi()
    roi_win = ctrl._roi["win"]
    assert roi_win is not None and roi_win.exists()
    _new_layer(gui)
    gui.box.all_tool_buttons["brush"].invoke()
    gui.root.update()
    assert roi_win.exists() and ctrl._roi["win"] is roi_win  # the tab stays in the Timecourse panel
    assert len(ctrl.rois()) == 1  # F2: the ROI and its outline stay
    gui.box.all_tool_buttons["square"].invoke()
    gui.root.update()
    assert ctrl.plot_roi() and ctrl._roi["win"].exists()  # Plot selects the tab again


def test_overlay_and_stack_modes_persist_across_refreshes(gui):
    lid, data, win = _open(gui)
    assert win.mode == "overlay"
    win._mode_radios["stack"].invoke()
    gui.root.update()
    assert win.mode == "stack" and len(win.plots()) == 2  # one row per label
    assert all(len(p._ys) == 1 for p in win.plots())
    data[20:22, 20:22, 0:2] = 3
    gui.ctrl._schedule_label_plot()
    assert gui.pump(lambda: len(win.list_rows()) == 3)
    assert win.mode == "stack" and len(win.plots()) == 3  # F4: the choice persists
    win._mode_radios["overlay"].invoke()
    gui.root.update()
    assert len(win.plots()) == 1 and len(win.plots()[0]._ys) == 3


def test_on_off_hides_traces_and_table_rows_not_labels_on_the_image(gui):
    lid, data, win = _open(gui)
    before = data.copy()
    win.set_visible(1, False)
    gui.root.update()
    assert [r["on"] for r in win.list_rows()] == [False, True]
    assert [r[0] for r in win.table_rows()] == ["2"] and len(win.plots()[0]._ys) == 1
    assert win.visible_values() == [2]
    np.testing.assert_array_equal(data, before)  # F5: labels are user data
    win.set_visible(1, True)
    assert win.visible_values() == [1, 2]
    # the on/off state survives a refresh
    win.set_visible(2, False)
    gui.ctrl._update_label_plot()
    assert win.visible_values() == [1]


def test_statistics_and_csv_cover_the_visible_labels(gui, tmp_path):
    ctrl = gui.ctrl
    lid, data, win = _open(gui)
    row = win.table_rows()[0]
    sel = PHANTOM[data == 1]  # (n, 3)
    series = sel.mean(axis=0)
    assert row[1] == str(int(sel.shape[0]))
    assert abs(float(row[2]) - series.mean()) < 1e-3 * series.mean()
    assert row[4] != "-"  # tSNR
    path = tmp_path / "labels.csv"
    assert ctrl.export_labels_csv(str(path))
    lines = path.read_text().splitlines()
    assert "frame,mean_1,sd_1,sem_1,n_1,mean_2,sd_2,sem_2,n_2" in lines
    win.set_visible(2, False)
    assert ctrl.export_labels_csv(str(path))
    lines = path.read_text().splitlines()
    assert "frame,mean_1,sd_1,sem_1,n_1" in lines and not any("mean_2" in ln for ln in lines)
    first = lines[lines.index("frame,mean_1,sd_1,sem_1,n_1") + 1].split(",")
    assert abs(float(first[1]) - series[0]) < 1e-3 * series[0] and first[4] == str(sel.shape[0])
    win.set_visible(1, False)
    assert not ctrl.export_labels_csv(str(path))  # nothing visible


def test_tab_refreshes_after_a_stroke_ends_with_new_and_vanished_labels(gui):
    lid, data, win = _open(gui, labels=((2, (slice(10, 14), slice(10, 14), slice(2, 4))),))
    assert [r["value"] for r in win.list_rows()] == [2]
    gui.mode("paint")  # paints label 1
    gui.press(5, 5)
    gui.motion(8, 8)
    assert [r["value"] for r in win.list_rows()] == [2]  # nothing before the mouse release
    gui.release(8, 8)
    assert gui.pump(lambda: [r["value"] for r in win.list_rows()] == [1, 2])  # F7: new label, on by default
    assert all(r["on"] for r in win.list_rows())
    data[data == 2] = 0  # the other label loses all its voxels
    gui.ctrl._schedule_label_plot()
    assert gui.pump(lambda: [r["value"] for r in win.list_rows()] == [1])


def test_single_frame_data_show_the_table_only(gui):
    ctrl = gui.ctrl
    ctrl._viewer_volume = np.ascontiguousarray(PHANTOM[..., 0])
    ctrl._viewer_frames = 1
    lid, data, win = _open(gui)
    assert win.plots() == [] and len(win.table_rows()) == 2  # F8
    assert win.table_rows()[0][4] == "-"
    win.set_visible(1, False)
    assert [r[0] for r in win.table_rows()] == ["2"]


def test_leaving_the_tab_never_erases_labels_and_a_stale_tab_exports_current_data(gui, tmp_path):
    ctrl = gui.ctrl
    lid, data, win = _open(gui)
    before = data.copy()
    gui.right.timecourse.fold()
    gui.root.update()
    assert not win.shown
    np.testing.assert_array_equal(ctrl._layer_data[lid], before)  # F9
    data[20:22, 20:22, 0:2] = 3
    ctrl._schedule_label_plot()
    assert ctrl.export_labels_csv(str(tmp_path / "l.csv"))
    assert "mean_3" in (tmp_path / "l.csv").read_text()


def test_plot_without_an_editable_label_layer_does_nothing(gui):
    assert gui.ctrl.plot_labels() is False and gui.ctrl.label_window() is None


def test_sem_band_and_y_range_in_overlay_and_stack(gui):
    lid, data, win = _open(gui)
    ctrl = gui.ctrl
    s = ctrl._label_series[1]
    assert np.allclose(s["sem"], s["sd"] / np.sqrt(s["n"]))
    (canvas,) = win.plots()
    assert len(canvas._bands) == 2
    lo, hi, _col = canvas._bands[0]
    assert np.allclose(np.asarray(hi) - np.asarray(lo), 2 * s["sem"])
    assert "SEM" in win.legend_var.get()
    win.set_mode("stack")
    assert len(win.plots()) == 2 and all(len(p._bands) == 1 for p in win.plots())
    assert win.yrange.set_manual(0, 7)
    assert all(p._ylim == (0.0, 7.0) for p in win.plots())
    win.set_mode("overlay")
    assert win.plots()[0]._ylim == (0.0, 7.0)
    assert not win.yrange.set_manual("x", 3)
    assert win.plots()[0]._ylim == (0.0, 7.0)
    win.yrange.set_auto()
    assert win.plots()[0]._ylim is None


# ----- axis labels of the tab's plots: never cut, never over each other -----


def _texts_fit(canvas_plot):
    c = canvas_plot._canvas
    w, h = c.winfo_width(), c.winfo_height()
    boxes = _boxes(canvas_plot)
    texts = {c.itemcget(i, "text") for i in c.find_all() if c.type(i) == "text"}
    for name, (x0, y0, x1, y1) in boxes:
        if name not in texts:  # the screenshot button is no axis label (a row lower than it clips it)
            continue
        assert x0 >= 0 and y0 >= 0 and x1 <= w and y1 <= h, (name, (x0, y0, x1, y1), (w, h))
    for (na, a), (nb, b) in combinations(boxes, 2):
        apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        assert apart, (na, a, nb, b, (w, h))


def _entries(n):
    out = []
    for value in range(1, n + 1):
        mean = [168000.0 + 900.0 * value + 9.0 * i for i in range(90)]
        out.append({"value": value, "colour": "#ff0000", "n_voxels": 10, "mean": mean, "sem": [5.0] * 90, "stats": {}})
    return out


@pytest.mark.parametrize("size", [None, 14], ids=["default-font", "size-14"])
@pytest.mark.parametrize("height", [110, 135, 170, 260, 460])
@pytest.mark.parametrize("mode,labels", [("overlay", 2), ("stack", 2), ("stack", 6)])
def test_labels_plot_axis_texts_are_whole_and_apart(tk_roots, size, height, mode, labels):
    root = tk_roots()
    if size is not None:
        tkfont.nametofont("TkDefaultFont", root=root).configure(size=size)
    root.deiconify()
    root.geometry(f"900x{height}")
    view = LabelsView(root, is_shown=lambda: True, on_capture=lambda plot, tag: None)
    view.pack(fill="both", expand=True)
    view.set_axes("Label means", "Frame", "Signal")
    view.set_data(_entries(labels), list(range(90)), single_frame=False)
    view.set_mode(mode)
    root.update()
    root.update()
    plots = view.plots()
    assert len(plots) == (1 if mode == "overlay" else labels)
    for plot in plots:
        _texts_fit(plot)
    if height == 460 and mode == "overlay":
        assert {"Label means", "Frame", "Signal"} <= {text for text, _box in _boxes(plots[0])}


def test_labels_plot_in_the_window_keeps_its_axis_texts_apart(gui):
    lid, data, win = _open(gui)
    for mode in ("overlay", "stack"):
        win.set_mode(mode)
        gui.root.update()
        gui.root.update()
        for plot in win.plots():
            _texts_fit(plot)
