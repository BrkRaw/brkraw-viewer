from __future__ import annotations

import dataclasses
import json
import logging
import logging.handlers
import multiprocessing
import sys
import threading
import time
from typing import Any, Optional, cast
from pathlib import Path

import numpy as np
import yaml
from brkraw import api as brkapi
from brkraw.api.types import ScanLoader

from .protocol import (
    ConvertRequest,
    ConvertResult,
    FullLoadProgress,
    FullLoadRequest,
    FullLoadResult,
    LoadVolumeRequest,
    LoadVolumeResult,
    TimecourseRequest,
    TimecourseResult,
    RegistryProgress,
    RegistryRequest,
    RegistryResult,
    ReleaseSharedRequest,
    ReloadDatasetRequest,
)
from ..services import registry as registry_service
from ..services.registries import remember_folder
from ..services import scan_cache
from brkraw_viewer.core import framegroups
from .shm import close_all_held_blocks, create_shared_array, release_held_blocks

logger = logging.getLogger("brkraw.worker")
_loader_cache: dict[str, brkapi.BrukerLoader] = {}

# Per-reco constants (frame-axis number, affine) are computed once and reused for every
# later frame (re-reading the JCAMP files cost ~0.52 s per frame).
_UNSET = object()
_meta_cache: dict[tuple, object] = {}
# (path, scan_id, reco_id) of recos this worker has loaded -> bytes it still holds for it
# brkraw keeps a fully read reco in ``scan.image_info[reco]
# ["dataobj"]`` (one copy); a frame-wise partial read or a hook result is not kept (0).
_held_recos: dict[tuple, int] = {}
# The scan objects behind ``_held_recos``, so their data can be freed.
_held_scans: dict[tuple, object] = {}
# The hooks (name and options, ``_hook_key``) whose result was loaded for each held reco, the plain
# 2dseq being the empty hook. The size check is skipped only for a request already in this set
# (later frames); a hook, or other hook options, can return far more than the 2dseq that is
# already held.
_held_hook_keys: dict[tuple, set] = {}
# The converter hook's whole result for each held reco: ``reco_key -> (hook key, result)``, the
# result as the hook returned it (an array, or a tuple of slicepacks). One per reco: other hook
# options, or a plain load, let the old one go. The window process gets only the frame it shows
# (every frame of it no longer stays in main as shared memory).
_held_hook_data: dict[tuple, tuple] = {}
# The data of a reco whose 2dseq is shorter than its metadata says, read once with ``allow_partial``
# (complete cycles only): ``reco_key -> array or tuple of slicepack arrays``. brkraw keeps no such
# read, so the worker holds it for the frame requests and the timecourses. Lost frames are never
# padded: the arrays have the available frames only.
_held_partial: dict[tuple, object] = {}
# Fully loaded recos: ``reco_key -> (hook key, scan_cache.CachedScan)``. The data is a read-only memmap
# (the 2dseq in place, a cache copy, or a hook result as .npy), never a copy in RAM; the timecourse,
# ROI series and frame requests read and scale only what they need from it.
_full_scans: dict[tuple, tuple] = {}
# Set by the parent (``run_worker(cancel_event=...)``): Full load stops at the next block.
_CANCEL: Optional[object] = None


def set_cancel_event(event: Optional[object]) -> None:
    global _CANCEL
    _CANCEL = event


# Set while a hook call runs that cannot be interrupted (a hook without ``progress=``): the parent
# then ends and restarts this process on Cancel (nothing is written before the hook returns).
_BLOCKING: Optional[object] = None


def set_blocking_event(event: Optional[object]) -> None:
    global _BLOCKING
    _BLOCKING = event


def _mark_blocking(on: bool) -> None:
    ev = _BLOCKING
    try:
        if ev is not None:
            (ev.set if on else ev.clear)()  # type: ignore[attr-defined]
    except Exception:
        pass


def _hook_accepts(scan: object, name: str) -> bool:
    """True when the converter hook's ``get_dataobj`` names ``name`` as a parameter."""
    import inspect

    hook = getattr(scan, "_converter_hook", None)
    try:
        func = hook.get("get_dataobj") if hook is not None else None  # type: ignore[union-attr]
        while hasattr(func, "func"):
            func = getattr(func, "func")
        return name in inspect.signature(func).parameters  # type: ignore[arg-type]
    except Exception:
        return False


def _cancelled() -> bool:
    ev = _CANCEL
    try:
        return bool(ev is not None and ev.is_set())  # type: ignore[attr-defined]
    except Exception:
        return False


def _result_nbytes(result: object) -> int:
    parts = result if isinstance(result, tuple) else (result,)
    return int(sum(int(getattr(part, "nbytes", 0) or 0) for part in parts))


def _held_bytes(key: tuple, scan: object, reco_id: int) -> int:
    """Bytes the worker holds for one reco: what brkraw keeps of it plus the hook's whole result."""
    kept = _kept_nbytes(scan, reco_id)  # type: ignore[arg-type]
    kept += _result_nbytes(_held_partial[key]) if key in _held_partial else 0
    held = _held_hook_data.get(key)
    if held is None:
        return kept
    try:
        info = getattr(scan, "image_info", {}).get(reco_id)
        same = isinstance(info, dict) and info.get("dataobj") is held[1]
    except Exception:
        same = False
    return kept if same else kept + _result_nbytes(held[1])


def _drop_hook_result(key: tuple) -> None:
    """Let go of the hook result held for one reco (and of the hooks recorded as loaded for it)."""
    _held_hook_data.pop(key, None)
    plain = _hook_key(None, {})
    loaded = _held_hook_keys.get(key)
    if loaded is not None:
        for hook in [h for h in loaded if h != plain]:
            loaded.discard(hook)


def _hook_block(full: object, task: LoadVolumeRequest) -> tuple:
    """The part of a hook result main shows: ``(data, frames of the whole result)``.

    Both frame fields None = every frame (the old request). Otherwise the frames
    ``frame_start`` to ``frame_start + frame_count`` (None = to the end) of the 4th axis, kept as
    an axis like a frame-wise plain read; a start past the last frame is the last frame. A
    result without a frame axis is sent whole.
    """
    data = cast(np.ndarray, full)
    if getattr(data, "ndim", 0) < 4:
        return data, 1
    total = int(data.shape[3])
    if task.frame_start is None and task.frame_count is None:
        return data, total
    start = min(max(int(task.frame_start or 0), 0), max(total - 1, 0))
    stop = total if task.frame_count is None else min(start + max(int(task.frame_count), 1), total)
    return data[:, :, :, start:stop], total


def _memo(key: tuple, compute):
    value = _meta_cache.get(key, _UNSET)
    if value is _UNSET:
        value = compute()
        _meta_cache[key] = value
    return value


def _hook_key(hook_name: Optional[str], hook_args: Optional[dict]) -> tuple:
    return (hook_name or "", json.dumps(hook_args or {}, sort_keys=True, default=repr))


class _StreamToLogger:
    def __init__(self, log: logging.Logger, level: int) -> None:
        self._log = log
        self._level = level

    def write(self, msg: str) -> None:
        text = msg.rstrip()
        if not text:
            return
        self._log.log(self._level, text)

    def flush(self) -> None:  # pragma: no cover - for stream interface
        return


def _get_loader(path: str) -> brkapi.BrukerLoader:
    loader = _loader_cache.get(path)
    if loader is None:
        loader = brkapi.BrukerLoader(path, disable_hook=True)
        _loader_cache[path] = loader
    return loader


def _ensure_hook_state(loader: brkapi.BrukerLoader, scan_id: int, *, enable_hook: bool) -> ScanLoader:
    scan = cast(ScanLoader, loader.get_scan(scan_id))
    # Track hook state locally. Some ScanLoader implementations may not define
    # `_hook_enabled_state` by default; always attempt to set it so that later
    # "disable" requests can reliably reset the converter.
    was_enabled = bool(getattr(scan, "_hook_enabled_state", False))
    was_resolved = bool(getattr(scan, "_hook_resolved", False))
    if enable_hook:
        try:
            if not getattr(scan, "_hook_resolved", False):
                brkapi.hook_resolver(
                    scan,
                    brkapi.config.resolve_root(None),
                    affine_decimals=brkapi.config.affine_decimals(root=None),
                )
        except Exception as exc:
            logger.warning("Hook resolve failed for scan %s: %s", scan_id, exc)
        try:
            setattr(scan, "_hook_enabled_state", True)
        except Exception:
            pass
    else:
        if was_enabled or was_resolved:
            try:
                loader.reset_converter(scan)
            except Exception:
                pass
            try:
                scan._hook_resolved = False
            except Exception:
                pass
        try:
            setattr(scan, "_hook_enabled_state", False)
        except Exception:
            pass
    return scan


def run_worker(
    input_queue: multiprocessing.Queue,
    output_queue: multiprocessing.Queue,
    log_queue: Optional[multiprocessing.Queue] = None,
    cancel_event: Optional[object] = None,
    blocking_event: Optional[object] = None,
    registry_cancel: Optional[object] = None,
) -> None:
    if cancel_event is not None:
        set_cancel_event(cancel_event)
    if blocking_event is not None:
        set_blocking_event(blocking_event)
    if log_queue is not None:
        qh = logging.handlers.QueueHandler(log_queue)
        root = logging.getLogger()
        level = None
        try:
            cfg = brkapi.config.resolve_config(root=None)
            level = cfg.get("logging", {}).get("level", None) if isinstance(cfg, dict) else None
        except Exception:
            level = None
        if isinstance(level, str):
            level = getattr(logging, level.upper(), logging.INFO)
        if not isinstance(level, int):
            level = logging.INFO
        root.setLevel(level)
        root.handlers = []
        root.addHandler(qh)
        sys.stdout = _StreamToLogger(root, logging.INFO)  # type: ignore[assignment]
        sys.stderr = _StreamToLogger(root, logging.ERROR)  # type: ignore[assignment]

    logger.info("Worker started.")

    while True:
        try:
            task = input_queue.get()
            if task is None:
                break
            if isinstance(task, ConvertRequest):
                _process_convert(task, output_queue)
                continue
            if isinstance(task, LoadVolumeRequest):
                _process_load_volume(task, output_queue)
                continue
            if isinstance(task, TimecourseRequest):
                _process_timecourse(task, output_queue)
                continue
            if isinstance(task, FullLoadRequest):
                _process_full_load(task, output_queue)
                continue
            if isinstance(task, RegistryRequest):
                # a folder may take minutes or not answer: images are still loaded meanwhile
                threading.Thread(target=_process_registry, args=(task, output_queue, registry_cancel),
                                 name="registry", daemon=True).start()
                continue
            if isinstance(task, ReleaseSharedRequest):
                release_held_blocks(task.names)
                continue
            if isinstance(task, ReloadDatasetRequest):
                _reload_dataset(task.path)
                continue
        except Exception as exc:
            logger.error("Worker loop exception: %s", exc, exc_info=True)
            output_queue.put(ConvertResult(job_id="", saved_paths=[], error=f"Worker loop error: {exc}"))
    close_all_held_blocks()
    logger.info("Worker stopped.")


