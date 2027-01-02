"""Public viewer API for extensions: ``ViewerController.viewer_api`` (version 1.4).

1.4 supports ``layers.add_overlay(..., keep=False)`` for temporary layers that are never restored
and never prompt to save edits. Check ``"layers.add_overlay.keep" in getattr(api, "features", ())``.
1.4 adds ``registration`` (the transform of a layer and the registration mode) and the events
``registration_action`` and ``registration_finished``.
1.3 spells the key ``color`` in ``rois.list()`` and ``plots.show``; ``plots.show`` still reads the
``"colour"`` of 1.2, with a DeprecationWarning.
1.2 adds signed colormaps to the layer style (``layers.get_style`` / ``set_style``, ``LayerInfo``).

One facade with ``layers``, ``rois``, ``view``, ``timecourse``, ``loading``, ``movie``, ``registration``
and ``events``. Every call is main-thread
only (RuntimeError elsewhere); bad input raises ValueError and is never clamped silently.
It imports no Tk.
"""
from __future__ import annotations

import logging
import math
import re
import sys
from pathlib import Path
import time
import warnings
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Sequence, Tuple

from .layers_api import _main_thread

if TYPE_CHECKING:
    from .viewer import ViewerController

logger = logging.getLogger("brkraw_viewer.viewer_api")

API_VERSION = "1.4"
_COLOR_KEY_1_2 = "colour"  # read by plots.show when a dict has no "color"
EVENT_NAMES = (
    "crosshair_changed",
    "frame_changed",
    "window_changed",
    "scan_changed",
    "roi_added",
    "roi_removed",
    "roi_changed",
    "viewer_ready",
    "viewer_invalidated",
    "external_opened",
    "external_closed",
    "derived_shown",
    "derived_closed",
    "underlay_changed",
    "roi_selected",
    "load_changed",
    "layout_changed",
    "registration_action",
    "registration_finished",
)
SPACES = ("raw", "scanner", "subject_ras")


def _uid(params: Any, key: str) -> Optional[str]:
    try:
        val = params.get(key)
    except Exception:
        return None
    if isinstance(val, (list, tuple)):
        val = val[0] if val else None
    if isinstance(val, bytes):
        val = val.decode("utf-8", "replace")
    if val is None:
        return None
    text = str(val).strip().strip("<>").strip()
    return text or None


def visu_uids(dataset: Any, scan_id: int, reco_id: int) -> Tuple[Optional[str], Optional[str]]:
    """``(VisuUid, VisuStudyUid)`` of one reco of the dataset; None for one that is missing."""
    try:
        params = dataset.get_scan(int(scan_id)).avail[int(reco_id)].file_visu_pars
    except Exception:
        return None, None
    return _uid(params, "VisuUid"), _uid(params, "VisuStudyUid")


def _int(name: str, v: Any) -> int:
    if isinstance(v, bool) or not hasattr(v, "__index__"):
        raise ValueError(f"{name}: got {v!r}, expected an integer")
    return int(v)


class EventsAPI:
    """Subscribe to viewer events; callbacks run on the Tk main thread."""

    def __init__(self) -> None:
        self._subs: Dict[int, Tuple[str, Callable[..., Any]]] = {}
        self._next = 1

    def subscribe(self, name: str, callback: Callable[..., Any]) -> int:
        _main_thread()
        if name not in EVENT_NAMES:
            raise ValueError(f"name: got {name!r}, expected one of {list(EVENT_NAMES)}")
        if not callable(callback):
            raise ValueError(f"callback: got {callback!r}, expected a callable")
        token = self._next
        self._next += 1
        self._subs[token] = (name, callback)
        return token

    def unsubscribe(self, token: int) -> None:
        _main_thread()
        if token not in self._subs:
            raise ValueError(f"token: got {token!r}, expected a token returned by subscribe and not yet unsubscribed")
        del self._subs[token]

    def _emit(self, name: str, /, **payload: Any) -> None:
        for token, (ev, cb) in list(self._subs.items()):
            if ev != name or token not in self._subs:
                continue
            try:
                cb(**payload)
            except Exception:
                logger.exception("viewer_api event %r: callback failed", name)


