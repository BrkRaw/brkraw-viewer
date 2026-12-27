"""Work that cannot be saved is said until it is saved (controller, no Tk window).

The studies, the controller and the helpers are those of tests/test_keep_store_rois.py. No disk is filled: the
store is made to raise, and the time that passed is set on the study.
"""
from __future__ import annotations

import errno
import logging
import os
import threading

import pytest

from brkraw_viewer.app.controller import keeping
from brkraw_viewer.app.services import work_store
from test_keep_store_rois import _document, _draw, _open, _poll, make  # noqa: F401
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)

FULL = "Your work is not being saved: the disk is full. Trying again."
SAVED = "Your work is saved again."


def _raising(exc):
    def fail(*_a, **_kw):
        raise exc

    return fail


def _os_error(number):
    return OSError(number, os.strerror(number), "/some/file")


def _note(ctrl):
    return ctrl._view.bar[0]


def _close_note(ctrl):
    ctrl._view.bar = ("", None, False)  # what the x does: the controller is not told


def _save(ctrl):
    """A change is saved, or not, and the next poll sees it."""
    _poll(ctrl)
    ctrl._keep_poll()


def _retry(ctrl):
    """The time of a retry passes; nothing is changed."""
    ctrl._keep.collected -= keeping._RETRY
    ctrl._keep_poll()
    ctrl._keep.saver.flush(10.0)
    ctrl._keep_poll()


