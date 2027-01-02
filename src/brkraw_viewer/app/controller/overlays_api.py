"""Plane overlays for extensions: ``viewer_api.overlays`` (main thread only).

Overlays are keyed by (owner, plane) and drawn above the image and the layers, ordered by
``zindex`` (ties by registration order). They are 2D arrays on the shown plane, not layers. Over an
underlay each is sampled onto the plane drawn, and only for the slice it was set for; a mosaic tile
shows it only for that slice too.
The controller owns the store, so a tab detach/attach redraws them; a scan or grid change
clears them after ``viewer_invalidated`` was announced. This module imports no Tk.
"""
from __future__ import annotations

import logging
from itertools import count
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from .layers_api import _main_thread

if TYPE_CHECKING:
    from .viewer import ViewerController

logger = logging.getLogger("brkraw_viewer.overlays")

PLANES = ("xy", "xz", "zy")


def plane_shape(grid_shape: Tuple[int, ...], plane: str) -> Tuple[int, int]:
    """2D shape of a plane of a display grid: xy=(y, x), xz=(z, x), zy=(y, z)."""
    x, y, z = (int(n) for n in grid_shape[:3])
    return {"xy": (y, x), "xz": (z, x), "zy": (y, z)}[plane]


class _Entry:
    __slots__ = ("kind", "zindex", "seq", "data", "cmap", "alpha", "vmin", "vmax", "slice_index")

    def __init__(self, kind, zindex, seq, data, cmap=None, alpha=1.0, vmin=0.0, vmax=1.0):
        self.kind, self.zindex, self.seq, self.data = kind, zindex, seq, data
        self.cmap, self.alpha, self.vmin, self.vmax = cmap, alpha, vmin, vmax
        self.slice_index = 0  # slice of the shown scan the array was set for