class ROIsAPI:
    """Temporary ROIs of the shown scan."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl

    def list(self) -> List[dict]:
        """ROIs in creation order: ``id``, ``shape``, ``geometry`` (list of numbers), ``axis``, ``index``,
        ``thickness`` (slices), ``n`` (voxels in all its slices) and ``color``."""
        _main_thread()
        return [
            {"id": r["id"], "shape": r["shape"], "geometry": [float(v) for v in r["geometry"]],
             "axis": r["axis"], "index": r["index"], "thickness": int(r["thickness"]),
             "n": int(r["n_mask"]), "color": r["color"]}
            for r in self._ctl.rois()
        ]

    def add(
        self, shape: str, geometry: Sequence[float], axis: int = 2, index: Optional[int] = None, thickness: int = 1
    ) -> str:
        """Add a ROI; ``thickness`` (odd, 1 or more) is the number of slices along ``axis`` it covers."""
        _main_thread()
        return self._ctl.set_roi(shape, geometry, axis=axis, index=index, thickness=thickness)

    @property
    def selected(self) -> Optional[str]:
        """The id of the selected ROI, or None (the Voxel tab). Set an id or None like clicking a ROI tab."""
        _main_thread()
        rid = self._ctl._active_roi_id
        return rid if rid in self._ctl._rois else None

    @selected.setter
    def selected(self, roi_id: Optional[str]) -> None:
        _main_thread()
        if roi_id is not None and roi_id not in self._ctl._rois:
            raise ValueError(f"roi_id: got {roi_id!r}, expected None or one of {sorted(self._ctl._rois)}")
        self._ctl.on_viewer_roi_select(roi_id)

    def update(
        self,
        roi_id: str,
        *,
        geometry: Optional[Sequence[float]] = None,
        axis: Optional[int] = None,
        index: Optional[int] = None,
        thickness: Optional[int] = None,
    ) -> None:
        """Redraw ROI ``roi_id`` in place (id, color and tab stay); an argument left None keeps its value.

        Fires ``roi_changed`` for the redraw and again when the new timecourse is in. ValueError for an unknown ROI, a ROI without a drawing yet, a ROI drawn on
        the underlay, or bad geometry, axis, index or thickness (nothing changes then)."""
        _main_thread()
        ctl = self._ctl
        roi = ctl._rois.get(roi_id)
        if roi is None:
            raise ValueError(f"roi_id: got {roi_id!r}, expected one of {sorted(ctl._rois)}")
        if roi.get("mask") is None:
            raise ValueError(f"roi_id: {roi_id!r} has no drawing yet, expected a drawn ROI (use add)")
        if roi.get("view") is not None:
            raise ValueError(f"roi_id: {roi_id!r} was drawn on the underlay, expected a ROI of the shown scan (remove and add)")
        ctl._roi_replace = roi_id
        # without a new geometry or axis the ROI keeps its very voxels: after a correction of a NIfTI, or drawn on
        # a mosaic tile, they need not be those its geometry gives
        ctl._roi_same_mask = roi["mask"] if geometry is None and axis is None else None
        try:
            ctl.set_roi(
                roi["shape"],
                roi["geometry"] if geometry is None else geometry,
                axis=roi["axis"] if axis is None else _int("axis", axis),
                index=roi["index"] if index is None else _int("index", index),
                thickness=int(roi["thickness"]) if thickness is None else _int("thickness", thickness),
            )
        finally:
            ctl._roi_replace = ctl._roi_same_mask = None

    def remove(self, roi_id: str) -> None:
        _main_thread()
        if roi_id not in self._ctl._rois:
            raise ValueError(f"roi_id: got {roi_id!r}, expected one of {sorted(self._ctl._rois)}")
        self._ctl._delete_roi(roi_id)

    def clear(self) -> None:
        _main_thread()
        self._ctl._drop_roi("cleared by the API")

    def timecourse(self, roi_id: str, *, wait: bool = False, timeout: Optional[float] = None) -> Optional[dict]:
        """``{mean, sd, sem, n}`` per frame of one ROI, or None while the answer is pending."""
        _main_thread()
        ctl = self._ctl
        end = None if timeout is None else time.monotonic() + float(timeout)
        while True:
            roi = ctl._rois.get(roi_id)
            if roi is None:
                raise ValueError(f"roi_id: got {roi_id!r}, expected one of {sorted(ctl._rois)}")
            ans = ctl._roi_answer(roi)
            if ans is not None:
                n = [int(v) for v in ans["n_per_frame"]]
                sd = [float(v) for v in ans["sd"]] if ans["sd"] else [float("nan")] * len(n)
                sem = [s / math.sqrt(k) if k > 0 else float("nan") for s, k in zip(sd, n)]
                return {"mean": [float(v) for v in ans["values"]], "sd": sd, "sem": sem, "n": n}
            if not wait:
                return None
            if end is not None and time.monotonic() >= end:
                raise TimeoutError(f"ROI timecourse not ready after {float(timeout):g} s.")
            ctl._pump_events()
            time.sleep(0.005)

    def label_timecourse(self, layer: str, label: Optional[int] = None) -> dict:
        """``{label: values}`` of a label layer, as ``roi_timecourse(layer=, label=)`` today."""
        _main_thread()
        return self._ctl._label_timecourse(layer, label)


class ViewAPI:
    """Read and set the crosshair, position choice, center (zero) point, frame, extra indices, shown scan/reco and space."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl

    def _shape(self) -> tuple:
        shape = self._ctl._viewer_shape
        if self._ctl._viewer_volume is None or not shape or len(shape) < 3:
            raise ValueError("image: got no loaded scan, expected a loaded scan (open a dataset and select a scan first)")
        return tuple(int(n) for n in shape)

    @property
    def crosshair(self) -> Tuple[int, int, int]:
        _main_thread()
        st = self._ctl.state.viewer
        return (int(st.x_index), int(st.y_index), int(st.z_index))

    @crosshair.setter
    def crosshair(self, xyz: Sequence[int]) -> None:
        _main_thread()
        try:
            x, y, z = xyz
        except (TypeError, ValueError):
            raise ValueError(f"crosshair: got {xyz!r}, expected (x, y, z)") from None
        shape = self._shape()
        vals = []
        for name, v, n in zip("xyz", (x, y, z), shape[:3]):
            i = _int(name, v)
            if not 0 <= i < n:
                raise ValueError(f"{name}: got {i}, expected 0..{n - 1}")
            vals.append(i)
        self._ctl.set_crosshair_data(*vals)

    @property
    def position(self) -> str:
        """How every view writes the position: "number" (voxel), "scanner" (mm; a NIfTI's world) or
        "zero" (mm from the center point). Setting "zero" without a center point sets it at the crosshair."""
        _main_thread()
        return self._ctl.position_mode()

    @position.setter
    def position(self, value: str) -> None:
        _main_thread()
        self._ctl.set_position_mode(value)

    def crosshair_in(self, form: str) -> Tuple[float, float, float]:
        """The crosshair as "number" (voxel indices), "scanner" (mm) or "zero" (mm from the center point),
        whatever is shown now. ValueError without an image or, for "zero", without a center point."""
        _main_thread()
        return self._ctl.crosshair_position(form)

    @property
    def center(self) -> Optional[Tuple[float, float, float]]:
        """The center (zero) point as ``(x, y, z)`` in world mm of the shown space, or None."""
        _main_thread()
        return self._ctl.mosaic_center()

    def set_center(self, x: float, y: float, z: float) -> None:
        """Set the center (zero) point, ``x, y, z`` in world mm of the shown space (not voxel indices):
        ``position`` turns to "zero" and the views and mosaic tiles show their distance from it. ValueError for a value that is not a finite number or
        without a loaded image."""
        _main_thread()
        for name, v in zip("xyz", (x, y, z)):
            if isinstance(v, (bool, str)) or not hasattr(v, "__float__") or not math.isfinite(float(v)):
                raise ValueError(f"{name}: got {v!r}, expected a finite number (world mm)")
        self._ctl.set_mosaic_center((float(x), float(y), float(z)))

    def clear_center(self) -> None:
        """Remove the center point; ``position`` "zero" turns to "number" (slice numbers again)."""
        _main_thread()
        self._ctl.clear_mosaic_center()

    @property
    def frame(self) -> int:
        _main_thread()
        return int(self._ctl.state.viewer.frame_index)

    @frame.setter
    def frame(self, value: int) -> None:
        _main_thread()
        shape = self._shape()
        frames = int(self._ctl._viewer_frames) if self._ctl._viewer_frames > 1 else (shape[3] if len(shape) > 3 else 1)
        i = _int("frame", value)
        if not 0 <= i < frames:
            raise ValueError(f"frame: got {i}, expected 0..{frames - 1}")
        self._ctl.on_viewer_frame_change(i)

    @property
    def window(self) -> Optional[Tuple[float, float]]:
        """The (vmin, vmax) the base image is shown with; set (vmin, vmax), or None for Auto."""
        _main_thread()
        w = self._ctl.current_window()
        return None if w is None else (float(w[0]), float(w[1]))

    @window.setter
    def window(self, value: Optional[Sequence[float]]) -> None:
        _main_thread()
        if value is None:
            self._ctl.set_display_style("base", window=None)
            return
        try:
            lo, hi = value
        except (TypeError, ValueError):
            raise ValueError(f"window: got {value!r}, expected None or (vmin, vmax)") from None
        self._ctl.set_display_style("base", window=(lo, hi))

    @property
    def extra_indices(self) -> List[int]:
        _main_thread()
        return [int(i) for i in self._ctl.state.viewer.extra_indices]

    @extra_indices.setter
    def extra_indices(self, values: Sequence[int]) -> None:
        _main_thread()
        dims = self._ctl._fg_extra_dims() if self._ctl._fg is not None else list(self._shape()[4:])
        try:
            vals = [_int("extra_indices", v) for v in values]
        except TypeError:
            raise ValueError(f"extra_indices: got {values!r}, expected a list of integers") from None
        if len(vals) != len(dims):
            raise ValueError(f"extra_indices: got {len(vals)} values, expected {len(dims)}")
        for k, (v, n) in enumerate(zip(vals, dims)):
            if not 0 <= v < n:
                raise ValueError(f"extra_indices[{k}]: got {v}, expected 0..{n - 1}")
        for k, v in enumerate(vals):
            self._ctl.on_viewer_extra_dim_change(k, v)

    @property
    def scan_id(self) -> Optional[int]:
        _main_thread()
        return self._ctl.state.dataset.selected_scan_id

    @property
    def reco_id(self) -> Optional[int]:
        _main_thread()
        return self._ctl.state.dataset.selected_reco_id

    def show(self, scan_id: int, reco_id: Optional[int] = None) -> None:
        """Show scan ``scan_id`` (and reco ``reco_id``, else the first one)."""
        _main_thread()
        sid = _int("scan_id", scan_id)
        scans = [int(s) for s, _ in self._ctl.dataset.scan_entries()]
        if sid not in scans:
            raise ValueError(f"scan_id: got {sid}, expected one of {scans}")
        rid = None
        if reco_id is not None:
            rid = _int("reco_id", reco_id)
            recos = [int(r) for r, _ in self._ctl.dataset.reco_entries(sid)]
            if rid not in recos:
                raise ValueError(f"reco_id: got {rid}, expected one of {recos}")
        self._ctl.action_select_scan(sid)
        if self._ctl.state.dataset.selected_scan_id != sid:  # canceled at the unsaved-labels question
            return
        if rid is not None and self._ctl.state.dataset.selected_reco_id != rid:
            self._ctl.action_select_reco(rid)

    @property
    def space(self) -> str:
        _main_thread()
        return str(self._ctl.state.viewer.space)

    @space.setter
    def space(self, value: str) -> None:
        _main_thread()
        if value not in SPACES:
            raise ValueError(f"space: got {value!r}, expected one of {list(SPACES)}")
        self._ctl.on_viewer_space_change(value)

    @property
    def layout(self) -> str:
        """The viewport layout: ``"1x3"`` (the three views in a row, the default), ``"2x2"``, ``"single"`` or ``"mosaic"`` (the layout icons follow)."""
        _main_thread()
        return str(self._ctl.viewport_layout_state()["layout"])

    @layout.setter
    def layout(self, value: str) -> None:
        _main_thread()
        from ...ui.tabs.viewer.viewport_layout import LAYOUTS

        if value not in LAYOUTS:
            raise ValueError(f"layout: got {value!r}, expected one of {list(LAYOUTS)}")
        self._ctl.set_viewport_layout(layout=value)

    @property
    def single_view(self) -> str:
        """The view the single layout shows: ``"x"``, ``"y"``, ``"z"`` or ``"3d"`` (the view picker follows)."""
        _main_thread()
        return str(self._ctl.viewport_layout_state()["single_view"])

    @single_view.setter
    def single_view(self, value: str) -> None:
        _main_thread()
        from ...ui.tabs.viewer.viewport_layout import AXES

        if value not in AXES:
            raise ValueError(f"single_view: got {value!r}, expected one of {list(AXES)}")
        self._ctl.set_viewport_layout(single_view=value)

    def fit(self) -> None:
        """Zoom 1x: the image fits its pane (the zoom control follows)."""
        _main_thread()
        self._ctl.fit_view()

    @property
    def direction_labels(self) -> bool:
        """Whether the orientation direction labels are drawn (the Direction labels checkbox follows)."""
        _main_thread()
        return bool(self._ctl.direction_labels_enabled())

    @direction_labels.setter
    def direction_labels(self, value: bool) -> None:
        _main_thread()
        if not isinstance(value, bool):
            raise ValueError(f"direction_labels: got {value!r}, expected True or False")
        self._ctl.on_viewer_direction_labels_change(value)


