"""Plane overlays for extensions: ``viewer_api.overlays`` (main thread only).

Overlays are keyed by (owner, plane) and drawn above the image and the layers, ordered by
``zindex`` (ties by registration order). They are 2D arrays on the shown plane, not layers.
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
    __slots__ = ("kind", "zindex", "seq", "data", "cmap", "alpha", "vmin", "vmax")

    def __init__(self, kind, zindex, seq, data, cmap=None, alpha=1.0, vmin=0.0, vmax=1.0):
        self.kind, self.zindex, self.seq, self.data = kind, zindex, seq, data
        self.cmap, self.alpha, self.vmin, self.vmax = cmap, alpha, vmin, vmax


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
        """Show a parametric 2D array through a colour map; NaN pixels stay transparent."""
        _main_thread()
        arr = self._check(owner, plane, array2d, ())
        if arr.dtype.kind not in "biuf":
            raise ValueError(f"array dtype: got {arr.dtype}, expected a numeric dtype")
        if not isinstance(cmap, str):
            raise ValueError(f"cmap: got {cmap!r}, expected a colour map name")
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
        self._store[(owner, plane)] = entry
        self._redraw()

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

    def planes(self, grid_shape: Tuple[int, ...]) -> Dict[str, list]:
        """(rgb 0..255 float, alpha) tuples per plane in zindex order; a bad entry is skipped."""
        out: Dict[str, list] = {p: [] for p in PLANES}
        from .viewer import _lut

        for plane in PLANES:
            items = sorted(((k, e) for k, e in self._store.items() if k[1] == plane),
                           key=lambda ke: (ke[1].zindex, ke[1].seq))
            for (owner, _), e in items:
                try:
                    if e.data.shape[:2] != plane_shape(grid_shape, plane):
                        continue
                    if e.kind == "rgba":
                        out[plane].append((e.data[..., :3] * 255.0, e.data[..., 3]))
                    else:
                        from ...core.composite import window_to_index

                        idx = window_to_index(e.data, e.vmin, e.vmax)
                        colours = np.asarray(_lut(e.cmap), dtype=np.uint8)
                        rgb = colours[idx, :3].astype(np.float32)
                        a = np.where(np.isfinite(e.data), np.float32(e.alpha), np.float32(0.0)).astype(np.float32)
                        if colours.shape[1] == 4:  # a saved map with transparent parts
                            a = (a * (colours[idx, 3] / np.float32(255.0))).astype(np.float32)
                        out[plane].append((rgb, a))
                except Exception:
                    logger.warning("Overlay of %r on %s dropped", owner, plane, exc_info=True)
                    self._store.pop((owner, plane), None)
        return out
