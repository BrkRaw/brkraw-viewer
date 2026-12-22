"""Frame playback of the Viewer tab: a Tk ``after`` driven stepper (no threads).

``FramePlayer`` knows nothing about widgets beyond ``after`` / ``after_cancel``. It steps the frame
index, wraps at the last frame, applies fps changes to the next tick and does nothing while the data
has one frame. The panel supplies ``set_frame`` (the step, which also moves the slider).
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from brkraw_viewer.core.movie import DEFAULT_FPS, MAX_FPS, MIN_FPS, clamp_fps  # noqa: F401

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

    def _schedule(self) -> None:
        self._job = self._sched.after(interval_ms(self._get_fps()), self._tick)

    def _tick(self) -> None:
        self._job = None
        if not self.playing:
            return
        count = int(self._get_count())
        if count <= 1:
            self.pause()
            return
        if self._busy is None or not self._busy():  # the last frame is still loading: do not pile up
            self._set_frame((int(self._get_frame()) + 1) % count)
        if self.playing:  # the step may have paused it
            self._schedule()

