"""ROIs and the scan shown last are there again when a study is opened again (controller, no Tk window).

The studies are made of the phantom scans of tests/test_keep_work.py; the kept work goes to a temporary
``BRKRAW_CONFIG_HOME``. Scans 1 and 2 share a grid, scan 3 lies elsewhere.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import work_store
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, TimecourseRequest
from test_keep_work import _affine, _Rec, _StudyScan
from test_layer_safety import _nifti
from test_roi_timecourse import N, _Plot, _Queue, env  # noqa: F401  (controller patches on a 4D phantom)

#: folder name -> study UID
UIDS = {"one": "1.2.3", "moved": "1.2.3", "two": "4.5.6", "nouid": None, "other_nouid": None}


class _Bar(_Rec):
    """A view that also keeps what the bar says and what the window of kept work is given."""

    def __init__(self):
        super().__init__()
        self.notes, self.bar, self.opened = [], ("", None, False), None

    def set_work_note(self, text, *, fresh=None, earlier=False):
        self.bar = (text, fresh, earlier)
        if text:
            self.notes.append(text)

    def open_kept_work(self, **kw):
        self.opened = kw


@pytest.fixture
def make(env, monkeypatch, tmp_path):  # noqa: F811
    """``make()`` gives a controller as the application makes it; ``make(keep=False)`` one that keeps nothing."""
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    scans = {sid: _StudyScan(sid) for sid in (1, 2, 3)}
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scans[sid])
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", _affine)
    made = []

    def build(keep=True, scan_ids=(1, 2, 3)):
        ctrl = ViewerController()
        here = {"name": None}

        def submit(req):
            out = _Queue()
            if isinstance(req, LoadVolumeRequest):
                convert_worker._process_load_volume(req, out)
                ctrl._on_volume_result(out.items[0])
            elif isinstance(req, TimecourseRequest):
                convert_worker._process_timecourse(req, out)
                ctrl._on_timecourse_result(out.items[0])

        def open_dataset(path):
            if Path(path).name not in UIDS:
                raise ValueError("no study here")
            here["name"] = Path(path).name
            for store in (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans):
                store.clear()
            return SimpleNamespace(path=Path(path))

        def get_scan(sid):
            uid = UIDS[here["name"]]
            scan = scans[sid]
            scan.avail = {1: SimpleNamespace(file_visu_pars={} if uid is None else {"VisuStudyUid": f"<{uid}>"})}
            return scan

        ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
        ctrl._resolve_cycle_frames = lambda: N
        ctrl._view = _Bar()
        ctrl._timecourse_plot = _Plot()
        ctrl._timecourse_window = SimpleNamespace(winfo_exists=lambda: True)
        ctrl.state.viewer.space = "scanner"
        monkeypatch.setattr(ctrl.dataset, "open_dataset", open_dataset)
        monkeypatch.setattr(ctrl.dataset, "get_scan", get_scan)
        monkeypatch.setattr(ctrl.dataset, "scan_entries", lambda: [(sid, "") for sid in scan_ids])
        monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "")])
        if keep:
            ctrl.start_keeping_work()
        made.append(ctrl)
        return ctrl

    yield build
    for ctrl in made:
        ctrl._keep_leave()


def _open(ctrl, tmp_path, name="one"):
    assert ctrl.action_open_dataset(tmp_path / name)
    return ctrl


def _work(tmp_path, uid="1.2.3", name="one"):
    return work_store.work_dir(work_store.study_key(uid, tmp_path / name))


def _document(tmp_path, **kw):
    return json.loads((_work(tmp_path, **kw) / "work.json").read_text())


def _facts(ctrl):
    rois = [*ctrl._rois.values(), *ctrl._roi_waiting.values()]
    active = ctrl._active_roi_id
    return {
        r["id"]: (r["shape"], r["geometry"], r["axis"], r["index"], r["thickness"], r["color"], r["seq"],
                  r["grid"][:3], r["grid"][3].tolist(), r["scan_id"], r["where"], r["view"],
                  r["mask"].tolist(), r["id"] == active or bool(r.get("was_active") and r["id"] in ctrl._roi_waiting))
        for r in rois
    }


def _events(ctrl):
    seen = []
    ctrl._emit_viewer_event = lambda name, /, **kw: seen.append((name, kw.get("id")))
    return seen


def _draw(ctrl, geometry=(0, 2, 0, 1), **kw):
    return ctrl.set_roi("rect", geometry, axis=2, index=1, **kw)


def _poll(ctrl):
    ctrl._keep.collected = 0.0
    ctrl._keep_poll()
    if ctrl._keep.saver is not None:
        ctrl._keep.saver.flush(10.0)


def test_off_by_default_nothing_is_made(make, tmp_path):
    ctrl = _open(make(keep=False), tmp_path)
    _draw(ctrl)
    ctrl.on_close()
    assert not work_store.work_root().exists() and ctrl._keep is None


def test_nothing_drawn_makes_no_folder(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.action_select_scan(2)
    ctrl.on_viewer_roi_add()  # still empty
    _poll(ctrl)
    ctrl.action_close_dataset()
    assert not work_store.work_root().exists()


def test_draw_close_open_gives_every_field_back(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl, thickness=3)
    ctrl.set_roi("ellipse", (4.0, 3.0, 2.0, 2.0), axis=2, index=2)
    ctrl.set_roi_color("R1", "#102030")
    ctrl.on_viewer_roi_select("R1")
    ctrl.action_select_scan(3)
    _draw(ctrl, (1, 3, 1, 3))
    before = _facts(ctrl)
    ctrl.action_close_dataset()
    again = make()
    seen = _events(again)
    _open(again, tmp_path)
    assert again.state.dataset.selected_scan_id == 3 and again.state.dataset.selected_reco_id == 1
    assert _facts(again) == before
    assert [r["id"] for r in again.rois()] == ["R3"]
    assert [i for name, i in seen if name == "roi_added"] == ["R1", "R2", "R3"]
    assert again._view.notes[-1].startswith("Restored work of ") and again._view.notes[-1].endswith(": 3 ROIs")
    again.action_select_scan(1)
    assert [r["id"] for r in again.rois()] == ["R1", "R2"]


def test_the_view_of_an_underlay_is_kept(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    view = ("rect", (0.0, 2.0, 0.0, 1.0), 2, 1, (10, 8, 4), np.eye(4).tobytes())
    ctrl._rois["R1"]["view"] = view
    ctrl._publish_rois()
    ctrl.action_close_dataset()
    assert _open(ctrl, tmp_path)._rois["R1"]["view"] == view


def test_the_document_holds_no_path_series_or_job(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    _poll(ctrl)
    text = (_work(tmp_path) / "work.json").read_text()
    assert str(tmp_path) not in text
    entry = json.loads(text)["rois"][0]
    assert set(entry) == {"id", "shape", "geometry", "axis", "index", "thickness", "color", "seq", "grid",
                          "scan_id", "where", "active"}


def test_a_moved_study_and_one_without_uid(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    _open(ctrl, tmp_path, "moved")
    assert [r["id"] for r in ctrl.rois()] == ["R1"]
    _open(ctrl, tmp_path, "nouid")
    assert ctrl.rois() == []
    _draw(ctrl)
    _draw(ctrl, (1, 2, 1, 2))
    _open(ctrl, tmp_path, "other_nouid")
    assert ctrl.rois() == []
    _open(ctrl, tmp_path, "nouid")
    assert [r["id"] for r in ctrl.rois()] == ["R1", "R2"]


def test_two_studies_and_the_same_folder_again(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    _open(ctrl, tmp_path, "two")
    assert ctrl.rois() == [] and not ctrl._roi_waiting
    _draw(ctrl, (1, 3, 1, 3))
    _open(ctrl, tmp_path, "two")
    assert [r["geometry"] for r in ctrl.rois()] == [(1.0, 3.0, 1.0, 3.0)]
    _open(ctrl, tmp_path)
    assert [r["geometry"] for r in ctrl.rois()] == [(0.0, 2.0, 0.0, 1.0)]


def test_an_opening_that_fails_keeps_the_present_study(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    study = ctrl._keep
    with pytest.raises(ValueError):
        ctrl.action_open_dataset(tmp_path / "broken")
    assert ctrl._keep is study and not ctrl._keep_opening and [r["id"] for r in ctrl.rois()] == ["R1"]


def test_the_last_delete_saves_an_empty_list(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    _poll(ctrl)
    ctrl.clear_roi()
    ctrl.action_close_dataset()
    assert _document(tmp_path)["rois"] == []
    _open(ctrl, tmp_path)
    assert ctrl.rois() == [] and not any(s.startswith("Restored") for s in ctrl._view.notes[-2:])


def test_a_nifti_over_a_study_then_closing(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.action_select_scan(2)
    _draw(ctrl)
    _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    ctrl.action_close_dataset()
    document = _document(tmp_path)
    assert [e["id"] for e in document["rois"]] == ["R1"] and document["shown"] == {"scan": 2, "reco": 1}


def test_the_window_closing_writes_and_frees(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    assert ctrl.on_confirm_close()
    ctrl.on_close()
    assert len(_document(tmp_path)["rois"]) == 1
    store = work_store.WorkStore(work_store.study_key("1.2.3", None))
    assert store.lock() == work_store.LOCKED
    store.unlock()


def test_a_scan_that_is_gone_gives_the_first_scan(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.action_select_scan(3)
    _draw(ctrl)
    ctrl.action_close_dataset()
    again = _open(make(scan_ids=(1, 2)), tmp_path)
    assert again.state.dataset.selected_scan_id == 1
    assert again.rois() == [] and again._view.waiting == "1 ROI waits on scan 3"


def test_a_damaged_entry_and_mask_and_unknown_things_are_handed_on(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    for geometry in ((0, 2, 0, 1), (1, 2, 1, 2), (2, 3, 2, 3)):
        _draw(ctrl, geometry)
    ctrl.action_close_dataset()
    store = work_store.WorkStore(work_store.study_key("1.2.3", None))
    loaded = store.load()
    document = loaded.document
    arrays = {name: loaded.array(name) for name in loaded.names}
    document["rois"][0]["color"] = "nonsense"
    document["rois"][1]["later"] = {"a": 1}
    document["layers"] = [1, 2]
    arrays["layer/1"] = np.arange(4)
    first_mask = arrays["roi/R1"]
    store.save(document, arrays)
    store.unlock()
    damaged = _work(tmp_path) / store.load()._entries["roi/R3"]["file"]
    damaged.write_bytes(b"not an array")

    _open(ctrl, tmp_path)
    assert [r["id"] for r in ctrl.rois()] == ["R2"]
    assert ctrl._view.notes[-1].endswith(": 1 ROI, 2 could not be read")
    assert _draw(ctrl) == "R4"  # R1 and R3 are kept, not shown
    ctrl.action_close_dataset()
    loaded = work_store.WorkStore(work_store.study_key("1.2.3", None)).load()
    kept = {e["id"]: e for e in loaded.document["rois"]}
    assert set(kept) == {"R1", "R2", "R3", "R4"}
    assert kept["R1"]["color"] == "nonsense" and kept["R2"]["later"] == {"a": 1}
    assert loaded.document["layers"] == [1, 2] and np.array_equal(loaded.array("layer/1"), np.arange(4))
    assert np.array_equal(loaded.array("roi/R1"), first_mask)


def test_work_of_a_newer_version_is_not_touched(make, tmp_path):
    folder = _work(tmp_path)
    folder.mkdir(parents=True)
    (folder / "work.json").write_text('{"version": 99}')
    ctrl = _open(make(), tmp_path)
    assert "newer version" in ctrl._view.notes[-1] and ctrl.rois() == []
    _draw(ctrl)
    _poll(ctrl)
    ctrl.action_close_dataset()
    assert (folder / "work.json").read_text() == '{"version": 99}'


def test_two_controllers_on_one_study(make, tmp_path):
    first = _open(make(), tmp_path)
    _draw(first)
    _poll(first)
    second = _open(make(), tmp_path)
    assert second._view.notes[-1] == (
        "This study is open in another window: its ROIs are shown, changes here are not kept")
    assert [r["id"] for r in second.rois()] == ["R1"]
    _draw(second, (1, 2, 1, 2))
    _poll(second)
    second.action_close_dataset()
    assert len(_document(tmp_path)["rois"]) == 1


def test_a_damaged_file_of_a_study_in_use_is_left_to_its_holder(make, tmp_path):
    holder = work_store.WorkStore(work_store.study_key("1.2.3", None))
    assert holder.lock() == work_store.LOCKED
    (holder.folder / "work.json").write_text("{damaged")
    ctrl = _open(make(), tmp_path)
    assert ctrl._view.notes[-1] == "This study is open in another window: changes here are not kept"
    assert ctrl.rois() == [] and (holder.folder / "work.json").read_text() == "{damaged"
    holder.unlock()


def test_work_made_by_another_window_after_the_opening_is_taken_in(make, tmp_path):
    late = _open(make(), tmp_path)
    early = _open(make(), tmp_path)
    _draw(early)
    early.action_close_dataset()
    _draw(late, (1, 2, 1, 2))
    late.action_close_dataset()
    assert sorted(e["id"] for e in _document(tmp_path)["rois"]) == ["R1", "R2"]


def test_a_failing_disk_says_so_once_and_works_again(make, tmp_path, monkeypatch):
    ctrl = _open(make(), tmp_path)
    write = work_store._write_file

    def full(target, writer):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(work_store, "_write_file", full)
    _draw(ctrl)
    _poll(ctrl)
    ctrl._keep_poll()
    _draw(ctrl, (1, 2, 1, 2))
    _poll(ctrl)
    ctrl._keep_poll()
    full_note = "Your work is not being saved: the disk is full. Trying again."
    assert ctrl._view.notes.count(full_note) == 1
    monkeypatch.setattr(work_store, "_write_file", write)
    _draw(ctrl, (2, 3, 2, 3))
    _poll(ctrl)
    ctrl._keep_poll()
    assert ctrl._view.notes.count("Your work is saved again.") == 1
    assert len(_document(tmp_path)["rois"]) == 3


def test_a_store_that_raises_stops_nothing(make, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("broken store")

    monkeypatch.setattr(work_store.WorkStore, "lock", broken)
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    _poll(ctrl)
    ctrl.action_close_dataset()
    ctrl.on_close()
    assert not ctrl.state.dataset.is_open


@pytest.mark.speed
def test_speed_of_saving_marking_and_collecting(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    mask = np.zeros((256, 256), bool)
    mask[10:200, 10:200] = True
    roi = ctrl._rois["R1"]
    for n in range(2, 51):
        ctrl._rois[f"R{n}"] = dict(roi, id=f"R{n}", seq=n, mask=mask.copy())
    ctrl._rois["R1"] = dict(roi, mask=mask.copy())
    marks, collects = [], []
    for _ in range(200):
        start = time.perf_counter()
        ctrl._keep_mark()
        marks.append(time.perf_counter() - start)
    ctrl._keep_collect(ctrl._keep)
    for _ in range(20):
        start = time.perf_counter()
        _document_now, ctrl._keep.masks = ctrl._keep_collect(ctrl._keep)
        collects.append(time.perf_counter() - start)
    ctrl._rois.clear()
    assert statistics.median(marks) < 1e-4
    assert statistics.median(collects) < 0.020