def _process_convert(task: ConvertRequest, output_queue: multiprocessing.Queue) -> None:
    saved: list[str] = []
    try:
        logger.info("Processing scan %s, reco %s", task.scan_id, task.reco_id)
        logger.debug("Convert request: space=%s flip=%s hook=%s", task.space, task.flip, bool(task.hook_args))
        loader = _get_loader(task.path)
        enable_hook = bool(task.hook_args)
        _ensure_hook_state(loader, task.scan_id, enable_hook=enable_hook)

        nii = loader.convert(
            task.scan_id,
            reco_id=task.reco_id,
            space=task.space,
            override_subject_type=task.subject_type,
            override_subject_pose=task.subject_pose,
            hook_args_by_name=task.hook_args,
            flip_x=task.flip[0],
            flip_y=task.flip[1],
            flip_z=task.flip[2],
            enable_hook=enable_hook,
            flatten_fg=bool(task.flatten_fg),
        )

        if nii is None:
            output_queue.put(ConvertResult(job_id=task.job_id, saved_paths=[], error="No output generated"))
            return

        images = list(nii) if isinstance(nii, tuple) else [nii]
        if len(images) != len(task.output_paths):
            logger.warning(
                "Output count mismatch: expected %d, got %d",
                len(task.output_paths),
                len(images),
            )

        for i, img in enumerate(images):
            if i >= len(task.output_paths):
                break
            dest = task.output_paths[i]
            logger.info("Saving output %d to %s", i + 1, dest)
            Path(dest).parent.mkdir(parents=True, exist_ok=True)

            if hasattr(img, "to_filename"):
                img.to_filename(dest)
            elif callable(img):
                img(dest)
            else:
                logger.warning("Output %d (%s) does not support to_filename and is not callable.", i + 1, type(img))
                continue
            saved.append(dest)

        if task.sidecar_enabled:
            logger.info(
                "Writing metadata sidecars: format=%s spec=%s outputs=%d",
                task.sidecar_format,
                task.metadata_spec or "default",
                len(saved),
            )
            _write_sidecars(
                loader,
                scan_id=task.scan_id,
                reco_id=task.reco_id,
                output_paths=saved,
                sidecar_format=task.sidecar_format,
                metadata_spec=task.metadata_spec,
            )

        output_queue.put(ConvertResult(job_id=task.job_id, saved_paths=saved, error=None))
        logger.info("Task completed successfully.")

    except Exception as exc:
        logger.error("Task failed: %s", exc, exc_info=True)
        output_queue.put(ConvertResult(job_id=task.job_id, saved_paths=saved, error=str(exc)))


def _write_sidecars(
    loader: brkapi.BrukerLoader,
    *,
    scan_id: int,
    reco_id: int,
    output_paths: list[str],
    sidecar_format: str,
    metadata_spec: Optional[str],
) -> None:
    if not output_paths:
        logger.warning("Sidecar requested but no outputs were saved.")
        return
    get_metadata = getattr(loader, "get_metadata", None)
    if not callable(get_metadata):
        logger.warning("Metadata sidecar unavailable: loader.get_metadata missing.")
        return
    try:
        meta = get_metadata(
            scan_id,
            reco_id=reco_id,
            spec=metadata_spec if metadata_spec else None,
        )
    except Exception as exc:
        logger.error("Sidecar metadata build failed: %s", exc, exc_info=True)
        return
    if meta is None:
        logger.warning("Sidecar metadata not available.")
        return
    if not isinstance(meta, dict):
        logger.warning("Sidecar metadata is not a mapping.")
        return
    for dest in output_paths:
        try:
            logger.debug("Writing a sidecar")
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            _write_sidecar(Path(dest), meta, sidecar_format=sidecar_format)
        except Exception as exc:
            logger.error("Sidecar write failed for %s: %s", dest, exc, exc_info=True)


def _write_sidecar(path: Path, meta: dict, *, sidecar_format: str) -> None:
    fmt = (sidecar_format or "json").lower()
    suffix = ".json" if fmt == "json" else ".yaml"
    sidecar = path.with_suffix(suffix)
    if path.name.endswith(".nii.gz"):
        sidecar = path.with_name(path.name[:-7] + suffix)
    if fmt == "json":
        sidecar.write_text(json.dumps(meta, indent=2, sort_keys=False), encoding="utf-8")
    else:
        sidecar.write_text(yaml.safe_dump(meta, sort_keys=False), encoding="utf-8")


def _frame_axis_number(scan: ScanLoader, reco_id: int) -> Optional[int]:
    """Data-axis number of the last axis when the reco has a frame axis (index >= 3), else None.

    The viewer reads one cycle volume at a time; the cycle axis is the last axis.
    brkraw 0.6 takes the axis as a name or as this number (``get_dataobj(axis=, frames=)``).
    """
    shape_info = brkapi.shape_resolver.resolve(scan, reco_id=reco_id)
    if not shape_info:
        return None
    _shape, shape_desc = brkapi.image_resolver.normalized_layout(shape_info)
    return len(shape_desc) - 1 if len(shape_desc) > 3 else None


def _read_frame_block(
    scan: ScanLoader,
    reco_id: int,
    frame_start: Optional[int],
    frame_count: Optional[int],
    *,
    frame_axis: object = _UNSET,
    **data_kwargs: object,
):
    """Read ``frame_count`` frames from ``frame_start`` of the last (cycle) axis (None = to the end).

    brkraw 0.6 selection: ``get_dataobj(axis=<last axis>, frames="start:stop")``. The
    slice keeps the axis (size ``frame_count``), as the 0.5 ``cycle_index/cycle_count``
    did. Returns None when the reco has no frame axis. ``frame_axis`` is the already
    resolved axis number (``None`` = no frame axis); omit it to resolve it here.
    """
    axis = _frame_axis_number(scan, reco_id) if frame_axis is _UNSET else frame_axis
    if axis is None:
        return None
    start = int(frame_start or 0)
    stop = "" if frame_count is None else str(start + int(frame_count))
    return scan.get_dataobj(reco_id, axis=axis, frames=f"{start}:{stop}", **data_kwargs)


def _expected_nbytes(scan: ScanLoader, reco_id: int) -> Optional[int]:
    """Size in bytes of the reco's 2dseq, from visu_pars only (no data read, ~0 ms).

    ``prod(VisuCoreSize) * VisuCoreFrameCount * itemsize``. Returns None when any
    of those cannot be read; the caller then does not ask.
    """
    try:
        from brkraw.resolver import datatype

        params = scan.avail[reco_id].file_visu_pars  # type: ignore[attr-defined]
        size = params.get("VisuCoreSize")
        frame_count = params.get("VisuCoreFrameCount")
        word = params.get("VisuCoreWordType")
        itemsize = np.dtype(datatype.WORDTYPE[word]).itemsize
        return int(np.prod(np.asarray(size, dtype=np.int64))) * int(frame_count) * int(itemsize)
    except Exception as exc:
        logger.debug("Expected size unavailable for reco %s: %s", reco_id, exc)
        return None


def _file_nbytes(scan: ScanLoader, reco_id: int) -> Optional[int]:
    """Size in bytes of the reco's 2dseq file, None when it cannot be told."""
    try:
        from brkraw.resolver.image import open_2dseq

        stream = open_2dseq(scan.avail[reco_id])  # type: ignore[attr-defined]
        try:
            size = getattr(stream, "size", None)
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
        return None if size is None else int(size)
    except Exception as exc:
        logger.debug("2dseq size unavailable for reco %s: %s", reco_id, exc)
        return None


def _frames_expected(scan: ScanLoader, reco_id: int) -> int:
    """Frames (cycles) the metadata promises for the reco (1 when it has no frame axis)."""
    try:
        info = getattr(scan, "image_info", {}).get(reco_id)
        if isinstance(info, dict) and info.get("num_cycles") is not None:
            return max(int(info["num_cycles"]), 1)
    except Exception:
        pass
    try:
        meta = brkapi.image_resolver.resolve(scan, reco_id, load_data=False)
        if isinstance(meta, dict):
            return max(int(meta.get("frames_expected") or meta.get("num_cycles") or 1), 1)
    except Exception:
        pass
    return 1


def _truncated_frames(scan: ScanLoader, reco_key: tuple) -> Optional[int]:
    """Frames the metadata promises (M) when the 2dseq is shorter than that, else None.

    Only a multi-frame reco can be read partly. None also when the sizes cannot be told: the
    scan then loads as before.
    """

    def compute():
        reco_id = reco_key[2]
        expected = _expected_nbytes(scan, reco_id)
        actual = _file_nbytes(scan, reco_id)
        if expected is None or actual is None or actual >= expected:
            return None
        frames = _frames_expected(scan, reco_id)
        return frames if frames > 1 else None

    return _memo(("truncated",) + tuple(reco_key), compute)


def _partial_data(scan: ScanLoader, reco_key: tuple, **data_kwargs: object):
    """The complete cycles of a truncated 2dseq (array, or tuple per slicepack), read once and held."""
    held = _held_partial.get(reco_key)
    if held is None:
        held = scan.get_dataobj(reco_key[2], allow_partial=True, **data_kwargs)
        if held is None:
            raise ValueError("No data returned")
        _held_partial[reco_key] = held
    return held


def _available_frames(data: object, slicepack: int = 0) -> int:
    parts = data if isinstance(data, tuple) else (data,)
    part = parts[slicepack if 0 <= slicepack < len(parts) else 0]
    shape = getattr(part, "shape", ())
    return int(shape[3]) if len(shape) >= 4 else 1