class RegistrationAPI:
    """The transform of a layer (4x4, world of the layer to world of the scan) and the registration mode.

    Events: ``registration_action`` (``layer_id``, ``transform``) after every finished action of the mode (a
    drag, a field, Fit, Reset, Undo, Redo, a step, a set); ``registration_finished`` (``layer_id``,
    ``applied``, ``transform`` or None) when the mode ends."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl

    def get_transform(self, layer_id: str):
        """A copy of the layer's 4x4 transform, or None when it has none."""
        _main_thread()
        return self._ctl.layer_transform(layer_id)

    def set_transform(self, layer_id: str, matrix) -> None:
        """Set it; for the layer in the mode this is one action (Undo takes it back)."""
        _main_thread()
        if matrix is None:
            raise ValueError("transform: got None, expected a 4x4 matrix (clear_transform removes it)")
        self._ctl.set_layer_transform(layer_id, matrix)

    def clear_transform(self, layer_id: str) -> None:
        _main_thread()
        self._ctl.set_layer_transform(layer_id, None)

    @property
    def active(self) -> Optional[str]:
        """The layer in the mode, or None."""
        _main_thread()
        return self._ctl.registration_layer()

    def enter(self, layer_id: str) -> None:
        _main_thread()
        self._ctl.enter_registration(layer_id)

    def apply(self) -> None:
        """Keep the transform and leave the mode."""
        _main_thread()
        self._ctl.apply_registration()

    def cancel(self) -> None:
        """Put back the transform from before and leave the mode."""
        _main_thread()
        self._ctl.cancel_registration()

    def add_step(self, label: str, callback: Callable[..., Any]) -> int:
        """Add a button to the mode (for example "Automatic"). ``callback(layer_id, transform)`` runs on the
        Tk thread and returns the new 4x4 transform (one action) or None; a step that takes long returns
        None and calls ``set_transform`` later."""
        _main_thread()
        return self._ctl.add_registration_step(label, callback)

    def remove_step(self, token: int) -> None:
        _main_thread()
        self._ctl.remove_registration_step(token)


