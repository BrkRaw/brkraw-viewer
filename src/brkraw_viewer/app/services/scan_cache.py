"""Scan cache service: in-place memmap for local plain files, bounded disk cache for the rest.

No Tk import; usable from the worker process. The layout mapping is the same shape that
brkraw core ``raw_layout`` returns, so the caller passes that result in.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

import numpy as np

from .viewer_config import default_viewer_config

logger = logging.getLogger("brkraw.viewer")

SUPPORTED_DTYPES = ("int8", "uint8", "int16", "uint16", "int32", "float32")
NETWORK_FSTYPES = ("nfs", "nfs4", "cifs", "smb", "smb2", "smb3", "gpfs", "lustre")
PARTIAL_MAX_AGE_S = 3600.0
# the bound comes from the one default of the config (viewer.cache.max_gb)
DEFAULT_MAX_GB = float(default_viewer_config()["cache"]["max_gb"])
BLOCK_TARGET_BYTES = 8 * 1024 * 1024

_REQUIRED = (
    "dtype", "shape", "order", "offset", "frame_axis", "num_frames", "bytes_per_frame",
    "slope", "offset_value", "source_size", "source_mtime_ns",
)


class LoadCancelled(Exception):
    """The user cancelled a copy into the cache."""


# --------------------------------------------------------------------------- layout

def _dtype_of(layout: Mapping[str, Any]) -> np.dtype:
    dt = np.dtype(layout["dtype"])
    if dt.kind == "c":
        # item 6 exception (spec V5): complex data stays on the old path (no scaled preview/memmap for it)
        raise NotImplementedError("complex 2dseq data is not supported by the scan cache yet")
    if dt.newbyteorder("=").name not in SUPPORTED_DTYPES:
        raise ValueError(f"unsupported dtype for the scan cache: {dt}")
    return dt


def validate_layout(layout: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a normalized copy of ``layout``; raise ``ValueError`` when it is inconsistent."""
    if not isinstance(layout, Mapping):
        raise ValueError("layout must be a mapping")
    missing = [k for k in _REQUIRED if k not in layout]
    if missing:
        raise ValueError(f"layout is missing keys: {', '.join(missing)}")
    out = dict(layout)
    dt = _dtype_of(layout)
    shape = tuple(int(n) for n in layout["shape"])
    if not shape or any(n <= 0 for n in shape):
        raise ValueError(f"invalid shape: {shape}")
    if layout["order"] not in ("F", "C"):
        raise ValueError(f"order must be 'F' or 'C', not {layout['order']!r}")
    offset = int(layout["offset"])
    if offset < 0:
        raise ValueError("offset must not be negative")
    axis = layout["frame_axis"]
    if axis is not None:
        axis = int(axis)
        if not -len(shape) <= axis < len(shape):
            raise ValueError(f"frame_axis {axis} out of range for shape {shape}")
        axis %= len(shape)
        if int(layout["num_frames"]) != shape[axis]:
            raise ValueError("num_frames does not match the frame axis length")
    total = int(np.prod(shape, dtype=np.int64)) * dt.itemsize
    if axis is not None and int(layout["bytes_per_frame"]) * shape[axis] != total:
        raise ValueError("bytes_per_frame x num_frames does not match shape x itemsize")
    data_size = layout.get("source_member_size") if layout.get("source_member") else None
    if data_size is None:
        data_size = layout["source_size"]
    data_size = int(data_size)
    # a truncated 2dseq (``truncated`` set) holds the complete frames and then a partial tail
    if offset + total > data_size or (offset + total != data_size and not layout.get("truncated")):
        raise ValueError(
            f"shape {shape} x itemsize {dt.itemsize} at offset {offset} needs {offset + total} "
            f"bytes but the data source holds {data_size}"
        )
    if not layout.get("source_path") and not layout.get("source_member"):
        raise ValueError("layout needs source_path or source_member")
    out.update(dtype=dt.str, shape=shape, offset=offset, frame_axis=axis,
               num_frames=int(layout["num_frames"]), bytes_per_frame=int(layout["bytes_per_frame"]))
    return out


def _total_bytes(layout: Mapping[str, Any]) -> int:
    return int(np.prod(layout["shape"], dtype=np.int64)) * np.dtype(layout["dtype"]).itemsize


# --------------------------------------------------------------------------- key

