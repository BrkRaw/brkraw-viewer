from __future__ import annotations

import bisect
import datetime as dt
import inspect
import json
import math
import queue
import re
import threading
import time
import zipfile
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from weakref import ref
from types import SimpleNamespace
from typing import Any, NamedTuple, Optional, Union, Callable, Sequence, cast

from .helper import (
    flatten_keys as _flatten_keys,
    filter_layout_keys as _filter_layout_keys,
    format_study_date as _format_study_date,
    lookup_nested as _lookup_nested,
    format_value as _format_value,
)

from .dataset import DatasetController
from .mosaic_center import MosaicCenterMixin
from .mosaic_tiles import MosaicTilesMixin
from .position import PositionMixin
from .waiting import WaitingMixin
from .underlay import OUTSIDE_SCAN, UNDERLAY_ROW_ID, UnderlayMixin
from .style_panel import StylePanelMixin
from .nifti_mode import NOT_SAVED, NiftiModeMixin, _corners
from .registration import RegistrationMixin, _PLANE_AXES
from .registries import RegistriesMixin
from .view3d import View3DMixin
from .movie import MovieMixin
from .background import BackgroundMixin
from .fit_label import FitLabelMixin
from .keeping import KeepingMixin
from ..protocols import ViewerView, TaskPopup
from ..state import AppState
from ..services import colormap_store
from ..services import memory_limit as _memory
from ..services import cache_check
from ..services import scan_cache as _scan_cache
from ..services.viewer_config import load_viewer_config, resolve_cache_dir, save_viewer_config
from ..services.worker_manager import WorkerManager
from ..workers.shm import release_shared_array
from ..workers import shm as _shm
from ..workers.protocol import (
    ConvertRequest,
    ConvertResult,
    FullLoadProgress,
    FullLoadRequest,
    FullLoadResult,
    LoadVolumeRequest,
    LoadVolumeResult,
    TimecourseRequest,
    TimecourseResult,
    ReleaseSharedRequest,
    ReloadDatasetRequest,
)

from brkraw import api as brkapi
from brkraw.api.types import SubjectType, SubjectPose, AffineSpace
from brkraw_viewer.utils.orientation import reorient_to_ras, ras_display_affine
from brkraw_viewer.core.composite import (
    LayerPlane, border_plane, label_rgba, layer_rgba, outline_plane, rgb_rgba, signed_rgba, threshold_alpha,
    transparency_mask)
from brkraw_viewer.core.layer_handle import TemporaryLayer
from brkraw_viewer.core.layers import (
    STYLE_FIELDS, THRESHOLD_FIELDS, DisplayStyle, Layer, LayerError, LayerStack)
from brkraw_viewer.core.labelio import save_label_nifti
from brkraw_viewer.core import colormaps as _colormaps
from .look import LookMixin
from .pvsession import PvSessionMixin
from brkraw_viewer.core import labeltable
from brkraw_viewer.core import framegroups as _fgroups
from brkraw_viewer.core.volume_tr import volume_tr
from brkraw_viewer.core.direction_labels import axis_direction_labels, plane_direction_labels
from brkraw_viewer.core.painter import LabelEditor, local_range
from brkraw_viewer.core.roi import DRAWN_THICKNESS
from brkraw_viewer.core.registration import draft_slice
from brkraw_viewer.core.resample import SNAP_TOL, Grid, grid_matrix, map_indices, sample_slice
from brkraw_viewer.core.window import (
    WINDOW_PRESETS,
    data_range,
    default_window,
    drag_window,
    preset_window,
)
from brkraw.api.types import (
    SubjectType,
    SubjectPose,
    AffineSpace,
)
import numpy as np
import logging
from brkraw_viewer.utils import debug_log

logger = logging.getLogger(__name__)

# Fixed palette of ROI colors (outline, list swatch and plot line); ROI Rn takes entry n-1, then cycles.
ROI_PALETTE = (
    "#e6194b",
    "#3cb44b",
    "#4363d8",
    "#f58231",
    "#911eb4",
    "#00bcd4",
    "#f032e6",
    "#c0ca33",
)


class _LayerCmaps:
    """The map names a layer takes: the built-in ones, then the saved ones."""

    def __get__(self, obj: Any, owner: Any = None) -> tuple:
        return _colormaps.all_names()


def _voxel_status(res: Any) -> str:
    """One number when all sides of the voxel are equal, else three (mm)."""
    if res is None:
        return "-"
    sides = [f"{float(v):.3g}" for v in tuple(res)[:3]]
    if len(set(sides)) == 1:
        return f"{sides[0]} mm"
    return " x ".join(sides) + " mm"


def _paint_grid(layer: Layer) -> Grid:
    return Grid(tuple(layer.shape[:3]), layer.affine, layer.space)


def _same_paint_grid(label: Grid, image: Grid) -> bool:
    """Compare corner voxel centers in label voxels, including accumulated drift across the volume."""
    if label.space != image.space or label.shape != image.shape:
        return False
    if np.array_equal(label.affine, image.affine):
        return True
    delta = (grid_matrix(image, label) - np.eye(4)) @ _corners(label.shape, edge=0)
    return bool(np.max(np.linalg.norm(delta[:3], axis=0)) <= 0.01 + 1e-12)


class _PaintPlane(NamedTuple):
    matrix: np.ndarray  # (row, column, slice) of the view or tile -> label indices
    index: int
    axis: int
    shape: tuple[int, int]

    @property
    def tilted(self) -> bool:
        return bool(np.any(np.abs(self.matrix[self.axis, :2]) > 1e-12))


class _PlaneEditor(LabelEditor):
    """Use the displayed plane for regions that span several slices of the label."""

    painted = False

    def end_stroke(self) -> bool:
        """The first voxel edit fixes the grid, even after erasing, undoing or saving."""
        changed = super().end_stroke()
        if changed:
            self.painted = True
        return changed

    def _region_voxels(self, plane: _PaintPlane, lo: np.ndarray, hi: np.ndarray, scale: np.ndarray) -> np.ndarray:
        """Flat label indices, with -1 outside the layer or threshold. Map in strips to bound temporary storage."""
        flat = np.full(hi - lo + 1, -1, dtype=np.intp)
        cols = np.arange(lo[1], hi[1] + 1) / scale[1]
        step = max(1, (1 << 16) // len(cols))
        for start in range(0, len(flat), step):
            strip = flat[start:start + step]
            rows = (np.arange(len(strip)) + start + lo[0]) / scale[0]
            pixels = np.stack(np.broadcast_arrays(rows[:, None], cols, plane.index), axis=-1)
            xyz = np.floor(map_indices(plane.matrix, pixels) + 0.5).astype(np.intp)
            valid = np.all((xyz >= 0) & (xyz < self.data.shape), axis=-1)
            key = tuple(xyz[valid].T)
            indices = np.ravel_multi_index(key, self.data.shape)
            ok = self._in_range(key)
            if ok is not None:
                indices[~ok] = -1
            strip[valid] = indices
        return flat

    def fill_tilted(self, plane: _PaintPlane, *, seed: Optional[tuple[float, float]] = None,
                    points: Optional[Sequence[tuple[float, float]]] = None) -> int:
        matrix = plane.matrix
        # Keep every rendered pixel center. Where pixels skip over finer label voxels,
        # sample between centers too, at most half a voxel apart along each direction.
        lengths = np.linalg.norm(matrix[:3, :2], axis=0)
        scale = np.ones(2, dtype=int)
        if np.any(lengths > 1 + SNAP_TOL):
            scale = np.maximum(1, np.ceil(2 * lengths - SNAP_TOL).astype(int))

        # Bound the work by the projected label and, for a lasso, its outline.
        bounds = (np.linalg.inv(matrix) @ _corners(self.data.shape))[:2].T * scale
        lo = np.maximum(0, np.floor(bounds.min(axis=0)).astype(int))
        hi = np.minimum((np.array(plane.shape) - 1) * scale, np.ceil(bounds.max(axis=0)).astype(int))
        if points is not None:
            vertices = np.asarray(points, dtype=float) * scale
            lo = np.maximum(lo, np.floor(vertices.min(axis=0)).astype(int))
            hi = np.minimum(hi, np.ceil(vertices.max(axis=0)).astype(int))
        if np.any(hi < lo):
            return 0

        value = self._value()
        flat = self._region_voxels(plane, lo, hi, scale)
        allowed = flat >= 0
        if seed is not None:
            r, c = np.rint(np.asarray(seed) * scale).astype(int) - lo
            if not (0 <= r < flat.shape[0] and 0 <= c < flat.shape[1] and allowed[r, c]):
                return 0
            original = self.data.flat[flat[r, c]]
            if original == value:
                return 0
            # Invalid pixels block the flood even when the seed is background.
            allowed[allowed] = self.data.flat[flat[allowed]] == original

        # Reuse the editor's four-connected flood and inclusive polygon rasterizer.
        # The temporary mask is always painted, including when erasing the real label.
        region = np.zeros((1, *flat.shape), dtype=np.uint8)
        raster = LabelEditor(region, max_undo_bytes=0)
        raster.set_threshold(1, 1, allowed[None])
        raster.begin_stroke()  # discard this mask without building an undo history for its pixels
        if points is not None:
            raster.fill_polygon(0, 0, vertices - lo)
        else:
            raster.fill(0, 0, r, c)

        # Repeated pixels of a coarse voxel count once, including in the undo budget.
        indices = np.unique(flat[region[0] != 0])
        old = self.data.flat[indices]
        changed = old != value
        indices = indices[changed]
        if indices.size:
            self.begin_stroke()
            self._active.append((indices, old[changed]))
            self.data.flat[indices] = value
            self.end_stroke()
        return int(indices.size)


def _label_ids(vol: np.ndarray) -> list[int]:
    """The label values of ``vol`` without 0, sorted, as ``np.unique`` gives them. It runs after every dab:
    a ``uint8`` or ``uint16`` label is read in pieces, not sorted."""
    arr = np.asarray(vol)
    if arr.dtype.kind != "u" or arr.dtype.itemsize > 2:
        return [int(v) for v in np.unique(arr) if int(v) != 0]
    flat = arr.ravel(order="K")
    seen = np.zeros(1 << (8 * arr.dtype.itemsize), dtype=bool)
    for start in range(0, flat.size, 1 << 16):
        part = flat[start:start + (1 << 16)]
        top = part.max()
        if top:  # most pieces of a label hold nothing, or one value
            seen[top] = True
            other = (part != 0) & (part != top)
            if other.any():
                if arr.dtype.itemsize == 1:  # counting 256 values is faster than picking out mixed ones
                    seen |= np.bincount(part, minlength=256) > 0
                else:
                    seen[part[other]] = True
    seen[0] = False
    return [int(v) for v in np.flatnonzero(seen)]


def _takes_keep(ask: Any) -> bool:
    try:
        parameters = inspect.signature(ask).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "keep" or p.kind == p.VAR_KEYWORD for p in parameters)


class ViewerController(
    UnderlayMixin, StylePanelMixin, NiftiModeMixin, View3DMixin, MovieMixin, BackgroundMixin, LookMixin, PvSessionMixin,
    MosaicTilesMixin, MosaicCenterMixin, PositionMixin, RegistrationMixin, WaitingMixin, KeepingMixin,
    RegistriesMixin, FitLabelMixin,
):
    # class-level defaults so code paths work on instances built without __init__
    _derived_name: Optional[str] = None
    _derived_tr: Optional[float] = None
    _derived_snap: Optional[dict] = None
    _derived_seq: int = 0
    _draw_on: str = "base"
    _paint_row: Optional[str] = None  # drawing choice without an editable target
    _paint_selection_cleared: bool = False  # distinguish deselection from losing the target during drawing
    _paint_previous: Optional[str] = None  # label to resume while its row is not selected
    _paint_scan: Optional[tuple] = None
    _highlighting_scan: bool = False
    # (job id, (scan, reco, slice pack)) of the last volume asked for; no job id: wanted, but not sent
    _viewer_asked: tuple = (None, None)
    _viewer_answered: Optional[str] = None  # the job id the held volume came with
    _viewer_volume_at: Optional[tuple] = None  # (scan, reco, slice pack) of the held volume; None: not known
    # frame (or frame-group indices) a held single volume shows; None: not known, or the whole series is held
    _viewer_volume_pick: Optional[tuple] = None
    _asked_pick: tuple = (None, None)  # (job id, pick) of the last volume request
    _mosaic_capture: Optional[dict] = None  # set while a movie frame of a slice view is made
    _external_name: Optional[str] = None
    # preview first / Full load (see ``_in_preview``)
    _preview: bool = False
    _full: Optional[dict] = None
    _full_job_id: Optional[str] = None
    _full_percent: float = 0.0
    _full_indeterminate: bool = False
    _load_notice: str = ""
    _full_after_open: Optional[tuple] = None
    _fg: Optional[dict] = None

    _pose_hand: Optional[tuple] = None  # (type, pose) chosen by hand: holds for every scan of the study
    # orientation (type, pose, flips) the layers are still in, while the shown scan was turned since
    _layer_turn_from: Optional[tuple] = None
    # no reco of the study was selected yet: its type and pose are set then, and nothing turns
    _subject_fresh: bool = True
    # the last turn came from the selection of a scan or reco: a file on a scan is then placed anew
    _turn_by_selection: bool = False

    def __init__(self, *, dataset: Optional[DatasetController] = None) -> None:
        self.state = AppState()
        self.dataset = dataset or DatasetController()
        self._view: Optional[ViewerView] = None
        self._main_calls: queue.SimpleQueue = queue.SimpleQueue()
        self._main_closed = False
        self._main_lock = threading.Lock()
        colormap_store.load_saved_maps()  # before any look, window or API call names one
        cfg = load_viewer_config()
        self.state.settings.worker_popup = bool(cfg.get("worker", {}).get("popup", True))
        view_cfg = cfg.get("view", {}) if isinstance(cfg, dict) else {}
        self.state.viewer.flatten_frame_groups = bool(
            view_cfg.get("flatten_frame_groups", False) if isinstance(view_cfg, dict) else False
        )
        self._worker = WorkerManager(
            on_convert_result=self._on_convert_result,
            on_volume_result=self._on_volume_result,
            on_timecourse_result=self._on_timecourse_result,
            on_registry_result=self._on_registry_result,
            on_registry_progress=self._on_registry_progress,
            on_full_load_progress=self._on_full_load_progress,
            on_full_load_result=self._on_full_load_result,
        )
        # Preview first, Full load (office#386 V3): ``_preview`` says the shown scan holds frame 0 only;
        # ``_full`` is the read-only memmap of a fully loaded scan, valid for the key it was made for.
        self._preview = False
        self._full: Optional[dict] = None
        self._full_job_id: Optional[str] = None
        self._full_percent = 0.0
        self._load_notice = ""
        self._full_after_open: Optional[tuple] = None  # (scan, reco) whose context-menu Full load waits for the open
        self._popups: dict[str, TaskPopup] = {}
        # job_id -> (dataset path, scan, reco, output paths) of conversions queued or running.
        self._convert_pending: dict[str, tuple] = {}
        self._apply_memory_config(cfg)
        # (path, scan, reco) the user chose to load / not to load although over the limit.
        self._memory_confirmed: set[tuple] = set()
        self._memory_declined: set[tuple] = set()
        self._registry_jobs: dict[str, tuple] = {}  # job id -> (action, registry)
        self._viewer_volume: Optional[object] = None
        self._viewer_raw_volume: Optional[object] = None
        self._viewer_raw_affine: Optional[object] = None
        self._viewer_shape: Optional[tuple[int, ...]] = None
        self._image_status_args: Optional[dict] = None
        # display window per (frame, extra indices) of the volume it was
        # computed from; reset when the volume object changes.
        self._viewer_windows: dict[tuple, tuple[float, float]] = {}
        self._viewer_windows_source: Optional[Callable[[], object]] = None
        self._viewer_spans: dict[tuple, tuple] = {}  # brightness range per frame, of the same volume
        # window/level state: the frame shown, its auto window and data range, the window in use,
        # and what (scan, reco, derived, external) the user window belongs to.
        self._window_frame: Optional[np.ndarray] = None
        self._window_auto: Optional[tuple[float, float]] = None
        self._window_span: Optional[tuple[float, float]] = None
        self._window_used: Optional[tuple[float, float]] = None
        self._window_ident: Optional[tuple] = None
        # Layer list: index 0 is the shown scan on the display grid D;
        # other layers are drawn over it, resampled per shown slice. Arrays given in this
        # process (source "array") are held here; the Python handle adds them.
        self._layers = LayerStack()
        # Rebuilding a layer keeps its generation. Only dropping its data frees the id for reuse.
        self._layer_generations: dict[str, int] = {}
        self._layer_data: dict[str, np.ndarray] = {}
        self._layer_windows: dict[tuple, tuple[float, float]] = {}
        self._layer_label_colors: dict[str, dict[int, tuple[int, int, int]]] = {}
        self._layer_custom_colors: dict[str, dict[int, tuple[int, int, int]]] = {}  # chosen by the user
        # Label painting: one LabelEditor per editable label layer, unsaved layers, the
        # layer the paint tool acts on, and the stroke in progress.
        self._layer_editors: dict[str, _PlaneEditor] = {}
        # Index table of a label layer: names, indices added without voxels, the active index.
        self._layer_label_names: dict[str, dict[int, str]] = {}
        self._layer_extra_indices: dict[str, set[int]] = {}
        self._layer_active_index: dict[str, int] = {}
        self._layer_dirty: set[str] = set()
        self._layer_carried: set[str] = set()  # layers moved into another space: their grid may differ
        self._space_wait: Optional[tuple] = None  # (raw affine, its space) until the new space is loaded
        # unsaved layers with no transform into the shown space, kept hidden: id -> (own space, was visible)
        self._layer_held: dict[str, tuple[str, bool]] = {}
        self._selected_layer_id: Optional[str] = None
        self._paint_stroke: Optional[dict] = None
        self._paint_last: Optional[str] = None  # the label layer painted last (the Segment tool box keeps it)
        self._paint_auto: set[str] = set()  # layers a paint tool made itself (removed when left still empty)
        self._label_images: dict[str, str] = {}  # preferred image among those on each label's grid
        self._viewer_res: tuple[float, float, float] = (1.0, 1.0, 1.0)
        self._viewer_fov: Optional[tuple[float, float, float]] = None
        self._viewer_job_id: Optional[str] = None
        self._asked_jobs: set[str] = set()  # picture requests of the present study not answered yet
        self._stale_jobs: set[str] = set()  # asked before the study changed or was reloaded: never used
        self._viewer_hook_enabled = False
        self._viewer_hook_name: Optional[str] = None
        self._viewer_hook_args: Optional[dict] = None
        self._viewer_hook_locked: bool = False
        self._hook_args_by_name: dict[str, dict] = {}
        self._timecourse_window = None
        self._timecourse_plot = None
        # the worker answers one voxel's timecourse from the data it holds;
        # main keeps only the last answer (no full-volume file, no full copy).
        self._timecourse_job_id: Optional[str] = None
        self._timecourse_pending: Optional[tuple] = None
        self._timecourse_series: Optional[tuple] = None  # (request key, values)
        self._timecourse_frames: int = 0
        # Temporary ROIs: any number, never saved, ids R1, R2, ...; each keeps its own answer
        # (the per-frame mean), pending request and plot window. One of them is the active ROI.
        self._rois: "OrderedDict[str, dict]" = OrderedDict()
        self._roi_waiting: "OrderedDict[str, dict]" = OrderedDict()  # ROIs of grids not shown (waiting.py)
        self._active_roi_id: Optional[str] = None
        self._roi_replace: Optional[str] = None  # a drag redraws this ROI instead of adding one
        self._roi_same_mask: Optional[np.ndarray] = None  # the mask that redraw keeps (the API's update)
        self._three_slices: Optional[bool] = None  # the "±1 slice" checkbox; None until read from viewer.ui.roi
        self._roi_autoload = False  # True while a ROI drawn by hand is registered: it may start the Full load
        self._roi_jobs: dict[str, str] = {}  # worker job id -> ROI id
        # Segment-tool label plot: the Labels tab of the Timecourse panel, for the active label layer.
        self._label_win = None
        self._label_after_id = None
        self._label_full_requested = False
        self._labels_key: Optional[tuple] = None  # state used for the current plot and CSV
        self._labels_last_id: Optional[str] = None
        self._label_series: dict[int, dict] = {}
        self._viewer_space_listeners: list[Callable[[str], None]] = []
        self._frame_cache: "OrderedDict[int, dict]" = OrderedDict()
        self._frame_cache_limit = 8
        self._frame_cache_bytes_limit = 64 * 1024 * 1024  # recent frames besides the shown one
        self._pending_frame_requests: dict[str, int] = {}
        self._frame_request_after_id: Optional[str] = None
        self._viewer_slicepacks = 1
        self._viewer_frames = 1
        # A scan with more than one frame group (5 or more dimensions): {shape, names, order} of the groups as
        # brkraw resolves them (the worker's answer), else None. ``_viewer_frames`` and the extra-index controls
        # follow it and ``state.viewer.flatten_frame_groups`` (``_fg_frames``, ``_fg_extra_dims``).
        self._fg: Optional[dict] = None
        # A truncated 2dseq (read with allow_partial): frames acquired (N) while _viewer_frames is the
        # count the scan should have (M); None = no frame is missing.
        self._frames_available: Optional[int] = None
        self._convert_layout_source = "Config"
        self._convert_layout_auto = True
        self._convert_layout_template = ""
        self._convert_output_dir: Path = Path.cwd()
        self._convert_sidecar_enabled: bool = False
        self._convert_sidecar_format: str = "json"
        self._context_map_path: Optional[str] = None
        self._convert_layout_cache_key: Optional[tuple] = None
        self._convert_use_viewer_orientation: bool = True
        self._external_name: Optional[str] = None  # set while an extension's image is shown (external mode)
        self._external_tr: Optional[float] = None
        self._derived_name: Optional[str] = None  # a derived image shown instead of the scan image
        self._derived_tr: Optional[float] = None
        self._derived_snap: Optional[dict] = None  # the scan view to come back to
        self._derived_seq = 0
        # job id -> None (pending), ("ok", data, affine), ("err", message) or "abandoned" (timed out)
        self._series_jobs: dict = {}

    def attach_view(self, view: ViewerView) -> None:
        self._view = view
        self._convert_flatten_pushed = None  # the new window gets the toggle's state at its first draw
        self._fg_pushed = None
        logger.debug("Attach view")
        self._sync_view()
        self._update_subject_summary()
        self._view.set_viewer_subject_enabled(self.state.viewer.space == "subject_ras")
        self._sync_convert_orientation_from_viewer()
        self._schedule_worker_poll()

    def _schedule_worker_poll(self) -> None:
        if self._view is None:
            return
        self._worker.check_results()
        self._drain_main_calls()
        self._keep_poll()
        self._view.schedule_poll(self._schedule_worker_poll, 200)

    def call_on_main(self, fn: Callable[[], Any], timeout: float = 5.0) -> Any:
        """Run ``fn()`` on the Tk main thread and return its result (provisional API).

        Rules: ``fn`` must be callable and ``timeout`` a real number > 0 (seconds), else
        ValueError. On the main thread ``fn`` runs at once and its exceptions propagate. From
        another thread the call is queued and run by the main-thread poll (no Tk call is made
        from the calling thread); fn's own exception is re-raised to the caller. A closed viewer
        or a missing window raises RuntimeError; no answer within ``timeout`` raises TimeoutError
        and the call is cancelled (never run later). Closing the viewer releases waiters at once.
        A call that has started on the main thread is waited for; only a call not yet started is
        cancelled on timeout.
        """
        if not callable(fn):
            raise ValueError(f"fn: got {fn!r}, expected a callable")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not timeout > 0:
            raise ValueError(f"timeout: got {timeout!r}, expected a number > 0 (seconds)")
        if threading.current_thread() is threading.main_thread():
            return fn()
        record = SimpleNamespace(fn=fn, event=threading.Event(), result=None, error=None, cancelled=False, started=False)
        with self._main_lock:
            if self._main_closed:
                raise RuntimeError("app: got a closed viewer, expected a running viewer")
            if self._view is None:
                raise RuntimeError("app: got no window, expected a viewer window (attach_view first)")
            self._main_calls.put(record)
        if not record.event.wait(timeout):
            with self._main_lock:
                if not record.started and not record.event.is_set():
                    record.cancelled = True
                    raise TimeoutError(
                        f"timeout: got no answer after {timeout:g} s, expected the main thread to run fn within the timeout"
                    )
            record.event.wait()
        if record.error is not None:
            raise record.error
        return record.result

    def _drain_main_calls(self) -> None:
        while True:
            try:
                record = self._main_calls.get_nowait()
            except queue.Empty:
                return
            with self._main_lock:
                if record.cancelled:
                    continue
                record.started = True
            try:
                record.result = record.fn()
            except Exception as exc:
                record.error = exc
            record.event.set()

    def _release_main_calls(self) -> None:
        while True:
            try:
                record = self._main_calls.get_nowait()
            except queue.Empty:
                return
            record.error = RuntimeError("app: got the viewer closing, expected a running viewer")
            record.event.set()

    def get_worker_log_queue(self):
        return self._worker.log_queue

    @property
    def log_hub(self):
        """The LogHub behind the Log window (extension lines and worker records)."""
        hub = getattr(self, "_log_hub", None)
        if hub is None:
            from brkraw_viewer.app.services.log_hub import LogHub

            hub = self._log_hub = LogHub()
        return hub

    def get_log_hub(self):
        return self.log_hub

    def open_log_window(self) -> None:
        """Open the Log window, or lift it when open (no-op without a main window)."""
        opener = getattr(self._view, "open_worker_log", None)
        if callable(opener):
            opener()

    def _on_convert_result(self, result: ConvertResult) -> None:
        if result.job_id:
            self._convert_pending.pop(result.job_id, None)
        else:
            # The worker loop failed without knowing which job; do not keep Convert blocked.
            self._convert_pending.clear()
        popup = self._popups.pop(result.job_id, None)
        if popup is not None and hasattr(popup, "finish"):
            try:
                popup.finish(success=result.error is None)
            except Exception:
                pass
        if popup is None and self._view is not None:
            message = (
                f"Convert completed: {len(result.saved_paths)} file(s)"
                if result.error is None
                else f"Convert failed: {result.error}"
            )
            try:
                self._view.notify_task_result("Convert", message, result.error is None)
            except Exception:
                pass
        if result.error:
            if self._view is not None:
                self._view.set_status(f"Convert failed: {result.error}")
        else:
            if self._view is not None:
                self._view.set_status(f"Convert completed: {len(result.saved_paths)} file(s)")

    def _send_reload(self, path: object) -> None:
        """Tell the worker to drop its caches for this dataset path."""
        if not path:
            return
        try:
            self._worker.submit(ReloadDatasetRequest(path=str(path)))
        except Exception:
            logger.debug("Could not send ReloadDatasetRequest", exc_info=True)

    def _send_release(self, names: list) -> None:
        """Tell the worker main is done with these shared blocks (needed on Windows)."""
        if not getattr(_shm, "_IS_WINDOWS", False):
            return
        names = tuple(n for n in names if n)
        if not names:
            return
        try:
            self._worker.submit(ReleaseSharedRequest(names=names))
        except Exception:
            logger.debug("Could not send ReleaseSharedRequest", exc_info=True)

    def _on_series_result(self, result: LoadVolumeResult) -> None:
        """Answer of a ``get_series`` request: kept apart from the shown volume (never displayed)."""
        abandoned = self._series_jobs.get(result.job_id) == "abandoned"
        if result.error or result.needs_confirm or result.shm_name is None:
            if abandoned:
                self._series_jobs.pop(result.job_id, None)
            if result.shm_name:
                release_shared_array(result.shm_name)
            if not abandoned:
                if result.needs_confirm:
                    msg = "the series is over the memory limit; load it in the viewer first and confirm the memory question"
                else:
                    msg = result.error or "empty result"
                self._series_jobs[result.job_id] = ("err", f"series: load failed: {msg}")
            return
        try:
            from ..workers.shm import map_shared_array

            data = map_shared_array(result.shm_name, result.shape, result.dtype)
        except Exception as exc:
            release_shared_array(result.shm_name)
            self._send_release([result.shm_name])
            self._series_jobs[result.job_id] = ("err", f"series: load failed: {exc}")
            return
        self._send_release([result.shm_name])
        if abandoned:
            self._series_jobs.pop(result.job_id, None)
            return
        fg = None
        if getattr(result, "fg_shape", None):
            fg = {"shape": tuple(result.fg_shape), "order": result.fg_order or "F"}
        self._series_jobs[result.job_id] = ("ok", data, result.affine, fg)

    def _series_view(self, data: Any, affine: Any) -> tuple:
        """Reorient a raw series to the display grid: ``(array (x, y, z, t), affine)``."""
        raw = np.asarray(data)
        aff = None
        if affine is not None:
            try:
                aff = np.asarray(affine, dtype=float)
            except Exception:
                aff = None
        if aff is None:
            out, out_aff = raw, np.eye(4)
        else:
            try:
                out, _ = reorient_to_ras(raw, aff)
            except Exception:
                out = raw
            try:
                out_aff = np.asarray(ras_display_affine(aff, raw.shape[:3]), dtype=float)
            except Exception:
                out_aff = aff
        if out.dtype.kind != "f":
            out = out.astype(np.float32)
        elif not out.flags.writeable:
            out = np.array(out, copy=True)
        if out.ndim == 3:
            out = out[..., np.newaxis]
        return out, np.array(out_aff, dtype=float, copy=True)

    def get_series(self, *, timeout: Optional[float] = None) -> tuple:
        """Whole series of the shown scan on the display grid; see ``viewer_api.get_series``."""
        if self._external_name is not None and self._derived_name is not None:
            snap = self._derived_snap or {}
            vol = snap.get("volume")
            raw_aff = snap.get("affine")
            if vol is None or raw_aff is None:
                raise ValueError("series: got no external image, expected an open external image")
            raw_shape = np.shape(snap.get("raw"))[:3] if snap.get("raw") is not None else np.shape(vol)[:3]
            try:
                aff = ras_display_affine(np.asarray(raw_aff, dtype=float), raw_shape)
            except Exception:
                aff = np.asarray(raw_aff, dtype=float)
            out = np.array(vol, copy=True)
            if out.ndim == 3:
                out = out[..., np.newaxis]
            return out, np.array(aff, copy=True)
        if self._external_name is not None:
            vol = self._viewer_volume
            grid = self._display_grid()
            if vol is None or grid is None:
                raise ValueError("series: got no external image, expected an open external image")
            out = np.array(vol, copy=True)
            if out.ndim == 3:
                out = out[..., np.newaxis]
            return out, np.array(grid.affine, copy=True)
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if self.state.dataset.path is None or sid is None or rid is None:
            raise ValueError("series: got no shown scan, expected a shown scan (open a dataset and select a scan first)")
        # A derived image has its own grid and sliders. Both read paths serve the scan behind it.
        snap = self._derived_snap or {}
        pack_index = snap["indices"][4] if snap else self.state.viewer.slicepack_index
        full_view = self._full_scaled_series(snap)
        if full_view is not None:
            # fully loaded: the series is the read-only memmap on the display grid with per-frame slope/offset
            # applied lazily (``ScaledSeries``: no float copy; only what the caller indexes is read and scaled).
            raw_aff = snap.get("affine", self._viewer_raw_affine)
            if raw_aff is None:
                return full_view, np.eye(4)
            try:
                shown = self._full["cached"].normalized(pack=self._full_pack(pack_index))  # type: ignore[index]
                aff = np.asarray(ras_display_affine(np.asarray(raw_aff, dtype=float), shown.shape[:3]), dtype=float)
            except Exception:
                aff = np.asarray(raw_aff, dtype=float)
            return full_view, np.array(aff, dtype=float, copy=True)
        st = self.state.viewer
        subject = st.space == "subject_ras"
        hooked = bool(self._viewer_hook_enabled and self._viewer_hook_name)
        self._viewer_job_seq = int(getattr(self, "_viewer_job_seq", 0)) + 1
        job_id = f"viewer-series-{dt.datetime.now().timestamp()}-{self._viewer_job_seq}"
        self._series_jobs[job_id] = None
        req = LoadVolumeRequest(
            job_id=job_id,
            path=str(self.state.dataset.path),
            scan_id=int(sid),
            reco_id=int(rid),
            frame_start=None,
            frame_count=None,
            hook_name=self._viewer_hook_name if hooked else None,
            hook_args=self._viewer_hook_args if hooked else None,
            slicepack_index=pack_index,
            space=st.space,
            subject_type=st.subject_type if subject else None,
            subject_pose=st.subject_pose if subject else None,
            flip_x=st.flip_x,
            flip_y=st.flip_y,
            flip_z=st.flip_z,
            **self._memory_request_fields(hooked),
        )
        if self._view is not None:
            self._view.set_status("Loading series...")
        end = None if timeout is None else time.monotonic() + float(timeout)
        try:
            self._worker.submit(req)
            while self._series_jobs.get(job_id) is None:
                if end is not None and time.monotonic() >= end:
                    raise TimeoutError(f"Series not ready after {float(timeout):g} s.")
                self._pump_events()
                time.sleep(0.005)
        except BaseException:
            if self._series_jobs.get(job_id) is None:
                self._series_jobs[job_id] = "abandoned"
            raise
        answer = self._series_jobs.pop(job_id)
        if answer[0] == "err":
            if self._view is not None:
                self._view.set_status(answer[1])
            raise ValueError(answer[1])
        out, aff = self._series_view(answer[1], answer[2])
        if out.ndim > 4:
            out = self._series_4d(out, answer[3] if len(answer) > 3 else None, snap)
        if self._view is not None:
            self._view.set_status("Series loaded.")
        return out, aff

    def _volume_tr_info(self, scan: Any, sid: int, rid: int) -> tuple[Optional[float], Optional[str], bool]:
        """core.volume_tr of the reco: (s or None, source, suppress listed TR), cached per (scan, reco)."""
        key = (int(sid), int(rid))
        cache = self.__dict__.setdefault("_volume_tr_cache", {})
        if key not in cache:
            cache[key] = volume_tr(scan, int(rid))
        return cache[key]

    def _volume_tr(self, scan: Any, sid: int, rid: int) -> Optional[float]:
        """Volume TR in s (NPro x TR for SORDINO/ZTE, else VisuAcqScanTime / cycles), or None."""
        return self._volume_tr_info(scan, sid, rid)[0]

    def _repetition_time_info(self) -> tuple[Optional[float], Optional[str]]:
        if self._derived_name is not None:
            return self._derived_tr, ("derived" if self._derived_tr is not None else None)
        if self._external_name is not None:
            return self._external_tr, ("external" if self._external_tr is not None else None)
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return None, None
        try:
            scan = self.dataset.get_scan(int(sid))
        except Exception:
            return None, None
        vol, source, suppress_listed = self._volume_tr_info(scan, int(sid), int(rid))
        if vol is not None or suppress_listed:
            return vol, source
        try:
            params = scan.avail[int(rid)].file_visu_pars
            val = params.get("VisuAcqRepetitionTime")
            arr = np.asarray(val, dtype=float).ravel()
            tr = float(arr[0]) / 1000.0
        except Exception:
            return None, None
        if math.isfinite(tr) and tr > 0:
            return tr, "VisuAcqRepetitionTime"
        return None, None

    def repetition_time(self) -> Optional[float]:
        """Volume TR in seconds, or None: external or derived ``tr``; NPro x PVM_RepetitionTime (SORDINO, ZTE);
        VisuAcqScanTime / cycles; else VisuAcqRepetitionTime (never for SORDINO, ZTE or segmented EPI)."""
        return self._repetition_time_info()[0]

    def repetition_time_source(self) -> Optional[str]:
        """Where repetition_time() comes from: "external", "derived", "NPro x PVM_RepetitionTime",
        "NPro x RepetitionTime" (old scans), "scan time / cycles", "VisuAcqRepetitionTime" or None."""
        return self._repetition_time_info()[1]

    def _abandon_study_jobs(self) -> None:
        """The study goes or is read again: what is still on the way for it is not taken."""
        stale = self.__dict__.setdefault("_stale_jobs", set())
        asked = self.__dict__.setdefault("_asked_jobs", set())
        stale |= asked
        asked.clear()
        self._viewer_asked = (None, None)  # the same numbers can be another image from now on
        for job_id, answer in list(self.__dict__.get("_series_jobs", {}).items()):
            if answer != "abandoned":  # a get_series still waiting: it gets an error, not the old series
                stale.add(job_id)
                self._series_jobs[job_id] = ("err", "series: the dataset changed while loading, ask again")

    def _drop_stale_result(self, result: LoadVolumeResult) -> bool:
        """True for an answer to the study before; its shared memory is freed."""
        self.__dict__.get("_asked_jobs", set()).discard(result.job_id)
        stale = self.__dict__.get("_stale_jobs", set())
        if result.job_id not in stale:
            return False
        stale.discard(result.job_id)
        if result.shm_name is not None:
            release_shared_array(result.shm_name)
            self._send_release([result.shm_name])
        return True

    def _scan_has_no_image(self, error: str) -> bool:
        """Distinguish missing image data from a failed read of an existing image."""
        ds = self.state.dataset
        if ds.selected_scan_id is None:
            return False
        # A reader may fail on missing metadata before it even asks for 2dseq.
        # Inspect only directory entries, and only after a failed load.
        if ds.path is not None and ds.selected_reco_id is not None:
            root = Path(ds.path)
            scan = str(ds.selected_scan_id)
            image = f"{scan}/pdata/{ds.selected_reco_id}/2dseq"
            try:
                if root.is_file():
                    # A zip can contain the study at its root or inside a named directory.
                    with zipfile.ZipFile(root) as archive:
                        found_scan = False
                        for name in archive.namelist():
                            member = "/" + name
                            if member.endswith("/" + image):
                                return False
                            if f"/{scan}/" in member:
                                found_scan = True
                        if found_scan and not self._viewer_hook_enabled:
                            return True
                elif (root / scan).is_dir():
                    try:
                        (root / image).stat()
                        return False
                    except FileNotFoundError:
                        if not self._viewer_hook_enabled:  # a hook can reconstruct from raw data
                            return True
            except (OSError, zipfile.BadZipFile):
                return False  # keep the original read error
        reason = error.strip().lower()
        return reason == "no data returned" or (
            "2dseq" in reason and any(s in reason for s in ("no such file", "not found", "missing", "no 2dseq"))
        )

    def _on_volume_result(self, result: LoadVolumeResult) -> None:
        if self._drop_stale_result(result):
            return
        if str(result.job_id).startswith("underlay-"):
            self._on_underlay_result(result)
            return
        if str(result.job_id).startswith("scanlayer-"):
            self._on_scan_layer_result(result)
            return
        if str(result.job_id).startswith("keeplayer-"):  # the scan of a kept layer (keeping.py)
            self._keep_scan_result(result)
            return
        if result.job_id in self._series_jobs:
            self._on_series_result(result)
            return
        logger.debug(
            "Volume result: job=%s error=%s shape=%s slicepacks=%s frames=%s",
            result.job_id,
            result.error,
            result.shape,
            result.slicepacks,
            result.frames,
        )
        popup = self._popups.pop(result.job_id, None)
        if popup is not None and hasattr(popup, "finish"):
            try:
                popup.finish(success=result.error is None)
            except Exception:
                pass
        if self._viewer_job_id and result.job_id != self._viewer_job_id:
            # A late failure or memory prompt belongs to the previous selection too.
            if result.shm_name is not None:
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            return
        if result.error:
            if self._scan_has_no_image(result.error):
                if self._viewer_volume_at is not None and self._viewer_volume_at != self._selected_at():
                    self._clear_viewer_volume()  # a previous reco may still be shown
                self._set_scan_status(f"Scan {self.state.dataset.selected_scan_id} has no image.")
            else:
                self._set_scan_status(f"Load failed: {result.error}")
            return
        if result.needs_confirm:
            self._on_large_load_notice(result)
            return
        if self._derived_name is not None:
            # A derived image is shown: the scan result is not wanted (it is asked for again on close).
            if result.shm_name is not None:
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            return
        if result.needs_full:
            # A hook without frame_range has no preview: its whole reconstruction runs as a cancellable
            # Full load (progress, Cancel) and the first frame is shown when it ends.
            self._preview = True
            self._viewer_frames = max(int(result.frames or 1), 1)
            self._load_notice = HOOK_NO_PREVIEW_TEXT if result.hook_no_preview else ""
            self._push_load_state()
            self.start_full_load()
            return
        if result.shm_name is None:
            self._set_scan_status("Load failed: empty result")
            return
        try:
            from ..workers.shm import map_shared_array

            # use the shared block itself (no second copy in main); its name
            # is removed at once and the memory is freed with the last array using it.
            data = map_shared_array(result.shm_name, result.shape, result.dtype)
        except Exception as exc:
            release_shared_array(result.shm_name)
            self._send_release([result.shm_name])
            self._set_scan_status(f"Load failed: {exc}")
            return
        self._send_release([result.shm_name])
        self._viewer_raw_volume = data
        asked_job, pick = self._asked_pick
        self._viewer_volume_pick = pick if asked_job == result.job_id else None
        job, at = self._viewer_asked
        self._viewer_volume_at = None
        if at is not None and job == result.job_id:  # a pack the reco does not have: the first one came
            pack = at[2] if at[2] < max(int(result.slicepacks or 1), 1) else 0
            self._viewer_volume_at = (at[0], at[1], pack)
            self._viewer_answered = job
        self._viewer_raw_affine = result.affine
        self._space_wait = None
        data = self._reorient_viewer_volume()
        prev_shape = self._viewer_shape
        prev_frame = self.state.viewer.frame_index
        prev_frames = self._viewer_frames
        prev_slicepacks = self._viewer_slicepacks
        self._viewer_slicepacks = max(int(result.slicepacks or 1), 1)
        self._viewer_frames = max(int(result.frames or 1), 1)
        self._take_fg(result)
        if self._fg is not None and self._viewer_volume_pick == (0,):
            self._viewer_volume_pick = (0,) * len(self._fg_sizes())  # the groups were not known when asked
        avail = result.frames_available
        self._frames_available = int(avail) if avail is not None and int(avail) < self._viewer_frames else None
        if not str(result.job_id).startswith("viewer-full-"):
            self._take_load_state(result)
        if self._viewer_frames <= 1 and self._fg is None:
            cycle_frames = self._resolve_cycle_frames()
            if (
                cycle_frames > self._viewer_frames
                and not (
                    cycle_frames == self._viewer_slicepacks
                    and (getattr(data, "ndim", 0) < 4 or getattr(data, "shape", (0, 0, 0, 0))[3] <= 1)
                )
            ):
                logger.debug("Override frames from cycle metadata: %s -> %s", self._viewer_frames, cycle_frames)
                self._viewer_frames = cycle_frames
        if self.state.viewer.slicepack_index >= self._viewer_slicepacks:
            self.state.viewer.slicepack_index = 0
        prev_empty = self._viewer_volume is None

        data = cast(np.ndarray, data)
        self._viewer_volume = data
        self._viewer_shape = data.shape if hasattr(data, "shape") else None
        # A 3-frame hook result seen one frame at a time or as 3 channels is the same grid: do not
        # move the crosshair when RGB is turned on or off.
        same_grid = bool(
            self._viewer_hook_enabled
            and self._viewer_frames == 3
            and prev_frames == 3
            and prev_shape is not None
            and len(prev_shape) == 4
            and len(data.shape) == 4
            and tuple(prev_shape[:3]) == tuple(data.shape[:3])
        )
        full_load = bool(
            str(result.job_id).startswith("viewer-full-")
            and prev_shape is not None
            and tuple(prev_shape[:3]) == tuple(data.shape[:3])
        )  # the full volume of the shown grid: keep the crosshair
        if prev_empty or (prev_shape != data.shape and not same_grid and not full_load):
            self._reset_viewer_indices_from_shape(center=True)
        else:
            self._update_viewer_indices_from_shape()
        logger.debug(
            "Viewer index update: prev_shape=%s new_shape=%s prev_frames=%s new_frames=%s prev_slicepacks=%s new_slicepacks=%s frame=%s->%s",
            prev_shape,
            data.shape,
            prev_frames,
            self._viewer_frames,
            prev_slicepacks,
            self._viewer_slicepacks,
            prev_frame,
            self.state.viewer.frame_index,
        )
        frame_key = self._pending_frame_requests.pop(result.job_id, None)
        if self._fg is not None:
            frame_key = None  # a volume is named by its frame-group indices, not by one number: no frame cache
        if frame_key is not None and self._is_lost_frame(frame_key):
            frame_key = None  # the worker answered with the last acquired frame: not the frame asked for
        if frame_key is not None and self._viewer_hook_enabled:
            # a start past the hook result's last frame was answered with the last frame
            frame_key = min(frame_key, max(self._viewer_frames - 1, 0))
        if frame_key is not None:
            self._frame_cache[frame_key] = {
                "volume": self._viewer_volume,
                "raw": self._viewer_raw_volume,
                "affine": self._viewer_raw_affine,
                "shape": self._viewer_shape,
                "frames": self._viewer_frames,
                "frames_available": self._frames_available,
                "slicepacks": self._viewer_slicepacks,
                "res": self._viewer_res,
            }
            # besides the shown frame, main keeps recent frames only while they
            # are small (speeds up many small frames), never more than 64 MB of them.
            while len(self._frame_cache) > 1 and (
                len(self._frame_cache) > self._frame_cache_limit
                or self._frame_cache_nbytes() - self._frame_entry_nbytes(next(reversed(self._frame_cache.values())))
                > self._frame_cache_bytes_limit
            ):
                self._frame_cache.popitem(last=False)
        else:
            self._frame_cache.clear()
        self._center_note = None
        back_frame = self._restore_position()
        self._render_viewer_views()
        self._flush_nifti_pending(fresh=True)  # NIfTI layers waiting for the scan to be reloaded in subject_ras
        if result.job_id == self._viewer_job_id:
            self._finish_turn()
        if self._view is not None:
            self._view.set_viewer_controls_enabled(True)
            laid, self._laid_said = self._laid_said, ""
            problem = self._tile_problem or self._ul_problem
            notes = [text for text in (self._incomplete_text(), self._center_note, laid, problem) if text]
            self._view.set_status(" | ".join(notes) or "Volume loaded.")
        if full_load:
            self._label_full_requested = False
            self._refresh_labels_tab()  # the Labels tab was waiting for the full volume
        if prev_empty or (prev_shape != data.shape and not same_grid):
            self._emit_viewer_event("viewer_ready", scan_id=self.state.dataset.selected_scan_id,
                                    reco_id=self.state.dataset.selected_reco_id, shape=tuple(data.shape))
        if back_frame is not None and back_frame != self.state.viewer.frame_index:
            self.on_viewer_frame_change(back_frame, immediate=True)
        self._keep_say()  # after the messages of the first image
        self._keep_sources_step()  # the kept layers are read once the first image is there

    def _incomplete_text(self) -> Optional[str]:
        """``Scan incomplete: N of M frames`` for a truncated 2dseq, else None."""
        if self._frames_available is None:
            return None
        return f"Scan incomplete: {self._frames_available} of {self._viewer_frames} frames"

    def _is_lost_frame(self, frame: Optional[int] = None) -> bool:
        """True when ``frame`` (default: the shown one) is past the frames the truncated scan has."""
        if self._frames_available is None:
            return False
        idx = self.state.viewer.frame_index if frame is None else frame
        return int(idx) >= int(self._frames_available)

    def _show_lost_frame(self) -> None:
        """A frame the scan never acquired: no image, no value (nothing is padded in)."""
        view = self._view
        if view is None:
            return
        idx = int(self.state.viewer.frame_index)
        view.set_viewer_views({})
        view.set_viewer_value_display("frame not acquired", plot_enabled=False)
        view.set_viewer_status(
            f"Frame {idx + 1}/{self._viewer_frames}: frame not acquired | {self._incomplete_text()}"
        )

    @staticmethod
    def _frame_entry_nbytes(entry: dict) -> int:
        raw = entry.get("raw")
        return int(getattr(raw, "nbytes", 0) or 0)

    def _frame_cache_nbytes(self) -> int:
        return sum(self._frame_entry_nbytes(e) for e in self._frame_cache.values())

    def _apply_memory_config(self, cfg: dict) -> None:
        """Read the memory settings of ``viewer.cache``."""
        cache = cfg.get("cache", {}) if isinstance(cfg, dict) else {}
        if not isinstance(cache, dict):
            cache = {}
        installed = _memory.installed_memory()
        self._memory_limit = _memory.resolve_memory_limit(cache.get("memory_limit_mb"), installed)
        self._memory_limit_bytes = self._memory_limit.limit_bytes
        # Item 7: with a hook on, a share of the installed memory for its reconstruction peak.
        # 0 = off; "never ask" (memory_limit_mb 0) turns this question off too.
        self._hook_percent = _memory.resolve_hook_percent(cache.get("hook_memory_percent"))
        self._peak_limit_bytes = (
            int(self._memory_limit.installed_bytes * self._hook_percent / 100.0)
            if self._memory_limit_bytes > 0 and self._hook_percent > 0
            else 0
        )

    @staticmethod
    def _accepts_message(func: Callable) -> bool:
        try:
            params = inspect.signature(func).parameters
        except (TypeError, ValueError):
            return False
        return "message" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())

    def _large_load_message(self, result: LoadVolumeResult) -> str:
        """What the notice says: the sizes, the limit and where the limit comes from."""
        mb = 1024 * 1024
        image = int(result.estimated_bytes or 0)
        held = int(getattr(result, "held_bytes", 0) or 0)
        held_text = f" plus {held / mb:,.0f} MB already held" if held else ""
        reason = getattr(result, "reason", "") or "size"
        lines: list[str] = []
        if reason in ("size", "both"):
            total = (image + held) / mb
            lines += [
                f"With this scan the viewer would hold about {total:,.0f} MB "
                f"(this data {image / mb:,.0f} MB{held_text}), over the {result.limit_bytes / mb:,.0f} MB limit.",
                _memory.describe_limit(self._memory_limit),
                "",
            ]
        if reason in ("peak", "both"):
            peak = int(getattr(result, "peak_bytes", 0) or 0)
            installed = max(self._memory_limit.installed_bytes, 1)
            percent = (peak + held) * 100.0 / installed
            assumed = " (assumed, the installed memory could not be read)" if self._memory_limit.installed_assumed else ""
            lines += [
                f"The converter hook reports a peak of about {peak / mb:,.0f} MB while it reconstructs"
                f"{held_text}: {percent:.0f} % of the {installed / mb:,.0f} MB installed memory{assumed}. "
                f"The viewer asks above {self._hook_percent:g} % ({result.peak_limit_bytes / mb:,.0f} MB; "
                "viewer.cache.hook_memory_percent, 0 = do not ask).",
                f"The peak already includes the result image ({image / mb:,.0f} MB) and the hook's working memory.",
                "",
            ]
        lines += [
            "Loading keeps the data in memory and needs somewhat more while loading.",
            "Continue loading anyway? (No cancels this load.)",
        ]
        return "\n".join(lines)

    def _memory_key(self) -> tuple:
        return (
            str(self.state.dataset.path),
            self.state.dataset.selected_scan_id,
            self.state.dataset.selected_reco_id,
        )

    def _memory_choice_key(self, hooked: Optional[bool] = None) -> tuple:
        """What the user answered "Load it anyway?" for: the reco and the hook with its options.

        The raw 2dseq and a hook's result are different amounts of memory, so a Yes or a No for
        one is not an answer for the other. The worker's ``keep`` list stays the reco
        alone (``_memory_key``).
        """
        hook = ""
        if (self._viewer_hook_enabled if hooked is None else hooked) and self._viewer_hook_name:
            args = json.dumps(self._viewer_hook_args or {}, sort_keys=True, default=repr)
            hook = f"{self._viewer_hook_name}\n{args}"
        return self._memory_key() + (hook,)

    def _ask_again_for_current_request(self) -> None:
        """The user pressed the hook checkbox or Apply: an earlier No for this request no longer holds."""
        self._memory_declined.discard(self._memory_choice_key())

    def _forget_memory_choices(self) -> None:
        self._memory_confirmed.clear()
        self._memory_declined.clear()

    def _on_large_load_notice(self, result: LoadVolumeResult) -> None:
        """The worker did not load: the expected size is over the limit. Ask, then go on or stop."""
        if self._viewer_job_id and result.job_id != self._viewer_job_id:
            return
        # the limit is for the total held by all layers, so ask with that total.
        total_bytes = int(result.estimated_bytes or 0) + int(getattr(result, "held_bytes", 0) or 0)
        estimated_mb = float(total_bytes) / (1024 * 1024)
        limit_mb = float(result.limit_bytes or 0) / (1024 * 1024)
        key = self._memory_choice_key()
        ask = getattr(self._view, "confirm_large_load", None)
        proceed = False
        if callable(ask):
            try:
                if self._accepts_message(ask):
                    proceed = bool(ask(estimated_mb, limit_mb, message=self._large_load_message(result)))
                else:
                    proceed = bool(ask(estimated_mb, limit_mb))
            except Exception:
                proceed = False
        if proceed:
            self._memory_confirmed.add(key)
            self._memory_declined.discard(key)
            self._request_viewer_volume()
            return
        self._memory_declined.add(key)
        if self._view is not None:
            if getattr(result, "reason", "") == "peak":
                peak_mb = float(getattr(result, "peak_bytes", 0) or 0) / (1024 * 1024)
                over = (
                    f"the hook's peak of about {peak_mb:.0f} MB is over the "
                    f"{float(result.peak_limit_bytes or 0) / (1024 * 1024):.0f} MB share"
                )
            else:
                over = f"about {estimated_mb:.0f} MB is over the {limit_mb:.0f} MB limit"
            self._set_scan_status(
                f"Load cancelled: {over} "
                "(turn the hook off and on, press Apply, or select the scan again to be asked again)."
            )

    def _memory_request_fields(self, hooked: Optional[bool] = None) -> dict:
        key = self._memory_key()
        return {
            "memory_limit_bytes": self._memory_limit_bytes,
            "peak_limit_bytes": self._peak_limit_bytes,
            "memory_confirmed": self._memory_choice_key(hooked) in self._memory_confirmed,
            # the viewer shows one scan layer, so the worker keeps only the
            # reco being loaded and frees what it holds for any other.
            "keep": (key,),
            # layers whose data main holds count in the same total
            "other_held_bytes": sum(
                int(lay.nbytes) for lay in (getattr(self, "_layers", None) or []) if lay.source == "array"
            ),
        }

    def _on_timecourse_result(self, result: TimecourseResult) -> None:
        """The worker's answer for one voxel. Older answers are dropped."""
        if result.job_id in self._roi_jobs:
            self._on_roi_result(result)
            return
        if result.job_id != self._timecourse_job_id:
            return
        key = self._timecourse_pending
        self._timecourse_job_id = None
        self._timecourse_pending = None
        logger.debug("Timecourse result: job=%s error=%s frames=%s", result.job_id, result.error, result.frames)
        if result.error or result.values is None:
            self._timecourse_series = None
            if self._timecourse_plot is not None:
                self._timecourse_plot.set_message(f"Timecourse failed: {result.error or 'no data'}")
            if self._view is not None:
                self._view.set_status(f"Timecourse failed: {result.error or 'no data'}")
            return
        self._timecourse_series = (key, list(result.values))
        self._timecourse_frames = int(result.frames_expected or result.frames or len(result.values))
        self._update_timecourse_plot()

    def _resolve_cycle_frames(self) -> int:
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return 1
        scan = self.dataset.get_scan(int(sid))
        if scan is None:
            return 1
        try:
            image_info = getattr(scan, "image_info", {}).get(int(rid))
            if isinstance(image_info, dict) and image_info.get("num_cycles") is not None:
                return max(int(image_info.get("num_cycles") or 1), 1)
        except Exception:
            pass
        try:
            meta_info = brkapi.image_resolver.resolve(scan, int(rid), load_data=False)
            if isinstance(meta_info, dict) and meta_info.get("num_cycles") is not None:
                return max(int(meta_info.get("num_cycles") or 1), 1)
        except Exception:
            pass
        return 1

    def start_convert(self, request: ConvertRequest) -> bool:
        """Queue a conversion unless the same one is already queued or running.

        The same request means the same dataset, scan and reco, or any output file that a queued
        conversion is about to write. A conversion of another scan is not blocked. Returns whether
        the request was queued.
        """
        alive = getattr(self._worker, "is_alive", None)
        if self._convert_pending and callable(alive) and not alive():
            # The worker process is gone, so no result will ever clear these.
            self._convert_pending.clear()
        outputs = frozenset(request.output_paths)
        for pending in self._convert_pending.values():
            same_target = pending[:3] == (request.path, request.scan_id, request.reco_id)
            if same_target or outputs & pending[3]:
                message = (
                    f"Convert of scan {request.scan_id} (reco {request.reco_id}) is already queued or running. "
                    "Wait for it to finish."
                )
                logger.info("Convert refused, already pending: %s", request.job_id)
                if self._view is not None:
                    self._view.set_status(message)
                    notify = getattr(self._view, "notify_warning", None)
                    if callable(notify):
                        try:
                            notify("Convert", message)
                        except Exception:
                            pass
                return False
        self._convert_pending[request.job_id] = (request.path, request.scan_id, request.reco_id, outputs)
        self._worker.submit(request)
        return True

    def _update_params_summary(self) -> None:
        if self._view is None:
            return
        sid = self.state.dataset.selected_scan_id
        if sid is None:
            self._viewer_fov = None
            self._view.set_params_summary({})
            return
        summary = self.dataset.params_summary(sid)
        self._view.set_params_summary(summary)
        self._viewer_fov = _parse_fov(summary.get("FOV (mm)") if isinstance(summary, dict) else None)

    def _update_viewer_indices_from_shape(self) -> None:
        shape = self._viewer_shape
        if not shape or len(shape) < 3:
            return
        x, y, z = shape[:3]
        st = self.state.viewer
        st.x_index = min(max(st.x_index, 0), max(x - 1, 0))
        st.y_index = min(max(st.y_index, 0), max(y - 1, 0))
        st.z_index = min(max(st.z_index, 0), max(z - 1, 0))
        if self._viewer_frames > 1:
            st.frame_index = min(max(st.frame_index, 0), max(self._viewer_frames - 1, 0))
        elif len(shape) >= 4:
            st.frame_index = min(max(st.frame_index, 0), max(shape[3] - 1, 0))
        extra_dims = self._fg_extra_dims() if self._fg is not None else (list(shape[4:]) if len(shape) > 4 else [])
        if not extra_dims:
            st.extra_indices = []
            return
        if len(st.extra_indices) != len(extra_dims):
            st.extra_indices = [0 for _ in extra_dims]
        for idx, size in enumerate(extra_dims):
            st.extra_indices[idx] = min(max(st.extra_indices[idx], 0), max(int(size) - 1, 0))

    def _reset_viewer_indices_from_shape(self, *, center: bool = False) -> None:
        shape = self._viewer_shape
        if not shape or len(shape) < 3:
            return
        x, y, z = shape[:3]
        st = self.state.viewer
        if center:
            st.x_index = max(x // 2, 0)
            st.y_index = max(y // 2, 0)
            st.z_index = max(z // 2, 0)
            if self._viewer_frames > 1:
                st.frame_index = min(max(st.frame_index, 0), max(self._viewer_frames - 1, 0))
            else:
                st.frame_index = 0
        else:
            st.x_index = min(max(st.x_index, 0), max(x - 1, 0))
            st.y_index = min(max(st.y_index, 0), max(y - 1, 0))
            st.z_index = min(max(st.z_index, 0), max(z - 1, 0))
        if self._viewer_frames > 1:
            st.frame_index = min(max(st.frame_index, 0), max(self._viewer_frames - 1, 0))
        elif len(shape) >= 4:
            st.frame_index = min(max(st.frame_index, 0), max(int(shape[3]) - 1, 0))
        extra_dims = self._fg_extra_dims() if self._fg is not None else (list(shape[4:]) if len(shape) > 4 else [])
        if extra_dims:
            st.extra_indices = [0 for _ in extra_dims]
        else:
            st.extra_indices = []

    def _frame_window(self, vol: object, frame3d: np.ndarray, key: tuple) -> tuple[float, float]:
        """The display window of one 3D frame, computed once from the whole frame.

        Cached per ``key`` (frame index, extra indices) for as long as ``vol`` is the
        displayed volume, so every slice and every plane of the frame shares it.
        """
        source = self._viewer_windows_source() if self._viewer_windows_source is not None else None
        if source is not vol:
            self._viewer_windows = {}
            self._viewer_spans = {}
            try:
                self._viewer_windows_source = ref(vol)
            except TypeError:
                self._viewer_windows_source = None
        window = self._viewer_windows.get(key)
        if window is None:
            window = default_window(frame3d)
            if self._viewer_windows_source is not None:
                self._viewer_windows[key] = window
        ident = (
            self.state.dataset.selected_scan_id,
            self.state.dataset.selected_reco_id,
            getattr(self, "_derived_name", None),
            getattr(self, "_external_name", None),
        )
        if ident != self._window_ident:
            self._window_ident = ident
            if self.state.viewer.window is not None:
                self.state.viewer.window = None  # another image: back to Auto
        self._take_pending_base_window(frame3d)
        self._window_span = self._frame_span(frame3d)
        self._window_frame = frame3d
        self._window_auto = window
        user = self.state.viewer.window
        used = user if user is not None else window
        if used != self._window_used:
            self._window_used = used
            self._push_window_to_view()
        return used

    def _frame_span(self, frame3d: np.ndarray) -> tuple[float, float]:
        """The brightness range of one 3D frame, computed once per volume, frame and window setting.

        The frame is named by the memory it covers, so a new view of the same voxels is the same frame. A
        replaced volume empties the store (``_frame_window``); voxels of the scan changed in place are
        counted by ``_tiles_changed``.
        """
        at = (frame3d.__array_interface__["data"][0], frame3d.shape, frame3d.strides, frame3d.dtype.str)
        base = getattr(getattr(self, "_layers", None), "base", None)
        changed = 0 if base is None else self.__dict__.get("_tile_voxels", {}).get(base.id, 0)
        made_for = (self.state.viewer.window, changed)
        spans = self.__dict__.setdefault("_viewer_spans", {})
        kept = spans.get(at)
        if kept is None or kept[0] != made_for:
            kept = spans[at] = (made_for, data_range(frame3d))
        return kept[1]

    def _push_window_to_view(self) -> None:
        view = self._view
        used = self._window_used
        if view is None or used is None:
            return
        setter = getattr(view, "set_viewer_window", None)
        if callable(setter):
            span = self._window_span or used
            setter(used[0], used[1], span[0], span[1], auto=self.state.viewer.window is None)

    def _reset_window_state(self) -> None:
        self.state.viewer.window = None
        self._window_frame = None
        self._window_auto = None
        self._window_span = None
        self._window_used = None

    def current_window(self) -> Optional[tuple[float, float]]:
        """The (vmin, vmax) the base image is shown with, None before an image is shown."""
        return self._window_used

    def set_viewer_window(self, window: Optional[tuple[float, float]]) -> None:
        """Set the base-image window ``(vmin, vmax)``; None returns to Auto (1st-99th percentile)."""
        self.state.viewer.style.update(window=window)  # the shared style rule (core.layers)
        before = self._window_used
        if self._window_frame is None:
            return  # nothing shown yet; the state applies at the first render
        self._render_viewer_views()
        used = self._window_used
        if used is not None and used != before:
            self._emit_viewer_event("window_changed", vmin=used[0], vmax=used[1])
        self._push_window_to_view()

    def on_viewer_window_change(self, vmin: object, vmax: object) -> None:
        """The min/max entries or sliders changed; an unusable pair is ignored."""
        try:
            lo, hi = float(vmin), float(vmax)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            self._push_window_to_view()
            return
        if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
            self._push_window_to_view()
            return
        self.set_viewer_window((lo, hi))

    def on_viewer_window_preset(self, name: str) -> None:
        """Apply a preset of WINDOW_PRESETS ("Auto (1-99 %)" is Auto mode)."""
        if name not in WINDOW_PRESETS:
            raise ValueError(f"preset: got {name!r}, expected one of {sorted(WINDOW_PRESETS)}")
        if name == "Auto (1-99 %)" or self._window_frame is None:
            self.set_viewer_window(None)
            return
        self.set_viewer_window(preset_window(self._window_frame, name))

    def on_viewer_window_reset(self) -> None:
        self.set_viewer_window(None)

    def on_viewer_window_drag(self, base: tuple[float, float], dx: float, dy: float) -> None:
        """Right-button drag of (dx, dy) pixels from the window ``base`` at the drag start (see drag_window)."""
        if self._window_used is None:
            return
        span = self._window_span or self._window_used
        self.set_viewer_window(drag_window(base, dx, dy, span))

    @property
    def layers_api(self):
        """The stage-4 layer handle bound to this controller (provisional, main thread only)."""
        api = getattr(self, "_layers_api", None)
        if api is None:
            from .layers_api import LayersAPI

            api = self._layers_api = LayersAPI(self)
        return api

    @property
    def viewer_api(self):
        """The public viewer API: layers, rois, view, timecourse, loading, movie, events, overlays (main thread only)."""
        api = getattr(self, "_viewer_api", None)
        if api is None:
            from .viewer_api import ViewerAPI

            api = self._viewer_api = ViewerAPI(self)
        return api

    def _emit_viewer_event(self, name: str, /, **payload) -> None:
        """Deliver an event to viewer_api subscribers (nothing when the API was never used)."""
        api = getattr(self, "_viewer_api", None)
        if api is not None:
            api.events._emit(name, **payload)

    @property
    def overlays_api(self):
        """Plane overlays of extensions (main thread only); also ``viewer_api.overlays``."""
        api = getattr(self, "_overlays_api", None)
        if api is None:
            from .overlays_api import OverlaysAPI

            api = self._overlays_api = OverlaysAPI(self)
        return api

    # ---- layer core --------------------------------------------------------

    def _display_grid(self) -> Optional[Grid]:
        """Display grid D of the shown scan: its shape after reorientation and ``A_D``."""
        vol = self._viewer_volume
        if vol is None:
            return None
        shape = tuple(int(n) for n in np.shape(vol)[:3])
        if len(shape) < 3:
            return None
        affine = np.eye(4)
        if self._viewer_raw_affine is not None:
            raw_shape = np.shape(self._viewer_raw_volume)[:3] if self._viewer_raw_volume is not None else shape
            try:
                raw_affine = np.asarray(self._viewer_raw_affine, dtype=float)
            except Exception:
                raw_affine = np.eye(4)
            try:
                affine = ras_display_affine(raw_affine, raw_shape)
            except Exception:
                affine = raw_affine  # the volume was shown unreoriented in that case too
        # after a change of Space the old volume stays shown, in its space, until the new one arrives
        wait = self._space_wait
        space = wait[1] if wait is not None and wait[0] is self._viewer_raw_affine else self.state.viewer.space
        try:
            return Grid(shape, affine, str(space))
        except ValueError:
            return None

    def _sync_base_layer(self, grid: Grid) -> None:
        """Keep layer 0 equal to the shown scan; layers of another space are carried into its space by the
        known transform (voxels untouched). Without one, a layer with unsaved edits is kept hidden (still listed,
        still unsaved) until its own space returns or the unsaved-labels question removes it; others are dropped."""
        base = self._layers.base
        for lid in self._layer_held:
            if lid in self._layers.ids():
                self._layers.get(lid).visible = False
        vol = np.asarray(self._viewer_volume)
        frames = max(int(vol.shape[3]) if vol.ndim >= 4 else 1, int(self._viewer_frames or 1))
        shape = grid.shape + ((frames,) if frames > 1 else ())
        if (
            base is not None
            and base.space == grid.space
            and tuple(base.shape[:3]) == grid.shape
            and np.allclose(base.affine, grid.affine, rtol=0.0, atol=1e-9)
        ):
            base.frames, base.shape = frames, shape
            base.fixed_frame = min(base.fixed_frame, frames - 1)
            base.dtype, base.nbytes = str(vol.dtype), int(vol.nbytes)
            if self._park is not None and self._park.get("report"):  # kept layers, to a base that stayed
                self._put_back_parked(grid)
            self._paint_scan_changed()
            return
        was, self._layer_turn_from = self._layer_turn_from, None
        if was is not None:  # the volume of the new type, pose or flips is here: the layers go with it
            self._turn_all(was)
        others = [self._layers.get(i) for i in self._layers.ids()[1:]]
        held = self._layer_held
        link = None
        if base is not None and base.space != grid.space:
            stroke, self._paint_stroke = self._paint_stroke, None
            if stroke is not None and self._layer_editors[stroke["layer"]].end_stroke():
                self._mark_layer_dirty(stroke["layer"])
            if any(lay.id not in held for lay in others):
                link = self._space_link(base.space, grid.space)
        for lay in reversed(others):
            self._layers.remove(lay.id, release=False)
        if base is not None:
            self._layers.remove(base.id, release=False)
        self._layers.add(
            Layer(
                id="base",
                name="scan",
                kind="image",
                source="scan",
                space=grid.space,
                shape=shape,
                affine=grid.affine,
                dtype=str(vol.dtype),
                frames=frames,
                nbytes=int(vol.nbytes),
            )
        )
        self._put_back_parked(grid)
        dropped, hidden = [], []
        for lay in others:
            if lay.id in held:
                own, visible = held[lay.id]
                if own == grid.space:
                    del held[lay.id]
                    lay.visible = visible
                lay.space = grid.space
            elif lay.space != grid.space and link is not None:
                self._carry_layer(lay, link, grid.space)
            elif lay.space != grid.space and lay.id in self._layer_dirty:
                # no transform: the affine stays that of its own space; only the stack's label changes
                held[lay.id] = (lay.space, bool(lay.visible))
                lay.space, lay.visible = grid.space, False
                hidden.append(lay.name)
            if lay.space == grid.space:
                self._layers.add(lay, check_source=False)
            else:
                self._drop_layer_data(lay.id)
                dropped.append(lay.name)
        self._paint_scan_changed()
        said = []
        if hidden:
            said.append(f"Hidden, not removed (unsaved edits, another space): {', '.join(hidden)}. "
                        "Set the Space back, or delete the layer to Save or Discard.")
        if dropped:
            said.append(f"Removed layer(s) in another space: {', '.join(dropped)}")
        if said and self._view is not None:
            self._view.set_status(" ".join(said))

    def _settle_space(self) -> bool:
        """Before another scan or reco is selected while the new Space, type, pose or flips are still loading:
        carry the layers now, with the transform of the scan they are on. False when there was nothing to carry."""
        base = self._layers.base
        space = str(self.state.viewer.space)
        was, turned = self._layer_turn_from, False
        if was is not None:
            if self._paint_stroke is not None:
                self.on_viewer_paint_release()
            self._layer_turn_from = None
            self._turn_all(was)
            turned = len(self._layers) > 1
        if base is None or base.space == space or len(self._layers) < 2:
            return turned
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        link = self._space_link(base.space, space)
        if link is None:  # the redraw keeps the unsaved ones
            return turned
        for lid in self._layers.ids()[1:]:
            layer = self._layers.get(lid)
            if lid not in self._layer_held:
                self._carry_layer(layer, link, space)
                continue
            own, visible = self._layer_held[lid]
            if own == space:
                del self._layer_held[lid]
                layer.visible = visible
            layer.space = space
        base.affine = link @ np.asarray(base.affine, dtype=float)
        base.space = space
        return True

    def _space_link(self, old: str, new: str) -> Optional[np.ndarray]:
        """World of Space ``old`` to world of Space ``new`` for the shown scan (4x4), or None when unknown."""
        if old == new or self._external_name is not None:  # an external image does not move with the Space
            return np.eye(4)
        ds = self.state.dataset
        sid, rid = ds.selected_scan_id, ds.selected_reco_id
        if ds.path is None or sid is None or rid is None:
            return None
        now = self._orientation()
        try:
            link = self._scan_affine(new, now) @ np.linalg.inv(self._scan_affine(old, now))
        except Exception:
            logger.debug("No transform from Space %s to %s", old, new, exc_info=True)
            return None
        return link if link.shape == (4, 4) and np.all(np.isfinite(link)) else None

    def _orientation(self) -> tuple:
        """``(type, pose, flip x, flip y, flip z)`` chosen for the shown scan."""
        st = self.state.viewer
        return (st.subject_type, st.subject_pose, bool(st.flip_x), bool(st.flip_y), bool(st.flip_z))

    def _selected_at(self) -> Optional[tuple]:
        """``(scan, reco, slice pack)`` now selected, also while its volume still loads; None without a reco."""
        ds = self.state.dataset
        if ds.selected_scan_id is None or ds.selected_reco_id is None:
            return None
        return int(ds.selected_scan_id), int(ds.selected_reco_id), int(self.state.viewer.slicepack_index or 0)

    def _volume_is_current(self) -> bool:
        """The held volume answers the last request: none is open, failed or was declined after it."""
        job = self._viewer_asked[0]
        return job is not None and self._viewer_answered == job

    def _scan_affine(self, space: str, orient: tuple, at: Optional[tuple] = None, *, hook: bool = True) -> np.ndarray:
        """The raw affine of a scan as the load worker resolves it. ``at``: (scan, reco, slice pack), else the
        shown one. Raises when it is not known."""
        from ..workers.convert_worker import _resolve_affine_for_space

        ds = self.state.dataset
        sid, rid, pack = at or (ds.selected_scan_id, ds.selected_reco_id, self.state.viewer.slicepack_index)
        loader = self.dataset.get_scan(int(sid))
        if loader is None:
            raise ValueError(f"scan_id: got {sid!r}, expected a scan of the study")
        kind, pose, flip_x, flip_y, flip_z = orient
        affine = _resolve_affine_for_space(
            loader, reco_id=int(rid), space=space,
            subject_type=kind if space == "subject_ras" else None,
            subject_pose=pose if space == "subject_ras" else None,
            flip_x=flip_x, flip_y=flip_y, flip_z=flip_z,
            hook_args=dict(self._viewer_hook_args or {}) if hook and self._viewer_hook_enabled else {},
        )
        if isinstance(affine, tuple):
            pack = int(pack or 0)
            affine = affine[pack if 0 <= pack < len(affine) else 0]
        return np.array(affine, dtype=float)

    # ----- a type, pose or flips changed on the shown scan: what lies on the image goes with it -----

    def _turn(self, change: Callable[[], None], selection: bool = False) -> None:
        """Make a change of type, pose or flips. The layers follow when the new volume is there.
        ``selection``: it comes with another scan or reco."""
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        was = self._orientation()
        change()
        now = self._orientation()
        if now == was:
            return
        # a change by hand while a selection is still to be followed does not take that back
        self._turn_by_selection = selection or (self._layer_turn_from is not None and self._turn_by_selection)
        if self._reg is not None:
            self.cancel_registration()  # its "before" transform is of the old orientation
        self._clear_frame_cache()  # its frames are of the old orientation
        behind = self._scan_behind
        if self._external_name is not None:
            if behind is not None and behind["scan"] is not None:  # no picture of the scan: its layers go now
                pack = (self._park or {}).get("view") or {}
                self._turn_waiting(was, (behind["scan"], behind["reco"], pack.get("slicepack", 0)))
            return
        if self.state.dataset.selected_scan_id is None:
            return
        if self._layer_turn_from is None:
            self._layer_turn_from = was
        elif self._layer_turn_from == now:
            self._layer_turn_from = None  # back to what the layers are in

    def _finish_turn(self) -> None:
        """The new volume is there and the base layer's grid did not tell: carry the layers now."""
        if self._layer_turn_from is not None and self._settle_space():
            self._render_viewer_views()

    def _turned(self, layer: Layer, space: str, was: tuple, source: Optional[dict], nifti: bool,
                at: Optional[tuple] = None, on_scan: bool = False,
                own: Optional[tuple] = None) -> Optional[tuple]:
        """``(affine, transform, carried)`` of a layer of ``space`` after the turn from ``was``; None when it
        stays. A layer read from a scan, a label on the scan's grid and a file laid on a scan (``on_scan``) are
        carried; else one with a transform keeps its affine and gets link @ transform; else it stays where its
        affine puts it (a NIfTI file of another grid). ``own``: the note of a file on a scan (``_file_grids``);
        after a selection its place is asked anew from the grid of its header, as at loading: a label file accepted
        on the grid of the shown scan lies at its own affine."""
        now = self._orientation()
        laid = None
        if own is not None and self._turn_by_selection and space == "subject_ras":
            if own[2] and self._on_shown_grid(own[0], own[1], now):
                laid = (own[1], None)
            else:
                laid = self._lay_on_scan(own[0], own[1], now)
        try:
            if laid is not None:
                link = laid[0] @ np.linalg.inv(np.asarray(layer.affine, dtype=float))
            else:
                link = self._scan_affine(space, now, at) @ np.linalg.inv(self._scan_affine(space, was, at))
        except Exception:
            logger.debug("No transform for the new orientation", exc_info=True)
            return None
        if link.shape != (4, 4) or not np.all(np.isfinite(link)) or np.allclose(link, np.eye(4), rtol=0.0, atol=1e-9):
            return None
        source = source or {}
        scan = on_scan or source.get("type") == "scan"
        # "overlay": a label file that was accepted on the scan's grid only
        file = nifti or (source.get("type") == "file" and source.get("kind") != "overlay")
        transform = layer.transform
        if not scan and not (layer.kind == "label" and not file):
            return None if transform is None else (layer.affine, link @ transform, False)
        if transform is not None:
            transform = link @ transform @ np.linalg.inv(link)
        return link @ np.asarray(layer.affine, dtype=float), transform, True

    def _turn_layer(self, layer: Layer, space: str, was: tuple, source: Optional[dict], nifti: bool,
                    carried: set, at: Optional[tuple] = None, on_scan: bool = False,
                    own: Optional[tuple] = None) -> bool:
        moved = self._turned(layer, space, was, source, nifti, at, on_scan, own)
        if moved is None:
            return False
        layer.affine, layer.transform = moved[0], moved[1]
        if moved[2]:
            carried.add(layer.id)
        return True

    def _turn_all(self, was: tuple) -> None:
        """Carry the stack of the shown scan, and what waits for it, from orientation ``was`` to the present."""
        base = self._layers.base
        if base is not None and self._external_name is None:
            sources = self.__dict__.get("_layer_source", {})
            nifti = self.__dict__.get("_nifti_layer_ids", set())
            for lid in self._layers.ids()[1:]:
                layer = self._layers.get(lid)
                own = self._layer_held.get(lid, (layer.space,))[0]
                self._turn_layer(layer, own, was, sources.get(lid), lid in nifti, self._layer_carried,
                                 on_scan=lid in self._on_scan_ids(), own=self._file_grids().get(lid))
            try:
                base.affine = (self._scan_affine(base.space, self._orientation())
                               @ np.linalg.inv(self._scan_affine(base.space, was))) @ np.asarray(base.affine, float)
            except Exception:
                logger.debug("No transform for the new orientation", exc_info=True)
            self._underlay_follow(self._underlay, self._ul_note, again=self._turn_by_selection)
        self._turn_waiting(was)

    def _turn_waiting(self, was: tuple, at: Optional[tuple] = None) -> None:
        """The layers that wait behind a shown file, and the kept ones that are not there yet."""
        park = self._park
        if park is not None:
            dicts, sets = park["state"]["dicts"], park["state"]["sets"]
            sources, nifti = dicts.get("_layer_source") or {}, sets.get("_nifti_layer_ids") or set()
            for layer in park["layers"]:
                self._turn_layer(layer, layer.space, was, sources.get(layer.id), layer.id in nifti,
                                 sets.setdefault("_layer_carried", set()), at,
                                 layer.id in (sets.get("_layer_on_scan") or set()),
                                 (dicts.get("_layer_grid") or {}).get(layer.id))
            under = park.get("underlay") or {}
            self._underlay_follow(under.get("_underlay"), under.get("_ul_note"))
        self._keep_turn_pending(was, at)

    # ----- the pose chosen by hand -----

    def _set_pose_hand(self, value: Optional[tuple]) -> None:
        self._pose_hand = value
        setter = getattr(self._view, "set_viewer_pose_by_hand", None)
        if callable(setter):
            setter(str(value[1] or "").replace("_", " ") if value else "")

    def _recorded_subject(self, sid: Any, rid: Any) -> Optional[tuple]:
        """``(type, pose)`` the reco records (with the defaults for what it lacks); None without parameters."""
        scan = None if sid is None or rid is None else self.dataset.get_scan(sid)
        reco = scan.avail.get(rid) if scan is not None else None
        visu_pars = getattr(reco, "visu_pars", None) if reco else None
        if visu_pars is None:
            return None
        subj_type, subj_pose = brkapi.affine_resolver.get_subject_type_and_position(visu_pars)
        if subj_pose and "_" in subj_pose:
            primary, secondary = subj_pose.split("_", 1)
        else:
            primary, secondary = "Head", "Supine"
        return subj_type or brkapi.DEFAULT_SUBJECT_TYPE, f"{primary}_{secondary}"

    def _show_subject(self) -> None:
        """The widgets and the Convert tab follow the type and pose in use."""
        kind, pose = self.state.viewer.subject_type, self.state.viewer.subject_pose
        setter = getattr(self._view, "set_viewer_subject_values", None)
        if callable(setter) and kind and pose and "_" in pose:
            setter(kind, *pose.split("_", 1))
        if self._convert_use_viewer_orientation:
            self._sync_convert_orientation_from_viewer()

    def _carry_layer(self, layer: Layer, link: np.ndarray, space: str) -> None:
        """Move a layer into ``space``: affine (and transform) only, the voxels stay."""
        if layer.transform is not None:
            layer.transform = link @ layer.transform @ np.linalg.inv(link)
        layer.affine = link @ np.asarray(layer.affine, dtype=float)
        layer.space = space
        self._layer_carried.add(layer.id)

    # ----- unsaved labels: every step that drops a label layer asks here -----

    def _mark_layer_dirty(self, layer_id: str) -> None:
        """Temporary edits still support undo, but never enter the unsaved set that travels with a layer."""
        if not isinstance(self._layers.get(layer_id), TemporaryLayer):
            self._layer_dirty.add(layer_id)

    def _confirm_drop_labels(self, ids: Optional[list] = None, *, waiting: bool = False,
                             leaving: bool = False) -> bool:
        """Call before a step that drops label layers (``ids``; None: any of them). With unsaved edits it asks
        Save..., Discard or Cancel. False: the step must not happen. Discard removes those layers.
        ``waiting``: the step drops the layers that wait behind a shown file too.

        ``leaving``: the study goes with this step; "Keep for next time" is offered when it is true for every
        layer named, and saves them with the study's work instead."""
        if self.__dict__.get("_unsaved_asking"):
            return False
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        lost = [i for i in self._layers.ids() if i in self._layer_dirty and (ids is None or i in ids)]
        parked = self._parked_dirty() if waiting else []
        if not lost and not parked:
            return True
        self._unsaved_asking = True
        try:
            names = [self._layers.get(i).name for i in lost] + [name for _i, name in parked]
            offered = leaving and self._keep_offered(lost, [i for i, _name in parked])
            answer = self._ask_unsaved_labels(names, keep=True) if offered else self._ask_unsaved_labels(names)
            if answer == "keep":
                return offered and self._keep_for_next_time()
            if answer == "save":
                if not all(self._save_unsaved_label(i) for i in lost):
                    return False
                for lid, _name in parked:
                    with self._parked_in_place(lid):
                        if not self._save_unsaved_label(lid):
                            return False
                return True
            if answer != "discard":
                return False
            for lid in lost:
                self._layers.remove(lid)
                self._drop_layer_data(lid)
            self._discard_parked([i for i, _name in parked])
            self._refresh_layer_list()
            return True
        finally:
            self._unsaved_asking = False

    def _dialog_parent(self) -> object:
        top = getattr(self._view, "winfo_toplevel", None)
        return top() if callable(top) else None

    def _ask_unsaved_labels(self, names: list, *, keep: bool = False) -> Optional[str]:
        from brkraw_viewer.ui.windows import unsaved_labels

        ask = unsaved_labels.ask_unsaved_labels
        if keep and _takes_keep(ask):  # a replacement of the question without the answer "keep" is asked as before
            return ask(self._dialog_parent(), names, keep=True)
        return ask(self._dialog_parent(), names)

    def _save_unsaved_label(self, layer_id: str) -> bool:
        """Save... of one layer from the unsaved-labels question; False when canceled or failed."""
        from tkinter import filedialog

        try:
            layer = self._layers.get(layer_id)
            parent = self._dialog_parent()
            path = filedialog.asksaveasfilename(
                title=f"Save label layer {layer.name}", defaultextension=".nii.gz",
                initialfile=f"{layer.name}.nii.gz", filetypes=[("NIfTI", "*.nii.gz")],
                **({"parent": parent} if parent is not None else {}),
            )
            if not path:
                return False
            self._write_label_layer(layer, self._layer_data[layer_id], path)
        except Exception as exc:
            logger.warning("Label layer not saved", exc_info=True)
            if self._view is not None:
                self._view.set_status(f"Label layer not saved: {exc}")
            return False
        return True

    def _write_label_layer(self, layer: Layer, data: np.ndarray, path: Union[str, Path]) -> Path:
        out = save_label_nifti(data, layer.affine, path)
        self._write_label_sidecar(layer.id, out)
        self._layer_dirty.discard(layer.id)
        return out

    def on_confirm_close(self) -> bool:
        """The window is about to close; False keeps it open."""
        return self._confirm_drop_labels(waiting=True, leaving=True)

    def _restore_path_entry(self) -> None:
        """A canceled opening: the path entry shows what is still open."""
        if self._view is not None:
            path = self.state.dataset.path or self._nifti_dir
            self._view.set_dataset_path(Path(path) if path else None)

    def _off_scan_grid(self, layer: Layer, data: np.ndarray) -> bool:
        """Compare the grid where the label is drawn with the scan where it is measured."""
        grid = self._display_grid()
        if grid is None:
            return False
        return (tuple(data.shape[:3]) != grid.shape or layer.space != grid.space
                or not np.allclose(layer.placed_affine, grid.affine, rtol=0.0, atol=1e-6))

    def _add_array_layer(
        self,
        data: np.ndarray,
        affine: np.ndarray,
        *,
        name: str,
        kind: str = "image",
        space: Optional[str] = None,
        layer_id: Optional[str] = None,
        **fields: object,
    ) -> str:
        """Add an array held by this process as a layer over the shown scan.

        Internal for now: the stage-4 Python handle will offer it. The array must be in
        the shown scan's coordinate space (no silent conversion).
        """
        arr = np.asarray(data)
        if arr.ndim < 3:
            raise ValueError(f"a layer needs at least 3 dimensions, got {arr.shape}")
        base = self._layers.base
        if base is None:
            raise ValueError("load a scan before adding layers")
        lid = layer_id or f"layer-{len(self._layers)}"
        while lid in self._layers.ids() or lid in self._layers.reserved:
            lid += "+"
        if kind == "rgb":
            # channel rule: the last axis is color, never frames
            if arr.ndim != 4 or arr.shape[3] not in (3, 4):
                raise ValueError(f"data: got shape {arr.shape}, expected (X, Y, Z, 3) or (X, Y, Z, 4) for kind 'rgb'")
            if arr.dtype == np.uint8:
                pass
            elif arr.dtype.kind == "f":
                lo, hi = float(np.min(arr)), float(np.max(arr))
                if not np.all(np.isfinite(arr)) or lo < 0.0 or hi > 1.0:
                    raise ValueError(f"data: got float values min={lo!r} max={hi!r}, expected finite floats in 0..1 for kind 'rgb'")
                arr = np.floor(arr.astype(np.float64) * 255.0 + 0.5).astype(np.uint8)
            else:
                raise LayerError(f"data: got dtype {arr.dtype}, expected uint8 or float in 0..1 for kind 'rgb'")
            frames = 1
        else:
            frames = int(arr.shape[3]) if arr.ndim >= 4 else 1
        fields = self._look_layer_fields(kind, arr, fields)
        layer = Layer(
            id=lid,
            name=name,
            kind=kind,
            source="array",
            space=space or base.space,
            shape=arr.shape,
            affine=affine,
            dtype=str(arr.dtype),
            frames=frames,
            nbytes=int(arr.nbytes),
            **fields,  # type: ignore[arg-type]
        )
        self._layers.add(layer)
        self._layer_data[lid] = arr
        self._render_viewer_views()
        return lid

    def _remove_layer(self, layer_id: str) -> bool:
        """Remove a layer; a layer with unsaved paint edits asks first. Returns False when kept."""
        if not self._confirm_drop_labels([layer_id]):
            return False
        if layer_id in self._layers.ids():  # Discard has removed it already
            self._layers.remove(layer_id)
            self._drop_layer_data(layer_id)
        self._render_viewer_views()
        return True

    def _drop_layer_data(self, layer_id: str) -> None:
        if self._reg is not None and self._reg["layer"] == layer_id:  # its layer is gone: the mode ends
            self._registration_leave(applied=False, render=False)
        released = self._layers.pop_released(layer_id)
        if released and self._view is not None:
            self._view.set_status(f"Threshold of {', '.join(released)} switched off: its threshold layer was removed.")
        self._nifti_ids().discard(layer_id)
        self._layer_generations[layer_id] = self._layer_generations.get(layer_id, 0) + 1
        self._layer_data.pop(layer_id, None)
        self.__dict__.get("_layer_3d", {}).pop(layer_id, None)
        self.__dict__.get("_cmap_chosen", set()).discard(layer_id)
        if self.__dict__.get("_color_undo_layer") == layer_id:
            self._color_undo_layer = None
        if self.__dict__.get("_labels_last_id") == layer_id:
            self._labels_last_id = None
        self._forget_scan_histogram(layer_id)  # a later layer may reuse the id
        self.__dict__.get("_style_hist_cache", {}).pop(layer_id, None)
        registered = self.__dict__.get("_reg_labels")
        if registered is not None and registered[0][0] == layer_id:
            self.__dict__.pop("_reg_labels", None)
        self.__dict__.get("_style_scope", {}).pop(layer_id, None)
        self.__dict__.get("_layer_partial", set()).discard(layer_id)
        self._layer_editors.pop(layer_id, None)
        for name in ("_layer_keys", "_layer_kept", "_layer_voxels", "_layer_source", "_layer_grid"):
            self.__dict__.get(name, {}).pop(layer_id, None)
        self._3d_forget(layer_id)
        self._layer_dirty.discard(layer_id)
        self._layer_carried.discard(layer_id)
        self._on_scan_ids().discard(layer_id)
        self._layer_held.pop(layer_id, None)
        if self._selected_layer_id == layer_id:
            self._selected_layer_id = None
        if self.__dict__.get("_paint_last") == layer_id:
            self._paint_last = None
        self.__dict__.get("_paint_auto", set()).discard(layer_id)
        self.__dict__.get("_label_images", {}).pop(layer_id, None)
        self.__dict__.get("_label_image_unknown", set()).discard(layer_id)
        if self._paint_row == layer_id:
            self._paint_row = None
        if self._paint_previous == layer_id:
            self._paint_previous = None
        if self._paint_stroke is not None and self._paint_stroke["layer"] == layer_id:
            self._paint_stroke = None
        self._layer_label_colors.pop(layer_id, None)
        self.__dict__.get("_layer_label_present", {}).pop(layer_id, None)
        self._layer_custom_colors.pop(layer_id, None)
        self._layer_label_names.pop(layer_id, None)
        self.__dict__.get("_layer_lut_source", {}).pop(layer_id, None)
        self._layer_extra_indices.pop(layer_id, None)
        self._layer_active_index.pop(layer_id, None)
        for key in [k for k in self._layer_windows if k[0] == layer_id]:
            self._layer_windows.pop(key, None)
        self._refresh_space_lock()

    # ---- label painting glue: the maths is in core/painter.py, the Tk side in ui ----

    def select_layer(self, layer_id: Optional[str]) -> None:
        """Choose the layer the paint tool acts on (None clears)."""
        if layer_id is not None and layer_id not in self._layers.ids():
            raise ValueError(f"layer_id: got {layer_id!r}, expected one of {self._layers.ids()}")
        self._select_for_paint(layer_id, layer_id)

    def _select_for_paint(self, row: Optional[str], target: Optional[str]) -> None:
        if self._highlighting_scan and row == "base":
            return  # the Layers highlight is not an image choice
        if self._is_paint_image(row):
            if self._choose_paint_image(row):
                self._selected_layer_id = target
                self._paint_selection_cleared = False
                self._render_viewer_views()
            return
        previous = self._segment_layer()
        self._selected_layer_id = target
        self._paint_selection_cleared = row is None
        if self._paint_target() is not None:
            self._paint_row = None
            self._paint_previous = None
            choice, _ = self._draw_choices()
            if choice is not None:
                self._draw_on = choice
                self._label_images[target] = choice
        elif row == UNDERLAY_ROW_ID:
            # A checkbox click can highlight the now unchecked row. Keep the paused label.
            self._paint_row = None
            self._paint_previous = previous[0].id if previous else None
        else:
            self._paint_row = row
            self._paint_previous = None
        self._render_viewer_views()

    def _is_paint_image(self, row: Optional[str]) -> bool:
        return row == "base" or (row == UNDERLAY_ROW_ID and self._underlay_usable())

    def _paint_image_selected(self) -> bool:
        return self._is_paint_image(self._paint_row)

    def _choose_paint_image(self, image_id: str) -> bool:
        if image_id == self._paint_row and self._paint_target() is None:
            return False  # Keep the first choice, including a fresh start on another grid.
        # Decide at selection time. Replacing the underlay later must not silently start a new label.
        previous = self._segment_layer() or self._editable_label(self.__dict__.get("_paint_last"))
        self._paint_row = self._draw_on = image_id
        self._paint_previous = None
        grid = self._draw_grids().get(image_id)
        if previous is not None and grid is not None and _same_paint_grid(_paint_grid(previous[0]), grid):
            self._paint_previous = previous[0].id
            self._label_images[self._paint_previous] = image_id
        return True

    # ---- Layers box: the list and its buttons ask these ----

    def _style_target(self, row_id: str) -> str:
        # The unchecked row keeps its own style controls while the base uses the scan's style.
        if row_id == UNDERLAY_ROW_ID and self._underlay_loaded():
            return "underlay"
        return super()._style_target(row_id)

    def viewer_layer_rows(self) -> list[dict]:
        """Rows of the Layers box, top row first (drawn last), with any underlay below the base scan."""
        layers = list(self._layers)
        rows: list[dict] = []
        try:
            values = self._layer_values()
        except Exception:
            logger.debug("Layer values failed", exc_info=True)
            values = {}
        numbers = self.__dict__.get("_label_numbers", {})  # filled by the calculation of ``values``
        tab_id: Optional[str] = None
        if any(lay.kind == "label" for lay in layers[1:]):
            target = self._labels_layer()
            tab_id = None if target is None else target[0].id
        for pos in range(len(layers) - 1, -1, -1):
            lay = layers[pos]
            is_base = pos == 0
            bstyle = self._style_state(lay.id) if is_base else None
            rows.append({
                "id": lay.id,
                "name": self._derived_name if is_base and self._derived_name is not None else lay.name,
                "kind": lay.kind,
                "visible": bool(lay.visible),
                "base": is_base,
                "editable": bool(lay.editable),
                "cmap": bstyle["cmap"] if is_base else lay.cmap,
                "window": bstyle["window"] if is_base else lay.window,
                "can_up": (not is_base) and pos < len(layers) - 1,
                "can_down": (not is_base) and pos > 1,
                "can_delete": not is_base,
                "can_style": lay.kind in ("image", "label") if not is_base else lay.kind != "rgb",
                "can_opacity": lay.kind != "rgb" or not is_base or self._underlay_usable(),
                "alpha": float(bstyle["alpha"] if is_base else lay.alpha),
                "value": values.get(lay.id, ""),
                "moved": lay.transform is not None,
                **self._row_3d(lay.id),
            })
            if lay.kind == "label" and not is_base:  # for the Crosshair card
                number = numbers.get(lay.id) or None
                rows[-1].update(
                    number=number,
                    color=None if number is None else self._index_color(lay.id, number),
                    label_name="" if number is None else self._layer_label_names.get(lay.id, {}).get(number, ""),
                    labels_tab=lay.id == tab_id,
                )
        if self._underlay_loaded():
            state = self.viewer_underlay_state()
            if state["selected"] == "none" and self._ul_choice is not None and self._ul_file is None:
                state["selected"] = f"S{self._ul_choice[0]} R{self._ul_choice[1]}"
            rows.append({
                "id": UNDERLAY_ROW_ID,
                "name": str(state["selected"]),
                "kind": "underlay",
                "visible": bool(self._ul_visible),
                "base": False,
                "editable": False,
                "cmap": self._ul_cmap,
                "window": self._ul_window,
                "can_up": False,
                "can_down": False,
                "can_delete": True,
                "can_style": True,
                "can_opacity": True,
                "alpha": float(self._ul_alpha),
                "value": values.get(UNDERLAY_ROW_ID, ""),
            })
        return rows

    def _layer_values(self) -> dict[str, str]:
        """Value text of every layer (and the underlay) at the crosshair, from each layer's own grid."""
        from brkraw_viewer.core.resample import map_indices

        numbers: dict[str, int] = {}
        self._label_numbers = numbers  # the label under the crosshair, per label layer
        out: dict[str, str] = {}
        if self._ul_active():
            # This is also the exact slice used by underlay_plane while a new scan loads.
            at = tuple(i // n for i, n in zip(self._ul_cursor, self._ul_n))
            value = float(self._underlay["data"][at])
            out[UNDERLAY_ROW_ID] = f"{value:.4g}" if np.isfinite(value) else ""
        grid = self._display_grid()
        vol = self._viewer_volume
        if grid is None or vol is None:
            return out
        st = self.state.viewer
        # The scan indices already come from the fractional underlay position.
        # Mapping the rounded render pixel again can select a different voxel.
        scan_idx = tuple(min(max(int(i), 0), n - 1) for i, n in zip((st.x_index, st.y_index, st.z_index), grid.shape))
        cgrid, cidx = grid, scan_idx
        if self._ul_active():
            cgrid, cidx = self._ul_grid, tuple(int(i) for i in self._ul_cursor)
        base_frame = int(st.frame_index)

        def lookup(vol3: Any, g: Grid) -> Optional[Any]:
            m = grid_matrix(cgrid, g)
            idx = np.floor(map_indices(m, np.asarray(cidx, dtype=float)) + 0.5).astype(int)
            if np.any(idx < 0) or np.any(idx >= np.asarray(vol3.shape[:3])):
                return None
            return vol3[tuple(int(i) for i in idx)]

        def number(v: Any) -> str:
            if v is None:
                return ""
            f = float(v)
            return "" if not np.isfinite(f) else f"{f:.4g}"

        for pos, layer in enumerate(self._layers):
            try:
                if pos == 0:
                    if self._ul_problem == OUTSIDE_SCAN:
                        out[layer.id] = "outside"
                        continue
                    arr = np.asarray(vol)
                    if arr.ndim == 4 and arr.shape[3] == 3 and st.rgb_mode:
                        continue
                    vol3 = self._base_frame_view(arr)
                    v = vol3[scan_idx]
                else:
                    data = self._layer_data.get(layer.id)
                    if data is None or layer.kind == "rgb":
                        continue
                    vol3 = self._first3d(data, self._layers.frame_for(layer.id, base_frame))
                    g = Grid(tuple(vol3.shape[:3]), layer.placed_affine, layer.space)
                    v = lookup(vol3, g)
                if layer.kind == "label":
                    if v is None or not np.isfinite(float(v)):
                        continue
                    num = numbers[layer.id] = int(round(float(v)))
                    name = self._layer_label_names.get(layer.id, {}).get(num, "")
                    out[layer.id] = f"{num} {name}".rstrip()
                else:
                    out[layer.id] = number(v)
            except Exception:
                logger.debug("Layer value of %s failed", layer.id, exc_info=True)
        return out

    def viewer_selected_layer(self) -> Optional[str]:
        """The layer chosen for painting; None when no layer is chosen or it is gone."""
        lid = self._selected_layer_id
        return lid if lid is not None and lid in self._layers.ids() else None

    def on_viewer_layer_select(self, layer_id: Optional[str]) -> None:
        """An image row changes Draw on. Its grid determines whether the label can resume."""
        if layer_id not in (None, UNDERLAY_ROW_ID) and layer_id not in self._layers.ids():
            raise ValueError(f"layer_id: got {layer_id!r}, expected one of {self._layers.ids()}")
        self._select_for_paint(layer_id, layer_id if self._editable_label(layer_id) is not None else None)

    def on_viewer_layer_visible(self, layer_id: str, visible: bool) -> None:
        if layer_id == UNDERLAY_ROW_ID:
            self._ul_visible = bool(visible)
            if not self._ul_visible and self._draw_on == UNDERLAY_ROW_ID:
                self._draw_on = "base"
                if self._paint_row == UNDERLAY_ROW_ID:
                    self._paint_row = None
            self._render_viewer_views()
            return
        if layer_id not in self._layers.ids():
            raise ValueError(f"layer_id: got {layer_id!r}, expected one of {self._layers.ids()}")
        if visible and layer_id in self._layer_held:
            if self._view is not None:
                self._view.set_status(f"'{self._layers.get(layer_id).name}' stays hidden: it belongs to Space "
                                      f"{self._layer_held[layer_id][0]}.")
            self._refresh_layer_list()
            return
        self._layers.update(layer_id, visible=bool(visible))
        self._render_viewer_views()

    def on_viewer_layer_move(self, layer_id: str, direction: str) -> bool:
        """Move a non-base layer one step "up" (drawn later) or "down"; False at the end of the list."""
        if direction not in ("up", "down"):
            raise ValueError(f"direction: got {direction!r}, expected one of ['up', 'down']")
        index = self._layers.index(layer_id)
        target = index + 1 if direction == "up" else index - 1
        if index == 0 or not 1 <= target <= len(self._layers) - 1:
            return False
        self._layers.move(layer_id, target)
        self._render_viewer_views()
        return True

    def on_viewer_layer_delete(self, layer_id: str) -> bool:
        """Remove a non-base layer or the underlay; unsaved paint edits ask first. False when the layer is kept."""
        if layer_id == UNDERLAY_ROW_ID:
            self.clear_underlay()
            return True
        if self._layers.index(layer_id) == 0:
            raise ValueError(f"layer_id: got {layer_id!r}, expected a non-base layer")
        return self._remove_layer(layer_id)

    LAYER_CMAPS = _LayerCmaps()

    def on_viewer_layer_style(self, layer_id: str, cmap: str, window: Optional[tuple[float, float]]) -> None:
        """Set the colormap and display range of a non-base image layer; window None is automatic."""
        index = self._layers.index(layer_id)
        if index == 0 or self._layers.get(layer_id).kind != "image":
            raise ValueError(f"layer_id: got {layer_id!r}, expected a non-base image layer")
        if cmap not in self.LAYER_CMAPS:
            raise ValueError(f"cmap: got {cmap!r}, expected one of {list(self.LAYER_CMAPS)}")
        self.set_display_style(layer_id, cmap=cmap, window=window)

    def on_viewer_layer_alpha(self, layer_id: str, alpha: float) -> None:
        """Set the opacity (0.0..1.0) of a non-base layer of any kind."""
        if self._layers.index(layer_id) == 0:
            raise ValueError(f"layer_id: got {layer_id!r}, expected a non-base layer")
        self.set_display_style(layer_id, alpha=alpha)

    def on_viewer_cmap_chosen(self, row_id: str) -> None:
        """Keep an explicit map on its own row when the background changes."""
        target = self._style_target(row_id)
        if target in ("base", "underlay"):
            self.__dict__.setdefault("_cmap_chosen", set()).add(target)

    def set_display_style(self, target: str, **fields: Any) -> None:
        """The one path of every style change (cmap, window, alpha, interpolation).

        ``target`` is ``"base"`` (the shown scan), ``"underlay"`` (the image below it) or
        an image/label/rgb layer id; an image layer also takes the threshold fields and ``border_color``
        (``THRESHOLD_FIELDS``). Every field is checked by the shared ``check_*`` rules (core.layers)
        before any changes; ValueError (LayerError for a layer) names the field.
        """
        allowed = STYLE_FIELDS
        if target not in ("base", "underlay"):
            allowed = STYLE_FIELDS + THRESHOLD_FIELDS + ("border_color",)
        unknown = [k for k in fields if k not in allowed]
        if unknown:
            raise ValueError(f"style: got {sorted(unknown)}, expected fields within {sorted(allowed)}")
        if target == "base":
            DisplayStyle().update(**fields)  # every field is checked before any applies
            rest = {k: v for k, v in fields.items() if k != "window"}
            if rest:
                self.state.viewer.style.update(**rest)
            if "window" in fields:
                self.set_viewer_window(fields["window"])  # renders
            elif rest:
                self._render_viewer_views()
            return
        if target == "underlay":
            self._ul_style.update(**fields)
            self._render_viewer_views()
            return
        if self._layers.index(target) == 0:
            raise ValueError(f"target: got {target!r}, expected 'base', 'underlay' or a non-base layer id")
        if fields:
            self._layers.update(target, **fields)
            self._render_viewer_views()

    def _paint_target(self) -> Optional[tuple[Layer, np.ndarray]]:
        """The selected layer and its array when it is an editable 3-D integer label layer."""
        return self._editable_label(self._selected_layer_id)

    def _segment_layer(self) -> Optional[tuple[Layer, np.ndarray]]:
        """Refreshes only follow the current selection or an already chosen label to resume."""
        return self._paint_target() or self._editable_label(self._paint_previous)

    def _editable_label(self, lid: Optional[str]) -> Optional[tuple[Layer, np.ndarray]]:
        if lid is None or lid not in self._layers.ids() or lid in self._layer_held:
            return None
        layer = self._layers.get(lid)
        data = self._layer_data.get(lid)
        if layer.kind != "label" or not layer.editable or data is None:
            return None
        if data.ndim != 3 or data.dtype.kind not in "iu":
            return None
        return layer, data

    def _paint_editor(self, layer_id: str, data: np.ndarray) -> _PlaneEditor:
        editor = self._layer_editors.get(layer_id)
        if editor is None or editor.data is not data:
            editor = _PlaneEditor(data)
            self._layer_editors[layer_id] = editor
        return editor

    def viewer_ui_prefs(self) -> dict:
        """Saved size of the Viewer side panel (``viewer.ui.viewer_panel``: ``width``, ``layers_height``)."""
        try:
            ui = load_viewer_config().get("ui", {})
            prefs = ui.get("viewer_panel", {}) if isinstance(ui, dict) else {}
        except Exception:
            return {}
        return dict(prefs) if isinstance(prefs, dict) else {}

    def on_viewer_ui_prefs_change(self, prefs: dict) -> None:
        """Keep the side panel size in the viewer settings; ``None`` values mean the default."""
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            ui["viewer_panel"] = {k: v for k, v in dict(prefs).items() if v is not None}
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:  # a settings file that cannot be written must not break the GUI
            logger.warning("Could not save the viewer panel size: %s", exc)

    def direction_labels_enabled(self) -> bool:
        """The Orientation checkbox Direction labels (saved as ``labels`` in ``viewer.ui.viewport``; on by default)."""
        value = getattr(self, "_direction_labels_on", None)
        if value is None:
            value = self.viewport_layout_pref().get("labels", True)
            value = True if not isinstance(value, bool) else value
            self._direction_labels_on = value
        return bool(value)

    def on_viewer_direction_labels_change(self, enabled: bool) -> None:
        """Show or hide the direction labels at once and keep the choice in the viewer settings."""
        self._direction_labels_on = bool(enabled)
        self.on_viewport_layout_change({"labels": bool(enabled)})
        sync = getattr(self._view, "set_viewer_direction_labels", None)
        if callable(sync):
            try:
                sync(bool(enabled))
            except Exception:
                logger.debug("Direction labels checkbox update failed", exc_info=True)
        if self._view is not None:
            self._render_viewer_views()

    def _direction_labels_for(self, ulc: Optional[dict]) -> Optional[dict]:
        """Labels of the planes DRAWN: from the affine of the display grid (or the underlay's render grid)."""
        if not self.direction_labels_enabled():
            return None
        try:
            if ulc is not None:
                grid = ulc["grid"]
            elif self._viewer_raw_affine is None:
                return None
            else:
                grid = self._display_grid()
            if grid is None:
                return None
            return plane_direction_labels(grid.affine, grid.space)
        except Exception:
            return None

    def viewport_layout_pref(self) -> dict:
        """Saved viewport layout (``viewer.ui.viewport``: ``layout``, ``single``)."""
        try:
            ui = load_viewer_config().get("ui", {})
            pref = ui.get("viewport", {}) if isinstance(ui, dict) else {}
        except Exception:
            return {}
        return dict(pref) if isinstance(pref, dict) else {}

    def on_viewport_layout_change(self, pref: dict) -> None:
        """Keep the viewport layout choice in the viewer settings."""
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            old = ui.get("viewport")
            merged = dict(old) if isinstance(old, dict) else {}  # layout and labels are saved apart: keep the other
            merged.update(dict(pref))
            ui["viewport"] = {k: v for k, v in merged.items() if v is not None}
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:
            logger.warning("Could not save the viewport layout: %s", exc)
        if "layout" in pref:
            self._emit_viewer_event("layout_changed", layout=pref.get("layout"), single_view=pref.get("single"))

    def _right_panel(self):
        """The Viewer tab's right panel when a real window is attached, else None."""
        getter = getattr(self._view, "viewer_right_panel", None)
        panel = getter() if callable(getter) else None
        return panel if callable(getattr(panel, "viewport_layout", None)) else None

    def viewport_layout_state(self) -> dict:
        """``{"layout", "single_view"}`` as shown (the saved choice while no window is attached)."""
        from brkraw_viewer.ui.tabs.viewer.viewport_layout import normalize_layout, normalize_single

        panel = self._right_panel()
        if panel is not None:
            lay = panel.viewport_layout()
            return {"layout": lay.layout, "single_view": lay.single}
        pref = self.viewport_layout_pref()
        return {"layout": normalize_layout(pref.get("layout")), "single_view": normalize_single(pref.get("single"))}

    def set_viewport_layout(self, layout: Optional[str] = None, single_view: Optional[str] = None) -> None:
        """Switch the viewport layout and/or the single view like the layout icons and the view picker."""
        if self._reg is not None:
            raise ValueError("layout: got a change in registration mode, expected Apply or Cancel first")
        panel = self._right_panel()
        if panel is None:
            cur = self.viewport_layout_state()
            self.on_viewport_layout_change({"layout": layout or cur["layout"], "single": single_view or cur["single_view"]})
            return
        lay = panel.viewport_layout()
        if layout is not None:
            lay.set_layout(layout)
        if single_view is not None:
            lay.set_single(single_view)

    def fit_view(self) -> None:
        """Zoom 1x: the image fits the width or height of its pane (the zoom control follows)."""
        self.on_viewer_zoom_change(1.0)

    def export_movie(self, path, **kw) -> int:
        """Save movie without the dialog (see ``viewer_api.movie.export``)."""
        panel = self._right_panel()
        if panel is None or not callable(getattr(panel, "export_movie", None)):
            raise ValueError("movie: got no Viewer tab window, expected a running viewer window")
        if self._viewer_volume is None:
            raise ValueError("image: got no loaded scan, expected a loaded scan (open a dataset and select a scan first)")
        return panel.export_movie(path, pump=self._pump_events, **kw)

    def output_preview(self, entries: list) -> str:
        """File name the Config > Output layout entries give for the selected scan ("" without a scan)."""
        ds = self.state.dataset
        sid, rid = ds.selected_scan_id, ds.selected_reco_id
        if sid is None:
            return ""
        try:
            return self.dataset.render_layout(
                int(sid), int(rid if rid is not None else 1),
                layout_entries=list(entries) or None, layout_template=None, context_map=None)
        except Exception as exc:
            logger.debug("Output preview failed: %s", exc)
            return ""

    def paint_prefs(self) -> dict:
        """Saved brush options (``viewer.ui.paint``: ``shape``, ``size``, ``three_d``, ``threshold``, ``low``, ``high``)."""
        try:
            ui = load_viewer_config().get("ui", {})
            prefs = ui.get("paint", {}) if isinstance(ui, dict) else {}
        except Exception:
            return {}
        return dict(prefs) if isinstance(prefs, dict) else {}

    def on_paint_prefs_change(self, prefs: dict) -> None:
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            ui["paint"] = {k: v for k, v in dict(prefs).items() if v is not None}
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:
            logger.warning("Could not save the brush settings: %s", exc)

    def scan_list_prefs(self) -> dict:
        """Saved scan tree settings (``viewer.ui.scan_list``: ``columns``, ``widths``, ``sidebar_width``)."""
        try:
            ui = load_viewer_config().get("ui", {})
            prefs = ui.get("scan_list", {}) if isinstance(ui, dict) else {}
        except Exception:
            return {}
        return dict(prefs) if isinstance(prefs, dict) else {}

    def on_scan_list_prefs_change(self, prefs: dict) -> None:
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            old = ui.get("scan_list") if isinstance(ui.get("scan_list"), dict) else {}
            merged = dict(old)
            merged.update({k: v for k, v in dict(prefs).items() if v is not None})
            ui["scan_list"] = merged
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:
            logger.warning("Could not save the scan list settings: %s", exc)

    def viewer_crosshair_style(self) -> dict:
        """The crosshair look from the viewer settings (``viewer.ui.crosshair``), completed with defaults."""
        from brkraw_viewer.core.crosshair import normalize_crosshair_style
        try:
            ui = load_viewer_config().get("ui", {})
            raw = ui.get("crosshair") if isinstance(ui, dict) else None
        except Exception:
            raw = None
        return normalize_crosshair_style(raw)

    def on_viewer_crosshair_style_change(self, style: dict) -> None:
        """Keep the crosshair look in the viewer settings and redraw."""
        from brkraw_viewer.core.crosshair import normalize_crosshair_style
        norm = normalize_crosshair_style(style)
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            ui["crosshair"] = {**norm, "color": list(norm["color"])}
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:
            logger.warning("Could not save the crosshair style: %s", exc)
        if self._view is not None and hasattr(self._view, "set_viewer_crosshair_style"):
            self._view.set_viewer_crosshair_style(self.drawn_crosshair_style())

    def _draw_label(self) -> Optional[Layer]:
        """A read-only label row also limits Draw on, but never becomes a paint target."""
        lid = self._selected_layer_id or self._paint_row
        if lid is None or lid in self._layer_held or lid not in self._layers.ids():
            return None
        layer = self._layers.get(lid)
        return layer if layer.kind == "label" else None

    def _empty_auto_label(self, label: Layer) -> bool:
        """Only a tool's unpainted placeholder can be replaced by Draw on."""
        lid = label.id
        if (lid not in self.__dict__.get("_paint_auto", ()) or self._paint_stroke is not None
                or label.transform is not None):
            return False
        editor = self._layer_editors.get(lid)
        if editor is not None and editor.painted:
            return False
        # Reuse the renderer's list of nonzero indices instead of scanning the volume on every refresh.
        cached = self.__dict__.get("_layer_label_present", {}).get(lid)
        if cached is not None and cached[0] is self._layer_label_colors.get(lid):
            return not cached[1]
        return not self._layer_data[lid].any()

    def _draw_grids(self) -> dict[str, Grid]:
        """Native grids for drawing. Image layers remain available as threshold sources only."""
        base = self._layers.base
        if base is None:
            return {}
        shown = _paint_grid(base)
        grids = {"base": shown}
        if self._underlay_usable():
            grids[UNDERLAY_ROW_ID] = self._under_grid(shown)
        return grids

    def _matching_images(self, label: Layer, grids: dict[str, Grid]) -> list[str]:
        own = _paint_grid(label)
        return [key for key, grid in grids.items() if _same_paint_grid(own, grid)]

    def _match_restored_labels(self) -> None:
        """Work saved without the image of a label: the first image of its grid is taken."""
        unknown = self.__dict__.get("_label_image_unknown")
        if not unknown:
            return
        grids = self._draw_grids()
        for lid in [i for i in self._layers.ids() if i in unknown and i not in self._layer_held]:
            matches = self._matching_images(self._layers.get(lid), grids)
            if matches:
                self._label_images.setdefault(lid, matches[0])
                unknown.discard(lid)

    def _paint_scan_key(self) -> tuple:
        dataset = self.state.dataset
        return str(dataset.path), dataset.selected_scan_id, dataset.selected_reco_id

    def _paint_scan_changed(self) -> None:
        """Once the new scan is shown, keep the label on either matching image, else start on the scan."""
        scan = self._paint_scan_key()
        previous, self._paint_scan = self._paint_scan, scan
        if previous is None or previous == scan:
            return
        target = self._segment_layer()
        if target is None:
            return
        matches = self._matching_images(target[0], self._draw_grids())
        if matches:
            if self._draw_on not in matches:
                self._draw_on = matches[0]
            if self._paint_image_selected():
                self._paint_row = self._draw_on
                self._paint_previous = target[0].id
        else:
            self._selected_layer_id = self._paint_previous = None
            self._paint_row = self._draw_on = "base"

    def _missing_paint_grid(self, label: Layer) -> str:
        # Extension labels that came with their own independent grid can still be painted there.
        if label.id not in self.__dict__.get("_label_images", {}):
            return ""
        if self._matching_images(label, self._draw_grids()):
            return ""
        size = _voxel_status(np.linalg.norm(label.affine[:3, :3], axis=0))
        return f"Painting is off. This label needs a matching image grid ({size})."

    def _draw_choices(self) -> tuple[Optional[str], dict]:
        """Current image id and available (title, native grid) pairs."""
        grids = self._draw_grids()
        if not grids:
            return None, {}
        images = {"base": (f"Scan: {self._image_title()}", grids["base"])}
        if UNDERLAY_ROW_ID in grids:
            images[UNDERLAY_ROW_ID] = (f"Underlay: {self._underlay_title()}", grids[UNDERLAY_ROW_ID])
        label = self._draw_label()
        if label is None:
            # Crosshair and the image rows leave the choices open. Follow a returning
            # matching image even if removing the underlay reset the default to the scan.
            choice = self._draw_on if self._draw_on in images else "base"
            target = self._segment_layer()
            if target is not None and target[0].id in self._label_images:
                matches = self._matching_images(target[0], grids)
                if matches and choice not in matches:
                    choice = matches[0]
            return choice, images
        matches = self._matching_images(label, grids)
        options = images if self._empty_auto_label(label) else {key: images[key] for key in matches}
        if not matches:
            title = "Needs matching image" if label.id in self._label_images else "own grid"
            return None, {None: (title, _paint_grid(label)), **options}
        preferred = self.__dict__.get("_label_images", {}).get(label.id, self._draw_on)
        return (preferred if preferred in matches else matches[0]), options

    def on_viewer_paint_draw_on(self, image_id: str) -> None:
        """Choose an image, replacing only an empty tool-created label on a different grid."""
        _, images = self._draw_choices()
        if image_id is None and None in images:
            return  # the user picked the current label's grid again
        if image_id is None or image_id not in images:
            raise ValueError(f"Draw on: {image_id!r} is not an available image")
        label = self._draw_label()
        grid = images[image_id][1]
        if label is not None and not _same_paint_grid(_paint_grid(label), grid):
            # Check the array itself before replacing it, even if the display cache still says empty.
            lid = label.id
            old = self._layer_data[lid]
            if old.any():
                raise ValueError(f"Draw on: {image_id!r} is not on the painted label's grid")
            data = np.zeros(grid.shape, dtype=old.dtype)
            new = replace(label, shape=grid.shape, affine=grid.affine, nbytes=data.nbytes)
            # Keep the selected row and label settings. A redraw without a target would end the tool.
            index = self._layers.index(lid)
            self._layers.remove(lid, release=False)
            self._layer_data[lid] = data
            editor = self._layer_editors.get(lid)
            if editor is not None:  # only color undo steps can exist before the first voxel edit
                editor.clear_threshold()
                editor.data = data
            self._layers.add(new, index)
            self._label_images[lid] = self._draw_on = image_id
            self._paint_refresh(lid)
            return
        if label is not None:
            self._label_images[label.id] = self._draw_on = image_id
        else:
            self._choose_paint_image(image_id)

    def viewer_paint_state(self) -> dict:
        """What the paint box shows: enabled only for an editable label layer."""
        target = self._segment_layer()
        choice, images = self._draw_choices()
        # An empty tool placeholder can still switch grids through the combobox.
        reason = self._missing_paint_grid(target[0]) if target else ""
        if target is not None and reason and self._empty_auto_label(target[0]):
            reason = ""
        return {
            "draw_on": choice,
            "draw_options": [
                (key, f"{name} ({_voxel_status(np.linalg.norm(grid.affine[:3, :3], axis=0))})")
                for key, (name, grid) in images.items()
            ],
            "enabled": target is not None,  # the Segment tool box has a layer to work on
            "target": self._paint_target() is not None and not reason,
            "paint_reason": reason,
            "name": target[0].name if target else "",
            "scan": self._paint_scan_key(),
            "layer": target[0].id if target else None,
            "can_undo": self._undo_layer() is not None,
            "can_save": target is not None,
            "can_new": self._layers.base is not None,
            "sources": self.viewer_paint_sources(),
            "active_index": self.active_label_index(target[0].id) if target else None,
            "dirty": bool(target and target[0].id in self._layer_dirty),
        }

    # ---- label index table (S1-S7): data in the layer array, names and colors here ----

    def _label_layer(self, layer_id: str) -> tuple[Layer, np.ndarray]:
        if layer_id not in self._layers.ids():
            raise ValueError(f"layer_id: got {layer_id!r}, expected one of {self._layers.ids()}")
        layer = self._layers.get(layer_id)
        data = self._layer_data.get(layer_id)
        if layer.kind != "label" or data is None or data.dtype.kind not in "iu":
            raise ValueError(f"layer_id: got {layer_id!r}, expected a label layer with an integer array")
        return layer, data

    def _present_counts(self, data: np.ndarray) -> dict[int, int]:
        values, counts = np.unique(data, return_counts=True)
        return {int(v): int(c) for v, c in zip(values, counts) if int(v) > 0}

    def _index_color(self, layer_id: str, index: int) -> tuple[int, int, int]:
        custom = self._layer_custom_colors.get(layer_id, {})
        return custom[index] if index in custom else labeltable.palette_color(index)

    def label_table(self, layer_id: str) -> dict[int, dict]:
        """``{index: {name, rgb, voxels}}`` of a label layer: indices in the data plus added ones."""
        _layer, data = self._label_layer(layer_id)
        counts = self._present_counts(data)
        indices = sorted(set(counts) | self._layer_extra_indices.get(layer_id, set()))
        names = self._layer_label_names.get(layer_id, {})
        hidden = self._hidden_indices(layer_id)
        return {
            i: {"name": names.get(i, ""), "rgb": self._index_color(layer_id, i), "voxels": counts.get(i, 0),
                "visible": i not in hidden}
            for i in indices
        }

    def _hidden_indices(self, layer_id: str) -> set[int]:
        return {int(v) for v in (self._layers.get(layer_id).transparency or {}).get("values", [])}

    def _require_index(self, layer_id: str, index) -> int:
        index = labeltable.check_index(index)
        table = self.label_table(layer_id)
        if index not in table:
            raise ValueError(f"index: got {index}, expected one of {sorted(table)}")
        return index

    def active_label_index(self, layer_id: str) -> int:
        self._label_layer(layer_id)
        return self._layer_active_index.get(layer_id, 1)

    def set_active_label_index(self, layer_id: str, index: int) -> None:
        self._layer_active_index[layer_id] = self._require_index(layer_id, index)
        self._keep_mark()

    def add_label_index(self, layer_id: str) -> int:
        """Add the next free index (becomes the active one); ValueError when the dtype has no room."""
        _layer, data = self._label_layer(layer_id)
        used = set(self.label_table(layer_id))
        index = 1
        while index in used:
            index += 1
        if index > np.iinfo(data.dtype).max:
            raise ValueError(f"index: got {index}, expected <= {np.iinfo(data.dtype).max} for dtype {data.dtype}")
        self._layer_extra_indices.setdefault(layer_id, set()).add(index)
        self._layer_active_index[layer_id] = index
        self._keep_mark()
        return index

    def remove_label_index(self, layer_id: str, index: int, confirm: Optional[bool] = None) -> bool:
        """Remove an index and clear its voxels to 0 (one undo step); only when confirmed.

        ``confirm`` None asks with a dialog. Returns False, changing nothing, when not confirmed.
        """
        layer, data = self._label_layer(layer_id)
        index = self._require_index(layer_id, index)
        if not layer.editable:
            raise ValueError(f"layer_id: got {layer_id!r}, expected an editable label layer to remove an index")
        if confirm is None:
            from tkinter import messagebox

            name = self._layer_label_names.get(layer_id, {}).get(index, "")
            confirm = messagebox.askyesno(
                "Remove label index",
                f"Remove index {index}{' (' + name + ')' if name else ''} and set its voxels to 0?",
            )
        if not confirm:
            return False
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        cleared = self._paint_editor(layer_id, data).clear_value(index)
        self._layer_extra_indices.get(layer_id, set()).discard(index)
        self._layer_label_names.get(layer_id, {}).pop(index, None)
        self._layer_custom_colors.get(layer_id, {}).pop(index, None)
        hidden = self._hidden_indices(layer_id)
        if index in hidden:
            self.set_label_visible(layer_id, index, True, _check=False)
        if self._layer_active_index.get(layer_id) == index:
            rest = sorted(self.label_table(layer_id))
            self._layer_active_index[layer_id] = rest[0] if rest else 1
        if cleared:
            self._mark_layer_dirty(layer_id)
        self._paint_refresh(layer_id)
        self._schedule_label_plot()
        return True

    def set_label_name(self, layer_id: str, index: int, name: str) -> None:
        index = self._require_index(layer_id, index)
        clean = labeltable.check_name(name)
        names = self._layer_label_names.setdefault(layer_id, {})
        if clean:
            names[index] = clean
        else:
            names.pop(index, None)
        self._refresh_layer_list()
        self._schedule_label_plot()

    def set_label_color(self, layer_id: str, index: int, rgb) -> None:
        index = self._require_index(layer_id, index)
        color = labeltable.check_rgb(rgb)
        self._layer_custom_colors.setdefault(layer_id, {})[index] = color
        self._layer_label_colors.pop(layer_id, None)
        self._render_viewer_views()
        self._schedule_label_plot()

    def set_label_table(self, layer_id: str, table: dict) -> None:
        """Names and colors of many indices, ``{index: {name, rgb}}`` (either key may be missing).

        Every entry is checked first (ValueError, nothing changed); the views are drawn once.
        """
        self._label_layer(layer_id)
        if not isinstance(table, dict):
            raise ValueError(f"table: got {table!r}, expected a dict of {{index: {{name, rgb}}}}")
        if table:
            self._apply_label_table(layer_id, table, self.label_table(layer_id), {})

    def _apply_label_table(self, layer_id: str, table: dict, known: dict, visible: dict[int, bool]) -> None:
        """``set_label_table`` with the layer's ``label_table`` given, plus indices to show or hide."""
        names: dict[int, str] = {}
        colors: dict[int, tuple[int, int, int]] = {}
        for key, entry in table.items():
            index = labeltable.check_index(key)
            if index not in known:
                raise ValueError(f"index: got {index}, expected one of {sorted(known)}")
            if not isinstance(entry, dict):
                raise ValueError(f"entry: got {entry!r} for index {index}, expected a dict with name and/or rgb")
            if "name" in entry:
                names[index] = labeltable.check_name(entry["name"])
            if "rgb" in entry:
                colors[index] = labeltable.check_rgb(entry["rgb"])
        if names:
            present = self._layer_label_names.setdefault(layer_id, {})
            for index, name in names.items():
                if name:
                    present[index] = name
                else:
                    present.pop(index, None)
            self._refresh_layer_list()
        if colors:
            self._layer_custom_colors.setdefault(layer_id, {}).update(colors)
            self._layer_label_colors.pop(layer_id, None)
        if visible:
            self._store_labels_visible(layer_id, visible)
        self._render_viewer_views()
        self._schedule_label_plot()

    def set_label_visible(self, layer_id: str, index: int, visible: bool, _check: bool = True) -> None:
        """Show or hide an index on the image; the voxels stay in the data."""
        if _check:
            index = self._require_index(layer_id, index)
        self._store_labels_visible(layer_id, {index: visible})
        self._render_viewer_views()

    def _store_labels_visible(self, layer_id: str, visible: dict[int, bool]) -> None:
        """Change the hidden indices of a layer in one update; draws nothing."""
        layer = self._layers.get(layer_id)
        rules = dict(layer.transparency or {})
        hidden = {int(v) for v in rules.get("values", [])}
        for index, shown in visible.items():
            hidden.discard(index) if shown else hidden.add(index)
        if hidden:
            rules["values"] = sorted(hidden)
        else:
            rules.pop("values", None)
        self._layers.update(layer_id, transparency=rules)

    def _write_label_sidecar(self, layer_id: str, nifti_path: Union[str, Path]) -> Path:
        self._keep_mark()  # the layer is saved to a file: it becomes clean
        table = self.label_table(layer_id)
        labeltable.write_itksnap(labeltable.itksnap_path(nifti_path), table)
        return labeltable.write_sidecar(nifti_path, table)

    def on_viewer_label_import(self, path: Union[str, Path]) -> int:
        """Apply names and colors of an ITK-SNAP (or json) description to matching indices of the target."""
        lid = self._target_id()
        table = labeltable.read_table_file(path)
        present = self.label_table(lid)
        matched = {i: e for i, e in table.items() if i in present}
        if matched:  # an empty name in the file keeps the present one
            changes = {i: {k: e[k] for k in ("name", "rgb") if k == "rgb" or e[k]} for i, e in matched.items()}
            visible = {i: bool(e["visible"]) for i, e in matched.items() if "visible" in e}
            self._apply_label_table(lid, changes, present, visible)
        return len(matched)

    def _apply_label_sidecar(self, layer_id: str, table: Optional[dict[int, dict]]) -> None:
        """Names and colors read from a sidecar; None (no sidecar) keeps palette colors and empty names."""
        if not table:
            return
        present = self._present_counts(self._layer_data[layer_id])
        for index, entry in table.items():
            if entry["name"]:
                self._layer_label_names.setdefault(layer_id, {})[index] = entry["name"]
            self._layer_custom_colors.setdefault(layer_id, {})[index] = entry["rgb"]
            if index not in present:
                self._layer_extra_indices.setdefault(layer_id, set()).add(index)
            if entry.get("visible") is False:
                self.set_label_visible(layer_id, index, False, _check=False)
        self._layer_label_colors.pop(layer_id, None)
        self._render_viewer_views()

    def viewer_label_rows(self) -> list[dict]:
        """Rows of the Segment tool's index table for its layer (empty without one)."""
        target = self._segment_layer()
        if target is None:
            return []
        lid = target[0].id
        active = self.active_label_index(lid)
        return [
            {"index": i, "rgb": e["rgb"], "name": e["name"], "voxels": e["voxels"],
             "visible": e["visible"], "active": i == active}
            for i, e in self.label_table(lid).items()
        ]

    def _target_id(self) -> str:
        target = self._segment_layer()
        if target is None:
            raise ValueError("layer: got no editable label layer selected, expected one")
        return target[0].id

    def on_viewer_label_select(self, index: int) -> None:
        self.set_active_label_index(self._target_id(), index)

    def on_viewer_label_add(self) -> int:
        return self.add_label_index(self._target_id())

    def on_viewer_label_remove(self, index: int) -> bool:
        return self.remove_label_index(self._target_id(), index)

    def on_viewer_label_rename(self, index: int, name: str) -> None:
        self.set_label_name(self._target_id(), index, name)

    def on_viewer_label_color(self, index: int, rgb) -> None:
        self.set_label_color(self._target_id(), index, rgb)

    def on_viewer_label_visible(self, index: int, visible: bool) -> None:
        self.set_label_visible(self._target_id(), index, visible)

    def viewer_paint_color(self) -> Optional[tuple[int, int, int]]:
        """The color of the active index on the Segment tool's layer; None without one."""
        target = self._segment_layer()
        if target is None:
            return None
        return self._index_color(target[0].id, self.active_label_index(target[0].id))

    def on_viewer_paint_color(self, rgb: tuple[int, int, int]) -> bool:
        """Set the color of the active index on the paint target; False without a target."""
        color = labeltable.check_rgb(rgb)
        target = self._segment_layer()
        if target is None:
            return False
        lid = target[0].id
        self._layer_custom_colors.setdefault(lid, {})[self.active_label_index(lid)] = color
        self._layer_label_colors.pop(lid, None)
        self._render_viewer_views()
        return True

    def _paint_plane(self, layer: Layer, plane: str) -> Optional[_PaintPlane]:
        """Map (row, column, slice) of the pixels being rendered to label indices."""
        if plane not in _PLANE_AXES:
            raise ValueError(f"plane: got {plane!r}, expected one of ['xy', 'xz', 'zy']")
        ra, ca, normal = _PLANE_AXES[plane]
        cursor = self._tile_paint_cursor(normal) if self._mosaic_shown() else None
        cursor = cursor or self._display_cursor(pixel=True)
        if cursor is None:
            return None
        grid, voxel = cursor
        matrix = grid_matrix(grid, _paint_grid(layer))[:, [ra, ca, normal, 3]]
        axis = int(np.argmax(np.abs(matrix[:3, 2])))
        return _PaintPlane(matrix, voxel[normal], axis, (grid.shape[ra], grid.shape[ca]))

    @staticmethod
    def _paint_point(mapping: _PaintPlane, row: float, col: float) -> tuple:
        """The renderer's nearest voxel, in the order LabelEditor expects."""
        matrix, index, axis, _ = mapping
        pos = map_indices(matrix, np.asarray([row, col, index], dtype=np.float64))
        rest = [a for a in range(3) if a != axis]
        return (axis, *(int(np.floor(pos[a] + 0.5)) for a in (axis, rest[0], rest[1])))

    def viewer_paint_preview(
        self, plane: str, row: int, col: int, size: int, shape: str, three_d: bool,
        rows: np.ndarray, cols: np.ndarray, tile_index: Optional[int] = None,
    ) -> Optional[tuple[int, int, np.ndarray]]:
        """Brush footprint sampled at visible screen pixel centers, even on a matching grid."""
        target = self._paint_target()
        if target is None or self._paint_refusal(target[0]) or self._missing_paint_grid(target[0]):
            return None
        layer, data = target
        mapping = self._paint_plane(layer, plane)
        if mapping is None:
            return None
        matrix, index, axis, _ = mapping
        if tile_index is not None:
            index = tile_index
        center = np.floor(map_indices(matrix, np.array([row, col, index])) + 0.5).astype(int)
        if np.any(center < 0) or np.any(center >= data.shape):
            return 0, 0, np.empty((0, 0), bool)
        # Project the stamp's bounding box first. Even a very fine tile needs only the visible pixels.
        radius = (size - 1) // 2
        lo = np.maximum(center - radius, 0)
        hi = np.minimum(center + size // 2, np.array(data.shape) - 1)
        if not three_d:
            lo[axis] = hi[axis] = center[axis]
        corners = _corners(hi - lo + 1)
        corners[:3] += lo[:, None]
        bounds = (np.linalg.inv(matrix) @ corners)[:2]
        picks = []
        for values, limits in zip((rows, cols), bounds):
            inside = np.flatnonzero((values >= limits.min() - 1e-6) & (values <= limits.max() + 1e-6))
            if not inside.size:
                return 0, 0, np.empty((0, 0), bool)
            picks.append(inside)
        y, x = picks
        # Repeated screen pixels of a zoomed voxel share one calculation.
        r, down = np.unique(rows[y], return_inverse=True)
        c, across = np.unique(cols[x], return_inverse=True)
        pixels = np.stack(np.broadcast_arrays(r[:, None], c[None, :], index), axis=-1)
        voxels = np.floor(map_indices(matrix, pixels) + 0.5)
        mask = np.all((voxels >= lo) & (voxels <= hi), axis=-1)
        if shape == "disc":
            mask &= np.sum((voxels - center) ** 2, axis=-1) <= radius ** 2
        return int(y[0]), int(x[0]), mask[down[:, None], across]

    def _paint_refresh(self, layer_id: str) -> None:
        self._keep_voxels_changed(layer_id)
        stroke = self._paint_stroke
        if stroke is None or stroke["layer"] != layer_id:
            self._layer_label_colors.pop(layer_id, None)  # exact again: the next draw reads the label
        else:
            self._add_stroke_color(layer_id)
        self._render_viewer_views()

    def _add_stroke_color(self, layer_id: str) -> None:
        """Inside a stroke the whole label is not read at each dab: the cached colors stay and get the one
        being painted. An id erased meanwhile stays in the cache until the stroke ends."""
        colors = self._layer_label_colors.get(layer_id)
        editor = self._layer_editors.get(layer_id)
        if colors is None or editor is None or editor.mode != "paint":
            return
        value = int(editor.label)
        if value not in colors:
            colors[value] = self._index_color(layer_id, value)  # the custom color first, else the palette's
        cached = self.__dict__.get("_layer_label_present", {}).get(layer_id)
        if cached is not None and cached[0] is colors and value not in cached[1]:
            bisect.insort(cached[1], value)

    def viewer_paint_sources(self) -> list[tuple[str, str]]:
        """(id, name) of the image layers a threshold brush can read; the scan is "base"."""
        out: list[tuple[str, str]] = []
        for lay in self._layers:
            if lay.kind == "image":
                out.append((lay.id, "scan" if lay.id == "base" else lay.name))
        if self._underlay_usable():
            out.append((UNDERLAY_ROW_ID, f"Underlay: {self._underlay_title()}"))
        return out

    def _source_volume(self, source: str) -> Optional[tuple[np.ndarray, Grid]]:
        """One 3-D frame of the scan, checked underlay or an image layer, with its grid."""
        if source == UNDERLAY_ROW_ID:
            shown = self._display_grid()
            if shown is None or not self._underlay_usable():
                return None
            return self._underlay["data"], self._under_grid(shown)
        if source == "base":
            vol = self._viewer_volume
            grid = self._display_grid()
            if vol is None or grid is None:
                return None
            return self._base_frame_view(vol), grid
        if source not in self._layers.ids():
            return None
        lay = self._layers.get(source)
        arr = self._layer_data.get(source)
        if arr is None or lay.kind != "image":
            return None
        grid = Grid(tuple(int(n) for n in arr.shape[:3]), lay.placed_affine, lay.space)
        frame = self._layers.frame_for(source, int(self.state.viewer.frame_index))
        return self._first3d(arr, frame), grid

    def _threshold_array(self, layer: Layer, data: np.ndarray, source: str) -> np.ndarray:
        """The intensities of ``source`` on the label layer's grid (nearest voxel; 0 outside)."""
        got = self._source_volume(source)
        if got is None:
            raise ValueError(f"threshold source: got {source!r}, expected 'base' or an image layer id")
        arr, grid = got
        lgrid = Grid(tuple(data.shape[:3]), layer.placed_affine, layer.space)
        matrix = grid_matrix(lgrid, grid)
        if tuple(arr.shape) == tuple(data.shape) and np.allclose(matrix, np.eye(4), atol=1e-9):
            return arr
        out = np.empty(data.shape, dtype=np.float64)
        for i in range(data.shape[0]):
            out[i] = sample_slice(arr, matrix, data.shape, 0, i, interpolation="nearest", fill=np.nan)
        return out

    def on_viewer_paint_message(self, text: str) -> None:
        if self._view is not None:
            self._view.set_status(str(text))

    def viewer_threshold_pick(self, source: str = "base") -> Optional[tuple[float, float]]:
        """(smallest, largest) value of ``source`` in the 3 x 3 x 3 voxels around the crosshair (the pick
        button); None when unavailable, and the status line says why."""
        got = self._source_volume(source)
        cursor = self._position_cursor()
        if got is None or cursor is None:
            self.on_viewer_paint_message("Pick: the chosen image cannot be read.")
            return None
        arr, sgrid = got
        grid, voxel = cursor
        pos = map_indices(grid_matrix(grid, sgrid), np.asarray(voxel, dtype=np.float64))
        idx = [int(np.floor(v + 0.5)) for v in pos]
        if any(not 0 <= i < n for i, n in zip(idx, arr.shape)):
            self.on_viewer_paint_message("Pick: the crosshair is outside the chosen image.")
            return None
        found = local_range(arr, idx)
        if found is None:
            self.on_viewer_paint_message("Pick: there is no finite value around the crosshair.")
        return found

    def _set_paint_threshold(self, editor, layer: Layer, data: np.ndarray, threshold: Optional[tuple]) -> None:
        """Give ``editor`` the value range of one paint action, or none."""
        if threshold is None:
            editor.clear_threshold()
            return
        source = str(threshold[2]) if len(threshold) > 2 and threshold[2] is not None else "base"
        editor.set_threshold(threshold[0], threshold[1], self._threshold_array(layer, data, source))

    def _stroke_target(self) -> Optional[tuple[Layer, np.ndarray]]:
        """A direct stroke after an image selection follows the same rule as the tool buttons."""
        target = self._paint_target()
        if target is not None:
            # An API label may have been selected before its matching underlay loaded.
            if target[0].id not in self._label_images:
                choice, _ = self._draw_choices()
                if choice is not None:
                    self._label_images[target[0].id] = choice
            return target
        if self._paint_image_selected() and self._layers.base is not None and self._reg is None:
            if self._segment_layer() is None:
                self.on_viewer_paint_auto_layer(self.on_viewer_paint_new_layer())
            else:
                self.on_viewer_paint_resume()
            return self._paint_target()
        return None

    def on_viewer_paint_press(
        self,
        plane: str,
        row: float,
        col: float,
        mode: str,
        brush: int,
        shape: str = "disc",
        *,
        three_d: bool = False,
        threshold: Optional[tuple] = None,
    ) -> bool:
        """Begin a stroke on the selected layer at a display pixel; False when no stroke starts.

        ``mode`` is "paint", "erase", "fill" (2D flood fill into the active index) or "fill_erase"
        (flood fill with 0). A fill is one undo step at once and starts no stroke (returns False).
        ``three_d``: the brush spans neighboring slices (sphere for "disc", cube for "square").
        ``threshold``: ``(low, high)`` or ``(low, high, source)`` (source "base" or an image layer id):
        "paint" and "fill" only paint voxels whose intensity of that source lies in [low, high]; a fill
        started on a voxel outside the range changes nothing and the status line says so.
        """
        modes = ("paint", "erase", "fill", "fill_erase")
        if mode not in modes:
            raise ValueError(f"mode: got {mode!r}, expected one of {list(modes)}")
        target = self._stroke_target()
        if target is None:
            return False
        refusal = self._paint_refusal(target[0]) or self._missing_paint_grid(target[0])
        if refusal:
            self.on_viewer_paint_message(refusal)
            return False
        layer, data = target
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        editor = self._paint_editor(layer.id, data)
        editor.mode = "paint" if mode in ("paint", "fill") else "erase"
        editor.label = self.active_label_index(layer.id)
        editor.set_brush(brush)
        editor.set_shape(shape)
        fill_mode = mode in ("fill", "fill_erase")
        editor.set_three_d(bool(three_d) and not fill_mode)
        self._set_paint_threshold(editor, layer, data, threshold if mode in ("paint", "fill") else None)
        mapping = self._paint_plane(layer, plane)
        if mapping is None:
            return False
        pt = self._paint_point(mapping, row, col)
        if fill_mode:
            if editor.outside_range(*pt):
                self.on_viewer_paint_message("Fill: the clicked voxel is outside Low to High; nothing was filled.")
                return False
            changed = editor.fill_tilted(mapping, seed=(row, col)) if mapping.tilted else editor.fill(*pt)
            if changed:
                self._paint_last = layer.id
                self._mark_layer_dirty(layer.id)
                self._paint_refresh(layer.id)
                self._schedule_label_plot()
            return False
        editor.begin_stroke()
        self._paint_stroke = {
            "layer": layer.id,
            "plane": plane,
            "mapping": mapping,
            "slice": pt[:2],
            "last": pt[2:],
            "at": (float(row), float(col)),  # the display pixel of the last pointer position
            "count": self.__dict__.get("_layer_voxels", {}).get(layer.id, 0),  # held by the 3D view until the end
        }
        editor.stamp(pt[0], pt[1], pt[2], pt[3])
        self._paint_refresh(layer.id)
        return True

    def on_viewer_paint_polygon(
        self,
        plane: str,
        points: Sequence[tuple[float, float]],
        erase: bool = False,
        *,
        threshold: Optional[tuple] = None,
    ) -> int:
        """Fill the inside of a closed outline drawn on one display plane (lasso / polygon).

        ``points`` are display pixels (row, col) on the current view or tile, which may cross label
        slices. The inside goes into the active index (0 when ``erase``) as one undo step; returns how
        many voxels changed. ``threshold`` as in :meth:`on_viewer_paint_press` (ignored when ``erase``).
        """
        if len(points) < 3:
            return 0
        target = self._stroke_target()
        if target is None:
            return 0
        layer, data = target
        refusal = self._paint_refusal(layer) or self._missing_paint_grid(layer)
        if refusal:
            self.on_viewer_paint_message(refusal)
            return 0
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        mapping = self._paint_plane(layer, plane)
        if mapping is None:
            return 0
        editor = self._paint_editor(layer.id, data)
        editor.mode = "erase" if erase else "paint"
        editor.label = self.active_label_index(layer.id)
        self._set_paint_threshold(editor, layer, data, None if erase else threshold)
        if mapping.tilted:
            n = editor.fill_tilted(mapping, points=points)
        else:
            mapped = [self._paint_point(mapping, r, c) for r, c in points]
            n = editor.fill_polygon(*mapped[0][:2], [m[2:] for m in mapped])
        if n:
            self._paint_last = layer.id
            self._mark_layer_dirty(layer.id)
            self._paint_refresh(layer.id)
            self._schedule_label_plot()
        return n

    def on_viewer_paint_move(self, plane: str, row: float, col: float) -> None:
        stroke = self._paint_stroke
        if stroke is None or stroke["plane"] != plane:
            return
        layer = self._layers.get(stroke["layer"])
        mapping = self._paint_plane(layer, plane)
        if (mapping is None or self._missing_paint_grid(layer) or mapping[1:] != stroke["mapping"][1:]
                or not np.array_equal(mapping[0], stroke["mapping"][0])):
            # The image changed mid-drag. The two pointer positions no longer share a pixel grid.
            self.on_viewer_paint_release()
            return
        editor = self._layer_editors[layer.id]
        for pt in self._paint_path(mapping, stroke["at"], (float(row), float(col))):
            if pt[:2] == stroke["slice"]:
                editor.stroke(pt[0], pt[1], [stroke["last"], pt[2:]])
            else:  # the mapped slice changed (tilted layer): dab on the slice this point maps to
                editor.stamp(pt[0], pt[1], pt[2], pt[3])
                stroke["slice"] = pt[:2]
            stroke["last"] = pt[2:]
        stroke["at"] = (float(row), float(col))
        self._paint_refresh(layer.id)

    def _paint_path(
        self, mapping: _PaintPlane, start: tuple[float, float], end: tuple[float, float]
    ) -> list:
        """The voxels along the display path ``start`` to ``end`` on a layer tilted against the view.

        The path is followed in display pixels in steps of at most half a voxel, each point mapped to
        its own slice. For a straight layer the editor joins the two ends inside one slice.
        """
        matrix = mapping.matrix
        if not mapping.tilted:
            return [self._paint_point(mapping, *end)]
        d_row, d_col = end[0] - start[0], end[1] - start[1]
        pixels = max(abs(d_row), abs(d_col))
        if pixels <= 0.0:
            return []
        voxels = float(np.linalg.norm(matrix[:3, 0] * d_row + matrix[:3, 1] * d_col))
        # a whole number of steps per pixel, so that a straight move passes every pixel center
        per_pixel = max(1, int(np.ceil(max(voxels, float(np.hypot(d_row, d_col))) / 0.5 / pixels)))
        steps = max(1, int(round(pixels))) * per_pixel
        out: list = []
        for i in range(1, steps + 1):
            t = i / steps
            pt = self._paint_point(mapping, start[0] + d_row * t, start[1] + d_col * t)
            if not out or out[-1] != pt:
                out.append(pt)
        return out

    def on_viewer_paint_release(self) -> None:
        """End the stroke with one undo step and mark changes to a persistent layer as unsaved."""
        stroke, self._paint_stroke = self._paint_stroke, None
        if stroke is None:
            return
        editor = self._layer_editors[stroke["layer"]]
        if editor.end_stroke():
            self._paint_last = stroke["layer"]
            self._mark_layer_dirty(stroke["layer"])
        self._paint_refresh(stroke["layer"])
        self._schedule_label_plot()

    def on_viewer_paint_cancel(self) -> None:
        """Esc: drop the stroke in progress, restoring what it changed."""
        stroke, self._paint_stroke = self._paint_stroke, None
        if stroke is None:
            return
        editor = self._layer_editors[stroke["layer"]]
        editor.cancel_stroke()
        self._paint_refresh(stroke["layer"])

    def _undo_layer(self) -> Optional[str]:
        """Find the most recent stroke or color change without changing the paint target."""
        target = self._segment_layer() or self._editable_label(self.__dict__.get("_paint_last"))
        atlas = self._color_undo_target()
        ids = [target[0].id] if target else []
        if (atlas and atlas in self._layers.ids() and atlas not in self._layer_held
                and not self._layers.get(atlas).editable):
            ids.append(atlas)
        editors = {i: self._layer_editors[i] for i in ids
                   if i in self._layer_editors and self._layer_editors[i].data is self._layer_data.get(i)}
        steps = {i: e.last_step() for i, e in editors.items() if e.can_undo()}
        return max(steps, key=steps.get) if steps else None

    def on_viewer_paint_undo(self) -> bool:
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        layer_id = self._undo_layer()
        if layer_id is None:
            return False
        editor = self._layer_editors[layer_id]
        voxels = editor.next_undo_is_voxels()
        refusal = self._paint_refusal(self._layers.get(layer_id)) if voxels else None
        if refusal is not None:
            self.on_viewer_paint_message(refusal)
            return False
        if not editor.undo():
            return False
        if voxels:
            self._mark_layer_dirty(layer_id)
        self._paint_refresh(layer_id)
        self._schedule_label_plot()
        return True

    def on_viewer_paint_new_layer(self) -> str:
        """Create and select an empty label on the native grid chosen in Draw on."""
        choice, images = self._draw_choices()
        if not images or self._viewer_volume is None:
            raise ValueError("base: got no shown scan, expected a loaded scan")
        if choice is None:
            label = self._draw_label()
            if label is not None and self._missing_paint_grid(label):
                raise ValueError("Choose the scan or a checked underlay in Layers before creating a label.")
        grid = images[choice][1]
        n = sum(1 for lay in self._layers if lay.kind == "label" and lay.editable) + 1
        lid = self._add_array_layer(
            np.zeros(grid.shape, dtype=np.uint8),
            np.asarray(grid.affine, dtype=float),
            name=f"Label {n}",
            kind="label",
            editable=True,
        )
        if choice is not None:
            self._label_images[lid] = choice
        self.select_layer(lid)
        return lid

    def on_viewer_paint_resume(self) -> bool:
        """An explicit image choice resumes only the label in hand, and only if its grid matches."""
        if self._layers.base is None:
            return False
        last = self._segment_layer()
        if last is not None and last[0].transform is None:
            if self._missing_paint_grid(last[0]):
                return False
            self.select_layer(last[0].id)
            return True
        if self._paint_image_selected():
            return False
        choice, images = self._draw_choices()
        candidates = self._layers.ids()
        painted = self.__dict__.get("_paint_last")
        if self._selected_layer_id is None and self._paint_row is None and painted in candidates:
            # With no selection, try the last stroke before the topmost matching label.
            candidates.remove(painted)
            candidates.append(painted)
        for lid in reversed(candidates):
            target = self._editable_label(lid)
            if (target is not None and target[0].transform is None
                    and _same_paint_grid(_paint_grid(target[0]), images[choice][1])):
                self.select_layer(lid)
                return True
        return False

    def on_viewer_paint_auto_layer(self, layer_id: str) -> None:
        """``layer_id`` was made by a paint tool itself."""
        self._paint_auto.add(layer_id)

    def on_viewer_paint_leave(self) -> None:
        """The paint tool was left: a layer it made itself that is still empty goes, without a question."""
        if (not self._paint_selection_cleared and self._selected_layer_id is None
                and self._paint_previous is None and self._paint_row is None):
            # Losing the target during drawing calls for a fresh label on re-entry.
            self._paint_row = self._draw_on
        removed = False
        for lid in list(self._paint_auto):
            data = self._layer_data.get(lid)
            if lid in self._layers.ids() and data is not None and not np.any(data):
                self._layers.remove(lid)
                self._drop_layer_data(lid)
                removed = True
        self._paint_auto.clear()
        if removed:
            self._render_viewer_views()

    def _highlight_scan_after_paint(self, highlight: Callable[[], None], *, scan_changed: bool) -> None:
        """Keep the scan-change decision through Layers.select_base(), including a fresh start."""
        before = self._selected_layer_id, self._paint_previous, self._paint_row
        if scan_changed:
            self._paint_previous = self._selected_layer_id or self._paint_previous
            self._paint_row = self._draw_on
        else:
            # The user chose Crosshair or another tool. Keep the last stroke for Undo and re-entry.
            self._paint_previous = self.__dict__.get("_paint_last")
            self._paint_row = None
        self._selected_layer_id = None
        self._highlighting_scan = True
        try:
            highlight()
        finally:
            self._highlighting_scan = False
        if before != (self._selected_layer_id, self._paint_previous, self._paint_row):
            self._render_viewer_views()

    def on_viewer_paint_save(self, path: Union[str, Path]) -> Path:
        """Write the Segment tool's label layer as .nii.gz; the layer stays editable and is clean."""
        target = self._segment_layer()
        if target is None:
            raise ValueError("layer: got no editable label layer selected, expected one")
        layer, data = target
        self._refuse_external("save")
        return self._write_label_layer(layer, data, path)

    def _layer_window(self, layer: Layer, frame: int, vol3d: np.ndarray) -> tuple[float, float]:
        if layer.window is not None:
            return layer.window  # the user's window always wins
        key = (layer.id, int(frame))
        window = self._layer_windows.get(key)
        if window is None:
            window = default_window(vol3d)
            self._layer_windows[key] = window
        return window

    def _label_colors(self, layer: Layer, vol: np.ndarray) -> dict[int, tuple[int, int, int]]:
        colors = self._layer_label_colors.get(layer.id)
        present = None
        if vol.ndim > 3:
            present = self._labels_present(layer.id, vol)
            cached = self.__dict__.get("_layer_label_present", {}).get(layer.id)
            if cached is None or len(cached) < 3 or cached[2] is not present:
                colors = None
        if colors is None:
            ids = _label_ids(vol) if present is None else present.tolist()
            colors = {v: labeltable.palette_color(v) for v in ids}
            colors.update(self._layer_custom_colors.get(layer.id, {}))
            self._layer_label_colors[layer.id] = colors
            self.__dict__.setdefault("_layer_label_present", {})[layer.id] = (colors, ids, present)
        return colors

    def _layer_planes(
        self, grid: Grid, indices: tuple[int, int, int], base_frame: int, *, force_nearest: bool = False,
        only: Optional[str] = None, step: int = 0, plane_of: Optional[str] = None, pick: Optional[tuple] = None,
    ) -> dict[str, list]:
        """Color and alpha of every visible non-base layer on the three shown slices.

        Only the shown slices are sampled; the result lines up with the base views
        (``xy`` = (y, x), ``xz`` = (z, x), ``zy`` = (y, z)). ``only``: that layer alone. ``step`` of 1 or
        more gives a draft of image and label layers (used while a layer is dragged): nearest sampling of every
        ``step``-th voxel, the planes that many times smaller. ``plane_of`` (a mosaic tile): that plane alone.
        ``pick``: ``(rows, columns)`` index arrays, colors and alpha only of these pixels; border lines need
        their neighbors, so a layer with them is made whole first and its lines stay whole.
        """
        out: dict[str, list] = {"xy": [], "xz": [], "zy": []}
        xi, yi, zi = indices
        cuts = [cut for cut in (("xy", 2, zi, True), ("xz", 1, yi, True), ("zy", 0, xi, False))
                if plane_of is None or cut[0] == plane_of]
        at = None if pick is None else {True: (pick[1], pick[0]), False: pick}  # as the slice is sampled
        cross = None if pick is None else np.ix_(*pick)
        for layer in list(self._layers)[1:]:
            borders = layer.kind == "label" and layer.borders
            filled = layer.alpha > 0.0 and (layer.kind != "label" or layer.fill)
            thresholded = layer.kind == "image" and layer.threshold is not None
            outlined = thresholded and layer.outline  # an outline is opaque, as border lines are
            if not layer.visible or not (filled or borders or outlined) or (only is not None and layer.id != only):
                continue  # border lines are opaque
            if layer.id in self._layer_held:  # its affine is of another space
                continue
            data = self._layer_data.get(layer.id)
            if data is None:
                continue
            if layer.kind == "rgb":
                matrix = grid_matrix(grid, Grid(tuple(data.shape[:3]), layer.placed_affine, layer.space))
                for plane, axis, index, transpose in cuts:
                    chans = []
                    for c in range(data.shape[3]):
                        ch = sample_slice(
                            data[:, :, :, c], matrix, grid.shape, axis, index,
                            interpolation="nearest" if force_nearest else layer.interpolation, fill=np.nan,
                            pick=None if at is None else at[transpose],
                        )
                        chans.append(ch.T if transpose else ch)
                    out[plane].append(rgb_rgba(np.stack(chans, axis=-1), alpha=layer.alpha))
                continue
            frame = self._layers.frame_for(layer.id, base_frame)
            vol3d = self._first3d(data, frame)
            matrix = grid_matrix(grid, Grid(tuple(vol3d.shape[:3]), layer.placed_affine, layer.space))
            # a cut layer is colored as if opaque first: which pixels it draws at all does not hang on its opacity
            opacity = 1.0 if thresholded else layer.alpha
            source = self._threshold_volume(layer, grid, base_frame) if thresholded else None
            whole = borders or outlined
            for plane, axis, index, transpose in cuts:
                part = None if at is None or whole else at[transpose]
                labels = layer.kind == "label" or _colormaps.is_labels(layer.cmap)
                if step:
                    values = draft_slice(vol3d, matrix, grid.shape, axis, index, step,
                                         fill=np.nan if not labels and layer.interpolation == "linear" else 0)
                else:
                    values = sample_slice(
                        vol3d, matrix, grid.shape, axis, index,
                        interpolation="nearest" if force_nearest or labels else layer.interpolation, pick=part,
                    )
                if transpose:
                    values = values.T
                if layer.kind == "label":
                    rules = dict(layer.transparency or {})
                    hidden = {int(v) for v in rules.pop("values", [])}
                    rgb, a = label_rgba(
                        values,
                        colors=self._label_colors(layer, data),
                        alpha=layer.alpha,
                        hidden_labels=hidden or None,
                    )
                    if rules:  # other transparency rules (zero, below, ...) on label values too
                        a = np.where(transparency_mask(values, rules), np.float32(0.0), a).astype(np.float32)
                    if borders:
                        if not layer.fill:
                            a = np.zeros_like(a)
                        if cross is not None:
                            rgb, a = rgb[cross], a[cross]
                        out[plane].append(LayerPlane(rgb, a, border_plane(
                            values, colors=self._label_colors(layer, data), hidden_labels=hidden or None,
                            hidden=transparency_mask(values, rules) if rules else None, color=layer.border_color)))
                        continue
                elif _colormaps.is_labels(layer.cmap):
                    rgb, a = self._saved_labels_rgba(
                        layer.cmap, layer.id, data, values, alpha=opacity, rules=layer.transparency)
                elif layer.cmap == _colormaps.LABELS_CMAP:  # integer map with the automatic table
                    rgb, a = _colormaps.labels_rgba(values, alpha=opacity, rules=layer.transparency)
                else:
                    vmin, vmax = self._layer_window(layer, frame, vol3d)
                    rgb, a = signed_rgba(
                        values,
                        lut=_lut(layer.cmap),
                        vmin=vmin,
                        vmax=vmax,
                        negative=layer.negative,
                        neg_lut=_lut(layer.neg_cmap),
                        neg_window=layer.neg_window,
                        alpha=opacity,
                        rules=layer.transparency,
                    )
                if not thresholded:
                    out[plane].append((rgb, a))
                    continue
                compared = values
                if source is not None:
                    volume, m = source
                    if step:
                        compared = draft_slice(volume, m, grid.shape, axis, index, step, fill=np.nan)
                    else:
                        nearest = force_nearest or labels or layer.interpolation == "nearest"
                        compared = sample_slice(volume, m, grid.shape, axis, index,
                                                interpolation="nearest" if nearest else "linear", fill=np.nan,
                                                pick=part)
                    if transpose:
                        compared = compared.T
                cut = threshold_alpha(a * np.float32(layer.alpha), compared, layer.threshold, layer.below)
                if outlined:
                    reached = np.abs(np.asarray(compared, dtype=np.float64)) >= layer.threshold
                    line = outline_plane((a > 0) & reached, layer.border_color)
                    if cross is not None:
                        rgb, cut = rgb[cross], cut[cross]
                    out[plane].append(LayerPlane(rgb, cut, line))
                else:
                    out[plane].append((rgb, cut))
        preview = self._fit_outline()
        if preview is not None:
            layer, mask = preview
            if layer.visible and (only is None or only == layer.id):
                matrix = grid_matrix(grid, Grid(mask.shape, layer.placed_affine, layer.space))
                for plane, axis, index, transpose in cuts:
                    if step:
                        rim = draft_slice(mask, matrix, grid.shape, axis, index, step, fill=0)
                    else:
                        rim = sample_slice(mask, matrix, grid.shape, axis, index, interpolation="nearest")
                    if transpose:
                        rim = rim.T
                    line = outline_plane(rim, "#ffffff")
                    shape = rim.shape if cross is None else rim[cross].shape
                    out[plane].append(LayerPlane(np.zeros((*shape, 3), np.float32), np.zeros(shape, np.float32), line))
        return out

    def _threshold_volume(self, layer: Layer, grid: Grid, base_frame: int) -> Optional[tuple]:
        """``(3D values, matrix)`` of the ``threshold_layer`` of ``layer``; None when it compares its own."""
        if layer.threshold_layer is None:
            return None
        other = self._layers.get(layer.threshold_layer)
        data = self._layer_data[other.id]
        frame = self._layers.frame_for(other.id, base_frame)
        volume = data[:, :, :, frame] if data.ndim >= 4 else data
        while volume.ndim > 3:
            volume = volume[..., 0]
        return volume, grid_matrix(grid, Grid(tuple(volume.shape[:3]), other.placed_affine, other.space))

    def _planes_to_make(self) -> tuple:
        """The slice planes that are seen: those of the layout on the screen (none in a single 3D view).
        All three for a movie frame, in registration and without a real window. The mosaic is decided by
        ``_mosaic_shown``."""
        every = ("xy", "xz", "zy")
        if getattr(self, "_mosaic_capture", None) is not None or getattr(self, "_reg", None) is not None:
            return every
        panel = self._right_panel()
        if panel is None:
            return every
        from brkraw_viewer.ui.tabs.viewer.viewport_layout import cell_map

        layout = panel.viewport_layout()
        shown = cell_map(layout.layout, layout.single)
        return tuple(plane for plane, axis in zip(every, ("z", "y", "x")) if axis in shown)

    def _styled_base_views(self, views: dict, window: Optional[tuple[float, float]], rgb_on: bool,
                           only: Optional[tuple] = None) -> dict:
        """The base planes drawn with the base style: gray and opaque stays the raw values (the viewport maps
        them through the window); another colormap or an opacity below 1 gives (h, w, 3) uint8 color over black."""
        st = self.state.viewer.style
        if rgb_on or window is None:
            return views
        white = self.viewer_background() == "white"
        if st.cmap == "gray" and st.alpha >= 1.0 and not st.negative:
            outside = white and any(np.issubdtype(p.dtype, np.floating) and np.isnan(p).any() for p in views.values())
            if not outside:
                return views
        lo, hi = window
        lut = _lut(st.cmap)
        out = {}
        for name, plane in views.items():
            if only is not None and name not in only:
                out[name] = plane  # not seen: the viewport needs its size only
                continue
            if _colormaps.is_labels(st.cmap):
                rgb, a = self._saved_labels_rgba(st.cmap, "base", self._viewer_volume, plane, alpha=st.alpha)
            elif st.cmap == _colormaps.LABELS_CMAP:
                rgb, a = _colormaps.labels_rgba(plane, alpha=st.alpha)
            elif st.negative:  # the band between the two ranges and NaN are transparent: the background shows
                rgb, a = signed_rgba(plane, lut=lut, vmin=lo, vmax=hi, negative=True, neg_lut=_lut(st.neg_cmap),
                                     neg_window=st.neg_window, alpha=st.alpha)
            else:  # a single map keeps every value; NaN takes the first color
                rgb, a = layer_rgba(plane, lut=lut, vmin=lo, vmax=hi, alpha=st.alpha)
                first = np.float32(st.alpha if lut.shape[1] == 3 else st.alpha * lut[0, 3] / 255.0)
                a = np.where(np.isnan(np.asarray(plane, dtype=np.float64)), first, a).astype(np.float32)
            rgb = rgb * a[:, :, np.newaxis]
            if white:  # over white, and the area outside the data is white
                rgb = rgb + 255.0 * (1.0 - a[:, :, np.newaxis])
                if np.issubdtype(plane.dtype, np.floating):
                    rgb[np.isnan(plane)] = 255.0
            out[name] = np.clip(np.floor(rgb + 0.5), 0, 255).astype(np.uint8)
        return out

    def _declares_rgb(self) -> bool:
        """True when the source declares color data (a base layer of kind 'rgb'); a 3-frame scan only looks alike."""
        try:
            base = self._layers.base
            return bool(base is not None and base.kind == "rgb")
        except Exception:
            return False

    def _base_frame_key(self, data: np.ndarray) -> tuple:
        """Indices in the held array. A worker may already have selected the requested volume."""
        if self._fg is not None and data.ndim >= 4:
            if data.ndim == 3 + len(self._fg["shape"]):
                return self._fg_tuple()
            return (0,) * (data.ndim - 3)
        st = self.state.viewer
        indices = [st.frame_index, *(st.extra_indices or [])]
        return tuple(min(max(int(indices[i]) if i < len(indices) else 0, 0), size - 1)
                     for i, size in enumerate(data.shape[3:]))

    def _base_frame_view(self, vol: object) -> np.ndarray:
        data = np.asarray(vol)
        return data[(slice(None),) * 3 + self._base_frame_key(data)]

    def _label_values(self, key: str, data: Any) -> tuple:
        """Share the style panel's label lookup across planes, the 3D scene and the popup."""
        if np.ndim(data) <= 3:
            return super()._label_values(key, data)
        if key == "base":
            index = self._base_frame_key(data)
        elif key in self._layer_data:
            frame_index = self._layers.frame_for(key, int(self.state.viewer.frame_index))
            index = (frame_index,) + (0,) * (data.ndim - 4)
        else:
            return super()._label_values(key, data)
        # Slicing makes a fresh view on every call. Cache against the owner and indices instead.
        stamp = (index, self._3d_count(key))
        cache = self.__dict__.setdefault("_label_values_cache", {})
        hit = cache.get(key)
        if hit is not None and len(hit) == 4 and hit[0]() is data and hit[3] == stamp:
            return hit[1], hit[2]
        frame = data[(slice(None),) * 3 + index]
        whole, present = super()._label_values(key, frame)
        if present is None:
            present = _colormaps.present_labels(frame)
        cache[key] = (ref(data), whole, present, stamp)
        return whole, present

    def _shown_frame(self, vol: object) -> dict:
        """What is drawn of ``vol`` now: ``data`` (the shown 3D frame; with ``rgb_on`` its three color channels),
        ``key`` (which frame that is), ``rgb`` (it may be color), ``extra_dims``, ``fg`` (taken from several
        frame groups) and ``window`` (one for the whole frame, shared by every slice and plane)."""
        data = np.asarray(vol)
        if self._derived_name is not None:
            rgb_candidate = False
        elif self._viewer_hook_enabled:
            # A hook result with exactly 3 frames may be color, though main holds one frame of it;
            # the 3 frames come from the worker while RGB is on. A 3-frame block
            # of a longer result is not color.
            rgb_candidate = bool(self._viewer_frames == 3 and data.ndim == 4 and data.shape[3] in (1, 3))
        else:
            rgb_candidate = bool(data.ndim == 4 and data.shape[3] == 3 and self._fg is None)
        if rgb_candidate and self._declares_rgb() and getattr(self, "_rgb_auto_for", None) is not vol:
            # a source that declares color data opens in color; a click on the indicator then sticks
            self._rgb_auto_for = vol
            self.state.viewer.rgb_mode = True
        # main has the 3 channels the color draw needs; until then the plain frame is drawn
        rgb_on = bool(rgb_candidate and data.shape[3] == 3 and self.state.viewer.rgb_mode)
        extra_dims = list(data.shape[4:]) if data.ndim > 4 else []
        frame_key: tuple = ()
        fg_shown = False
        if data.ndim >= 4 and not rgb_on:
            frame_key = self._base_frame_key(data)
            data = data[(slice(None),) * 3 + frame_key]
            if self._fg is not None:
                frame_key = self._fg_tuple()
                extra_dims = self._fg_extra_dims()
                fg_shown = True
        window = self._frame_window(vol, data, frame_key) if data.ndim == 3 else None
        return {"data": data, "key": frame_key, "rgb": rgb_candidate, "rgb_on": rgb_on, "extra_dims": extra_dims,
                "fg": fg_shown, "window": window}

    def _viewer_scale_args(self, shape: tuple, res: tuple) -> dict:
        """Blend fit to fill by zoom, using the same physical extent with or without a scan."""
        zoom = max(1.0, float(self.state.viewer.zoom))
        overflow_blend = 0.0
        if zoom > 1.0:
            try:
                axis_mm = tuple(float(n) * float(step) for n, step in zip(shape, res))
                max_axis = max(axis_mm)
                if max_axis > 0:
                    ratio_scale = max(0.0, min(1.0, (min(axis_mm) / max_axis) / 0.5))
                    base_blend = max(0.0, min((zoom - 1.0) / 3.0, 1.0))
                    overflow_blend = base_blend * ratio_scale
            except (TypeError, ValueError, OverflowError):
                overflow_blend = 0.0
        return dict(lock_scale=True, zoom_scale=zoom, allow_overflow=overflow_blend > 0.0,
                    overflow_blend=overflow_blend if overflow_blend > 0.0 else None)

    def _render_viewer_views(self) -> None:
        self._keep_mark()
        if self._view is None:
            # Extensions may keep a stack and query frame_for without a window.
            if self._viewer_volume is not None and self._layers.base is not None:
                grid = self._display_grid()
                if grid is not None:
                    self._sync_base_layer(grid)
            return
        import numpy as np

        self._push_background()
        self._sync_labels_tab()
        vol = self._viewer_volume
        if vol is None:
            self._registration_check()
            self._show_underlay_only()
            return
        self._center_sync()
        self._registration_check()
        if self._is_lost_frame():
            self._show_lost_frame()
            return
        logger.debug(
            "Render views: shape=%s frame=%s slicepack=%s",
            getattr(vol, "shape", None),
            self.state.viewer.frame_index,
            self.state.viewer.slicepack_index,
        )
        shown = self._shown_frame(vol)
        data, rgb_on, extra_dims = shown["data"], shown["rgb_on"], shown["extra_dims"]
        fg_shown, window = shown["fg"], shown["window"]
        rgb_eligible = bool(shown["rgb"])
        if not rgb_eligible and self.state.viewer.rgb_mode:
            self.state.viewer.rgb_mode = False
        if self._view is not None:
            self._view.set_viewer_rgb_state(enabled=rgb_eligible, active=self.state.viewer.rgb_mode)
        if data.ndim < 3:
            return
        x, y, z = data.shape[:3]
        xi = min(max(self.state.viewer.x_index, 0), x - 1)
        yi = min(max(self.state.viewer.y_index, 0), y - 1)
        zi = min(max(self.state.viewer.z_index, 0), z - 1)
        frames = self._viewer_frames
        if rgb_on:
            frames = 1
        slicepacks = self._viewer_slicepacks
        # In the mosaic the slice views are hidden: they are not made, the tiles are (mosaic_tiles.py).
        capture = getattr(self, "_mosaic_capture", None)
        hidden = capture is None and self._mosaic_shown()
        if capture is None and not hidden:
            self._tile_recovered()
        made = self._planes_to_make()  # hidden planes are not made
        one = made[0] if len(made) == 1 else None
        # Finish any turn before locating the crosshair. A kept underlay also needs
        # the scan's base layer to exist before its file can be read.
        grid = self._display_grid()
        if grid is not None and not rgb_on:
            try:
                self._sync_base_layer(grid)
            except Exception as exc:
                logger.warning("Layer setup failed: %s", exc, exc_info=True)
                grid = None
        self._match_restored_labels()
        # With an underlay the views are planes of its render grid; xi, yi, zi stay the SHOWN scan's voxel.
        ulc: Optional[dict] = None
        previous = self._ul_problem
        if self._ul_choice is not None and self._ul_visible:
            if self._underlay_usable():
                if grid is not None and grid.space != self.state.viewer.space:
                    self._show_underlay_only()  # old volume still held during a Space change
                    return
                ulc = self._ul_draw(data=data, rgb_on=rgb_on, window=window, indices=(xi, yi, zi),
                                    planes=False if hidden else made)
            if ulc is None:
                if capture is None:
                    self._view.set_viewer_views({})
                    self._view.set_viewer_value_display("[ - ]", plot_enabled=False)
                return
            st = self.state.viewer
            xi, yi, zi = st.x_index, st.y_index, st.z_index
            self._ul_hidden_at = None
        else:
            self._ul_problem = ""
            self._ul_grid = None
            self._ul_cursor = None
            if grid is not None and self._underlay_loaded():  # unchecked: its place is kept
                self._ul_follow_hidden(grid, (xi, yi, zi))
        view_shape = ulc["shape"] if ulc is not None else (x, y, z)
        view_idx = ulc["cursor"] if ulc is not None else (xi, yi, zi)
        if capture is None:  # a movie frame must not move the sliders
            self._view.set_viewer_ranges(
                x=view_shape[0],
                y=view_shape[1],
                z=view_shape[2],
                frames=frames,
                slicepacks=slicepacks,
                indices=view_idx,
                frame=self.state.viewer.frame_index,
                slicepack=self.state.viewer.slicepack_index,
                extra_dims=extra_dims,
                extra_indices=self.state.viewer.extra_indices,
            )
            self._push_frame_groups()
        if ulc is not None:
            # A nonempty mapping triggers the mosaic update. Never give hidden viewports
            # the scan as their base, even briefly when changing layouts.
            views = {"mosaic": None} if hidden else ulc["views"]
        else:
            views = {"xy": data[:, :, zi].swapaxes(0, 1), "xz": data[:, yi, :].swapaxes(0, 1),
                     "zy": data[xi, :, :]}
            if not hidden:
                views = self._styled_base_views(views, window, rgb_on, only=made)
        # Voxel spacing in RAS order to keep viewport aspect aligned with affine.
        res_x, res_y, res_z = ulc["res3"] if ulc is not None else self._viewer_res
        # NOTE: FOV is kept for reference only; render scale uses affine-based spacing.
        # Viewport expects (row_res, col_res) to match the 2D image layout.
        # img_xy shape: (y, x), img_xz: (z, x), img_zy: (y, z)
        view_res = {
            "xy": (res_y, res_x),
            "xz": (res_z, res_x),
            "zy": (res_y, res_z),
        }
        crosshair = {
            "xy": (yi, xi),
            "xz": (zi, xi),
            "zy": (yi, zi),
        }
        if ulc is not None:
            view_res = ulc["res"]
            crosshair = ulc["crosshair"]
        scale = self._viewer_scale_args(view_shape, (res_x, res_y, res_z))
        # Layers over the scan: layer 0 follows the shown scan; others are sampled
        # on the shown slices only. A failure here must not hide the scan itself.
        layer_views: Optional[dict] = None
        planes_of: Optional[tuple] = None  # what the layers were sampled with (a drag samples again)
        above: dict = {}
        if not rgb_on and grid is not None and len(self._layers) > 1 and not hidden and made:
            try:
                base_frame = int(self.state.viewer.frame_index)
                planes_of = ((ulc["grid"], ulc["cursor"], base_frame, not self.state.viewer.style.smooth)
                             if ulc is not None else (grid, (xi, yi, zi), base_frame, False))
                layer_views = self._layer_planes(*planes_of[:3], force_nearest=planes_of[3], plane_of=one)
            except Exception as exc:
                logger.warning("Layer drawing failed: %s", exc, exc_info=True)
                layer_views = None
        if ulc is not None and not hidden:  # the shown scan is the lowest layer over the underlay
            layer_views = {p: [ulc["overlay"][p]] + list((layer_views or {}).get(p, [])) for p in ulc["overlay"]}
        # Extension overlays go above the layers; a failure here never hides the scan.
        try:
            ov_api = self.overlays_api
            ov_grid = self._display_grid()  # extension overlays follow the scan's grid
            if ov_grid is not None:
                ov_api.check_grid(ov_grid, (self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id))
                onto = None if ulc is None else (
                    ulc["grid"], ov_grid, ulc["cursor"], (xi, yi, zi), self.state.viewer.style.smooth)
                ov_planes = {} if hidden or not made else ov_api.planes(ov_grid.shape, onto=onto, only=one)
                if any(ov_planes.values()):
                    above = ov_planes
                    layer_views = {p: list((layer_views or {}).get(p, [])) + ov_planes[p] for p in ov_planes}
        except Exception as exc:
            logger.warning("Overlay drawing failed: %s", exc, exc_info=True)
        if hasattr(self._view, "set_viewer_crosshair_style"):
            self._view.set_viewer_crosshair_style(self.drawn_crosshair_style())
        if hasattr(self._view, "set_viewer_smooth"):  # the base scan's interpolation (underlay: sampled in the grid)
            self._view.set_viewer_smooth(bool(ulc is None and self.state.viewer.style.smooth))
        if capture is not None:  # a movie frame: hand the planes over, draw nothing
            capture.update(views=views, res=view_res, crosshair=crosshair, layers=layer_views,
                           window=ulc["window"] if ulc is not None else window)
            return
        self._position_push()  # before the views: their titles
        self._push_3d()
        view_args: dict = dict(
            indices=view_idx,
            res=view_res,
            crosshair=crosshair,
            show_crosshair=self.state.viewer.show_crosshair,
            **scale,
            window=ulc["window"] if ulc is not None else window,
            direction_labels=self._direction_labels_for(ulc),
        )
        if self._reg is not None and planes_of is not None:
            self._reg["frame"] = {
                "planes": planes_of, "views": views, "args": view_args, "above": above,
                "below": {p: [ulc["overlay"][p]] for p in ulc["overlay"]} if ulc is not None else {},
            }
        self._view.set_viewer_views(views, layers=layer_views, **view_args)
        if self._ul_problem == OUTSIDE_SCAN:
            value_text, plot_enabled = "[ outside ]", False
        elif fg_shown:
            value_text, _plot = _resolve_value_display(
                vol=data, indices=(xi, yi, zi), frame=0, extra_indices=None, rgb_mode=False
            )
            plot_enabled = int(self._viewer_frames) > 1
        else:
            value_text, plot_enabled = _resolve_value_display(
                vol=np.asarray(self._viewer_volume),
                indices=(xi, yi, zi),
                frame=self.state.viewer.frame_index,
                extra_indices=self.state.viewer.extra_indices,
                rgb_mode=self.state.viewer.rgb_mode,
            )
        self._view.set_viewer_value_display(value_text, plot_enabled=plot_enabled)
        self._sync_roi()
        self._update_timecourse_plot(indices=(xi, yi, zi))
        if self._view is not None:
            space = self.state.viewer.space
            if space == "subject_ras":
                space_str = "Subject RAS"
            elif space == "scanner":
                space_str = "Scanner"
            else:
                space_str = space.title()
            
            incomplete = self._incomplete_text()
            if ulc is not None and self._ul_warning:
                incomplete = f"{incomplete} | {self._ul_warning}" if incomplete else str(self._ul_warning)
            problem = self._tile_problem or self._ul_problem
            if problem:
                if (problem == OUTSIDE_SCAN and self._nifti_matrix is not None
                        and self._nifti_start is None and self._derived_name is None):
                    problem = f"{NOT_SAVED} | {problem}"
                incomplete = f"{incomplete} | {problem}" if incomplete else problem
                self._show_draw_problem(problem)
            elif previous:
                self._clear_ul_status(previous)
            pane = self._single_3d_pane()
            zoom = pane.camera.zoom if pane is not None else scale["zoom_scale"]
            line = (
                f"Space: {space_str} | Hook: {'Applied' if self._viewer_hook_enabled else 'None'} | Zoom: {zoom:.2f}x"
                f" | Slicepack {self.state.viewer.slicepack_index + 1}/{slicepacks}"
                + (f" | {incomplete}" if incomplete else "")
            )
            wait = self._waiting_scan_text()
            line += f" | {wait}" if wait else ""
            self._view.set_viewer_status(line)  # kept for views without a Status panel
            self._push_status_rows(space_str=space_str, zoom=zoom, slicepacks=slicepacks, rgb_eligible=rgb_eligible)

    def _tr_status(self) -> tuple[str, str]:
        """``TR`` as (value, source) from repetition_time() (seconds shown as ms) and repetition_time_source().

        The value is shown, the source is its tooltip; ``("-", "")`` until known.
        """
        try:
            value = self.repetition_time()
            if value is None:
                return "-", ""
            return f"{float(value) * 1000.0:g} ms", self.repetition_time_source() or ""
        except Exception:
            return "-", ""

    def _status_rows(
        self, *, space_str: str, zoom: float, slicepacks: int, rgb_eligible: bool
    ) -> list[tuple]:
        nifti_cur = getattr(self, "_nifti_current", None)
        if (nifti_cur is not None and getattr(self, "_external_name", None) is not None
                and getattr(self, "_derived_name", None) is None):
            return self._nifti_status_rows(nifti_cur, zoom)
        shape = self._viewer_shape
        matrix = " x ".join(str(int(n)) for n in tuple(shape)[:3]) if shape else "-"
        frames_text = str(int(self._viewer_frames))
        warn = False
        if self._frames_available is not None:
            frames_text = f"{self._frames_available} of {self._viewer_frames} (lost {self._viewer_frames - self._frames_available})"
            warn = True
        tr, tr_source = self._tr_status()
        rows: list[tuple] = [  # (name, value, warning[, tooltip of the value]); "Image" is the head line
            ("Image", self._image_title(), False),
            ("Matrix", matrix, False),
            ("Frames", frames_text, warn),
            ("Voxel", _voxel_status(self._viewer_res if shape else None), False),
            ("TR", tr, False, tr_source),
            ("Space", space_str, False),
            ("Zoom", f"{zoom:.2f}x", False),
        ]
        # only what differs from the normal state
        if self._viewer_hook_enabled:
            rows.append(("Hook", "Applied", False))
        if slicepacks > 1:
            rows.append(("Slicepack", f"{self.state.viewer.slicepack_index + 1}/{slicepacks}", False))
        if rgb_eligible and self.state.viewer.rgb_mode:
            rows.append(("RGB", "On", False))
        if getattr(self, "_fg", None) is not None:
            rows.append(("Frame groups", self._fg_axes_text(), False))
        return rows

    def _image_title(self) -> str:
        """What image is shown: the derived or external image's name, else scan number and protocol."""
        name = getattr(self, "_derived_name", None) or getattr(self, "_external_name", None)
        if name:
            return str(name)
        sid = self.state.dataset.selected_scan_id
        if sid is None:
            return "-"
        return f"{sid}  {self._scan_protocol(sid)}".rstrip()

    def _push_status_rows(self, *, zoom: float, **kw) -> None:
        """Reuse the last draw's image details for camera-only zoom changes."""
        if kw:
            self._image_status_args = kw
        if self._image_status_args is None:
            return
        setter = getattr(self._view, "set_viewer_status_rows", None)
        if callable(setter):
            try:
                setter(self._status_rows(zoom=zoom, **self._image_status_args))
            except Exception:
                logger.debug("Status panel update failed", exc_info=True)

    def _clear_viewer_volume(self, *, status: Optional[str] = None) -> None:
        self._image_status_args = None
        if self._viewer_volume is not None:
            self._emit_viewer_event("viewer_invalidated")  # first, while the old grid is still known
        if self._viewer_job_id in self._asked_jobs:  # the next scan may not even have a reco
            self._stale_jobs.add(self._viewer_job_id)
        self._park_rois()
        try:
            self.overlays_api.reset_grid()
        except Exception:
            logger.warning("Overlay reset failed", exc_info=True)
        self._frames_available = None
        self._fg = None
        self._reset_load_state()
        self._ul_scan_pick = None
        self._viewer_volume = None
        self._viewer_raw_volume = None
        self._viewer_volume_at = None
        self._viewer_volume_pick = None
        self._viewer_raw_affine = None
        self._viewer_shape = None
        self._viewer_res = (1.0, 1.0, 1.0)
        self._viewer_fov = None
        self._viewer_windows = {}
        self._viewer_windows_source = None
        self._reset_window_state()
        self._window_ident = None
        self._clear_frame_cache()
        if self._view is None:
            return
        setter = getattr(self._view, "set_viewer_status_rows", None)
        if callable(setter):
            setter([(name, "-", False) for name in ("Image", "Matrix", "Frames", "Voxel", "TR", "Space", "Zoom")])
        self._show_underlay_only()
        self._view.set_viewer_controls_enabled(False)
        if status and not self._ul_problem:
            self._view.set_viewer_status(status)

    def _request_viewer_volume(self) -> None:
        if self._derived_name is None:
            self._viewer_asked = (None, None)  # from here on the held volume is of the request before
        self._refresh_underlay()
        if self._derived_name is not None:
            return  # the derived image is held whole: no worker to ask
        if self.state.dataset.path is None:
            return
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return
        if self._memory_choice_key() in self._memory_declined:
            return
        # A late answer is dropped by its job id, so no two requests may share one, even within
        # one clock tick: a running number goes after the time.
        self._viewer_job_seq = int(getattr(self, "_viewer_job_seq", 0)) + 1
        job_id = f"viewer-load-{dt.datetime.now().timestamp()}-{self._viewer_job_seq}"
        self._viewer_job_id = job_id
        self._viewer_asked = (job_id, self._selected_at())
        self._asked_pick = (job_id, self._frame_pick())
        self.__dict__.setdefault("_asked_jobs", set()).add(job_id)
        logger.debug(
            "Request viewer volume: scan=%s reco=%s frame=%s slicepack=%s space=%s hook=%s",
            sid,
            rid,
            self.state.viewer.frame_index,
            self.state.viewer.slicepack_index,
            self.state.viewer.space,
            bool(self._viewer_hook_enabled),
        )
        frame_start: Optional[int] = max(self.state.viewer.frame_index, 0)
        frame_count: Optional[int] = 1
        if not self._viewer_hook_enabled:
            # With a converter hook on, the worker still reads the hook for every frame once and
            # keeps the result; main asks for the frame it shows, like for an unhooked 4D scan.
            cycle_frames = self._resolve_cycle_frames()
            if cycle_frames <= 1 or (
                cycle_frames == self._viewer_slicepacks and self._viewer_frames <= 1
            ):
                frame_start = None
                frame_count = None
        if self._viewer_hook_enabled and self.state.viewer.rgb_mode and self._viewer_frames == 3:
            # RGB on for a 3-frame hook result: main holds the 3 channels only for as long as RGB
            # is on, and gets them from the worker's held result.
            frame_start, frame_count = 0, 3
        self._pending_frame_requests = {}
        if frame_start is not None and frame_count == 1:
            try:
                self._pending_frame_requests[job_id] = int(frame_start)
            except Exception:
                pass
        req = LoadVolumeRequest(
            job_id=job_id,
            path=str(self.state.dataset.path),
            scan_id=int(sid),
            reco_id=int(rid),
            frame_start=frame_start,
            frame_count=frame_count,
            hook_name=self._viewer_hook_name if self._viewer_hook_enabled else None,
            hook_args=self._viewer_hook_args if self._viewer_hook_enabled else None,
            slicepack_index=self.state.viewer.slicepack_index,
            space=self.state.viewer.space,
            subject_type=self.state.viewer.subject_type if self.state.viewer.space == "subject_ras" else None,
            subject_pose=self.state.viewer.subject_pose if self.state.viewer.space == "subject_ras" else None,
            flip_x=self.state.viewer.flip_x,
            flip_y=self.state.viewer.flip_y,
            flip_z=self.state.viewer.flip_z,
            preview=self._wants_preview(),
            fg_index=self._fg_tuple() if self._fg is not None else None,
            flatten=bool(self.state.viewer.flatten_frame_groups),
            **self._memory_request_fields(),
        )
        self._set_scan_status("Loading volume...")
        self._worker.submit(req)

    def _timecourse_key(self, indices: tuple[int, int, int]) -> Optional[tuple]:
        """Everything that decides one timecourse answer, or None without a selection."""
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if self.state.dataset.path is None or sid is None or rid is None:
            return None
        v = self.state.viewer
        subject = v.space == "subject_ras"
        return (
            str(self.state.dataset.path),
            int(sid),
            int(rid),
            int(v.slicepack_index),
            str(v.space),
            v.subject_type if subject else None,
            v.subject_pose if subject else None,
            bool(v.flip_x),
            bool(v.flip_y),
            bool(v.flip_z),
            tuple(int(i) for i in indices),
            () if self._flatten_on() else tuple(int(i) for i in (v.extra_indices or [])),
            # the hook result and the plain data are different series
            self._timecourse_hook(),
            self._flatten_on(),  # several frame groups: the flattened axis or the first group
        )

    def _timecourse_hook(self) -> Optional[tuple]:
        """``(hook name, options as JSON)`` while a converter hook is on, else None."""
        if not (self._viewer_hook_enabled and self._viewer_hook_name):
            return None
        return (
            str(self._viewer_hook_name),
            json.dumps(self._viewer_hook_args or {}, sort_keys=True, default=repr),
        )

    def _request_timecourse(self, indices: tuple[int, int, int]) -> None:
        """Ask the worker for one voxel's values over the frames. Repeats are not sent."""
        if self._in_preview():
            return  # needs every frame: shows "Full load needed" instead of loading by itself
        key = self._timecourse_key(indices)
        if key is None or key == self._timecourse_pending:
            return
        (path, sid, rid, slicepack, space, subject_type, subject_pose, fx, fy, fz, index, extra, hook, flat) = key
        job_id = f"timecourse-{dt.datetime.now().timestamp()}"
        self._timecourse_job_id = job_id
        self._timecourse_pending = key
        req = TimecourseRequest(
            job_id=job_id,
            path=path,
            scan_id=sid,
            reco_id=rid,
            index=index,
            extra_indices=extra,
            slicepack_index=slicepack,
            space=space,
            subject_type=subject_type,
            subject_pose=subject_pose,
            flip_x=fx,
            flip_y=fy,
            flip_z=fz,
            hook_name=hook[0] if hook else None,
            hook_args=dict(self._viewer_hook_args or {}) if hook else None,
            flatten=bool(flat),
        )
        logger.debug("Timecourse request: scan=%s reco=%s index=%s", sid, rid, index)
        self._worker.submit(req)

    # ----- temporary ROIs (provisional Python API) -----

    @property
    def _roi(self) -> Optional[dict]:
        """The active ROI (the last drawn or the one chosen in the ROI list), or None."""
        return self._rois.get(self._active_roi_id) if self._active_roi_id is not None else None

    def set_roi(
        self,
        shape: str,
        geometry: Sequence[float],
        *,
        axis: int = 2,
        index: Optional[int] = None,
        thickness: int = 1,
    ) -> str:
        """Add a temporary ROI, make it the active one and ask for its mean timecourse (provisional API).

        ``shape`` is "rect" (geometry ``(u0, u1, v0, v1)``, inclusive pixels) or "ellipse"
        (``(cu, cv, ru, rv)``); the pixels are those of the display slice ``index`` on ``axis``
        (0, 1, 2 of the RAS-reoriented grid), laid out as ``volume.take(index, axis)``. The slice
        defaults to the shown one. ``thickness`` (odd, 1 or more) is how many slices along ``axis`` the ROI covers,
        centered on ``index`` and clipped to the volume (the mouse drag uses 1 or 3 by the "±1 slice" toggle). Every call adds a ROI (ids R1, R2,
        ...; see ``rois()``) and returns its id. Raises ValueError for bad input or without an image loaded.
        """
        from brkraw_viewer.core.roi import check_thickness, roi_mask

        thickness = check_thickness(thickness)

        vol = self._viewer_volume
        if vol is None or np.ndim(vol) < 3:
            raise ValueError("No image loaded.")
        axis = int(axis)
        if axis not in (0, 1, 2):
            raise ValueError(f"axis must be 0, 1 or 2, got {axis}")
        st = self.state.viewer
        names = ("x_index", "y_index", "z_index")
        idx = int(getattr(st, names[axis]) if index is None else index)
        n_axis = int(np.shape(vol)[axis])
        if not 0 <= idx < n_axis:
            raise ValueError(f"index {idx} is outside the axis (0..{n_axis - 1})")
        plane = tuple(int(n) for a, n in enumerate(np.shape(vol)[:3]) if a != axis)
        mask = roi_mask(shape, plane, geometry)  # validates shape and geometry
        same, self._roi_same_mask = self._roi_same_mask, None
        if same is not None:
            mask = same
        moved = getattr(st, names[axis]) != idx
        setattr(st, names[axis], idx)
        if moved and self._ul_active():
            self._ul_put_cursor((st.x_index, st.y_index, st.z_index))
        return self._add_roi(shape, geometry, axis, idx, mask, thickness=thickness)

    def _roi_range(self, roi: dict) -> tuple[int, int]:
        """The slices ``(first, last)`` (inclusive) a ROI covers along its axis in the shown scan."""
        from brkraw_viewer.core.roi import roi_slice_range

        vol = self._viewer_volume
        index = int(roi["index"])
        if vol is None or np.ndim(vol) < 3:
            return index, index
        n_axis = int(np.shape(vol)[int(roi["axis"])])
        if not 0 <= index < n_axis:
            return index, index
        return roi_slice_range(index, int(roi.get("thickness", 1)), n_axis)

    def _roi_voxels(self, roi: dict) -> int:
        """Voxels of a ROI: its mask pixels in every slice of its range."""
        first, last = self._roi_range(roi)
        return int(roi["mask"].sum()) * (last - first + 1)

    def _add_roi(
        self,
        shape: str,
        geometry: Sequence[float],
        axis: int,
        idx: int,
        mask: np.ndarray,
        *,
        view: Optional[tuple] = None,
        thickness: int = 1,
    ) -> str:
        """Register a ROI whose ``mask`` is on slice ``idx`` of ``axis`` of the shown scan (``view``: where it was
        drawn when that was an underlay's render grid).

        While ``_roi_replace`` names a ROI, that ROI is redrawn instead (same id, color and tab)."""
        redraw = self._rois.get(self._roi_replace) if self._roi_replace is not None else None
        if redraw is not None:
            return self._redraw_roi(redraw, shape, geometry, axis, idx, mask, view, thickness)
        number = self._roi_number()  # the lowest free number: deleted ids are reused
        roi_id = f"R{number}"
        roi = {
            "id": roi_id,
            "shape": str(shape),
            "geometry": tuple(float(g) for g in geometry),
            "axis": axis,
            "index": idx,
            "thickness": int(thickness),
            "mask": mask,
            "n": int(mask.sum()),
            "color": ROI_PALETTE[(number - 1) % len(ROI_PALETTE)],
            "series": None,  # {"key", "values", "sd", "n_mask", "n_per_frame"}
            "pending": None,
            "job_id": None,
            "win": None,  # the ROI's plot window, if open
            "view": view,  # (shape, geometry, axis, index, render shape, render affine) when drawn on an underlay
        }
        roi["n"] = self._roi_voxels(roi)  # every voxel of every slice of the ROI
        self._roi_new(roi)
        self._rois[roi_id] = roi
        self._active_roi_id = roi_id
        self._ensure_roi_window(roi)  # its tab in the Timecourse panel (None without a view)
        self._request_roi(roi)
        self._update_roi_plot(roi)
        self._publish_rois()
        self._sync_panel_selection()
        self._render_viewer_views()
        self._set_roi_drawn_status(roi)
        self._emit_viewer_event("roi_added", id=roi_id)
        return roi_id

    def _set_roi_drawn_status(self, roi: dict) -> None:
        """After a drag the status line no longer asks for a drawing ("Draw ROI2 on a slice view.")."""
        if self._view is not None:
            first, last = self._roi_range(roi)
            slices = last - first + 1
            self._view.set_status(
                f"ROI{roi['id'][1:]} drawn: {int(roi['n'])} voxels in {slices} slice{'' if slices == 1 else 's'}."
            )

    def _redraw_roi(
        self, roi: dict, shape, geometry, axis: int, idx: int, mask: np.ndarray, view, thickness: int = 1
    ) -> str:
        """Replace the mask of an existing ROI (a drag with the ROI tool on); its series is requested again."""
        if roi["job_id"] is not None:
            self._roi_jobs.pop(roi["job_id"], None)
        roi.update(
            shape=str(shape),
            geometry=tuple(float(g) for g in geometry),
            axis=int(axis),
            index=int(idx),
            thickness=int(thickness),
            mask=mask,
            n=int(mask.sum()),
            series=None,
            pending=None,
            job_id=None,
            view=view,
        )
        roi["n"] = self._roi_voxels(roi)
        self._roi_drawn(roi)
        self._active_roi_id = roi["id"]
        win = self._ensure_roi_window(roi)
        title = getattr(win, "set_title", None)
        if callable(title):
            title(self._roi_title(roi))
        self._request_roi(roi)
        self._update_roi_plot(roi)
        self._publish_rois()
        self._sync_panel_selection()
        self._render_viewer_views()
        self._set_roi_drawn_status(roi)
        self._emit_viewer_event("roi_changed", id=roi["id"])
        return roi["id"]

    def clear_roi(self) -> None:
        """Delete the active ROI (its outline and plot window; the last remaining ROI becomes active)."""
        if self._active_roi_id is not None:
            self._delete_roi(self._active_roi_id)

    def rois(self) -> list[dict]:
        """The ROIs in creation order (provisional API).

        Each entry: ``id``, ``shape``, ``geometry``, ``axis``, ``index``, ``thickness`` (slices asked for),
        ``n_mask`` (voxels in all its slices), ``color``
        and ``active`` (True for the one ``roi_timecourse``, ``clear_roi`` and Plot act on).
        """
        return [
            {
                "id": r["id"],
                "shape": r["shape"],
                "geometry": r["geometry"],
                "axis": r["axis"],
                "index": r["index"],
                "thickness": int(r.get("thickness", 1)),
                "n_mask": int(r["n"]),
                "color": r["color"],
                "active": r["id"] == self._active_roi_id,
            }
            for r in self._rois.values()
        ]

    def roi_timecourse(
        self,
        layer: Optional[str] = None,
        label: Optional[int] = None,
        wait: bool = False,
        timeout: Optional[float] = None,
    ) -> Optional[dict]:
        """Mean timecourse of the active ROI, or of the labels of a label layer (provisional API).

        With ``layer`` (a label layer id) the result is ``{label: values}``: for every label
        value > 0 the mean per frame of the shown scan over that label's voxels, computed on the
        main thread from the data in memory (``wait`` and ``timeout`` do not apply). ``label``
        narrows it to one label value; a label without voxels is not reported. Raises
        ``ValueError`` without a loaded scan, for an unknown or non-label layer, or for ``label``
        without ``layer``, and ``RuntimeError`` off the main thread. Without ``layer`` the call is
        the active ROI's, as below.

        The active ROI's mean per frame once the worker has answered, else None.

        Keys: ``values`` (mean of the finite voxels per frame), ``n_mask`` (voxels in the mask),
        ``n_per_frame``, ``sd`` (SD of the finite voxels per frame), ``shape``, ``axis``, ``index``. None without a ROI or while the answer
        is pending or no longer current.

        With ``wait=True`` the call blocks until the answer for the current ROI is in and returns
        the dict. It keeps the Tk event loop running while it waits, so it is safe on the main
        thread (a hook callback). Raises ``ValueError`` without a ROI (also if it is cleared while
        waiting) and ``TimeoutError`` after ``timeout`` seconds (None waits without limit). A ROI
        replaced while waiting is answered by the new ROI's result, never the stale one.
        """
        if layer is not None or label is not None:
            return self._label_timecourse(layer, label)
        if not wait:
            return self._roi_answer()
        import time

        if self._roi is None:
            raise ValueError("No ROI set.")
        if self._in_preview():
            raise ValueError("ROI timecourse: Full load needed (the scan is in preview; press Full load first)")
        limit = None if timeout is None else float(timeout)
        end = None if limit is None else time.monotonic() + limit
        while True:
            if self._roi is None:
                raise ValueError("No ROI set.")
            ans = self._roi_answer()
            if ans is not None:
                return ans
            if end is not None and time.monotonic() >= end:
                raise TimeoutError(f"ROI timecourse not ready after {limit:g} s.")
            self._pump_events()
            time.sleep(0.005)

    def _label_timecourse(self, layer: Optional[str], label: Optional[int]) -> dict:
        from .layers_api import _main_thread
        from ...core.labelstats import label_series_chunked

        _main_thread()
        if layer is None:
            raise ValueError("layer: got None with a label, expected a label layer id")
        if self._viewer_volume is None:
            raise ValueError("image: got no loaded scan, expected a loaded scan (open a dataset and select a scan first)")
        if layer not in self._layers.ids():
            raise ValueError(f"layer: got {layer!r}, expected one of {self._layers.ids()}")
        kind = self._layers.get(layer).kind
        if kind != "label":
            raise ValueError(f"layer: got {layer!r} of kind {kind!r}, expected a label layer")
        data = self._layer_data.get(layer)
        if data is None:
            raise ValueError(f"layer: got {layer!r}, expected a layer with data in memory")
        found = self._layers.get(layer)
        if layer in self._layer_held:
            raise ValueError(f"layer: got {layer!r}, kept hidden from Space {self._layer_held[layer][0]!r}, "
                             "expected a layer of the shown space")
        if self._off_scan_grid(found, np.asarray(data)):
            data = self._labels_on_scan(found, np.asarray(data))
        labels = np.asarray(data)
        series, _message = self._label_series_data(labels)
        if series is None:
            series = np.asarray(self._viewer_volume)  # the shapes do not fit: label_series says which
        out = {k: s["mean"] for k, s in label_series_chunked(series, labels).items()}
        if label is not None:
            out = {int(label): out[int(label)]} if int(label) in out else {}
        return {k: [float(x) for x in v] for k, v in out.items()}

    def _pump_events(self) -> None:
        """Deliver worker results and let Tk handle events (one step of a blocking wait)."""
        try:
            self._worker.check_results()
        except Exception:
            logger.debug("worker poll failed", exc_info=True)
        upd = getattr(self._view, "update", None)
        if callable(upd):
            try:
                upd()
            except Exception:
                logger.debug("event pump failed", exc_info=True)

    def _roi_answer(self, roi: Optional[dict] = None) -> Optional[dict]:
        roi = self._roi if roi is None else roi
        if roi is None:
            return None
        ans = roi["series"]
        if ans is None or ans["key"] != self._roi_key(roi):
            return None
        out = {
            "values": list(ans["values"]),
            "sd": list(ans.get("sd") or []),
            "n_mask": int(ans["n_mask"]),
            "n_per_frame": list(ans["n_per_frame"]),
            "shape": roi["shape"],
            "axis": roi["axis"],
            "index": roi["index"],
        }
        if ans.get("frames_expected") is not None:
            out["frames_expected"] = int(ans["frames_expected"])  # truncated scan: values has fewer frames
        return out

    def _drop_roi(self, reason: str = "scan, reco or grid changed") -> None:
        """Remove every ROI with its outline and plot window (a programmatic close)."""
        had = bool(self._rois)
        gone = list(self._rois)
        for roi in list(self._rois.values()):
            self._close_roi_window(roi)
        self._rois.clear()
        self._roi_jobs.clear()
        self._active_roi_id = None
        self._publish_rois()
        for roi_id in gone:
            self._emit_viewer_event("roi_removed", id=roi_id)
        if had and self._view is not None:
            try:
                self._view.set_status(f"All ROIs cleared: {reason}.")
            except Exception:
                logger.debug("ROI status update failed", exc_info=True)

    def _delete_roi(self, roi_id: str, *, voxel_fallback: bool = False) -> None:
        """Delete a ROI. The active one is replaced by the last remaining ROI, or by the Voxel tab when
        ``voxel_fallback`` (a tab's delete button) or none is left."""
        roi = self._rois.pop(roi_id, None)
        if roi is None:
            return
        if roi["job_id"] is not None:
            self._roi_jobs.pop(roi["job_id"], None)
        was_active = self._active_roi_id == roi_id
        if was_active:
            self._active_roi_id = None if (voxel_fallback or not self._rois) else next(reversed(self._rois))
        self._close_roi_window(roi)
        self._publish_rois()
        if was_active:
            if self._active_roi_id is None:
                self._show_voxel_tab()
            else:
                self._sync_panel_selection()
        self._emit_viewer_event("roi_removed", id=roi_id)

    def _close_roi_window(self, roi: dict) -> None:
        win, roi["win"] = roi.get("win"), None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                logger.debug("ROI window close failed", exc_info=True)

    def _publish_rois(self) -> None:
        """Tell the view which ROIs to draw and list (an empty list clears both)."""
        self._keep_mark()
        view = self._view
        st = self.state.viewer
        shown = (st.x_index, st.y_index, st.z_index)
        sel = self._rois.get(self._active_roi_id) if self._active_roi_id is not None else None
        sel_id = sel["id"] if sel is not None else None
        if sel_id != getattr(self, "_last_roi_selected", None):
            self._last_roi_selected = sel_id
            self._emit_viewer_event("roi_selected", id=sel_id)
        if sel is not None and sel.get("mask") is not None:
            self._three_slices = int(sel.get("thickness", 1)) > 1  # the checkbox follows the selected ROI (not saved)
        if self._ul_active():  # outlines are drawn in the underlay's render pixels
            outlines = []
            for r in self._rois.values():
                if r["mask"] is None:
                    continue
                o = self._underlay_outline(r)
                if o is not None:
                    outlines.append((r["id"], o[0], o[1], o[2], r["color"], self._roi_shown(r, shown)))
        else:
            outlines = [
                (r["id"], r["shape"], r["geometry"], r["axis"], r["color"], self._roi_shown(r, shown))
                for r in self._rois.values()
                if r["mask"] is not None
            ]
        entries = [(r["id"], r["color"], r["shape"], int(r["n"]), self._roi_current_mean(r)) for r in self._rois.values()]
        slices = {r["id"]: (r["axis"], *self._roi_range(r)) for r in self._rois.values() if r["mask"] is not None}
        for name, args in (
            ("set_viewer_roi_slices", (slices,)),
            ("set_viewer_rois", (outlines,)),
            ("set_viewer_roi_list", (entries, self._active_roi_id)),
            ("set_viewer_roi_waiting", (self._roi_waiting_text(),)),
        ):
            fn = getattr(view, name, None)
            if not callable(fn):
                continue
            try:
                fn(*args)
            except Exception:
                logger.debug("ROI overlay update failed", exc_info=True)

    def _roi_shown(self, roi: dict, shown: Sequence[int]) -> bool:
        """True while the shown slice on the ROI's axis is one of its slices (its outline is drawn there)."""
        first, last = self._roi_range(roi)
        return first <= int(shown[roi["axis"]]) <= last

    def _roi_current_mean(self, roi: dict) -> Optional[float]:
        """Mean of the ROI in the shown frame (4D: from the worker's answer; 3D: from the data), or None."""
        try:
            if self._single_frame():
                st = self.roi_statistics(roi["id"])
                return None if st is None else st["mean"]
            ans = roi["series"]
            if ans is None or ans["key"] != self._roi_key(roi):
                return None
            vals = ans["values"]
            f = int(self.state.viewer.frame_index)
            if not 0 <= f < len(vals):
                return None
            v = float(vals[f])
            return v if math.isfinite(v) else None
        except Exception:
            logger.debug("ROI mean failed", exc_info=True)
            return None

    def _roi_key(self, roi: Optional[dict] = None) -> Optional[tuple]:
        roi = self._roi if roi is None else roi
        if roi is None:
            return None
        base = self._timecourse_key((-1, -1, -1))
        if base is None:
            return None
        key = base + ("roi", roi["shape"], roi["geometry"], roi["axis"], roi["index"], int(roi.get("thickness", 1)))
        if self._derived_name is not None:
            key = key + ("derived", self._derived_seq)
        return key

    def _request_roi(self, roi: dict) -> None:
        key = self._roi_key(roi)
        if roi["mask"] is None or key is None or key == roi["pending"] or self._single_frame():
            return  # single-frame data has no timecourse; its plot window shows statistics
        if self._in_preview():
            roi["series"] = None
            roi["pending"] = None
            if self._roi_autoload and self._full_job_id is None:
                self.start_full_load()  # a ROI drawn by hand on a preview loads every frame by itself, once
            if self._full_job_id is not None:
                self._refresh_roi_full_messages()
                self._push_load_state()
                return
            if roi["win"] is not None:
                roi["win"].set_message(FULL_NEEDED_TEXT)
            self._notify_full_needed("ROI time series")
            return
        if self._derived_name is not None:
            self._roi_series_local(roi, key)
            return
        (path, sid, rid, slicepack, space, subject_type, subject_pose, fx, fy, fz, _i, extra, hook, flat) = key[:14]
        job_id = f"roitc-{roi['id']}-{dt.datetime.now().timestamp()}"
        if roi["job_id"] is not None:
            self._roi_jobs.pop(roi["job_id"], None)
        roi["job_id"] = job_id
        roi["pending"] = key
        roi["series"] = None
        self._roi_jobs[job_id] = roi["id"]
        self._worker.submit(
            TimecourseRequest(
                job_id=job_id,
                path=path,
                scan_id=sid,
                reco_id=rid,
                extra_indices=extra,
                slicepack_index=slicepack,
                space=space,
                subject_type=subject_type,
                subject_pose=subject_pose,
                flip_x=fx,
                flip_y=fy,
                flip_z=fz,
                roi_axis=roi["axis"],
                roi_index=roi["index"],
                roi_mask=roi["mask"],
                roi_thickness=int(roi.get("thickness", 1)),
                hook_name=hook[0] if hook else None,
                hook_args=dict(self._viewer_hook_args or {}) if hook else None,
                flatten=bool(flat),
            )
        )
        logger.debug("ROI timecourse request: scan=%s reco=%s %s %s n=%s", sid, rid, roi["id"], roi["shape"], roi["n"])

    def _roi_full_text(self) -> str:
        """What a ROI tab says in preview: all frames are loading (with the percent), or a Full load is needed."""
        if self._full_job_id is None:
            return FULL_NEEDED_TEXT
        if self._full_indeterminate or self._full_percent <= 0:
            return "Loading all frames..."
        return f"Loading all frames... {self._full_percent:.0f} %"

    def _refresh_roi_full_messages(self) -> None:
        """Show the Full load state in the tab of every ROI that waits for the frames."""
        if not self._in_preview() or self._single_frame():
            return
        text = self._roi_full_text()
        for roi in self._rois.values():
            win = roi.get("win")
            if win is not None and roi.get("mask") is not None and roi.get("series") is None:
                try:
                    win.set_message(text)
                except Exception:
                    logger.debug("ROI message failed", exc_info=True)

    def _roi_series_local(self, roi: dict, key: tuple) -> None:
        """ROI mean/SD per frame of the held derived image (main thread, no worker)."""
        vol = np.asarray(self._viewer_volume)
        if vol.ndim != 4:
            return
        mask = roi["mask"]
        first, last = self._roi_range(roi)
        parts = []
        for sl in range(first, last + 1):  # every voxel of every slice, pooled in one step
            sub = vol[(slice(None),) * int(roi["axis"]) + (sl,)]  # (u, v, t); np.take would copy the volume
            if tuple(sub.shape[:2]) != tuple(mask.shape):
                return
            parts.append(np.asarray(sub[mask], dtype=float))
        vals = np.concatenate(parts, axis=0)  # (n voxels, t)
        finite = np.isfinite(vals)
        n = finite.sum(axis=0)
        clean = np.where(finite, vals, 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = clean.sum(axis=0) / n
            dev = np.where(finite, vals - mean, 0.0)
            sd = np.sqrt((dev ** 2).sum(axis=0) / (n - 1))
        sd = np.where(n == 1, 0.0, sd)
        sd = np.where(n == 0, np.nan, sd)
        roi["job_id"] = None
        roi["pending"] = None
        roi["series"] = {
            "key": key,
            "values": [float(v) for v in mean],
            "sd": [float(v) for v in sd],
            "n_mask": int(vals.shape[0]),
            "n_per_frame": [int(v) for v in n],
            "frames_expected": None,
        }
        self._timecourse_frames = int(vol.shape[3])
        self._update_roi_plot(roi)
        self._publish_rois()
        self._emit_viewer_event("roi_changed", id=roi["id"])

    def _on_roi_result(self, result: TimecourseResult) -> None:
        roi = self._rois.get(self._roi_jobs.pop(result.job_id, ""))
        if roi is None:
            return
        key = roi["pending"]
        roi["job_id"] = None
        roi["pending"] = None
        if result.error or result.values is None:
            roi["series"] = None
            msg = f"ROI timecourse failed: {result.error or 'no data'}"
            if roi["win"] is not None:
                roi["win"].set_message(msg)
            if self._view is not None:
                self._view.set_status(msg)
            return
        roi["series"] = {
            "key": key,
            "values": list(result.values),
            "sd": list(result.sd_per_frame or []),
            "n_mask": int(result.n_mask),
            "n_per_frame": list(result.n_per_frame or []),
            "frames_expected": result.frames_expected,
        }
        self._timecourse_frames = int(result.frames_expected or result.frames or len(result.values))
        self._update_roi_plot(roi)
        self._publish_rois()  # the list shows the mean of the shown frame
        self._emit_viewer_event("roi_changed", id=roi["id"])

    def _sync_roi(self) -> None:
        """After a render: show the ROIs of the drawn grid, request stale answers, redraw."""
        if self._viewer_volume is None or np.ndim(self._viewer_volume) < 3:
            self._park_rois()
            return
        self._place_rois()
        if not self._rois:
            return
        for roi in self._rois.values():
            if roi["mask"] is None:
                continue
            ans = roi["series"]
            if ans is None or ans["key"] != self._roi_key(roi):
                self._request_roi(roi)  # e.g. another index of an extra dimension
            if roi["win"] is not None:
                if self._single_frame():
                    self._update_roi_plot(roi)  # the statistics follow the shown extra indices
                else:
                    roi["win"].set_vline(float(self.state.viewer.frame_index))
        self._publish_rois()

    # ----- ROI plot windows -----

    def _single_frame(self) -> bool:
        """True when the scan has one frame only (no timecourse to plot)."""
        vol = self._viewer_volume
        if vol is None:
            return False
        data_has_frames = np.ndim(vol) >= 4 and int(np.shape(vol)[3]) > 1
        return not data_has_frames and int(self._viewer_frames) <= 1

    @staticmethod
    def _roi_title(roi: dict) -> str:
        return f"{roi['id']} - {roi['shape']} - {'xyz'[roi['axis']]}={roi['index']} - {roi['n']} voxels"

    _unfold_draw_off = False  # set while the controller itself unfolds the panel

    def plot_roi(self, roi_id: Optional[str] = None) -> bool:
        """Open the Timecourse panel at a ROI's tab, the active ROI by default (provisional API).

        The panel is unfolded and the ROI's tab is selected and drawn. 4D data show the ROI
        mean timecourse; single-frame data show the statistics. Returns False when there is no ROI or
        no tab can be made (no display). Deleting the tab deletes the ROI.
        """
        roi = self._rois.get(roi_id) if roi_id is not None else self._roi
        if roi is None:
            if self._view is not None:
                self._view.set_status("No ROI to plot.")
            return False
        win = self._ensure_roi_window(roi)
        if win is None:
            return False
        self._update_roi_plot(roi)
        self._unfold_draw_off = True  # the ROI's tab is drawn above; unfolding must not draw the old tab
        try:
            win.raise_and_focus()
        except Exception:
            logger.debug("ROI window focus failed", exc_info=True)
        finally:
            self._unfold_draw_off = False
        return True

    def roi_csv(self, roi_id: Optional[str] = None) -> Optional[str]:
        """CSV text of a ROI timecourse (header lines, then frame, mean, sd, sem, n), or None without an answer."""
        from brkraw_viewer.core.roi import roi_csv_text

        roi = self._rois.get(roi_id) if roi_id is not None else self._roi
        if roi is None:
            return None
        ans = self._roi_answer(roi)
        if ans is None or len(ans["sd"]) != len(ans["values"]):
            return None
        ds = self.state.dataset
        return roi_csv_text(
            roi_id=roi["id"],
            shape=roi["shape"],
            axis="xyz"[roi["axis"]],
            index=int(roi["index"]),
            n_voxels=int(ans["n_mask"]),
            scan=ds.selected_scan_id,
            reco=ds.selected_reco_id,
            mean=ans["values"],
            sd=ans["sd"],
            n=ans["n_per_frame"],
            frames_expected=ans.get("frames_expected"),
            slices=self._roi_range(roi),
        )

    def export_roi_csv(self, roi_id: Optional[str] = None, path: Optional[str] = None) -> bool:
        """Write a ROI's CSV to ``path`` (asks with a save dialog when None). Returns True when written."""
        if self._external_name is not None:
            if self._view is not None:
                self._view.set_status("Export refused: external image (read-only, not saved).")
            return False
        roi = self._rois.get(roi_id) if roi_id is not None else self._roi
        text = self.roi_csv(roi["id"] if roi else None)
        if roi is None or text is None:
            if self._view is not None:
                self._view.set_status("No ROI timecourse to export.")
            return False
        if path is None:
            try:
                from tkinter import filedialog

                parent = roi["win"].top if roi["win"] is not None else None
                path = filedialog.asksaveasfilename(
                    parent=parent,
                    title="Export ROI timecourse",
                    defaultextension=".csv",
                    initialfile=f"{roi['id']}_timecourse.csv",
                    filetypes=[("CSV", "*.csv")],
                )
            except Exception:
                logger.debug("save dialog failed", exc_info=True)
                path = None
            if not path:
                return False
        try:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        except OSError as exc:
            if self._view is not None:
                self._view.set_status(f"ROI export failed: {exc}")
            return False
        if self._view is not None:
            self._view.set_status(f"Exported {roi['id']} to {path}")
        return True

    def on_viewer_roi_select(self, roi_id: Optional[str]) -> None:
        """Make ``roi_id`` the active ROI; ``None`` deselects (the voxel plot is the Plot target again)."""
        if roi_id is None:
            if self._active_roi_id is not None:
                self._active_roi_id = None
                self._publish_rois()
            self._show_voxel_tab()
        elif roi_id in self._rois:
            self._active_roi_id = roi_id
            self._publish_rois()
            self._sync_panel_selection()

    def on_viewer_timecourse_select(self, key: str) -> None:
        """The user picked a tab of the Timecourse panel: "voxel", "labels" or a ROI id."""
        if key == "labels":
            self._refresh_labels_tab()
        elif key in self._rois:
            if self._active_roi_id != key:
                self.on_viewer_roi_select(key)
        elif self._active_roi_id is not None:
            self.on_viewer_roi_select(None)
        else:
            self._show_voxel_tab()

    def on_viewer_timecourse_click(self, x_value: float) -> None:
        self._on_timecourse_click(x_value)

    def _timecourse_panel(self):
        getter = getattr(self._view, "viewer_timecourse_panel", None)
        panel = getter() if callable(getter) else None
        return panel if isinstance(getattr(panel, "pages", None), dict) else None  # a real panel only

    def _sync_panel_selection(self) -> None:
        panel = self._timecourse_panel()
        if panel is None:
            return
        key = self._active_roi_id if self._active_roi_id in self._rois else "voxel"
        panel.select(key)

    def _show_voxel_tab(self) -> None:
        """The Voxel tab becomes the shown one and (re)draws the crosshair voxel timecourse."""
        panel = self._timecourse_panel()
        if panel is None:
            return
        panel.select("voxel")
        if self._ensure_timecourse_window() is not None and self._viewer_volume is not None:
            self._update_timecourse_plot()

    def on_viewer_roi_delete(self, roi_id: str) -> None:
        self._delete_roi(roi_id)

    def on_viewer_timecourse_delete(self, roi_id: str) -> None:
        """A tab's delete button: the ROI goes, the selection falls back to the Voxel tab."""
        self._delete_roi(roi_id, voxel_fallback=True)

    def on_viewer_roi_color(self, roi_id: str, color: str) -> None:
        self.set_roi_color(roi_id, color)

    def set_roi_color(self, roi_id: str, color: str) -> None:
        """Give a ROI another color (outline, list swatch and plot line at once); ``color`` is ``#rrggbb``."""
        roi = self._rois.get(roi_id)
        if roi is None:
            raise ValueError(f"No ROI {roi_id!r}.")
        text = str(color).strip().lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", text):
            raise ValueError(f"color: got {color!r}, expected '#rrggbb'")
        roi["color"] = text
        win = roi["win"]
        if win is not None:
            win.color = text
            self._update_roi_plot(roi)
        self._publish_rois()
        self._render_viewer_views()
        self._emit_viewer_event("roi_changed", id=roi_id)

    def _ensure_roi_window(self, roi: dict):
        """The ROI's tab in the Timecourse panel (the plot-like object the controller draws on), or None."""
        win = roi["win"]
        if win is not None and win.exists():
            return win
        panel = self._timecourse_panel()
        if panel is None:
            return None
        roi_id = roi["id"]
        self._unfold_draw_off = True  # the first tab unfolds the panel; the ROI is drawn right below
        try:
            win = panel.add_roi(
                roi_id,
                label=f"ROI{roi_id[1:]}",
                color=roi["color"],
                on_export=lambda: self.export_roi_csv(roi_id),
                on_capture=lambda plot: self._capture_plot(plot, f"roi-{roi_id}", "ROI Capture"),
            )
        finally:
            self._unfold_draw_off = False
        win.set_title(self._roi_title(roi))
        roi["win"] = win
        self._update_roi_plot(roi)
        return win

    def _roi_frame_values(self, roi: dict) -> Optional[np.ndarray]:
        """The ROI's voxel values of the frame main holds (single-frame data), or None."""
        vol = self._viewer_volume
        if roi["mask"] is None or vol is None or np.ndim(vol) < 3:
            return None
        data = np.asarray(vol)
        st = self.state.viewer
        slicer: list[slice | int] = [slice(None)] * 3
        if data.ndim >= 4:
            slicer.append(min(max(int(st.frame_index), 0), int(data.shape[3]) - 1))
        extra = st.extra_indices or []
        for i in range(4, data.ndim):
            idx = extra[i - 4] if (i - 4) < len(extra) else 0
            slicer.append(min(max(int(idx), 0), int(data.shape[i]) - 1))
        sub = np.asarray(data[tuple(slicer)])
        if sub.ndim != 3 or not 0 <= roi["index"] < sub.shape[roi["axis"]]:
            return None
        first, last = self._roi_range(roi)
        parts = []
        for sl in range(first, last + 1):  # every voxel of every slice of the ROI
            plane = sub[(slice(None),) * int(roi["axis"]) + (sl,)]  # np.take would copy the volume
            if plane.shape != tuple(roi["mask"].shape):
                return None
            parts.append(plane[roi["mask"]])
        return np.concatenate(parts) if len(parts) > 1 else parts[0]

    def roi_statistics(self, roi_id: Optional[str] = None) -> Optional[dict]:
        """n_voxels, n_finite, mean, sd, min, max of a ROI in the shown frame (single-frame data)."""
        from brkraw_viewer.core.roi import frame_stats

        roi = self._rois.get(roi_id) if roi_id is not None else self._roi
        if roi is None:
            return None
        vals = self._roi_frame_values(roi)
        return None if vals is None else frame_stats(vals)

    def _update_roi_plot(self, roi: dict) -> None:
        win = roi.get("win")
        if win is None:
            return
        if roi["mask"] is None:
            win.set_message(f"Drag a square on a slice view to draw ROI{roi['id'][1:]}")
            return
        if self._viewer_volume is None:
            win.set_message("No data")
            return
        if self._single_frame():
            st = self.roi_statistics(roi["id"])
            if st is None:
                win.set_message("No data")
                return

            def fmt(v):
                return "-" if v is None else f"{v:.6g}"

            win.set_stats(
                "Single-frame data: statistics of the ROI voxels\n\n"
                f"n voxels: {st['n_voxels']}\n"
                f"n finite: {st['n_finite']}\n"
                f"mean: {fmt(st['mean'])}\n"
                f"SD: {fmt(st['sd'])}\n"
                f"min: {fmt(st['min'])}\n"
                f"max: {fmt(st['max'])}"
            )
            return
        if self._in_preview():
            win.set_message(FULL_NEEDED_TEXT)
            return
        ans = roi["series"]
        if ans is None or ans["key"] != self._roi_key(roi):
            win.set_message("Loading ROI timecourse...")
            return
        from brkraw_viewer.core.roi import format_series_statistics, series_statistics

        y = np.asarray(ans["values"], dtype=float)
        sd = np.asarray(ans.get("sd") or [], dtype=float)
        from brkraw_viewer.core.roi import sem_band

        band = sem_band(y, sd, ans['n_per_frame']) if len(ans['n_per_frame']) == y.size else None
        # Duck-typed meta (title/x_label/y_label, same fields as the UI PlotMeta)
        # so this controller path never imports Tk.
        meta = SimpleNamespace(title=self._roi_title(roi), x_label="Frame", y_label="")
        expected = ans.get("frames_expected")
        lost_args: dict = {}
        if expected is not None and int(expected) > y.size:
            # truncated scan: the x axis keeps every frame, the data stop at the last acquired one
            lost_args = {"xlim": (0.0, float(int(expected) - 1)), "lost": (float(y.size), float(int(expected) - 1))}
        win.set_lines(
            x=list(range(len(y))),
            ys=cast("Sequence[Sequence[float]]", [y]),
            meta=cast("Any", meta),
            y_fmt=lambda v: f"{v:.1E}",
            band=cast("Any", band),
            **lost_args,
        )
        panel = getattr(win, "set_panel", None)
        if callable(panel):
            panel(
                format_series_statistics(
                    series_statistics(y, sd, ans["n_per_frame"], ans["n_mask"], frames_expected=expected)
                )
            )
        win.set_vline(float(self.state.viewer.frame_index))

    # ----- drawing-mode label plot (Section F) -----

    _LABEL_DEBOUNCE_MS = 250

    def on_viewer_tool_mode(self, mode: str) -> None:
        """The ROI tool box changed mode. Turning painting on (Segment tool) closes every Selection plot window.

        The close is programmatic: the ROIs and their outlines stay (only a user close deletes a ROI).
        """
        return  # the ROIs and their tabs in the Timecourse panel stay while painting

    def label_window(self):
        """The content of the Timecourse panel's Labels tab, or None while there is no tab (provisional API)."""
        win = self._label_win
        return win if win is not None and win.exists() else None

    def plot_labels(self) -> bool:
        """Show the Labels tab of the Timecourse panel for the active label layer (provisional API).

        The panel is unfolded and the tab selected. Returns False when there is no editable label layer or
        no panel (no display).
        """
        if self._segment_layer() is None:
            if self._view is not None:
                self._view.set_status("No editable label layer to plot.")
            return False
        self._sync_labels_tab()
        panel = self._timecourse_panel()
        if panel is None or self.label_window() is None:
            return False
        self._unfold_draw_off = True  # the tab is drawn below; unfolding must not draw the old tab
        try:
            panel.select("labels", notify=False)
            panel.unfold()
        finally:
            self._unfold_draw_off = False
        self._update_label_plot()
        return True

    def on_viewer_label_plot(self) -> None:
        self.plot_labels()

    def _labels_layer(self) -> Optional[tuple[Layer, np.ndarray]]:
        """The label layer the Labels tab shows: the Segment tool's, else the last one shown, else the top one."""
        target = self._segment_layer()
        if target is not None:
            self._labels_last_id = target[0].id
            return target
        found: dict[str, tuple[Layer, np.ndarray]] = {}
        for layer in list(self._layers)[1:]:
            data = self._layer_data.get(layer.id)
            if (layer.kind == "label" and layer.id not in self._layer_held and data is not None and data.ndim == 3
                    and data.dtype.kind in "iu"):
                found[layer.id] = (layer, data)
        if not found:
            return None
        return found.get(self._labels_last_id or "") or list(found.values())[-1]

    def _sync_labels_tab(self) -> None:
        """The Labels tab exists while there is a label layer; a shown tab follows layer and data changes."""
        panel = self._timecourse_panel()
        if panel is None:
            return
        target = self._labels_layer()
        if target is None:
            if self._label_win is not None:
                self._remove_labels_tab(redraw=True)
            return
        win = self.label_window()
        if win is None:
            from brkraw_viewer.ui.tabs.viewer.labels_view import LabelsView

            win = self._label_win = panel.add_labels(
                lambda parent, is_shown: LabelsView(
                    parent,
                    is_shown=is_shown,
                    on_export=self.export_labels_csv,
                    on_capture=lambda plot, tag: self._capture_plot(plot, tag, "Label Capture"),
                )
            )
        if win.shown and self._label_after_id is None and self._labels_state_key(target) != self._labels_key:
            self._schedule_label_plot()

    def _labels_state_key(self, target: tuple) -> tuple:
        layer, data = target
        grid = self._display_grid()
        scan_grid = None if grid is None else (grid.shape, grid.affine.tobytes(), grid.space)
        revision = self.__dict__.get("_layer_voxels", {}).get(layer.id, 0)
        st = self.state.viewer
        # Frame steps of a fully loaded scan replace the displayed volume but plot the same series.
        full = self._derived_name is None and self._is_full()
        source = self._full["cached"] if full else self._viewer_volume  # type: ignore[index]
        return (layer.id, self._layer_generations.get(layer.id, 0), id(data), revision,
                layer.placed_affine.tobytes(), scan_grid, id(source), full, st.slicepack_index,
                st.flatten_frame_groups, tuple(st.extra_indices or ()))

    def _refresh_labels_tab(self) -> None:
        """Redraw the Labels tab now when it is the one on screen (otherwise it is drawn when selected)."""
        win = self.label_window()
        if win is not None and getattr(win, "shown", True):
            self._update_label_plot()

    def _make_extension_plot_window(self, title, on_export, on_close):
        """A LabelPlotWindow for ``viewer_api.plots`` (None without a display or main window)."""
        try:
            from brkraw_viewer.ui.windows.label_plot import LabelPlotWindow
        except Exception:
            return None
        parent = self._view.winfo_toplevel() if self._view is not None else None
        if parent is None:
            return None
        win = LabelPlotWindow(
            cast(Any, parent), title=title, on_close=on_close, on_export=on_export,
            on_capture=lambda plot, tag: self._capture_plot(plot, tag, "Plot Capture"),
        )
        _center_window(win.top, parent)
        return win

    def _remove_labels_tab(self, *, redraw: bool = False) -> None:
        """Drop the Labels tab; ``redraw`` draws the Voxel tab that takes its place."""
        win, self._label_win = self._label_win, None
        self._labels_key = None
        self._label_series = {}
        self._cancel_label_refresh()
        panel = self._timecourse_panel()
        if win is None or panel is None:
            return
        was_selected = panel.current == "labels"
        panel.remove_labels()
        if redraw and was_selected and not panel.folded:
            self._update_timecourse_plot()

    def _cancel_label_refresh(self) -> None:
        after_id, self._label_after_id = self._label_after_id, None
        if after_id is not None and self._view is not None:
            try:
                self._view.after_cancel(after_id)
            except Exception:
                pass

    def _schedule_label_plot(self) -> None:
        """Refresh the shown Labels tab shortly after a stroke ended (debounced)."""
        win = self.label_window()
        if win is None or not getattr(win, "shown", True):
            self._labels_key = None  # drawn anew when the tab is selected
            return
        self._cancel_label_refresh()
        after = getattr(self._view, "after", None)
        if after is None:
            self._update_label_plot()
            return
        self._label_after_id = after(self._LABEL_DEBOUNCE_MS, self._flush_label_plot)

    def _flush_label_plot(self) -> None:
        self._label_after_id = None
        self._refresh_labels_tab()

    def _label_source(self) -> tuple[Optional[np.ndarray], Optional[np.ndarray], Optional[str]]:
        """(data 3-D or 4-D, labels, message): the shown data and the Labels tab's layer array."""
        target = self._labels_layer()
        if target is None:
            return None, None, "No label layer."
        if self._off_scan_grid(*target):
            target = (target[0], self._labels_on_scan(target[0], target[1]))
        data, message = self._label_series_data(target[1])
        if data is None:
            return None, None, message
        if data.ndim == 3 and not self._single_frame():
            return None, None, _LOADING_FULL
        return data, target[1], None

    def _label_series_data(self, labels: np.ndarray) -> tuple[Optional[Any], Optional[str]]:
        """(data 3-D or 4-D, message): the values the labels are measured in, for the Labels tab and the API.

        ``labels`` is on the scan grid. A fully loaded series is the lazy view of the memmap; else the held
        volume, which can be one frame of a longer series.
        """
        grid_differs = "The label layer grid differs from the data grid."
        full_view = self._full_scaled_series() if self._derived_name is None else None
        if full_view is not None and int(full_view.shape[3]) > 1:
            # fully loaded: the series is the memmap itself (read in chunks), not a copy in main
            if labels.shape != full_view.shape[:3]:
                return None, grid_differs
            return full_view, None
        vol = self._viewer_volume
        if vol is None:
            return None, "No data"
        data = np.asarray(vol)
        if self._fg is not None and data.ndim > 4:
            data = self._series_4d(data, None)  # flattened, or the first group at the shown group indices
        extra = self.state.viewer.extra_indices or []
        for i in range(data.ndim - 1, 3, -1):  # reduce extra dimensions to the shown indices
            idx = extra[i - 4] if (i - 4) < len(extra) else 0
            data = np.take(data, min(max(int(idx), 0), int(data.shape[i]) - 1), axis=i)
        if data.ndim < 3 or labels.shape != data.shape[:3]:
            return None, grid_differs
        if data.ndim == 4 and data.shape[3] == 1:
            data = data[..., 0]
        return data, None

    def _update_label_plot(self) -> None:
        win = self.label_window()
        if win is None:
            return
        from brkraw_viewer.core.labelstats import label_series_chunked
        from brkraw_viewer.core.roi import frame_stats, series_statistics

        shown_for = self._labels_layer()
        key = self._labels_state_key(shown_for) if shown_for is not None else None
        data, labels, msg = self._label_source()
        if data is None or labels is None:
            self._labels_key = key
            self._label_series = {}
            if msg == _LOADING_FULL and self._in_preview():
                win.set_message(FULL_NEEDED_TEXT)  # the series needs every frame: Full load first
                self._notify_full_needed("Label plot")
                return
            win.set_message(msg or "No data")
            if msg == _LOADING_FULL and not self._label_full_requested:
                self._label_full_requested = True  # one request; the result refreshes the window
                self._request_full_viewer_volume()
            return
        single = data.ndim == 3
        series = label_series_chunked(data, labels)  # a fully loaded scan is read a few frames at a time
        self._label_series = series
        target = self._labels_layer()
        colors = self._label_colors(*target) if target is not None else {}
        names = self._layer_label_names.get(target[0].id, {}) if target is not None else {}
        entries = []
        for value, s in series.items():
            rgb = colors.get(value, labeltable.palette_color(value))
            n_vox = int(s["n_voxels"][0])
            if single:
                stats = frame_stats(data[labels == value])
                stats["tsnr"] = None
            else:
                stats = series_statistics(s["mean"], s["sd"], s["n"], n_vox)
            entries.append(
                {
                    "value": value,
                    "name": names.get(value, ""),
                    "color": "#%02x%02x%02x" % tuple(int(c) for c in rgb),
                    "n_voxels": n_vox,
                    "mean": s["mean"],
                    "sd": s["sd"],
                    "sem": s["sem"],
                    "stats": stats,
                }
            )
        x = list(range(int(data.shape[3]))) if not single else [0]
        win.set_data(entries, x, single_frame=single)
        self._labels_key = key

    def labels_csv(self) -> Optional[str]:
        """CSV text of the checked labels of the Labels tab (frame, then mean/sd/n per label), or None."""
        from brkraw_viewer.core.labelstats import labels_csv_text

        win = self.label_window()
        target = self._labels_layer()
        if win is None or target is None:
            return None
        if not getattr(win, "shown", True) or self._labels_state_key(target) != self._labels_key:
            self._cancel_label_refresh()
            self._update_label_plot()
        if not self._label_series:
            return None
        values = [v for v in win.visible_values() if v in self._label_series]
        if not values:
            return None
        return labels_csv_text(
            layer=target[0].name,
            scan=self.state.dataset.selected_scan_id,
            reco=self.state.dataset.selected_reco_id,
            values=values,
            series=self._label_series,
            names=self._layer_label_names.get(target[0].id, {}),
        )

    def export_labels_csv(self, path: Optional[str] = None) -> bool:
        """Write the visible labels' CSV to ``path`` (asks with a save dialog when None)."""
        if self._external_name is not None:
            if self._view is not None:
                self._view.set_status("Export refused: external image (read-only, not saved).")
            return False
        text = self.labels_csv()
        if text is None:
            if self._view is not None:
                self._view.set_status("No label timecourse to export.")
            return False
        if path is None:
            try:
                from tkinter import filedialog

                win = self.label_window()
                path = filedialog.asksaveasfilename(
                    parent=win.top if win is not None else None,
                    title="Export label timecourses",
                    defaultextension=".csv",
                    initialfile="labels_timecourse.csv",
                    filetypes=[("CSV", "*.csv")],
                )
            except Exception:
                logger.debug("save dialog failed", exc_info=True)
                path = None
            if not path:
                return False
        try:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        except OSError as exc:
            if self._view is not None:
                self._view.set_status(f"Label export failed: {exc}")
            return False
        if self._view is not None:
            self._view.set_status(f"Exported labels to {path}")
        return True

    # ----- scans with several frame groups (5 or more dimensions; spec V6) -----
    #
    # brkraw resolves the groups (sizes, names such as ``echo``/``cycle``, the ``convert -F`` order) and the worker
    # reports them with every volume (``LoadVolumeResult.fg_*``); the viewer never decides an axis order itself.
    # Main shows one volume at a time. With the flatten toggle off the frame slider runs over the first group and the
    # other groups have a slider each; on, one slider runs over every frame in the order ``brkraw convert -F`` writes.
    # Switching is a change of views: nothing is read again.

    def _fg_sizes(self) -> tuple:
        return tuple(int(n) for n in self._fg["shape"]) if self._fg else ()

    def _flatten_on(self) -> bool:
        return bool(self._fg) and bool(self.state.viewer.flatten_frame_groups)

    def _fg_frames(self) -> int:
        """Length of the frame slider: every frame (flattened) or the first group."""
        sizes = self._fg_sizes()
        if not sizes:
            return max(int(self._viewer_frames or 1), 1)
        return _fgroups.flat_count(sizes) if self._flatten_on() else int(sizes[0])

    def _fg_extra_dims(self) -> list:
        """Sizes of the sliders after the frame slider (none when flattened)."""
        sizes = self._fg_sizes()
        return [] if (not sizes or self._flatten_on()) else list(sizes[1:])

    def _fg_names(self) -> tuple:
        names = tuple(str(n) for n in (self._fg or {}).get("names", ()))
        n = len(self._fg_sizes())
        return (names + ("",) * n)[:n]

    def _fg_order(self) -> str:
        return "C" if (self._fg or {}).get("order") == "C" else "F"

    def _fg_tuple(self, frame: Optional[int] = None) -> tuple:
        """Frame-group indices (one per group, normalized order) of the shown frame and extra indices, clipped."""
        sizes = self._fg_sizes()
        if not sizes:
            return ()
        f = self.state.viewer.frame_index if frame is None else frame
        if self._flatten_on():
            return _fgroups.unravel_frame(int(f), sizes, self._fg_order())
        extras = list(self.state.viewer.extra_indices or [])
        idx = [int(f)] + [int(extras[i]) if i < len(extras) else 0 for i in range(len(sizes) - 1)]
        return tuple(min(max(v, 0), n - 1) for v, n in zip(idx, sizes))

    def _fg_axes_text(self) -> str:
        names = self._fg_names()
        return " x ".join(f"{names[i] or 'dim ' + str(i + 4)}({n})" for i, n in enumerate(self._fg_sizes()))

    def _fg_frame_label(self) -> str:
        """``frame 17 = echo 2, cycle 6`` for the shown frame (flattened), else the group indices of the volume."""
        if not self._fg:
            return ""
        tup = self._fg_tuple()
        if self._flatten_on():
            frame = _fgroups.ravel_groups(tup, self._fg_sizes(), self._fg_order())
        else:
            frame = tup[0]
        return _fgroups.frame_text(frame, self._fg_names(), tup)

    def frame_group_info(self) -> Optional[dict]:
        """The shown scan's frame groups for the Python API and tests: sizes, names, order, flatten state, label."""
        if not self._fg:
            return None
        return {
            "shape": self._fg_sizes(), "names": self._fg_names(), "order": self._fg_order(),
            "flatten": self._flatten_on(), "frames": self._fg_frames(), "extra_dims": self._fg_extra_dims(),
            "label": self._fg_frame_label(),
        }

    def _take_fg(self, result: LoadVolumeResult) -> None:
        """Frame groups of a volume result: keep them, make the frame count and extra indices follow."""
        shape = getattr(result, "fg_shape", None)
        if not shape or len(shape) < 2:
            self._fg = None
            return
        new = {"shape": tuple(int(n) for n in shape), "names": tuple(result.fg_names or ()), "order": result.fg_order or "F"}
        changed = self._fg is None or tuple(self._fg["shape"]) != new["shape"]
        self._fg = new
        self._viewer_frames = self._fg_frames()
        st = self.state.viewer
        dims = self._fg_extra_dims()
        if changed or len(st.extra_indices) != len(dims):
            st.extra_indices = [0] * len(dims)
        if result.preview:
            st.extra_indices = [0] * len(dims)  # the preview is the first volume

    def _push_frame_groups(self) -> None:
        """Tell the view: show the Flatten toggle and the frame label (scans with several frame groups only)."""
        self._push_convert_flatten()
        setter = getattr(self._view, "set_viewer_frame_groups", None)
        if not callable(setter):
            return
        try:
            if self._fg is None:
                state = {"visible": False, "flatten": False, "label": "", "names": (), "frame_name": ""}
            else:
                names = self._fg_names()
                state = {
                    "visible": True, "flatten": self._flatten_on(), "label": self._fg_frame_label(),
                    "names": names[1:] if not self._flatten_on() else (),
                    "frame_name": "" if self._flatten_on() else names[0],
                }
            if getattr(self, "_fg_pushed", None) == state:
                return  # the window already shows this
            self._fg_pushed = state
            setter(dict(state))
        except Exception:
            logger.debug("Frame group state update failed", exc_info=True)

    def on_viewer_flatten_change(self, enabled: bool) -> None:
        """The Flatten frame groups toggle: another view of the same data (no reread, nothing reloaded)."""
        st = self.state.viewer
        was = self._flatten_on()
        st.flatten_frame_groups = bool(enabled)
        self._push_convert_flatten()
        nifti = getattr(self, "_nifti_current", None)
        if self._fg is None:
            if (self._derived_name is None and self._external_name is not None and nifti is not None
                    and len(nifti.shape) > 4):
                # the file's frame axes follow the toggle; canceled at the unsaved-labels question: toggle back
                if not self._confirm_drop_labels():
                    st.flatten_frame_groups = was
                    self._push_convert_flatten()
                    return
                self._guard("NIfTI file", lambda: self.nifti_show(nifti.path))
            return
        now = self._flatten_on()
        if now != was:
            sizes = self._fg_sizes()
            if now:
                tup = self._fg_tuple_of(st.frame_index, list(st.extra_indices or []), flat=False)
                st.frame_index = _fgroups.ravel_groups(tup, sizes, self._fg_order())
                st.extra_indices = []
            else:
                tup = _fgroups.unravel_frame(st.frame_index, sizes, self._fg_order())
                st.frame_index = tup[0]
                st.extra_indices = list(tup[1:])
            self._viewer_frames = self._fg_frames()
            self._timecourse_series = None  # another axis: the old answer does not fit
            self._timecourse_pending = None
        self._update_viewer_indices_from_shape()
        if not self._serve_full_frame(st.frame_index):
            self._render_viewer_views()
        self._sync_roi()
        self._refresh_labels_tab()
        self._emit_viewer_event("flatten_changed", flatten=bool(now))

    def _fg_tuple_of(self, frame: int, extras: list, *, flat: bool) -> tuple:
        """Indices of ``frame`` with ``extras`` for the not flattened layout (clipped); used when the toggle flips."""
        sizes = self._fg_sizes()
        idx = [int(frame)] + [int(extras[i]) if i < len(extras) else 0 for i in range(len(sizes) - 1)]
        return tuple(min(max(v, 0), n - 1) for v, n in zip(idx, sizes))

    def _push_convert_flatten(self) -> None:
        # only when the toggle moved (or on the first draw): a choice made in the Convert tab stays until then
        now = bool(self.state.viewer.flatten_frame_groups)
        if getattr(self, "_convert_flatten_pushed", None) == now:
            return
        setter = getattr(self._view, "set_convert_flatten", None)
        if callable(setter):
            self._convert_flatten_pushed = now
            try:
                setter(now)
            except Exception:
                logger.debug("Convert flatten update failed", exc_info=True)

    def _series_4d(self, arr: np.ndarray, fg: Optional[dict], snap: Optional[dict] = None) -> np.ndarray:
        """A series of more than 4 dimensions on the display grid as 4 (x, y, z, frames): flattened in the scan's
        ``convert -F`` order, or the first frame group with the other group indices fixed at the shown ones."""
        snap = snap or {}
        order = "C" if (fg or snap.get("fg", self._fg) or {}).get("order") == "C" else "F"
        if snap.get("flatten", self.state.viewer.flatten_frame_groups):
            return _fgroups.flatten_tail(np.asarray(arr), arr.ndim - 3, order)
        extra = snap.get("extra", self.state.viewer.extra_indices)
        cut = (slice(None),) * 3 + tuple(_fgroups.reduce_tail(arr.shape[3:], False, extra))
        return np.asarray(arr[cut])

    # ----- preview first, Full load (office#386 V3) -----

    def _full_key(self) -> tuple:
        return self._memory_choice_key()

    def _is_full(self) -> bool:
        full = self._full
        return full is not None and full["key"] == self._full_key()

    def _in_preview(self) -> bool:
        """True while the shown scan is a preview (frame 0 only) that no Full load has completed."""
        return bool(
            self._preview and not self._is_full() and self._derived_name is None and self._external_name is None
        )

    def _wants_preview(self) -> bool:
        return self._derived_name is None and self._external_name is None and not self._is_full()

    def _reset_load_state(self) -> None:
        job = self._full_job_id
        self._full_job_id = None
        self._full_percent = 0.0
        if job is not None:
            cancel = getattr(self._worker, "cancel_full_load", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    logger.debug("Cancel of the full load failed", exc_info=True)
        self._preview = False
        self._full = None
        self._load_notice = ""
        self._push_load_state()

    def _load_state(self) -> dict:
        if self._full_job_id is not None:
            mode = "loading"
        elif self._in_preview():
            mode = "preview"
        else:
            mode = "none"
        return {
            "mode": mode,
            "frames": int(self._viewer_frames),
            "percent": float(self._full_percent),
            "indeterminate": bool(self._full_job_id is not None and self._full_indeterminate),
            "notice": self._load_notice,
        }

    def _push_load_state(self) -> None:
        try:
            state = self._load_state()
            seen = (state["mode"], int(state["frames"]))
        except Exception:
            logger.debug("Load state read failed", exc_info=True)
            seen = None
        if seen is not None and seen != getattr(self, "_last_load_event", None):
            self._last_load_event = seen
            self._emit_viewer_event("load_changed", mode=seen[0], frames=seen[1])
        setter = getattr(self._view, "set_viewer_load_state", None)
        if callable(setter):
            try:
                setter(self._load_state())
            except Exception:
                logger.debug("Load state update failed", exc_info=True)

    def _notify_full_needed(self, feature: str) -> None:
        if self._view is not None:
            self._view.set_status(f"{feature}: {FULL_NEEDED_TEXT}")
        self._push_load_state()

    def _take_load_state(self, result: LoadVolumeResult) -> None:
        """Preview, notice and reopen state of a shown volume result."""
        self._preview = bool(result.preview)
        self._load_notice = HOOK_NO_PREVIEW_TEXT if result.hook_no_preview else ""
        if result.preview:
            self.state.viewer.frame_index = 0
        if result.full is not None:
            try:
                self._adopt_full(result.full)  # a valid cache entry: opens fully loaded at once
            except Exception as exc:
                logger.debug("Reopen of the cached scan failed: %s", exc)
        self._push_load_state()
        pending = self._full_after_open
        if pending is not None and pending == (
            self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id
        ):
            self._full_after_open = None
            if self._in_preview():
                self.start_full_load()

    def _adopt_full(self, info: dict) -> None:
        cached = _scan_cache.attach(
            info["layout"], info["path"], kind=str(info.get("kind", "raw")),
            offset=int(info.get("offset", 0)), key=info.get("key"),
        )
        self._full = {"key": self._full_key(), "cached": cached, "info": dict(info)}
        self._preview = False
        self._clear_frame_cache()

    def _serve_full_frame(self, index: int) -> bool:
        """Show frame ``index`` of a fully loaded scan from the memmap (only that frame is read and scaled)."""
        if not self._is_full() or self._viewer_raw_volume is None:
            return False
        cached = self._full["cached"]  # type: ignore[index]
        if cached.fg_shape:
            return self._serve_full_volume(cached, int(index))
        if cached.frame_axis is None or np.ndim(cached.raw) != 4:
            return False
        idx = min(max(int(index), 0), int(cached.num_frames) - 1)
        try:
            # scaled with that frame's slope/offset; only that frame of the selected slice pack is read
            vol = cached.frame(idx, pack=self._full_pack())
        except Exception:
            logger.debug("Frame read from the memmap failed", exc_info=True)
            return False
        self._viewer_raw_volume = vol[..., np.newaxis]
        self._viewer_volume_at = self._selected_at()
        self._viewer_volume_pick = self._frame_pick(index)
        shown = cast(np.ndarray, self._reorient_viewer_volume())
        self._viewer_volume = shown
        self._viewer_shape = shown.shape
        self._update_viewer_indices_from_shape()
        self._render_viewer_views()
        return True

    def _serve_full_volume(self, cached: Any, index: int) -> bool:
        """Show the volume of the shown frame (and group indices) of a fully loaded scan with several frame groups."""
        if self._fg is None:
            return False
        try:
            vol = cached.volume(self._fg_tuple(index), pack=self._full_pack())
        except Exception:
            logger.debug("Volume read from the memmap failed", exc_info=True)
            return False
        self._viewer_raw_volume = vol[..., np.newaxis]
        self._viewer_volume_at = self._selected_at()
        self._viewer_volume_pick = self._frame_pick(index)
        shown = cast(np.ndarray, self._reorient_viewer_volume())
        self._viewer_volume = shown
        self._viewer_shape = shown.shape
        self._update_viewer_indices_from_shape()
        self._render_viewer_views()
        return True

    def _full_display_view(self) -> Optional[np.ndarray]:
        """The fully loaded scan's memmap on the display (RAS) grid as a read-only view, else None.

        A transpose and flips of the memmap: no value is read or copied until it is indexed.
        """
        if not self._is_full():
            return None
        cached = self._full["cached"]  # type: ignore[index]
        if cached.frame_axis is None or np.ndim(cached.raw) != 4:
            return None
        return self._full_oriented(cached.normalized(pack=self._full_pack()))

    def _full_pack(self, index: Optional[int] = None) -> Optional[int]:
        """The selected slice pack of a fully loaded scan (None when the scan has one pack)."""
        cached = self._full["cached"] if self._full is not None else None
        if cached is None or not cached.packs:
            return None
        if index is None:
            index = self.state.viewer.slicepack_index
        return min(max(int(index), 0), len(cached.packs) - 1)

    def _full_oriented(self, arr: np.ndarray, snap: Optional[dict] = None) -> np.ndarray:
        """``arr`` (a view in brkraw's axis order, the shown pack) on the display grid: a transpose and flips."""
        aff = snap["affine"] if snap else self._viewer_raw_affine
        if aff is None:
            return arr
        try:
            view, _ = reorient_to_ras(arr, np.asarray(aff, dtype=float))
            return view
        except Exception:
            return arr

    def _full_scaled_series(self, snap: Optional[dict] = None) -> Optional[Any]:
        """The selected scan series with slope and offset applied lazily (a ``ScaledSeries``).

        The scaling grids (per frame, per slice where Bruker lists it) go through the same swap, slice pack cut and
        reorientation as the data, so each voxel gets its own slope and offset."""
        from brkraw_viewer.app.services.scan_cache import ScaledSeries

        if not self._is_full():
            return None
        cached = self._full["cached"]  # type: ignore[index]
        if not cached.fg_shape and (cached.frame_axis is None or np.ndim(cached.raw) != 4):
            return None
        snap = snap or {}
        pack = self._full_pack(snap["indices"][4] if snap else None)
        sgb, ogb = cached.raw_grids()
        nd = self._full_oriented(cached.normalized(pack=pack), snap)
        sv = self._full_oriented(cached.normalized(sgb, pack=pack), snap)
        ov = self._full_oriented(cached.normalized(ogb, pack=pack), snap)
        if not cached.fg_shape:
            return ScaledSeries(nd, sv, ov)
        if snap.get("flatten", self.state.viewer.flatten_frame_groups):
            return ScaledSeries(nd, sv, ov, flatten=cached.fg_order)
        extra = snap.get("extra", self.state.viewer.extra_indices)
        cut = (slice(None),) * 3 + tuple(_fgroups.reduce_tail(nd.shape[3:], False, extra))
        return ScaledSeries(nd[cut], sv[cut], ov[cut])

    def on_viewer_full_load(self) -> None:
        self.start_full_load()

    def viewer_frame_ready(self) -> bool:
        """True when every frame can be shown: a Frame movie or playback is right only then (never in preview)."""
        return not self._in_preview()

    def viewer_frames_loading(self) -> bool:
        """True while the Full load runs."""
        return self._full_job_id is not None

    def viewer_request_frames(self) -> bool:
        """Start the Full load that a Frame movie or playback needs (False when it runs or nothing is to load)."""
        if not self._in_preview():
            return False
        if self._full_job_id is not None:
            return False
        return self.start_full_load()

    def on_viewer_full_load_cancel(self) -> None:
        self.cancel_full_load()

    def on_full_load_scan(self, scan_id: int, reco_id: int) -> None:
        """Context menu of a scan row: Full load of that scan (it is opened first when it is not shown)."""
        sid, rid = int(scan_id), int(reco_id)
        if (self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id) == (sid, rid):
            self.start_full_load()
            return
        self._full_after_open = (sid, rid)
        if self.state.dataset.selected_scan_id != sid:
            self.action_select_scan(sid)
        if self.state.dataset.selected_scan_id != sid:  # canceled at the unsaved-labels question
            self._full_after_open = None
            return
        if self.state.dataset.selected_reco_id != rid:
            self.action_select_reco(rid)

    def start_full_load(self) -> bool:
        """Full load of the shown scan (worker, memmap, progress, cancel). False when nothing can start."""
        if self._full_job_id is not None or not self._in_preview():
            return False
        if self.state.dataset.path is None:
            return False
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return False
        hooked = bool(self._viewer_hook_enabled and self._viewer_hook_name)
        self._viewer_job_seq = int(getattr(self, "_viewer_job_seq", 0)) + 1
        job_id = f"fullload-{dt.datetime.now().timestamp()}-{self._viewer_job_seq}"
        self._full_job_id = job_id
        self._full_percent = 0.0
        self._full_indeterminate = False
        fields = self._memory_request_fields(hooked)
        req = FullLoadRequest(
            job_id=job_id,
            path=str(self.state.dataset.path),
            scan_id=int(sid),
            reco_id=int(rid),
            hook_name=self._viewer_hook_name if hooked else None,
            hook_args=self._viewer_hook_args if hooked else None,
            slicepack_index=self.state.viewer.slicepack_index,
            memory_limit_bytes=fields["memory_limit_bytes"],
            peak_limit_bytes=fields["peak_limit_bytes"],
            memory_confirmed=fields["memory_confirmed"],
            keep=fields["keep"],
            other_held_bytes=fields["other_held_bytes"],
        )
        self._set_scan_status("Full load started...")
        self._push_load_state()
        self._worker.submit(req)
        return True

    def cancel_full_load(self) -> None:
        """Stop a running Full load at its next block; the scan stays in preview and no partial file is left."""
        if self._full_job_id is None:
            return
        cancel = getattr(self._worker, "cancel_full_load", None)
        if callable(cancel):
            cancel()
        self._set_scan_status("Cancelling the full load...")

    def _on_full_load_progress(self, progress: FullLoadProgress) -> None:
        if progress.job_id != self._full_job_id:
            return
        if int(progress.total) <= 0:
            # a hook that reports no progress: the bar only moves, Cancel ends and restarts the worker
            self._full_indeterminate = True
            self._set_scan_status("Full load: reconstructing the whole series...")
            self._push_load_state()
            self._refresh_roi_full_messages()
            return
        self._full_indeterminate = False
        total = max(int(progress.total), 1)
        self._full_percent = min(100.0, 100.0 * float(progress.done) / float(total))
        self._set_scan_status(f"Full load: {self._full_percent:.0f} %")
        self._push_load_state()
        self._refresh_roi_full_messages()

    def _on_full_load_result(self, result: FullLoadResult) -> None:
        if result.job_id != self._full_job_id:
            return  # a Full load of a scan no longer shown
        self._full_job_id = None
        self._full_percent = 0.0
        if result.confirm is not None:
            self._ask_full_load(result.confirm)
            return
        if result.cancelled:
            self._set_scan_status("Full load cancelled; the scan stays in preview.")
            self._push_load_state()
            self._refresh_roi_full_messages()
            return
        if result.error or result.info is None:
            self._set_scan_status(f"Full load failed: {result.error or 'no result'}")
            self._push_load_state()
            self._refresh_roi_full_messages()
            return
        try:
            self._adopt_full(result.info)
        except Exception as exc:
            self._set_scan_status(f"Full load failed: {exc}")
            self._push_load_state()
            self._refresh_roi_full_messages()
            return
        self._load_notice = ""
        self._set_scan_status(f"Full load finished: {int(result.info.get('frames', 0))} frames.")
        self._push_load_state()
        self._after_full_load()

    def _ask_full_load(self, confirm: LoadVolumeResult) -> None:
        """A hook reconstruction over the memory limits: ask, then go on or stay in preview."""
        total_bytes = int(confirm.estimated_bytes or 0) + int(getattr(confirm, "held_bytes", 0) or 0)
        estimated_mb = float(total_bytes) / (1024 * 1024)
        limit_mb = float(confirm.limit_bytes or 0) / (1024 * 1024)
        ask = getattr(self._view, "confirm_large_load", None)
        proceed = False
        if callable(ask):
            try:
                if self._accepts_message(ask):
                    proceed = bool(ask(estimated_mb, limit_mb, message=self._large_load_message(confirm)))
                else:
                    proceed = bool(ask(estimated_mb, limit_mb))
            except Exception:
                proceed = False
        if proceed:
            self._memory_confirmed.add(self._memory_choice_key())
            self.start_full_load()
            return
        self._set_scan_status("Full load cancelled: over the memory limit; the scan stays in preview.")
        self._push_load_state()
        self._refresh_roi_full_messages()

    def _after_full_load(self) -> None:
        """Features that waited for the frames now run on the memmap."""
        self._label_full_requested = False
        if self._viewer_raw_volume is None:
            # a hook without preview: nothing was shown yet; the first frame comes from the held result
            self._request_viewer_volume()
            return
        if self._timecourse_plot is not None and self._timecourse_window is not None:
            try:
                self._update_timecourse_plot()
            except Exception:
                logger.debug("Timecourse refresh failed", exc_info=True)
        try:
            self._sync_roi()
        except Exception:
            logger.debug("ROI refresh failed", exc_info=True)
        self._refresh_labels_tab()
        self._render_viewer_views()

    def _request_full_viewer_volume(self) -> None:
        if self._derived_name is not None:
            return
        self._viewer_asked = (None, None)
        if self.state.dataset.path is None:
            return
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return
        if self._memory_choice_key(False) in self._memory_declined:
            return
        job_id = f"viewer-full-{dt.datetime.now().timestamp()}"
        self._viewer_job_id = job_id
        self._viewer_asked = (job_id, self._selected_at())
        self.__dict__.setdefault("_asked_jobs", set()).add(job_id)
        req = LoadVolumeRequest(
            job_id=job_id,
            path=str(self.state.dataset.path),
            scan_id=int(sid),
            reco_id=int(rid),
            frame_start=None,
            frame_count=None,
            hook_name=None,
            hook_args=None,
            slicepack_index=self.state.viewer.slicepack_index,
            space=self.state.viewer.space,
            subject_type=self.state.viewer.subject_type if self.state.viewer.space == "subject_ras" else None,
            subject_pose=self.state.viewer.subject_pose if self.state.viewer.space == "subject_ras" else None,
            flip_x=self.state.viewer.flip_x,
            flip_y=self.state.viewer.flip_y,
            flip_z=self.state.viewer.flip_z,
            **self._memory_request_fields(False),
        )
        self._set_scan_status("Loading full volume...")
        self._worker.submit(req)

    def _update_subject_summary(self) -> None:
        if self._view is None:
            return
        info = self.dataset.study_info()
        study_id = _lookup_nested(info, ("Study", "ID"))
        subject_id = _lookup_nested(info, ("Subject", "ID"))
        study_date = _lookup_nested(info, ("Study", "Date"))
        summary_study_id = _format_value(study_id) if study_id not in (None, "") else "None"
        summary_subject_id = _format_value(subject_id) if subject_id not in (None, "") else "None"
        summary_study_date = _format_study_date(study_date) or "None"
        self._view.set_subject_summary(
            study_id=summary_study_id,
            subject_id=summary_subject_id,
            study_date=summary_study_date,
        )

    def _default_hook_enabled(self) -> bool:
        """Apply starts OFF; ``viewer.hook.auto_apply`` turns it on for a scan with a usable hook."""
        if not self._viewer_hook_name:
            return False
        hook_cfg = load_viewer_config().get("hook")
        if not isinstance(hook_cfg, dict) or hook_cfg.get("auto_apply") is not True:
            return False
        try:
            brkapi.hook.resolve_hook(self._viewer_hook_name)
        except Exception as exc:
            logger.warning("Viewer hook resolve failed: %s", exc)
            return False
        return True

    def _reset_viewer_hook_state(self) -> None:
        self._viewer_hook_locked = False
        self.state.viewer.hook_locked = False
        self._viewer_hook_enabled = self._default_hook_enabled()
        if self._view is not None:
            self._view.set_viewer_hook_state(
                self._viewer_hook_name or "None",
                self._viewer_hook_enabled,
                self._viewer_hook_args,
                allow_toggle=True,
            )

    def _clear_timecourse(self) -> None:
        """Forget the last timecourse answer and any pending request (nothing on disk); the ROIs wait."""
        self._reset_voxel_timecourse()
        self._park_rois()
        self._remove_labels_tab()

    def _reset_voxel_timecourse(self) -> None:
        self._timecourse_job_id = None
        self._timecourse_pending = None
        self._timecourse_series = None
        self._timecourse_frames = 0

    def _clear_frame_cache(self) -> None:
        self._frame_cache.clear()
        self._pending_frame_requests = {}
        if self._view is not None and self._frame_request_after_id:
            try:
                _after_cancel = getattr(self._view, "after_cancel", None)
                if _after_cancel:
                    _after_cancel(self._frame_request_after_id)
            except Exception:
                pass
        self._frame_request_after_id = None

    def _schedule_frame_request(self) -> None:
        if self._view is None:
            self._request_viewer_volume()
            return
        if self._frame_request_after_id:
            try:
                _after_cancel = getattr(self._view, "after_cancel", None)
                if _after_cancel:
                    _after_cancel(self._frame_request_after_id)
                    debug_log.event("frame-request", "cancelled")
            except Exception:
                pass
        _after = getattr(self._view, "after", None)
        if _after is None:
            return
        self._frame_request_after_id = _after(120, self._flush_frame_request)
        debug_log.event("frame-request", "armed delay_ms=120")

    def _flush_frame_request(self) -> None:
        self._frame_request_after_id = None
        debug_log.event("frame-request", "fired")
        self._request_viewer_volume()

    def _apply_cached_frame(self, frame_index: int) -> bool:
        if frame_index not in self._frame_cache:
            return False
        entry = self._frame_cache.pop(frame_index)
        self._frame_cache[frame_index] = entry
        self._viewer_volume_pick = (int(frame_index),)  # no frame cache with frame groups
        self._viewer_volume = entry.get("volume")
        self._viewer_raw_volume = entry.get("raw")
        self._viewer_raw_affine = entry.get("affine")
        self._viewer_shape = entry.get("shape")
        self._viewer_frames = entry.get("frames", self._viewer_frames)
        self._frames_available = entry.get("frames_available", self._frames_available)
        self._viewer_slicepacks = entry.get("slicepacks", self._viewer_slicepacks)
        self._viewer_res = entry.get("res", self._viewer_res)
        self._update_viewer_indices_from_shape()
        self._render_viewer_views()
        return True

    def _refresh_hook_state_for_scan(self, scan_id: int) -> None:
        hook_name = self.dataset.get_converter_hook_name(scan_id)
        logger.debug("Hook state for scan %s: name=%s", scan_id, hook_name)
        if hook_name:
            self._viewer_hook_name = hook_name
        else:
            self._viewer_hook_name = None
        self._viewer_hook_enabled = self._default_hook_enabled()
        self._viewer_hook_args = self._hook_args_by_name.get(self._viewer_hook_name or "", None)
        if self._view is not None:
            self._view.set_viewer_hook_state(
                self._viewer_hook_name or "None",
                self._viewer_hook_enabled,
                self._viewer_hook_args,
                allow_toggle=not self._viewer_hook_locked,
            )
            convert_enabled = self._viewer_hook_enabled and bool(self._viewer_hook_name)
            self._view.set_convert_hook_state(self._viewer_hook_name or "None", convert_enabled, self._viewer_hook_args)
            self._view.refresh_addons()

    def _refresh_convert_layout(self) -> None:
        if self._view is None:
            return
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or self.state.dataset.path is None:
            self._convert_layout_cache_key = None
            self._view.set_convert_layout_fields(
                rule="",
                info_spec="",
                metadata_spec="",
                context_map="",
                template="",
                slicepack_suffix=brkapi.config.output_slicepack_suffix(root=None),
            )
            self._view.set_convert_layout_keys([])
            return
        template, _, context_map = self._resolve_layout_sources(
            layout_source=self._convert_layout_source,
            layout_auto=self._convert_layout_auto,
            layout_template=self._convert_layout_template,
        )
        base_key = (
            int(sid),
            int(rid) if rid is not None else None,
            self._convert_layout_source,
            bool(self._convert_layout_auto),
            self._convert_layout_template,
            context_map,
        )
        if self._convert_layout_cache_key == base_key:
            return
        slicepack_suffix = brkapi.config.output_slicepack_suffix(root=None)
        rule_path, rule_name = self.resolve_addon_rule_file("info_spec")
        info_spec_path = self.resolve_addon_spec("info_spec")
        metadata_spec_path = self.resolve_addon_spec("metadata_spec")
        self._convert_layout_cache_key = base_key
        rule_label = rule_name or ""
        info_label = self._display_spec_path(info_spec_path, default_label="Default")
        meta_label = self._display_spec_path(metadata_spec_path, default_label="")
        context_label = self._display_context_map_path(context_map)
        self._view.set_convert_layout_fields(
            rule=rule_label,
            info_spec=info_label,
            metadata_spec=meta_label,
            context_map=context_label,
            template=template,
            slicepack_suffix=slicepack_suffix,
        )
        keys: list[str] = []
        try:
            info = self.dataset.layout_info(
                int(sid),
                int(rid) if rid is not None else None,
                context_map=context_map,
                info_spec=info_spec_path or None,
                metadata_spec=metadata_spec_path or None,
            )
            if info:
                base_keys = set(_flatten_keys(info))
                base_keys |= {"scan_id", "reco_id", "Counter"}
                keys = sorted(_filter_layout_keys(base_keys))
        except Exception:
            keys = []
        self._view.set_convert_layout_keys(keys)

    def _display_spec_path(self, path: Optional[str], *, default_label: str) -> str:
        if not path:
            return default_label
        try:
            installed = brkapi.addon_manager.list_installed(root=None)
        except Exception:
            installed = {}
        specs = installed.get("specs", []) if isinstance(installed, dict) else []
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            file_name = str(spec.get("file") or "").strip()
            name = str(spec.get("name") or "").strip()
            kind = str(spec.get("category") or spec.get("kind") or "").strip()
            spec_path = None
            if file_name:
                spec_path = brkapi.addon_manager.resolve_spec_reference(file_name, category=kind or None, root=None)
            if spec_path is None and name:
                spec_path = brkapi.addon_manager.resolve_spec_reference(name, category=kind or None, root=None)
            if spec_path and str(spec_path) == str(path):
                return file_name or Path(spec_path).name
        return Path(path).name

    def _display_context_map_path(self, path: Optional[str]) -> str:
        if not path:
            return ""
        try:
            return Path(path).name
        except Exception:
            return str(path)

    def _resolve_layout_sources(
        self,
        *,
        layout_source: str,
        layout_auto: bool,
        layout_template: str,
        context_map: Optional[str] = None,
    ) -> tuple[str, Optional[list], Optional[str]]:
        layout_source = (layout_source or "").strip()
        layout_template = (layout_template or "").strip()
        config_template = brkapi.config.layout_template(root=None) or ""
        config_entries = brkapi.config.layout_entries(root=None)
        context_map = context_map or self._context_map_path
        template = ""
        entries = None

        def _resolve_context_layout() -> tuple[str, Optional[list]]:
            # brkraw 0.6 context maps carry only __meta__.layout_template (no layout_entries)
            if not context_map:
                return "", None
            try:
                meta = self.dataset.context_map_meta(context_map)
            except Exception:
                return "", None
            map_template = meta.get("layout_template")
            if isinstance(map_template, str) and map_template.strip():
                return map_template.strip(), None
            return "", None

        if layout_auto:
            if context_map:
                template, entries = _resolve_context_layout()
            if not template and not entries:
                template = config_template
                entries = config_entries if not template else None
        else:
            if layout_source == "GUI template":
                template = layout_template
                entries = None
                context_map = None
            elif layout_source == "Context map":
                template, entries = _resolve_context_layout()
                if not template and not entries:
                    template = config_template
                    entries = config_entries if not template else None
                    context_map = None
            else:
                template = config_template
                entries = config_entries if not template else None
                context_map = None

        return template or "", entries, context_map

    def on_convert_layout_change(self, layout_source: str, layout_auto: bool, layout_template: str) -> None:
        self._convert_layout_source = (layout_source or "").strip() or "Config"
        self._convert_layout_auto = bool(layout_auto)
        self._convert_layout_template = layout_template or ""
        self._refresh_convert_layout()

    def _sync_view(self) -> None:
        if self._view is None:
            return

        logger.debug("Sync view (selected scan=%s reco=%s)", self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id)
        self._view.set_dataset_path(self.state.dataset.path)
        self._view.set_scan_list(self.dataset.scan_rows() or self.dataset.scan_entries())

        if self.state.dataset.selected_scan_id is None:
            self._view.set_reco_list([])
        else:
            sid_now = self.state.dataset.selected_scan_id
            self._view.set_reco_list(self.dataset.reco_rows(sid_now) or self.dataset.reco_entries(sid_now))

        self._view.set_scan_selected(self.state.dataset.selected_scan_id)
        self._view.set_reco_selected(self.state.dataset.selected_reco_id)

        if self.state.dataset.is_open and self.state.dataset.path:
            self._view.set_status(f"Dataset open: {self.state.dataset.path}")
        else:
            self._view.set_status("No dataset open.")
        self._apply_tabs_state()

        # Avoid refreshing hook state here; selection handlers take care of it.

    # ----- UI actions -----

    # ----- external image mode (an extension's temporary NIfTI) -----

    @property
    def external_mode(self) -> bool:
        return self._external_name is not None

    def _apply_tabs_state(self) -> None:
        if self._view is None:
            return
        if self._external_name is not None:
            self._view.set_tabs_enabled(False, external=True)
        else:
            self._view.set_tabs_enabled(bool(self.state.dataset.is_open and self.state.dataset.path))

    def _refuse_external(self, what: str) -> None:
        """Raise ValueError when an action that writes results is asked for in external mode."""
        if self._external_name is not None:
            raise ValueError(
                f"{what}: refused, the shown image is an external image ({self._external_name!r}, read-only, "
                "not saved); close it first (viewer_api.close_external())"
            )

    def _refresh_layer_list(self) -> None:
        """The Layers list (and the Crosshair card fed by it) after a change that draws nothing."""
        self._keep_mark()
        refresh = getattr(self._view, "refresh_viewer_layers", None)
        if callable(refresh):
            refresh()

    def _clear_all_layers(self) -> None:
        for lid in reversed(self._layers.ids()):
            try:
                self._layers.remove(lid, release=False)  # all of them go
            except Exception:
                logger.debug("Layer removal failed", exc_info=True)
            self._drop_layer_data(lid)
        self._refresh_layer_list()

    def _drop_study_layers(self) -> None:
        """The study goes: every listed layer with its memory (one ``layer_removed`` each), and those on the way."""
        self._sl_jobs = None  # a late answer is released, not added over the next study
        self._layer_turn_from = None
        self._nifti_pending().clear()
        self._clear_all_layers()
        self._refresh_labels_tab()

    def _check_array_input(self, data: Any, affine: Any, name: Any, tr: Any) -> tuple:
        """Validate an extension image (3D or 4D numeric array, 4x4 affine, name, tr) -> (name, arr, aff, tr)."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"name: got {name!r}, expected a non-empty string")
        try:
            arr = np.array(data, copy=True)
        except Exception:
            raise ValueError(f"data: got {type(data).__name__}, expected a 3D or 4D numeric array") from None
        if arr.dtype.kind not in "biuf":
            raise ValueError(f"data: got dtype {arr.dtype}, expected a numeric array")
        if arr.ndim not in (3, 4):
            raise ValueError(f"data: got {arr.ndim} dimensions, expected 3 or 4 (x, y, z[, t])")
        if min(arr.shape) < 1:
            raise ValueError(f"data: got shape {arr.shape}, expected no empty axis")
        if arr.dtype.kind != "f":
            arr = arr.astype(np.float32)
        try:
            aff = np.array(affine, dtype=float, copy=True)
        except Exception:
            raise ValueError(f"affine: got {affine!r}, expected a 4x4 array") from None
        if aff.shape != (4, 4) or not np.all(np.isfinite(aff)):
            raise ValueError(f"affine: got shape {aff.shape}, expected a finite 4x4 array")
        if tr is not None:
            if isinstance(tr, bool) or not isinstance(tr, (int, float, np.integer, np.floating)) or not float(tr) > 0:
                raise ValueError(f"tr: got {tr!r}, expected None or a positive number (seconds)")
            tr = float(tr)
        return name, arr, aff, tr

    def open_external(self, data: Any, affine: Any, *, name: str, tr: Optional[float] = None,
                      keep_dataset: bool = False, keep_layers: bool = False) -> None:
        """Show ``data`` (3D or 4D) like a scan, read-only; see ``viewer_api.open_external``.

        ``keep_dataset`` (a NIfTI file of the tab): an open dataset stays open behind the image.
        ``keep_layers``: when browsing files the scan is already parked and the layers follow the new base."""
        name, arr, aff, tr = self._check_array_input(data, affine, name, tr)
        # keep_dataset: nothing to ask here (the scan's layers wait; a file that is left asks in close_external)
        if not keep_dataset and not self._confirm_drop_labels(waiting=self._dataset_open(), leaving=True):
            return
        began = time.perf_counter()
        debug_log.event("load", "external image start shape=%s", arr.shape)
        self._end_derived(restore=False)
        if not keep_dataset:
            self._scan_behind = None
        if self._external_name is not None:
            self.close_external(replaced=True)
        if keep_layers:
            self._stop_playback()
        elif self._dataset_open():
            if keep_dataset:
                self._park_study_view()
                self._step_off_scan()
            else:
                self.action_close_dataset(asked=True)
        self._clear_timecourse()
        self._clear_frame_cache()
        self._clear_viewer_volume()
        if not keep_layers:
            self._clear_all_layers()
        if not keep_dataset:  # an array has no file (keep_dataset is a NIfTI file of the tab)
            self._nifti_current = None
        self._external_name = name.strip()
        self._external_tr = tr
        frames = int(arr.shape[3]) if arr.ndim == 4 else 1
        self._viewer_raw_volume = arr
        self._viewer_volume_at = None
        self._viewer_volume_pick = None
        self._viewer_raw_affine = aff
        shown = cast(np.ndarray, self._reorient_viewer_volume())
        self._viewer_slicepacks = 1
        self._viewer_frames = frames
        self._frames_available = None
        self._viewer_volume = shown
        self._viewer_shape = shown.shape
        self.state.viewer.slicepack_index = 0
        self.state.viewer.frame_index = 0
        self._reset_viewer_indices_from_shape(center=True)
        self._center_note = None
        self._render_viewer_views()
        self._apply_tabs_state()
        if self._view is not None:
            self._view.set_viewer_controls_enabled(True)
            note = f" | {self._center_note}" if self._center_note else ""
            wait = self._waiting_scan_text()
            note += f" | {wait}" if wait else ""
            problem = self._tile_problem or self._ul_problem
            if problem:
                note += f" | {problem}"
            self._view.set_status(f"External image: {self._external_name} (read-only, not saved){note}")
            try:
                self._view.select_tab("Viewer")
            except Exception:
                logger.debug("Viewer tab selection failed", exc_info=True)
        self._emit_viewer_event("viewer_ready", scan_id=None, reco_id=None, shape=tuple(shown.shape))
        debug_log.event("load", "external image end ms=%.1f", (time.perf_counter() - began) * 1000.0)
        self._emit_viewer_event("external_opened", name=self._external_name)

    def close_external(self, *, replaced: bool = False, keep_layers: bool = False) -> None:
        """Leave external mode: clear the image and re-enable the tabs (no-op outside the mode).

        ``replaced``: another file or a scan takes its place, so its ROIs wait. Without that and with no
        dataset open, the ROIs of shown files are deleted. When browsing files, ``keep_layers`` leaves
        the stack for the next image's normal grid and space checks."""
        if self._external_name is None or not self._confirm_drop_labels([] if keep_layers else None):
            return
        self._nifti_uncorrect()
        name = self._external_name
        behind, self._scan_behind = self._scan_behind, None
        dataset_open = self._dataset_open()
        self._end_derived(restore=False)
        self._clear_timecourse()
        self._clear_viewer_volume(status=None if dataset_open else "No dataset open.")
        if not keep_layers:
            self._clear_all_layers()
        self._external_name = None
        self._external_tr = None
        self._nifti_current = None
        self.state.viewer.frame_index = 0
        self._viewer_frames = 1
        if dataset_open:  # the scan list is as it was: only the tabs follow
            self._apply_tabs_state()
        else:
            self._sync_view()
        self._refresh_space_lock()
        if not replaced and not dataset_open:  # nothing left that could show them again
            self._drop_waiting_rois()
            self._publish_rois()
        self._emit_viewer_event("external_closed", name=name)
        if behind is not None:
            self._back_from_nifti(behind)
            if behind["scan"] is not None:
                self.action_select_scan(behind["scan"])

    # ----- derived image (shown instead of the scan image; the dataset stays) -----

    @property
    def derived_name(self) -> Optional[str]:
        return self._derived_name

    def _snapshot_scan_view(self) -> dict:
        st = self.state.viewer
        return {
            "volume": self._viewer_volume,
            "raw": self._viewer_raw_volume,
            "at": self._viewer_volume_at,
            "pick": self._viewer_volume_pick,
            "affine": self._viewer_raw_affine,
            "shape": self._viewer_shape,
            "frames": self._viewer_frames,
            "fg": self._fg,
            "flatten": st.flatten_frame_groups,
            "rgb": st.rgb_mode,
            "rgb_auto_for": getattr(self, "_rgb_auto_for", None),
            "fov": self._viewer_fov,
            "slicepacks": self._viewer_slicepacks,
            "frames_available": self._frames_available,
            "res": self._viewer_res,
            "cache": OrderedDict(self._frame_cache),
            "indices": (st.x_index, st.y_index, st.z_index, st.frame_index, st.slicepack_index),
            "extra": list(st.extra_indices or []),
        }

    def _grid_changed(self) -> None:
        self._emit_viewer_event("viewer_invalidated")
        try:
            self.overlays_api.reset_grid()
        except Exception:
            logger.warning("Overlay reset failed", exc_info=True)
        self._viewer_windows = {}
        self._viewer_windows_source = None

    def show_derived(self, data: Any, affine: Any, *, name: str, tr: Optional[float] = None) -> None:
        """Show ``data`` (3D or 4D) instead of the scan image; see ``viewer_api.show_derived``."""
        name, arr, aff, tr = self._check_array_input(data, affine, name, tr)
        if self._derived_name is None:
            if self._nifti_start is not None:  # Reorient... is for the file alone: its dialog goes, as by Cancel
                self.nifti_reorient_cancel()
            if self._viewer_volume is None:
                raise ValueError("show_derived: got no shown image, expected a shown scan or an external image")
            stale = self._layer_turn_from is not None and self._settle_space()
            self._derived_snap = self._snapshot_scan_view()
            if stale:
                self._derived_snap["volume"] = None  # asked for again when the derived image closes
        self._derived_seq += 1
        self._clear_timecourse()
        self._clear_frame_cache()
        self._grid_changed()
        self._derived_name = name
        self._derived_tr = tr
        st = self.state.viewer
        self._fg = None
        self._viewer_fov = None
        st.rgb_mode = False
        st.extra_indices = []
        st.frame_index = min(max(st.frame_index, 0), arr.shape[3] - 1) if arr.ndim == 4 else 0
        self._viewer_raw_volume = arr
        self._viewer_volume_at = None
        self._viewer_volume_pick = None
        self._viewer_raw_affine = aff
        shown = cast(np.ndarray, self._reorient_viewer_volume())
        self._viewer_slicepacks = 1
        self._viewer_frames = int(arr.shape[3]) if arr.ndim == 4 else 1
        self._frames_available = None
        self._viewer_volume = shown
        self._viewer_shape = shown.shape
        st.slicepack_index = 0
        self._update_viewer_indices_from_shape()
        self._render_viewer_views()
        if self._view is not None:
            self._view.set_viewer_controls_enabled(True)
            self._view.set_status(f"{name} (derived)")
        self._emit_viewer_event("viewer_ready", scan_id=self.state.dataset.selected_scan_id,
                                reco_id=self.state.dataset.selected_reco_id, shape=tuple(shown.shape))
        self._refresh_space_lock()
        self._emit_viewer_event("derived_shown", name=name)

    def _end_derived(self, *, restore: bool) -> Optional[str]:
        """Forget the derived image; with ``restore`` put the scan view back. Returns its name."""
        if self._derived_name is None:
            return None
        name = self._derived_name
        snap = self._derived_snap or {}
        self._derived_name = None
        self._derived_tr = None
        self._derived_snap = None
        self._clear_timecourse()
        self._clear_frame_cache()
        if restore:
            self._grid_changed()
            st = self.state.viewer
            # Restore the scan selectors before a possible worker request builds its frame-group index.
            self._fg = snap["fg"]
            st.flatten_frame_groups = snap["flatten"]
            st.rgb_mode = snap["rgb"]
            self._rgb_auto_for = snap["rgb_auto_for"]
            self._viewer_fov = snap["fov"]
            self._viewer_volume = snap["volume"]
            self._viewer_raw_volume = snap["raw"]
            self._viewer_volume_at = snap["at"]
            self._viewer_volume_pick = snap["pick"]
            self._viewer_raw_affine = snap["affine"]
            self._viewer_shape = snap["shape"]
            self._viewer_frames = snap["frames"]
            self._viewer_slicepacks = snap["slicepacks"]
            self._frames_available = snap["frames_available"]
            self._viewer_res = snap["res"]
            self._frame_cache = snap["cache"]
            st.x_index, st.y_index, st.z_index, st.frame_index, st.slicepack_index = snap["indices"]
            st.extra_indices = list(snap["extra"])
            self._update_viewer_indices_from_shape()
            at = self._viewer_volume_at
            if self._viewer_volume is None or (at is not None and at[2] != int(st.slicepack_index or 0)):
                self._request_viewer_volume()
            elif self._holds_other_frame():
                self._show_selected_frame(immediate=True)  # saved between a slider move and its load
            else:
                self._render_viewer_views()
            if self._view is not None and self._viewer_volume is not None:
                if self._external_name is not None:
                    self._view.set_status(f"External image: {self._external_name} (read-only, not saved)")
                else:
                    self._view.set_status("Derived image closed.")
        self._refresh_space_lock()
        self._emit_viewer_event("derived_closed", name=name)
        return name

    def close_derived(self) -> None:
        """Back to the scan image (no-op when no derived image is shown)."""
        self._end_derived(restore=True)

    def action_open_dataset(self, path: Path) -> bool:
        """Open a study; False when unsaved labels kept the present one."""
        if not self._confirm_drop_labels(waiting=True, leaving=True):
            self._restore_path_entry()
            return False
        began = time.perf_counter()
        self._keep_opening = True
        try:
            self._action_open_dataset_now(path)
            return True
        finally:
            self._keep_opening = False
            self._keep_say()
            debug_log.event("dataset", "open end ms=%.1f", (time.perf_counter() - began) * 1000.0)

    def _action_open_dataset_now(self, path: Path) -> None:
        debug_log.event("dataset", "open start")
        old_path = self.state.dataset.path
        was_open = self._dataset_open()
        # the same folder or archive again is not another study: the listed layers stay
        another = was_open and (old_path is None or Path(old_path).resolve() != Path(path).resolve())
        # first of all: when it cannot be opened, the present study stays as it is, with its layers, ROIs and underlay
        summary = self.dataset.open_dataset(path)
        self._keep_leave()  # before anything of the study before is dropped
        if another or not was_open:
            self._set_pose_hand(None)
            self._subject_fresh = True
        behind, self._scan_behind = self._scan_behind, None  # the scan behind a shown NIfTI goes with its dataset
        # before anything tells a listener: the state names the new study and no scan of the one before
        self.state.dataset.path = summary.path
        self.state.dataset.is_open = True
        self.state.dataset.selected_scan_id = None
        self.state.dataset.selected_reco_id = None
        self._reco_back = None
        self.__dict__["_volume_tr_cache"] = {}
        self._abandon_study_jobs()
        if another:
            self._sl_jobs = None  # image layers on the way are of the study before
            self._center_tag_of = None  # read again: the scan numbers in it are of the study before
            self._center_unlinked = None
        if old_path and str(old_path) != str(path):
            self._send_reload(old_path)
        self._send_reload(path)
        self._reset_underlay()  # first: its scan number is of the study before
        self._end_derived(restore=False)
        if self._external_name is not None:
            self.close_external(replaced=True)
        if behind is not None:
            self._back_from_nifti(behind, unpark=False)  # what waits with that scan is discarded below
            self._reco_back = None
        show_scans = getattr(self._view, "show_scan_tab", None)
        if callable(show_scans):
            show_scans()
        if was_open:  # a dataset was open: what waited goes (without one, a file's ROIs wait for the next file)
            self._discard_waiting()
        if another:
            self._clear_timecourse()
            self._clear_viewer_volume(status=None)  # first: nothing is drawn while the layers go
            self._drop_study_layers()
        self._forget_memory_choices()
        self._reset_viewer_hook_state()
        self._clear_timecourse()
        self._clear_frame_cache()
        self._convert_layout_cache_key = None

        if self._view is not None:
            self._view.set_status(f"Opened: {summary.path}")
        self._sync_view()
        self._update_params_summary()
        self._update_subject_summary()
        self._keep_open(summary.path)
        scan_entries = self.dataset.scan_entries()
        if scan_entries:
            # The study list and tree are drawn first; the first scan's image is requested from the
            # worker. A failure of the first scan never blocks the opened study.
            try:
                if self._view is not None and hasattr(self._view, "update_idletasks"):
                    self._view.update_idletasks()
            except Exception:
                pass
            try:
                self.action_select_scan(self._keep_first_scan(scan_entries))
            except Exception as exc:
                logger.warning("First scan could not be shown: %s", exc)
                if self._view is not None:
                    self._view.set_status(f"Opened: {summary.path} (first scan not shown: {exc})")
        else:
            self._clear_viewer_volume(status="No image loaded.")

    def action_close_dataset(self, *, asked: bool = False) -> None:
        """``asked``: the step this is part of has asked about unsaved labels already."""
        if self._scan_behind is not None:
            if self._confirm_drop_labels([], waiting=True, leaving=True):  # the shown file and its layers stay
                self._close_dataset_behind_nifti()
            return
        if not asked and not self._confirm_drop_labels(waiting=True, leaving=True):
            return
        self._keep_leave()
        self._set_pose_hand(None)
        self._end_derived(restore=False)
        self._reset_underlay()
        self.dataset.close_dataset()
        self._abandon_study_jobs()
        self._discard_waiting()
        self.__dict__["_volume_tr_cache"] = {}
        self._convert_layout_cache_key = None
        self.state.dataset.path = None
        self.state.dataset.is_open = False
        self.state.dataset.selected_scan_id = None
        self.state.dataset.selected_reco_id = None
        self._viewer_hook_enabled = False
        self._viewer_hook_name = None
        self._viewer_hook_args = None
        self._viewer_hook_locked = False
        self.state.viewer.hook_locked = False
        self._clear_timecourse()
        self._clear_viewer_volume(status="No dataset open.")
        if self._external_name is None:  # a shown file keeps its own layers
            self._drop_study_layers()
        self._sync_view()
        self._update_params_summary()
        self._update_subject_summary()
        if self._view is not None:
            self._view.set_viewer_hook_state("None", False, None, allow_toggle=True)
            self._view.set_convert_hook_state("None", False, None)

    def _close_dataset_behind_nifti(self) -> None:
        """Close the dataset while a NIfTI is shown over it: the image and its layers stay."""
        self._keep_leave()
        self._set_pose_hand(None)
        self._scan_behind = None
        if self._ul_file is None:
            self._reset_underlay(render=True)  # a scan of this dataset
        self.dataset.close_dataset()
        self._abandon_study_jobs()
        self._sl_jobs = None  # an image layer still loading from a scan of this study is not added
        self._discard_waiting(keep_shown=True)
        self.__dict__["_volume_tr_cache"] = {}
        self._convert_layout_cache_key = None
        self.state.dataset.path = None
        self.state.dataset.is_open = False
        if self._view is not None:
            self._view.set_dataset_path(Path(self._nifti_root) if self._nifti_root else None)
            self._view.set_scan_list([])
            self._view.set_reco_list([])
        self._apply_tabs_state()
        self._update_params_summary()
        self._update_subject_summary()

    def action_select_scan(self, scan_id: int) -> None:
        logger.debug("Select scan: %s", scan_id)
        if self._scan_behind is not None and not self._leave_shown_nifti():
            return
        back, self._reco_back = self._reco_back, None
        self._stop_playback()
        self._end_derived(restore=False)
        self._settle_space()
        self.state.dataset.selected_scan_id = int(scan_id)
        self.state.dataset.selected_reco_id = None
        self._memory_declined.clear()
        self._reset_viewer_hook_state()
        self._clear_timecourse()
        self._clear_viewer_volume(status="No image loaded.")
        self.dataset.materialize_scan(int(scan_id))
        self._set_scan_status(f"Selected scan: {scan_id}")
        # Avoid full _sync_view to prevent redundant scan list rebuilds.
        if self._view is not None:
            self._view.set_scan_selected(int(scan_id))
            self._view.set_reco_list(self.dataset.reco_rows(int(scan_id)) or self.dataset.reco_entries(int(scan_id)))
            self._view.set_reco_selected(None)
        self._update_params_summary()
        self._update_subject_summary()
        self._refresh_hook_state_for_scan(int(scan_id))
        self._refresh_convert_layout()
        reco_entries = self.dataset.reco_entries(int(scan_id))
        if reco_entries:
            reco_id = reco_entries[0][0]
            if back is not None and back[0] == int(scan_id) and back[1] in [r for r, _ in reco_entries]:
                reco_id = back[1]  # back from a shown NIfTI: the reco that was open
            self.action_select_reco(reco_id)
        else:
            self._set_scan_status(f"Scan {scan_id} has no image.")
            self._emit_viewer_event("scan_changed", scan_id=int(scan_id), reco_id=None)
        self._keep_mark()

    def action_select_reco(self, reco_id: int) -> None:
        logger.debug("Select reco: %s", reco_id)
        if self._scan_behind is not None:  # a NIfTI is shown over the dataset: its scan comes back first
            sid = self._scan_behind["scan"]
            if sid is None:
                return
            self.action_select_scan(sid)
            if self.state.dataset.selected_scan_id != sid:  # canceled at the unsaved-labels question
                return
        self._stop_playback()
        self._end_derived(restore=False)
        if self._settle_space():  # the volume still shown is of the old space
            self._clear_viewer_volume(status="No image loaded.")
        self.state.dataset.selected_reco_id = int(reco_id)
        self._memory_declined.clear()
        self._reset_viewer_hook_state()
        self._clear_timecourse()
        self._clear_frame_cache()
        self._reset_load_state()
        self.state.viewer.frame_index = 0  # opening a scan shows frame 0 (the preview)
        back = self._returning_view()
        if back is None:
            self._return_view = None
        else:  # the scan that waited behind a shown file: where it was
            self.state.viewer.slicepack_index = back["slicepack"]
        self._set_scan_status(f"Selected scan {self.state.dataset.selected_scan_id} reco {reco_id}")
        self._take_subject_of_reco()
        if self._view is not None:
            self._view.set_reco_selected(int(reco_id))
        self._update_params_summary()
        self._update_subject_summary()
        self._refresh_convert_layout()
        self._request_viewer_volume()
        self._keep_mark()
        self._emit_viewer_event("scan_changed", scan_id=self.state.dataset.selected_scan_id, reco_id=int(reco_id))

    # ----- MainWindow callback handlers -----

    def on_select_scan(self, scan_id: int) -> None:
        self.action_select_scan(scan_id)

    def on_select_reco(self, reco_id: int) -> None:
        self.action_select_reco(reco_id)

    def on_open_folder(self) -> None:
        if self._view is None:
            return
        path = self._view.prompt_open_folder()
        if path:
            self.action_open_dataset(path)

    def on_open_archive(self) -> None:
        if self._view is None:
            return
        path = self._view.prompt_open_archive()
        if path:
            self.action_open_dataset(path)

    def _forget_read_values(self) -> None:
        """Reload: what was read or answered for a scan number is read again (a scan may have grown)."""
        self.__dict__["_volume_tr_cache"] = {}
        self.__dict__.pop("_roi_link_cache", None)
        for name in ("_memory_confirmed", "_memory_declined"):
            self.__dict__.get(name, set()).clear()
        self._abandon_study_jobs()
        # the underlay of a scan (also one that waits behind a file) is requested again with the next picture
        if getattr(self, "_ul_file", None) is None and getattr(self, "_ul_choice", None) is not None:
            self._underlay = self._ul_job = self._ul_job_key = self._ul_grid = self._ul_cursor = None
        parked = None if self._park is None else self._park.get("underlay")
        if parked is not None and parked["_ul_file"] is None:
            parked["_underlay"] = None

    def on_refresh(self) -> None:
        self._end_derived(restore=False)
        current_tab = None
        if self._view is not None:
            try:
                current_tab = self._view.get_selected_tab()
            except Exception:
                current_tab = None
        current_path = self.state.dataset.path
        current_scan = self.state.dataset.selected_scan_id
        current_reco = self.state.dataset.selected_reco_id

        cfg = load_viewer_config()
        self.state.settings.worker_popup = bool(cfg.get("worker", {}).get("popup", True))
        self._apply_memory_config(cfg)

        if current_path:
            self._send_reload(current_path)
            try:
                summary = self.dataset.open_dataset(current_path)
                self._forget_read_values()
                self.state.dataset.path = summary.path
                self.state.dataset.is_open = True
            except Exception as exc:
                if self._view is not None:
                    self._view.set_status(f"Refresh failed: {exc}")
                return
        self._convert_layout_cache_key = None
        self._sync_view()
        if self._view is not None:
            self._view.refresh_addons()
        if current_path and current_scan is not None:
            try:
                self.action_select_scan(int(current_scan))
                if current_reco is not None:
                    self.action_select_reco(int(current_reco))
            except Exception:
                pass
        if self._view is not None and current_tab:
            try:
                self._view.select_tab(current_tab)
            except Exception:
                pass
        if self._view is not None:
            self._view.set_status("Refreshed.")

    def on_close(self) -> None:
        self._keep_leave(closing=True)  # while nothing is destroyed yet
        with self._main_lock:
            self._main_closed = True
            self._release_main_calls()
        self._check_disk_cache_on_exit()

    def _check_disk_cache_on_exit(self) -> None:
        try:
            import tkinter as tk
            from pathlib import Path
            from tkinter import messagebox

            from brkraw.core import cache as cache_core

            cache_path = resolve_cache_dir()

            found = cache_check.check_on_exit(cache_path)
            if found is None:
                return
            total_size, count = found
            if total_size <= 0:
                return

            unit = "B"
            size_val = float(total_size)
            for u in ["B", "KB", "MB", "GB", "TB"]:
                unit = u
                if size_val < 1024:
                    break
                size_val /= 1024
            size_str = f"{size_val:.2f} {unit}"

            parent = None
            try:
                if self._view is not None and hasattr(self._view, "winfo_toplevel"):
                    parent = self._view.winfo_toplevel()
            except Exception:
                parent = None
            parent = cast(tk.Misc, parent)
            if messagebox.askyesno(
                "Clear Cache",
                f"Disk cache at:\n{cache_path}\n\nSize: {size_str} ({count} files)\n\nClear this cache?",
                parent= parent,
            ):
                cache_core.clear(path=cache_path)
                messagebox.showinfo("Cache Cleared", f"Cleared cache at {cache_path}", parent=parent)

        except Exception as exc:
            logger.warning("Failed to check/clear disk cache: %s", exc)

    def on_tab_built(self, title: str) -> None:
        if title != "Viewer":
            return
        if self._viewer_volume is not None:
            self._schedule_viewer_render(0)
            self._schedule_viewer_render(120)
            return
        if (
            self.state.dataset.path is not None
            and self.state.dataset.selected_scan_id is not None
            and self.state.dataset.selected_reco_id is not None
        ):
            self._request_viewer_volume()

    def on_extensions_changed(self) -> None:
        view = self._view
        if view is not None and hasattr(view, "reload_extensions"):
            view.reload_extensions()

    def on_select_tab(self, title: str) -> None:
        view = self._view
        if view is not None and hasattr(view, "select_tab"):
            view.select_tab(title)

    def on_tab_detached(self, title: str) -> None:
        if title != "Viewer":
            return
        if self._viewer_volume is not None:
            self._schedule_viewer_render(0)
            self._schedule_viewer_render(120)

    def _schedule_viewer_render(self, delay_ms: int) -> None:
        if self._view is None:
            return
        try:
            delay = max(int(delay_ms), 0)
        except Exception:
            delay = 0
        debug_log.event("views", "render armed delay_ms=%d", delay)
        self._view.schedule_poll(self._render_viewer_views, delay)

    def on_open_registry(self) -> None:
        if self._view is not None:
            self._view.open_registry_window()

    def on_open_study_info(self) -> None:
        if self._view is not None:
            self._view.open_study_info(self.dataset.study_info())

    def on_param_search(self, scope: str, query: str) -> dict:
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return {"rows": [], "truncated": 0}
        return self.dataset.search_params(sid, rid, scope, query)

    def on_apply_addon_spec(self, category: str, spec_path: str) -> object:
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None:
            return {"error": "No scan selected", "category": category}
        if category != "info_spec" and rid is None:
            return {"error": "No reco selected", "category": category}
        result = self.dataset.apply_addon_spec(sid, rid, spec_path, category)
        if category in ("info_spec", "metadata_spec"):
            self.dataset.invalidate_rule_cache()
            self._convert_layout_cache_key = None
            self._refresh_convert_layout()
        return result

    def on_addon_context_map_change(self, path: Optional[str]) -> None:
        self._context_map_path = str(path) if path else None
        self._convert_layout_cache_key = None
        self._refresh_convert_layout()

    def resolve_addon_rule_file(self, category: str) -> tuple[Optional[str], Optional[str]]:
        sid = self.state.dataset.selected_scan_id
        if sid is None:
            return (None, None)
        return self.dataset.resolve_addon_rule_file(sid, category)

    def resolve_addon_spec(self, category: str) -> Optional[str]:
        sid = self.state.dataset.selected_scan_id
        if sid is None:
            return None
        return self.dataset.resolve_addon_spec(sid, category)

    def on_viewer_tile_step(self, plane: str, direction: int) -> bool:
        if self._viewer_volume is None:
            # Consume a late wheel event before it can index the missing scan or step the underlay.
            return True
        return super().on_viewer_tile_step(plane, direction)

    def on_viewer_axis_change(self, axis: str, value: int) -> None:
        st = self.state.viewer
        before = (st.x_index, st.y_index, st.z_index)
        if axis in ("x", "y", "z") and self._ul_active():
            self._ul_axis(axis, value)
        elif axis == "x":
            st.x_index = int(value)
        elif axis == "y":
            st.y_index = int(value)
        elif axis == "z":
            st.z_index = int(value)
        self._render_viewer_views()
        self._emit_crosshair(before)

    def _emit_crosshair(self, before: tuple) -> None:
        st = self.state.viewer
        now = (st.x_index, st.y_index, st.z_index)
        if now != before:
            self._emit_viewer_event("crosshair_changed", x=now[0], y=now[1], z=now[2])

    def on_viewer_frame_change(self, value: int, *, immediate: bool = False) -> None:
        """Show frame ``value``. ``immediate`` (playback) asks the worker at once instead of after the
        120 ms pause that lets a slider drag settle."""
        if self._viewer_volume is None and self._ul_active():
            return  # playback or a click on the previous timecourse must not replace the pending read
        if self._in_preview() and int(value) != 0:
            # preview: frame 0 only; another frame needs a Full load (the slider goes back)
            self.state.viewer.frame_index = 0
            self._notify_full_needed("Frame slider")
            self._render_viewer_views()
            return
        before_frame = self.state.viewer.frame_index
        self.state.viewer.frame_index = int(value)
        if self.state.viewer.frame_index != before_frame:
            self._emit_viewer_event("frame_changed", frame=self.state.viewer.frame_index)
        if self._timecourse_plot is not None:
            try:
                self._timecourse_plot.set_vline(float(self.state.viewer.frame_index))
            except Exception:
                pass
        for roi in self._rois.values():
            if roi["win"] is not None and not self._single_frame():
                try:
                    roi["win"].set_vline(float(self.state.viewer.frame_index))
                except Exception:
                    pass
        if self._rois:
            self._publish_rois()  # the list shows the mean of the shown frame
        self._show_selected_frame(immediate=immediate)

    def _frame_pick(self, frame: Optional[int] = None) -> tuple:
        """What one volume of the series is named by: its frame, or its frame-group indices."""
        f = int(self.state.viewer.frame_index if frame is None else frame)
        return self._fg_tuple(f) if self._fg is not None else (f,)

    def _holds_other_frame(self) -> bool:
        """True when the held volume is one volume of the series and not the selected one."""
        held, vol = self._viewer_volume_pick, self._viewer_volume
        if held is None or vol is None or np.ndim(vol) > 4 or (np.ndim(vol) == 4 and np.shape(vol)[3] > 1):
            return False
        now = self._frame_pick()
        return len(held) == len(now) and held != now

    def _show_selected_frame(self, *, immediate: bool) -> None:
        """Put the selected frame of the shown image on screen, from memory or by asking the worker."""
        # The same for a converter hook: the worker holds every frame of its result and
        # main shows the frame it was sent.
        if self._external_name is not None or self._derived_name is not None:
            self._render_viewer_views()  # the whole 4D array is held: no worker to ask
            return
        if self._viewer_hook_enabled and self.state.viewer.rgb_mode and self._viewer_frames == 3:
            self._render_viewer_views()  # color: main has the 3 channels, no frame to ask for
            return
        if self._is_lost_frame():
            self._show_lost_frame()  # nothing to read: the scan never acquired it
            return
        if self._fg is not None and np.ndim(self._viewer_volume) > 4:
            self._render_viewer_views()  # several frame groups, the whole series is held: pick the volume
            return
        if self._serve_full_frame(self.state.viewer.frame_index):
            return
        if self._apply_cached_frame(self.state.viewer.frame_index):
            return
        if immediate:
            self._request_viewer_volume()
            return
        self._schedule_frame_request()

    def on_viewer_hook_toggle(self, enabled: bool, hook_name: Optional[str]) -> None:
        self.close_derived()
        logger.debug("Viewer hook toggle: enabled=%s name=%s", enabled, hook_name)
        sid = self.state.dataset.selected_scan_id
        if sid is None:
            return
        name = hook_name or self._viewer_hook_name
        self._viewer_hook_name = name or None
        if not self._viewer_hook_name:
            self._viewer_hook_enabled = False
            if self._view is not None:
                self._view.set_viewer_hook_state("None", False, None, allow_toggle=not self._viewer_hook_locked)
            return
        if bool(enabled):
            try:
                brkapi.hook.resolve_hook(self._viewer_hook_name)
                self._viewer_hook_enabled = True
            except Exception as exc:
                logger.warning("Viewer hook resolve failed: %s", exc)
                self._viewer_hook_enabled = False
        else:
            self._viewer_hook_enabled = False
        if self._view is not None:
            self._view.set_viewer_hook_state(
                self._viewer_hook_name or "None",
                self._viewer_hook_enabled,
                self._viewer_hook_args,
                allow_toggle=not self._viewer_hook_locked,
            )
        self._clear_frame_cache()
        self._park_rois()
        self._ask_again_for_current_request()
        self._request_viewer_volume()

    def on_viewer_flip_change(self, axis: str, enabled: bool) -> None:
        self.close_derived()
        logger.debug("Viewer flip change: %s=%s", axis, enabled)
        st = self.state.viewer
        axis_norm = (axis or "").lower()
        # an answer on its way is of the old flips: with one, ask again instead of turning the held volume
        loading = self._layer_turn_from is not None or self._viewer_job_id in self._pending_frame_requests

        def flip() -> None:
            if axis_norm == "x":
                st.flip_x = bool(enabled)
            elif axis_norm == "y":
                st.flip_y = bool(enabled)
            elif axis_norm == "z":
                st.flip_z = bool(enabled)

        self._turn(flip)
        self._park_rois()
        self._clear_frame_cache()
        if self._viewer_raw_volume is not None and not loading:
            affine = None
            sid = self.state.dataset.selected_scan_id
            rid = self.state.dataset.selected_reco_id
            if sid is not None and rid is not None:
                from ..workers.convert_worker import _resolve_affine_for_space

                scan = self.dataset.get_scan(int(sid))
                if scan is not None:
                    selected_space = (self.state.viewer.space or "scanner").strip()
                    if selected_space not in {"raw", "scanner", "subject_ras"}:
                        selected_space = "scanner"
                    subject_type = self.state.viewer.subject_type if selected_space == "subject_ras" else None
                    subject_pose = self.state.viewer.subject_pose if selected_space == "subject_ras" else None
                    try:
                        affine = _resolve_affine_for_space(  # as the load worker resolves it
                            scan,
                            reco_id=int(rid),
                            space=selected_space,
                            subject_type=subject_type,
                            subject_pose=subject_pose,
                            flip_x=bool(self.state.viewer.flip_x),
                            flip_y=bool(self.state.viewer.flip_y),
                            flip_z=bool(self.state.viewer.flip_z),
                            hook_args=dict(self._viewer_hook_args or {}) if self._viewer_hook_enabled else {},
                        )
                    except Exception:
                        affine = None
            if isinstance(affine, tuple):
                idx = int(self.state.viewer.slicepack_index or 0)
                if idx < 0 or idx >= len(affine):
                    idx = 0
                affine = affine[idx]
            if affine is None:
                affine = self._viewer_raw_affine
            data = self._reorient_viewer_volume(affine=affine)
            data = cast(np.ndarray, data)
            if data is not None:
                # The affine after a flip equals the one after a reload with the same flip flags, so the
                # grid (positions in mm, layers) is that of the data now shown.
                self._viewer_raw_affine = affine
                self._viewer_volume = data
                self._viewer_shape = data.shape if hasattr(data, "shape") else None
                self._roi_after = None  # the flipped data is what is drawn now
                self._update_viewer_indices_from_shape()
                self._refresh_underlay()
                self._render_viewer_views()
                self._finish_turn()
                if self._convert_use_viewer_orientation:
                    self._sync_convert_orientation_from_viewer()
                return
        self._request_viewer_volume()

    def on_viewer_slicepack_change(self, value: int) -> None:
        if self._viewer_volume is None and self._ul_active():
            return  # the previous scan's slider may still report a change as it is hidden
        self.close_derived()
        if self._layer_turn_from is not None and self._settle_space():  # with the transform of the pack shown
            self._clear_viewer_volume(status="No image loaded.")
        self.state.viewer.slicepack_index = int(value)
        self._park_rois()
        self._clear_frame_cache()
        self._request_viewer_volume()

    def on_viewer_extra_dim_change(self, index: int, value: int) -> None:
        st = self.state.viewer
        if index < 0:
            return
        if len(st.extra_indices) <= index:
            st.extra_indices.extend([0] * (index + 1 - len(st.extra_indices)))
        st.extra_indices[index] = int(value)
        if self._fg is not None:
            if self._in_preview() and int(value) != 0:
                st.extra_indices[index] = 0  # preview: the first volume only; another one needs a Full load
                self._notify_full_needed("Frame group slider")
            elif np.ndim(self._viewer_volume) <= 4 and self._serve_full_frame(st.frame_index):
                return
        self._render_viewer_views()

    def viewer_axis_directions(self) -> Optional[list]:
        """``[(low, high)] * 3`` direction labels of the array axes of the shown scan (the mosaic's slices), or
        None without a usable affine."""
        try:
            if self._viewer_raw_affine is None:
                return None
            grid = self._display_grid()
            return None if grid is None else axis_direction_labels(grid.affine, grid.space)
        except Exception:
            return None

    def on_viewer_jump(self, x: int, y: int, z: int) -> None:
        st = self.state.viewer
        before = (st.x_index, st.y_index, st.z_index)
        if self._ul_active():
            self._ul_jump(int(x), int(y), int(z))  # render pixels of the underlay
        else:
            st.x_index = int(x)
            st.y_index = int(y)
            st.z_index = int(z)
        self._render_viewer_views()
        self._emit_crosshair(before)

    def roi_prefs(self) -> dict:
        """Saved ROI tool options (``viewer.ui.roi``: ``three_slices``)."""
        try:
            ui = load_viewer_config().get("ui", {})
            prefs = ui.get("roi", {}) if isinstance(ui, dict) else {}
        except Exception:
            return {}
        return dict(prefs) if isinstance(prefs, dict) else {}

    def roi_three_slices(self) -> bool:
        """The "±1 slice" checkbox: off at the first start, then the saved choice (``viewer.ui.roi``)."""
        if self._three_slices is None:
            self._three_slices = self.roi_prefs().get("three_slices") is True
        return bool(self._three_slices)

    def _drawn_thickness(self) -> int:
        return DRAWN_THICKNESS if self.roi_three_slices() else 1

    def on_viewer_roi_thickness(self, three: bool) -> None:
        """The "±1 slice" checkbox was clicked: the selected drawn ROI changes at once (same mask, color, id and
        tab); with none selected, or an empty "+" ROI, it only sets the thickness of the next drawing. Saved."""
        self._three_slices = bool(three)
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            roi_ui = ui.get("roi")
            roi_ui = dict(roi_ui) if isinstance(roi_ui, dict) else {}
            roi_ui["three_slices"] = bool(three)
            ui["roi"] = roi_ui
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:
            logger.warning("Could not save the ROI settings: %s", exc)
        roi = self._rois.get(self._active_roi_id) if self._active_roi_id is not None else None
        if roi is None or roi.get("mask") is None:
            return
        thickness = DRAWN_THICKNESS if three else 1
        if int(roi.get("thickness", 1)) == thickness:
            return
        if roi["job_id"] is not None:
            self._roi_jobs.pop(roi["job_id"], None)
        roi.update(thickness=thickness, series=None, pending=None, job_id=None)
        roi["n"] = self._roi_voxels(roi)
        self._request_roi(roi)  # a toggle alone starts no Full load (_roi_autoload is off)
        self._update_roi_plot(roi)
        self._publish_rois()
        self._render_viewer_views()
        self._set_roi_drawn_status(roi)
        self._emit_viewer_event("roi_changed", id=roi["id"])

    def on_viewer_roi_set(self, shape: str, geometry: Sequence[float], axis: int) -> None:
        """A ROI drag ended on the Viewer tab.

        The drag redraws the selected ROI. With none selected it draws the lowest-numbered ROI that "+" made
        and is still empty; with no empty ROI either it adds the next ROI (lowest free number), so a drag never
        overwrites a ROI that is not selected."""
        if self._reg is not None:
            return
        target: Optional[str] = None
        if self._active_roi_id in self._rois:
            target = self._active_roi_id
        else:
            empty = [
                (int(k[1:]), k) for k, r in self._rois.items() if r.get("mask") is None and k[1:].isdigit()
            ]
            if empty:
                target = min(empty)[1]
        self._roi_replace = target
        self._roi_autoload = True
        try:
            if self._ul_active():
                self._set_roi_from_view(shape, geometry, int(axis), thickness=self._drawn_thickness())
            else:
                self.set_roi(shape, geometry, axis=int(axis), thickness=self._drawn_thickness())
        except ValueError as exc:
            logger.info("ROI not set: %s", exc)
            if self._view is not None:
                self._view.set_status(f"ROI not set: {exc}")
            self._publish_rois()
        finally:
            self._roi_replace = None
            self._roi_autoload = False

    def on_viewer_roi_add(self) -> None:
        """"+" (Timecourse panel or ROI tool box): add the next, still empty ROI with its tab and select it.

        The next drag on a slice view draws it."""
        if self._reg is not None:  # ROI is off in registration mode
            return
        number = self._roi_number()
        roi_id = f"R{number}"
        roi = {
            "id": roi_id,
            "shape": "square",
            "thickness": 1,
            "geometry": (),
            "axis": 0,
            "index": 0,
            "mask": None,  # empty until drawn
            "n": 0,
            "color": ROI_PALETTE[(number - 1) % len(ROI_PALETTE)],
            "series": None,
            "pending": None,
            "job_id": None,
            "win": None,
            "view": None,
        }
        self._roi_new(roi)
        self._rois[roi_id] = roi
        self._active_roi_id = roi_id
        self._ensure_roi_window(roi)
        self._publish_rois()
        self._sync_panel_selection()
        if self._view is not None:
            self._view.set_status(f"Draw ROI{number} on a slice view.")
        hook = getattr(self._view, "viewer_roi_tool_on", None)
        if callable(hook):
            hook()
        self._emit_viewer_event("roi_added", id=roi_id)

    def on_viewer_roi_clear(self) -> None:
        self.clear_roi()

    def on_viewer_crosshair_toggle(self, enabled: bool) -> None:
        self.state.viewer.show_crosshair = bool(enabled)
        self._render_viewer_views()

    def on_viewer_rgb_toggle(self, enabled: bool) -> None:
        self.state.viewer.rgb_mode = bool(enabled)
        vol = self._viewer_volume
        if self._viewer_hook_enabled and self._viewer_frames == 3 and vol is not None and np.ndim(vol) == 4:
            # The worker holds the 3 frames of the hook result; main gets them only while RGB is on.
            has_three = int(np.shape(vol)[3]) == 3
            if enabled:
                # Always ask for the 3 frames, whatever main holds now: RGB may have just been turned
                # off, with its one-frame answer still on its way. This newer request makes main drop
                # that late answer (job id), so RGB on never ends with one frame.
                if has_three:
                    self._render_viewer_views()  # color at once from what main holds
                self._request_viewer_volume()
                return
            if not enabled:
                if has_three:
                    self._render_viewer_views()  # the held block is the plain frame meanwhile
                # Always ask for one frame again, whatever main holds now: a 3-frame request sent
                # when RGB was turned on may still be on its way, and this newer request makes
                # main drop that late answer (job id), so main never keeps 3 frames with RGB off.
                self._request_viewer_volume()
                return
        self._render_viewer_views()

    def _single_3d_pane(self):
        panel = self._right_panel()
        if panel is not None:
            layout = panel.viewport_layout()
            if layout.layout == "single" and layout.single == "3d":
                return panel.pane3d
        return None

    def on_viewer_3d_zoom(self, value: float) -> None:
        """The camera owns the Zoom row only when it has the whole pane."""
        if self._single_3d_pane() is not None:
            self._sync_zoom(value)

    def _sync_zoom(self, value: float) -> None:
        if self._view is not None:
            self._view.set_viewer_zoom_value(value)
            self._push_status_rows(zoom=value)

    def on_viewer_zoom_change(self, value: float) -> None:
        try:
            zoom = max(1.0, min(4.0, float(value)))
        except Exception:
            zoom = 1.0
        pane = self._single_3d_pane()
        if pane is not None:
            pane.set_zoom(zoom)
            return
        self.state.viewer.zoom = zoom
        if self._view is not None:
            self._view.set_viewer_zoom_value(zoom)
        self._render_viewer_views()

    def on_viewer_zoom_reset(self) -> None:
        """Show the camera zoom or fit the slices before the layout's one draw."""
        pane = self._single_3d_pane()
        if pane is not None:
            self._sync_zoom(pane.camera.zoom)
            return
        self.state.viewer.zoom = 1.0
        self._sync_zoom(1.0)

    def on_viewer_zoom_step(self, delta: float, plane: Optional[str] = None, rc: Optional[tuple[int, int]] = None) -> None:
        try:
            current = float(self.state.viewer.zoom)
            steps = float(delta) / 120.0
            if steps == 0.0:
                return
            factor = 1.2 ** steps
            new_zoom = current * factor
        except Exception:
            new_zoom = 1.0
        if plane and rc is not None and self._ul_active():
            try:
                self._ul_plane_point(plane, int(rc[0]), int(rc[1]))
            except Exception:
                pass
        elif plane and rc is not None:
            row, col = rc
            try:
                # Move crosshair to the hovered voxel in the active plane.
                if plane == "xy":
                    self.state.viewer.y_index = int(row)
                    self.state.viewer.x_index = int(col)
                elif plane == "xz":
                    self.state.viewer.z_index = int(row)
                    self.state.viewer.x_index = int(col)
                elif plane == "zy":
                    self.state.viewer.y_index = int(row)
                    self.state.viewer.z_index = int(col)
            except Exception:
                pass
        new_zoom = max(1.0, min(4.0, float(new_zoom)))
        self.state.viewer.zoom = new_zoom
        if self._view is not None:
            self._view.set_viewer_zoom_value(new_zoom)
        self._render_viewer_views()

    def on_viewer_resize(self) -> None:
        self._render_viewer_views()

    def on_viewer_timecourse_open(self) -> None:
        """Open the Timecourse panel (ROI list double click). Unfolding fires the fold callback, which
        calls ``on_viewer_timecourse_unfolded`` once to draw the shown tab; an open panel stays as it is."""
        if self._view is None:
            return
        panel = self._ensure_timecourse_window()
        if panel is not None:
            panel.unfold()

    def on_viewer_timecourse_unfolded(self) -> None:
        """The panel was unfolded (strip, ROI list double click, plot_roi): draw the tab that is shown.

        Voxel tab: the crosshair voxel timecourse (its own messages for no image, a preview, single-frame
        data); an ROI tab: that ROI's plot. The selection does not change."""
        if self._view is None or self._unfold_draw_off:
            return
        panel = self._ensure_timecourse_window()
        if panel is None:
            return
        if panel.current == "labels":
            self._refresh_labels_tab()
            return
        roi = self._rois.get(panel.current)
        if roi is not None:
            if roi.get("win") is not None:
                self._update_roi_plot(roi)
            return
        self._update_timecourse_plot()

    def on_viewer_space_change(self, value: str) -> bool:
        """Show the scan in another Space; False when unsaved labels kept the present one."""
        new = str(value)
        base = self._layers.base
        moves = base is not None and base.space != new
        # a layer without a known transform into the new space is dropped there
        if moves and len(self._layers) > 1 and self._space_link(base.space, new) is None:
            if not self._confirm_drop_labels([i for i in self._layers.ids() if i not in self._layer_held]):
                if self._view is not None:
                    self._view.set_viewer_space(self.state.viewer.space)
                return False
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        if moves and self._reg is not None:
            self.cancel_registration()  # its "before" transform is of the old space
        self.close_derived()
        logger.debug("Viewer space change: %s", value)
        wait = self._space_wait
        if (self._viewer_volume is not None and self.state.dataset.path is not None and self._external_name is None
                and (wait is None or wait[0] is not self._viewer_raw_affine)):
            self._space_wait = (self._viewer_raw_affine, str(self.state.viewer.space))
        self.state.viewer.space = new
        self._roi_carry = self._viewer_volume
        self._clear_frame_cache()
        if self._view is not None:
            setter = getattr(self._view, "set_viewer_space", None)
            if callable(setter):
                setter(self.state.viewer.space)
            self._view.set_viewer_subject_enabled(self.state.viewer.space == "subject_ras")
        if self._convert_use_viewer_orientation:
            self._sync_convert_orientation_from_viewer()
        for cb in list(self._viewer_space_listeners):
            try:
                cb(self.state.viewer.space)
            except Exception:
                pass
        self._request_viewer_volume()
        return True

    def register_viewer_space_listener(self, cb: Callable[[str], None]) -> None:
        if not callable(cb):
            return
        self._viewer_space_listeners.append(cb)

    def _ensure_timecourse_window(self):
        """The Timecourse panel; its Voxel tab is the voxel plot (``_timecourse_plot``). None without a view."""
        panel = self._timecourse_panel()
        if panel is None:
            return None
        if self._timecourse_window is not panel or self._timecourse_plot is None:
            self._timecourse_window = panel
            self._timecourse_plot = panel.voxel
            panel.voxel.on_capture = lambda _plot: self._on_timecourse_capture()
        return panel

    def _on_timecourse_click(self, x_value: float) -> None:
        try:
            idx = int(round(x_value))
        except Exception:
            return
        total_frames = max(int(self._viewer_frames), int(self._timecourse_frames or 0))
        if total_frames <= 0:
            return
        if idx < 0:
            idx = 0
        elif idx >= total_frames:
            idx = total_frames - 1
        self.on_viewer_frame_change(idx)

    def _on_timecourse_capture(self) -> None:
        if self._timecourse_plot is None:
            return
        if self.state.dataset.path is None:
            if self._view is not None:
                self._view.set_status("No dataset open.")
            return
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            if self._view is not None:
                self._view.set_status("Select scan/reco first.")
            return
        output_dir = self._convert_output_dir or Path.cwd()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        prefix = self._capture_output_prefix(scan_id=int(sid), reco_id=int(rid))
        x = int(self.state.viewer.x_index)
        y = int(self.state.viewer.y_index)
        z = int(self.state.viewer.z_index)
        path = _capture_output_path(output_dir, prefix, x=x, y=y, z=z, plane="timecourse")
        try:
            from tkinter import messagebox

            ok = messagebox.askyesno("Timecourse Capture", f"Save capture to:\n{path}")
        except Exception:
            ok = True
        if not ok:
            return
        if not self._timecourse_plot.capture_to_file(str(path)):
            if self._view is not None:
                self._view.set_status("Timecourse capture failed.")

    def _capture_plot(self, plot, tag: str, dialog_title: str) -> bool:
        """Save a plot window's canvas (band, y range and statistics as shown) like the timecourse capture."""
        if self.state.dataset.path is None:
            if self._view is not None:
                self._view.set_status("No dataset open.")
            return False
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            if self._view is not None:
                self._view.set_status("Select scan/reco first.")
            return False
        output_dir = self._convert_output_dir or Path.cwd()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        prefix = self._capture_output_prefix(scan_id=int(sid), reco_id=int(rid))
        x = int(self.state.viewer.x_index)
        y = int(self.state.viewer.y_index)
        z = int(self.state.viewer.z_index)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", str(tag)).strip("-") or "plot"
        path = _capture_output_path(output_dir, prefix, x=x, y=y, z=z, plane=safe)
        try:
            from tkinter import messagebox

            ok = messagebox.askyesno(dialog_title, f"Save capture to:\n{path}")
        except Exception:
            ok = True
        if not ok:
            return False
        if not plot.capture_to_file(str(path)):
            if self._view is not None:
                self._view.set_status(f"{dialog_title} failed.")
            return False
        return True

    def _update_timecourse_plot(self, *, indices: Optional[tuple[int, int, int]] = None) -> None:
        if self._timecourse_plot is None or self._timecourse_window is None:
            return
        if self._ul_problem == OUTSIDE_SCAN:
            self._reset_voxel_timecourse()
            self._timecourse_plot.set_message(OUTSIDE_SCAN)
            return
        vol = self._viewer_volume
        if vol is None:
            self._timecourse_plot.set_message("No data")
            return
        if self._in_preview():
            self._timecourse_plot.set_message(FULL_NEEDED_TEXT)
            self._notify_full_needed("Time course")
            return
        try:
            from brkraw_viewer.ui.components.plotter import PlotMeta
        except Exception:
            PlotMeta = None
        data = np.asarray(vol)
        if indices is None:
            indices = (
                int(self.state.viewer.x_index),
                int(self.state.viewer.y_index),
                int(self.state.viewer.z_index),
            )
        xi, yi, zi = indices
        if self._fg is not None and data.ndim > 4:
            # several frame groups, the whole series is held: flattened, or the first group with the others fixed
            tail = _fgroups.reduce_tail(
                data.shape[3:], bool(self.state.viewer.flatten_frame_groups), self.state.viewer.extra_indices
            )
            try:
                y = np.asarray(data[(xi, yi, zi) + tuple(tail)]).astype(float)
                y = _fgroups.flatten_tail(y, y.ndim, self._fg_order())
            except Exception:
                self._timecourse_plot.set_message("Timecourse unavailable.")
                return
        elif data.ndim >= 4 and int(data.shape[3]) > 1:
            # main already has every frame (a 4D volume it was sent whole): read it here
            extra_indices = self.state.viewer.extra_indices or []
            slicer: list[slice | int] = [xi, yi, zi, slice(None)]
            if data.ndim > 4:
                for i in range(4, data.ndim):
                    idx = extra_indices[i - 4] if (i - 4) < len(extra_indices) else 0
                    slicer.append(int(idx))
            try:
                y = np.asarray(data[tuple(slicer)]).astype(float)
            except Exception:
                self._timecourse_plot.set_message("Timecourse unavailable.")
                return
        else:
            if int(self._viewer_frames) <= 1:
                self._timecourse_plot.set_message("Timecourse requires 4D data.")
                return
            # main holds one frame: the worker answers from the data it holds
            key = self._timecourse_key((int(xi), int(yi), int(zi)))
            if self._timecourse_series is None or self._timecourse_series[0] != key:
                self._request_timecourse((int(xi), int(yi), int(zi)))
                if self._timecourse_series is None:
                    self._timecourse_plot.set_message("Loading timecourse...")
                return
            y = np.asarray(self._timecourse_series[1], dtype=float)
        if y.ndim != 1:
            y = y.reshape(-1)
        x = list(range(len(y)))
        meta = PlotMeta(title="Voxel timecourse", x_label="Frame", y_label="") if PlotMeta else None
        lost_args: dict = {}
        total = int(self._viewer_frames)
        if self._frames_available is not None and len(y) < total:
            # truncated scan: the x axis keeps every frame, the data stop at the last acquired one
            lost_args = {"xlim": (0.0, float(total - 1)), "lost": (float(len(y)), float(total - 1))}
        self._timecourse_plot.set_lines(
            x=x,
            ys=cast("Sequence[Sequence[float]]", [y]),
            meta=meta,
            y_fmt=lambda v: f"{v:.1E}",
            **lost_args,
        )
        self._timecourse_plot.set_vline(float(self.state.viewer.frame_index))

    def on_viewer_subject_reset(self) -> None:
        self.close_derived()

        def reset() -> None:
            self._set_pose_hand(None)
            behind = self._scan_behind
            if self.state.dataset.selected_scan_id is None and behind is not None:  # a file is shown
                subject = self._recorded_subject(behind["scan"], behind["reco"])
                if subject is not None:
                    self.state.viewer.subject_type, self.state.viewer.subject_pose = subject
                    self._show_subject()
            else:
                self._apply_subject_defaults_from_reco()

        self._turn(reset)
        self._keep_mark()
        if self._convert_use_viewer_orientation:
            self._sync_convert_orientation_from_viewer()
        self._request_viewer_volume()

    def on_viewer_subject_change(self, subject_type: str, pose_primary: str, pose_secondary: str) -> None:
        self.close_derived()

        def choose() -> None:
            self.state.viewer.subject_type = subject_type or None
            if pose_primary and pose_secondary:
                self.state.viewer.subject_pose = f"{pose_primary}_{pose_secondary}"
            else:
                self.state.viewer.subject_pose = None
            self._set_pose_hand((self.state.viewer.subject_type, self.state.viewer.subject_pose))

        self._turn(choose)
        self._keep_mark()
        if self._convert_use_viewer_orientation:
            self._sync_convert_orientation_from_viewer()
        if self.state.viewer.space == "subject_ras":
            self._roi_carry = self._viewer_volume
            self._request_viewer_volume()

    def on_viewer_hook_args_change(self, hook_args: Optional[dict]) -> None:
        self.close_derived()
        logger.debug("Viewer hook args change: %s", bool(hook_args))
        if self._viewer_hook_enabled:
            self._park_rois()  # the result is read again
        self._viewer_hook_args = hook_args
        if self._viewer_hook_name:
            if hook_args is None:
                self._hook_args_by_name.pop(self._viewer_hook_name, None)
            else:
                self._hook_args_by_name[self._viewer_hook_name] = dict(hook_args)
        if self._view is not None:
            self._view.set_viewer_hook_state(
                self._viewer_hook_name or "None",
                self._viewer_hook_enabled,
                self._viewer_hook_args,
                allow_toggle=not self._viewer_hook_locked,
            )
            convert_enabled = self._viewer_hook_enabled and bool(self._viewer_hook_name)
            self._view.set_convert_hook_state(self._viewer_hook_name or "None", convert_enabled, self._viewer_hook_args)
        if self._viewer_hook_enabled:
            self._clear_frame_cache()  # frames of the result with the old options must not come back
            self._ask_again_for_current_request()
            self._request_viewer_volume()

    def on_hook_options_apply(self, hook_name: str, hook_args: Optional[dict]) -> None:
        self.close_derived()
        name = (hook_name or "").strip()
        if not name:
            return
        logger.debug("Hook options apply: %s", name)
        self._hook_args_by_name[name] = dict(hook_args or {})
        if self._viewer_hook_name == name:
            self._viewer_hook_args = self._hook_args_by_name.get(name)
            if self._view is not None:
                self._view.set_viewer_hook_state(
                    self._viewer_hook_name or "None",
                    self._viewer_hook_enabled,
                    self._viewer_hook_args,
                    allow_toggle=not self._viewer_hook_locked,
                )
        convert_enabled = self._viewer_hook_enabled and bool(self._viewer_hook_name)
        if self._view is not None:
            self._view.set_convert_hook_state(self._viewer_hook_name or "None", convert_enabled, self._hook_args_by_name.get(name))
        if self._viewer_hook_enabled and self._viewer_hook_name == name:
            self._clear_frame_cache()  # frames of the result with the old options must not come back
            self._ask_again_for_current_request()
            self._request_viewer_volume()

    def on_convert_hook_options_apply(self, hook_name: str, hook_args: Optional[dict]) -> None:
        # Hook options are kept once per hook name and shared by the Viewer and Convert tabs:
        # an Apply in either tab updates both and, with the Viewer hook on, reloads the shown result.
        logger.debug("Convert hook options apply: %s", (hook_name or "").strip())
        self.on_hook_options_apply(hook_name, hook_args)

    def on_viewer_hook_lock(self, locked: bool) -> None:
        self._viewer_hook_locked = bool(locked)
        self.state.viewer.hook_locked = bool(locked)
        if self._view is not None:
            self._view.set_viewer_hook_state(
                self._viewer_hook_name or "None",
                self._viewer_hook_enabled,
                self._viewer_hook_args,
                allow_toggle=not self._viewer_hook_locked,
            )

    def _take_subject_of_reco(self) -> None:
        """The type and pose that go with the selected reco. Between the recos of a study that is a turn: the
        layers follow. The first reco of an opened study is a setting: its kept layers are in them already, and
        what was in use for the study before means nothing here."""
        def take() -> None:
            self._apply_subject_defaults_from_reco()
            self._keep_apply_subject()

        fresh, self._subject_fresh = self._subject_fresh, False
        if fresh:
            take()
        else:
            self._turn(take, selection=True)

    def _apply_subject_defaults_from_reco(self) -> None:
        """The type and pose of the selected reco: those chosen by hand, else the recorded ones."""
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            return
        subject = self._pose_hand or self._recorded_subject(sid, rid)
        if subject is None:
            return
        self.state.viewer.subject_type, self.state.viewer.subject_pose = subject
        self._show_subject()

    def on_convert_submit(
        self,
        *,
        output_dir: str,
        base_name: str,
        space: AffineSpace,
        subject_type: Optional[SubjectType],
        subject_pose: Optional[SubjectPose],
        flip: tuple[bool, bool, bool],
        hook_enabled: bool,
        hook_name: str,
        hook_args: Optional[dict],
        sidecar_enabled: bool,
        sidecar_format: str,
        use_viewer_orientation: bool = False,
        flatten_fg: Optional[bool] = None,
    ) -> None:
        if self._external_name is not None:
            if self._view is not None:
                self._view.set_status("Convert refused: external image (read-only, not saved).")
            return
        if self.state.dataset.path is None:
            if self._view is not None:
                self._view.set_status("No dataset open.")
            return
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            if self._view is not None:
                self._view.set_status("Select scan/reco first.")
            return
        if use_viewer_orientation:
            space = cast(AffineSpace, self.state.viewer.space)
            flip = (bool(self.state.viewer.flip_x), bool(self.state.viewer.flip_y), bool(self.state.viewer.flip_z))
            if space == "subject_ras":
                subject_type = cast(Optional[SubjectType], self.state.viewer.subject_type)
                subject_pose = cast(Optional[SubjectPose], self.state.viewer.subject_pose)
            else:
                subject_type = None
                subject_pose = None

        out_dir = Path(output_dir) if output_dir else Path.cwd()
        self._convert_output_dir = out_dir
        self._convert_sidecar_enabled = bool(sidecar_enabled)
        self._convert_sidecar_format = sidecar_format or "json"
        out_dir.mkdir(parents=True, exist_ok=True)
        base = base_name.strip()
        if not base:
            base = ""
        output_paths = self._plan_output_paths(
            output_dir=out_dir,
            base_name=base,
            scan_id=int(sid),
            reco_id=int(rid),
            slicepack_suffix=brkapi.config.output_slicepack_suffix(root=None),
            layout_source=self._convert_layout_source,
            layout_auto=self._convert_layout_auto,
            layout_template=self._convert_layout_template,
            context_map=self._context_map_path,
        )
        if not output_paths:
            output_paths = [str(out_dir / f"scan{sid:03d}_reco{rid:03d}.nii.gz")]
        hook_args_by_name = None
        if hook_enabled and hook_name:
            hook_args_by_name = {hook_name: hook_args or {}}
        if space != "subject_ras":
            subject_type = None
            subject_pose = None
        metadata_spec_path = self.resolve_addon_spec("metadata_spec")
        req = ConvertRequest(
            job_id=f"convert-{dt.datetime.now().timestamp()}",
            path=str(self.state.dataset.path),
            scan_id=int(sid),
            reco_id=int(rid),
            space=space,
            subject_type=subject_type or None,
            subject_pose=subject_pose or None,
            flip=flip,
            hook_args=hook_args_by_name,
            output_paths=output_paths,
            sidecar_enabled=bool(sidecar_enabled),
            sidecar_format=sidecar_format or "json",
            metadata_spec=metadata_spec_path,
            # brkraw convert -F; unset = what the viewer shows (the Flatten frame groups toggle)
            flatten_fg=bool(self.state.viewer.flatten_frame_groups if flatten_fg is None else flatten_fg),
        )
        self.start_convert(req)

    def _plan_output_paths(
        self,
        *,
        output_dir: Path,
        base_name: str,
        scan_id: int,
        reco_id: int,
        slicepack_suffix: Optional[str] = None,
        layout_source: Optional[str] = None,
        layout_auto: Optional[bool] = None,
        layout_template: Optional[str] = None,
        context_map: Optional[str] = None,
    ) -> list[str]:
        if self.dataset.loader() is None:
            return []
        if layout_source is None:
            layout_source = self._convert_layout_source
        if layout_auto is None:
            layout_auto = self._convert_layout_auto
        if layout_template is None:
            layout_template = self._convert_layout_template
        template, entries, resolved_map = self._resolve_layout_sources(
            layout_source=layout_source or "Config",
            layout_auto=bool(layout_auto),
            layout_template=layout_template or "",
            context_map=context_map,
        )
        if base_name:
            template = base_name.strip()
        try:
            base = self.dataset.render_layout(
                scan_id,
                reco_id,
                layout_entries=entries,
                layout_template=template or None,
                context_map=resolved_map,
            )
        except Exception as exc:
            logger.debug("Layout render failed: %s", exc)
            base = ""
        if not base:
            base = f"scan{scan_id:03d}_reco{reco_id:03d}"
        suffix_template = slicepack_suffix or brkapi.config.output_slicepack_suffix(root=None)
        slicepacks = max(int(self._viewer_slicepacks or 1), 1)
        if slicepacks <= 1:
            return [str(output_dir / f"{base}.nii.gz")]
        try:
            info = self.dataset.layout_info(
                scan_id,
                reco_id,
                context_map=resolved_map,
                info_spec=None,
                metadata_spec=None,
            )
        except Exception:
            info = {}
        suffixes = self.dataset.render_slicepack_suffixes(
            info,
            count=slicepacks,
            template=suffix_template,
        )
        return [str(output_dir / f"{base}{suffix}.nii.gz") for suffix in suffixes]

    def on_convert_preview(
        self,
        *,
        output_dir: Union[str, Path],
        layout_source: str,
        layout_auto: bool,
        layout_template: str,
        slicepack_suffix: str,
        sidecar_enabled: bool,
        sidecar_format: str,
    ) -> None:
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None or self._view is None:
            return
        logger.debug(
            "Convert preview: source=%s auto=%s template=%s",
            layout_source,
            layout_auto,
            bool(layout_template),
        )
        output_dir = Path(output_dir) if output_dir else Path.cwd()
        self._convert_output_dir = output_dir
        self._convert_sidecar_enabled = bool(sidecar_enabled)
        self._convert_sidecar_format = sidecar_format or "json"
        planned = self._plan_output_paths(
            output_dir=output_dir,
            base_name=layout_template.strip() if layout_template else "",
            scan_id=int(sid),
            reco_id=int(rid),
            slicepack_suffix=slicepack_suffix,
            layout_source=layout_source,
            layout_auto=layout_auto,
            layout_template=layout_template,
            context_map=self._context_map_path,
        )
        preview_list = list(planned)
        if sidecar_enabled:
            preview_list.extend(self._planned_sidecar_paths(preview_list, sidecar_format=sidecar_format))
        preview_text = "\n".join(preview_list[:50]) if preview_list else "No outputs planned."
        settings = f"Layout source: {layout_source}\nAuto: {layout_auto}\nTemplate: {layout_template or '(config)'}\n"
        self._view.set_convert_preview_text(preview_text)
        self._view.set_convert_settings_text(settings)

    def on_convert_sidecar_change(self, enabled: bool, sidecar_format: str) -> None:
        self._convert_sidecar_enabled = bool(enabled)
        self._convert_sidecar_format = sidecar_format or "json"

    def on_convert_output_dir_change(self, output_dir: str) -> None:
        self._convert_output_dir = Path(output_dir) if output_dir else Path.cwd()

    def on_viewer_capture(self, plane: str, indices: tuple[int, int, int]) -> Optional[str]:
        if self.state.dataset.path is None:
            if self._view is not None:
                self._view.set_status("No dataset open.")
            return None
        sid = self.state.dataset.selected_scan_id
        rid = self.state.dataset.selected_reco_id
        if sid is None or rid is None:
            if self._view is not None:
                self._view.set_status("Select scan/reco first.")
            return None
        output_dir = self._convert_output_dir or Path.cwd()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        prefix = self._capture_output_prefix(scan_id=int(sid), reco_id=int(rid))
        x, y, z = indices
        plane_name = str(plane).lower().strip()
        if plane_name not in {"xy", "xz", "zy"}:
            plane_name = "xy"
        return str(_capture_output_path(output_dir, prefix, x=x, y=y, z=z, plane=plane_name))

    @staticmethod
    def _planned_sidecar_paths(planned: list[str], *, sidecar_format: str) -> list[str]:
        suffix = ".json" if sidecar_format == "json" else ".yaml"
        sidecars: list[str] = []
        for item in planned:
            path = Path(item)
            sidecar = path.with_suffix(suffix)
            if path.name.endswith(".nii.gz"):
                sidecar = path.with_name(path.name[:-7] + suffix)
            sidecars.append(str(sidecar))
        return sidecars

    def _capture_output_prefix(self, *, scan_id: int, reco_id: int) -> str:
        template, entries, resolved_map = self._resolve_layout_sources(
            layout_source=self._convert_layout_source,
            layout_auto=self._convert_layout_auto,
            layout_template=self._convert_layout_template,
            context_map=self._context_map_path,
        )
        if self._convert_layout_template:
            template = self._convert_layout_template
        try:
            base = self.dataset.render_layout(
                scan_id,
                reco_id,
                layout_entries=entries,
                layout_template=template or None,
                context_map=resolved_map,
            )
        except Exception:
            base = ""
        if not base:
            base = f"scan{scan_id:03d}_reco{reco_id:03d}"

        slicepacks = max(int(self._viewer_slicepacks or 1), 1)
        if slicepacks <= 1:
            return base
        try:
            info = self.dataset.layout_info(
                scan_id,
                reco_id,
                context_map=resolved_map,
                info_spec=None,
                metadata_spec=None,
            )
        except Exception:
            info = {}
        suffix_template = brkapi.config.output_slicepack_suffix(root=None)
        suffixes = self.dataset.render_slicepack_suffixes(info, count=slicepacks, template=suffix_template)
        idx = min(max(int(self.state.viewer.slicepack_index), 0), len(suffixes) - 1) if suffixes else 0
        suffix = suffixes[idx] if suffixes and idx >= 0 else ""
        return f"{base}{suffix}"

    def on_convert_use_viewer_orientation_change(self, use_viewer: bool) -> None:
        self._convert_use_viewer_orientation = bool(use_viewer)
        self._sync_convert_orientation_from_viewer()

    def get_study_info(self) -> dict:
        return self.dataset.study_info()

    def _sync_convert_orientation_from_viewer(self) -> None:
        if self._view is None:
            return
        if not self._convert_use_viewer_orientation:
            self._view.set_convert_orientation_fields(
                use_viewer=False,
                space="",
                subject_type=None,
                pose_primary="",
                pose_secondary="",
                flip=(False, False, False),
            )
            return
        space = str(self.state.viewer.space or "scanner")
        pose_primary = ""
        pose_secondary = ""
        subject_type = self.state.viewer.subject_type
        if isinstance(self.state.viewer.subject_pose, str) and "_" in self.state.viewer.subject_pose:
            pose_primary, pose_secondary = self.state.viewer.subject_pose.split("_", 1)
        self._view.set_convert_orientation_fields(
            use_viewer=True,
            space=space,
            subject_type=subject_type,
            pose_primary=pose_primary,
            pose_secondary=pose_secondary,
            flip=(bool(self.state.viewer.flip_x), bool(self.state.viewer.flip_y), bool(self.state.viewer.flip_z)),
        )

    def _reorient_viewer_volume(self, *, affine: Optional[object] = None) -> Optional[object]:
        raw = self._viewer_raw_volume
        if raw is None:
            return None
        affine_obj = affine if affine is not None else self._viewer_raw_affine
        if affine_obj is None:
            self._viewer_res = (1.0, 1.0, 1.0)
            return np.asarray(raw)
        try:
            affine_arr = np.asarray(affine_obj, dtype=float)
        except Exception:
            self._viewer_res = (1.0, 1.0, 1.0)
            return np.asarray(raw)
        try:
            data, new_affine = reorient_to_ras(np.asarray(raw), affine_arr)
            self._viewer_res = _affine_to_resolution(new_affine)
            return data
        except Exception:
            self._viewer_res = _affine_to_resolution(affine_arr)
            return np.asarray(raw)


_LABEL_PALETTE = labeltable.PALETTE
_LOADING_FULL = "Loading full volume..."
FULL_NEEDED_TEXT = "Full load needed (press Full load)"
HOOK_NO_PREVIEW_TEXT = "This hook has no preview: the whole series is reconstructed"


def _lut(name: str) -> np.ndarray:
    """uint8 color table for a layer's ``cmap`` (core.colormaps.table): (256, 3), or (256, 4) for a saved
    map with transparent parts; unknown names give gray."""
    return _colormaps.table(name)


def _affine_to_resolution(affine: np.ndarray) -> tuple[float, float, float]:
    if affine.ndim != 2 or affine.shape[0] < 3 or affine.shape[1] < 3:
        return (1.0, 1.0, 1.0)
    axes = affine[:3, :3]
    try:
        res = np.linalg.norm(axes, axis=0)
    except Exception:
        return (1.0, 1.0, 1.0)
    out: list[float] = []
    for val in res.tolist():
        try:
            fval = float(val)
        except Exception:
            fval = 1.0
        if not np.isfinite(fval) or fval <= 0.0:
            fval = 1.0
        out.append(fval)
    while len(out) < 3:
        out.append(1.0)
    return (out[0], out[1], out[2])


def _center_window(win, parent) -> None:
    from brkraw_viewer.ui.components.popup import place_popup

    try:
        place_popup(win, parent)
    except Exception:
        pass


def _resolve_value_display(
    *,
    vol: np.ndarray,
    indices: tuple[int, int, int],
    frame: int,
    extra_indices: list[int] | None,
    rgb_mode: bool,
) -> tuple[str, bool]:
    plot_enabled = bool(vol.ndim >= 4)
    xi, yi, zi = indices
    if vol.ndim < 3:
        return ("[ - ]", plot_enabled)
    try:
        if vol.ndim == 4 and vol.shape[3] == 3 and rgb_mode:
            rgb = vol[xi, yi, zi, :]
            rgb = np.asarray(rgb).reshape(-1)
            if len(rgb) >= 3:
                return (f"[ {rgb[0]:.3f}, {rgb[1]:.3f}, {rgb[2]:.3f} ]", plot_enabled)
        slicer: list[slice | int] = [xi, yi, zi]
        if vol.ndim >= 4:
            slicer.append(min(max(int(frame), 0), int(vol.shape[3]) - 1))
        if vol.ndim > 4:
            extra_indices = extra_indices or []
            for i in range(4, vol.ndim):
                idx = extra_indices[i - 4] if (i - 4) < len(extra_indices) else 0
                slicer.append(min(max(int(idx), 0), int(vol.shape[i]) - 1))
        value = float(vol[tuple(slicer)])
        return (f"[ {value:.3f} ]", plot_enabled)
    except Exception:
        return ("[ - ]", plot_enabled)


def _parse_fov(value: object) -> Optional[tuple[float, float, float]]:
    if value is None:
        return None
    if isinstance(value, (list, tuple, np.ndarray)):
        items = list(value)
    else:
        text = str(value)
        nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", text)
        items = nums
    if len(items) < 3:
        return None
    out: list[float] = []
    for val in items[:3]:
        try:
            fval = float(val)
        except Exception:
            return None
        if not np.isfinite(fval) or fval <= 0.0:
            return None
        out.append(fval)
    return (out[0], out[1], out[2])


def _capture_output_path(
    output_dir: Path,
    prefix: str,
    *,
    x: int,
    y: int,
    z: int,
    plane: str,
) -> Path:
    base_path = Path(prefix)
    if base_path.is_absolute():
        base_path = Path(base_path.name)
    target_dir = output_dir / base_path.parent
    stem = base_path.name if base_path.name else "capture"
    filename = f"{stem}_{x}_{y}_{z}_plane-{plane}.png"
    return target_dir / filename
