"""Trim and fill the active label through the real Segment controls."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from brkraw_viewer.core import brainmask, trim
from test_fit_button import _idle, _ready, fit_settings  # noqa: F401
from test_side_panel_gui import _panel
from test_paint_tool_gui import UNDERLAY_ROW_ID, _new_layer, _show_fine_underlay, gui  # noqa: F401


def test_trim_active_label_and_preview(gui):
    gui.root.geometry("1280x800")
    _panel(gui).sections["Segment tool"].set_expanded(True)
    lid, data = _new_layer(gui)
    box = gui.box.segment.fit
    assert box.trim.cget("text") == "Trim outside"
    assert box.fill.cget("text") == "Fill holes"
    assert box.grid_slaves(row=4, column=0)[0].cget("text") == "Width (mm)"
    assert box.grid_slaves(row=4, column=1) == [box.width]
    assert box.width.winfo_y() >= box.smoothness.winfo_y() + box.smoothness.winfo_height()
    assert box.width.winfo_x() == box.smoothness.winfo_x()
    assert box.width.winfo_width() == box.smoothness.winfo_width()
    assert box.trim.winfo_rooty() >= box.width.winfo_rooty() + box.width.winfo_height()
    assert box.trim.winfo_rooty() == box.fill.winfo_rooty()
    assert abs(box.trim.winfo_width() - box.fill.winfo_width()) <= 1
    assert box.trim.winfo_rootx() + box.trim.winfo_width() < box.fill.winfo_rootx()
    assert box.fill.winfo_rootx() + box.fill.winfo_width() <= box.winfo_rootx() + box.winfo_width()
    assert box.width.winfo_width() >= box.width.winfo_reqwidth()
    assert box.width.winfo_rootx() + box.width.winfo_width() <= box.winfo_rootx() + box.winfo_width()
    assert float(box.width.cget("from")) == 0.05
    assert float(box.width.cget("to")) == 5
    data[22, 8:12, 2] = 1
    assert gui.ctrl.add_label_index(lid) == 2
    data[5:15, 6:16, :] = 2
    data[21, 8:12, 2] = 2
    before = data.copy()
    box.distance_var.set("0.1")
    box.preview.invoke()
    _ready(gui)
    revision = gui.ctrl._fit_revision
    box.trim.invoke()
    _idle(gui)
    assert "4 removed" in gui.win.status_text()
    expected = before.copy()
    expected[21, 8:12, 2] = 0
    np.testing.assert_array_equal(data, expected)
    _ready(gui)
    assert gui.ctrl._fit_revision > revision
    np.testing.assert_array_equal(gui.ctrl._fit_preview, expected == 2)
    box.preview.invoke()
    assert gui.ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, before)


def test_trim_refusals_and_empty_result(gui, monkeypatch):
    box = gui.box.segment.fit
    assert box.trim.instate(["disabled"]) and box.fill.instate(["disabled"])
    lid, data = _new_layer(gui)
    with monkeypatch.context() as patch:
        patch.setattr(gui.ctrl, "_paint_refusal", lambda layer: "Painting is off.")
        for button in (box.trim, box.fill):
            button.invoke()
            assert gui.win.status_text() == "Painting is off."
    box.trim.invoke()
    assert "draw the label first" in gui.win.status_text()
    data[5, 6, 2] = 1
    for value in ("nan", "0.04", "5.1"):
        box.width_var.set(value)
        box.trim.invoke()
        assert "Width" in gui.win.status_text()
        assert "Bad" in str(box.width.cget("style"))
    box.width_var.set("5")
    box.trim.invoke()
    _idle(gui)
    assert "narrow" in gui.win.status_text()
    box.width_var.set("0.05")
    box.trim.invoke()
    _idle(gui)
    assert "nothing" in gui.win.status_text()
    assert data.sum() == 1 and not gui.ctrl._paint_editor(lid, data).can_undo()


def test_fill_closed_hole_preserves_other_index_and_undo(gui):
    lid, data = _new_layer(gui)
    data[3:12, 4:14, 1:5] = 1
    data[5:9, 6:10, 2:4] = 0
    data[6, 7, 2] = 2
    before = data.copy()
    box = gui.box.segment.fit
    box.distance_var.set("0.1")
    box.preview.invoke()
    _ready(gui)
    box.fill.invoke()
    _idle(gui)
    expected = before.copy()
    expected[5:9, 6:10, 2:4] = 1
    expected[6, 7, 2] = 2
    np.testing.assert_array_equal(data, expected)
    assert "31" in gui.win.status_text()
    _ready(gui)
    np.testing.assert_array_equal(gui.ctrl._fit_preview, expected == 1)
    box.preview.invoke()
    assert gui.ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, before)
    assert not gui.ctrl._paint_editor(lid, data).can_undo()


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_fill_tunnel_only_in_slice_mode(gui, axis):
    _show_fine_underlay(gui)
    gui.ctrl._underlay["affine"][axis, axis] = 2.0
    gui.ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid, data = _new_layer(gui)
    slices = np.moveaxis(data, axis, 2)
    slices[1:5, 1:5, :] = 1
    slices[2, 2, :] = 0
    before = data.copy()
    box = gui.box.segment.fit
    box.fill.invoke()
    _idle(gui)
    assert "no holes" in gui.win.status_text().lower()
    np.testing.assert_array_equal(data, before)
    assert not gui.ctrl._paint_editor(lid, data).can_undo()
    box.three_d.invoke()
    box.fill.invoke()
    _idle(gui)
    assert slices[1:5, 1:5, :].all()
    assert gui.ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, before)


@pytest.mark.parametrize("action", ["trim", "fill"])
def test_cleanup_drops_late_result(gui, monkeypatch, action):
    _panel(gui).sections["Segment tool"].set_expanded(True)
    _, data = _new_layer(gui)
    data[4:10, 5:10, :] = 1
    data[6, 6, 2] = 0
    data[17, 6, 2] = 1
    entered, release = threading.Event(), threading.Event()
    module, name = (trim, "trim_mask") if action == "trim" else (brainmask, "fill_holes")
    calculate = getattr(module, name)

    def hold(*args, **kwargs):
        assert threading.current_thread() is not threading.main_thread()
        entered.set()
        if not release.wait(20):
            raise TimeoutError("Test did not release calculation")
        return calculate(*args, **kwargs)

    monkeypatch.setattr(module, name, hold)
    box = gui.box.segment.fit
    getattr(box, action).invoke()
    try:
        assert gui.pump(entered.is_set, 20)
        assert all(w.instate(["disabled"]) for w in (box.button, box.trim, box.fill))
        assert gui.pump(box.progress.winfo_ismapped)
        data[10, 11, 1] = 1
        expected = data.copy()
    finally:
        release.set()
    _idle(gui)
    assert not box.progress.winfo_ismapped()
    np.testing.assert_array_equal(data, expected)


@pytest.mark.parametrize("three_d", [True, False])
def test_fill_large_label(three_d):
    mask = np.zeros((256, 256, 128), bool)
    mask[1:-1, 1:-1, 1:-1] = True
    mask[10:-10, 10:-10, 10:-10] = False
    start = time.perf_counter()
    result = brainmask.fill_holes(mask, three_d=three_d)
    assert time.perf_counter() - start <= 1.5
    assert result[1:-1, 1:-1, 1:-1].all() and not result[0].any()
