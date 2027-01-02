"""The position as the viewer writes it: voxel number, scanner mm or mm from a zero point.

``PositionMixin`` is a base of ``ViewerController``, on top of ``MosaicCenterMixin`` whose center point is the
zero point. One choice (``position_mode``) serves the slice views, the single view and the mosaic. The
scanner frame is the converter's; for a NIfTI (and an external image) it is the world of its affine.
"""
from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

import numpy as np

from brkraw_viewer.core import position as pos
from brkraw_viewer.core.resample import SNAP_TOL
from brkraw_viewer.core.slice_distance import slice_distances

logger = logging.getLogger("brkraw.viewer")

PLANE_TITLES = {"xy": ("X-Y", 2), "xz": ("X-Z", 1), "zy": ("Z-Y", 0)}


class PositionMixin:
    # class-level defaults: code paths work on instances built without __init__
    _position_mode: str = "number"
    _position_link: Optional[tuple] = None  # (view key, scanner-from-shown-world matrix or None)

    def position_mode(self) -> str:
        return self._position_mode

    def set_position_mode(self, mode: str) -> None:
        """"number", "scanner" or "zero". "zero" without a zero point sets it at the crosshair."""
        self._position_mode = pos.check_mode(mode)
        if self._viewer_volume is None:
            self._position_push()
            return
        self._center_sync()
        if self._position_mode == "zero" and self._center is None:
            self._center_note = None  # an old reason is not said again
            self._position_zero_here()
        self._render_viewer_views()

    def on_viewer_position_mode(self, mode: str) -> None:
        self.set_position_mode(mode)

    def on_viewer_position_zero(self) -> None:
        """The one button: zero at the crosshair, or clear the zero point."""
        if self._viewer_volume is None:
            return
        if self._center is None:
            self.on_viewer_mosaic_center_set()
        else:
            self.clear_mosaic_center()

    def _position_world_name(self) -> str:
        return "World" if self._nifti_current is not None or self._external_name is not None else "Scanner"

    def _position_cursor(self) -> Optional[tuple]:
        """Center and coordinate entry need a scan, even when the underlay is still drawn."""
        return None if self._viewer_volume is None else self._display_cursor()

    def _display_cursor(self, *, pixel: bool = False) -> Optional[tuple]:
        """Crosshair on the displayed grid, fractional when its subdivision has changed."""
        if self._ul_active():
            if pixel or self._ul_cursor_key is None:
                return self._ul_grid, self._ul_cursor
            return self._ul_grid, tuple(self._ul_point_in(self._ul_grid.affine))
        if self._viewer_volume is None:
            return None
        grid = self._display_grid()
        if grid is None:
            return None
        st = self.state.viewer
        voxel = tuple(min(max(int(v), 0), n - 1) for v, n in zip((st.x_index, st.y_index, st.z_index), grid.shape))
        return grid, voxel

    def _position_scanner_from_world(self) -> Optional[np.ndarray]:
        """Scanner coordinates from the shown world, or None when the scan cannot give them."""
        if self._nifti_current is not None or self._external_name is not None:
            return np.eye(4)
        if self._viewer_raw_affine is None:
            return None
        grid = self._center_grid()
        if grid is None:
            return None
        dataset, scan, space = self._center_tag()
        flips = self._center_flips()
        key = (dataset, scan, space, flips, np.asarray(grid[0], dtype=float).tobytes(), bool(self._viewer_hook_enabled))
        if self._position_link is None or self._position_link[0] != key:
            matrix = None
            link = self._center_link(scan, space, flips, grid) if dataset[0] == "study" else None
            if link is not None:
                try:
                    matrix = np.linalg.inv(link[0])
                except np.linalg.LinAlgError:
                    matrix = None
            elif space[0] == "scanner" and not any(flips):
                matrix = np.eye(4)  # the shown world is the scanner frame
            self._position_link = (key, matrix)
        return self._position_link[1]

    def _position_frame(self, mode: str, grid: Any) -> Optional[np.ndarray]:
        """Matrix from a voxel of ``grid`` to the coordinates written in ``mode``; None when there are none."""
        if mode == "zero":
            if self._center is None:
                return None
            shift = np.eye(4)
            shift[:3, 3] = -np.asarray(self._center["world"], dtype=float)
            return shift @ grid.affine
        if mode == "scanner":
            matrix = self._position_scanner_from_world()
            return None if matrix is None else matrix @ grid.affine
        return None

    def crosshair_position(self, form: str) -> Tuple[float, float, float]:
        """The crosshair in ``form`` ("number": voxel of the shown scan; else mm). ValueError without it."""
        pos.check_mode(form)
        if self._viewer_volume is None:
            raise ValueError("position: got no loaded image, expected a loaded scan")
        if form == "number":
            st = self.state.viewer
            return int(st.x_index), int(st.y_index), int(st.z_index)
        self._center_sync()
        if form == "zero" and self._center is None:
            raise ValueError("position: got no zero point, expected one (set_center or position = 'zero')")
        cursor = self._position_cursor()
        frame = None if cursor is None else self._position_frame(form, cursor[0])
        if frame is None:
            raise ValueError("position: got a scan without a scanner frame, expected scanner coordinates")
        x, y, z = (float(v) for v in pos.coords(frame, cursor[1]))
        return x, y, z

    def on_viewer_position_entry(self, axis: str, value: float) -> None:
        """A typed coordinate (mm) in the field of array ``axis`` moves the crosshair there."""
        cursor = self._position_cursor()
        if cursor is None or not np.isfinite(value):
            return
        grid, voxel = cursor
        frame = self._position_frame(self._position_mode, grid)
        if frame is None:
            return
        point = pos.coords(frame, voxel)
        component = pos.frame_axes(frame)["xyz".index(axis)]
        delta = float(value) - point[component]
        point[component] = float(value)
        target = pos.voxel_at(frame, grid.shape, point)
        if not self._ul_active():
            self.on_viewer_jump(*target)
            return
        # A typed mm change can move all three axes on a tilted grid, even to the
        # center of the current pixel. Ignore axes with no displacement before rounding.
        shift = np.linalg.inv(frame)[:3, component] * delta
        changes = {k: target[k] for k in range(3) if abs(shift[k]) >= SNAP_TOL}
        st = self.state.viewer
        before = (st.x_index, st.y_index, st.z_index)
        self._ul_set_cursor(changes, current=voxel)
        self._render_viewer_views()
        self._emit_crosshair(before)

    def _position_state(self) -> dict:
        """What the panel writes: the choice, the fields and the slice texts."""
        mode = self._position_mode
        cursor = self._display_cursor(pixel=mode == "number")
        state: dict = {
            "mode": mode, "world": self._position_world_name(), "has_zero": self._center is not None,
            "ready": self._viewer_volume is not None and cursor is not None, "space": str(self.state.viewer.space),
            "axes": None, "values": None, "titles": None, "crosshair": None,
        }
        if cursor is None or mode == "number":
            return state
        grid, voxel = cursor
        frame = self._position_frame(mode, grid)
        if frame is None:
            return state
        places = pos.decimals(frame)
        point = pos.coords(frame, voxel)
        axes = pos.frame_axes(frame)
        # Slice titles name the displayed planes, while the fields give the exact point.
        indices = self._ul_cursor if self._ul_active() else voxel
        titles = {}
        for plane, (name, k) in PLANE_TITLES.items():
            if mode == "zero":  # as the mosaic tiles: from the slice of the zero point
                value = slice_distances(frame, grid.shape[k], k, (0.0, 0.0, 0.0))[0][indices[k]]
            else:
                value = pos.plane_values(frame, grid.shape[k], k)[indices[k]]
            titles[plane] = f"{name} ({pos.plane_name(frame, k)}={pos.format_mm(value, places)} mm)"
        state.update(
            axes=[pos.AXIS_NAMES[a].upper() for a in axes],
            values=[pos.format_mm(point[a], places) for a in axes],
            titles=titles,
            crosshair=" ".join(pos.format_mm(v, places) for v in point) + " mm",
        )
        return state

    def _position_push(self) -> None:
        """Before a draw: set a missing zero point for "zero" and hand the panel the texts.

        ``place`` is the Crosshair card's text: mm, or the voxel numbers x, y, z in "number" (and where there
        are no coordinates); "(off)" behind it when the crosshair is hidden.
        """
        try:
            if self._viewer_volume is not None:
                self._center_sync()
                if self._position_mode == "zero" and self._center is None:
                    self._position_zero_here()
            state = self._position_state()
            place = state["crosshair"]
            cursor = self._display_cursor(pixel=True)
            if place is None:
                place = "-" if cursor is None else ", ".join(str(v) for v in cursor[1])
            if cursor is not None and not self.state.viewer.show_crosshair:
                place += " (off)"
            state["place"] = place
        except Exception as exc:  # a position text must never hide the image
            logger.warning("Position display failed: %s", exc, exc_info=True)
            return
        setter = getattr(self._view, "set_viewer_position", None)
        if callable(setter):
            setter(state)
