"""Movie export of the viewer frames: APNG (lossless, default) or GIF, written with Pillow only.

Frames come in as ``uint8`` RGB arrays at the native grid of the view (one data pixel = one image
pixel). They are enlarged by an integer factor with nearest-neighbor replication (``upscale``), never
by smooth resampling. Nothing here reads the screen. No video encoder is used or looked up.

``write_movie`` is synchronous (the unit under test); ``MovieJob`` runs it on a worker thread, fed by a
bounded queue, with progress and cancel. A partial file is removed on cancel or error.
"""

from __future__ import annotations

import os
import queue
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .composite import composite_over, draw_borders, has_borders, window_to_index
from .window import default_window, normalize_window

FORMATS: Tuple[str, ...] = ("apng", "gif")
FORMAT_LABELS = {"apng": "APNG (lossless)", "gif": "GIF"}
FORMAT_SUFFIX = {"apng": ".png", "gif": ".gif"}
MIN_SCALE = 1
MAX_SCALE = 8
MIN_SIDE_PX = 256  # the default scale makes the image at least this wide and tall
GIF_WARNING = "GIF reduces colors; use APNG for lossless"
NO_INTERPOLATION_NOTE = (
    "Frames are rendered from the data at its native pixel grid and enlarged by whole-pixel "
    "replication only. The smooth display option does not apply to the export."
)


MIN_FPS = 1
MAX_FPS = 60
DEFAULT_FPS = 10


def clamp_fps(value: Any, default: int = DEFAULT_FPS) -> int:
    """Playback speed in frames per second, whole numbers from 1 to 60."""
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        n = int(default)
    return min(max(n, MIN_FPS), MAX_FPS)


AXES: Tuple[str, ...] = ("frame", "x", "y", "z")
AXIS_LABELS = {"frame": "Frame", "x": "X", "y": "Y", "z": "Z"}
DEFAULT_AXIS = "frame"


def normalize_axis(value: Any) -> str:
    """The axis playback and export step: ``frame``, ``x``, ``y`` or ``z`` (case-insensitive)."""
    text = str(value).strip().lower()
    if text in AXES:
        return text
    raise ValueError(f"movie axis: got {value!r}, expected one of {AXES}")


class MovieCancelled(Exception):
    """The export was cancelled; the partial file is gone."""


def normalize_format(value: Any) -> str:
    text = str(value).strip().lower()
    if text.startswith("apng") or text in ("png",):
        return "apng"
    if text == "gif":
        return "gif"
    raise ValueError(f"movie format: got {value!r}, expected one of {FORMATS}")