def _hook_output_info(scan: ScanLoader, reco_id: int, data_kwargs: dict) -> Optional[dict]:
    """What a converter hook says about its output before reading, when it says.

    A hook module that offers ``get_dataobj_info(scan, reco_id, **kwargs)`` (brkraw-sordino
    does) reports the size of its output without reading. Returns ``nbytes`` (the
    result), ``peak_nbytes`` (the hook's own estimate of its highest memory use: one volume's
    reconstruction + the result buffer + three cache frames, so it is already complete and
    must not be added to ``nbytes``) and ``limit_nbytes`` (the memory the hook allows itself);
    each None when absent or not a number (an older hook). None when the hook does not offer
    the function or it fails; the caller then falls back to the 2dseq size.
    """
    hook = getattr(scan, "_converter_hook", None)
    func = hook.get("get_dataobj") if isinstance(hook, dict) or hasattr(hook, "get") else None
    if func is None:
        return None
    while hasattr(func, "func"):  # functools.partial
        func = getattr(func, "func")
    func = getattr(func, "__func__", func)  # bound method
    module = sys.modules.get(getattr(func, "__module__", "") or "")
    info_func = getattr(module, "get_dataobj_info", None) if module is not None else None
    if not callable(info_func):
        return None
    try:
        info = info_func(scan, reco_id, **data_kwargs)
        if not isinstance(info, dict):
            return {"nbytes": None, "peak_nbytes": None, "limit_nbytes": None}

        def number(name: str) -> Optional[int]:
            value = info.get(name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            return int(value)

        return {name: number(name) for name in ("nbytes", "peak_nbytes", "limit_nbytes")}
    except Exception as exc:
        logger.debug("Hook size unavailable for reco %s: %s", reco_id, exc)
        return None


def _hook_output_nbytes(scan: ScanLoader, reco_id: int, data_kwargs: dict) -> Optional[int]:
    """Bytes a converter hook's ``get_dataobj`` will return, when the hook says."""
    info = _hook_output_info(scan, reco_id, data_kwargs)
    return info["nbytes"] if info else None


def _kept_nbytes(scan: ScanLoader, reco_id: int) -> int:
    """Bytes brkraw keeps for this reco after a read (its cached ``dataobj``), else 0."""
    try:
        info = getattr(scan, "image_info", {}).get(reco_id)
        dataobj = info.get("dataobj") if isinstance(info, dict) else None
        return int(getattr(dataobj, "nbytes", 0) or 0)
    except Exception:
        return 0


def _release_reco(key: tuple) -> None:
    """Free the data the worker holds for one reco. Never raises."""
    nbytes = _held_recos.pop(key, 0)
    _held_hook_keys.pop(key, None)
    _held_hook_data.pop(key, None)
    _held_partial.pop(key, None)
    _full_scans.pop(key, None)
    scan = _held_scans.pop(key, None)
    if scan is None:
        return
    try:
        reco_id = key[2]
        info = getattr(scan, "image_info", {}).get(reco_id)
        if isinstance(info, dict) and info.get("dataobj") is not None:
            # brkraw reads the data again (load_data=True) when ``dataobj`` is None.
            freed = dict(info)
            freed["dataobj"] = None
            scan.image_info[reco_id] = freed  # type: ignore[index]
            logger.debug("Released reco %s (%s bytes)", key, nbytes)
    except Exception as exc:
        logger.debug("Release of reco %s failed: %s", key, exc)


def _reload_dataset(path: str) -> None:
    """Forget the loader and every cache entry of ``path`` (frees held data). Never raises."""
    path = str(path)
    for key in [k for k in list(_held_scans) + list(_held_recos) if k and k[0] == path]:
        _release_reco(key)
    for cache in (_held_recos, _held_scans, _held_hook_keys, _held_hook_data, _held_partial, _full_scans):
        for key in [k for k in cache if k and k[0] == path]:
            cache.pop(key, None)
    for key in [k for k in _meta_cache if path in k]:
        _meta_cache.pop(key, None)
    _loader_cache.pop(path, None)


def _release_others(keep: Optional[tuple], current: tuple) -> None:
    """Free every held reco that is neither ``current`` nor in ``keep`` (None = keep all)."""
    if keep is None:
        return
    wanted = {tuple(k) for k in keep} | {current}
    for key in [k for k in _held_recos if k not in wanted]:
        _release_reco(key)


def _affine_for_request(scan: ScanLoader, task: LoadVolumeRequest, hook_args: dict):
    """Affine (list) for this request, computed once per (reco, space, flips, hook, slicepack)."""
    key = (
        "affine",
        task.path,
        task.scan_id,
        task.reco_id,
        task.space,
        task.subject_type,
        task.subject_pose,
        bool(task.flip_x),
        bool(task.flip_y),
        bool(task.flip_z),
        int(task.slicepack_index or 0),
    ) + _hook_key(task.hook_name, hook_args)

    def compute():
        affine = _resolve_affine_for_space(
            scan,
            reco_id=task.reco_id,
            space=task.space,
            subject_type=task.subject_type,
            subject_pose=task.subject_pose,
            flip_x=task.flip_x,
            flip_y=task.flip_y,
            flip_z=task.flip_z,
            hook_args=hook_args,
        )
        if isinstance(affine, tuple):
            idx = int(task.slicepack_index or 0)
            if idx < 0 or idx >= len(affine):
                idx = 0
            affine = affine[idx]
        if affine is not None:
            try:
                affine = getattr(affine, "tolist", lambda: affine)()
            except Exception:
                pass
        return affine

    return _memo(key, compute)



def _scan_plan(scan: ScanLoader, reco_key: tuple) -> Optional[dict]:
    """What the viewer needs to show a plain scan with its scaled values, from brkraw's layout (no data read).

    ``scale``: the scaling spec of the whole raw 2dseq (shape, slope lists, brkraw's z-axis swap ``zswap``
    and the slice packs as z ranges), for any scan whose slope/offset lists map onto its axes.
    ``layout``: the layout the scan cache serves (preview of frame 0 and Full load) or None; see ``_plan_layout``.
    None when brkraw gives no layout for the reco: the scan then shows what ``get_dataobj`` returns.
    """

    def compute():
        reco_id = reco_key[2]
        try:
            raw = brkapi.raw_layout(scan, reco_id)
            info = brkapi.shape_resolver.resolve(scan, reco_id=reco_id)
            nshape, _desc = brkapi.image_resolver.normalized_layout(info)
        except Exception as exc:
            logger.debug("No raw layout for reco %s: %s", reco_key, exc)
            return None
        shape = [int(n) for n in raw["shape"]]
        nshape = [int(n) for n in nshape]
        try:
            zswap = brkapi.image_resolver.z_swap_axis(list(info["shape_desc"]))  # type: ignore[index]
        except Exception:
            zswap = None
        if zswap is not None:
            swapped = list(shape)
            swapped[2], swapped[zswap] = swapped[zswap], swapped[2]
            if swapped != nshape:
                return None
        elif shape != nshape:
            return None
        packs: Optional[list] = None
        try:
            counts = [int(n) for n in scan.affine_info[reco_id]["num_slices"]]  # type: ignore[attr-defined]
        except Exception:
            counts = [nshape[2]] if len(nshape) > 2 else []
        if counts and len(nshape) > 2 and sum(counts) == nshape[2]:
            edges = np.cumsum([0] + counts)
            packs = [(int(edges[i]), int(edges[i + 1])) for i in range(len(counts))]
        scale = {
            "shape": tuple(shape), "frame_axis": raw.get("frame_axis"), "scale_axis": raw.get("frame_axis"),
            "slope": raw.get("slope", 1.0), "offset_value": raw.get("offset_value", 0.0),
            "zswap": zswap, "packs": packs,
        }
        try:
            scan_cache.scale_grids(scale)
        except Exception as exc:
            logger.debug("Slope/offset of reco %s do not map onto its axes: %s", reco_key, exc)
            scale = None
        names = [str(n) for n in _desc]
        fg = _fg_plan(shape, zswap, packs, names) if len(shape) > 4 else None
        layout = _plan_layout(raw, shape, zswap, packs, scale, fg) if scale is not None else None
        return {"scale": scale, "layout": layout, "fg": fg}

    def safe():
        try:
            return compute()
        except Exception as exc:  # a layout the plan does not understand: the scan loads as before
            logger.debug("No scan plan for reco %s: %s", reco_key, exc)
            return None

    return _memo(("scan-plan",) + tuple(reco_key), safe)


# Conditions that kept a scan out of the V3 preview path (base a2e6582), where each is handled now.
# Line numbers: base = convert_worker.py (viewer.py for the last pair) at a2e6582; now = this file at this head.
#   base :714 validate_layout fails (truncated 2dseq / complex data / no layout)
#         -> truncated: item 2/3, now _plan_layout "truncated" branch (complete frames, scaled): see :816-:830 (_plan_layout)
#         -> complex data: item 6 exception, scan_cache.validate_layout refuses it: see services/scan_cache.py:47-:48
#         -> no layout from brkraw: item 6 exception, _scan_plan returns None (old get_dataobj path)
#   base :718 not 4D                       -> 3D: item 6 exception (no frame axis); 5 or more dimensions: spec V6 item 1,
#         now _plan_layout -> _plan_layout_nd (served by volume; a truncated one stays on the old path there)
#   base :718 frame_axis != 3              -> item 4, now :796-:804 (``direct`` layout, frame axis = normalized axis 3)
#   base :718 frames <= 1                  -> unchanged (nothing to preview or play), now :806
#   base :723 normalized shape differs (z swap) -> item 3, now :796-:798 (rfa) and _scan_plan z-swap check;
#         truncated + z swap: item 6 exception, now :816-:818 (lost frames would be spatial slices)
#   base :728 more than one slice pack     -> item 3/5, now _scan_plan ``packs`` and _plan_layout ``packs``
#   base :1014 preview only without a hook -> unchanged by design (a hook result is not the plain 2dseq): :1219 (and :1119 Full load)
#   base :1101 Full load needs a layout    -> item 3, now :1119-:1122 via scan_cache.open_full (archive with z swap: copied once, then memmapped)
#   base :1147 truncated 2dseq read through brkraw, unscaled -> item 2, now :1446 (_scale_region on old reads)
#   base :1205 scaling only with a preview layout -> item 2, now :850-:851 (_scale_spec) used at :1446 (scale spec independent of the layout)
#   viewer.py base :3886 and :3911 frame_axis != 3 or ndim != 4 -> item 4, now viewer.py :3887 and :3912
#         (frame_axis None or ndim != 4 stays out of the 4-D frame serving; scans with several frame groups are served
#         by volume: viewer.py _serve_full_volume, _full_scaled_series; spec V6)
def _fg_plan(shape: list, zswap: Optional[int], packs: Optional[list], names: list) -> Optional[dict]:
    """Frame groups of a scan with more than one frame axis (data of 5 or more dimensions), no data read.

    ``shape`` is the raw shape (x, y, z, g1, g2, ...), ``names`` the axis names brkraw resolves for the data after its
    z-axis normalization (``image_resolver.normalized_layout``: ``echo``, ``cycle``, ...). ``shape`` of the result is the
    group sizes in that normalized order; ``order`` is brkraw's flatten order for the shown slice pack: the rule of
    ``convert(flatten_fg=True)`` (see ``core.framegroups.flatten_order``) applied to an array laid out like the data as
    brkraw reads them (Fortran order, z axis swapped, cut to the slice pack).
    """
    nshape = list(shape)
    if zswap is not None:
        nshape[2], nshape[zswap] = nshape[zswap], nshape[2]
    fg = tuple(int(n) for n in nshape[3:])
    if len(fg) < 2:
        return None
    strides = [1]
    for n in shape[:-1]:
        strides.append(strides[-1] * int(n))
    probe = np.lib.stride_tricks.as_strided(np.zeros(1, np.int8), shape=tuple(int(n) for n in shape), strides=tuple(strides))
    if zswap is not None:
        probe = np.swapaxes(probe, 2, int(zswap))
    z0, z1 = (packs[0] if packs else (0, probe.shape[2]))
    probe = probe[:, :, int(z0):int(z1)]  # brkraw cuts every slice pack like this, also a single one
    labels = [str(n) for n in names[3:]]
    labels = (labels + [""] * len(fg))[: len(fg)]
    return {"shape": fg, "names": tuple(labels), "order": framegroups.flatten_order(probe)}


def _plan_layout(
    raw: dict, shape: list, zswap: Optional[int], packs: Optional[list], scale: dict, fg: Optional[dict] = None
) -> Optional[dict]:
    """Layout the scan cache serves for a 4D scan: frames on the viewer's frame axis (the last normalized axis).

    Covered: several slice packs (z ranges in ``packs``), brkraw's z-axis swap (the frame axis is then raw axis 2,
    ``frame_axis`` says so), a truncated 2dseq (the complete frames only; ``frames_expected`` is what the metadata
    promises). Not covered, so None and the scan loads as before (item 6): complex data, a truncated 2dseq with the
    z axis swapped (the lost frames would be spatial slices), a frame count of 1, a 2dseq longer than its metadata.

    A scan with more than one frame axis (5 or more dimensions, ``fg`` from ``_fg_plan``) is served by volume: preview
    reads the first volume, Full load maps the 2dseq in place; ``frame_axis`` is the raw axis of the first frame group
    and ``fg_shape``/``fg_names``/``fg_order`` describe the groups. A truncated 2dseq of such a scan stays on the old
    path (which frames are lost depends on the group order the viewer would have to guess; spec V6 item 1): the
    ``size < total`` branch below, ``return None``.
    """
    if len(shape) > 4:
        return _plan_layout_nd(raw, shape, zswap, packs, fg)
    if len(shape) != 4:
        return None  # item 6 (kept on the old path): 3D scans have no frame axis
    rfa = 2 if zswap == 3 else 3  # raw axis that holds the viewer's frames (normalized axis 3)
    if zswap not in (None, 3):
        return None
    # The viewer's frames always run over normalized axis 3 (the old path reports ``data.shape[3]`` as the frame
    # count), whatever brkraw's ``frame_axis`` says. A 4D scan whose brkraw frame axis is not that axis (None:
    # no cycles) is served the same way: frame 0 is index 0 of axis 3, so orientation and values equal the old path;
    # ``scale_axis`` keeps brkraw's own axis for the slope/offset lists. ``direct`` makes the worker read the
    # blocks itself (brkraw's frame read needs cycles).
    direct = zswap is None and raw.get("frame_axis") != 3
    frames = int(shape[rfa])
    if frames <= 1:
        return None
    lay = dict(raw)
    lay.update(
        shape=tuple(shape), frame_axis=rfa, num_frames=frames,
        bytes_per_frame=int(np.prod(shape, dtype=np.int64)) * np.dtype(raw["dtype"]).itemsize // frames,
        zswap=zswap, packs=packs, scale_axis=raw.get("frame_axis"), direct=direct,
    )
    size = int(raw.get("source_member_size") if raw.get("source_member") else raw["source_size"])
    total = int(np.prod(shape, dtype=np.int64)) * np.dtype(raw["dtype"]).itemsize
    if size < total:
        if zswap is not None:
            return None  # item 6 (old path): with the z axis swapped the lost frames would be spatial slices
        per_cycle = total // int(shape[3])
        have = size // per_cycle
        if have < 1:
            return None
        avail = list(shape)
        avail[3] = int(have)
        lay.update(
            shape=tuple(avail), num_frames=int(have), full_shape=tuple(shape), truncated=True,
            frames_expected=frames, bytes_per_frame=per_cycle,
        )
    try:
        return scan_cache.validate_layout(lay)
    except Exception as exc:
        logger.debug("The scan cache cannot serve this layout: %s", exc)
        return None


def _plan_layout_nd(
    raw: dict, shape: list, zswap: Optional[int], packs: Optional[list], fg: Optional[dict]
) -> Optional[dict]:
    """Layout of a scan with several frame groups (5 or more dimensions), served by volume (spec V6 item 1)."""
    if fg is None:
        return None
    nd = len(shape)
    if zswap is not None and not 3 <= int(zswap) < nd:
        return None
    frames = framegroups.flat_count(fg["shape"])
    if frames <= 1:
        return None
    rfa = 2 if zswap == 3 else 3  # raw axis of the first frame group (normalized axis 3)
    total = int(np.prod(shape, dtype=np.int64)) * np.dtype(raw["dtype"]).itemsize
    size = int(raw.get("source_member_size") if raw.get("source_member") else raw["source_size"])
    if size < total:
        # Truncated 2dseq with several frame groups: old path. The complete volumes are the first k of the file order
        # (group 1 fastest), but k is a whole number of rows of the slowest group only by chance, so the volumes that
        # survive are not a rectangular (g1, g2, ...) grid. The group grid (fg_shape), brkraw's flatten order (a rule on
        # the full grid) and the slope/offset lists (``scale_grids``) all need that grid; with the z axis swapped, a lost
        # tail is also spatial slices of several volumes. Evaluated, not assumed: the condition is ``size < total`` here.
        return None
    lay = dict(raw)
    lay.update(
        shape=tuple(shape), frame_axis=rfa, num_frames=int(shape[rfa]), bytes_per_frame=total // int(shape[rfa]),
        zswap=zswap, packs=packs, scale_axis=raw.get("frame_axis"), direct=True,
        fg_shape=tuple(fg["shape"]), fg_names=tuple(fg["names"]), fg_order=fg["order"],
    )
    try:
        return scan_cache.validate_layout(lay)
    except Exception as exc:
        logger.debug("The scan cache cannot serve this layout: %s", exc)
        return None


def _nd_volume(layout: dict, fg_index: tuple, pack: int, opener: object = None) -> np.ndarray:
    """Scaled float32 volume ``(x, y, z)`` of one frame-group index tuple, read straight from the 2dseq.

    ``fg_index`` has one index per frame group in brkraw's normalized order. The raw array is Fortran-ordered, so the
    volume is a block of it: a local file is read through a memmap (only that block is touched); an archive member is
    read as the contiguous slab that holds it (everything up to the swapped z axis for one setting of the later
    groups) with its stream. The slope/offset of the volume's own frames are applied (``scan_cache.normalized_grids``).
    """
    shape = tuple(int(n) for n in layout["shape"])
    nd = len(shape)
    sw = int(layout["zswap"]) if layout.get("zswap") else None
    dtype = np.dtype(layout["dtype"])
    fg = [min(max(int(i), 0), int(n) - 1) for i, n in zip(fg_index, _fg_sizes(layout))]
    fixed: dict = {}
    z_fixed: Optional[int] = None
    for k in range(3, nd):  # normalized axis k: raw axis k, except the swapped one (raw axis 2)
        if sw is not None and k == sw:
            z_fixed = fg[k - 3]
        else:
            fixed[k] = fg[k - 3]
    cut: list = [slice(None), slice(None), z_fixed if sw is not None else slice(None)]
    for k in range(3, nd):
        cut.append(fixed.get(k, slice(None)))
    if layout.get("source_path"):
        mm = np.memmap(str(layout["source_path"]), mode="r", dtype=dtype, offset=int(layout["offset"]), shape=shape, order=layout["order"])
        vol = np.array(mm[tuple(cut)])
    elif opener is not None:
        top = sw if sw is not None else 2
        head = shape[: top + 1]
        slab = int(np.prod(head, dtype=np.int64))
        tail_axes = list(range(top + 1, nd))
        tail_index = [fixed[k] for k in tail_axes]
        tail_shape = [shape[k] for k in tail_axes]
        at = int(np.ravel_multi_index(tail_index, tail_shape, order="F")) if tail_axes else 0
        stream = opener()  # type: ignore[operator]
        try:
            stream.seek(int(layout["offset"]) + at * slab * dtype.itemsize)
            buf = stream.read(slab * dtype.itemsize)
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()
        if len(buf) != slab * dtype.itemsize:
            raise OSError("2dseq ended inside the volume")
        block = np.frombuffer(buf, dtype=dtype).reshape(head, order=layout["order"])
        sub = [slice(None), slice(None), z_fixed if sw is not None else slice(None)]
        for k in range(3, top + 1):
            sub.append(fixed.get(k, slice(None)))
        vol = np.array(block[tuple(sub)])
    else:
        raise ValueError("no way to read the 2dseq")
    packs = layout.get("packs") or []
    z = slice(*packs[pack]) if packs and 0 <= pack < len(packs) else slice(None)
    vol = vol[:, :, z]
    out = vol.astype(np.float32)
    try:
        sg, og = scan_cache.normalized_grids(layout)
    except Exception as exc:
        logger.debug("No scaling for this volume: %s", exc)
        return out
    cut_n = (slice(None), slice(None), z) + tuple(fg)
    s, o = sg[cut_n], og[cut_n]
    if np.all(s == 1.0) and np.all(o == 0.0):
        return out
    return out * np.asarray(s, dtype=np.float32) + np.asarray(o, dtype=np.float32)


def _fg_sizes(layout: dict) -> tuple:
    """Sizes of the frame groups of a layout (normalized order)."""
    return tuple(int(n) for n in layout["fg_shape"])


def _fg_request_index(layout: dict, task: object, first_only: bool) -> tuple:
    """Frame-group indices a request asks for (clipped); ``first_only`` (preview) always the first volume."""
    fg = _fg_sizes(layout)
    if first_only:
        return (0,) * len(fg)
    asked = getattr(task, "fg_index", None)
    if asked is None:
        return (0,) * len(fg)
    return tuple(min(max(int(i), 0), n - 1) for i, n in zip(tuple(asked) + (0,) * len(fg), fg))


def _serve_nd(layout: dict, task: object, *, cached: Optional["scan_cache.CachedScan"], opener: object = None) -> tuple:
    """One volume of a scan with several frame groups: ``(data (x, y, z, 1), slicepacks, frames, None)``.

    ``frames`` is what the frame slider runs over: every frame of the flattened axis, or the first group. A preview
    (no ``cached``) reads only the first volume; a fully loaded scan reads the volume the request names from the memmap.
    """
    fg = _fg_sizes(layout)
    idx = _fg_request_index(layout, task, first_only=cached is None)
    pack = int(getattr(task, "slicepack_index", 0) or 0)
    packs = layout.get("packs") or []
    if pack < 0 or pack >= max(len(packs), 1):
        pack = 0
    if cached is not None:
        vol = cached.volume(idx, pack=pack if packs else None)
    else:
        vol = _nd_volume(layout, idx, pack, opener)
    frames = framegroups.flat_count(fg) if getattr(task, "flatten", False) else int(fg[0])
    return vol[..., np.newaxis], max(len(packs), 1), frames, None


def _preview_layout(scan: ScanLoader, reco_key: tuple) -> Optional[dict]:
    """Layout of a 4D scan the scan cache can serve (preview of frame 0, Full load), else None.

    Plain scans, several slice packs, a z-axis swap and a truncated 2dseq are served (see ``_plan_layout``);
    the rest loads as before.
    """
    plan = _scan_plan(scan, reco_key)
    return None if plan is None else plan["layout"]


def _scale_spec(scan: ScanLoader, reco_key: tuple) -> Optional[dict]:
    plan = _scan_plan(scan, reco_key)
    return None if plan is None else plan["scale"]


def _scale_region(data: object, spec: Optional[dict], pack: int = 0, start: int = 0) -> object:
    """Slope/offset applied to a block of a plain scan (float32, per frame, per slice where Bruker lists that).

    ``data`` is stored values in brkraw's normalized axis order: slice pack ``pack`` on the z axis and the frames
    from ``start`` on the last axis. Only this block is converted. Where the block does not fit the scan's
    axes it is returned as it is (never guess).
    """
    if spec is None or not isinstance(data, np.ndarray) or data.ndim < 3:
        return data
    try:
        sg, og = scan_cache.normalized_grids(spec)
    except Exception as exc:
        logger.debug("No scaling for this block: %s", exc)
        return data
    nshape = sg.shape
    if data.ndim != len(nshape):
        return data
    packs = spec.get("packs")
    key: list = [slice(None), slice(None)]
    if packs and 0 <= int(pack) < len(packs):
        key.append(slice(int(packs[int(pack)][0]), int(packs[int(pack)][1])))
    else:
        key.append(slice(None))
    for axis in range(3, data.ndim):
        if data.shape[axis] == nshape[axis]:
            key.append(slice(None))
        elif axis == data.ndim - 1 and start + data.shape[axis] <= nshape[axis]:
            key.append(slice(int(start), int(start) + int(data.shape[axis])))
        else:
            return data
    if spec.get("zswap") and data.shape[2] < nshape[2] and len(packs or []) <= 1:
        # a truncated 2dseq read the old way with the z axis swapped: brkraw hands back the complete raw frames,
        # which are the first slices of the normalized z axis
        key[2] = slice(0, int(data.shape[2]))
    key_t = tuple(key)
    if sg[key_t].shape != data.shape:
        return data
    s, o = sg[key_t], og[key_t]
    if np.all(s == 1.0) and np.all(o == 0.0):
        return data  # the stored values are the values: no copy, no new dtype
    return data.astype(np.float32) * s + o


def _read_plan_block(layout: dict, task: object, opener: object) -> Optional[np.ndarray]:
    """Stored values of the selected slice pack and the frames ``frame_start..`` read straight from the 2dseq.

    For the layouts brkraw's frame read cannot give: several slice packs (only the selected pack is read), a z-axis
    swap, a truncated 2dseq. A local file is read through a memmap (only the asked block is touched); an archive
    member is read with its stream when the frames are contiguous. None when neither fits (the caller then reads
    with brkraw or does not preview).
    """
    start = max(int(getattr(task, "frame_start", 0) or 0), 0)
    nframes = int(layout["num_frames"])
    count = getattr(task, "frame_count", None)
    stop = nframes if count is None else min(start + max(int(count), 1), nframes)
    start = min(start, nframes - 1)
    shape = tuple(int(n) for n in layout["shape"])
    dtype = np.dtype(layout["dtype"])
    sw = layout.get("zswap")
    packs = layout.get("packs") or []
    pack = int(getattr(task, "slicepack_index", 0) or 0)
    z = slice(*packs[pack]) if packs and 0 <= pack < len(packs) else slice(None)
    fa = int(layout["frame_axis"])
    if layout.get("source_path"):
        mm = np.memmap(str(layout["source_path"]), mode="r", dtype=dtype, offset=int(layout["offset"]), shape=shape, order=layout["order"])
        norm = np.swapaxes(mm, 2, int(sw)) if sw else mm
        return np.array(norm[:, :, z, start:stop])
    if opener is not None and fa == len(shape) - 1 and not sw:
        bpf = int(layout["bytes_per_frame"])
        stream = opener()  # type: ignore[operator]
        try:
            stream.seek(int(layout["offset"]) + start * bpf)
            buf = stream.read((stop - start) * bpf)
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()
        if len(buf) != (stop - start) * bpf:
            raise OSError("2dseq ended inside the frame block")
        block = np.frombuffer(buf, dtype=dtype).reshape(shape[:-1] + (stop - start,), order=layout["order"])
        return np.array(block[:, :, z])
    # An archive member with the z axis swapped: the frames are not contiguous in the stream, so no block read
    # here; the preview then reads frame 0 with brkraw (scaled by the caller) and Full load copies the member
    # once into the scan cache and serves views of that file (``scan_cache.open_full``).
    return None


def _serve_full_block(cached: "scan_cache.CachedScan", task: object) -> tuple:
    """The shown block of a fully loaded plain scan, read from the memmap: ``(data, slicepacks, frames, available)``.

    Only the asked frames of the selected slice pack are copied (float32, scaled per frame/slice); the file is
    not read again by brkraw. ``frame_start``/``frame_count`` None means every frame.
    """
    lay = cached.layout
    nframes = int(cached.num_frames)
    start = max(int(getattr(task, "frame_start", 0) or 0), 0)
    count = getattr(task, "frame_count", None)
    start = min(start, nframes - 1)
    stop = nframes if count is None else min(start + max(int(count), 1), nframes)
    packs = lay.get("packs") or []
    pack = int(getattr(task, "slicepack_index", 0) or 0)
    if pack < 0 or pack >= max(len(packs), 1):
        pack = 0
    norm = cached.normalized(pack=pack if packs else None)
    block = _scale_region(np.array(norm[:, :, :, start:stop]), lay, pack, start)
    expected = int(lay.get("frames_expected") or nframes)
    return block, max(len(packs), 1), expected, (nframes if expected > nframes else None)


def _hook_frame_range(scan: ScanLoader) -> bool:
    """True when the scan's converter hook overrides ``get_dataobj`` and declares ``frame_range``."""
    hook = getattr(scan, "_converter_hook", None)
    try:
        return bool(hook is not None and "get_dataobj" in hook and brkapi.supports_frame_range(scan))
    except Exception:
        return False


def _full_info(cached: "scan_cache.CachedScan", kind: str) -> dict:
    in_place = cached.key is None
    return {
        "layout": dict(cached.layout),
        "path": str(cached.path),
        "key": cached.key,
        "kind": kind,
        "offset": int(cached.layout.get("offset", 0)) if in_place and kind == "raw" else 0,
        "frames": int(cached.num_frames),
    }


def _reopen_plain(task: object, layout: dict) -> Optional[tuple]:
    """A valid cache entry for the plain scan (a copy made by an earlier Full load), or None."""
    try:
        cached = scan_cache.lookup(layout, study=task.path, scan_id=task.scan_id, reco_id=task.reco_id)  # type: ignore[attr-defined]
    except Exception as exc:
        logger.debug("Scan cache lookup failed: %s", exc)
        return None
    return None if cached is None else ("", cached, "raw")


def _hook_key_inputs(task: object, scan: ScanLoader, hook_args: dict) -> dict:
    """What identifies a hook result in the scan cache: study, scan, reco, source file, hook, options."""
    path = task.path  # type: ignore[attr-defined]
    ki: dict = {
        "study": path, "scan_id": task.scan_id, "reco_id": task.reco_id,  # type: ignore[attr-defined]
        "hook_name": task.hook_name, "hook_options": dict(hook_args), "frame_axis": 3,  # type: ignore[attr-defined]
        "slicepack": int(getattr(task, "slicepack_index", 0) or 0),
    }
    try:
        lay = brkapi.raw_layout(scan, task.reco_id)  # type: ignore[attr-defined]
        for name in ("source_path", "source_member", "source_size", "source_mtime_ns"):
            ki[name] = lay.get(name)
        ki["source_crc"] = lay.get("source_member_crc")
    except Exception:
        pass
    hook = getattr(scan, "_converter_hook", None)
    try:
        func = hook.get("get_dataobj") if hook is not None else None
        while hasattr(func, "func"):
            func = getattr(func, "func")
        func = getattr(func, "__func__", func)
        module = sys.modules.get(getattr(func, "__module__", "") or "")
        ki["hook_version"] = str(getattr(module, "__version__", "") or "") or None
    except Exception:
        ki["hook_version"] = None
    return ki


def _reopen_hook(task: object, scan: ScanLoader, reco_key: tuple, hook_args: dict) -> Optional[tuple]:
    try:
        cached = scan_cache.lookup_result(_hook_key_inputs(task, scan, hook_args))
    except Exception as exc:
        logger.debug("Scan cache lookup failed: %s", exc)
        return None
    return None if cached is None else (_hook_key(task.hook_name, hook_args), cached, "npy")  # type: ignore[attr-defined]


def _confirm_result(
    task: object,
    scan: ScanLoader,
    reco_key: tuple,
    hook_args: dict,
    data_kwargs: dict,
    enable_hook: bool,
    already_loaded: bool,
) -> Optional[LoadVolumeResult]:
    """The "continue?" answer when the load would pass a memory limit, else None (load it)."""
    ask_size = task.memory_limit_bytes > 0  # type: ignore[attr-defined]
    ask_peak = enable_hook and task.peak_limit_bytes > 0  # type: ignore[attr-defined]
    if not (ask_size or ask_peak) or task.memory_confirmed or already_loaded:  # type: ignore[attr-defined]
        return None

    def expected_sizes() -> tuple:
        # (result bytes, the hook's peak bytes, the hook's own limit): the last two
        # are None when the hook does not say (older brkraw-sordino).
        if enable_hook:
            # a hook can change shape and dtype: ask the hook first
            info = _hook_output_info(scan, task.reco_id, data_kwargs)  # type: ignore[attr-defined]
            if info is not None and info["nbytes"] is not None:
                return info["nbytes"], info["peak_nbytes"], info["limit_nbytes"]
            if info is not None:
                return _expected_nbytes(scan, task.reco_id), info["peak_nbytes"], info["limit_nbytes"]  # type: ignore[attr-defined]
        return _expected_nbytes(scan, task.reco_id), None, None  # type: ignore[attr-defined]

    expected, peak, hook_limit = _memo(
        ("nbytes",) + reco_key + _hook_key(task.hook_name, hook_args), expected_sizes  # type: ignore[attr-defined]
    )
    held_other = int(sum(v for k, v in _held_recos.items() if k != reco_key))
    held_other += max(int(task.other_held_bytes or 0), 0)  # type: ignore[attr-defined]  # array layers held by main
    hook_refuses = peak is not None and hook_limit is not None and peak > hook_limit
    size_over = ask_size and isinstance(expected, int) and expected + held_other > task.memory_limit_bytes  # type: ignore[attr-defined]
    peak_over = ask_peak and peak is not None and peak + held_other > task.peak_limit_bytes  # type: ignore[attr-defined]
    if hook_refuses and (size_over or peak_over):
        # The hook will stop this itself and say what to change; asking first would
        # only delay that message.
        logger.info("Hook peak %s is over its own limit %s: not asking, the hook reports it", peak, hook_limit)
        return None
    if not (size_over or peak_over):
        return None
    reason = "both" if size_over and peak_over else ("size" if size_over else "peak")
    logger.info(
        "Load needs confirmation (%s): %s bytes, peak %s, %s held; limits %s and %s",
        reason,
        expected,
        peak,
        held_other,
        task.memory_limit_bytes,  # type: ignore[attr-defined]
        task.peak_limit_bytes,  # type: ignore[attr-defined]
    )
    return LoadVolumeResult(
        job_id=task.job_id,  # type: ignore[attr-defined]
        shm_name=None,
        shape=(),
        dtype="",
        needs_confirm=True,
        estimated_bytes=expected,
        limit_bytes=task.memory_limit_bytes,  # type: ignore[attr-defined]
        held_bytes=held_other,
        reason=reason,
        peak_bytes=peak,
        peak_limit_bytes=task.peak_limit_bytes,  # type: ignore[attr-defined]
    )


def _member_opener(scan: ScanLoader, reco_id: int):
    from brkraw.resolver.image import open_2dseq

    return lambda: open_2dseq(scan.avail[reco_id])  # type: ignore[attr-defined]


def _process_full_load(task: FullLoadRequest, output_queue: multiprocessing.Queue) -> None:
    """Full load of one reco into the scan cache and a read-only memmap; progress and cancel per block."""
    reco_key = (task.path, task.scan_id, task.reco_id)
    last = [0.0]

    def progress(done: int, total: int) -> None:
        now = time.monotonic()
        if done >= total or now - last[0] >= 0.1:
            last[0] = now
            output_queue.put(FullLoadProgress(job_id=task.job_id, done=int(done), total=int(total)))

    try:
        loader = _get_loader(task.path)
        enable_hook = bool(task.hook_name)
        scan = _ensure_hook_state(loader, task.scan_id, enable_hook=enable_hook)
        hook_args = task.hook_args or {}
        this_hook = _hook_key(task.hook_name, hook_args)
        _release_others(task.keep, reco_key)
        if not enable_hook:
            layout = _preview_layout(scan, reco_key)
            if layout is None:
                raise ValueError("Full load is not available for this scan (its 2dseq cannot be memory-mapped)")
            opener = _member_opener(scan, task.reco_id) if layout.get("source_member") else None
            cached = scan_cache.open_full(
                layout, study=task.path, scan_id=task.scan_id, reco_id=task.reco_id,
                opener=opener, progress=progress, cancel=_cancelled,
            )
            kind = "raw"
        else:
            data_kwargs = _filter_hook_kwargs(scan.get_dataobj, hook_args)
            for name in ("flip_x", "flip_y", "flip_z"):
                data_kwargs.pop(name, None)
            held = _held_hook_data.get(reco_key)
            already = held is not None and held[0] == this_hook
            if not already:
                confirm = _confirm_result(task, scan, reco_key, hook_args, data_kwargs, True, False)
                if confirm is not None:
                    output_queue.put(FullLoadResult(job_id=task.job_id, confirm=confirm))
                    return
                if _cancelled():
                    raise scan_cache.LoadCancelled("load cancelled")
                if _hook_accepts(scan, "progress"):
                    def hook_progress(done: int, total: int) -> None:
                        progress(done, total)
                        if _cancelled():
                            raise scan_cache.LoadCancelled("load cancelled")

                    data_kwargs["progress"] = hook_progress
                    blocking = False
                else:
                    # indeterminate: total 0 tells main there is no percent; Cancel restarts this process
                    output_queue.put(FullLoadProgress(job_id=task.job_id, done=0, total=0))
                    blocking = True
                _mark_blocking(blocking)
                try:
                    if _cancelled():  # pressed between the check above and the mark: nobody restarts us
                        raise scan_cache.LoadCancelled("load cancelled")
                    data = scan.get_dataobj(task.reco_id, **data_kwargs)
                finally:
                    _mark_blocking(False)
                if data is None:
                    raise ValueError("No data returned")
            else:
                data = held[1]  # type: ignore[index]
            if isinstance(data, tuple):
                idx = int(task.slicepack_index or 0)
                data = data[idx if 0 <= idx < len(data) else 0]
            ki = _hook_key_inputs(task, scan, hook_args)
            ki["frame_axis"] = 3 if np.ndim(data) >= 4 else None
            cached = scan_cache.store_result(
                np.asarray(data), key_inputs=ki, progress=progress, cancel=_cancelled,
            )
            del data
            kind = "npy"
        _full_scans[reco_key] = (this_hook, cached)
        _held_recos.setdefault(reco_key, 0)
        _held_scans[reco_key] = scan
        _held_hook_keys.setdefault(reco_key, set()).add(this_hook)
        output_queue.put(FullLoadResult(job_id=task.job_id, info=_full_info(cached, kind)))
    except scan_cache.LoadCancelled:
        output_queue.put(FullLoadResult(job_id=task.job_id, cancelled=True))
    except Exception as exc:
        logger.error("Full load failed: %s", exc, exc_info=True)
        output_queue.put(FullLoadResult(job_id=task.job_id, error=str(exc)))


def _process_load_volume(task: LoadVolumeRequest, output_queue: multiprocessing.Queue) -> None:
    try:
        loader = _get_loader(task.path)
        logger.debug(
            "Load volume: scan=%s reco=%s frame_start=%s frame_count=%s slicepack=%s space=%s",
            task.scan_id,
            task.reco_id,
            task.frame_start,
            task.frame_count,
            task.slicepack_index,
            task.space,
        )
        enable_hook = bool(task.hook_name)
        scan = _ensure_hook_state(loader, task.scan_id, enable_hook=enable_hook)
        hook_args = task.hook_args or {}
        reco_key = (task.path, task.scan_id, task.reco_id)
        # first free what the layers no longer shown hold, then count what stays.
        _release_others(task.keep, reco_key)
        data_kwargs = _filter_hook_kwargs(scan.get_dataobj, hook_args)
        # flip_* are affine-only options; never pass them to get_dataobj.
        for key in ("flip_x", "flip_y", "flip_z"):
            data_kwargs.pop(key, None)
        this_hook = _hook_key(task.hook_name, hook_args)
        already_loaded = reco_key in _held_recos and this_hook in _held_hook_keys.get(reco_key, ())
        # Preview first: a plain scan the scan cache can serve (one frame block now, a memmap on Full load)
        # and a hook that declares ``frame_range`` (frames 0:1 now, the whole series on Full load) need
        # no memory question for the preview; the question stays for what really reconstructs.
        preview_mode: Optional[str] = None
        reopened: Optional[tuple] = None
        hook_no_preview = False
        play_layout = None
        if task.preview and not enable_hook:
            play_layout = _preview_layout(scan, reco_key)
            if play_layout is not None:
                reopened = _reopen_plain(task, play_layout)
                preview_mode = None if reopened is not None else "plain"
        elif enable_hook and task.preview:
            try:
                has_get = "get_dataobj" in getattr(scan, "_converter_hook", None)  # type: ignore[operator]
            except Exception:
                has_get = False
            if has_get:
                reopened = _reopen_hook(task, scan, reco_key, hook_args)
            if _hook_frame_range(scan):
                preview_mode = None if reopened is not None else "hook"
            else:
                hook_no_preview = has_get
        if reopened is not None:
            _full_scans[reco_key] = (this_hook, reopened[1])
        full_entry = _full_scans.get(reco_key)
        full_here = full_entry[1] if full_entry is not None and full_entry[0] == this_hook else None
        if hook_no_preview and reopened is None and full_here is None:
            # No preview for this hook: main runs the whole reconstruction as a Full load (progress, Cancel).
            output_queue.put(
                LoadVolumeResult(job_id=task.job_id, shm_name=None, shape=(), dtype="", hook_no_preview=True, needs_full=True)
            )
            return
        if reopened is not None or full_here is not None:
            hook_no_preview = False
        if preview_mode is None and full_here is None:
            confirm = _confirm_result(task, scan, reco_key, hook_args, data_kwargs, enable_hook, already_loaded)
            if confirm is not None:
                output_queue.put(confirm)
                return
        if hook_args:
            logger.debug("Viewer hook args=%s filtered_data=%s", hook_args, data_kwargs)
        served: Optional[tuple] = None  # (data, slicepacks, frames, frames_available) read without brkraw
        nd_layout: Optional[dict] = None  # layout of a scan with several frame groups, served by volume
        plan_fg: Optional[dict] = None  # its frame groups, also when the scan loads the old way
        if not enable_hook:
            plan = _scan_plan(scan, reco_key)
            plan_fg = None if plan is None else plan.get("fg")
        if not enable_hook and full_here is not None and full_here.fg_shape:
            nd_layout = full_here.layout
            served = _serve_nd(nd_layout, task, cached=full_here)  # a view of the memmap, nothing is reread
        elif (
            not enable_hook and preview_mode == "plain" and play_layout is not None and play_layout.get("fg_shape")
        ):
            nd_layout = play_layout
            opener = _member_opener(scan, task.reco_id) if play_layout.get("source_member") else None
            served = _serve_nd(nd_layout, task, cached=None, opener=opener)  # preview: the first volume only
        elif not enable_hook and full_here is not None and full_here.raw.ndim == 4:
            served = _serve_full_block(full_here, task)  # a fully loaded scan: a view of the memmap, nothing is reread
        elif preview_mode == "plain" and play_layout is not None and (
            play_layout.get("zswap") or play_layout.get("truncated") or play_layout.get("direct")
            or len(play_layout.get("packs") or []) > 1
        ):
            opener = _member_opener(scan, task.reco_id) if play_layout.get("source_member") else None
            block = _read_plan_block(play_layout, task, opener)
            if block is not None:
                expected = int(play_layout.get("frames_expected") or play_layout["num_frames"])
                avail = int(play_layout["num_frames"])
                start = min(max(int(task.frame_start or 0), 0), avail - 1)
                block = _scale_region(block, play_layout, int(task.slicepack_index or 0), start)
                served = (block, max(len(play_layout.get("packs") or []), 1), expected, avail if expected > avail else None)
        num_cycles = None
        allow_cycle_slice = False
        try:
            image_info = getattr(scan, "image_info", {}).get(task.reco_id)
        except Exception:
            image_info = None
        if isinstance(image_info, dict):
            if image_info.get("num_cycles") is not None:
                num_cycles = int(image_info.get("num_cycles") or 0)
            allow_cycle_slice = image_info.get("dataobj") is None
        if num_cycles is None:
            try:
                meta_info = brkapi.image_resolver.resolve(scan, task.reco_id, load_data=False)
                if isinstance(meta_info, dict) and meta_info.get("num_cycles") is not None:
                    num_cycles = int(meta_info.get("num_cycles") or 0)
                if isinstance(meta_info, dict) and meta_info.get("dataobj") is None:
                    allow_cycle_slice = True
            except Exception:
                pass
        if num_cycles is not None and num_cycles > 1:
            allow_cycle_slice = True
        data = None
        scaled_done = False
        block_start = 0
        hook_total: Optional[int] = None
        if served is not None:
            data, scaled_done = served[0], True
        elif enable_hook:
            # The hook is read once, for every frame, and the worker keeps the result; main
            # gets the frame it shows (``_hook_block``). Never ask the hook for one frame: a
            # hook such as sordino honors ``frames=`` and the slider would then show it
            # frozen. A request for the held result (a later frame) reads nothing.
            held = _held_hook_data.get(reco_key)
            if held is not None and held[0] == this_hook:
                data = held[1]
            elif full_here is not None:
                data = full_here.raw  # the hook result memmapped from the scan cache: nothing is read again
            else:
                if preview_mode == "hook":
                    # frame_range hook: only the asked frames, not held (Full load reads the whole series)
                    hook_axis = _memo(("axis",) + reco_key + this_hook, lambda: _frame_axis_number(scan, task.reco_id))
                    data = _read_frame_block(
                        scan, task.reco_id, max(int(task.frame_start or 0), 0),
                        max(int(task.frame_count or 1), 1), frame_axis=hook_axis, **data_kwargs,
                    )
                    if data is None:
                        preview_mode = None
                if preview_mode != "hook":
                    _drop_hook_result(reco_key)  # one hook result per reco: let the old one go first
                    data = scan.get_dataobj(task.reco_id, **data_kwargs)
                    if data is not None:
                        _held_hook_data[reco_key] = (this_hook, data)
        else:
            _drop_hook_result(reco_key)  # a plain load does not need the hook's result
        # frame_start and frame_count both None = all frames. Never turn that into one frame.
        want_all_frames = task.frame_start is None and task.frame_count is None
        if plan_fg is not None and served is None and not enable_hook:
            want_all_frames = True  # several frame groups the old way: the whole series, main picks the volume
        partial_expected = None if enable_hook or served is not None else _truncated_frames(scan, reco_key)
        partial_available: Optional[int] = None
        if served is not None:
            partial_available = served[3]
        if (
            not enable_hook
            and served is None
            and partial_expected is None
            and num_cycles is not None
            and num_cycles > 1
            and allow_cycle_slice
            and not want_all_frames
        ):
            try:
                frame_axis = _memo(
                    ("axis",) + reco_key + _hook_key(task.hook_name, hook_args),
                    lambda: _frame_axis_number(scan, task.reco_id),
                )
                data = _read_frame_block(
                    scan,
                    task.reco_id,
                    task.frame_start,
                    task.frame_count,
                    frame_axis=frame_axis,
                    **data_kwargs,
                )
                block_start = int(task.frame_start or 0)
            except ValueError as exc:
                if "split:" not in str(exc) and "cycle" not in str(exc):
                    raise
                data = None
        if data is None and not enable_hook and partial_expected is not None:
            full = _partial_data(scan, reco_key, **data_kwargs)
            partial_available = _available_frames(full, int(task.slicepack_index or 0))
            if want_all_frames:
                data = full
            else:
                # a start in the lost frames gets the last acquired frame; main sees from
                # ``frames_available`` that the frame it asked for was not acquired.
                start = min(int(task.frame_start or 0), partial_available - 1)
                block_start = start
                stop = (
                    partial_available
                    if task.frame_count is None
                    else min(start + max(int(task.frame_count), 1), partial_available)
                )
                if isinstance(full, tuple):
                    data = tuple(p[:, :, :, start:stop] if getattr(p, "ndim", 0) >= 4 else p for p in full)
                else:
                    data = full[:, :, :, start:stop] if getattr(full, "ndim", 0) >= 4 else full
        if data is None and not enable_hook:
            data = scan.get_dataobj(
                task.reco_id,
                **data_kwargs,
            )
        if data is None:
            output_queue.put(
                LoadVolumeResult(
                    job_id=task.job_id,
                    shm_name=None,
                    shape=(),
                    dtype="",
                    frames=1,
                    error="No data returned",
                )
            )
            return
        slicepacks = len(data) if isinstance(data, tuple) else 1
        pack_idx = 0
        if served is not None:
            slicepacks = served[1]
        if isinstance(data, tuple):
            idx = int(task.slicepack_index or 0)
            if idx < 0 or idx >= len(data):
                idx = 0
            data = data[idx]
            pack_idx = idx
        if enable_hook and preview_mode == "hook":
            hook_total = max(int(num_cycles or 1), 1)  # the block is the frames asked for; N is the scan's
        elif enable_hook:
            data, hook_total = _hook_block(data, task)
        frames = 1
        try:
            if hook_total is not None:
                frames = hook_total  # of the whole hook result, not of the block main gets
            elif hasattr(data, "shape") and len(data.shape) >= 4:
                frames = int(data.shape[3])
            elif num_cycles is not None and num_cycles > 1:
                # Only use num_cycles when data has no explicit frame axis.
                frames = int(num_cycles)
        except Exception:
            frames = 1
        if served is not None:
            frames = int(served[2])  # every frame the scan should have (a truncated 2dseq: the metadata's count)
        elif partial_expected is not None:
            frames = int(partial_expected)  # the slider keeps every frame the scan should have
        elif play_layout is not None and (preview_mode == "plain" or reopened is not None):
            frames = int(play_layout["num_frames"])
        logger.debug(
            "Load volume meta: num_cycles=%s allow_cycle_slice=%s data_shape=%s frames=%s",
            num_cycles,
            allow_cycle_slice,
            getattr(data, "shape", None),
            frames,
        )
        logger.debug("Load volume result: shape=%s slicepacks=%s frames=%s", getattr(data, "shape", None), slicepacks, frames)
        affine = _affine_for_request(scan, task, hook_args)
        # what brkraw keeps for this reco, and the hook's whole result, are the copies the worker holds.
        _held_recos[reco_key] = _held_bytes(reco_key, scan, task.reco_id)
        _held_scans[reco_key] = scan
        if preview_mode != "hook":
            _held_hook_keys.setdefault(reco_key, set()).add(this_hook)
        if full_here is not None:
            _held_recos.setdefault(reco_key, 0)
            _held_scans[reco_key] = scan
        if not enable_hook and not scaled_done:
            if play_layout is not None and preview_mode == "plain":
                data = _scale_region(data, play_layout, pack_idx, int(task.frame_start or 0))
            else:
                # every other plain read (single frame, the old frame/full read, a truncated 2dseq read the old way):
                # the stored values get the same slope/offset, per block; ``_scale_region`` cuts the grids to the
                # complete frames the block holds.
                data = _scale_region(data, _scale_spec(scan, reco_key), pack_idx, block_start)
        fg_meta: Optional[tuple] = None  # (group sizes, axis names, flatten order) of a scan with several frame groups
        if nd_layout is not None:
            fg_meta = (nd_layout["fg_shape"], nd_layout["fg_names"], nd_layout["fg_order"])
        elif plan_fg is not None and getattr(data, "ndim", 0) >= 5:
            fg_meta = (tuple(int(n) for n in data.shape[3:]), plan_fg["names"], plan_fg["order"])
        shm_name = create_shared_array(data)
        out_shape, out_dtype = tuple(cast(np.ndarray, data).shape), str(data.dtype)
        del data  # the block now has the values; keep no second reference in this frame
        output_queue.put(
            LoadVolumeResult(
                job_id=task.job_id,
                shm_name=shm_name,
                shape=out_shape,
                dtype=out_dtype,
                affine=affine,
                slicepacks=slicepacks,
                frames=frames,
                frames_available=partial_available,
                error=None,
                preview=preview_mode is not None,
                hook_no_preview=hook_no_preview,
                full=_full_info(reopened[1], reopened[2]) if reopened is not None else None,
                fg_shape=None if fg_meta is None else tuple(int(n) for n in fg_meta[0]),
                fg_names=None if fg_meta is None else tuple(fg_meta[1]),
                fg_order=None if fg_meta is None else str(fg_meta[2]),
            )
        )
    except Exception as exc:
        logger.error("Load volume failed: %s", exc, exc_info=True)
        output_queue.put(
            LoadVolumeResult(
                job_id=task.job_id,
                shm_name=None,
                shape=(),
                dtype="",
                affine=None,
                slicepacks=1,
                frames=1,
                error=str(exc),
            )
        )


def _timecourse_view(
    scan: ScanLoader, task: TimecourseRequest, held: object = None, grids: object = None
) -> tuple:
    """The held reco as a view on the displayed (RAS-reoriented) grid; nothing is copied.

    brkraw keeps a fully read reco in ``image_info`` (the one copy the worker holds);
    the reorientation is flips and a transpose, so the result is a view of that array.
    With ``held`` (a converter hook's whole result) that result is used instead and
    the affine is the hook's.
    """
    reco_key = (task.path, task.scan_id, task.reco_id)
    spec = None
    if held is not None:
        data = held  # the hook's whole result (or the memmap of a fully loaded scan): not read again
    elif _truncated_frames(scan, reco_key) is not None:
        data = _partial_data(scan, reco_key)  # the available frames only; the timecourse is shorter
    else:
        data = scan.get_dataobj(task.reco_id)
        spec = _scale_spec(scan, reco_key)  # stored values: scaled like every other shown scan
    if data is None:
        raise ValueError("No data returned")
    if isinstance(data, tuple):
        idx = int(task.slicepack_index or 0)
        data = data[idx if 0 <= idx < len(data) else 0]
    pack_idx = max(int(task.slicepack_index or 0), 0)
    if spec is not None:
        try:
            sg, og = scan_cache.normalized_grids(spec)
            packs = spec.get("packs")
            if packs and pack_idx < len(packs):
                sg, og = sg[:, :, packs[pack_idx][0]:packs[pack_idx][1]], og[:, :, packs[pack_idx][0]:packs[pack_idx][1]]
            if np.shape(data) == sg.shape:
                grids = (sg, og)
        except Exception:
            logger.debug("No scaling for the time course", exc_info=True)
    hook_args = dict(task.hook_args or {}) if held is not None else {}
    key = (
        "tc-affine",
        task.path,
        task.scan_id,
        task.reco_id,
        task.space,
        task.subject_type,
        task.subject_pose,
        bool(task.flip_x),
        bool(task.flip_y),
        bool(task.flip_z),
        int(task.slicepack_index or 0),
    ) + (_hook_key(task.hook_name, hook_args) if held is not None else ())

    def compute():
        affine = _resolve_affine_for_space(
            scan,
            reco_id=task.reco_id,
            space=task.space,
            subject_type=task.subject_type,
            subject_pose=task.subject_pose,
            flip_x=task.flip_x,
            flip_y=task.flip_y,
            flip_z=task.flip_z,
            hook_args=hook_args,
        )
        if isinstance(affine, tuple):
            idx = int(task.slicepack_index or 0)
            affine = affine[idx if 0 <= idx < len(affine) else 0]
        return None if affine is None else np.asarray(affine, dtype=float)

    affine = _memo(key, compute)
    arr = np.asarray(data)
    unit = grids is None or (np.all(grids[0] == 1.0) and np.all(grids[1] == 0.0))  # type: ignore[index]
    if affine is None:
        return arr, (None if unit else scan_cache.GridScaler(*grids))  # type: ignore[misc]
    from brkraw_viewer.utils.orientation import reorient_to_ras

    view, _ = reorient_to_ras(arr, affine)
    if unit:
        return view, None
    sview, _ = reorient_to_ras(np.asarray(grids[0]), affine)  # type: ignore[index]
    oview, _ = reorient_to_ras(np.asarray(grids[1]), affine)  # type: ignore[index]
    return view, scan_cache.GridScaler(sview, oview)


def _roi_timecourse(
    task: TimecourseRequest, view: np.ndarray, scaler: object = None, order: str = "F"
) -> TimecourseResult:
    """Per-frame mean and SD over a 2D mask on one display slice (4D statistics, computed in the worker).

    Reads only the masked voxels of that slice (mask voxels x frames), never the volume.
    NaN or infinite values are left out per frame; a frame with none left gives NaN.
    With several frame groups (``view`` of 5 or more dimensions) the frames are the flattened axis in ``order``
    (``task.flatten``) or the first group with the other group indices fixed (``task.extra_indices``).
    """
    axis = int(task.roi_axis if task.roi_axis is not None else 2)
    if axis not in (0, 1, 2):
        raise ValueError(f"roi_axis must be 0, 1 or 2, got {axis}")
    index = int(task.roi_index)
    if not 0 <= index < view.shape[axis]:
        raise ValueError(f"roi_index {index} is outside the data {view.shape[:3]}")
    from brkraw_viewer.core.roi import roi_slice_range

    first, last = roi_slice_range(index, int(task.roi_thickness), int(view.shape[axis]))
    mask = np.asarray(task.roi_mask, dtype=bool)
    flat = bool(task.flatten) and view.ndim > 4
    tail = framegroups.reduce_tail(view.shape[3:], flat, task.extra_indices)
    parts = []
    for sl in range(first, last + 1):  # only the slices of the ROI are read
        cut: list = [slice(None)] * view.ndim
        cut[axis] = sl
        cut[3:] = tail
        plane = view[tuple(cut)]  # (a, b, frames[, groups]); basic slicing is a view (np.take would copy)
        if mask.shape != plane.shape[:2]:
            raise ValueError(f"roi_mask shape {mask.shape} does not match the slice {plane.shape[:2]}")
        got = np.asarray(plane[mask], dtype=np.float64)  # (n_mask, frames[, groups]): only the ROI
        if scaler is not None:
            got = scaler.apply(tuple(cut), got, mask)  # slope/offset of the picked voxels only
        parts.append(got)
    picked = parts[0] if len(parts) == 1 else np.concatenate(parts, axis=0)  # (n_mask x slices, frames[, groups])
    if picked.ndim > 2:
        picked = framegroups.flatten_tail(picked, picked.ndim - 1, order)  # (n_mask, every frame)
    finite = np.isfinite(picked)
    counts = finite.sum(axis=0)
    sums = np.where(finite, picked, 0.0).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        means = np.where(counts > 0, sums / np.maximum(counts, 1), np.nan)
        dev = np.where(finite, picked - np.where(counts > 0, means, 0.0), 0.0)
        ss = (dev * dev).sum(axis=0)
        sds = np.where(counts > 1, np.sqrt(ss / np.maximum(counts - 1, 1)), np.where(counts == 1, 0.0, np.nan))
    return TimecourseResult(
        job_id=task.job_id,
        values=[float(v) for v in means],
        index=tuple(task.index),
        frames=int(picked.shape[1]),
        error=None,
        n_mask=int(mask.sum()) * (last - first + 1),
        n_per_frame=[int(c) for c in counts],
        sd_per_frame=[float(v) for v in sds],
    )


def _tc_flatten_order(scan: ScanLoader, reco_key: tuple, full: Optional[tuple], want: tuple, held: object) -> str:
    """brkraw's ``convert -F`` order for the data a time course reads: the loaded scan's own, else the plan's, else
    the rule applied to the held array (a hook result)."""
    if full is not None and full[0] == want and getattr(full[1], "fg_shape", ()):
        return full[1].fg_order
    if held is None:
        plan = _scan_plan(scan, reco_key)
        if plan is not None and plan.get("fg") is not None:
            return str(plan["fg"]["order"])
        return "F"
    return framegroups.flatten_order(np.asarray(held))


def _process_timecourse(task: TimecourseRequest, output_queue: multiprocessing.Queue) -> None:
    """One voxel's values over the frames, from the held array (no file, no full copy)."""
    try:
        reco_key = (task.path, task.scan_id, task.reco_id)
        held = None
        scaler = None
        want = _hook_key(task.hook_name, task.hook_args) if task.hook_name else _hook_key(None, {})
        full = _full_scans.get(reco_key)
        grids = None
        lost_of: Optional[int] = None  # frames the metadata promises when a fully loaded 2dseq is truncated
        if full is not None and full[0] == want:
            # fully loaded: read only the asked voxels from the read-only memmap, scaled per frame/slice
            cached = full[1]
            pack = int(task.slicepack_index or 0) if cached.packs else None
            held = cached.normalized(pack=pack)  # brkraw's axis order and the selected slice pack: views
            grids = tuple(cached.normalized(g, pack=pack) for g in cached.raw_grids())
            promised = cached.layout.get("frames_expected")
            lost_of = int(promised) if promised and int(promised) > int(cached.num_frames) else None
        elif task.hook_name:
            # With a hook on, main shows one frame of the hook's result: answer from the whole
            # result the worker holds, never by reading the hook or the plain 2dseq again.
            entry = _held_hook_data.get(reco_key)
            if entry is None or entry[0] != _hook_key(task.hook_name, task.hook_args):
                raise ValueError("The hook result is not held any more; reload the scan with the hook on.")
            held = entry[1]
        loader = _get_loader(task.path)
        scan = _ensure_hook_state(loader, task.scan_id, enable_hook=bool(task.hook_name))
        view, scaler = _timecourse_view(scan, task, held, grids)
        expected = _truncated_frames(scan, reco_key) if held is None else lost_of
        if held is None:
            _held_hook_keys.setdefault(reco_key, set()).add(_hook_key(None, {}))  # it also holds the plain 2dseq
        _held_recos[reco_key] = max(_held_recos.get(reco_key, 0), _held_bytes(reco_key, scan, task.reco_id))
        _held_scans[reco_key] = scan
        if view.ndim < 4:
            raise ValueError("Timecourse requires 4D data.")
        order = _tc_flatten_order(scan, reco_key, full, want, held) if view.ndim > 4 and task.flatten else "F"
        if task.roi_mask is not None:
            output_queue.put(
                dataclasses.replace(_roi_timecourse(task, view, scaler, order), frames_expected=expected)
            )
            return
        xi, yi, zi = (int(v) for v in task.index)
        for axis, value in enumerate((xi, yi, zi)):
            if not 0 <= value < view.shape[axis]:
                raise ValueError(f"index {task.index} is outside the data {view.shape[:3]}")
        # the frame axis (4 dimensions), or with several frame groups the flattened axis or the first group with
        # the other group indices fixed
        slicer: list = [xi, yi, zi] + framegroups.reduce_tail(
            view.shape[3:], bool(task.flatten) and view.ndim > 4, task.extra_indices
        )
        series = np.asarray(view[tuple(slicer)], dtype=np.float64)
        if scaler is not None:
            series = scaler.apply(tuple(slicer), series)
        series = framegroups.flatten_tail(series, series.ndim, order).reshape(-1)
        output_queue.put(
            TimecourseResult(
                job_id=task.job_id,
                values=series.tolist(),
                index=(xi, yi, zi),
                frames=int(series.shape[0]),
                frames_expected=expected,
                error=None,
            )
        )
    except Exception as exc:
        logger.error("Timecourse failed: %s", exc, exc_info=True)
        output_queue.put(
            TimecourseResult(job_id=task.job_id, values=None, index=tuple(task.index), frames=1, error=str(exc))
        )


def _filter_hook_kwargs(func, hook_kwargs: dict) -> dict:
    if not hook_kwargs:
        return {}
    try:
        import inspect

        sig = inspect.signature(func)
    except Exception:
        return {}
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return dict(hook_kwargs)
    allowed = {param.name for param in sig.parameters.values()}
    return {k: v for k, v in hook_kwargs.items() if k in allowed}


def _resolve_affine_for_space(
    scan,
    *,
    reco_id: int,
    space: str,
    subject_type: Optional[str],
    subject_pose: Optional[str],
    flip_x: bool,
    flip_y: bool,
    flip_z: bool,
    hook_args: dict,
):
    affine_kwargs = _filter_hook_kwargs(scan.get_affine, hook_args or {})
    affine_kwargs["flip_x"] = flip_x
    affine_kwargs["flip_y"] = flip_y
    affine_kwargs["flip_z"] = flip_z
    selected_space = (space or "scanner").strip()
    if selected_space not in {"raw", "scanner", "subject_ras"}:
        selected_space = "scanner"

    space_candidates = [selected_space]
    if selected_space == "subject_ras":
        space_candidates.extend(["subject", "scanner"])

    for space_candidate in space_candidates:
        try:
            affine = scan.get_affine(
                reco_id,
                space=space_candidate,
                override_subject_type=subject_type,
                override_subject_pose=subject_pose,
                **affine_kwargs,
            )
            if affine is not None:
                return affine
        except Exception:
            continue

    try:
        return scan.get_affine(
            reco_id,
            space="raw",
            override_subject_type=None,
            override_subject_pose=None,
            **affine_kwargs,
        )
    except Exception:
        return None


def _find_studies(task: RegistryRequest, output_queue: multiprocessing.Queue, cancel: Optional[Any]) -> None:
    """List the studies in a folder as they are found, then read the fields of each; ends when it is canceled."""
    folder = Path(task.paths[0])
    if not folder.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder}")
    found = []
    for study in registry_service.find_studies(folder):
        if cancel is not None and cancel.is_set():
            return
        if study is not None:
            found.append(registry_service.found_study(study))
            output_queue.put(RegistryProgress(job_id=task.job_id, found=[found[-1]]))
    output_queue.put(RegistryProgress(job_id=task.job_id, listed=True))
    for item in found:
        if cancel is not None and cancel.is_set():
            return
        path = Path(item["path"])
        try:
            fields = {**registry_service.read_fields(path), "size": registry_service.study_size(path)}
        except Exception as exc:
            fields = {"error": str(exc) or type(exc).__name__}
        output_queue.put(RegistryProgress(job_id=task.job_id, read=[{"path": item["path"], **fields}]))


