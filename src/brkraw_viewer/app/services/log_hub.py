"""Thread-safe line store behind the viewer's Log window (no Tk).

Extensions and the convert worker write lines here; the Log window reads them on the Tk thread.
"""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from typing import Any, Deque, List, Optional, Tuple

MAX_LINES = 5000


def format_line(level: str, source: str, text: str, when: Optional[float] = None) -> str:
    """``HH:MM:SS [LEVEL] source: text`` in local time (one line per call, no trailing newline)."""
    stamp = time.strftime("%H:%M:%S", time.localtime(time.time() if when is None else when))
    return f"{stamp} [{str(level).upper()}] {source}: {text}"


class LogHub:
    """Keeps at most ``MAX_LINES`` lines; each line gets an increasing sequence number."""

    def __init__(self, max_lines: int = MAX_LINES) -> None:
        self._lock = threading.Lock()
        self._lines: Deque[Tuple[int, str]] = collections.deque(maxlen=max_lines)
        self._seq = 0

    def add(self, level: str, source: str, text: str) -> None:
        """Store one entry; a multi-line text is stored line by line. Safe from any thread."""
        parts = str(text).splitlines() or [""]
        now = time.time()
        with self._lock:
            for part in parts:
                self._seq += 1
                self._lines.append((self._seq, format_line(level, source, part, now)))

    def add_record(self, record: logging.LogRecord) -> None:
        """Store a worker LogRecord with the same prefix (source ``worker``)."""
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(getattr(record, "msg", ""))
        parts = str(msg).splitlines() or [""]
        when = getattr(record, "created", None)
        with self._lock:
            for part in parts:
                self._seq += 1
                self._lines.append((self._seq, format_line(record.levelname, "worker", part, when)))

    def drain_worker_queue(self, log_queue: Any) -> int:
        """Move every pending worker record from ``log_queue`` into the hub; returns how many."""
        n = 0
        if log_queue is None:
            return 0
        while True:
            try:
                record = log_queue.get_nowait()
            except queue.Empty:
                return n
            except Exception:
                return n
            self.add_record(record)
            n += 1

    def since(self, seq: int) -> Tuple[List[str], int]:
        """Lines newer than ``seq`` and the newest sequence number (0 start returns every kept line)."""
        with self._lock:
            out = [line for s, line in self._lines if s > seq]
            return out, self._seq

    def lines(self) -> List[str]:
        with self._lock:
            return [line for _, line in self._lines]

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
