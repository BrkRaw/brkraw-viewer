from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from brkraw.api.types import AffineSpace, SubjectType, SubjectPose


@dataclass(frozen=True)
class ConvertRequest:
    job_id: str
    path: str
    scan_id: int
    reco_id: int
    space: AffineSpace
    subject_type: Optional[SubjectType]
    subject_pose: Optional[SubjectPose]
    flip: Tuple[bool, bool, bool]  # x, y, z
    hook_args: Optional[Dict[str, Any]]
    output_paths: List[str]
    sidecar_enabled: bool = False
    sidecar_format: str = "json"
    metadata_spec: Optional[str] = None
    # brkraw convert -F (flatten_fg): the frame groups of a scan with more than one frame axis become one frame axis.
    flatten_fg: bool = False


@dataclass(frozen=True)
class ConvertResult:
    job_id: str
    saved_paths: List[str]
    error: Optional[str] = None


@dataclass(frozen=True)
class LoadVolumeRequest:
    job_id: str
    path: str
    scan_id: int
    reco_id: int
    frame_start: Optional[int] = None
    frame_count: Optional[int] = None
    hook_name: Optional[str] = None
    hook_args: Optional[Dict[str, Any]] = None
    slicepack_index: int = 0
    space: str = "scanner"
    subject_type: Optional[str] = None
    subject_pose: Optional[str] = None
    flip_x: bool = False
    flip_y: bool = False
    flip_z: bool = False
    # Ask before a load that would make the data the worker holds larger than this
    # (0 = never ask). The limit is for the total held by all layers.
    memory_limit_bytes: int = 0
    # The user already chose "continue" for this reco.
    memory_confirmed: bool = False
    # (path, scan_id, reco_id) of the layers still shown. The worker frees the data it holds
    # for any other reco before loading. None keeps everything (the old behavior).
    keep: Optional[Tuple[Tuple[str, int, int], ...]] = None
    # Bytes the main process holds for layers it owns (arrays given in main, source "array");
    # counted in the same total as what the worker holds.
    other_held_bytes: int = 0
    # With a converter hook on: ask when the hook's reconstruction peak (``peak_nbytes``, plus
    # what is held for other data) is over this many bytes (a share of the installed memory).
    # 0 = do not ask for the peak.
    peak_limit_bytes: int = 0
    # Preview-first open: the scan is not fully loaded in main. The worker answers with the
    # requested frame only and says in ``LoadVolumeResult.preview`` whether the scan is in preview
    # (a plain scan whose layout the scan cache can serve, or a hook that declares ``frame_range``).
    preview: bool = False
    # A scan with more than one frame group (5 or more dimensions): the volume asked for, one index per group in
    # brkraw's normalized order (None = the first volume), and whether the frame slider runs over the flattened axis
    # (``frames`` of the answer then counts every frame).
    fg_index: Optional[Tuple[int, ...]] = None
    flatten: bool = False


@dataclass(frozen=True)
class LoadVolumeResult:
    job_id: str
    shm_name: Optional[str]
    shape: Tuple[int, ...]
    dtype: str
    affine: Optional[list] = None
    slicepacks: int = 1
    frames: int = 1
    # A 2dseq shorter than its metadata: ``frames`` stays the expected count (M) and this is how many
    # frames were acquired (N). None = all of them.
    frames_available: Optional[int] = None
    error: Optional[str] = None
    # Nothing was loaded: the expected size is over the limit and the user must choose.
    needs_confirm: bool = False
    # This load's expected bytes, and the bytes the worker already holds for the layers
    # that stay; the notice compares their sum with limit_bytes.
    estimated_bytes: Optional[int] = None
    limit_bytes: int = 0
    held_bytes: int = 0
    # Why it asked: "size" (the data held would pass limit_bytes), "peak" (the hook's
    # reconstruction peak, peak_bytes, would pass peak_limit_bytes) or "both". One question.
    reason: str = ""
    peak_bytes: Optional[int] = None
    peak_limit_bytes: int = 0
    # The scan is shown as a preview (frame 0 only): every other frame needs a Full load.
    preview: bool = False
    # A converter hook without ``frame_range``: the whole series was reconstructed (no preview).
    hook_no_preview: bool = False
    # With ``hook_no_preview``: nothing was read; main starts the whole reconstruction as a Full load.
    needs_full: bool = False
    # The scan was already fully loaded in the scan cache (reopen): the ``FullLoadResult.info`` dict.
    full: Optional[Dict[str, Any]] = None
    # A scan with more than one frame group: the group sizes (normalized order), the axis names brkraw resolves
    # (``echo``, ``cycle`` ...) and brkraw's ``convert -F`` order ("F" or "C"). None for any other scan.
    fg_shape: Optional[Tuple[int, ...]] = None
    fg_names: Optional[Tuple[str, ...]] = None
    fg_order: Optional[str] = None


