"""Frame playback of the Viewer tab: a Tk ``after`` driven stepper (no threads) and the icon drawing.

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
    ) -> None:
        self._sched = scheduler
        self._get_frame = get_frame
        self._get_count = get_count
        self._set_frame = set_frame
        self._get_fps = get_fps
        self._busy = busy
        self._on_state = on_state
        self._job: Optional[str] = None
        self.playing = False

    def can_play(self) -> bool:
        return int(self._get_count()) > 1

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    def play(self) -> None:
        if self.playing or not self.can_play():
            return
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


def icon_image(kind: str, master: Any, *, color: str = "#333333", size: int = 18):
    """Small icon for the Frame row: ``play``, ``pause`` or ``save`` (drawn with Pillow, kept per call)."""
    from PIL import Image, ImageDraw, ImageTk

    k = 4  # drawn at 4x, reduced for smooth edges
    img = Image.new("RGBA", (size * k, size * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = size * k / 18.0
    if kind == "play":
        d.polygon([(5 * u, 3 * u), (15 * u, 9 * u), (5 * u, 15 * u)], fill=color)
    elif kind == "pause":
        d.rectangle([4 * u, 3 * u, 7.5 * u, 15 * u], fill=color)
        d.rectangle([10.5 * u, 3 * u, 14 * u, 15 * u], fill=color)
    else:  # save: a film frame with a down arrow
        d.rectangle([2 * u, 2 * u, 16 * u, 16 * u], outline=color, width=int(1.6 * u))
        d.polygon([(9 * u, 13 * u), (5.5 * u, 8.5 * u), (12.5 * u, 8.5 * u)], fill=color)
        d.rectangle([8 * u, 4.5 * u, 10 * u, 8.5 * u], fill=color)
    img = img.resize((size, size), Image.LANCZOS)
    return ImageTk.PhotoImage(img, master=master)