def clamp_scale(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = MIN_SCALE
    return min(max(n, MIN_SCALE), MAX_SCALE)


def default_scale(width: int, height: int) -> int:
    """The smallest integer factor (1..8) that makes the image at least 256 px on both sides."""
    w, h = max(int(width), 1), max(int(height), 1)
    for s in range(MIN_SCALE, MAX_SCALE + 1):
        if w * s >= MIN_SIDE_PX and h * s >= MIN_SIDE_PX:
            return s
    return MAX_SCALE


def upscale(rgb: np.ndarray, scale: int) -> np.ndarray:
    """Integer nearest-neighbor replication: every pixel becomes a ``scale`` x ``scale`` block."""
    arr = np.asarray(rgb)
    s = clamp_scale(scale)
    if s == 1:
        return arr
    return np.repeat(np.repeat(arr, s, axis=0), s, axis=1)


class ScaledFrame:
    """A frame that is drawn at the export scale, so its border lines stay one output pixel wide.

    ``draw(scale)`` returns ``(h * scale, w * scale, 3)`` uint8; ``size`` is the native ``(w, h)``.
    Calling the frame gives it at native size.
    """

    def __init__(self, draw: Callable[[int], np.ndarray], size: Tuple[int, int]) -> None:
        self._draw = draw
        self.size = (int(size[0]), int(size[1]))

    def at_scale(self, scale: int) -> np.ndarray:
        return self._draw(clamp_scale(scale))

    def __call__(self) -> np.ndarray:
        return self.at_scale(1)


def frame_duration_ms(fps: float) -> int:
    return max(int(round(1000.0 / max(float(fps), 0.001))), 1)


def color_count(frames: Iterable[np.ndarray], limit: int = 257) -> int:
    """Distinct RGB colors over all frames (stops counting at ``limit``)."""
    seen: set = set()
    for f in frames:
        a = np.asarray(f, dtype=np.uint32)
        packed = (a[..., 0] << 16) | (a[..., 1] << 8) | a[..., 2]
        seen.update(np.unique(packed).tolist())
        if len(seen) >= limit:
            break
    return len(seen)


def gif_is_lossless(frames: Iterable[np.ndarray]) -> bool:
    return color_count(frames) <= 256


def _indexed_frames(frames: List[np.ndarray]) -> List[Image.Image]:
    """Palette images sharing one palette; exact because the colors number at most 256."""
    packed = [
        (np.asarray(f, dtype=np.uint32)[..., 0] << 16) | (np.asarray(f, dtype=np.uint32)[..., 1] << 8)
        | np.asarray(f, dtype=np.uint32)[..., 2]
        for f in frames
    ]
    colors = np.unique(np.concatenate([p.ravel() for p in packed]))
    palette = np.zeros((256, 3), dtype=np.uint8)
    palette[: colors.size, 0] = (colors >> 16) & 255
    palette[: colors.size, 1] = (colors >> 8) & 255
    palette[: colors.size, 2] = colors & 255
    out: List[Image.Image] = []
    for p in packed:
        idx = np.searchsorted(colors, p).astype(np.uint8)
        im = Image.fromarray(idx, mode="P")
        im.putpalette(palette.reshape(-1).tolist())
        out.append(im)
    return out


def _quantized_frames(frames: List[np.ndarray]) -> List[Image.Image]:
    """More than 256 colors: reduce each frame with Pillow, no dithering."""
    out: List[Image.Image] = []
    for f in frames:
        im = Image.fromarray(np.asarray(f, dtype=np.uint8), mode="RGB")
        out.append(im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
    return out


def _save(frames: List[np.ndarray], path: str, fmt: str, fps: float) -> None:
    duration = frame_duration_ms(fps)
    if fmt == "apng":
        imgs = [Image.fromarray(np.asarray(f, dtype=np.uint8), mode="RGB") for f in frames]
        imgs[0].save(path, format="PNG", save_all=True, append_images=imgs[1:], duration=duration, loop=0)
        return
    imgs = _indexed_frames(frames) if gif_is_lossless(frames) else _quantized_frames(frames)
    imgs[0].save(path, format="GIF", save_all=True, append_images=imgs[1:], duration=duration, loop=0,
                 disposal=1, optimize=False)


def write_movie(
    frames: Iterable[Any],
    path: str | os.PathLike,
    fmt: str = "apng",
    fps: float = 10.0,
    scale: int = 1,
    *,
    cancel: Optional[threading.Event] = None,
    progress: Optional[Callable[[int], None]] = None,
    info: Optional[dict] = None,
) -> int:
    """Write ``frames`` (uint8 RGB arrays at the native grid, or callables returning one) to ``path``.

    Returns the number of frames; ``info['lossless']`` tells whether the file holds every frame exactly. Raises ``MovieCancelled`` on cancel and re-raises any error; in both
    cases the partial file is removed.
    """
    fmt = normalize_format(fmt)
    scale = clamp_scale(scale)
    dest = Path(path)
    part = dest.with_name(dest.name + ".part")
    scaled: List[np.ndarray] = []
    native: Optional[Tuple[int, int]] = None
    try:
        for item in frames:
            if cancel is not None and cancel.is_set():
                raise MovieCancelled()
            done = isinstance(item, ScaledFrame)  # it is drawn at the export scale
            rgb = item.at_scale(scale) if done else item() if callable(item) else item
            arr = np.asarray(rgb, dtype=np.uint8)
            if arr.ndim != 3 or arr.shape[2] != 3:
                raise ValueError(f"movie frame: got shape {arr.shape}, expected (height, width, 3)")
            size = (item.size[1], item.size[0]) if done else arr.shape[:2]
            if native is None:
                native = size
            elif size != native:
                raise ValueError("movie frame: every frame must have the same size")
            scaled.append(arr if done else upscale(arr, scale))
            if progress is not None:
                progress(len(scaled))
        if cancel is not None and cancel.is_set():
            raise MovieCancelled()
        if not scaled:
            raise ValueError("movie: no frames to write")
        if info is not None:
            info["lossless"] = fmt == "apng" or gif_is_lossless(scaled)
        _save(scaled, str(part), fmt, fps)
        if cancel is not None and cancel.is_set():
            raise MovieCancelled()
        os.replace(part, dest)
        return len(scaled)
    except BaseException:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise


class MovieJob:
    """``write_movie`` on a worker thread, fed frame by frame (bounded) from the Tk thread.

    ``feed`` returns False when the queue is full (try again on the next tick) so the producer never
    blocks the Tk thread. ``poll`` reports ``(written, state, error)`` with state running / done /
    cancelled / error.
    """

    def __init__(self, path: str, fmt: str, fps: float, scale: int, *, depth: int = 4) -> None:
        self.path = str(path)
        self.fmt = normalize_format(fmt)
        self.fps = float(fps)
        self.scale = clamp_scale(scale)
        self._queue: "queue.Queue[Any]" = queue.Queue(maxsize=max(int(depth), 1))
        self._cancel = threading.Event()
        self._written = 0
        self._state = "running"
        self._error: Optional[str] = None
        self.info: dict = {}
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="brkraw-movie", daemon=True)
        self._thread.start()

    _END = object()

    def _frames(self) -> Iterator[Any]:
        while True:
            try:
                item = self._queue.get(timeout=0.05)
            except queue.Empty:
                if self._cancel.is_set():
                    return
                continue
            if item is self._END:
                return
            yield item

    def _count(self, n: int) -> None:
        with self._lock:
            self._written = n

    def _run(self) -> None:
        try:
            write_movie(self._frames(), self.path, self.fmt, self.fps, self.scale,
                        cancel=self._cancel, progress=self._count, info=self.info)
            state, err = "done", None
        except MovieCancelled:
            state, err = "cancelled", None
        except BaseException as exc:  # shown in one line by the popup
            line = (str(exc).splitlines() or [type(exc).__name__])[0]
            state, err = "error", line or type(exc).__name__
        with self._lock:
            self._state, self._error = state, err

    def feed(self, item: Any) -> bool:
        try:
            self._queue.put_nowait(item)
            return True
        except queue.Full:
            return False

    def finish(self) -> None:
        while not self._cancel.is_set():
            try:
                self._queue.put(self._END, timeout=0.05)
                return
            except queue.Full:
                continue

    def cancel(self) -> None:
        self._cancel.set()

    def poll(self) -> Tuple[int, str, Optional[str]]:
        with self._lock:
            return self._written, self._state, self._error

    def join(self, timeout: Optional[float] = None) -> None:
        self._thread.join(timeout)


def _hex_rgb(color: Any) -> Tuple[int, int, int]:
    """``(r, g, b)`` of a ``"#rrggbb"`` / ``"#rgb"`` text or an RGB triple 0..255; else yellow."""
    if isinstance(color, (tuple, list)):
        if len(color) == 3:
            r, g, b = (min(max(int(c), 0), 255) for c in color)
            return r, g, b
        return 255, 255, 0
    text = str(color or "#ffff00").lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except ValueError:
        return 255, 255, 0


def plane_rgb(
    base: Any,
    window: Optional[Tuple[float, float]] = None,
    layers: Optional[Iterable[Tuple[np.ndarray, np.ndarray]]] = None,
    crosshair: Optional[Tuple[int, int]] = None,
    color: Any = None,
    scale: int = 1,
) -> np.ndarray:
    """One plane as the viewport draws it at its native grid (enlarged ``scale`` times): ``(h, w, 3)`` uint8, rows top-down.

    ``base`` is the plane as the controller hands it to a viewport (raw values mapped through
    ``window``, or already color), ``layers`` the ``(rgb, alpha)`` pairs over it. ``crosshair`` is the
    ``(row, col)`` of the viewport (row 0 at the bottom); it is burned in one data pixel wide.
    Border lines of label layers are one output pixel wide at every ``scale``.
    """
    arr = np.asarray(base)
    if np.iscomplexobj(arr):
        arr = np.abs(arr)
    if arr.ndim == 3 and arr.shape[2] == 3:
        if arr.dtype != np.uint8:
            if np.issubdtype(arr.dtype, np.floating):
                arr = (np.clip(arr, 0.0, 1.0) * 255.0).astype(np.uint8)
            else:
                arr = np.clip(arr, 0, 255).astype(np.uint8)
        rgb = arr
    else:
        win = normalize_window(window)
        if win is None:
            win = default_window(arr)
        u8 = window_to_index(arr, win[0], win[1])
        rgb = np.stack([u8, u8, u8], axis=2)
    h, w = rgb.shape[0], rgb.shape[1]
    usable = [(c, a) for c, a in (layers or []) if np.shape(c) == (h, w, 3) and np.shape(a) == (h, w)]
    if usable:
        rgb = composite_over(rgb, usable)
    out = np.flipud(np.ascontiguousarray(rgb)).copy()
    s = clamp_scale(scale)
    out = upscale(out, s)
    if has_borders(layers):
        out = draw_borders(np.array(out), layers, (h, w))
    if crosshair is not None:
        r, c = int(crosshair[0]), int(crosshair[1])
        if 0 <= r < h and 0 <= c < w:
            line = _hex_rgb(color)
            out[(h - 1 - r) * s:(h - r) * s, :, :] = line
            out[:, c * s:(c + 1) * s, :] = line
    return out


def mosaic_frame(parts: List[Any], columns: int, *, fill: int = 0) -> ScaledFrame:
    """:func:`mosaic_rgb` of tiles of which some are drawn at the export scale (:class:`ScaledFrame`)."""
    first = parts[0]
    tw, th = first.size if isinstance(first, ScaledFrame) else (np.shape(first)[1], np.shape(first)[0])
    cols = max(min(int(columns), len(parts)), 1)
    rows = -(-len(parts) // cols)

    def draw(scale: int) -> np.ndarray:
        return mosaic_rgb([p.at_scale(scale) if isinstance(p, ScaledFrame) else upscale(p, scale) for p in parts],
                          columns, fill=fill)

    return ScaledFrame(draw, (cols * tw, rows * th))


def draw_title(rgb: np.ndarray, text: str, color: str, *, scale: int = 1,
               backing: Optional[str] = None) -> np.ndarray:
    """A copy of ``rgb`` with ``text`` at its top left, in a smaller font when the picture is narrow.

    ``scale``: ``rgb`` is a frame already enlarged that many times; the text is laid out on the native
    grid and enlarged with it. ``backing``: the color of a rectangle behind the text (None: none).
    """
    pic = Image.fromarray(np.ascontiguousarray(rgb), mode="RGB")
    s = clamp_scale(scale)
    mask = Image.new("L", (pic.width // s, pic.height // s))
    draw = ImageDraw.Draw(mask)
    for size in range(10, 4, -1):
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:  # an older Pillow: one size only
            font = ImageFont.load_default()
        if draw.textlength(text, font=font) <= mask.width - 2:
            break
    draw.text((1, 1), text, fill=255, font=font)
    box = mask.getbbox() if backing else None
    if box:
        ImageDraw.Draw(pic).rectangle((max(box[0] - 1, 0) * s, max(box[1] - 1, 0) * s,
                                       (box[2] + 1) * s - 1, (box[3] + 1) * s - 1), fill=backing)
    pic.paste(color, (0, 0), mask.resize(pic.size, Image.Resampling.NEAREST))
    return np.array(pic)


def mosaic_rgb(tiles: Iterable[np.ndarray], columns: int, *, fill: int = 0) -> np.ndarray:
    """Tiles (same size) placed in a grid of ``columns``, row by row; empty places hold the gray ``fill``."""
    tl = [np.asarray(t, dtype=np.uint8) for t in tiles]
    if not tl:
        raise ValueError("mosaic: no tiles")
    cols = max(min(int(columns), len(tl)), 1)
    rows = -(-len(tl) // cols)
    th, tw = tl[0].shape[:2]
    out = np.full((rows * th, cols * tw, 3), fill, dtype=np.uint8)
    for i, t in enumerate(tl):
        if t.shape[:2] != (th, tw):
            raise ValueError("mosaic: tiles differ in size")
        r, c = divmod(i, cols)
        out[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = t
    return out
