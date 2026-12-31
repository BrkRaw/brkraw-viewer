"""Headless tests for app/services/worker_manager.py (queues and process are faked)."""

from __future__ import annotations

import queue

import pytest

from brkraw_viewer.app.services import worker_manager as wm
from brkraw_viewer.app.workers.protocol import (
    ConvertResult,
    LoadVolumeResult,
    RegistryResult,
    TimecourseResult,
)


class _Proc:
    instances: list = []

    def __init__(self, target=None, args=(), daemon=False):
        self.target, self.args, self.daemon = target, args, daemon
        self.started = False
        self.alive = False
        self.terminated = False
        self.joined = None
        self.stays_alive = False
        _Proc.instances.append(self)

    def start(self):
        self.started = self.alive = True

    def is_alive(self):
        return self.alive

    def join(self, timeout=None):
        self.joined = timeout
        if not self.stays_alive:
            self.alive = False

    def terminate(self):
        self.terminated = True
        self.alive = False


@pytest.fixture
def manager(monkeypatch):
    _Proc.instances = []
    monkeypatch.setattr(wm.multiprocessing, "Process", _Proc)
    got: dict = {}
    m = wm.WorkerManager(
        on_convert_result=lambda r: got.setdefault("convert", []).append(r),
        on_volume_result=lambda r: got.setdefault("volume", []).append(r),
        on_timecourse_result=lambda r: got.setdefault("timecourse", []).append(r),
        on_registry_result=lambda r: got.setdefault("registry", []).append(r),
    )
    m._input_queue = queue.Queue()
    m._output_queue = queue.Queue()
    m.got = got
    return m


class _Any:
    """An instance of a result class without running its constructor."""

    @staticmethod
    def make(cls):
        return cls.__new__(cls)


def test_not_alive_before_start(manager):
    assert not manager.is_alive()


def test_start_launches_one_daemon_process_and_is_idempotent(manager):
    manager.start()
    manager.start()
    assert len(_Proc.instances) == 1
    proc = _Proc.instances[0]
    assert proc.started and proc.daemon and proc.target is wm.run_worker
    assert proc.args == (manager._input_queue, manager._output_queue, manager.log_queue, manager._cancel_event,
                         manager._blocking_event, manager._registry_cancel)
    assert manager.is_alive()


def test_submit_starts_the_worker_and_queues_the_request(manager):
    manager.submit("req")
    assert manager.is_alive()
    assert manager._input_queue.get_nowait() == "req"
    manager.submit("req2")
    assert len(_Proc.instances) == 1


def test_stop_sends_the_sentinel_and_joins(manager):
    manager.start()
    manager.stop()
    assert manager._input_queue.get_nowait() is None
    proc = _Proc.instances[0]
    assert proc.joined == 1.0 and not proc.terminated
    assert not manager.is_alive()


def test_stop_terminates_a_worker_that_does_not_exit(manager):
    manager.start()
    _Proc.instances[0].stays_alive = True
    manager.stop()
    assert _Proc.instances[0].terminated
    assert not manager.is_alive()


def test_stop_without_a_worker_is_a_noop(manager):
    manager.stop()
    assert manager._input_queue.empty()


def test_submit_after_stop_starts_a_new_process(manager):
    manager.start()
    manager.stop()
    manager.submit("again")
    assert len(_Proc.instances) == 2 and manager.is_alive()


def test_check_results_routes_each_result_to_its_callback(manager):
    results = {
        "convert": _Any.make(ConvertResult),
        "volume": _Any.make(LoadVolumeResult),
        "timecourse": _Any.make(TimecourseResult),
        "registry": _Any.make(RegistryResult),
    }
    for r in results.values():
        manager._output_queue.put(r)
    manager.check_results()
    assert manager._output_queue.empty()
    for key, r in results.items():
        assert manager.got[key] == [r]


def test_unknown_results_and_missing_callbacks_are_ignored(monkeypatch):
    m = wm.WorkerManager()
    m._output_queue = queue.Queue()
    m._output_queue.put("something else")
    m._output_queue.put(_Any.make(ConvertResult))
    m.check_results()
    assert m._output_queue.empty()


def test_a_folder_of_studies_is_canceled_and_answered_when_the_worker_restarts(monkeypatch):
    from brkraw_viewer.app.workers.protocol import FullLoadRequest, RegistryProgress, RegistryRequest

    _Proc.instances = []
    monkeypatch.setattr(wm.multiprocessing, "Process", _Proc)
    results, progress = [], []
    m = wm.WorkerManager(on_registry_result=results.append, on_registry_progress=progress.append)
    m._input_queue, m._output_queue = queue.Queue(), queue.Queue()
    m._registry_cancel.set()
    m.submit(RegistryRequest(job_id="a", action="find", paths=["/d"]))
    assert not m._registry_cancel.is_set()  # a Cancel of an earlier folder does not stop this one
    m._output_queue.put(RegistryProgress(job_id="a", listed=True))
    m.check_results()
    assert [p.listed for p in progress] == [True]
    m.cancel_registry_find()
    assert m._registry_cancel.is_set()
    m.submit(FullLoadRequest(job_id="f", path="/d", scan_id=1, reco_id=1))
    m._blocking_event.set()
    m.cancel_full_load()  # both requests wait in the queue still: they run in the new process
    assert results == [] and m._input_queue.qsize() == 2
    m._input_queue.get_nowait()
    m._blocking_event.set()
    m.cancel_full_load()  # the folder was being read in the process that ended
    assert [(r.job_id, bool(r.error)) for r in results] == [("a", True)]


def test_cancel_restarts_the_worker_when_a_hook_call_cannot_be_interrupted(monkeypatch):
    from brkraw_viewer.app.workers.protocol import FullLoadRequest, FullLoadResult

    _Proc.instances = []
    monkeypatch.setattr(wm.multiprocessing, "Process", _Proc)
    got = []
    m = wm.WorkerManager(on_full_load_result=got.append)
    m._input_queue = queue.Queue()
    m._output_queue = queue.Queue()
    m.submit(FullLoadRequest(job_id="f1", path="/d", scan_id=1, reco_id=1, hook_name="h"))
    m._input_queue.get_nowait()
    m._input_queue.put("queued behind the load")
    # an interruptible load: only the flag is set
    m.cancel_full_load()
    assert m._cancel_event.is_set() and len(_Proc.instances) == 1 and not _Proc.instances[0].terminated
    # the worker is inside a hook that reports no progress: Cancel ends and restarts it
    m._blocking_event.set()
    m.cancel_full_load()
    assert _Proc.instances[0].terminated and len(_Proc.instances) == 2 and _Proc.instances[1].started
    assert m.is_alive() and not m._blocking_event.is_set() and not m._cancel_event.is_set()
    assert m._input_queue.get_nowait() == "queued behind the load"  # requests behind the load are kept
    assert len(got) == 1 and isinstance(got[0], FullLoadResult) and got[0].job_id == "f1" and got[0].cancelled
