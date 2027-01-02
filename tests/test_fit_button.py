"""Fit to image through the Segment tool on the paint tests' real window."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import fit_label
from brkraw_viewer.core import fit
from brkraw_viewer.core.painter import LabelEditor
from test_side_panel_gui import _panel
from test_paint_tool_gui import UNDERLAY_ROW_ID, _new_layer, _show_fine_underlay, gui  # noqa: F401


@pytest.fixture(autouse=True)
def fit_settings(monkeypatch):
    settings = {}
    monkeypatch.setattr(fit_label, "load_viewer_config", lambda: settings)
    monkeypatch.setattr(fit_label, "save_viewer_config", lambda config: settings.update(config))
    return settings


class _HeadlessFit(fit_label.FitLabelMixin):
    """Start the real worker with a synthetic drawing and a closed viewer."""

    def start(self, *, preview, shape=(8, 8, 8)):
        data = np.zeros(shape, np.uint8)
        data[2:-2, 2:-2, 2:-2] = 1
        layer = SimpleNamespace(placed_affine=np.diag([0.2, 0.2, 0.2, 1.0]))
        target = fit_label._Target(layer, LabelEditor(data), 1, "base", ())
        self._fit_start(target, fit_label._parameters("Fit to image", {}), preview=preview)

    def _threshold_array(self, layer, data, source):
        return np.where(data, 100.0, 10.0)

    def _render_viewer_views(self):
        pass

    def on_viewer_paint_message(self, message):
        pass

    def call_on_main(self, fn):
        raise RuntimeError("viewer closed")


@pytest.fixture
def fit_workers(monkeypatch):
    workers = []

    def record_thread(**kwargs):
        worker = threading.Thread(**kwargs)
        workers.append(worker)
        return worker

    threads = SimpleNamespace(Thread=record_thread, main_thread=threading.main_thread)
    monkeypatch.setattr(fit_label, "threading", threads)
    return workers


@pytest.mark.parametrize("preview", [False, True])
def test_fit_worker_is_non_daemon(fit_workers, preview):
    _HeadlessFit().start(preview=preview)
    worker, = fit_workers
    worker.join(5)
    assert worker.daemon is False


def test_fit_stops_retrying_when_main_thread_exits(fit_workers, monkeypatch):
    ctrl = _HeadlessFit()
    attempts = 0

    def timeout(fn):
        nonlocal attempts
        attempts += 1
        raise TimeoutError()

    # The main thread exits during the first timed-out handoff.
    main = SimpleNamespace(is_alive=lambda: attempts == 0)
    monkeypatch.setattr(fit_label.threading, "main_thread", lambda: main)
    ctrl.call_on_main = timeout
    try:
        ctrl.start(preview=True)
        worker, = fit_workers
        worker.join(5)
        assert not worker.is_alive()
        assert attempts == 1
        assert not ctrl._fit_busy
    finally:
        # Release a worker stuck retrying if the regression returns.
        del ctrl.call_on_main


def test_exit_during_real_fit():
    code = """
