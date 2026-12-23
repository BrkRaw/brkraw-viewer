"""GUI test of Section E of notes/specs/viewer-roi-ux.md (needs a display and BRKRAW_VIEWER_SMOKE=1; use xvfb-run).

- E2 the ROI plot window draws a +/-1 SD band and shows the statistics panel
- E3 the window's Export CSV button writes the CSV
- E4 the ROI list rows show n and the mean of the current frame
"""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.ui.windows.roi_plot import RoiPlotWindow
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_windows_gui import _drag


def test_window_shows_sd_band_statistics_panel_and_exports_csv(gui, monkeypatch, tmp_path):
    ctrl, box = gui.ctrl, gui.box
    _drag(gui)
    ctrl.plot_roi()
    gui.root.update()
    win = ctrl._roi["win"]
    assert gui.pump(lambda: win.plot._mode == "lines")
    assert len(win.plot._bands) == 1
    lo, hi, colour = win.plot._bands[0]
    tc = ctrl.roi_timecourse()
    assert colour == ctrl._roi["colour"]
    assert np.allclose(np.asarray(hi) - np.asarray(lo), 2 * np.asarray(tc["sd"]) / np.sqrt(np.asarray(tc["n_per_frame"], dtype=float)))
    assert gui.pump(lambda: bool(win.panel_var.get()))
    text = win.panel_var.get()
    for key in ("n voxels", "temporal mean", "temporal SD", "min", "max", "tSNR"):
        assert key in text
    assert win.panel.winfo_ismapped() and win.export_button.winfo_ismapped()
    # Export CSV from the window (the save dialog is replaced by a fixed path)
    path = tmp_path / "roi.csv"
    from tkinter import filedialog

    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(path))
    win.export_button.invoke()
    lines = path.read_text().splitlines()
    assert lines[0] == "# ROI: R1" and lines[8] == "frame,mean,sd,sem,n" and lines[4].startswith("# slices: ") and len(lines) == 9 + len(tc["values"])


def test_roi_list_rows_show_n_and_current_frame_mean(gui):
    ctrl, box = gui.ctrl, gui.box
    _drag(gui)
    gui.root.update()
    tc = ctrl.roi_timecourse()
    f = ctrl.state.viewer.frame_index
    rows = box.roi_rows()
    assert rows[0]["n"] == tc["n_mask"] and rows[0]["mean"] == pytest.approx(tc["values"][f])
    values = box.tree.item("R1", "values")
    assert str(tc["n_mask"]) in values and values[3] == f"{float(tc['values'][f]):.6g}"
    ctrl.on_viewer_frame_change(1)
    gui.root.update()
    assert box.roi_rows()[0]["mean"] == pytest.approx(tc["values"][1])


def test_stats_mode_hides_the_panel_and_plot_mode_restores_it(gui):
    win = RoiPlotWindow(gui.root, title="R1", colour="#ff0000", on_close=lambda: None)
    try:
        gui.root.update()
        win.set_panel("n voxels: 3")
        win.set_stats("stats")
        gui.root.update()
        assert not win.panel.winfo_ismapped()
        win.set_message("back")
        gui.root.update()
        assert win.panel.winfo_ismapped()
    finally:
        win.destroy()


def test_roi_window_y_axis_control_auto_manual_and_invalid(gui):
    ctrl, box = gui.ctrl, gui.box
    _drag(gui)
    ctrl.plot_roi()
    gui.root.update()
    win = ctrl._roi["win"]
    assert gui.pump(lambda: win.plot._mode == "lines")
    assert win.yrange.ylim is None and win.plot._ylim is None  # Auto by default
    assert "SEM" in win.legend_var.get()
    y = win.yrange
    y.combo.set("Manual")
    y.combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()

    def _ret():
        gui.root.focus_force()
        y.min_entry.focus_force()
        gui.root.update()

    _ret()
    y.min_var.set("-5")
    y.max_var.set("1e9")
    y.min_entry.event_generate("<Return>")
    gui.root.update()
    assert win.yrange.ylim == (-5.0, 1e9) and win.plot._ylim == (-5.0, 1e9)
    _ret()
    win.yrange.min_var.set("abc")
    y.min_entry.event_generate("<Return>")
    gui.root.update()
    assert win.yrange.ylim == (-5.0, 1e9) and win.yrange.message_var.get()  # refused, kept
    win.yrange.min_var.set("3")
    win.yrange.max_var.set("2")  # min >= max
    assert not win.yrange.apply()
    y.combo.set("Auto")
    y.combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert win.yrange.ylim is None and win.plot._ylim is None
