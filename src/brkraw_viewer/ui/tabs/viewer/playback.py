"""Frame playback of the Viewer tab: a Tk ``after`` driven stepper (no threads).

``FramePlayer`` knows nothing about widgets beyond ``after`` / ``after_cancel``. It steps the frame
index, wraps at the last frame, applies fps changes to the next tick and does nothing while the data
has one frame. The panel supplies ``set_frame`` (the step, which also moves the slider).

The next tick is scheduled after the step and its redraw (the pending idle tasks) have ended and the display
server has drawn it (one round trip): the interval less the time they took, at least ``MIN_GAP_MS``. The timer
is armed from an idle callback, so the events the redraw caused are handled before the gap starts. So ticks
never queue up and a click is handled between two of them. A timer armed earlier can be due again while those
events are handled (a slow display server, Xft text), and Tk would never get out of the chain (``update()``
does not return).
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from brkraw_viewer.core.movie import DEFAULT_FPS, MAX_FPS, MIN_FPS, clamp_fps  # noqa: F401
from brkraw_viewer.utils import debug_log


MIN_GAP_MS = 5  # the event loop's turn between a step that overran its interval and the next one


def interval_ms(fps: Any) -> int:
    return max(int(round(1000.0 / clamp_fps(fps))), 1)


class FramePlayer:
    def __init__(
        self,
        scheduler: Any,
        *,
        get_frame: Callable[[], int],
        get_count: Callable[[], int],
        set_frame: Callable[[int], None],
        get_fps: Callable[[], Any],
        busy: Optional[Callable[[], bool]] = None,
        on_state: Optional[Callable[[bool], None]] = None,
        on_active: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._sched = scheduler
        self._get_frame = get_frame
        self._get_count = get_count
        self._set_frame = set_frame
        self._get_fps = get_fps
        self._busy = busy
        self._on_state = on_state
        self._on_active = on_active
        self._run = 0  # changes at every pause: a tick of an earlier run schedules nothing
        self._start: Optional[int] = None  # the index at which the open playback began
        self._job: Optional[str] = None
        self.playing = False

    def can_play(self) -> bool:
        return int(self._get_count()) > 1

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    @property
    def active(self) -> bool:
        """True from ``play()`` until ``stop()`` or ``reset()`` (also while paused)."""
        return self._start is not None

    def play(self) -> None:
        if self.playing or not self.can_play():
            return
        if self._start is None:
            self._start = int(self._get_frame())
            self._notify_active()
        self.playing = True
        self._notify()
        self._schedule()

    def pause(self) -> None:
        was = self.playing
        self.playing = False
        self._run += 1
        if self._job is not None:
            try:
                self._sched.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        if was:
            self._notify()

    def stop(self) -> None:
        """Pause and go back to the index at which playback began (nothing open: nothing happens)."""
        if self._start is None:
            return
        start, self._start = self._start, None
        self.pause()
        count = int(self._get_count())
        start = max(min(start, count - 1), 0)
        if start != int(self._get_frame()):
            self._set_frame(start)
        self._notify_active()

    def reset(self) -> None:
        """End the playback where it is: pause and forget the start."""
        self.pause()
        if self._start is not None:
            self._start = None
            self._notify_active()

    def _notify_active(self) -> None:
        if self._on_active is not None:
            self._on_active(self.active)

    def _notify(self) -> None:
        if self._on_state is not None:
            self._on_state(self.playing)

    def _schedule(self, spent_ms: int = 0) -> None:
        self._job = self._sched.after(max(interval_ms(self._get_fps()) - spent_ms, MIN_GAP_MS), self._tick)

    def _tick(self) -> None:
        self._job = None
        if not self.playing:
            return
        count = int(self._get_count())
        if count <= 1:
            self.pause()
            return
        run, began = self._run, time.monotonic()
        if self._busy is None or not self._busy():  # the last frame is still loading: do not pile up
            index = (int(self._get_frame()) + 1) % count
            debug_log.event("playback", "tick index=%d count=%d", index, count)
            self._set_frame(index)
            flush = getattr(self._sched, "update_idletasks", None)
            if flush is not None:
                flush()  # the redraw belongs to this step
            sync = getattr(self._sched, "winfo_pointerxy", None)
            if sync is not None:
                sync()  # a round trip: the server's drawing time belongs to this step too
        else:
            debug_log.event("playback", "tick skipped: the frame is still loading")
        if not self.playing or run != self._run:  # the step may have paused it (or paused and played again)
            return
        spent_ms = int((time.monotonic() - began) * 1000.0)
        idle = getattr(self._sched, "after_idle", None)
        if idle is None:
            self._schedule(spent_ms)
        else:
            self._job = idle(lambda: self._schedule(spent_ms))  # pause() cancels either job

