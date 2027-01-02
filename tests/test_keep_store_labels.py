"""Painted label layers are there again when a study is opened again.

The studies, the controller and the helpers are those of tests/test_keep_store_rois.py; the kept work goes to
a temporary ``BRKRAW_CONFIG_HOME``. The last test uses a real window (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb).
"""
from __future__ import annotations

import statistics
import threading
import time
import tracemalloc
from tkinter import filedialog

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import _label_ids
from brkraw_viewer.app.services import work_store
from brkraw_viewer.core import labeltable
from brkraw_viewer.ui.windows import unsaved_labels
from test_keep_store_rois import _document, _draw, _open, _poll, _work, make  # noqa: F401  (fixture)
from test_layer_safety import _nifti
from test_paint_tool_gui import _new_layer, _open_window, _setup_window
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)
from tk_close import close_root

MATRIX = np.array([[1.0, 0, 0, 2.0], [0, 1.0, 0, -1.0], [0, 0, 1.0, 0.5], [0, 0, 0, 1.0]])


def _paint(ctrl, lid=None, row=2, col=3, label=None):
    """A new label layer (or ``lid``) with one dab, unsaved."""
    lid = lid or ctrl.on_viewer_paint_new_layer()
    editor = ctrl._paint_editor(lid, ctrl._layer_data[lid])
    editor.label = label or 1
    assert editor.stamp(2, 1, row, col) is not None
    ctrl._layer_dirty.add(lid)
    ctrl._paint_refresh(lid)
    return lid


def _answer(monkeypatch, tmp_path, value):
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: value)
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(tmp_path / "saved.nii.gz"))


def _crash(ctrl):
    """The process ends after the last save: nothing is asked or collected."""
    _poll(ctrl)
    study, ctrl._keep, ctrl._keep_on = ctrl._keep, None, False
    study.saver.close()
    study.store.unlock()


def _facts(ctrl, lid):
    layer = ctrl._layers.get(lid)
    return (
        layer.name, layer.space, layer.affine.tolist(), layer.shape, str(layer.dtype), layer.visible, layer.alpha,
        layer.fill, layer.borders, layer.border_color, layer.transparency,
        None if layer.transform is None else layer.transform.tolist(), layer.editable,
        ctrl._layer_data[lid].tolist(), ctrl._layer_label_names.get(lid), ctrl._layer_custom_colors.get(lid),
        ctrl._layer_extra_indices.get(lid), ctrl._layer_active_index.get(lid), ctrl._selected_layer_id == lid,
    )


def _labels(ctrl):
    return [lay.id for lay in ctrl._layers if lay.kind == "label"]