def cache_key(
    *,
    study: Any,
    scan_id: Any,
    reco_id: Any,
    source_path: Any = None,
    source_member: Any = None,
    source_size: Any = None,
    source_mtime_ns: Any = None,
    source_crc: Any = None,
    dtype: Any,
    shape: Sequence[int],
    hook_name: Optional[str] = None,
    hook_version: Optional[str] = None,
    hook_options: Optional[Mapping[str, Any]] = None,
) -> str:
    try:
        study_s = str(Path(str(study)).resolve())
    except OSError:
        study_s = str(study)
    payload = {
        "study": study_s,
        "scan": str(scan_id),
        "reco": str(reco_id),
        "source": [
            None if source_path is None else str(source_path),
            None if source_member is None else str(source_member),
            None if source_size is None else int(source_size),
            None if source_mtime_ns is None else int(source_mtime_ns),
            None if source_crc is None else str(source_crc),
        ],
        "dtype": np.dtype(dtype).str,
        "shape": [int(n) for n in shape],
        "hook": [hook_name, hook_version,
                 json.dumps(hook_options or {}, sort_keys=True, default=str)],
    }
    blob = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _slot(study: Any, scan_id: Any, reco_id: Any, source_path: Any, source_member: Any,
          hook: Any = None) -> str:
    try:
        study_s = str(Path(str(study)).resolve())
    except OSError:
        study_s = str(study)
    blob = json.dumps([study_s, str(scan_id), str(reco_id), source_path, source_member, hook])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- folder

def scans_dir(cache_dir: Optional[Path] = None) -> Path:
    if cache_dir is not None:
        base = Path(cache_dir)
    else:
        from .viewer_config import resolve_cache_dir

        base = Path(resolve_cache_dir()) / "viewer" / "scans"
    base.mkdir(parents=True, exist_ok=True)
    _start_cleanup(base)
    return base


_CLEANED: set = set()
_OPEN: "weakref.WeakSet[CachedScan]" = weakref.WeakSet()
_LOCK = threading.RLock()


def _start_cleanup(base: Path) -> None:
    with _LOCK:
        if str(base) in _CLEANED:
            return
        _CLEANED.add(str(base))
    remove_stale_partials(base)


def remove_stale_partials(base: Path, max_age_s: float = PARTIAL_MAX_AGE_S) -> int:
    now = time.time()
    n = 0
    for p in Path(base).glob("*.partial"):
        try:
            if now - p.stat().st_mtime > max_age_s:
                p.unlink()
                n += 1
        except OSError:
            continue
    return n


def _resolve_max_gb(max_gb: Optional[float]) -> float:
    if max_gb is not None:
        return float(max_gb)
    try:
        from .viewer_config import load_viewer_config

        value = load_viewer_config().get("cache", {}).get("max_gb", DEFAULT_MAX_GB)
        return float(value)
    except Exception:  # noqa: BLE001
        return DEFAULT_MAX_GB


def _entries(base: Path) -> list:
    out = []
    for js in Path(base).glob("*.json"):
        try:
            meta = json.loads(js.read_text())
            data = js.with_name(meta["data_file"])
            size = data.stat().st_size
            out.append({"key": js.stem, "json": js, "data": data, "size": size,
                        "last_used": float(meta.get("last_used", 0.0)), "meta": meta})
        except (OSError, ValueError, KeyError):
            continue
    return out


def _open_keys() -> set:
    return {s.key for s in list(_OPEN) if s.key}


def _remove_entry(entry: Mapping[str, Any]) -> None:
    for p in (entry["json"], entry["data"]):
        try:
            Path(p).unlink()
        except OSError:
            pass


def enforce_bound(base: Path, new_bytes: int, max_gb: Optional[float]) -> None:
    """Remove least recently used entries until ``new_bytes`` more fit within ``max_gb``."""
    limit_gb = _resolve_max_gb(max_gb)
    if limit_gb <= 0:
        return
    limit = int(limit_gb * 1024 ** 3)
    if new_bytes > limit:
        logger.warning("scan cache entry of %d bytes is larger than the bound of %.3g GB; "
                       "writing it anyway", new_bytes, limit_gb)
    entries = sorted(_entries(base), key=lambda e: e["last_used"])
    used = sum(e["size"] for e in entries)
    keep_open = _open_keys()
    for e in entries:
        if used + new_bytes <= limit:
            break
        if e["key"] in keep_open:
            continue
        logger.info("scan cache: removing %s (%d bytes, least recently used)", e["key"], e["size"])
        _remove_entry(e)
        used -= e["size"]


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, default=str))
    os.replace(tmp, path)


def _versions() -> Dict[str, str]:
    out = {"numpy": np.__version__}
    try:
        import brkraw

        out["brkraw"] = str(getattr(brkraw, "__version__", ""))
    except Exception:  # noqa: BLE001
        pass
    return out


# --------------------------------------------------------------------------- network