class OverlaysAPI:
    """Set, replace and clear per-owner plane overlays of the shown scan."""

    def __init__(self, controller: "ViewerController"):
        self._ctl = controller
        self._store: Dict[Tuple[str, str], _Entry] = {}
        self._seq = count()
        self._grid_key: Optional[tuple] = None

    # ---- validation --------------------------------------------------------

    def _check(self, owner: Any, plane: Any, array: Any, ndim_tail: Tuple[int, ...]) -> np.ndarray:
        if not isinstance(owner, str) or not owner:
            raise ValueError(f"owner: got {owner!r}, expected a non-empty string")
        if plane not in PLANES:
            raise ValueError(f"plane: got {plane!r}, expected one of {PLANES}")
        grid = self._ctl._display_grid()
        if grid is None:
            raise ValueError("overlay: got no loaded scan, expected a loaded scan (open a dataset and select a scan first)")
        arr = np.asarray(array)
        expected = plane_shape(grid.shape, plane) + ndim_tail
        if arr.shape != expected:
            raise ValueError(f"array shape: got {arr.shape}, expected {expected} for plane {plane!r}")
        return arr

    # ---- public API --------------------------------------------------------

    def set_param(self, owner: str, plane: str, array2d, cmap: str = "viridis", alpha: float = 1.0,
                  vmin: Optional[float] = None, vmax: Optional[float] = None, zindex: int = 0) -> None:
        """Show a parametric 2D array through a colormap; NaN pixels stay transparent."""
        _main_thread()
        arr = self._check(owner, plane, array2d, ())
        if arr.dtype.kind not in "biuf":
            raise ValueError(f"array dtype: got {arr.dtype}, expected a numeric dtype")
        if not isinstance(cmap, str):
            raise ValueError(f"cmap: got {cmap!r}, expected a colormap name")
        try:
            alpha = float(alpha)
        except (TypeError, ValueError):
            raise ValueError(f"alpha: got {alpha!r}, expected a value between 0.0 and 1.0") from None
        if not (0.0 <= alpha <= 1.0):
            raise ValueError(f"alpha: got {alpha!r}, expected a value between 0.0 and 1.0")
        data = np.array(arr, dtype=np.float32, copy=True)
        finite = data[np.isfinite(data)]
        lo = float(vmin) if vmin is not None else (float(finite.min()) if finite.size else 0.0)
        hi = float(vmax) if vmax is not None else (float(finite.max()) if finite.size else 1.0)
        self._put(owner, plane, _Entry("param", self._z(zindex), 0, data, cmap, alpha, lo, hi))

    def set_rgba(self, owner: str, plane: str, rgba2d, zindex: int = 0) -> None:
        """Show an (h, w, 4) array: uint8 0..255 or float 0..1 (straight alpha)."""
        _main_thread()
        arr = self._check(owner, plane, rgba2d, (4,))
        if arr.dtype == np.uint8:
            data = arr.astype(np.float32) / 255.0
        elif arr.dtype.kind == "f":
            data = np.nan_to_num(arr.astype(np.float32), nan=0.0).clip(0.0, 1.0)
        else:
            raise ValueError(f"array dtype: got {arr.dtype}, expected uint8 or float")
        self._put(owner, plane, _Entry("rgba", self._z(zindex), 0, data))

    def clear(self, owner: str, plane: Optional[str] = None) -> None:
        """Remove one plane of an owner, or every plane of it when ``plane`` is None."""
        _main_thread()
        if plane is not None and plane not in PLANES:
            raise ValueError(f"plane: got {plane!r}, expected one of {PLANES} or None")
        keys = [k for k in self._store if k[0] == owner and (plane is None or k[1] == plane)]
        for k in keys:
            del self._store[k]
        if keys:
            self._redraw()

    def owners(self) -> List[str]:
        _main_thread()
        return sorted({k[0] for k in self._store})

    # ---- internals ---------------------------------------------------------

    @staticmethod
    def _z(zindex: Any) -> int:
        if isinstance(zindex, bool) or not isinstance(zindex, (int, np.integer)):
            raise ValueError(f"zindex: got {zindex!r}, expected an integer")
        return int(zindex)

    def _put(self, owner: str, plane: str, entry: _Entry) -> None:
        entry.seq = next(self._seq)
        entry.slice_index = self._current_slice(plane)
        self._store[(owner, plane)] = entry
        self._redraw()

    def _current_slice(self, plane: str) -> int:
        """The slice of the shown scan that ``plane`` shows now (clamped like the renderer)."""
        from ...core.underlay import OVERLAY_PLANES

        axis = OVERLAY_PLANES[plane][0]
        st = self._ctl.state.viewer
        index = (st.x_index, st.y_index, st.z_index)[axis]
        return min(max(int(index), 0), int(self._ctl._display_grid().shape[axis]) - 1)

    def _redraw(self) -> None:
        try:
            self._ctl._render_viewer_views()
        except Exception:
            logger.warning("Overlay redraw failed", exc_info=True)

    def invalidate(self, reason: str) -> None:
        """Announce viewer_invalidated (events never raise), then drop every overlay."""
        try:
            self._ctl._emit_viewer_event("viewer_invalidated")
        except Exception:
            logger.warning("viewer_invalidated delivery failed", exc_info=True)
        self._store.clear()

    def check_grid(self, grid: Any, scan_key: Any) -> None:
        """Called by the renderer: a changed grid or scan invalidates the overlays."""
        key = (tuple(int(n) for n in grid.shape[:3]), np.asarray(grid.affine, dtype=float).tobytes(), scan_key)
        if self._grid_key is not None and key != self._grid_key:
            self.invalidate("grid_changed")
        self._grid_key = key

    def reset_grid(self) -> None:
        if self._grid_key is not None:
            self._grid_key = None
        self._store.clear()  # viewer_invalidated was announced by the caller

    def held(self) -> tuple:
        """Everything that is set now, for ``put_back``."""
        return dict(self._store), self._grid_key

    def put_back(self, held: tuple) -> None:
        """The overlays of ``held`` again, on the grid they were set for (nothing is drawn or announced)."""
        store, self._grid_key = held
        self._store = dict(store)

    def planes(self, grid_shape: Tuple[int, ...], onto: Optional[tuple] = None,
               tile: Optional[tuple] = None, only: Optional[str] = None,
               pick: Optional[tuple] = None) -> Dict[str, list]:
        """(rgb 0..255 float, alpha) tuples per plane in zindex order; a bad entry is skipped.

        ``onto`` (an underlay is shown) is ``(render grid, shown grid, render cursor, shown indices,
        linear)``: each array is sampled onto the render slice drawn, nearest unless ``linear`` and the
        array has no hard transparency; an array of another slice than the shown one is left out.
        ``tile`` (a mosaic tile without an underlay) is the shown indices of the tile: the same rule.
        ``only``: that plane alone. ``pick``: ``(rows, columns)`` index arrays, only these pixels are made.
        """
        out: Dict[str, list] = {p: [] for p in PLANES}
        for plane in PLANES if only is None else (only,):
            items = sorted(((k, e) for k, e in self._store.items() if k[1] == plane),
                           key=lambda ke: (ke[1].zindex, ke[1].seq))
            coords = None  # shown indices of the render pixels, computed once per plane
            for (owner, _), e in items:
                try:
                    if e.data.shape[:2] != plane_shape(grid_shape, plane):
                        continue
                    if onto is None:
                        from ...core.underlay import OVERLAY_PLANES

                        if tile is not None and e.slice_index != int(tile[OVERLAY_PLANES[plane][0]]):
                            continue
                        out[plane].append(self._colored(e, e.data if pick is None else e.data[np.ix_(*pick)]))
                        continue
                    from ...core import underlay as _ul

                    render, shown, cursor, indices, linear = onto
                    axis = _ul.OVERLAY_PLANES[plane][0]
                    if e.slice_index != int(indices[axis]):
                        continue
                    if coords is None:
                        coords = _ul.overlay_coords(render, shown, plane, cursor[axis])
                        if pick is not None:  # a side of length 1 holds for every row or column
                            coords = [c[pick[0] if c.shape[0] > 1 else slice(None)]
                                      [:, pick[1] if c.shape[1] > 1 else slice(None)] for c in coords]
                    values, inside = _ul.sample_overlay(
                        e.data, coords, plane, e.slice_index, shown.shape, bool(linear) and self._soft(e))
                    rgb, a = self._colored(e, values)
                    out[plane].append((rgb, np.where(inside, a, np.float32(0.0)).astype(np.float32)))
                except Exception:
                    logger.warning("Overlay of %r on %s dropped", owner, plane, exc_info=True)
                    self._store.pop((owner, plane), None)
        return out

    @staticmethod
    def _soft(e: _Entry) -> bool:
        """True when the array may be sampled linearly: not labels and no hard transparency."""
        if e.kind == "rgba":
            return bool(np.all(e.data[..., 3] > 0.0))
        from ...core import colormaps
        from .viewer import _lut

        if e.cmap == colormaps.LABELS_CMAP or colormaps.is_labels(e.cmap):
            return False
        return bool(np.all(np.isfinite(e.data))) and np.asarray(_lut(e.cmap)).shape[1] == 3

    @staticmethod
    def _colored(e: _Entry, data: np.ndarray) -> tuple:
        """``(rgb 0..255 float, alpha)`` of the entry's values ``data``."""
        if e.kind == "rgba":
            return data[..., :3] * 255.0, data[..., 3]
        from ...core.composite import window_to_index
        from .viewer import _lut

        idx = window_to_index(data, e.vmin, e.vmax)
        colors = np.asarray(_lut(e.cmap), dtype=np.uint8)
        rgb = colors[idx, :3].astype(np.float32)
        a = np.where(np.isfinite(data), np.float32(e.alpha), np.float32(0.0)).astype(np.float32)
        if colors.shape[1] == 4:  # a saved map with transparent parts
            a = (a * (colors[idx, 3] / np.float32(255.0))).astype(np.float32)
        return rgb, a
