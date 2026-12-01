"""The ROI and label plot windows carry the PlotCanvas capture button (same path as the timecourse window).

Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).
"""

from __future__ import annotations

from tkinter import messagebox

from brkraw_viewer.ui.components.plotter import PlotCanvas
from test_label_plot_gui import _open
from test_paint_tool_gui import gui  # noqa: F401  (fixture)
from test_roi_windows_gui import _drag


def _spy(gui, monkeypatch, tmp_path, *, ok=True, answer=True):
    gui.ctrl._convert_output_dir = tmp_path
    monkeypatch.setattr(gui.ctrl, "_capture_output_prefix", lambda **kw: "sub-1/scan")
    asked, saved = [], []
    monkeypatch.setattr(messagebox, "askyesno", lambda title, msg, **k: asked.append((title, msg)) or answer)
    monkeypatch.setattr(PlotCanvas, "capture_to_file", lambda self, path: saved.append(path) or ok)
    return asked, saved


def test_roi_window_has_a_capture_button_and_saves_with_the_roi_id(gui, monkeypatch, tmp_path):
    asked, saved = _spy(gui, monkeypatch, tmp_path)
    _drag(gui)
    gui.box.plot_button.invoke()  # Selection: the active ROI opens its window
    gui.root.update()
    win = gui.ctrl._rois["R1"]["win"]
    assert win.plot._capture_btn is not None
    win.plot._capture_btn.invoke()
    assert len(asked) == 1 and len(saved) == 1
    name = saved[0].rsplit("/", 1)[-1]
    assert saved[0].startswith(str(tmp_path / "sub-1"))
    assert name.startswith("scan_") and name.endswith("_plane-roi-R1.png")
    assert saved[0] in asked[0][1]


def test_roi_capture_declined_saves_nothing_and_failure_sets_status(gui, monkeypatch, tmp_path):
    asked, saved = _spy(gui, monkeypatch, tmp_path, answer=False)
    _drag(gui)
    gui.box.plot_button.invoke()  # Selection: the active ROI opens its window
    gui.root.update()
    win = gui.ctrl._rois["R1"]["win"]
    win.plot._capture_btn.invoke()
    assert asked and not saved
    asked, saved = _spy(gui, monkeypatch, tmp_path, ok=False)
    status = []
    monkeypatch.setattr(gui.ctrl._view, "set_status", status.append)
    win.plot._capture_btn.invoke()
    assert saved and status and "failed" in status[-1]


def test_label_window_capture_overlay_and_stack_names(gui, monkeypatch, tmp_path):
    asked, saved = _spy(gui, monkeypatch, tmp_path)
    lid, data, win = _open(gui)
    plots = win.plots()
    assert len(plots) == 1 and plots[0]._capture_btn is not None
    plots[0]._capture_btn.invoke()
    assert saved[-1].endswith("_plane-labels.png")
    win.mode_var.set("stack")
    win._render()
    gui.root.update()
    plots = win.plots()
    assert len(plots) == 2 and all(p._capture_btn is not None for p in plots)
    plots[1]._capture_btn.invoke()
    assert saved[-1].endswith("_plane-label-2.png")
    assert len(asked) == 2
