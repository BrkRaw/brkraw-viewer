from __future__ import annotations

import logging
import multiprocessing
from typing import Optional, Callable
import queue
import time

from ..workers.convert_worker import run_worker
from ..workers.protocol import (
    ConvertRequest,
    ConvertResult,
    FullLoadProgress,
    FullLoadRequest,
    FullLoadResult,
    LoadVolumeRequest,
    LoadVolumeResult,
    TimecourseRequest,
    TimecourseResult,
    RegistryProgress,
    RegistryRequest,
    RegistryResult,
    ReleaseSharedRequest,
    ReloadDatasetRequest,
)

from brkraw_viewer.utils import debug_log

logger = logging.getLogger("brkraw.manager")


class WorkerManager:
    def __init__(
        self,
        *,
        on_convert_result: Optional[Callable[[ConvertResult], None]] = None,
        on_volume_result: Optional[Callable[[LoadVolumeResult], None]] = None,
        on_timecourse_result: Optional[Callable[[TimecourseResult], None]] = None,
        on_registry_result: Optional[Callable[[RegistryResult], None]] = None,
        on_registry_progress: Optional[Callable[[RegistryProgress], None]] = None,
        on_full_load_progress: Optional[Callable[[FullLoadProgress], None]] = None,
        on_full_load_result: Optional[Callable[[FullLoadResult], None]] = None,
    ) -> None:
        self._input_queue: multiprocessing.Queue = multiprocessing.Queue()
        self._output_queue: multiprocessing.Queue = multiprocessing.Queue()
        self._log_queue: multiprocessing.Queue = multiprocessing.Queue()
        self._worker: Optional[multiprocessing.Process] = None
        self._running = False
        self._on_convert_result = on_convert_result
        self._on_volume_result = on_volume_result
        self._on_timecourse_result = on_timecourse_result
        self._on_registry_result = on_registry_result
        self._on_registry_progress = on_registry_progress
        self._on_full_load_progress = on_full_load_progress
        self._on_full_load_result = on_full_load_result
        # Full load checks this flag per block (the worker is busy and cannot read a message).
        self._cancel_event = multiprocessing.Event()
        # Set by the worker while a hook call runs that cannot be interrupted: Cancel then restarts the worker.
        self._blocking_event = multiprocessing.Event()
        self._full_job_id: Optional[str] = None
        # Ends the search of a folder for studies; the jobs that run, to answer them when the worker is restarted.
        self._registry_cancel = multiprocessing.Event()
        self._registry_jobs: dict[str, RegistryRequest] = {}

    @property
    def log_queue(self) -> multiprocessing.Queue:
        return self._log_queue

    def is_alive(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = multiprocessing.Process(
            target=run_worker,
            args=(self._input_queue, self._output_queue, self._log_queue, self._cancel_event, self._blocking_event,
                  self._registry_cancel),
            daemon=True,
        )
        self._worker.start()
        self._running = True
        logger.info("Worker started.")

    def stop(self) -> None:
        if self._worker is None:
            return
        self._input_queue.put(None)
        self._worker.join(timeout=1.0)
        if self._worker.is_alive():
            self._worker.terminate()
        self._worker = None
        self._running = False
        logger.info("Worker stopped.")

    def _log_request(self, request: object) -> None:
        """Debug log: one line when a load starts. Numbers and the hook name only, never a path."""
        job = getattr(request, "job_id", None)
        if job is not None:
            self.__dict__.setdefault("_debug_began", {})[job] = time.perf_counter()
        debug_log.event(
            "worker", "start %s job=%s scan=%s reco=%s frame_start=%s frames=%s hook=%s",
            type(request).__name__, job, getattr(request, "scan_id", None), getattr(request, "reco_id", None),
            getattr(request, "frame_start", None), getattr(request, "frame_count", None),
            getattr(request, "hook_name", None),
        )

    def _log_result(self, result: object) -> None:
        """Debug log: one line when a load ends, with the time since it was sent."""
        if isinstance(result, (FullLoadProgress, RegistryProgress)):
            return
        job = getattr(result, "job_id", None)
        began = self.__dict__.get("_debug_began", {}).pop(job, None)
        debug_log.event(
            "worker", "end %s job=%s ms=%.1f error=%s", type(result).__name__, job,
            -1.0 if began is None else (time.perf_counter() - began) * 1000.0,
            "yes" if getattr(result, "error", None) else "no",
        )

    def submit(self, request: ConvertRequest | LoadVolumeRequest | TimecourseRequest | RegistryRequest | ReleaseSharedRequest | ReloadDatasetRequest | FullLoadRequest) -> None:
        if not self._running:
            self.start()
        if isinstance(request, FullLoadRequest):
            self._cancel_event.clear()  # a Cancel pressed for an earlier load must not stop this one
            self._full_job_id = request.job_id
        if isinstance(request, RegistryRequest):
            if request.action == "find":
                self._registry_cancel.clear()
            self._registry_jobs[request.job_id] = request
        if debug_log.on():
            self._log_request(request)
        self._input_queue.put(request)

    def cancel_registry_find(self) -> None:
        """Stop looking for studies in a folder. The worker asks between two folders and between two studies."""
        self._registry_cancel.set()

    def cancel_full_load(self) -> None:
        """Stop the running Full load. It leaves no partial file.

        Normally the worker sees the flag at its next block (or the hook's next progress call). While a hook
        runs that cannot be interrupted the worker process is ended and a new one started: its held results
        are lost (nothing was written yet), requests queued behind the load are kept and run on the new
        process, and the Full load is answered as cancelled.
        """
        self._cancel_event.set()
        if not self._blocking_event.is_set() or self._worker is None or not self._worker.is_alive():
            return
        job = self._full_job_id
        pending: list = []
        self._worker.terminate()
        self._worker.join(timeout=2.0)
        self._worker = None
        self._running = False
        self._blocking_event.clear()
        self._cancel_event.clear()
        while True:
            try:
                pending.append(self._input_queue.get_nowait())
            except queue.Empty:
                break
        self.start()
        for item in pending:
            self._input_queue.put(item)
        logger.info("Worker restarted: an uninterruptible hook call was cancelled.")
        if job is not None and self._on_full_load_result:
            self._on_full_load_result(FullLoadResult(job_id=job, cancelled=True))
        for request in [r for r in self._registry_jobs.values() if r not in pending]:  # they ended with the process
            self._handle_result(RegistryResult(
                job_id=request.job_id, action=request.action, error="stopped with the canceled load; try again"))

    def check_results(self) -> None:
        while True:
            try:
                result = self._output_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_result(result)

    def _handle_result(self, result: object) -> None:
        if debug_log.on():
            self._log_result(result)
        if isinstance(result, ConvertResult):
            if self._on_convert_result:
                self._on_convert_result(result)
            return
        if isinstance(result, LoadVolumeResult):
            if self._on_volume_result:
                self._on_volume_result(result)
            return
        if isinstance(result, TimecourseResult):
            if self._on_timecourse_result:
                self._on_timecourse_result(result)
            return
        if isinstance(result, FullLoadProgress):
            if self._on_full_load_progress:
                self._on_full_load_progress(result)
            return
        if isinstance(result, FullLoadResult):
            if self._on_full_load_result:
                self._on_full_load_result(result)
            return
        if isinstance(result, RegistryProgress):
            if self._on_registry_progress:
                self._on_registry_progress(result)
            return
        if isinstance(result, RegistryResult):
            self.__dict__.setdefault("_registry_jobs", {}).pop(getattr(result, "job_id", None), None)
            if self._on_registry_result:
                self._on_registry_result(result)
            return
