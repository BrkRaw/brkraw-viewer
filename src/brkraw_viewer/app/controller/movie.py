"""Controller side of frame playback and movie export (the Frame row of the Viewer tab).

``MovieMixin`` keeps the playback speed in the viewer settings (``viewer.playback.fps``), tells the panel
when the frame in view is still loading, and renders a plane of the current frame at its native grid
(``core.movie.plane_rgb``) for the export. Nothing here reads the screen.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import numpy as np

from brkraw_viewer.core.background import WHITE_HEX, text_color
from brkraw_viewer.core import movie as mv
from brkraw_viewer.core.composite import has_borders
from brkraw_viewer.core.movie import DEFAULT_FPS, clamp_fps

from ..services.viewer_config import load_viewer_config, save_viewer_config

logger = logging.getLogger("brkraw.viewer")


class MovieMixin:
    def viewer_playback_fps(self) -> int:
        """Saved playback speed in frames per second (``viewer.playback.fps``), 1 to 60, default 10."""
        try:
            pb = load_viewer_config().get("playback", {})
            return clamp_fps(pb.get("fps") if isinstance(pb, dict) else None)
        except Exception:
            return DEFAULT_FPS

    def on_viewer_playback_fps_change(self, fps: Any) -> None:
        try:
            cfg = load_viewer_config()
            pb = cfg.get("playback")
            if not isinstance(pb, dict):
                pb = {}
            pb["fps"] = clamp_fps(fps)
            cfg["playback"] = pb
            save_viewer_config(cfg)
        except Exception as exc:  # a settings file that cannot be written must not break the GUI
            logger.warning("Could not save the playback speed: %s", exc)

    def _stop_playback(self) -> None:
        """A scan change stops frame playback (the panel owns the timer)."""
        stop = getattr(getattr(self, "_view", None), "stop_viewer_playback", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                logger.debug("Could not stop playback", exc_info=True)

    def viewer_frame_busy(self) -> bool:
        """True while the shown frame is still being read (a request is pending or about to go out)."""
        return bool(self._pending_frame_requests) or self._frame_request_after_id is not None

    def viewer_movie_plane(self, plane: str) -> Optional[Any]:
        """The plane (``xy``, ``xz`` or ``zy``) of the shown frame at its native grid, colormap, window,
        layers and crosshair setting, as ``(h, w, 3)`` uint8; None when nothing is drawn. With border lines
        of a label layer it is a ``core.movie.ScaledFrame``, drawn at the export scale."""
        if plane not in ("xy", "xz", "zy") or self._viewer_volume is None:
            return None
        got = self._movie_capture()
        views = got.get("views") or {}
        if plane not in views:
            return None
        show = bool(self.state.viewer.show_crosshair)
        cross = (got.get("crosshair") or {}).get(plane) if show else None
        color = self.drawn_crosshair_style().get("color")
        frame = self._movie_frame(views[plane], got.get("window"), (got.get("layers") or {}).get(plane), cross, color)
        if self.position_mode() != "number":  # the slice text in mm, as the view writes it
            titles = self._position_state()["titles"]
            if titles:
                return self._movie_titled(frame, titles[plane])
        return frame

    def viewer_movie_tile(self, info: dict, *, crosshair: bool = False) -> Any:
        """One mosaic tile (a dict of ``viewer_mosaic_tiles``) as ``viewer_movie_plane`` gives a plane."""
        color = self.drawn_crosshair_style().get("color")
        frame = self._movie_frame(info["base"], info.get("window"), info.get("layers"),
                                  info.get("crosshair") if crosshair else None, color)
        return self._movie_titled(frame, str(info.get("label", info["index"])))

    def _movie_titled(self, frame: Any, text: str) -> Any:
        ground = WHITE_HEX if self.viewer_background() == "white" else "#000000"
        ink = text_color(ground)
        if isinstance(frame, mv.ScaledFrame):  # the title goes on after the border lines
            return mv.ScaledFrame(
                lambda s: mv.draw_title(frame.at_scale(s), text, ink, scale=s, backing=ground), frame.size)
        return mv.draw_title(frame, text, ink, backing=ground)

    @staticmethod
    def _movie_frame(base: Any, window: Any, layers: Any, crosshair: Any, color: Any) -> Any:
        if not has_borders(layers):
            return mv.plane_rgb(base, window, layers, crosshair, color)
        h, w = np.shape(base)[:2]
        base = np.array(base)  # drawn later, on the writer's thread
        return mv.ScaledFrame(lambda s: mv.plane_rgb(base, window, layers, crosshair, color, scale=s), (w, h))

    def _movie_capture(self) -> dict:
        self._mosaic_capture = {}
        try:
            self._render_viewer_views()
            return dict(self._mosaic_capture)
        finally:
            self._mosaic_capture = None
