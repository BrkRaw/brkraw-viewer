"""GUI test of Section F of notes/specs/viewer-roi-ux.md (drawing-mode label plot) in a real Tk window.

Same set-up as tests/test_paint_tool_gui.py; runs only with a display and ``BRKRAW_VIEWER_SMOKE=1``.

- F1 Plot in Drawing mode opens the label plot; the value read-out stays the crosshair value
- F2 entering Drawing closes Selection plot windows but keeps the ROIs
- F3 one window, one trace per label > 0, colour from the layer's colour table
- F4 Overlay / Stack toggle, kept while the window is open
- F5 per-label on/off list; labels on the image stay
- F6 statistics table and CSV of the visible labels
- F7 refresh after a stroke ends (debounced); new labels appear, emptied labels disappear
- F8 3D data: statistics table only
- F9 closing the window never erases labels
"""

from __future__ import annotations

import numpy as np

from brkraw_viewer.app.controller.viewer import _LABEL_PALETTE
from test_paint_tool_gui import PHANTOM, _new_layer, gui  # noqa: F401  (fixture)


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


def _open(gui, labels=((1, (slice(0, 4), slice(0, 4), slice(0, 2))), (2, (slice(10, 14), slice(10, 14), slice(2, 4))))):
    lid, data = _new_layer(gui)
    for value, sl in labels:
        data[sl] = value
    gui.box.segment.paint_check.invoke()
    gui.root.update()
    assert str(gui.box.segment.plot_button.cget("state")) == "normal"  # the label Plot is in the Segment tool
    gui.box.segment.plot_button.invoke()
    gui.root.update()
    win = gui.ctrl.label_window()
    assert win is not None
    return lid, data, win


def _drag_roi(gui):
    gui.roi("square")
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(lambda: gui.ctrl.roi_timecourse() is not None)


def test_plot_in_drawing_opens_one_transient_window_with_a_trace_per_label(gui):
    value = gui.box.value_var.get()
    crosshair = gui.idx()
    lid, data, win = _open(gui)
    assert gui.box.value_var.get() == value and gui.idx() == crosshair  # F1
    assert str(win.top.transient()) == str(gui.win.winfo_toplevel())  # F3: transient to the main window
    assert [r["value"] for r in win.list_rows()] == [1, 2]
    assert [r["n"] for r in win.list_rows()] == [int((data == 1).sum()), int((data == 2).sum())]
    assert [r["colour"] for r in win.list_rows()] == [_hex(_LABEL_PALETTE[0]), _hex(_LABEL_PALETTE[1])]  # F3
    assert len(win.plots()) == 1 and len(win.plots()[0]._ys) == 2
    assert [tuple(r)[0] for r in win.table_rows()] == ["1", "2"]
    gui.box.segment.plot_button.invoke()  # Plot again: the same window
    gui.root.update()
    assert gui.ctrl.label_window() is win


def test_custom_colour_of_a_label_is_used(gui):
    lid, data = _new_layer(gui)
    data[0:4, 0:4, 0:2] = 1
    assert gui.ctrl.on_viewer_paint_color((10, 20, 30))
    gui.box.segment.paint_check.invoke()
    gui.box.segment.plot_button.invoke()
    gui.root.update()
    assert gui.ctrl.label_window().list_rows()[0]["colour"] == "#0a141e"


def test_entering_drawing_closes_selection_windows_but_keeps_the_rois(gui):
    ctrl = gui.ctrl
    _drag_roi(gui)
    assert ctrl.plot_roi()
    roi_win = ctrl._roi["win"]
    assert roi_win is not None and roi_win.exists()
    _new_layer(gui)
    gui.box.segment.paint_check.invoke()
    gui.root.update()
    assert not roi_win.exists() and ctrl._roi["win"] is None
    assert len(ctrl.rois()) == 1  # F2: the ROI and its outline stay
    gui.box.selection_check.invoke()
    gui.root.update()
    assert ctrl.plot_roi() and ctrl._roi["win"].exists()  # a ROI window can be reopened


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
    assert abs(float(row[5]) - series.max()) < 1e-3 * series.max()
    assert row[6] != "-"  # tSNR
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


def test_window_refreshes_after_a_stroke_ends_with_new_and_vanished_labels(gui):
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
    assert win.table_rows()[0][6] == "-"
    win.set_visible(1, False)
    assert [r[0] for r in win.table_rows()] == ["2"]


def test_closing_the_window_never_erases_labels(gui):
    ctrl = gui.ctrl
    lid, data, win = _open(gui)
    before = data.copy()
    win.close_by_user()
    gui.root.update()
    assert ctrl.label_window() is None and not win.exists()
    np.testing.assert_array_equal(ctrl._layer_data[lid], before)  # F9
    assert gui.box.mode == "drawing"
    gui.box.segment.plot_button.invoke()  # can be reopened
    gui.root.update()
    assert ctrl.label_window() is not None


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