def test_every_field_is_there_again(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    first = _paint(ctrl)
    second = _paint(ctrl, row=4, col=5)
    added = ctrl.add_label_index(second)
    ctrl.set_label_name(second, 1, "lesion")
    ctrl.set_label_color(second, 1, (10, 20, 30))
    ctrl.set_label_visible(second, added, False)
    ctrl._layers.update(second, name="renamed", alpha=0.3, fill=False, borders=True, border_color="#112233")
    ctrl._layers.update(first, visible=False)
    ctrl._layers.set_transform(second, MATRIX)
    ctrl._layers.move(second, 1)
    ctrl.select_layer(second)
    before = {lid: _facts(ctrl, lid) for lid in (first, second)}
    ctrl.action_close_dataset()
    keys = [e["key"] for e in _document(tmp_path)["layers"]]
    assert len(set(keys)) == 2 and _document(tmp_path)["shown"]["space"] == "scanner"

    again = make()
    told = []
    again._layers.subscribe(lambda event, lid, detail: told.append(lid) if event == "layer_added" else None)
    _open(again, tmp_path)
    assert _labels(again) == [second, first] and set(told) >= {first, second}
    assert {lid: _facts(again, lid) for lid in (first, second)} == before
    assert not again._layer_dirty and again._view.notes[-1].endswith(": 2 layers")
    again.action_close_dataset()
    assert [e["key"] for e in _document(tmp_path)["layers"]] == keys


def test_save_discard_and_cancel(make, tmp_path, monkeypatch):
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    _poll(ctrl)
    _answer(monkeypatch, tmp_path, None)  # Cancel
    ctrl.action_close_dataset()
    assert ctrl.state.dataset.is_open and lid in ctrl._layer_dirty
    _answer(monkeypatch, tmp_path, "discard")
    ctrl.action_close_dataset()
    assert _document(tmp_path).get("layers", []) == []
    assert _labels(_open(make(), tmp_path)) == []


def test_after_a_crash_the_layer_is_unsaved_and_takes_paint_and_undo(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    voxels = ctrl._layer_data[lid].copy()
    _crash(ctrl)
    again = _open(make(), tmp_path)
    assert _labels(again) == [lid] and lid in again._layer_dirty and again._selected_layer_id == lid
    assert np.array_equal(again._layer_data[lid], voxels)
    _paint(again, lid, row=5, col=6)
    assert not np.array_equal(again._layer_data[lid], voxels)
    assert again.on_viewer_paint_undo() and np.array_equal(again._layer_data[lid], voxels)


def test_the_last_state_is_taken_inside_the_two_seconds(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    _poll(ctrl)
    _paint(ctrl, lid, row=5, col=6)
    _poll(ctrl)
    assert ctrl._keep.changed and ctrl._keep.stale  # the copy waits for its time
    voxels = ctrl._layer_data[lid].copy()
    ctrl.action_close_dataset()
    again = _open(make(), tmp_path)
    assert np.array_equal(again._layer_data[lid], voxels)


def test_nothing_is_saved_during_a_stroke(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl._paint_stroke = {"layer": lid}
    _poll(ctrl)
    assert ctrl._keep.saver is None
    ctrl._paint_stroke = None


def test_a_moved_study_and_a_rois_and_layers_note(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    lid = _paint(ctrl)
    ctrl.action_close_dataset()
    moved = _open(make(), tmp_path, "moved")
    assert _labels(moved) == [lid] and moved._view.notes[-1].endswith(": 1 ROI, 1 layer")


def test_the_same_folder_again_adds_no_layer_twice(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    _open(ctrl, tmp_path)
    assert _labels(ctrl) == [lid]


def test_behind_a_shown_file_and_a_label_of_the_file(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    on_file = _paint(ctrl)
    ctrl._keep.collected = 0.0
    ctrl._keep_poll()
    assert [e["id"] for e in ctrl._keep_collect(ctrl._keep)[0]["layers"]] == [lid] and on_file != lid
    ctrl.action_close_dataset()
    assert [e["id"] for e in _document(tmp_path)["layers"]] == [lid]


def test_another_space_at_saving_is_set_at_the_opening(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    ctrl.on_viewer_space_change("raw")
    assert ctrl._layers.get(lid).space == "raw"
    affine = ctrl._layers.get(lid).affine.tolist()
    ctrl.action_close_dataset()
    assert _document(tmp_path)["shown"]["space"] == "raw"
    again = _open(make(), tmp_path)  # this controller starts in the Space "scanner"
    layer = again._layers.get(lid)
    assert again.state.viewer.space == "raw" == layer.space and layer.affine.tolist() == affine
    assert lid not in again._layer_held


def test_closing_before_the_first_image_loses_nothing(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    ctrl.action_close_dataset()
    again = make()
    monkeypatch.setattr(again, "action_select_scan", lambda sid: None)  # no image at the opening
    _open(again, tmp_path)
    assert _labels(again) == [] and [lay.id for lay in again._park["layers"]] == [lid]
    again.action_close_dataset()
    assert [e["id"] for e in _document(tmp_path)["layers"]] == [lid]


def test_damaged_things_are_handed_on_and_counted(make, tmp_path, monkeypatch):
    _answer(monkeypatch, tmp_path, "save")
    ctrl = _open(make(), tmp_path)
    ids = [_paint(ctrl), _paint(ctrl, row=4), _paint(ctrl, row=5)]
    ctrl.action_close_dataset()
    store = work_store.WorkStore(work_store.study_key("1.2.3", None))
    loaded = store.load()
    document, arrays = loaded.document, {name: loaded.array(name) for name in loaded.names}
    bad, unreadable, good = document["layers"]
    bad["affine"] = [[1.0]]
    good["later"] = {"a": 1}
    store.save(document, arrays)
    store.unlock()
    (_work(tmp_path) / store.load()._entries[f"layer/{unreadable['key']}"]["file"]).write_bytes(b"not an array")

    _open(ctrl, tmp_path)
    assert _labels(ctrl) == [ids[2]] and ctrl._view.notes[-1].endswith(": 1 layer, 2 could not be read")
    ctrl.set_label_name(ids[2], 1, "changed")  # so that the whole state is written again
    ctrl.action_close_dataset()
    loaded = work_store.WorkStore(work_store.study_key("1.2.3", None)).load()
    kept = {e["id"]: e for e in loaded.document["layers"]}
    assert set(kept) == set(ids) and kept[ids[0]]["affine"] == [[1.0]] and kept[ids[2]]["later"] == {"a": 1}
    assert np.array_equal(loaded.array(f"layer/{bad['key']}"), arrays[f"layer/{bad['key']}"])


def test_work_without_layers_opens_as_before(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.action_close_dataset()
    assert "layers" not in _document(tmp_path) and "space" not in _document(tmp_path)["shown"]
    again = _open(make(), tmp_path)
    assert [r["id"] for r in again.rois()] == ["R1"] and again._view.notes[-1].endswith(": 1 ROI")


def test_two_controllers_on_one_study(make, tmp_path):
    first = _open(make(), tmp_path)
    lid = _paint(first)
    _poll(first)
    second = _open(make(), tmp_path)
    assert _labels(second) == [lid]
    assert second._view.notes[-1] == (
        "This study is open in another window: its work is shown, changes here are not kept")
    _paint(second)
    _poll(second)
    assert len(_document(tmp_path)["layers"]) == 1


def test_the_empty_layer_of_a_paint_tool_is_not_kept(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.on_viewer_paint_auto_layer(ctrl.on_viewer_paint_new_layer())
    _poll(ctrl)
    ctrl._keep_leave()
    assert not work_store.work_root().exists()


@pytest.mark.speed
def test_speed_of_marking_and_collecting(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    ctrl._layer_data[lid] = np.zeros((256, 256, 256), np.uint8)
    study = ctrl._keep
    study.has_work = True  # as after the first save
    marks, still, copying = [], [], []
    for _ in range(200):
        start = time.perf_counter()
        ctrl._keep_mark()
        marks.append(time.perf_counter() - start)
    ctrl._keep_collect(study)
    for _ in range(20):
        start = time.perf_counter()
        ctrl._keep_collect(study)
        still.append(time.perf_counter() - start)
    for _ in range(10):
        ctrl._keep_voxels_changed(lid)
        start = time.perf_counter()
        ctrl._keep_collect(study, leaving=True)
        copying.append(time.perf_counter() - start)
    ctrl._keep = None  # the large array is not written
    study.store.unlock()
    assert statistics.median(marks) < 1e-4
    assert statistics.median(still) < 0.005
    assert statistics.median(copying) < 0.040


def test_memory_grows_by_one_copy_of_the_layer(make, tmp_path):
    """L9, memory: one copy of the layer is held besides it, two while a new copy is made."""
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    data = ctrl._layer_data[lid] = np.zeros((256, 256, 256), np.uint8)
    study = ctrl._keep
    study.has_work = True  # as after the first save

    def collect(turn):
        data[turn, 0, 0] = 1
        ctrl._keep_voxels_changed(lid)
        tracemalloc.reset_peak()
        # as _keep_save keeps them for the saver, which does not run here
        study.masks = ctrl._keep_collect(study, leaving=True)[1]
        traced = tracemalloc.get_traced_memory()  # (held, peak), before the comparison below allocates
        assert np.array_equal(study.masks[f"layer/{ctrl._layer_keys[lid]}"], data)  # a new copy was taken
        return traced

    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        first = collect(0)[0]
        later = [collect(turn) for turn in range(1, 11)]
    finally:
        tracemalloc.stop()
        ctrl._keep = None  # the large array is not written
        study.store.unlock()
    assert study.saver is None
    extra, one = 0.1 * data.nbytes, data.nbytes
    assert one <= first - before <= one + extra
    assert one <= later[-1][0] - before <= one + extra
    assert max(peak for _current, peak in later) - before <= 2 * one + extra


def _fill(data, content):
    if content == "block":
        data[40:200, 60:180, 50:210] = 1
    else:  # 8 values mixed at random in every voxel
        data[...] = np.random.default_rng(0).integers(1, 9, data.shape, np.uint8)


@pytest.mark.parametrize("content", ["block", "mixed"])
def test_the_label_read_at_the_end_of_a_stroke_finds_the_same_values(content):
    data = np.zeros((256, 256, 256), np.uint8)
    _fill(data, content)
    assert _label_ids(data) == [int(v) for v in np.unique(data) if int(v) != 0]


@pytest.mark.speed
@pytest.mark.parametrize("content", ["block", "mixed"])
def test_reading_the_label_at_the_end_of_a_stroke_is_not_slower(content):
    """L9: the whole label is read once when a stroke ends, in under 1.5 times what ``np.unique`` takes."""
    data = np.zeros((256, 256, 256), np.uint8)
    _fill(data, content)
    now, before = [], []
    for _ in range(5):
        start = time.perf_counter()
        ids = _label_ids(data)
        now.append(time.perf_counter() - start)
        start = time.perf_counter()
        old = [int(v) for v in np.unique(data) if int(v) != 0]
        before.append(time.perf_counter() - start)
        assert ids == old
    new_median, old_median = statistics.median(now), statistics.median(before)
    print(f"{content}: median read of the label: {new_median * 1000:.1f} ms, before {old_median * 1000:.1f} ms")
    assert new_median < 1.5 * old_median


def _paint_while_saving(make, tmp_path, monkeypatch, content):
    """Dabs alone, then while saves run.

    Returns the median time of a dab alone, the times of the dabs that overlapped a save, the number of all dabs
    made while saves ran, and the number of saves.
    """
    ctrl = _open(make(), tmp_path)
    scan = np.zeros((256, 256, 256), np.float32)
    ctrl._viewer_volume = ctrl._viewer_raw_volume = scan
    ctrl._viewer_frames = 1
    st = ctrl.state.viewer
    st.x_index = st.y_index = st.z_index = 128
    ctrl._render_viewer_views()
    lid = ctrl.on_viewer_paint_new_layer()
    data = ctrl._layer_data[lid]
    assert data.shape == scan.shape and data.dtype == np.uint8
    _fill(data, content)
    drawn = []
    ctrl._view.set_viewer_views = lambda views, **kw: drawn.append(kw.get("layers"))
    editor = ctrl._paint_editor(lid, data)
    editor.label = 3
    ctrl._layer_dirty.add(lid)
    editor.begin_stroke()
    ctrl._paint_stroke = {"layer": lid}  # the dabs below are inside an open stroke
    reads = []
    monkeypatch.setattr(viewer_module, "_label_ids", lambda vol: reads.append(1) or _label_ids(vol))
    count = [0]

    def dab():
        """(start, end) of one dab with its redraw, each at another place."""
        i = count[0] = count[0] + 1
        start = time.perf_counter()
        assert editor.stamp(2, 128, 20 + (i * 7) % 200, 20 + (i * 11) % 200) is not None
        ctrl._paint_refresh(lid)
        return start, time.perf_counter()

    dab()  # warm up
    reads.clear()
    alone = [dab() for _ in range(30)]
    assert drawn and drawn[-1]["xy"]  # the label is part of the picture

    # two contents, so that every save compresses and writes a file
    copies = [data.copy(order="K"), data.copy(order="K")]
    copies[1][0, 0, 0] = 2
    study = ctrl._keep
    writes, stop = [], threading.Event()
    save = study.store._save

    def timed(text, arrays):
        start = time.perf_counter()
        saved = save(text, arrays)
        writes.append((start, time.perf_counter()))
        return saved

    monkeypatch.setattr(study.store, "_save", timed)
    saver = work_store.Saver(study.store, interval=0.0)

    def write_again_and_again():
        turn = 0
        while not stop.is_set():
            saver.submit({}, {"layer/speed": copies[turn % 2]})
            saver.flush()
            turn += 1

    writer = threading.Thread(target=write_again_and_again)
    writer.start()
    during = []
    try:
        deadline = time.monotonic() + 60.0
        while (len(during) < 30 or len(writes) < 3) and time.monotonic() < deadline:
            during.append(dab())
        assert not reads  # the whole label is not read for a dab
        editor.end_stroke()
        ctrl._paint_stroke = None
        ctrl._paint_refresh(lid)
        assert len(reads) == 1  # read once when the stroke ends
    finally:
        stop.set()
        writer.join(60.0)
        saver.close(60.0)
        ctrl._keep = None  # the large array is not collected
        study.store.unlock()
    assert saver.state().ok and len(writes) >= 3
    overlapped = [b - a for a, b in during if any(a < end and start < b for start, end in writes)]
    return statistics.median(b - a for a, b in alone), overlapped, len(during), len(writes)


@pytest.mark.parametrize("content", ["block", "mixed"])
def test_painting_while_a_save_runs(make, tmp_path, monkeypatch, content):
    overlapped = _paint_while_saving(make, tmp_path, monkeypatch, content)[1]
    assert overlapped  # at least one dab was made while a save wrote


@pytest.mark.speed
@pytest.mark.parametrize("content", ["block", "mixed"])
def test_dab_speed_while_a_save_runs(make, tmp_path, monkeypatch, content):
    without, overlapped, during, saves = _paint_while_saving(make, tmp_path, monkeypatch, content)
    assert overlapped and len(overlapped) >= 0.8 * during  # the measurement is valid: the writes overlap the dabs
    with_saves = statistics.median(overlapped)
    print(f"{content}: median dab: {without * 1000:.1f} ms alone, {with_saves * 1000:.1f} ms "
          f"while {saves} saves ran")
    assert with_saves < 0.050


def test_the_label_colors_during_and_after_a_stroke(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)  # label 1
    layer, data = ctrl._layers.get(lid), ctrl._layer_data[lid]
    ctrl.select_layer(lid)
    ids = lambda: ctrl._layer_label_present[lid][1]  # noqa: E731
    second = ctrl.add_label_index(lid)
    ctrl.set_label_color(lid, second, (10, 20, 30))
    assert ids() == [1]
    drawn = []
    ctrl._view.set_viewer_views = lambda views, **kw: drawn.append(kw.get("layers"))
    assert ctrl.on_viewer_paint_press("xy", 5, 4, "paint", 1)
    colors = ctrl._layer_label_colors[lid]  # a new id has its color in the picture at once
    assert colors[second] == (10, 20, 30) and colors[1] == labeltable.palette_color(1) and ids() == [1, second]
    rgb = np.concatenate([np.asarray(plane[0]).reshape(-1, 3) for plane in drawn[-1]["xy"]])
    assert (rgb == (10, 20, 30)).all(axis=1).any()
    ctrl.on_viewer_paint_release()
    assert ids() == _label_ids(data) == [1, second]

    assert ctrl.on_viewer_paint_press("xy", 5, 4, "erase", 30)  # takes every voxel of the slice
    assert second not in np.unique(data) and second in ids()  # until the stroke ends
    ctrl.on_viewer_paint_release()
    assert ctrl._label_colors(layer, data) and ids() == _label_ids(data) and second not in ids()
    assert ctrl.on_viewer_paint_undo()
    ctrl._label_colors(layer, data)
    assert ids() == _label_ids(data) and second in ids()


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16, np.int16])
def test_label_ids_are_those_of_unique(dtype):
    vol = np.zeros((50, 60, 70), dtype)
    vol[1:40, 2:50, 3:60] = 1
    vol[5, 6, 7], vol[49, 59, 69], vol[20, 20, 20] = 200, 7, 3
    for view in (vol, np.asfortranarray(vol), vol[::2, 1:, ::-1], np.zeros_like(vol)):
        assert _label_ids(view) == [int(v) for v in np.unique(view) if v]


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
@pytest.mark.parametrize("low", [0, 1])
def test_label_ids_of_mixed_values_are_those_of_unique_without_0(dtype, low):
    vol = np.random.default_rng(0).integers(low, 9, (50, 60, 70)).astype(dtype)
    vol[0, 0, 0] = 255
    assert (0 in vol) == (low == 0)
    assert _label_ids(vol) == [int(v) for v in np.unique(vol) if v]


def test_a_painted_label_is_there_in_a_new_window(monkeypatch, tmp_path, gui_gate):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    _setup_window(monkeypatch, tmp_path)

    def opening(ctrl):
        monkeypatch.setattr(ctrl.dataset, "scan_entries", lambda: [])
        ctrl.start_keeping_work()
        ctrl._keep_open(ctrl.state.dataset.path)

    first = _open_window(tmp_path, before_load=opening)
    try:
        lid, data = _new_layer(first)
        first.mode("paint")
        first.stroke((5, 5), (12, 12))
        voxels = data.copy()
        assert voxels.any()
        first.ctrl._keep_leave()
    finally:
        close_root(first.root)
    second = _open_window(tmp_path, before_load=opening)
    try:
        assert second.pump(lambda: lid in second.ctrl._layers.ids())
        assert np.array_equal(second.ctrl._layer_data[lid], voxels)
        assert second.ctrl._selected_layer_id == lid and lid in second.ctrl._layer_dirty
        second.ctrl._keep_leave()
    finally:
        close_root(second.root)