import sys
import time
sys.path[:0] = sys.argv[2:]
from test_fit_button import _HeadlessFit
_HeadlessFit().start(preview=False, shape=(120, 120, 90))
time.sleep(float(sys.argv[1]))
"""
    paths = [str(Path(__file__).resolve().parent), *sys.path]
    children = []
    deadline = time.monotonic() + 60
    try:
        for delay in (0.1, 0.3, 0.5):
            args = [sys.executable, "-B", "-c", code, str(delay), *paths]
            children.append(subprocess.Popen(args))
        codes = [child.wait(timeout=max(0, deadline - time.monotonic())) for child in children]
        assert codes == [0, 0, 0]
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()


def test_replace_index():
    data = np.zeros((4, 6, 3), np.uint8).transpose(1, 0, 2)
    data[1:3, 1, 0] = 7
    data[0, 1, 0] = 2
    editor = LabelEditor(data)
    editor.begin_stroke()
    editor.stamp(2, 2, 3, 2)
    before = data.copy()
    mask = np.zeros_like(data, bool)
    mask[:2, 1, 0] = True
    mask[4, 1, 0] = True
    assert editor.replace_index(np.int64(7), mask) == 2
    assert data[:, 1, 0].tolist() == [2, 7, 0, 0, 7, 0]
    step = editor.last_step()
    assert editor.replace_index(7, mask) == 0 and editor.last_step() == step
    assert editor.undo()
    np.testing.assert_array_equal(data, before)
    assert editor.undo() and not editor.can_undo()
    assert data[3, 2, 2] == 0

    for index in (0, -1, 256, True, np.bool_(True), 1.5, "1", None):
        with pytest.raises(ValueError):
            editor.replace_index(index, mask)
    for bad in (mask[1:], mask.astype(np.uint8), None):
        with pytest.raises(ValueError):
            editor.replace_index(7, bad)
    assert not editor.can_undo()


def _idle(gui):
    assert gui.pump(lambda: not gui.ctrl.viewer_fit_state()["busy"], 20)
    assert not gui.box.segment.fit.button.instate(["disabled"])


def _ready(gui):
    assert gui.pump(lambda: gui.ctrl.viewer_fit_state()["ready"], 20)
    _idle(gui)


def _press(gui):
    gui.box.segment.fit.button.invoke()
    _idle(gui)


def test_fit_block_and_undo(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    ctrl._paint_editor(lid, data).max_undo_bytes = 1  # even one changed voxel exceeds the cap
    block = np.zeros(data.shape, bool)
    block[6:26, 5:23, :] = True
    data[8:24, 7:21, :] = 1
    data[26, 5:23, :] = 2
    before = data.copy()
    # Only the displayed frame contains the block.
    ctrl._viewer_volume = np.zeros((*data.shape, 3), np.float32)
    ctrl.state.viewer.frame_index = 1
    ctrl._viewer_volume[..., 1] = np.where(block, 100.0, 10.0)
    box = gui.box.segment.fit
    box.distance_var.set("4")
    box.three_d_var.set(False)
    _press(gui)
    fitted = data == 1
    assert 2 * (fitted & block).sum() / (fitted.sum() + block.sum()) >= 0.95
    np.testing.assert_array_equal(data == 2, before == 2)
    assert lid in ctrl._layer_dirty and "voxels added" in gui.win.status_text()
    assert ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, before)


def test_each_press_reads_the_current_label(gui, monkeypatch):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    data[5, 6, 2] = 1
    data[6, 6, 2] = 2
    before = data.copy()
    seen = []

    def grow(mask, image, spacing, *, blocked, **options):
        assert threading.current_thread() is not threading.main_thread()
        assert not np.shares_memory(image, ctrl._viewer_volume)
        assert blocked[6, 6, 2] and not blocked[5, 6, 2]
        seen.append(int(mask.sum()))
        result = mask.copy()
        result[5, 6 + len(seen), 2] = True
        return result

    monkeypatch.setattr(fit, "fit_mask", grow)
    _press(gui)
    first = data.copy()
    _press(gui)
    assert seen == [1, 2] and np.count_nonzero(data == 1) == 3
    assert ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, first)
    assert ctrl.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, before)
    assert not ctrl._paint_editor(lid, data).can_undo()


def test_preview_is_only_a_line_and_press_reuses_it(gui, monkeypatch):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    box = gui.box.segment.fit
    x, y, z = gui.idx()
    data[x, y, z] = 1
    before = data.copy()
    calls = []

    def expand(mask, *args, **kwargs):
        calls.append(1)
        result = mask.copy()
        result[x - 1, y, z] = True
        return result

    def planes(**kw):
        return ctrl._layer_planes(ctrl._display_grid(), gui.idx(), ctrl.state.viewer.frame_index, **kw)

    monkeypatch.setattr(fit, "fit_mask", expand)
    editor = ctrl._paint_editor(lid, data)
    initial = planes()
    box.preview.invoke()
    _ready(gui)
    shown = planes()
    for name, stack in shown.items():
        assert len(stack) == len(initial[name]) + 1
        assert not stack[-1][1].any()
        np.testing.assert_array_equal(stack[-1].border.palette[1], [255, 255, 255])
    assert shown["xy"][-1].border.codes[y, x - 1]
    assert not planes(only="base")["xy"]
    assert len(planes(plane_of="xy")["xy"]) == len(shown["xy"])
    np.testing.assert_array_equal(data, before)
    assert not editor.can_undo()
    _press(gui)
    assert len(calls) == 1 and data[x - 1, y, z] == 1
    assert ctrl.on_viewer_paint_undo()
    _ready(gui)
    box.preview.invoke()
    assert len(planes()["xy"]) == len(initial["xy"])
    box.preview.invoke()
    _ready(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    gui.press(3, 3)
    assert len(planes()["xy"]) == len(initial["xy"])
    gui.release(3, 3)
    _ready(gui)
    box.preview.invoke()


def test_fit_preserves_shared_label_edit_after_preview(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    data[5, 6, 2] = 1
    lid = ctrl.layers_api.add_overlay(data, grid.affine, name="Shared", kind="label", editable=True, copy=False)
    ctrl.select_layer(lid)
    box = gui.box.segment.fit
    box.distance_var.set("0.1")  # less than one voxel, so Fit must keep the current mask
    box.preview.invoke()
    _ready(gui)
    data[6, 6, 2] = 1
    ctrl.layers_api.set_overlay(lid)
    _press(gui)
    assert "nothing to change" in gui.win.status_text()
    np.testing.assert_array_equal(np.argwhere(data), [[5, 6, 2], [6, 6, 2]])
    box.preview.invoke()


def test_press_during_preview_delay_runs_once(gui, monkeypatch):
    _, data = _new_layer(gui)
    data[4, 5, 2] = 1
    entered, release = threading.Event(), threading.Event()
    calls = []

    def hold(mask, *args, **kwargs):
        calls.append(1)
        entered.set()
        if not release.wait(20):
            raise TimeoutError("Test did not release fit")
        return mask

    monkeypatch.setattr(fit, "fit_mask", hold)
    box = gui.box.segment.fit
    box.preview.invoke()
    box.button.invoke()
    try:
        assert gui.pump(entered.is_set, 20)
        # Let the original debounce interval elapse with the press still in progress.
        elapsed = threading.Event()
        gui.root.after(350, elapsed.set)
        assert gui.pump(elapsed.is_set, 20)
        assert len(calls) == 1
    finally:
        release.set()
    _idle(gui)
    assert gui.win.status_text() == "Fit to image: nothing to change."
    box.preview.invoke()


@pytest.mark.parametrize("change", ["stroke", "remove", "frame", "options", "index", "array"])
def test_drop_late_press(gui, monkeypatch, change):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    data[5, 6, 2] = 1
    entered, release = threading.Event(), threading.Event()

    def held(mask, *args, **kwargs):
        entered.set()
        if not release.wait(20):
            raise TimeoutError("Test did not release fit")
        return ~mask

    monkeypatch.setattr(fit, "fit_mask", held)
    box = gui.box.segment.fit
    box.button.invoke()
    try:
        assert gui.pump(entered.is_set, 20)
        assert box.button.instate(["disabled"])
        assert gui.win.status_text() == "Fit to image: working..."
        if change == "stroke":
            editor = ctrl._paint_editor(lid, data)
            editor.stamp(2, 1, 3, 4)
        elif change == "remove":
            assert ctrl._remove_layer(lid)
        elif change == "frame":
            ctrl.state.viewer.frame_index = 1
        elif change == "index":
            ctrl.add_label_index(lid)
        elif change == "array":
            ctrl._layer_data[lid] = data.copy()
        else:
            box.distance_var.set("2")
        expected = data.copy()
    finally:
        release.set()
    assert gui.pump(lambda: not ctrl.viewer_fit_state()["busy"], 20)
    np.testing.assert_array_equal(data, expected)
    if change == "array":
        np.testing.assert_array_equal(ctrl._layer_data[lid], expected)
    assert gui.win.status_text() == "Fit to image: the label or the image changed meanwhile; nothing was changed."
    if change == "remove":
        _new_layer(gui)
    assert not box.button.instate(["disabled"])


def test_fit_retries_after_main_thread_timeout(gui, monkeypatch):
    _, data = _new_layer(gui)
    data[4, 5, 2] = 1
    call_on_main = gui.ctrl.call_on_main
    attempts = 0
    calculations = 0

    def expand(mask, *args, **kwargs):
        nonlocal calculations
        calculations += 1
        result = mask.copy()
        result[4, 6, 2] = True
        return result

    def timeout_once(fn):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError()
        return call_on_main(fn)

    monkeypatch.setattr(fit, "fit_mask", expand)
    monkeypatch.setattr(gui.ctrl, "call_on_main", timeout_once)
    _press(gui)
    assert attempts == 2
    assert calculations == 1
    assert data[4, 6, 2] == 1


def test_fit_controls_share_first_row(gui):
    box = gui.box.segment.fit
    actions = box.button.master
    assert box.grid_slaves(row=0) == [actions]
    controls = (box.button, box.preview, box.three_d)
    assert [widget.cget("text") for widget in controls] == ["Fit to image", "Preview", "3D"]
    for column, widget in enumerate(controls):
        assert actions.grid_slaves(row=0, column=column) == [widget]


def test_worker_failure(gui, monkeypatch):
    lid, data = _new_layer(gui)
    data[4, 5, 2] = 1
    before = data.copy()

    def fail(*args, **kwargs):
        raise ValueError("bad image")

    monkeypatch.setattr(fit, "fit_mask", fail)
    _press(gui)
    assert "bad image" in gui.win.status_text()
    np.testing.assert_array_equal(data, before)
    assert not gui.ctrl._paint_editor(lid, data).can_undo()


def test_empty_refused_and_bad_numbers(gui, monkeypatch):
    box = gui.box.segment.fit
    assert box.button.instate(["disabled"])
    _, data = _new_layer(gui)
    monkeypatch.setattr(fit, "fit_mask", lambda *a, **kw: pytest.fail("Unexpected fit"))
    _press(gui)
    assert gui.win.status_text() == "Fit to image: draw the label first."
    data[4, 5, 2] = 1
    with monkeypatch.context() as patch:
        patch.setattr(gui.ctrl, "_paint_refusal", lambda layer: "Painting is off.")
        _press(gui)
        assert gui.win.status_text() == "Painting is off."
    for entry, var, bad, name in ((box.distance, box.distance_var, "nan", "Distance"),
                                  (box.smoothness, box.smoothness_var, "0", "Smoothness")):
        old = var.get()
        var.set(bad)
        _press(gui)
        assert name in gui.win.status_text() and "Bad" in str(entry.cget("style"))
        var.set(old)


def test_slice_axis_and_underlay(gui, monkeypatch):
    ctrl = gui.ctrl
    _show_fine_underlay(gui)
    ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid, data = _new_layer(gui)
    layer = ctrl._layers.get(lid)
    layer.affine = np.diag([0.1, 0.5, 0.1, 1.0])
    ctrl._underlay["affine"] = layer.affine.copy()
    data[2, 3, 4] = 1
    data[3, 3, 4] = 2
    captured = []

    def slices(mask, image, spacing, *, blocked, three_d, **kwargs):
        captured.append((mask, image, spacing, blocked, three_d))
        result = mask.copy()
        result[2, 5, 3] = True
        return result

    monkeypatch.setattr(fit, "fit_mask", slices)
    gui.box.segment.fit.three_d_var.set(False)
    _press(gui)
    mask, image, spacing, blocked, three_d = captured[0]
    assert not three_d and mask[2, 4, 3] and blocked[3, 4, 3]
    np.testing.assert_allclose(spacing, [0.1, 0.1, 0.5])
    expected = ctrl._threshold_array(layer, data, UNDERLAY_ROW_ID)
    np.testing.assert_array_equal(image, np.moveaxis(expected, 1, 2))
    assert data[2, 3, 5] == 1


def test_fit_settings(gui, fit_settings):
    settings = fit_settings
    settings["ui"] = {"fit": {"distance": 11, "direction": "up", "smoothness": "nan",
                              "three_d": 1, "preview": True}}
    assert gui.ctrl.fit_prefs() == fit_label.DEFAULTS
    _new_layer(gui)
    box = gui.box.segment.fit
    box.distance_var.set("0.8")
    box.direction.current(1)
    box.smoothness_var.set("2")
    box.three_d_var.set(False)
    assert box.width_var.get() == "0.3"
    box.width_var.set("0.75")
    expected = {"distance": 0.8, "direction": "grow", "smoothness": 2.0, "three_d": False, "width": 0.75}
    assert settings["ui"]["fit"] == gui.ctrl.fit_prefs() == expected
    other = type(box)(gui.root, callbacks=gui.ctrl)
    try:
        assert other.options() == expected and not other.preview_var.get()
    finally:
        other.destroy()


@pytest.mark.parametrize("action", ["fit", "preview", "failure", "remove"])
def test_delayed_fit_progress(gui, monkeypatch, action):
    _panel(gui).sections["Segment tool"].set_expanded(True)
    lid, data = _new_layer(gui)
    data[5, 5, 2] = 1
    box = gui.box.segment.fit
    entered, release = threading.Event(), threading.Event()

    def hold(mask, *args, **kwargs):
        entered.set()
        if not release.wait(20):
            raise TimeoutError("Test did not release fit")
        if action == "failure":
            raise ValueError("bad image")
        return mask

    monkeypatch.setattr(fit, "fit_mask", hold)
    height = box.winfo_reqheight()
    try:
        (box.preview if action == "preview" else box.button).invoke()
        assert gui.pump(entered.is_set, 20)
        assert not box.progress.winfo_ismapped()
        assert gui.pump(box.progress.winfo_ismapped)
        assert str(box.progress.cget("mode")) == "indeterminate"
        value = box.progress.cget("value")
        assert gui.pump(lambda: box.progress.cget("value") != value)
        assert box.winfo_reqheight() == height
        if action == "remove":
            assert gui.ctrl._remove_layer(lid)
            assert gui.pump(lambda: not box.progress.winfo_ismapped())
    finally:
        release.set()
    assert gui.pump(lambda: not gui.ctrl.viewer_fit_state()["busy"], 20)
    assert not box.progress.winfo_ismapped()
    assert box.winfo_reqheight() == height


def test_import_without_tk():
    code = """
import sys
sys.path[:0] = sys.argv[1:]
sys.modules['tkinter'] = None
from brkraw_viewer.core import fit
from brkraw_viewer.app.controller.fit_label import FitLabelMixin
from brkraw_viewer.app.controller.viewer import ViewerController
assert issubclass(ViewerController, FitLabelMixin)
assert callable(fit.fit_mask)
"""
    subprocess.run([sys.executable, "-B", "-c", code, *sys.path], check=True)