def _restored(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.action_close_dataset()
    ctrl = _open(make(), tmp_path)
    assert _note(ctrl).startswith("Restored work of ")
    return ctrl


def test_the_bar_says_it_until_the_work_is_saved(make, tmp_path, monkeypatch):
    ctrl = _restored(make, tmp_path)
    _close_note(ctrl)
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
        _draw(ctrl, (1, 2, 1, 2))
        _save(ctrl)
        assert _note(ctrl) == FULL
        ctrl._notify_full_needed("ROI time series")
        ctrl._keep_poll()
        assert _note(ctrl) == FULL
        ctrl._keep_note = "Restored work of before: 1 ROI"  # an opening note that is said late
        ctrl._keep_poll()
        assert _note(ctrl) == FULL
        _close_note(ctrl)
        _retry(ctrl)
        assert _note(ctrl) == ""
    _retry(ctrl)
    assert _note(ctrl) == SAVED
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
        _draw(ctrl, (2, 3, 1, 2))
        _save(ctrl)
        assert _note(ctrl) == FULL


@pytest.mark.parametrize("error, reason", [
    (_os_error(errno.ENOSPC), "the disk is full"),
    pytest.param(_os_error(getattr(errno, "EDQUOT", 0)), "your disk quota is used up",
                 marks=pytest.mark.skipif(not hasattr(errno, "EDQUOT"), reason="no EDQUOT here")),
    (_os_error(errno.EACCES), "the folder cannot be written"),
    (_os_error(errno.EPERM), "the folder cannot be written"),
    (_os_error(errno.EROFS), "the folder cannot be written"),
    (_os_error(errno.EIO), os.strerror(errno.EIO)),
    (OSError("no room"), "OSError: no room"),
])
def test_the_reason_in_plain_words(make, tmp_path, monkeypatch, error, reason):
    ctrl = _open(make(), tmp_path)
    monkeypatch.setattr(work_store, "_write_file", _raising(error))
    _draw(ctrl)
    _save(ctrl)
    assert _note(ctrl) == f"Your work is not being saved: {reason}. Trying again."
    assert str(error) in ctrl._keep.saver.state().error  # the exact text is kept


def test_a_failed_save_is_tried_again_without_a_change(make, tmp_path, monkeypatch, caplog):
    ctrl = _restored(make, tmp_path)
    caplog.set_level(logging.INFO, logger="brkraw.viewer")
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
        _draw(ctrl, (1, 2, 1, 2))
        _save(ctrl)
        _draw(ctrl, (2, 3, 1, 2))
        _save(ctrl)
        _retry(ctrl)
        _retry(ctrl)
    saver = ctrl._keep.saver
    submit, submitted = saver.submit, []
    monkeypatch.setattr(saver, "submit", lambda *a: (submitted.append(a), submit(*a)))
    ctrl._keep_poll()
    assert not submitted  # the time has not passed
    ctrl._keep.collected -= keeping._RETRY
    ctrl._paint_stroke = {"layer": "none"}
    ctrl._keep_poll()
    assert not submitted  # not in a stroke
    ctrl._paint_stroke = None
    ctrl._keep_poll()
    assert len(submitted) == 1 and saver.flush(10.0)
    ctrl._keep_poll()
    assert _note(ctrl) == SAVED
    assert len(_document(tmp_path)["rois"]) == 3  # the newest state
    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Kept work")]
    assert sum(": not saved: " in s for s in said) == 1 and sum(s.endswith(": saved again") for s in said) == 1


def test_a_folder_that_cannot_be_locked_is_logged_once(make, tmp_path, monkeypatch, caplog):
    ctrl = _open(make(), tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(work_store.WorkStore, "_acquire", _raising(_os_error(errno.EACCES)))
        _draw(ctrl)
        _save(ctrl)
        _retry(ctrl)
        _retry(ctrl)
    assert _note(ctrl) == "Your work is not being saved: the folder cannot be written. Trying again."
    assert sum(": not locked: " in r.getMessage() for r in caplog.records) == 1
    _retry(ctrl)
    assert _note(ctrl) == SAVED and len(_document(tmp_path)["rois"]) == 1


@pytest.mark.parametrize("other", [False, True])
def test_the_note_saved_again_closes_by_itself(make, tmp_path, monkeypatch, other):
    ctrl = _open(make(), tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
        _draw(ctrl)
        _save(ctrl)
    _retry(ctrl)
    assert _note(ctrl) == SAVED
    ctrl._keep_poll()
    assert _note(ctrl) == SAVED
    if other:
        ctrl._keep_show("Another note")
    ctrl._keep.saved_until -= keeping._SAVED_SHOWN
    ctrl._keep_poll()
    assert _note(ctrl) == ("Another note" if other else "")


@pytest.mark.parametrize("bar", [True, False])
def test_the_lines_about_saving_go_to_the_status_bar_only_without_the_bar(make, tmp_path, monkeypatch, bar):
    ctrl = _open(make(), tmp_path)
    if not bar:
        ctrl._view.set_work_note = None  # a view without the bar
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _raising(OSError(errno.ENOSPC, "No space left on device")))
        _draw(ctrl)
        ctrl._keep_save(ctrl._keep)
        assert not ctrl._keep.saver.flush(10.0)
        before = list(ctrl._view.status)
        ctrl._keep_poll()
        failed = ["Work not saved: OSError: [Errno 28] No space left on device"]
        assert ctrl._view.status == before + ([] if bar else failed)
        assert _note(ctrl) == (FULL if bar else "")
    before = list(ctrl._view.status)
    _retry(ctrl)
    assert ctrl._view.status == before + ([] if bar else ["Work is saved again"])
    assert _note(ctrl) == (SAVED if bar else "")


LOST = "The last changes of the study that was closed are not saved: the disk is full."


def _go(ctrl, step, tmp_path):
    """The study goes and the next poll comes."""
    if step == "close":
        ctrl.action_close_dataset()
    else:
        assert ctrl.action_open_dataset(tmp_path / "two")
    ctrl._keep_poll()


def _said(ctrl):
    return [s for s in ctrl._view.status if "last changes" in s]


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("step", ["close", "open"])
def test_a_failed_last_save_is_said_in_the_status_bar(make, tmp_path, monkeypatch, caplog, step, before):
    ctrl = _open(make(), tmp_path)
    caplog.set_level(logging.INFO, logger="brkraw.viewer")
    monkeypatch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
    _draw(ctrl)
    if before:
        _save(ctrl)
        assert _note(ctrl) == FULL
        _close_note(ctrl)
    assert not _said(ctrl)
    _go(ctrl, step, tmp_path)
    assert ctrl._view.status[-1] == LOST  # after the messages of the closing or the opening
    ctrl._keep_poll()
    assert _said(ctrl) == [LOST] and _note(ctrl) == ""
    assert sum("the last changes are not saved: " in r.getMessage() for r in caplog.records) == 1


@pytest.mark.parametrize("work", [False, True])
@pytest.mark.parametrize("step", ["close", "open"])
def test_nothing_is_said_without_a_failed_last_save(make, tmp_path, monkeypatch, step, work):
    ctrl = _open(make(), tmp_path)
    if work:
        _draw(ctrl)  # saved as the study goes
    else:
        monkeypatch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
    _go(ctrl, step, tmp_path)
    assert not _said(ctrl)
    if work:
        assert len(_document(tmp_path)["rois"]) == 1


def test_a_last_save_that_works_again_says_nothing(make, tmp_path, monkeypatch):
    ctrl = _open(make(), tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
        _draw(ctrl)
        _save(ctrl)
    _go(ctrl, "close", tmp_path)
    assert not _said(ctrl) and len(_document(tmp_path)["rois"]) == 1


def test_it_waits_for_a_picture_on_the_way(make, tmp_path, monkeypatch):
    ctrl = _open(make(), tmp_path)
    monkeypatch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
    _draw(ctrl)
    ctrl._worker.submit = lambda req: None  # the image of the other study is not there yet
    _go(ctrl, "open", tmp_path)
    assert ctrl._asked_jobs and not _said(ctrl)
    ctrl._asked_jobs.clear()
    ctrl._keep_poll()
    assert ctrl._view.status[-1] == LOST


def test_a_last_state_that_cannot_be_collected_is_said(make, tmp_path, monkeypatch):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    monkeypatch.setattr(ctrl, "_keep_collect", _raising(_os_error(errno.ENOSPC)))
    _go(ctrl, "close", tmp_path)
    assert _said(ctrl) == [LOST]


def test_a_last_save_that_fails_after_the_wait_is_said(make, tmp_path, monkeypatch):
    ctrl = _open(make(), tmp_path)
    go_on = threading.Event()

    def slow(*_a, **_kw):
        go_on.wait(10.0)
        raise _os_error(errno.ENOSPC)

    monkeypatch.setattr(work_store, "_write_file", slow)
    monkeypatch.setattr(keeping, "_CLOSE_TIMEOUT", 0.2)
    _draw(ctrl)
    _go(ctrl, "close", tmp_path)
    assert not _said(ctrl)  # still being written
    go_on.set()
    for thread in threading.enumerate():
        if thread.name == "brkraw-viewer-work-close":
            thread.join(10.0)
    ctrl._keep_poll()
    assert _said(ctrl) == [LOST]


def test_closing_the_window_says_it_in_the_log_only(make, tmp_path, monkeypatch, caplog):
    ctrl = _open(make(), tmp_path)
    monkeypatch.setattr(work_store, "_write_file", _raising(_os_error(errno.ENOSPC)))
    monkeypatch.setattr(ctrl, "_check_disk_cache_on_exit", lambda: None)
    _draw(ctrl)
    ctrl.on_close()
    ctrl._keep_poll()
    assert not _said(ctrl)
    assert any("the last changes are not saved: " in r.getMessage() for r in caplog.records)