@dataclass(frozen=True)
class FullLoadRequest:
    """Full load of one reco into the scan cache (memmap), reported with progress; cancel is a flag."""

    job_id: str
    path: str
    scan_id: int
    reco_id: int
    hook_name: Optional[str] = None
    hook_args: Optional[Dict[str, Any]] = None
    slicepack_index: int = 0
    memory_limit_bytes: int = 0
    memory_confirmed: bool = False
    keep: Optional[Tuple[Tuple[str, int, int], ...]] = None
    other_held_bytes: int = 0
    peak_limit_bytes: int = 0


@dataclass(frozen=True)
class FullLoadProgress:
    job_id: str
    done: int
    total: int


@dataclass(frozen=True)
class FullLoadResult:
    job_id: str
    # ``info`` of a finished load: layout, path, key, kind ("raw" or "npy"), offset, frames.
    info: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    cancelled: bool = False
    # A hook reconstruction over the memory limits: the question to ask (nothing was loaded).
    confirm: Optional[LoadVolumeResult] = None


@dataclass(frozen=True)
class TimecourseRequest:
    """One voxel's values over all frames, answered by the worker from the data it holds
    (no full-volume file is written)."""

    job_id: str
    path: str
    scan_id: int
    reco_id: int
    # Voxel index on the displayed (RAS-reoriented) grid, and indices of axes after the 4th.
    index: Tuple[int, int, int] = (0, 0, 0)
    extra_indices: Tuple[int, ...] = ()
    slicepack_index: int = 0
    space: str = "scanner"
    subject_type: Optional[str] = None
    subject_pose: Optional[str] = None
    flip_x: bool = False
    flip_y: bool = False
    flip_z: bool = False
    # ROI over time: when roi_mask is given, the answer is the per-frame
    # mean of the finite values inside this 2D mask on display slice roi_index of roi_axis
    # (mask laid out like np.take(volume, roi_index, roi_axis)); ``index`` is then unused.
    roi_axis: Optional[int] = None
    roi_index: int = 0
    roi_mask: Optional[Any] = None
    # Slices the mask covers along roi_axis: roi_thickness (odd) centered on roi_index, clipped to the volume.
    # The answer pools every voxel of every slice (not a mean of slice means).
    roi_thickness: int = 1
    # With a converter hook on, the answer comes from the hook's whole result the worker holds
    # (the one loaded with this name and these options); None = the plain 2dseq.
    hook_name: Optional[str] = None
    hook_args: Optional[Dict[str, Any]] = None
    # A scan with several frame groups: True = the series runs over the flattened frame axis (``extra_indices`` is then
    # not used); False = over the first group with the other group indices fixed at ``extra_indices``.
    flatten: bool = False


@dataclass(frozen=True)
class TimecourseResult:
    job_id: str
    values: Optional[List[float]]
    index: Tuple[int, int, int] = (0, 0, 0)
    frames: int = 1
    # A 2dseq shorter than its metadata: ``frames`` (and ``values``) hold the acquired frames and this
    # the frames the scan should have. None = no frame is missing.
    frames_expected: Optional[int] = None
    error: Optional[str] = None
    # ROI answers: voxels in the mask, and per frame how many of them were finite.
    n_mask: int = 0
    n_per_frame: Optional[List[int]] = None
    # ROI answers: per-frame sample SD (ddof=1) of the finite voxels; 0.0 for one voxel, NaN for none.
    sd_per_frame: Optional[List[float]] = None


@dataclass(frozen=True)
class RegistryRequest:
    job_id: str
    # "add" | "remove" | "find" (studies in a folder; nothing is added) | "choose" (add ``studies``, found in
    # the folder ``paths``) | "fill"
    action: str
    paths: List[str]
    registry_file: Optional[str] = None  # None: the default one, or the one given at launch
    studies: List[dict] = field(default_factory=list)  # "choose": as found, see services.registry.add_found
    named: bool = False  # the window knows the file: the worker must not make a new one in its place
    backed_up: bool = False  # this viewer has made its backup, with a worker that may have ended since


@dataclass(frozen=True)
class RegistryResult:
    job_id: str
    action: str
    added: int = 0
    removed: int = 0
    skipped: int = 0
    error: Optional[str] = None
    backed_up: bool = False  # the worker has made a backup of the registry


@dataclass(frozen=True)
class RegistryProgress:
    """Of a "find": studies as they are found, then their fields. Of a "choose": how many were written."""

    job_id: str
    found: List[dict] = field(default_factory=list)  # path, basename, size
    listed: bool = False  # the folder was searched to its end
    read: List[dict] = field(default_factory=list)  # path, size, study, num_scans; or path, error
    added: Optional[int] = None
    backed_up: bool = False


@dataclass(frozen=True)
class ReleaseSharedRequest:
    """Main is done with these shared-memory blocks; the worker may close its handles.
    Nothing is put on the output queue."""

    names: Tuple[str, ...]


@dataclass(frozen=True)
class ReloadDatasetRequest:
    """Main reopened (or refreshed) the dataset at ``path``; the worker drops everything it caches
    for that path so new or grown scans are read again. Nothing is put on the output queue."""

    path: str
