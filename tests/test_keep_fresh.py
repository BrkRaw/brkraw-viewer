"""The note of an opening, start fresh, earlier work and the setting ``viewer.work.keep``.

The studies, the controller and the helpers are those of tests/test_keep_store_rois.py; the kept work goes to
a temporary ``BRKRAW_CONFIG_HOME``. The last tests use a real window (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb).

Clauses: F1 test_the_note_stays_when_another_message_comes, test_the_note_goes_with_its_study,
test_work_that_cannot_be_read_at_the_opening,
test_a_first_save_that_finds_the_study_in_another_window,
test_the_in_use_text_takes_the_place_of_an_opening_note, test_a_later_failed_save_stays_in_the_status_bar;
F2 test_the_buttons_of_the_bar, test_in_another_window;
F3 test_when_the_work_of_the_study_can_be_opened, test_the_list_of_states; F4 test_start_fresh,
test_nothing_to_set_aside, test_the_button_follows_what_can_be_set_aside,
test_start_fresh_twice_within_one_second; F5 test_back_and_forth_gives_every_fact,
test_go_back_when_the_present_state_has_no_work;
F6 test_setting_aside_is_one_rename, test_arrays_of_a_state_set_aside_stay,
test_a_process_killed_between_the_two_renames,
test_a_damaged_and_a_newer_state; F7 test_a_disk_that_fails_at_every_step, test_in_another_window,
test_newer_work_and_a_failing_save,
test_while_something_else_is_shown; F8 test_the_setting_off_on_and_wrong, test_the_setting_in_the_config_tab;
F9 test_listing_reads_no_array, test_an_opening_with_twenty_states_is_not_slower,
test_the_bar_and_the_window_ask_for_no_image; F10, F11
test_the_bar_menu_and_window, test_a_blocked_window.
"""
from __future__ import annotations

import logging
import os
import shutil
import statistics
import subprocess
import sys
import time

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.services import work_store
from brkraw_viewer.app.services.viewer_config import default_viewer_config
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, TimecourseRequest
from test_keep_store_labels import _facts as _label_facts
from test_keep_store_labels import _paint
from test_keep_store_rois import _Bar, _document, _draw, _facts, _open, _poll, _work, make  # noqa: F401
from test_keep_store_sources import _file, _settle
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)

FRESH = "Started fresh; the work of before is kept under Earlier work"


@pytest.fixture(autouse=True)
def bar_button(monkeypatch):
    """The view of these tests also takes the state of the button Start fresh."""
    def set_work_fresh(self, why):
        self.bar = (self.bar[0], why, self.bar[2])

    monkeypatch.setattr(_Bar, "set_work_fresh", set_work_fresh, raising=False)


def _states(ctrl):
    return ctrl._keep.store.shelved()


def _note(ctrl):
    return ctrl._view.bar[0]


def _disk(tmp_path):
    folder = _work(tmp_path)
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.name != "lock"}


def _screen(ctrl):
    """The facts of everything that is shown."""
    _settle(ctrl)
    layers = []
    for layer in list(ctrl._layers)[1:]:
        layers.append(_label_facts(ctrl, layer.id)[:-1])
    return _facts(ctrl), layers, ctrl.underlay_choice


def _config(tmp_path, value):
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    (folder / "config.yaml").write_text(f"viewer:\n  work:\n    keep: {value}\n", encoding="utf-8")


def _work_of_every_kind(ctrl, tmp_path):
    _file(tmp_path / "map.nii.gz", ctrl)
    ctrl.add_nifti_layer(tmp_path / "map.nii.gz")
    _paint(ctrl)
    ctrl.set_underlay(2, 1)
    _draw(ctrl)