class TimecourseAPI:
    """The Timecourse panel under the viewports."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl

    @property
    def is_open(self) -> bool:
        """True while the panel is unfolded; set True to unfold, False to fold."""
        _main_thread()
        panel = self._ctl._timecourse_panel()
        return False if panel is None else not bool(panel.folded)

    @is_open.setter
    def is_open(self, value: bool) -> None:
        _main_thread()
        if not isinstance(value, bool):
            raise ValueError(f"is_open: got {value!r}, expected True or False")
        panel = self._ctl._timecourse_panel()
        if panel is None:
            raise ValueError("timecourse: got no Viewer tab window, expected a running viewer window")
        panel.unfold() if value else panel.fold()

    @property
    def selected(self) -> str:
        """The shown tab: ``"voxel"``, ``"labels"`` (while there is a label layer) or a ROI id; set it
        like clicking that tab."""
        _main_thread()
        panel = self._ctl._timecourse_panel()
        if panel is not None:
            return str(panel.current)
        rid = self._ctl._active_roi_id
        return rid if rid in self._ctl._rois else "voxel"

    @selected.setter
    def selected(self, key: str) -> None:
        _main_thread()
        ctl = self._ctl
        panel = ctl._timecourse_panel()
        if key == "labels" and panel is not None and "labels" in panel.pages:
            panel.select(key)
            return
        if key != "voxel" and key not in ctl._rois:
            raise ValueError(f"selected: got {key!r}, expected 'voxel' or one of {sorted(ctl._rois)}")
        ctl.on_viewer_timecourse_select(key)
        ctl._sync_panel_selection()


class LoadingAPI:
    """Preview and Full load of the shown scan."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl

    @property
    def state(self) -> dict:
        """``{"mode": "none" | "preview" | "loading", "frames": int, "percent": float or None}``
        (``percent`` only while loading)."""
        _main_thread()
        st = self._ctl._load_state()
        mode = str(st["mode"])
        return {"mode": mode, "frames": int(st["frames"]),
                "percent": float(st["percent"]) if mode == "loading" else None}

    def full_load(self, *, wait: bool = False, timeout: Optional[float] = None) -> bool:
        """Start a Full load like the button. Returns True when all frames are loaded already, or when the
        load started (``wait=False``) or finished (``wait=True``; the Tk loop keeps running, TimeoutError after
        ``timeout`` seconds, ValueError when the load ends without the frames: cancelled or failed).
        False when a load cannot start."""
        _main_thread()
        ctl = self._ctl
        if ctl._full_job_id is None:
            if not ctl._in_preview():
                return True
            if not ctl.start_full_load():
                return False
        if not wait:
            return True
        end = None if timeout is None else time.monotonic() + float(timeout)
        while True:
            if ctl._full_job_id is None:
                if ctl._in_preview():
                    raise ValueError("Full load: ended without the frames (cancelled or failed)")
                return True
            if end is not None and time.monotonic() >= end:
                raise TimeoutError(f"Full load not finished after {float(timeout):g} s.")
            ctl._pump_events()
            time.sleep(0.005)

    def cancel(self) -> None:
        """Cancel a running Full load (no-op when none runs)."""
        _main_thread()
        self._ctl.cancel_full_load()


