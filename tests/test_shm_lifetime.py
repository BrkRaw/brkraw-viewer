"""Shared-memory block lifetime between worker and main (the Windows case). No GUI, no data."""
from __future__ import annotations

import multiprocessing
from types import SimpleNamespace

import numpy as np

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.workers import convert_worker, shm
from brkraw_viewer.app.workers.protocol import LoadVolumeResult, ReleaseSharedRequest

ARR = np.arange(24, dtype=np.int16).reshape(2, 3, 4)


def _child(name_q, release_q):
    name_q.put(shm.create_shared_array(ARR))
    release_q.get(timeout=60)
    shm.close_all_held_blocks()


def test_block_made_in_child_can_be_mapped_by_parent():
    ctx = multiprocessing.get_context("spawn")
    name_q, release_q = ctx.Queue(), ctx.Queue()
    proc = ctx.Process(target=_child, args=(name_q, release_q))
    proc.start()
    try:
        name = name_q.get(timeout=60)
        out = shm.map_shared_array(name, ARR.shape, "int16")
        assert np.array_equal(out, ARR)
    finally:
        release_q.put(ReleaseSharedRequest(names=("x",)))
        proc.join(timeout=60)
    assert proc.exitcode == 0


def test_windows_path_holds_and_release_forgets(monkeypatch):
    monkeypatch.setattr(shm, "_IS_WINDOWS", True)
    monkeypatch.setattr(shm, "_HELD", {})
    name = shm.create_shared_array(ARR)
    assert name in shm._HELD
    # still open: another handle can read it
    other = shm.multiprocessing.shared_memory.SharedMemory(name=name)
    assert bytes(other.buf[:4]) == ARR.tobytes()[:4]
    other.close()
    shm.release_held_blocks(["unknown-block"])
    assert name in shm._HELD
    shm.release_held_blocks([name])
    assert name not in shm._HELD
    shm.release_shared_array(name)  # POSIX cleanup of the test block


def test_worker_loop_handles_release_without_output(monkeypatch):
    monkeypatch.setattr(shm, "_IS_WINDOWS", True)
    monkeypatch.setattr(shm, "_HELD", {})
    name = shm.create_shared_array(ARR)

    class Q:
        def __init__(self, items):
            self.items = list(items)

        def get(self):
            return self.items.pop(0)

        def put(self, item):
            self.items.append(item)

    out = Q([])
    convert_worker.run_worker(Q([ReleaseSharedRequest(names=(name, "nope")), None]), out)
    assert out.items == []
    assert shm._HELD == {}
    shm.release_shared_array(name)


def test_posix_path_closes_at_once(monkeypatch):
    monkeypatch.setattr(shm, "_IS_WINDOWS", False)
    monkeypatch.setattr(shm, "_HELD", {})
    name = shm.create_shared_array(ARR)
    assert shm._HELD == {}
    shm.release_shared_array(name)


def _controller():
    ctrl = ViewerController.__new__(ViewerController)
    sent = []
    ctrl._worker = SimpleNamespace(submit=sent.append)
    return ctrl, sent


def test_send_release_submits_request(monkeypatch):
    monkeypatch.setattr(shm, "_IS_WINDOWS", True)
    ctrl, sent = _controller()
    ctrl._send_release(["a", None, "b"])
    assert sent == [ReleaseSharedRequest(names=("a", "b"))]
    ctrl._send_release([])
    assert len(sent) == 1


def test_send_release_is_silent_on_posix(monkeypatch):
    monkeypatch.setattr(shm, "_IS_WINDOWS", False)
    ctrl, sent = _controller()
    ctrl._send_release(["a", "b"])
    assert sent == []


def test_stale_result_sends_release(monkeypatch):
    monkeypatch.setattr(shm, "_IS_WINDOWS", True)
    ctrl, sent = _controller()
    ctrl._series_jobs = {}
    ctrl._popups = {}
    ctrl._view = None
    ctrl._viewer_job_id = "current"
    monkeypatch.setattr(viewer_module, "release_shared_array", lambda n: None)
    ctrl._on_volume_result(LoadVolumeResult(job_id="old", shm_name="blk", shape=(1,), dtype="int16"))
    assert sent == [ReleaseSharedRequest(names=("blk",))]