def _mounts() -> list:
    try:
        with open("/proc/mounts") as fh:
            rows = [ln.split() for ln in fh]
    except OSError:
        return []
    return [(r[1].replace("\\040", " "), r[2]) for r in rows if len(r) >= 3]


def is_network_path(path: Any) -> bool:
    """True when ``path`` is on NFS/CIFS/GPFS/Lustre (Linux /proc/mounts); False elsewhere."""
    try:
        real = os.path.realpath(str(path))
    except OSError:
        return False
    best, fstype = "", ""
    for mount, fs in _mounts():
        if (real == mount or real.startswith(mount.rstrip("/") + "/")) and len(mount) >= len(best):
            best, fstype = mount, fs
    return fstype.lower() in NETWORK_FSTYPES


# --------------------------------------------------------------------------- scale grids

def scale_grids(layout: Mapping[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """Slope and offset as float32 arrays with ``ndim == len(shape)``, broadcastable to the raw shape.

    Bruker lists one slope/offset per frame (VisuCoreFrameCount), the frames running over the axes
    after x and y in Fortran order (for a multi-slice 2D scan: slice fastest, then the next frame group).
    A scalar is one value; a list as long as the frame axis scales that axis only (one value per frame).
    A layout of a truncated 2dseq carries ``full_shape`` (the shape the metadata promises): the lists are
    laid out on it and cut to the complete frames. Raises ValueError for a list that fits neither rule
    (the caller then does not guess).
    """
    shape = tuple(int(n) for n in layout["shape"])
    ndim = len(shape)
    full = tuple(int(n) for n in layout.get("full_shape") or shape)
    axis = layout.get("scale_axis", layout.get("frame_axis"))

    def grid(value: Any, name: str) -> np.ndarray:
        arr = np.asarray(value, dtype=np.float32).reshape(-1)
        if arr.size == 1:
            return arr.reshape((1,) * ndim)
        rest = full[2:]
        n_rest = int(np.prod(rest, dtype=np.int64)) if rest else 1
        if ndim >= 3 and arr.size == n_rest:
            out = arr.reshape((1, 1) + tuple(rest), order="F")
        elif axis is not None and arr.size == full[int(axis)]:
            dims = [1] * ndim
            dims[int(axis)] = arr.size
            out = arr.reshape(dims)
        else:
            # brkraw's rule for values that vary along the last j frame axes only (BRK-0036, helper._scaling_layout):
            # the smallest j whose axes hold exactly that many values, laid out like the data (first axis fastest)
            out = None
            for j in range(2, ndim - 2):
                tail = tuple(full[-j:])
                if arr.size == int(np.prod(tail, dtype=np.int64)):
                    out = arr.reshape(tail, order="F").reshape((1,) * (ndim - j) + tail)
                    break
            if out is None:
                raise ValueError(f"{name} has {arr.size} values for the shape {full}")
        if full != shape:
            out = out[tuple(slice(0, n) if out.shape[i] > 1 else slice(None) for i, n in enumerate(shape))]
        return out

    return grid(layout.get("slope", 1.0), "slope"), grid(layout.get("offset_value", 0.0), "offset")


def normalized_grids(spec: Mapping[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """``scale_grids`` after brkraw's z-axis swap (``zswap``) and broadcast to the normalized shape: views."""
    sg, og = scale_grids(spec)
    shape = tuple(int(n) for n in spec["shape"])
    sw = spec.get("zswap")
    if sw:
        sg, og = np.swapaxes(sg, 2, int(sw)), np.swapaxes(og, 2, int(sw))
        shape = _swapped(shape, int(sw))
    return np.broadcast_to(sg, shape), np.broadcast_to(og, shape)


def _swapped(shape: Sequence[int], axis: int) -> Tuple[int, ...]:
    out = list(shape)
    out[2], out[axis] = out[axis], out[2]
    return tuple(out)


# --------------------------------------------------------------------------- CachedScan

class CachedScan:
    """A read-only memmap plus per-frame scaling. Never builds a full float copy."""

    def __init__(self, raw: np.ndarray, layout: Mapping[str, Any], key: Optional[str] = None,
                 path: Optional[Path] = None):
        self.raw = raw
        self.layout = dict(layout)
        self.key = key
        self.path = path
        self.frame_axis = layout.get("frame_axis")
        self.num_frames = int(layout.get("num_frames") or 1)
        # brkraw's z-axis normalization (raw axis 2 swapped with this axis) and the slice packs as
        # (start, stop) ranges along the normalized z axis; both come from the worker's plan
        self.zswap = layout.get("zswap")
        self.packs = [tuple(int(v) for v in p) for p in (layout.get("packs") or [])]
        self._slope = np.asarray(layout.get("slope", 1.0), dtype=np.float32).reshape(-1)
        self._off = np.asarray(layout.get("offset_value", 0.0), dtype=np.float32).reshape(-1)
        try:
            sg, og = scale_grids(layout)
        except Exception:  # a list the grids cannot place: unscaled (the worker never offers such a scan)
            sg = np.ones((1,) * np.ndim(raw), dtype=np.float32)
            og = np.zeros((1,) * np.ndim(raw), dtype=np.float32)
        self._sgrid, self._ogrid = sg, og
        self._unit = bool(np.all(sg == 1.0) and np.all(og == 0.0))
        _OPEN.add(self)

    def raw_grids(self) -> Tuple[np.ndarray, np.ndarray]:
        """Slope and offset broadcast to the raw shape: views of a few values, never an array of the data's size."""
        shape = np.shape(self.raw)
        return np.broadcast_to(self._sgrid, shape), np.broadcast_to(self._ogrid, shape)

    def normalized(self, arr: Optional[np.ndarray] = None, pack: Optional[int] = None) -> np.ndarray:
        """View of ``arr`` (default ``raw``; a raw-shaped grid too) after brkraw's z-axis swap, with slice
        pack ``pack`` cut on the z axis (None = every pack). Nothing is copied."""
        out = self.raw if arr is None else arr
        if self.zswap:
            out = np.swapaxes(out, 2, int(self.zswap))
        if pack is not None and self.packs and 0 <= int(pack) < len(self.packs):
            z0, z1 = self.packs[int(pack)]
            out = out[:, :, z0:z1]
        return out

    @property
    def fg_shape(self) -> Tuple[int, ...]:
        """Sizes of the frame groups (normalized axes 3 on) of a scan with more than one frame axis, else ``()``."""
        fg = tuple(int(n) for n in (self.layout.get("fg_shape") or ()))
        return fg if len(fg) > 1 else ()

    @property
    def fg_order(self) -> str:
        """"F" or "C": the order brkraw's ``convert(flatten_fg=True)`` joins the frame groups in (see core.framegroups)."""
        return "C" if self.layout.get("fg_order") == "C" else "F"

    def volume(self, index: Sequence[int], scaled: bool = True, pack: Optional[int] = None) -> np.ndarray:
        """Float32 volume of the frame-group indices ``index`` (one per group, normalized order), z axis at 2.

        Only that volume is read from the memmap and scaled with its own slope/offset (per slice where Bruker lists it).
        ``pack`` cuts that slice pack."""
        norm = self.normalized(pack=pack)
        cut = (slice(None),) * 3 + tuple(int(n) for n in index)
        out = np.asarray(norm[cut]).astype(np.float32)
        if scaled and not self._unit:
            sgb, ogb = self.raw_grids()
            sg = self.normalized(sgb, pack=pack)[cut]
            og = self.normalized(ogb, pack=pack)[cut]
            out = out * np.asarray(sg) + np.asarray(og)
        return out

    def frame(self, i: int, scaled: bool = True, pack: Optional[int] = None) -> np.ndarray:
        """Float32 volume of frame ``i`` only, z axis at 2 (brkraw's normalization); ``scaled=False`` keeps
        the stored values (what brkraw ``get_dataobj`` returns). ``pack`` cuts that slice pack."""
        cut: Tuple = ()
        if self.frame_axis is None:
            if i != 0:
                raise IndexError("scan has a single frame")
        else:
            if not 0 <= i < self.num_frames:
                raise IndexError(f"frame {i} out of range (0..{self.num_frames - 1})")
            cut = (slice(None),) * int(self.frame_axis) + (i,)
        sub = self.raw[cut] if cut else self.raw
        sg = og = None
        if scaled and not self._unit:
            sgb, ogb = self.raw_grids()
            sg, og = (sgb[cut], ogb[cut]) if cut else (sgb, ogb)
        if pack is not None and self.packs and 0 <= int(pack) < len(self.packs) and np.ndim(sub) >= 3:
            z0, z1 = self.packs[int(pack)]
            sub = sub[:, :, z0:z1]
            if sg is not None:
                sg, og = sg[:, :, z0:z1], og[:, :, z0:z1]
        out = np.asarray(sub).astype(np.float32)
        if sg is not None:
            out = out * sg + og
        return out

    def voxel_series(self, index: Sequence[int], scaled: bool = True) -> np.ndarray:
        """Scaled float32 vector over frames at the spatial ``index`` (frame axis excluded)."""
        if self.frame_axis is None:
            raise ValueError("scan has no frame axis")
        idx = list(int(n) for n in index)
        if len(idx) == self.raw.ndim:
            idx.pop(self.frame_axis)
        if len(idx) != self.raw.ndim - 1:
            raise ValueError("index must address every axis except the frame axis")
        idx.insert(self.frame_axis, slice(None))
        vec = np.asarray(self.raw[tuple(idx)]).astype(np.float32)
        if not scaled or self._unit:
            return vec
        sgb, ogb = self.raw_grids()
        return vec * sgb[tuple(idx)] + ogb[tuple(idx)]

    def scale_series(self, values: np.ndarray) -> np.ndarray:
        """Scale ``values`` whose LAST axis runs over the frames (float64); one slope/offset per frame.

        Only right for a scan scaled per frame along that axis; a per-slice scaling needs the voxel's
        position (``GridScaler``)."""
        vals = np.asarray(values, dtype=np.float64)
        n = vals.shape[-1] if vals.ndim else 1
        s = self._slope.astype(np.float64)
        o = self._off.astype(np.float64)
        for arr in (s, o):
            if arr.size not in (1, n):
                raise ValueError(f"scaling has {arr.size} values for {n} frames")
        return vals * s + o

    def view(self, axes_transform: Optional[Mapping[str, Any]] = None) -> np.ndarray:
        """Transpose/flip view of ``raw``; ``{"transpose": axes, "flip": axes}``."""
        arr = self.raw
        t = dict(axes_transform or {})
        if t.get("transpose") is not None:
            arr = arr.transpose(tuple(t["transpose"]))
        for ax in t.get("flip") or ():
            arr = np.flip(arr, axis=int(ax))
        assert np.shares_memory(arr, self.raw)
        return arr


# --------------------------------------------------------------------------- open_full

def _key_for(layout: Mapping[str, Any], study: Any, scan_id: Any, reco_id: Any) -> str:
    return cache_key(
        study=study, scan_id=scan_id, reco_id=reco_id,
        source_path=layout.get("source_path"), source_member=layout.get("source_member"),
        source_size=layout["source_size"], source_mtime_ns=layout["source_mtime_ns"],
        source_crc=layout.get("source_crc"), dtype=layout["dtype"], shape=layout["shape"],
    )


def _memmap(path: Path, layout: Mapping[str, Any], offset: int) -> np.ndarray:
    return np.memmap(str(path), mode="r", dtype=np.dtype(layout["dtype"]), offset=offset,
                     shape=tuple(layout["shape"]), order=layout["order"])


def _valid_entry(base: Path, key: str, layout: Mapping[str, Any]) -> bool:
    js, dat = base / f"{key}.json", base / f"{key}.dat"
    try:
        meta = json.loads(js.read_text())
        return meta.get("key") == key and dat.stat().st_size == _total_bytes(layout)
    except (OSError, ValueError):
        return False


def _touch(base: Path, key: str) -> None:
    js = base / f"{key}.json"
    try:
        meta = json.loads(js.read_text())
        meta["last_used"] = time.time()
        _write_json(js, meta)
    except (OSError, ValueError):
        pass


def _remove_slot_siblings(base: Path, slot: str, keep_key: str) -> None:
    keep_open = _open_keys()
    for e in _entries(base):
        if e["meta"].get("slot") == slot and e["key"] != keep_key and e["key"] not in keep_open:
            logger.info("scan cache: source changed, removing %s", e["key"])
            _remove_entry(e)


def _copy(src: Any, dst_path: Path, total: int, block: int,
          progress: Optional[Callable[[int, int], None]],
          cancel: Optional[Callable[[], bool]]) -> None:
    done = 0
    with open(dst_path, "wb") as out:
        while done < total:
            if cancel is not None and cancel():
                raise LoadCancelled("load cancelled")
            chunk = src.read(min(block, total - done))
            if not chunk:
                raise OSError(f"source ended after {done} of {total} bytes")
            out.write(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, total)


def open_full(
    layout: Mapping[str, Any],
    *,
    study: Any,
    scan_id: Any,
    reco_id: Any,
    opener: Optional[Callable[[], Any]] = None,
    progress: Optional[Callable[[int, int], None]] = None,
    cancel: Optional[Callable[[], bool]] = None,
    network: Optional[bool] = None,
    cache_dir: Optional[Path] = None,
    max_gb: Optional[float] = None,
) -> CachedScan:
    lay = validate_layout(layout)
    source_path = lay.get("source_path")
    total = _total_bytes(lay)
    if network is None:
        network = bool(source_path) and is_network_path(source_path)
    if source_path and not network and opener is None:
        raw = _memmap(Path(source_path), lay, int(lay["offset"]))
        if progress is not None:
            progress(total, total)
        return CachedScan(raw, lay, key=None, path=Path(source_path))

    base = scans_dir(cache_dir)
    key = _key_for(lay, study, scan_id, reco_id)
    slot = _slot(study, scan_id, reco_id, source_path, lay.get("source_member"))
    dat, partial, js = base / f"{key}.dat", base / f"{key}.dat.partial", base / f"{key}.json"
    with _LOCK:
        _remove_slot_siblings(base, slot, key)
        if _valid_entry(base, key, lay):
            _touch(base, key)
            if progress is not None:
                progress(total, total)
            return CachedScan(_memmap(dat, lay, 0), lay, key=key, path=dat)
        for p in (dat, js):
            if p.exists():
                p.unlink()
        enforce_bound(base, total, max_gb)
        bpf = max(int(lay["bytes_per_frame"]), 1)
        block = max(1, BLOCK_TARGET_BYTES // bpf) * bpf
        try:
            if opener is not None:
                src = opener()
            else:
                src = open(source_path, "rb")
            try:
                if int(lay["offset"]):
                    src.seek(int(lay["offset"]))
                _copy(src, partial, total, block, progress, cancel)
            finally:
                close = getattr(src, "close", None)
                if close:
                    close()
            os.replace(partial, dat)
        except BaseException:
            try:
                partial.unlink()
            except OSError:
                pass
            raise
        now = time.time()
        _write_json(js, {"key": key, "slot": slot, "data_file": dat.name, "layout": lay,
                         "study": str(study), "scan_id": str(scan_id), "reco_id": str(reco_id),
                         "created": now, "last_used": now, "versions": _versions()})
        return CachedScan(_memmap(dat, lay, 0), lay, key=key, path=dat)


# --------------------------------------------------------------------------- store_result

def store_result(
    array: np.ndarray,
    *,
    key_inputs: Mapping[str, Any],
    progress: Optional[Callable[[int, int], None]] = None,
    cancel: Optional[Callable[[], bool]] = None,
    cache_dir: Optional[Path] = None,
    max_gb: Optional[float] = None,
) -> CachedScan:
    """Store a hook result as ``.npy`` (dtype kept) and return it memory-mapped."""
    arr = np.asarray(array)
    if arr.dtype.kind == "c":
        raise NotImplementedError("complex results are not supported by the scan cache yet")
    ki = dict(key_inputs)
    base = scans_dir(cache_dir)
    key = cache_key(
        study=ki.get("study", ""), scan_id=ki.get("scan_id", ""), reco_id=ki.get("reco_id", ""),
        source_path=ki.get("source_path"), source_member=ki.get("source_member"),
        source_size=ki.get("source_size"), source_mtime_ns=ki.get("source_mtime_ns"),
        source_crc=ki.get("source_crc"), dtype=arr.dtype, shape=arr.shape,
        hook_name=ki.get("hook_name"), hook_version=ki.get("hook_version"),
        hook_options=ki.get("hook_options"),
    )
    slot = _slot(ki.get("study", ""), ki.get("scan_id", ""), ki.get("reco_id", ""),
                 ki.get("source_path"), ki.get("source_member"), ki.get("hook_name"))
    axis = ki.get("frame_axis")
    nframes = int(arr.shape[axis]) if axis is not None else 1
    layout = {
        "dtype": arr.dtype.str, "shape": tuple(arr.shape), "order": "C", "offset": 0,
        "frame_axis": axis, "num_frames": nframes,
        "bytes_per_frame": int(arr.nbytes // max(nframes, 1)),
        "slope": 1.0, "offset_value": 0.0,
        "source_size": int(arr.nbytes), "source_mtime_ns": 0,
    }
    npy, partial, js = base / f"{key}.npy", base / f"{key}.npy.partial", base / f"{key}.json"
    with _LOCK:
        _remove_slot_siblings(base, slot, key)
        valid = False
        if npy.exists() and js.exists():
            try:
                valid = json.loads(js.read_text()).get("key") == key
            except (OSError, ValueError):
                valid = False
        if valid:
            _touch(base, key)
        else:
            enforce_bound(base, int(arr.nbytes), max_gb)
            try:
                out = np.lib.format.open_memmap(str(partial), mode="w+", dtype=arr.dtype,
                                                shape=arr.shape)
                n0 = arr.shape[0] if arr.ndim else 1
                row = max(int(arr.nbytes // max(n0, 1)), 1)
                step = max(1, BLOCK_TARGET_BYTES // row)
                done = 0
                for a in range(0, n0, step):
                    if cancel is not None and cancel():
                        raise LoadCancelled("load cancelled")
                    out[a:a + step] = arr[a:a + step]
                    done = min((a + step) * row, int(arr.nbytes))
                    if progress is not None:
                        progress(done, int(arr.nbytes))
                out.flush()
                del out
                os.replace(partial, npy)
            except BaseException:
                try:
                    partial.unlink()
                except OSError:
                    pass
                raise
            now = time.time()
            _write_json(js, {"key": key, "slot": slot, "data_file": npy.name, "layout": layout,
                             "key_inputs": ki, "created": now, "last_used": now,
                             "versions": _versions()})
    mm = np.load(str(npy), mmap_mode="r")
    return CachedScan(mm, layout, key=key, path=npy)


# --------------------------------------------------------------------------- attach / lookup

def attach(layout: Mapping[str, Any], path: Any, *, kind: str = "raw", offset: int = 0,
           key: Optional[str] = None) -> CachedScan:
    """Open an existing data file read-only (what another process already built) as a CachedScan.

    ``kind`` is ``"raw"`` (a 2dseq-like file, memmapped with ``layout`` at ``offset``) or ``"npy"``
    (a hook result). Nothing is copied or written.
    """
    lay = dict(layout)
    lay["shape"] = tuple(int(n) for n in lay["shape"])
    if kind == "npy":
        raw = np.load(str(path), mmap_mode="r")
    else:
        raw = _memmap(Path(path), lay, int(offset))
    return CachedScan(raw, lay, key=key, path=Path(path))


def lookup(
    layout: Mapping[str, Any],
    *,
    study: Any,
    scan_id: Any,
    reco_id: Any,
    network: Optional[bool] = None,
    cache_dir: Optional[Path] = None,
) -> Optional[CachedScan]:
    """The valid cache entry of a raw layout, memmapped, or None. Never copies and never writes data.

    A local plain file has no entry (``open_full`` maps it in place), so this is None for it.
    """
    lay = validate_layout(layout)
    source_path = lay.get("source_path")
    if network is None:
        network = bool(source_path) and is_network_path(source_path)
    if source_path and not network:
        return None
    base = scans_dir(cache_dir)
    key = _key_for(lay, study, scan_id, reco_id)
    with _LOCK:
        if not _valid_entry(base, key, lay):
            return None
        _touch(base, key)
        return CachedScan(_memmap(base / f"{key}.dat", lay, 0), lay, key=key, path=base / f"{key}.dat")


def lookup_result(key_inputs: Mapping[str, Any], *, cache_dir: Optional[Path] = None) -> Optional[CachedScan]:
    """The valid ``.npy`` entry stored by ``store_result`` for the same inputs, or None.

    The array's dtype and shape are not known before the hook ran, so the entry is found by its
    slot (study, scan, reco, source, hook name) and compared on every input given.
    """
    ki = dict(key_inputs)
    base = scans_dir(cache_dir)
    slot = _slot(ki.get("study", ""), ki.get("scan_id", ""), ki.get("reco_id", ""),
                 ki.get("source_path"), ki.get("source_member"), ki.get("hook_name"))

    def norm(value: Any) -> Any:
        return json.loads(json.dumps(value, sort_keys=True, default=str))

    with _LOCK:
        for e in _entries(base):
            meta = e["meta"]
            if meta.get("slot") != slot or not str(meta.get("data_file", "")).endswith(".npy"):
                continue
            if norm(meta.get("key_inputs", {})) != norm(ki):
                continue
            try:
                raw = np.load(str(e["data"]), mmap_mode="r")
            except (OSError, ValueError):
                continue
            _touch(base, e["key"])
            return CachedScan(raw, meta["layout"], key=e["key"], path=e["data"])
    return None


# --------------------------------------------------------------------------- ScaledSeries

class GridScaler:
    """Slope and offset on the display grid, applied to values picked from the same view.

    ``sgrid`` and ``ogrid`` are broadcast views of the scaling in the orientation of the data view they belong
    to; ``apply(key, values)`` scales ``values = view[key]`` with ``sgrid[key]`` and ``ogrid[key]`` (float64)."""

    def __init__(self, sgrid: np.ndarray, ogrid: np.ndarray):
        self.sgrid, self.ogrid = sgrid, ogrid

    def apply(self, key: Any, values: np.ndarray, mask: Any = None) -> np.ndarray:
        s, o = self.sgrid[key], self.ogrid[key]
        if mask is not None:
            s, o = s[mask], o[mask]
        return np.asarray(values, dtype=np.float64) * np.asarray(s, dtype=np.float64) + np.asarray(o, dtype=np.float64)


class ScaledSeries:
    """Read-only (x, y, z, t) view of a memmap with each frame's own slope and offset applied lazily.

    Nothing is copied or scaled up front: every indexing reads only the asked values from the memmap and
    scales just those (float32). ``slope`` and ``offset`` are one value per frame on the last axis (a 1-D list)
    or arrays broadcastable to the view (the scaling in the view's orientation, for a per-slice scaling).
    ``np.asarray(series)`` builds the full float array on request. Indexing supports ints, slices and Ellipsis
    on the spatial axes and an int, slice or integer array on the frame axis.
    """

    def __init__(self, view: np.ndarray, slope: Any, offset: Any, *, flatten: Optional[str] = None):
        """``flatten`` ("F" or "C") with a view of more than 4 dimensions: the frame groups (axes 3 on) are served as one
        frame axis in that order (brkraw's ``convert -F`` order, see ``core.framegroups``); nothing is copied."""
        self._fg: Tuple[int, ...] = ()
        self._order = "F"
        if flatten is not None and np.ndim(view) > 4:
            self._fg = tuple(int(n) for n in np.shape(view)[3:])
            self._order = "C" if flatten == "C" else "F"
            self._view = view
            self.shape = tuple(int(n) for n in np.shape(view)[:3]) + (int(np.prod(self._fg, dtype=np.int64)),)
            self._s = np.broadcast_to(np.asarray(slope, dtype=np.float32), np.shape(view))
            self._o = np.broadcast_to(np.asarray(offset, dtype=np.float32), np.shape(view))
        else:
            if np.ndim(view) != 4:
                raise ValueError("ScaledSeries: expected a 4-D array")
            self._view = view
            self.shape = tuple(int(n) for n in view.shape)
            self._s = self._grid(slope)
            self._o = self._grid(offset)
        self.ndim = 4
        self.dtype = np.dtype(np.float32)

    def _grid(self, value: Any) -> np.ndarray:
        arr = np.asarray(value, dtype=np.float32)
        if arr.ndim <= 1:
            arr = arr.reshape(1, 1, 1, -1)
        return np.broadcast_to(arr, self.shape)

    def _flat_item(self, key: Tuple[Any, ...]) -> np.ndarray:
        """Read through the flattened frame axis: one volume per asked frame from the N-D view, each scaled by its own
        slope/offset; the frames are stacked on the last axis."""
        spatial, fkey = tuple(key[:3]), key[3]
        frames = np.arange(self.shape[3])[fkey]
        scalar = np.ndim(frames) == 0
        flat = np.atleast_1d(frames)
        tup = np.unravel_index(flat, self._fg, order=self._order)
        parts = []
        for j in range(len(flat)):
            at = tuple(int(t[j]) for t in tup)
            vals = np.asarray(self._view[spatial + at]).astype(np.float32)
            s = np.asarray(self._s[spatial + at])
            o = np.asarray(self._o[spatial + at])
            parts.append(vals * s + o)
        if scalar:
            return parts[0]
        if not parts:
            probe = np.asarray(self._view[spatial + (0,) * len(self._fg)])
            return np.empty(probe.shape + (0,), dtype=np.float32)
        return np.stack(parts, axis=-1)

    @classmethod
    def of(cls, cached: "CachedScan", view: np.ndarray) -> "ScaledSeries":
        return cls(view, cached._slope, cached._off)

    def __len__(self) -> int:
        return self.shape[0]

    @property
    def size(self) -> int:
        return int(np.prod(self.shape))

    def __getitem__(self, key: Any) -> np.ndarray:
        if not isinstance(key, tuple):
            key = (key,)
        if any(k is Ellipsis for k in key):
            pos = [i for i, k in enumerate(key) if k is Ellipsis][0]
            fill = 4 - (len(key) - 1)
            key = key[:pos] + (slice(None),) * fill + key[pos + 1:]
        key = key + (slice(None),) * (4 - len(key))
        if len(key) != 4:
            raise IndexError("ScaledSeries: too many indices")
        fkey = key[3]
        if np.ndim(fkey) and not isinstance(fkey, slice) and any(np.ndim(k) for k in key[:3]):
            raise IndexError("ScaledSeries: array indices on both the spatial and the frame axes")
        if self._fg:
            return self._flat_item(key)
        out = np.asarray(self._view[key]).astype(np.float32)
        s = np.asarray(self._s[key])
        o = np.asarray(self._o[key])
        return out * s + o

    def __array__(self, dtype: Any = None, copy: Any = None) -> np.ndarray:
        out = self[...]
        return out if dtype is None else out.astype(dtype, copy=False)
