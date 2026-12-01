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
    assert proc.args == (manager._input_queue, manager._output_queue, manager.log_queue)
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