class MovieAPI:
    """Movie export of the shown views, as the Save movie dialog does it."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl

    def export(
        self,
        path: Any,
        *,
        view: str,
        axis: str,
        start: Optional[int] = None,
        stop: Optional[int] = None,
        step: int = 1,
        fps: Optional[int] = None,
        scale: int = 1,
        fmt: Optional[str] = None,
    ) -> int:
        """Write a movie of ``view`` (``xy``, ``xz``, ``zy``, ``mosaic`` in the mosaic layout, or ``3d``) stepping
        ``axis`` (``frame``, ``x``, ``y`` or ``z``); returns the number of frames.

        ``start`` (first index, default 0), ``stop`` (end, exclusive, default the axis length) and ``step`` pick the
        indices; ``fps`` defaults to the playback speed of the Frame row (1..60); ``scale`` is the whole-pixel
        enlargement 1..8; ``fmt`` is ``"apng"`` or ``"gif"`` (default: from the ``path`` suffix, else apng). A
        missing suffix is added. The viewer is put back where it was. ValueError for bad input or a Frame movie from
        a preview (run ``loading.full_load(wait=True)`` first)."""
        _main_thread()
        if not isinstance(path, (str, Path)) or not str(path):
            raise ValueError(f"path: got {path!r}, expected a file path")
        return self._ctl.export_movie(
            path, view=view, axis=axis, start=0 if start is None else start, stop=stop,
            step=step, fps=fps, scale=scale, fmt=fmt,
        )


class PlotsAPI:
    """Curves of extensions in a plot window (one window per key)."""

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl
        self._wins: Dict[str, Any] = {}
        self._data: Dict[str, dict] = {}

    @staticmethod
    def _seq(name: str, v: Any, n: Optional[int] = None) -> List[float]:
        try:
            vals = [float(a) for a in v]
        except (TypeError, ValueError):
            raise ValueError(f"{name}: got {v!r}, expected a sequence of numbers") from None
        if n is not None and len(vals) != n:
            raise ValueError(f"{name}: got {len(vals)} values, expected {n} (the length of x)")
        return vals

    @staticmethod
    def _color(d: dict, old_read: Optional[list] = None) -> Any:
        """The color of a marker or entry dict: "color", where "#rrggbb" text is turned into (r, g, b);
        without that key the one of API 1.2, noted in ``old_read``."""
        if "color" not in d:
            color = d.get(_COLOR_KEY_1_2)
            if color is not None and old_read is not None:
                old_read.append(True)
            return color
        color = d["color"]
        if isinstance(color, str) and re.fullmatch("#[0-9a-fA-F]{6}", color):
            return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
        return color

    @staticmethod
    def _markers(markers: Optional[Sequence[dict]], old_read: Optional[list] = None) -> List[tuple]:
        """Validate ``markers`` into (start, end|None, "#rrggbb", label|None) tuples."""
        if markers is None:
            return []
        if isinstance(markers, (str, bytes, dict)):
            raise ValueError(f"markers: got {markers!r}, expected a list of dicts")
        from .viewer import _LABEL_PALETTE
        out: List[tuple] = []
        by_label: Dict[Optional[str], tuple] = {}
        for k, m in enumerate(markers):
            if not isinstance(m, dict) or "start" not in m:
                raise ValueError(f"markers[{k}]: got {m!r}, expected a dict with start")
            try:
                start = float(m["start"])
                end = None if m.get("end") is None else float(m["end"])
            except (TypeError, ValueError):
                raise ValueError(f"markers[{k}]: start/end must be numbers, got {m!r}") from None
            if not math.isfinite(start) or (end is not None and not math.isfinite(end)):
                raise ValueError(f"markers[{k}]: start/end must be finite, got {m!r}")
            if end is not None and end <= start:
                raise ValueError(f"markers[{k}].end: got {end}, expected None or > start ({start})")
            label = m.get("label")
            if label is not None and not isinstance(label, str):
                raise ValueError(f"markers[{k}].label: got {label!r}, expected str or None")
            color = PlotsAPI._color(m, old_read)
            if color is not None:
                try:
                    r, g, b = (int(c) for c in color)
                    if not all(0 <= c <= 255 for c in (r, g, b)):
                        raise ValueError
                except (TypeError, ValueError):
                    raise ValueError(f"markers[{k}].color: got {color!r}, expected (r, g, b) 0-255 or None") from None
                hexc = "#%02x%02x%02x" % (r, g, b)
            elif label in by_label:
                hexc = by_label[label][0]
            else:
                pr, pg, pb = _LABEL_PALETTE[len(by_label) % len(_LABEL_PALETTE)]
                hexc = "#%02x%02x%02x" % (int(pr), int(pg), int(pb))
            if label not in by_label or color is not None:
                by_label.setdefault(label, (hexc,))
            out.append((start, end, hexc, label))
        return out

    def show(
        self,
        title: str,
        x: Sequence[float],
        entries: Sequence[dict],
        *,
        x_label: str = "time (s)",
        y_label: str = "signal",
        window: str = "extension",
        markers: Optional[Sequence[dict]] = None,
    ) -> str:
        """Show one curve per entry (``value``, ``name``, ``color`` (r, g, b) or None, ``mean``,
        ``sem`` or None; the band is mean -/+ sem). Re-showing a ``window`` key replaces its data.
        Returns the window key. ValueError on bad input (x, mean and sem must have equal length).

        ``markers``: list of dicts ``start`` (x units), ``end`` (None: dashed vertical line at start;
        > start: light background band), ``label``, ``color`` (r, g, b) or None (one color per label,
        default palette by label order). Display only: the exported CSV is unchanged."""
        _main_thread()
        xs = self._seq("x", x)
        old_read: list = []
        marks = self._markers(markers, old_read)
        rows = []
        for k, e in enumerate(entries):
            if not isinstance(e, dict) or "value" not in e or "mean" not in e:
                raise ValueError(f"entries[{k}]: got {e!r}, expected a dict with value and mean")
            value = _int(f"entries[{k}].value", e["value"])
            mean = self._seq(f"entries[{k}].mean", e["mean"], len(xs))
            sem = e.get("sem")
            sem = self._seq(f"entries[{k}].sem", sem, len(xs)) if sem is not None else None
            color = self._color(e, old_read)
            if color is None:
                from .viewer import _LABEL_PALETTE
                color = _LABEL_PALETTE[k % len(_LABEL_PALETTE)]
            try:
                r, g, b = (int(c) for c in color)
                if not all(0 <= c <= 255 for c in (r, g, b)):
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError(f"entries[{k}].color: got {color!r}, expected (r, g, b) 0-255 or None") from None
            fin = [v for v in mean if math.isfinite(v)]
            mu = sum(fin) / len(fin) if fin else None
            sd = math.sqrt(sum((v - mu) ** 2 for v in fin) / (len(fin) - 1)) if len(fin) > 1 and mu is not None else None
            rows.append({
                "value": value, "name": str(e.get("name") or ""), "color": "#%02x%02x%02x" % (r, g, b),
                "n_voxels": None, "mean": mean, "sem": sem if sem is not None else [float("nan")] * len(xs),
                "sd": sd, "stats": {"mean": mu, "sd": sd, "min": min(fin) if fin else None,
                                    "max": max(fin) if fin else None, "tsnr": None},
            })
        if old_read:
            warnings.warn(f'plots.show: the key "{_COLOR_KEY_1_2}" is deprecated, use "color"',
                          DeprecationWarning, stacklevel=2)
        key = str(window)
        win = self._wins.get(key)
        if win is None or not win.exists():
            win = self._ctl._make_extension_plot_window(str(title), lambda k=key: self._csv(k), lambda k=key: self.close(k))
            if win is None:
                raise ValueError("window: no display available, cannot open a plot window")
            self._wins[key] = win
        win.top.title(str(title))
        win.set_axes(str(title), str(x_label), str(y_label))
        if hasattr(win, "set_markers"):
            win.set_markers(marks)
        win.set_data(rows, xs, single_frame=len(xs) < 2)
        self._data[key] = {"x": xs, "rows": rows}
        return key

    def close(self, key: str) -> None:
        """Close the window of ``key`` (no-op when none is open)."""
        _main_thread()
        win = self._wins.pop(str(key), None)
        self._data.pop(str(key), None)
        if win is not None:
            try:
                win.destroy()
            except Exception:
                logger.debug("extension plot close failed", exc_info=True)

    def _csv(self, key: str) -> None:
        d, win = self._data.get(key), self._wins.get(key)
        if d is None or win is None:
            return
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(parent=win.top, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        vis = set(win.visible_values())
        rows = [r for r in d["rows"] if r["value"] in vis]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("x," + ",".join(f"{r['value']}_mean,{r['value']}_sem" for r in rows) + "\n")
            for i, xv in enumerate(d["x"]):
                fh.write(f"{xv:.9g}," + ",".join(f"{r['mean'][i]:.9g},{r['sem'][i]:.9g}" for r in rows) + "\n")


class ViewerAPI:
    """The one entry point for viewer extensions (``app.viewer_api``)."""

    api_version = API_VERSION
    features = frozenset({"layers.add_overlay.keep"})

    def __init__(self, ctl: "ViewerController") -> None:
        self._ctl = ctl
        self.events = EventsAPI()
        self.rois = ROIsAPI(ctl)
        self.view = ViewAPI(ctl)
        self.plots = PlotsAPI(ctl)
        self.timecourse = TimecourseAPI(ctl)
        self.loading = LoadingAPI(ctl)
        self.movie = MovieAPI(ctl)
        self.registration = RegistrationAPI(ctl)

    def log(self, text: str, level: str = "INFO", source: Optional[str] = None) -> None:
        """Write ``text`` to the viewer's Log window (safe from any thread).

        The line is queued and shown on the Tk thread as ``HH:MM:SS [LEVEL] source: text`` (local time).
        ``level`` is a name such as INFO, WARNING or ERROR; ``source`` defaults to the calling extension's
        name (the top-level package of the caller). Lines written while the window is closed are kept
        (at most 5000, oldest dropped) and shown when it opens.
        """
        if not isinstance(text, str):
            raise ValueError(f"text: got {text!r}, expected a string")
        if not isinstance(level, str) or not level.strip():
            raise ValueError(f"level: got {level!r}, expected a level name such as 'INFO'")
        if source is None:
            source = "extension"
            try:
                name = str(sys._getframe(1).f_globals.get("__name__") or "")
                source = name.split(".")[0] or source
            except Exception:
                pass
        self._ctl.log_hub.add(level.strip().upper(), str(source), text)

    def open_log(self) -> None:
        """Open the Log window, or lift it when it is open (one instance). Main thread only."""
        _main_thread()
        self._ctl.open_log_window()

    def open_external(self, data: Any, affine: Any, *, name: str, tr: Optional[float] = None) -> None:
        """Show an array in the Viewer tab like a scan (temporary, read-only, never saved).

        ``data``: 3D or 4D (x, y, z[, t]) numeric array (copied, shown as float), ``affine``: finite
        4x4, ``name``: label for the title/status, ``tr``: optional seconds per frame. Any loaded
        dataset is unloaded (as closing it does). The Addons, Params and Convert tabs are disabled,
        ``external_mode`` is True, and the status reads "External image: <name> (read-only, not
        saved)". ``layers.get_image()`` returns the array on the display grid. Fires
        ``external_opened`` (payload ``name``). Bad input raises ValueError. ROI timecourses over
        frames are not computed in this mode.
        """
        _main_thread()
        self._ctl.open_external(data, affine, name=name, tr=tr)

    @property
    def underlay(self) -> Optional[dict]:
        """The chosen underlay ``{"scan_id", "reco_id"}`` (display only), or None."""
        _main_thread()
        return self._ctl.underlay_choice

    def set_underlay(self, scan_id: int, reco_id: int = 1) -> None:
        """Show scan ``scan_id`` / reco ``reco_id`` of the open dataset below the shown scan (display only).

        The shown scan keeps its own grid and stays the source of every value, timecourse and ROI
        statistic; fMRI results and layers are kept. Fires ``underlay_changed`` (``scan_id``, ``reco_id``).
        ValueError for a scan or reco not in the open dataset.
        """
        _main_thread()
        self._ctl.set_underlay(_int("scan_id", scan_id), _int("reco_id", reco_id))

    def get_underlay(self) -> Optional[Tuple[Any, Any]]:
        """``(data, affine)`` of the current underlay, or None when no underlay is set (or it is still loading).

        ``data`` is the 3D (x, y, z) float image as displayed, at its native resolution (never resampled to the
        shown scan); ``affine`` is the 4x4 voxel-to-world affine used to place it on screen, in the same space as
        the shown scan's affine. Both are copies: changing them does not change what is drawn.
        """
        _main_thread()
        return self._ctl.underlay_data()

    def clear_underlay(self) -> None:
        """Remove the underlay (fires ``underlay_changed`` with ``scan_id`` and ``reco_id`` None when one was set)."""
        _main_thread()
        self._ctl.clear_underlay()

    def cache_dir(self, name: str) -> Path:
        """Sub-folder ``name`` of the viewer cache folder (``viewer.cache.path``), created on demand.

        ``name`` must match ``[A-Za-z0-9_-]+`` (else ValueError). The exit prompt that offers to
        clear the cache folder covers it.
        """
        _main_thread()
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError(f"name: got {name!r}, expected letters, digits, '_' or '-' only")
        from ..services import viewer_config

        path = viewer_config.resolve_cache_dir() / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def scan_identity(self) -> Optional[dict]:
        """Identity of the shown scan/reco, for cache keys (main thread).

        Returns ``{"dataset_path": str, "scan_id": int, "reco_id": int, "visu_uid": str | None,
        "study_uid": str | None}`` (``visu_uid`` is the reco's ``VisuUid``, ``study_uid`` its
        ``VisuStudyUid``; None when the parameter is missing). None when no scan is shown. For an
        external image: ``{"external": name, "path": its path if known}``.
        """
        _main_thread()
        ctl = self._ctl
        name = getattr(ctl, "_external_name", None)
        if name is not None:
            return {"external": str(name), "path": ctl.nifti_shown_path()}
        ds = ctl.state.dataset
        sid, rid = ds.selected_scan_id, ds.selected_reco_id
        if ds.path is None or sid is None or rid is None:
            return None

        visu, study = visu_uids(ctl.dataset, sid, rid)
        return {
            "dataset_path": str(ds.path),
            "scan_id": int(sid),
            "reco_id": int(rid),
            "visu_uid": visu,
            "study_uid": study,
        }

    def close_external(self) -> None:
        """Leave external mode: clear the image, re-enable the tabs, fire ``external_closed``."""
        _main_thread()
        self._ctl.close_external()

    @property
    def external_mode(self) -> bool:
        """True while an external image is shown."""
        _main_thread()
        return self._ctl.external_mode

    def show_derived(self, data: Any, affine: Any, *, name: str, tr: Optional[float] = None) -> None:
        """Show an array in the Viewer tab instead of the scan image, keeping the dataset loaded.

        ``data``: 3D or 4D (x, y, z[, t]) numeric array (same rules as ``open_external``), ``affine``:
        finite 4x4, ``name``: label, ``tr``: optional seconds per frame. The dataset, the selected
        scan/reco, the crosshair and the ROIs stay; the frame slider follows the derived image's t.
        The status reads "<name> (derived)". Saving and Convert keep working on the scan. A second
        call replaces the derived image. Selecting another scan, Refresh or opening a dataset closes
        it. Fires ``derived_shown`` (payload ``name``). Bad input raises ValueError. Also works on
        top of an external image.
        """
        _main_thread()
        self._ctl.show_derived(data, affine, name=name, tr=tr)

    def close_derived(self) -> None:
        """Back to the scan image (same scan/reco, crosshair kept); fires ``derived_closed``."""
        _main_thread()
        self._ctl.close_derived()

    @property
    def derived_name(self) -> Optional[str]:
        """Name of the shown derived image, or None."""
        _main_thread()
        return self._ctl.derived_name

    def get_series(self, *, timeout: Optional[float] = None) -> Tuple[Any, Any]:
        """The whole series of the shown scan/reco as ``(array (x, y, z, t) float, affine 4x4)``.

        Current slice pack and hook state, on the same display grid and orientation as
        ``layers.get_image()``. A worker load of every frame is waited for on the main thread while the
        Tk loop keeps running (status "Loading series..."). The viewer keeps nothing: the caller owns the
        result. After a Full load of the scan the array is a read-only view of the scan's memmap (stored
        values, native dtype; nothing is copied), not a float copy. A derived image is not returned: it is always the scan's series. In external image mode the held array is returned. A 3D scan gives ``t=1``. Raises
        ValueError when no scan is shown (or the load fails), TimeoutError after ``timeout`` seconds.
        """
        _main_thread()
        return self._ctl.get_series(timeout=timeout)

    @property
    def repetition_time(self) -> Optional[float]:
        """Volume TR in seconds, or None. A derived image without timing has no TR."""
        _main_thread()
        return self._ctl.repetition_time()

    def repetition_time_source(self) -> Optional[str]:
        """Source of repetition_time: "external", "derived", "NPro x PVM_RepetitionTime" (SORDINO and ZTE),
        "NPro x RepetitionTime" (the same in old scans without PVM_RepetitionTime), "scan time / cycles" (VisuAcqScanTime /
        cycles, as brkraw convert), "VisuAcqRepetitionTime" (never for SORDINO, ZTE or segmented EPI)
        or None. Main thread."""
        _main_thread()
        return self._ctl.repetition_time_source()

    def output_base(
        self,
        scan_id: Optional[int] = None,
        reco_id: Optional[int] = None,
        *,
        subdir: Optional[str] = None,
    ) -> Path:
        """Base path (no extension) the Convert tab would use for a scan/reco.

        Output folder (plus ``subdir``) joined with the rendered layout name, which may hold
        sub-folders. Defaults to the shown scan/reco. A relative ``subdir`` is joined to the
        output folder, an absolute one is used as is.
        """
        _main_thread()
        self._ctl._refuse_external("output_base")
        ds = self._ctl.state.dataset
        sid = _int("scan_id", scan_id) if scan_id is not None else ds.selected_scan_id
        rid = _int("reco_id", reco_id) if reco_id is not None else ds.selected_reco_id
        if sid is None:
            raise ValueError("scan_id: no scan is shown, pass scan_id")
        if rid is None:
            recos = [int(r) for r, _ in self._ctl.dataset.reco_entries(int(sid))]
            rid = recos[0] if recos else 1
        out_dir = Path(self._ctl._convert_output_dir or Path.cwd())
        if subdir is not None:
            sub = Path(str(subdir))
            out_dir = sub if sub.is_absolute() else out_dir / sub
        planned = self._ctl._plan_output_paths(
            output_dir=out_dir,
            base_name="",
            scan_id=int(sid),
            reco_id=int(rid),
        )
        if planned:
            first = Path(planned[0])
            name = first.name
            if name.endswith(".nii.gz"):
                name = name[:-7]
            return first.with_name(name)
        return out_dir / f"scan{int(sid):03d}_reco{int(rid):03d}"

    def output_options(self) -> dict:
        """The Convert tab's current ``sidecar``, ``sidecar_format`` and ``compress`` choices."""
        _main_thread()
        return {
            "sidecar": bool(self._ctl._convert_sidecar_enabled),
            "sidecar_format": str(self._ctl._convert_sidecar_format),
            "compress": True,  # the viewer always writes .nii.gz
        }

    @property
    def overlays(self):
        """Plane overlays (``OverlaysAPI``): set_param, set_rgba, clear."""
        _main_thread()
        return self._ctl.overlays_api

    @property
    def layers(self):
        """The layers API (``LayersAPI``), including ``add_overlay(..., keep=False)``."""
        _main_thread()
        return self._ctl.layers_api

    def label_table(self, layer_id: str) -> dict:
        """``{index: {name, rgb, voxels}}`` of a label layer, read-only."""
        return self.layers.label_table(layer_id)

    def set_label_name(self, layer_id: str, index: int, name: str) -> None:
        self.layers.set_label_name(layer_id, index, name)

    def set_label_color(self, layer_id: str, index: int, rgb) -> None:
        self.layers.set_label_color(layer_id, index, rgb)

    def set_label_table(self, layer_id: str, table: dict) -> None:
        """``{index: {name, rgb}}`` of many indices in one call, drawn once."""
        self.layers.set_label_table(layer_id, table)