def _restored(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.action_close_dataset()
    return _open(make(), tmp_path)


def test_the_note_stays_when_another_message_comes(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    note = _note(ctrl)
    assert note.startswith("Restored work of ") and note.endswith(": 1 ROI")
    ctrl._notify_full_needed("ROI time series")
    _poll(ctrl)
    assert _note(ctrl) == note and ctrl._view.status[-1].startswith("ROI time series: ")
    assert not any(s.startswith("Restored") for s in ctrl._view.status)
    ctrl.action_close_dataset()
    assert _note(ctrl) == ""


def test_the_note_goes_with_its_study(make, tmp_path):
    ctrl = _open(make(), tmp_path, "two")
    _draw(ctrl)
    _draw(ctrl, (1, 2, 1, 2))
    ctrl.action_close_dataset()
    ctrl = _restored(make, tmp_path)
    one = _note(ctrl)
    assert one.endswith(": 1 ROI")
    _open(ctrl, tmp_path, "nouid")  # no kept work
    assert ctrl._view.bar == ("", None, False)
    _open(ctrl, tmp_path, "two")
    assert _note(ctrl).startswith("Restored work of ") and _note(ctrl).endswith(": 2 ROIs")
    _open(ctrl, tmp_path)  # straight from one note to the other
    assert _note(ctrl) == one
    ctrl.action_close_dataset()
    assert ctrl._view.bar == ("", None, False)


def test_work_that_cannot_be_read_at_the_opening(make, tmp_path, monkeypatch):
    _restored(make, tmp_path).action_close_dataset()

    def unreadable(*_a, **_kw):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as patch:
        patch.setattr(work_store.WorkStore, "_read_document", unreadable)
        ctrl = _open(make(), tmp_path)
    note = "Work not saved: OSError: [Errno 5] Input/output error"
    assert ctrl._view.bar == (note, None, False)
    ctrl._notify_full_needed("ROI time series")
    _poll(ctrl)
    assert _note(ctrl) == note and ctrl._view.status[-1].startswith("ROI time series: ")


def test_a_first_save_that_finds_the_study_in_another_window(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    assert ctrl._view.notes == []  # no kept work: no opening note
    holder = work_store.WorkStore(work_store.study_key("1.2.3", None))
    assert holder.lock() == work_store.LOCKED
    try:
        _draw(ctrl)
        _poll(ctrl)
        note = "This study is open in another window: changes here are not kept"
        assert ctrl._view.bar == (note, None, False)
        ctrl._notify_full_needed("ROI time series")
        _poll(ctrl)
        assert _note(ctrl) == note and ctrl._view.status[-1].startswith("ROI time series: ")
    finally:
        holder.unlock()


def test_the_in_use_text_takes_the_place_of_an_opening_note(make, tmp_path, monkeypatch):
    _restored(make, tmp_path).action_close_dataset()
    before = _disk(tmp_path)

    def no_lock(*_a, **_kw):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as patch:
        patch.setattr(work_store.WorkStore, "_acquire", no_lock)  # lock() gives FAILED at the opening
        ctrl = _open(make(), tmp_path)
    assert _note(ctrl).startswith("Restored work of ")
    holder = work_store.WorkStore(work_store.study_key("1.2.3", None))
    assert holder.lock() == work_store.LOCKED
    try:
        _draw(ctrl, (1, 2, 1, 2))
        _poll(ctrl)
        note, fresh, earlier = ctrl._view.bar
        assert note == "This study is open in another window: changes here are not kept"
        assert fresh in (None, "This study is open in another window") and not earlier
        assert _disk(tmp_path) == before
    finally:
        holder.unlock()


def test_a_later_failed_save_is_said_in_the_bar(make, tmp_path, monkeypatch):
    ctrl = _restored(make, tmp_path)
    bar = ctrl._view.bar
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _fail)
        _draw(ctrl, (1, 2, 1, 2))
        _poll(ctrl)
        ctrl._keep_poll()  # the failure is seen
    assert ctrl._view.bar[0] == "Your work is not being saved: the disk is full. Trying again."
    assert ctrl._view.bar[1] == "The last save failed: OSError: [Errno 28] No space left on device"
    _draw(ctrl, (2, 3, 1, 2))
    _poll(ctrl)
    ctrl._keep_poll()
    assert ctrl._view.bar == ("Your work is saved again.", bar[1], bar[2])


def test_the_buttons_of_the_bar(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    assert ctrl._view.bar[1:] == ("", False)  # Start fresh, and nothing earlier
    assert ctrl.on_start_fresh()
    assert ctrl._view.bar == (FRESH, None, True)
    ctrl.action_close_dataset()
    again = _open(make(), tmp_path)
    assert again._view.bar == ("No current work; 1 earlier state is kept", None, True)
    _draw(again)
    again.action_close_dataset()
    third = _open(make(), tmp_path)
    assert third._view.bar[1:] == ("", True) and third._view.bar[0].startswith("Restored work of ")


def test_when_the_work_of_the_study_can_be_opened(make, tmp_path):
    ctrl = make()
    assert not ctrl.kept_work_enabled()
    _open(ctrl, tmp_path)
    assert not ctrl.kept_work_enabled()  # nothing is kept yet
    _draw(ctrl)
    assert ctrl.kept_work_enabled()
    ctrl.action_close_dataset()
    assert not ctrl.kept_work_enabled()


def test_the_list_of_states(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    ctrl.on_start_fresh()
    _paint(ctrl)
    _draw(ctrl)
    _draw(ctrl, (1, 2, 1, 2))
    ctrl.on_start_fresh()
    ctrl.on_open_kept_work()
    opened = ctrl._view.opened
    assert opened["folder"] == str(_work(tmp_path)) and opened["blocked"] == ""
    assert not opened["can_start_fresh"]
    newest, oldest = opened["states"]
    assert (newest.rois, newest.layers, oldest.rois, oldest.layers) == (2, 1, 1, 0)
    assert newest.time >= oldest.time and newest.size > oldest.size > 0 and not newest.reason


def test_start_fresh(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _work_of_every_kind(ctrl, tmp_path)
    ctrl.action_select_scan(2)
    assert ctrl._layer_dirty
    asked = []
    ctrl._ask_unsaved_labels = lambda names: asked.append(names)
    assert ctrl.on_start_fresh() and not asked
    assert ctrl.rois() == [] and not ctrl._roi_waiting and ctrl._layers.ids() == ["base"]
    assert ctrl.underlay_choice is None and not ctrl._layer_data and not ctrl._layer_dirty
    assert (ctrl.state.dataset.selected_scan_id, ctrl.state.dataset.selected_reco_id) == (2, 1)
    assert _note(ctrl) == FRESH and not (_work(tmp_path) / "work.json").exists()
    (state,) = _states(ctrl)
    assert (state.rois, state.layers) == (1, 2)
    stamp = time.strftime("%Y%m%dT%H%M%S", time.localtime(state.time))
    assert state.name == f"work-{stamp}.json"  # under its time
    _draw(ctrl)
    assert [r["id"] for r in ctrl.rois()] == ["R1"]


def test_nothing_to_set_aside(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    ctrl.on_start_fresh()
    before = _disk(tmp_path)
    assert not ctrl.on_start_fresh() and _disk(tmp_path) == before
    assert _note(ctrl) == "Start fresh did not happen: Nothing to set aside"


def test_the_button_follows_what_can_be_set_aside(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    note = _note(ctrl)
    assert ctrl._view.bar[1] == ""
    ctrl.on_viewer_roi_delete("R1")
    _poll(ctrl)
    assert ctrl._view.bar == (note, "Nothing to set aside", False)
    _draw(ctrl)
    _poll(ctrl)
    assert ctrl._view.bar == (note, "", False)
    _file(tmp_path / "map.nii.gz", ctrl)
    ctrl.nifti_show(tmp_path / "map.nii.gz")
    ctrl._keep_poll()
    assert ctrl._view.bar == (note, "A file or an image of an extension is shown: go back to the scan first", False)
    ctrl.action_select_scan(1)
    ctrl._keep_poll()
    assert ctrl._view.bar == (note, "", False)


def test_start_fresh_twice_within_one_second(make, tmp_path, monkeypatch):
    monkeypatch.setattr(work_store, "_STAMP", "20200101T000000")
    ctrl = _restored(make, tmp_path)
    assert ctrl.on_start_fresh()
    _draw(ctrl)
    assert ctrl.on_start_fresh()
    assert sorted(ctrl._keep.store.shelved_names()) == [
        "work-20200101T000000-1.json", "work-20200101T000000.json"]


def test_back_and_forth_gives_every_fact(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _work_of_every_kind(ctrl, tmp_path)
    one = _screen(ctrl)
    assert ctrl.on_start_fresh()
    _paint(ctrl, row=1, col=5)
    _draw(ctrl, (1, 2, 1, 2))
    two = _screen(ctrl)
    for expected, kept in ((one, two), (two, one), (one, two)):
        (state,) = _states(ctrl)
        assert ctrl.on_go_back(state.name)
        assert _screen(ctrl) == expected
        assert _note(ctrl).startswith("Restored work of ") and len(_states(ctrl)) == 1
    assert ctrl._view.bar[1:] == ("", True)


def test_go_back_when_the_present_state_has_no_work(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    assert ctrl.on_start_fresh()
    (state,) = _states(ctrl)
    assert ctrl.on_go_back(state.name)
    assert [r["id"] for r in ctrl.rois()] == ["R1"] and _states(ctrl) == []
    assert ctrl._view.bar[1:] == ("", False)


def test_setting_aside_is_one_rename(make, tmp_path, monkeypatch):
    ctrl = _restored(make, tmp_path)
    _poll(ctrl)
    before = _disk(tmp_path)
    rename, replace, moves = os.rename, os.replace, []

    def seen(move):
        def call(src, dst):
            moves.append((os.path.basename(str(src)), os.path.basename(str(dst))))
            move(src, dst)

        return call

    store = ctrl._keep.store
    with monkeypatch.context() as patch:
        patch.setattr(work_store.os, "rename", seen(rename))
        patch.setattr(work_store.os, "replace", seen(replace))
        name = store.shelve()
    assert moves == [("work.json", name)]
    after = _disk(tmp_path)
    assert after.pop(name) == before.pop("work.json") and after == before  # the arrays stay


def test_arrays_of_a_state_set_aside_stay(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    _draw(ctrl)
    _poll(ctrl)
    data = ctrl._layer_data[lid].copy()
    arrays = {p.name for p in _work(tmp_path).glob("array-*")}
    assert ctrl.on_start_fresh()
    lid = None
    for n in range(10):
        lid = _paint(ctrl, lid, row=1 + n % 5, col=1 + n % 3, label=n + 2)
        _draw(ctrl, (n % 3, n % 3 + 2, 0, 1))
        ctrl._keep.copies.clear()
        _poll(ctrl)
    assert arrays <= {p.name for p in _work(tmp_path).glob("array-*")}
    assert ctrl.on_go_back(_states(ctrl)[-1].name)
    (restored,) = [lay.id for lay in ctrl._layers if lay.kind == "label"]
    assert np.array_equal(ctrl._layer_data[restored], data)


def test_a_process_killed_between_the_two_renames(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    ctrl.on_start_fresh()
    _draw(ctrl)
    ctrl.action_close_dataset()
    key = work_store.study_key("1.2.3", None)
    script = (
        "import os\n"
        "from brkraw_viewer.app.services import work_store\n"
        f"store = work_store.WorkStore({key!r})\n"
        "assert store.lock() == work_store.LOCKED\n"
        "store.shelve()\n"
        "os._exit(7)\n"
    )
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    assert subprocess.run([sys.executable, "-c", script], env=environment).returncode == 7
    again = _open(make(), tmp_path)
    assert _note(again) == "No current work; 2 earlier states are kept" and len(_states(again)) == 2


def test_a_damaged_and_a_newer_state(make, tmp_path):
    ctrl = _restored(make, tmp_path)
    ctrl.on_start_fresh()
    folder = _work(tmp_path)
    (folder / "work-20000101T000000.json").write_text("{damaged")
    (folder / "work-20000102T000000.json").write_text('{"version": 99}')
    orphan = folder / f"array-{'0' * 64}.npz"
    orphan.write_bytes(b"x")
    reasons = {s.name: s.reason for s in _states(ctrl)}
    assert reasons["work-20000101T000000.json"] == "The file is damaged"
    assert reasons["work-20000102T000000.json"] == "Saved by a newer version"
    _draw(ctrl)
    _poll(ctrl)
    assert orphan.exists()  # all arrays stay while a set-aside file cannot be read
    before = _disk(tmp_path)
    for name, reason in reasons.items():
        if reason:
            assert not ctrl.on_go_back(name) and _note(ctrl) == f"Not gone back: {reason}"
    assert _disk(tmp_path) == before


def _fail(*_a, **_kw):
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("step", ["save", "set aside", "choose"])
def test_a_disk_that_fails_at_every_step(make, tmp_path, monkeypatch, step):
    ctrl = _restored(make, tmp_path)
    ctrl.on_start_fresh()
    _draw(ctrl, (1, 2, 1, 2))
    _poll(ctrl)
    replace, failed = os.replace, []

    def no_choice(src, dst):
        if os.path.basename(str(src)).startswith("work-") and not failed:
            failed.append(src)  # once: the undo works
            _fail()
        replace(src, dst)

    actions = {"save": [ctrl.on_start_fresh, lambda: ctrl.on_go_back(_states(ctrl)[0].name)],
               "set aside": [ctrl.on_start_fresh, lambda: ctrl.on_go_back(_states(ctrl)[0].name)],
               "choose": [lambda: ctrl.on_go_back(_states(ctrl)[0].name)]}[step]
    for number, act in enumerate(actions):
        if step == "save":
            _draw(ctrl, (number, number + 2, 2, 3))  # not on the disk yet
        screen, disk = _facts(ctrl), _disk(tmp_path)
        with monkeypatch.context() as patch:
            if step == "save":
                patch.setattr(work_store, "_write_file", _fail)
            elif step == "set aside":
                patch.setattr(work_store.os, "rename", _fail)
            else:
                patch.setattr(work_store.os, "replace", no_choice)
            assert not act()
        assert _facts(ctrl) == screen and _disk(tmp_path) == disk
        assert "No space left on device" in _note(ctrl)
        _poll(ctrl)  # the disk works again: a failed save is tried again


def test_in_another_window(make, tmp_path):
    first = _restored(make, tmp_path)
    assert first.on_start_fresh()
    _draw(first)
    _poll(first)
    (state,) = _states(first)
    second = _open(make(), tmp_path)
    before = _disk(tmp_path)
    assert _note(second) == "This study is open in another window: its ROIs are shown, changes here are not kept"
    assert second._view.bar[1:] == ("This study is open in another window", True)
    assert not second.on_start_fresh()
    assert not second.on_go_back(state.name)
    assert _note(second) == "Not gone back: This study is open in another window"
    second.on_open_kept_work()
    assert second._view.opened["blocked"] == "This study is open in another window"
    assert _disk(tmp_path) == before and [r["id"] for r in first.rois()] == ["R1"]


def test_newer_work_and_a_failing_save(make, tmp_path, monkeypatch):
    ctrl = _restored(make, tmp_path)
    assert ctrl.on_start_fresh()
    _draw(ctrl)
    _poll(ctrl)
    (state,) = _states(ctrl)
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _fail)
        _draw(ctrl, (1, 2, 1, 2))
        _poll(ctrl)
        ctrl.on_open_kept_work()
        assert ctrl._view.opened["blocked"].startswith("The last save failed: ")
        assert not ctrl.on_start_fresh()
        assert not ctrl.on_go_back(state.name) and _note(ctrl).startswith("Not gone back: The last save failed: ")
    ctrl.action_close_dataset()
    (_work(tmp_path) / "work.json").write_text('{"version": 99}')
    again = _open(make(), tmp_path)
    assert again.kept_work_enabled()
    assert "newer version" in _note(again) and again._view.bar[1] is None
    again.on_open_kept_work()
    assert "newer version" in again._view.opened["blocked"] and not again.on_start_fresh()
    assert not again.on_go_back(state.name)
    assert (_work(tmp_path) / "work.json").read_text() == '{"version": 99}'


@pytest.mark.parametrize("shown", ["NIfTI file", "image of an extension"])
def test_while_something_else_is_shown(make, tmp_path, shown):
    ctrl = _restored(make, tmp_path)
    assert ctrl.on_start_fresh()
    _draw(ctrl, (1, 2, 1, 2))
    _poll(ctrl)
    grid = ctrl._display_grid()
    if shown == "NIfTI file":
        _file(tmp_path / "map.nii.gz", ctrl)
        ctrl.nifti_show(tmp_path / "map.nii.gz")
        assert ctrl.external_mode
    else:
        ctrl.viewer_api.show_derived(np.ones(grid.shape, np.float32), np.array(grid.affine), name="map")
        assert ctrl.viewer_api.derived_name == "map"
    _poll(ctrl)
    (state,) = _states(ctrl)
    before = _disk(tmp_path)
    why = "A file or an image of an extension is shown: go back to the scan first"
    assert not ctrl.on_start_fresh() and _note(ctrl) == f"Start fresh did not happen: {why}"
    assert not ctrl.on_go_back(state.name) and _note(ctrl) == f"Not gone back: {why}"
    ctrl.on_open_kept_work()
    assert ctrl._view.opened["blocked"] == why
    assert _disk(tmp_path) == before

    if shown == "NIfTI file":
        ctrl.action_select_scan(1)
        assert not ctrl.external_mode
    else:
        ctrl.viewer_api.close_derived()
    assert ctrl.on_start_fresh() and ctrl.rois() == [] and len(_states(ctrl)) == 2
    assert ctrl.on_go_back(state.name) and [r["id"] for r in ctrl.rois()] == ["R1"]


def test_the_setting_off_on_and_wrong(make, tmp_path, caplog):
    ctrl = _restored(make, tmp_path)
    ctrl.action_close_dataset()
    before = _disk(tmp_path)
    _config(tmp_path, "no")
    off = _open(make(), tmp_path)
    assert off.rois() == [] and off._keep is None and not off.kept_work_enabled() and _note(off) == ""
    _draw(off, (1, 2, 1, 2))
    off._keep_poll()
    holder = work_store.WorkStore(work_store.study_key("1.2.3", None))
    assert holder.lock() == work_store.LOCKED  # no lock was taken
    holder.unlock()
    off.action_close_dataset()
    other = _open(make(), tmp_path, "two")
    _draw(other)
    other.action_close_dataset()
    assert _disk(tmp_path) == before and not _work(tmp_path, uid="4.5.6", name="two").exists()
    _config(tmp_path, "yes")
    on = _open(make(), tmp_path)
    assert [r["id"] for r in on.rois()] == ["R1"]
    on.action_close_dataset()
    _config(tmp_path, "perhaps")
    ctrl = make()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        _open(ctrl, tmp_path)
    assert [r["id"] for r in ctrl.rois()] == ["R1"]
    assert sum("viewer.work.keep" in r.getMessage() for r in caplog.records) == 1
    _config(tmp_path, "no")  # read at every opening of the same window: no restart
    ctrl.action_close_dataset()
    _open(ctrl, tmp_path)
    assert ctrl.rois() == [] and ctrl._keep is None
    _config(tmp_path, "yes")
    ctrl.action_close_dataset()
    _open(ctrl, tmp_path)
    assert [r["id"] for r in ctrl.rois()] == ["R1"]


def test_the_setting_in_the_config_tab(tmp_path, monkeypatch):
    from brkraw_viewer.ui.tabs.config import settings_form as sf

    assert default_viewer_config()["work"]["keep"] is True
    (field,) = [f for f in sf.builtin_fields() if f.key == "viewer.work.keep"]
    assert (field.type, field.section) == ("bool", "Viewer > Work") and field.section in sf.SECTIONS
    assert field.description == ("Keep ROIs, labels and layers of each study and put them back when it is "
                                 "opened again")


def test_listing_reads_no_array(make, tmp_path, monkeypatch):
    ctrl = _restored(make, tmp_path)
    ctrl.on_start_fresh()
    _draw(ctrl)
    ctrl.action_close_dataset()
    with monkeypatch.context() as patch:
        patch.setattr(work_store.WorkStore, "shelved", _fail)  # an opening only counts the files
        again = _open(make(), tmp_path)
    assert again._view.bar[2]
    monkeypatch.setattr(work_store, "_read_array", _fail)
    assert len(_states(again)) == 1


@pytest.mark.speed
def test_an_opening_with_twenty_states_is_not_slower(make, tmp_path):
    ctrl = _restored(make, tmp_path)

    def median():
        times = []
        for _ in range(11):
            ctrl.action_close_dataset()
            start = time.perf_counter()
            _open(ctrl, tmp_path)
            times.append(time.perf_counter() - start)
        return statistics.median(times)

    without = median()
    folder = _work(tmp_path)
    for n in range(20):
        shutil.copy(folder / "work.json", folder / f"work-20000101T0000{n:02d}.json")
    assert median() - without < 0.020


def test_the_bar_and_the_window_ask_for_no_image(make, tmp_path):
    ctrl = make()
    asked = []
    submit = ctrl._worker.submit
    ctrl._worker.submit = lambda req: (asked.append(req), submit(req))

    def images():
        return [r for r in asked if isinstance(r, (LoadVolumeRequest, TimecourseRequest))]

    _open(ctrl, tmp_path)
    _draw(ctrl)
    assert {type(r) for r in images()} == {LoadVolumeRequest, TimecourseRequest}  # both are counted
    assert ctrl.on_start_fresh()
    _draw(ctrl)
    _poll(ctrl)
    note = _note(ctrl)
    asked.clear()
    ctrl._keep_show("")  # the bar is closed
    _poll(ctrl)
    ctrl._keep_show(note)  # and shown
    _poll(ctrl)
    ctrl.on_open_kept_work()
    assert len(ctrl._view.opened["states"]) == 1
    ctrl._view.opened = None
    _poll(ctrl)
    assert images() == []


def _inside(widget, top):
    assert widget.winfo_ismapped(), widget
    assert widget.winfo_width() >= widget.winfo_reqwidth(), widget
    assert widget.winfo_height() >= widget.winfo_reqheight(), widget
    for start, size in (("winfo_rootx", "winfo_width"), ("winfo_rooty", "winfo_height")):
        low, first = getattr(top, start)(), getattr(widget, start)()
        assert low <= first and first + getattr(widget, size)() <= low + getattr(top, size)(), widget


def _apart(widgets):
    boxes = [(w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()) for w in widgets]
    for i, (x, y, w, h) in enumerate(boxes):
        for u, v, p, q in boxes[i + 1:]:
            assert x + w <= u or u + p <= x or y + h <= v or v + q <= y, boxes


@pytest.mark.parametrize("size", [(1100, 700), (1440, 940)])
def test_the_bar_menu_and_window(make, tmp_path, monkeypatch, gui_gate, size):
    import tkinter as tk

    from brkraw_viewer.ui import assets
    from brkraw_viewer.ui.main.window import MainWindow
    from test_paint_tool_gui import _destroy_root

    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: default_viewer_config())
    first = _open(make(), tmp_path)
    _draw(first)
    first.action_close_dataset()
    assets._load_icon_cached.cache_clear()
    root = tk.Tk()
    try:
        root.geometry(f"{size[0]}x{size[1]}+0+0")
        ctrl = make()
        ctrl._view = ctrl._timecourse_plot = ctrl._timecourse_window = None
        win = MainWindow(root, ctrl)

        def settle():
            for _ in range(5):
                root.update()

        def entry_state():
            win.top.refresh_load_menu()
            return str(win.top.load_menu.entrycget("Work of this study...", "state"))

        settle()
        bar = win.work_bar
        assert not bar.winfo_ismapped() and entry_state() == "disabled"
        _open(ctrl, tmp_path)
        root.geometry(f"{size[0]}x{size[1]}+0+0")
        settle()
        assert bar.text.startswith("Restored work of ") and entry_state() == "normal"
        ctrl._notify_full_needed("ROI time series")
        settle()
        assert bar.label.cget("text") == bar.text and win._status_var.get().startswith("ROI time series")
        shown = [bar.label, bar.fresh_button, bar.close_button]
        for widget in shown[1:]:
            _inside(widget, root)
        _apart(shown)
        assert bar.winfo_rooty() + bar.winfo_height() == win.status.winfo_rooty()  # directly above
        assert not bar.earlier_button.winfo_ismapped()

        loads = []
        submit = ctrl._worker.submit
        ctrl._worker.submit = lambda req: (loads.append(req), submit(req))
        note = bar.text
        bar.close_button.invoke()
        _poll(ctrl)
        settle()
        assert not bar.winfo_ismapped()
        win.set_work_fresh("Nothing to set aside")  # a closed bar is not shown again by it
        settle()
        assert not bar.winfo_ismapped()
        win.top.load_menu.invoke("Work of this study...")
        settle()
        win.kept_work_window.close_button.invoke()
        settle()
        win.set_work_note(note * 8, fresh="", earlier=True)
        settle()
        assert bar.label.cget("text").endswith("...") and bar.tip.text == note * 8
        for widget in (bar.fresh_button, bar.earlier_button, bar.close_button):
            _inside(widget, root)
        win.set_work_fresh("Nothing to set aside")
        assert bar.fresh_button.instate(["disabled"]) and bar.fresh_tip.text == "Nothing to set aside"
        win.set_work_fresh("")
        assert bar.fresh_button.instate(["!disabled"])
        assert not [r for r in loads if isinstance(r, (LoadVolumeRequest, TimecourseRequest))]
        ctrl._worker.submit = submit

        bar.fresh_button.invoke()
        settle()
        assert bar.text == FRESH and ctrl.rois() == []
        bar.earlier_button.invoke()
        settle()
        window = win.kept_work_window
        buttons = [window.back_button, window.fresh_button, window.close_button]
        for widget in [window.tree, window.folder_entry, *buttons]:
            _inside(widget, window.window)
        _apart([window.tree, window.folder_entry, *buttons])
        assert window.folder_entry.get() == str(_work(tmp_path))
        window.folder_entry.selection_range(0, "end")  # it can be selected and copied
        assert window.folder_entry.selection_get() == str(_work(tmp_path))
        assert [b.cget("text") for b in buttons] == ["Go back to this", "Start fresh", "Close"]
        assert window.window.title() == "Work of this study"
        (state,) = _states(ctrl)
        row = window.tree.item(state.name, "values")
        assert row[0] == time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(state.time))
        assert [str(v) for v in row[1:3]] == ["1", "0"] and str(row[3]).endswith((" B", " KB"))
        assert str(window.folder_entry.cget("state")) == "readonly"
        assert window.back_button.instate(["!disabled"]) and window.fresh_button.instate(["disabled"])
        assert window.tree.selection() == (state.name,)  # the newest readable state is selected
        window.tree.selection_set(window.tree.get_children()[0])
        settle()
        window.back_button.invoke()
        settle()
        assert not window.winfo_exists() and [r["id"] for r in ctrl.rois()] == ["R1"]
        win.top.load_menu.invoke("Work of this study...")
        settle()
        window = win.kept_work_window
        window.close_button.invoke()
        assert not window.winfo_exists()
        ctrl.action_close_dataset()
        settle()
        assert not bar.winfo_ismapped() and entry_state() == "disabled"
        assert "rois" in _document(tmp_path)
    finally:
        _destroy_root(root)


def test_a_blocked_window(gui_gate):
    import tkinter as tk

    from brkraw_viewer.ui import assets
    from brkraw_viewer.ui.windows.kept_work import KeptWorkWindow
    from test_paint_tool_gui import _destroy_root

    assets._load_icon_cached.cache_clear()
    root = tk.Tk()
    try:
        why = "This study is open in another window"
        state = work_store.Shelved("work-20000101T000000.json", 0.0, 1, 0, 10)
        window = KeptWorkWindow(root, folder="folder", states=[state], blocked=why, can_start_fresh=True,
                                on_go_back=_fail, on_start_fresh=_fail)
        window.tree.selection_set(state.name)
        root.update()
        assert window.back_button.instate(["disabled"]) and window.fresh_button.instate(["disabled"])
        assert window.reason_label.winfo_ismapped() and window.reason_label.cget("text") == why
        _inside(window.reason_label, window.window)
    finally:
        _destroy_root(root)