def _process_registry(
    task: RegistryRequest, output_queue: multiprocessing.Queue, cancel: Optional[Any] = None
) -> None:
    def result(**what: Any) -> RegistryResult:
        return RegistryResult(job_id=task.job_id, action=task.action, backed_up=backed_up(), **what)

    def backed_up() -> bool:
        return bool(task.registry_file) and registry_service.has_backup(str(task.registry_file))

    try:
        if task.named and task.registry_file:
            registry_service.remember_seen(task.registry_file)
        if task.backed_up and task.registry_file:
            registry_service.remember_backup(task.registry_file)
        if task.action == "add":
            added, skipped = registry_service.register_paths(
                [Path(p) for p in task.paths], registry_file=task.registry_file)
            output_queue.put(result(added=added, skipped=skipped))
            return
        if task.action == "remove":
            removed = registry_service.unregister_paths(task.paths, registry_file=task.registry_file)
            output_queue.put(result(removed=removed))
            return
        if task.action == "find":
            _find_studies(task, output_queue, cancel)
            output_queue.put(result())
            return
        if task.action in ("choose", "fill"):
            file = registry_service.registry_path(registry_file=task.registry_file)
            if task.action == "choose":
                added = registry_service.add_found(task.studies, file)
                try:
                    for folder in task.paths:  # the one the studies were found in, for "Read again"
                        remember_folder(str(file), folder)
                except OSError as exc:
                    logger.warning("The folder is not remembered for Read again: %s", exc)
                output_queue.put(RegistryProgress(job_id=task.job_id, added=added, backed_up=backed_up()))
            registry_service.fill_pending(file)
            output_queue.put(result())
            return
        output_queue.put(result(error=f"Unknown action: {task.action}"))
    except Exception as exc:
        output_queue.put(result(error=str(exc)))
