"""The work of a study is there again when it is opened again: ROIs, layers, the underlay, and the scan and
reco shown last (no Tk). The zero point of the position is kept in ``shown["zero"]``.

``KeepingMixin`` is a base of ``ViewerController``. It is off until ``start_keeping_work`` is called; while it
is off nothing is read, written or locked. The files, the lock and the saving thread are
``app/services/work_store.py``.

The person can start fresh (the present state is saved and set aside, the study stands as if opened for the
first time, but for a type and pose chosen by hand: they correct the record of the animal and are no work)
and go back to a state that was set aside; nothing is deleted. What an opening says about the kept
work goes to the view's ``set_work_note``, as does the state of saving (a view without it gets lines about
saving in the status bar). When the last save, made as a study goes, fails, the bar has gone with the study:
the status bar says it once, after the messages of the closing or the opening (not as the window closes: the
log only). The setting
``viewer.work.keep`` is read at every opening.

The state is collected on the main thread: at most once per second after a change (from the worker poll), and
when the study goes. While the last save failed, the bar says so and the save is tried again every 30 s.
Fields and arrays of the kept work that this version does not know, and ROI and layer entries it cannot read,
are handed on unchanged with every save.

Label layers (the editable ones and those with unsaved edits) are collected from the layer stack and from
the layers that wait in ``_park``. Their voxels are copied only after a change, at most once in 2 s per
layer (always when the study goes). Kept label layers come back through ``_park``, with the first image.

Every other layer that was read from a scan or a file is kept by its source (``_layer_source``), with its look
and without voxels. Its source is read again after the first image (scans by the worker, files in a thread,
one at a time) and the layer joins the stack at its place. An entry whose layer is not there (yet) is handed
on unchanged. The underlay is kept in ``shown`` by its scan or file and its style.
"""
from __future__ import annotations

import dataclasses
import errno
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from brkraw_viewer.core import niftiinfo
from brkraw_viewer.core.labelio import load_label_nifti
from brkraw_viewer.core.layer_handle import TemporaryLayer
from brkraw_viewer.core.layers import DisplayStyle, Layer, check_alpha

from ..services import work_store
from ..services.viewer_config import keep_work_setting
from ..workers.shm import release_shared_array
from .registration import _or_none
from .underlay import DEFAULT_SCAN_ALPHA_OVER_UNDERLAY
from .viewer_api import SPACES, visu_uids
from .waiting import _STYLE_STATE, _UNDERLAY_STATE, _plural

logger = logging.getLogger("brkraw.viewer")

_INTERVAL = 1.0  # seconds between two collections of the state
_CLOSE_TIMEOUT = 5.0  # seconds the last save is waited for
_COPY_INTERVAL = 2.0  # seconds between two copies of the voxels of one layer
_RETRY = 30.0  # seconds after which a failed save is tried again
_SAVED_SHOWN = 10.0  # seconds the note "saved again" stays
_SAVED = "Your work is saved again."
_STACK_EVENTS = ("layer_added", "layer_removed", "layer_changed", "order_changed")
_ROI_ID = re.compile(r"R[1-9][0-9]{0,5}")
_COLOR = re.compile(r"#[0-9a-f]{6}")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_NEWER = ("The work kept for this study was saved by a newer version of BrkRaw Viewer: "
          "it is not shown and not changed")
_JOB = "keeplayer-"  # job id of a scan read for a kept layer
_FRESH = "Started fresh; the work of before is kept under Earlier work"
_ELSEWHERE = "This study is open in another window"
_NAMED = 2  # how many layers that cannot be put back the note names
_CHANGED, _ABSENT, _UNREAD, _MISSING = ("the file has changed", "the file is not there", "could not be read",
                                        "not in this study")
_REASONS = {errno.ENOSPC: "the disk is full",
            **dict.fromkeys((errno.EACCES, errno.EPERM, errno.EROFS), "the folder cannot be written")}
if hasattr(errno, "EDQUOT"):  # not on every system
    _REASONS[errno.EDQUOT] = "your disk quota is used up"


def _why_not_saved(state: work_store.SaveState) -> str:
    """The reason of a failed save in plain words."""
    return _REASONS.get(state.code) or state.reason or str(state.error)


def _failure_of(exc: Exception) -> work_store.SaveState:
    """The failed save that ``exc`` ended before the saver had it."""
    code, reason = (exc.errno, exc.strerror) if isinstance(exc, OSError) else (None, None)
    return work_store.SaveState(None, " ".join(f"{type(exc).__name__}: {exc}".split()), code, reason)


class _Study:
    """What is held for the open study, from its opening until it goes."""

    def __init__(self, store: work_store.WorkStore) -> None:
        self.store = store
        self.saver: Optional[work_store.Saver] = None
        self.keeping = True  # False: nothing is saved (in use, newer version, not readable)
        self.why = ""  # why nothing is saved
        self.earlier = 0  # how many states are set aside
        self.restored = False  # kept work was put back
        self.underlay_back = False  # the underlay is all that was put back
        self.zero_back = False  # a zero point was put back
        self.locked = False
        self.has_work = False  # there is kept work: an empty state is saved over it
        self.extra: Dict[str, Any] = {}  # fields of the document that this version does not know
        self.shown: Dict[str, Any] = {}
        self.pose_back = ""  # the pose chosen by hand that is put back, as the note says it
        self.held: List[Any] = []  # ROI entries that are not shown
        self.arrays: Dict[str, np.ndarray] = {}  # arrays handed on unchanged
        self.masks: Dict[str, np.ndarray] = {}  # the copies handed to the saver last
        self.text: Optional[str] = None  # the document handed over last
        self.changed = False
        self.collected = 0.0
        self.failing: Optional[tuple] = None  # the failure of saving that the note has said
        self.said = ""  # the note shown last (the person may have closed it)
        self.saved_until = 0.0  # when the note "saved again" goes
        self.held_layers: List[Any] = []  # layer entries that are not shown
        self.copies: Dict[str, tuple] = {}  # layer key -> (token of the voxels, time, copy)
        self.empty: Dict[str, tuple] = {}  # layer key -> (token of the voxels, holds no label)
        self.solid = False  # the last collection found a layer that is not empty
        self.stale = False  # the last collection kept an old copy of changed voxels
        self.space: Optional[str] = None  # of the kept layers that are not hidden, at the last collection
        # layers kept by their source
        self.placed: Dict[str, int] = {}  # layer key -> its place in the kept order
        self.pending: Dict[str, Dict[str, Any]] = {}  # layer key -> record of a layer that is not there
        self.waiting: deque = deque()  # records whose source is still to be read
        self.loading: Optional[Dict[str, Any]] = None  # the record whose source is being read
        self.job: Optional[str] = None  # the worker job of ``loading``
        self.inbox: deque = deque()  # (record, what was read or why not), filled by the reading thread too
        self.busy = False
        self.thresholds: Dict[str, tuple] = {}  # layer key -> (key of the threshold layer, threshold)
        self.held_underlay: Optional[Dict[str, Any]] = None  # the kept underlay while it is not shown
        self.underlay_wait: Optional[Dict[str, Any]] = None  # source of the underlay that is being put back
        self.underlay_key: Optional[tuple] = None  # Space of a file read outside the scan worker
        self.sourced = False  # the last collection found a layer kept by its source
        self.left_out_now: List[str] = []  # layers of the last collection that are not kept
        # what the opening says
        self.head = ""  # a line that replaces the count
        self.date = ""
        self.counts = [0, 0, 0]  # ROIs, layers being put back, entries that could not be read
        self.problems: List[str] = []
        self.left_out: List[str] = []
        # the button Start fresh of the note
        self.fresh: Optional[str] = None  # as the view was told last; None: there is none
        self.present = True  # there is something to set aside


def _int(value: Any, low: int = 0) -> int:
    if type(value) is not int or value < low:
        raise ValueError(f"got {value!r}, expected an integer of at least {low}")
    return value


def _floats(value: Any, count: int) -> Tuple[float, ...]:
    out = tuple(float(v) for v in value)
    if len(out) != count or not all(math.isfinite(v) for v in out):
        raise ValueError(f"got {value!r}, expected {count} numbers")
    return out


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(what)


def _roi_of(entry: Any, mask: Optional[np.ndarray]) -> Dict[str, Any]:
    """The ROI of a kept entry, without a series, a job or a window; raises when the entry is damaged."""
    grid = entry["grid"]
    matrix = tuple(_int(n, 1) for n in grid["matrix"])
    _require(len(matrix) == 3, "matrix")
    affine = np.array(grid["affine"], dtype=float)
    _require(affine.shape == (4, 4) and bool(np.isfinite(affine).all()), "affine")
    _require(grid["domain"] in ("scan", "file") and isinstance(grid["frame"], str), "grid")
    axis = _int(entry["axis"])
    _require(axis < 3, "axis")
    index = _int(entry["index"])
    _require(index < matrix[axis], "index")
    plane = tuple(n for a, n in enumerate(matrix) if a != axis)
    _require(mask is not None and mask.dtype == np.bool_ and tuple(mask.shape) == plane, "mask")
    _require(isinstance(entry["id"], str) and _ROI_ID.fullmatch(entry["id"]) is not None, "id")
    _require(entry["shape"] in ("rect", "ellipse"), "shape")
    _require(isinstance(entry["color"], str) and _COLOR.fullmatch(entry["color"]) is not None, "color")
    _require(isinstance(entry["where"], str) and type(entry["active"]) is bool, "where")
    scan_id = entry["scan_id"]
    _require(scan_id is None or type(scan_id) is int, "scan_id")
    derived = entry.get("derived")  # (path of the file, name of the derived image it was drawn on)
    if derived is not None:
        derived = tuple(derived)
        _require(len(derived) == 2 and all(isinstance(text, str) for text in derived), "derived")
    view = entry.get("view")
    if view is not None:
        shape, geometry, view_axis, view_index, render, render_affine = view
        _require(shape in ("rect", "ellipse"), "view")
        view = (shape, _floats(geometry, 4), _int(view_axis), _int(view_index),
                tuple(_int(n, 1) for n in render), np.array(render_affine, dtype=float).tobytes())
    return {
        "id": entry["id"], "shape": entry["shape"], "geometry": _floats(entry["geometry"], 4), "axis": axis,
        "index": index, "thickness": _int(entry["thickness"], 1), "mask": mask, "n": int(mask.sum()),
        "color": entry["color"], "seq": _int(entry["seq"]),
        "grid": (grid["domain"], grid["frame"], matrix, affine), "scan_id": scan_id, "where": entry["where"],
        "derived": derived, "was_active": entry["active"], "view": view, "series": None, "pending": None, "job_id": None, "win": None,
        "kept": entry,  # its unknown fields go with it
    }


def _entry_of(roi: Dict[str, Any], active: bool) -> Dict[str, Any]:
    kept = roi.get("kept") or {}
    domain, frame, matrix, affine = roi["grid"]
    entry = dict(kept)
    entry.update(
        id=roi["id"], shape=roi["shape"], geometry=[float(g) for g in roi["geometry"]], axis=int(roi["axis"]),
        index=int(roi["index"]), thickness=int(roi.get("thickness", 1)), color=roi["color"],
        seq=int(roi.get("seq", 0)), scan_id=None if roi.get("scan_id") is None else int(roi["scan_id"]),
        where=str(roi.get("where", "another image")), active=bool(active),
        grid={**(kept.get("grid") or {}), "domain": str(domain), "frame": str(frame),
              "matrix": [int(n) for n in matrix], "affine": np.asarray(affine, dtype=float).tolist()},
    )
    if roi.get("derived"):
        entry["derived"] = list(roi["derived"])
    else:
        entry.pop("derived", None)
    view = roi.get("view")
    if view is None:
        entry.pop("view", None)
    else:
        entry["view"] = [view[0], [float(g) for g in view[1]], int(view[2]), int(view[3]),
                         [int(n) for n in view[4]], np.frombuffer(view[5], dtype=float).tolist()]
    return entry


def _plain(value: Any) -> Any:
    """``value`` with numpy values and tuples as JSON takes them."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value.tolist() if isinstance(value, (np.ndarray, np.generic)) else value


def _matrix(value: Any) -> np.ndarray:
    matrix = np.array(value, dtype=float)
    _require(matrix.shape == (4, 4) and bool(np.isfinite(matrix).all()), "affine")
    return matrix


def _zero_of(value: Any) -> Dict[str, Any]:
    """The kept zero point: in scanner mm, or in the world of one Space, scan and reco; raises when damaged."""
    if "scanner" in value:
        return {"scanner": np.array(_floats(value["scanner"], 3))}
    space = tuple(value["space"])
    _require(len(space) == 3 and space[0] in SPACES and all(v is None or isinstance(v, str) for v in space), "space")
    flips = tuple(value["flips"])
    _require(len(flips) == 3 and all(type(v) is bool for v in flips), "flips")
    scan = (_int(value["scan"]), _int(value["reco"]), _int(value["pack"]))
    return {"world": np.array(_floats(value["world"], 3)), "space": space, "scan": scan, "flips": flips}


def _layer_of(entry: Any, data: Optional[np.ndarray]) -> Dict[str, Any]:
    """The label layer of a kept entry with its state; raises when the entry or its voxels are damaged."""
    shape = tuple(_int(n, 1) for n in entry["shape"])
    _require(data is not None and data.shape == shape and len(shape) >= 3 and str(data.dtype) == entry["dtype"]
             and data.dtype.kind in "biu", "voxels")
    for name in ("key", "id", "space", "name"):
        _require(isinstance(entry[name], str) and (name == "name" or bool(entry[name])), name)
    _require(entry["id"] != "base", "id")
    for name in ("visible", "editable", "unsaved", "selected"):
        _require(type(entry[name]) is bool, name)
    rules = dict(entry["transparency"])
    if "values" in rules:
        rules["values"] = [_int(v) for v in rules["values"]]
    transform = entry["transform"]
    layer = Layer(
        id=entry["id"], name=entry["name"], kind="label", source="array", space=entry["space"], shape=shape,
        affine=_matrix(entry["affine"]), dtype=str(data.dtype), frames=_int(entry["frames"], 1),
        frame_policy=entry["frame_policy"], fixed_frame=_int(entry["fixed_frame"]), visible=entry["visible"],
        alpha=entry["alpha"], cmap=entry["cmap"], fill=entry["fill"], borders=entry["borders"],
        border_color=entry["border_color"], transparency=rules, editable=entry["editable"],
        nbytes=int(data.nbytes), transform=None if transform is None else _matrix(transform),
    )
    return {
        "layer": layer, "data": data, "key": entry["key"], "kept": entry, "order": _int(entry["order"]),
        "unsaved": entry["unsaved"], "selected": entry["selected"], "painted_last": bool(entry.get("painted_last")),
        "drawn_on": entry.get("drawn_on", False),  # False: saved before the image of a label was kept
        "carried": bool(entry.get("carried")), "nifti": bool(entry.get("nifti")),
        "on_scan": bool(entry.get("on_scan")), "grid": _grid_note_of(entry.get("grid")), **_state_of(entry),
    }


def _grid_note_of(value: Any) -> Optional[tuple]:
    """The kept note of the file's grid (``_file_grids``). None when there is none (work kept by an earlier
    version) or it is malformed, including an affine that is not a usable matrix: the layer is then carried by a
    turn like any other."""
    try:
        _require(type(value["accepted"]) is bool, "accepted")
        affine = _matrix(value["affine"])
        _require(np.array_equal(affine[3], (0.0, 0.0, 0.0, 1.0))
                 and int(np.linalg.matrix_rank(affine[:3, :3])) == 3, "affine")
        return tuple(_shape3(value["shape"])), affine, value["accepted"]
    except Exception:
        return None


def _state_of(entry: Any) -> Dict[str, Any]:
    """The state of the controller that a kept entry holds for its layer."""
    names = {int(k): v for k, v in entry["names"].items()}
    _require(all(isinstance(v, str) for v in names.values()), "names")
    colors = {int(k): tuple(_int(c) for c in v) for k, v in entry["colors"].items()}
    _require(all(len(c) == 3 and max(c) <= 255 for c in colors.values()), "colors")
    active = entry["active"]
    three_d = entry.get("three_d")
    if three_d is not None:
        three_d = dict(three_d)
        if three_d.get("tf") is not None:
            three_d["tf"] = tuple((float(x), float(a)) for x, a in three_d["tf"])
        if three_d.get("labels") is not None:
            three_d["labels"] = [_int(v) for v in three_d["labels"]]
    lut = entry.get("lut")
    _require(lut is None or isinstance(lut, str), "lut")
    return {"names": names, "colors": colors, "added": {_int(v) for v in entry["added"]},
            "active": None if active is None else _int(active), "lut": lut, "three_d": three_d}


def _shape3(value: Any) -> List[int]:
    out = [_int(n, 1) for n in value]
    _require(len(out) == 3, "shape")
    return out


def _from_of(source: Any) -> Dict[str, Any]:
    """The kept note of where a layer or the underlay came from; raises when it is damaged."""
    if source["type"] == "scan":
        _int(source["scan"])
        _int(source["reco"])
        if "shape" in source:
            _shape3(source["shape"])
    else:
        _require(source["type"] == "file" and isinstance(source["path"], str) and bool(source["path"]), "from")
        relative = source.get("relative")
        _require(relative is None or isinstance(relative, str), "relative")
        _int(source["size"])
        _int(source["mtime"])
        _require(source["kind"] in ("image", "label", "overlay", "underlay"), "kind")
        if source.get("affine") is not None:  # an underlay that lies on a scan by its voxels
            _matrix(source["affine"])
    return dict(source)


def _source_of(entry: Any) -> Dict[str, Any]:
    """The record of a layer kept by its source; raises when the entry is damaged."""
    for name in ("key", "id", "space", "name", "kind"):
        _require(isinstance(entry[name], str) and (name == "name" or bool(entry[name])), name)
    _require(entry["id"] != "base" and entry["kind"] in ("image", "label"), "id")
    for name in ("visible", "editable", "selected"):
        _require(type(entry[name]) is bool, name)
    source = _from_of(entry["from"])
    _require(source["type"] == "file" or "shape" in source, "shape")
    rules = dict(entry["transparency"])
    if "values" in rules:
        rules["values"] = [_int(v) for v in rules["values"]]
    frames = _int(entry["frames"], 1)
    target = entry.get("threshold_layer")
    _require(target is None or isinstance(target, str), "threshold_layer")
    transform = entry["transform"]
    window, neg_window = entry["window"], entry["neg_window"]
    probe = Layer(
        id=entry["id"], name=entry["name"], kind=entry["kind"], source="array", space=entry["space"],
        shape=(1, 1, 1, frames), affine=_matrix(entry["affine"]), dtype="float32", frames=frames,
        frame_policy=entry["frame_policy"], fixed_frame=_int(entry["fixed_frame"]), visible=entry["visible"],
        alpha=entry["alpha"], cmap=entry["cmap"], window=None if window is None else tuple(window),
        interpolation=entry["interpolation"], negative=entry["negative"], neg_cmap=entry["neg_cmap"],
        neg_window=None if neg_window is None else tuple(neg_window), threshold=entry["threshold"],
        below=entry["below"], outline=entry["outline"], fill=entry["fill"], borders=entry["borders"],
        border_color=entry["border_color"], transparency=rules, editable=entry["editable"],
        transform=None if transform is None else _matrix(transform),
    )
    return {
        "key": entry["key"], "id": entry["id"], "kept": entry, "layer": probe, "source": source,
        "selected": entry["selected"], "carried": bool(entry.get("carried")), "nifti": bool(entry.get("nifti")),
        "on_scan": bool(entry.get("on_scan")), "target": target, "failed": False, **_state_of(entry),
    }


def _named(source: Dict[str, Any], name: str) -> str:
    """How the note names what cannot be put back."""
    return f"S{source['scan']} R{source['reco']}" if source["type"] == "scan" else name


def _file_of(source: Dict[str, Any], study: Optional[str]) -> Tuple[Optional[str], str]:
    """``(path, "")`` of the file a note names, when it is still the same; else ``(None, why)``."""
    paths = [source["path"]]
    if study is not None and source.get("relative"):
        paths.append(os.path.join(study, source["relative"]))
    why = _ABSENT
    for path in paths:
        try:
            if not os.path.isfile(path):
                continue
            facts = os.stat(path)
        except OSError:
            continue
        if facts.st_size == source["size"] and facts.st_mtime_ns == source["mtime"]:
            return path, ""
        why = _CHANGED
    return None, why


def _merged(listed: list, held: list) -> list:
    """The entries of the document: ``listed`` as ``(entry, place or None)`` in stack order, with the entries
    ``held`` as ``(place, entry)`` put back at their places."""
    waiting = deque(sorted(held, key=lambda item: item[0]))
    after: List[Optional[int]] = [None] * len(listed)  # the next known place at or after each listed entry
    following: Optional[int] = None
    for i in range(len(listed) - 1, -1, -1):
        following = listed[i][1] if listed[i][1] is not None else following
        after[i] = following
    out: list = []
    for i, (entry, _place) in enumerate(listed):
        while waiting and (after[i] is None or waiting[0][0] < after[i]):
            out.append(waiting.popleft()[1])
        entry["order"] = len(out) + 1
        out.append(entry)
    out.extend(entry for _place, entry in waiting)
    return out


def _same_roi(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """True when ``a`` and ``b`` are one ROI (it stayed on screen with a shown file while its study went)."""
    if a["id"] != b["id"] or a.get("mask") is None or b.get("mask") is None or b.get("grid") is None:
        return False
    return (all(a[k] == b[k] for k in ("shape", "geometry", "axis", "index", "thickness"))
            and a["grid"][:3] == b["grid"][:3] and np.allclose(a["grid"][3], b["grid"][3], rtol=0.0, atol=1e-4)
            and np.array_equal(a["mask"], b["mask"]))


def _date_text(when: float) -> str:
    then = time.localtime(when)
    text = f"{then.tm_mday} {_MONTHS[then.tm_mon - 1]}"
    return text if then.tm_year == time.localtime().tm_year else f"{text} {then.tm_year}"


class KeepingMixin:
    _keep_on: bool = False
    _keep: Optional[_Study] = None
    _keep_opening: bool = False  # a study is being opened: what is to be said waits for its end
    _keep_note: str = ""  # what the opening says about the kept work
    _keep_lines: Optional[deque] = None  # lines about saving, filled by the thread of the saver too
    _keep_lost: str = ""  # for the status bar: the last save of a study that went failed
    _roi_reserved: frozenset = frozenset()  # ids of kept ROIs that are not shown
    _keep_subject: Optional[tuple] = None  # (type, pose) of kept layers, set again after those of the reco
    _keep_by_hand: bool = False  # they were kept as chosen by hand

    def start_keeping_work(self) -> None:
        """Keep the work of the studies opened from now on (the application calls this; off otherwise)."""
        self._keep_lines = deque()
        if not self._keep_on:
            self._layers.subscribe(lambda event, *_: self._keep_mark() if event in _STACK_EVENTS else None)
        self._keep_on = True

    def _keep_mark(self) -> None:
        """The work may have changed (constant time: this runs with every frame of a movie)."""
        study = self._keep
        if study is not None:
            study.changed = True

    def _keep_voxels_changed(self, layer_id: str) -> None:
        """The voxels of a layer may be other ones: they are copied again (constant time)."""
        counts = self.__dict__.setdefault("_layer_voxels", {})
        counts[layer_id] = counts.get(layer_id, 0) + 1
        self.__dict__.get("_label_values_cache", {}).pop(layer_id, None)
        self._tiles_changed(layer_id)
        self._keep_mark()

    def _keep_changed_in_place(self, layer_id: str) -> None:
        """An extension changed the voxels of a layer: it is not what its source holds any more. The change
        itself was counted before it was drawn (``_forget_scan_histogram``)."""
        self.__dict__.get("_layer_source", {}).pop(layer_id, None)
        self._keep_mark()

    # ----- the study comes -----

    def _keep_open(self, path: Any, store: Optional[work_store.WorkStore] = None) -> None:
        """A study was opened and no scan is selected yet: find its kept work and put it back. ``store``: the
        one of a study that stays open (a state of it was set aside or chosen)."""
        if not self._keep_on:
            return
        self._keep_note, self._keep_subject, self._keep_by_hand = "", None, False
        self._keep_show("")
        if store is None and not keep_work_setting():
            return  # nothing is read, locked or made
        try:
            if store is None:
                store = work_store.WorkStore(work_store.study_key(self._keep_study_uid(), path))
            study = _Study(store)
            self._keep = study
            if not study.store.folder.exists():
                return  # nothing is kept, and no folder is made before the first ROI or layer
            state = study.store.lock()
            study.locked = state in (work_store.LOCKED, work_store.UNSUPPORTED)
            study.keeping = state != work_store.IN_USE
            if not study.keeping:
                study.why = _ELSEWHERE
            study.earlier = len(study.store.shelved_names())
            loaded = study.store.load()
            # the ROIs wait for the image of this opening, not for one that is still shown
            self._roi_after = self._viewer_volume
            count = self._keep_take(study, loaded)
            if state == work_store.IN_USE and (loaded is None or not (loaded.newer or loaded.error)):
                layers = (bool(study.pending) or study.zero_back
                          or (self._park is not None and bool(self._park.get("report"))))
                shown = f"its {'work is' if layers else 'ROIs are'} shown, " if count else ""
                study.head = f"This study is open in another window: {shown}changes here are not kept"
                self._keep_compose(study)
            if study.earlier and not (self._keep_note or study.restored):
                kept = "state is" if study.earlier == 1 else "states are"
                self._keep_note = f"No current work; {study.earlier} earlier {kept} kept"
        except Exception:
            logger.warning("Kept work: not restored", exc_info=True)

    def _keep_study_uid(self) -> Optional[str]:
        for scan_id, _label in self.dataset.scan_entries():
            for reco_id, _name in self.dataset.reco_entries(scan_id):
                uid = visu_uids(self.dataset, scan_id, reco_id)[1]
                if uid:
                    return uid
        return None

    def _keep_take(self, study: _Study, loaded: Optional[work_store.Loaded]) -> int:
        """Put the loaded work among the waiting ROIs and layers; returns how many of them it gave."""
        if loaded is None:
            return 0
        if loaded.newer or loaded.error is not None:
            study.keeping = False
            study.store.unlock()
            self._keep_note = _NEWER if loaded.newer else f"Work not saved: {loaded.error}"
            study.why = ("The work kept for this study was saved by a newer version of BrkRaw Viewer"
                         if loaded.newer else f"The kept work was not read: {loaded.error}")
            return 0
        keeping, study.keeping = study.keeping, False  # a restore that fails must not be saved over the work
        study.has_work = True
        document = dict(loaded.document)
        entries = document.pop("rois", [])
        if not isinstance(entries, list):
            entries = [entries]
        layer_entries = document.pop("layers", [])
        if not isinstance(layer_entries, list):
            layer_entries = [layer_entries]
        shown = document.pop("shown", None)
        mine = study.shown.get("zero")  # set here before another window's work was taken in
        study.shown = dict(shown) if isinstance(shown, dict) else {}
        if mine is not None:
            study.shown["zero"] = mine
        elif "zero" in study.shown:
            try:
                _zero_of(study.shown["zero"])
                study.zero_back = True
                if self._keep_opening:
                    self._center = None  # the kept point is put back with the first positions
            except Exception as exc:
                logger.warning("Kept work %s: the zero point is not restored: %s: %s", study.store.folder,
                               type(exc).__name__, exc)
        study.extra = document
        left_out = document.pop("left_out", [])
        read = {name: loaded.array(name) for name in loaded.names}
        rois, used = [], set()
        for entry in entries:
            try:
                name = f"roi/{entry['id']}"
                rois.append(_roi_of(entry, read.get(name)))
                used.add(name)
            except Exception as exc:
                logger.warning("Kept work %s: a ROI is not shown: %s: %s", study.store.folder,
                               type(exc).__name__, exc)
                study.held.append(entry)
        live = self._keep_candidates()
        here = {(dicts.get("_layer_keys") or {}).get(lay.id) for lay, dicts, _sets, _ids in live}
        records, sources, seen = [], [], set()
        for place, entry in enumerate(layer_entries):
            try:
                key = entry["key"]
                name = f"layer/{key}"
                _require(key not in seen, "key")
                if key in here:  # the same folder opened again: the layer is still listed
                    study.placed[key] = place
                    used.add(name)
                    continue
                if "from" in entry:
                    sources.append(_source_of(entry))
                else:
                    records.append({**_layer_of(entry, read.get(name)), "order": place})
                    used.add(name)
                study.placed[key] = place
                seen.add(key)
            except Exception as exc:
                logger.warning("Kept work %s: a layer is not shown: %s: %s", study.store.folder,
                               type(exc).__name__, exc)
                study.held_layers.append(entry)
        held_ids = {e["id"] for e in study.held if isinstance(e, dict) and isinstance(e.get("id"), str)}
        study.arrays = {name: array for name, array in read.items()
                        if array is not None and (name not in used or name[4:] in held_ids)}
        self._roi_reserved = frozenset(held_ids | {n[4:] for n in study.arrays if n.startswith("roi/")})
        # e.g. of a shown file: not in the kept work yet
        others = bool(self._rois or self._roi_waiting or any(lay.kind == "label" for lay, *_ in live)
                      or any((dicts.get("_layer_source") or {}).get(lay.id) for lay, dicts, *_ in live)
                      or mine is not None)
        stored = dict(study.shown)  # the collection below writes the present Space over it
        self._keep_add_waiting(rois)
        if records:
            self._keep_add_layers(records)
        self._keep_add_sources(study, sources)
        underlay = stored.get("underlay")
        of_file = (isinstance(underlay, dict) and isinstance(underlay.get("from"), dict)
                   and underlay["from"].get("type") == "file")
        kind, pose = stored.get("subject_type"), stored.get("subject_pose")
        hand = bool(self._keep_opening and stored.get("by_hand") is True
                    and isinstance(kind, str) and isinstance(pose, str))
        if self._keep_opening and (records or sources or of_file or hand):
            self._keep_space(stored, records + sources)
        if hand:
            self._keep_subject, self._keep_by_hand = (kind, pose), True
            study.pose_back = f"the pose {kind}, {pose.replace('_', ' ')}"
        self._keep_restore_underlay(study, underlay)
        if not others:  # what was read is what was handed over last: opening alone does not save
            document, study.masks = self._keep_collect(study)
            study.text = json.dumps(document, sort_keys=True)
        study.keeping = keeping
        # an entry that is no layer at all is handed on and not counted
        unread = len(study.held) + sum(1 for e in study.held_layers if isinstance(e, dict))
        listed = {lay.name for lay, *_ in live}
        study.left_out = [n for n in left_out if isinstance(n, str) and n not in listed] \
            if isinstance(left_out, list) else []
        if study.left_out:
            logger.warning("Kept work %s: not kept: %s", study.store.folder, ", ".join(study.left_out))
        study.date = _date_text(loaded.time or 0.0)
        failed = sum(1 for record in sources if record["failed"])
        study.counts = [len(rois), len(records) + len(sources) - failed, unread]
        back = study.underlay_wait is not None
        study.underlay_back = back and not (rois or records or sources)
        study.restored = bool(rois or records or sources or back or study.zero_back or study.pose_back)
        self._keep_compose(study)
        return len(rois) + len(records) + len(sources) + int(study.zero_back) + int(hand)

    def _keep_compose(self, study: _Study) -> None:
        """The line about what is put back and what is not; it is said again when it changes."""
        rois, layers, unread = study.counts
        line = study.head
        if not line:
            kinds = [_plural(n, word) for n, word in ((rois, "ROI"), (layers, "layer")) if n]
            if not kinds and study.underlay_back:
                kinds = ["the underlay"]
            if study.zero_back:
                kinds.append("a zero point")
            if study.pose_back:
                kinds.append(study.pose_back)
            if unread:
                kinds = kinds or [_plural(0, "ROI" if study.held else "layer")]
                kinds.append(f"{unread} could not be read")
            if not (kinds or study.problems or study.left_out):
                return
            line = f"Restored work of {study.date}:" + (f" {', '.join(kinds)}" if kinds else "")
        parts = study.problems[:_NAMED]
        if len(study.problems) > _NAMED:
            parts.append(f"and {len(study.problems) - _NAMED} more")
        if study.left_out:
            names = ", ".join(study.left_out[:_NAMED])
            more = len(study.left_out) - _NAMED
            parts.append(f"not kept: {names}" + (f" and {more} more" if more > 0 else ""))
        if parts:
            line += (" " if line.endswith(":") else "; ") + "; ".join(parts)
        self._keep_note = line

    def _keep_problem(self, study: _Study, name: str, why: str) -> None:
        logger.warning("Kept work %s: not put back: %s: %s", study.store.folder, name, why)
        study.problems.append(f"{name}: {why}")

    def _keep_scan_there(self, source: Dict[str, Any]) -> bool:
        scan, reco = source["scan"], source["reco"]
        return (scan in [int(s) for s, _ in self.dataset.scan_entries()]
                and reco in [int(r) for r, _ in self.dataset.reco_entries(scan)])

    def _keep_add_sources(self, study: _Study, records: list) -> None:
        """The layers kept by their source wait for it; their ids are held for them."""
        used = set(self._layers.ids()) | self._layers.reserved | {"base"}
        for record in records:
            while record["id"] in used:
                record["id"] += "+"
            used.add(record["id"])
            self._layers.reserved.add(record["id"])
            study.pending[record["key"]] = record
            source = record["source"]
            if source["type"] == "scan" and not self._keep_scan_there(source):
                record["failed"] = True
                self._keep_problem(study, _named(source, record["layer"].name), _MISSING)
            else:
                study.waiting.append(record)

    def _keep_add_waiting(self, rois: list) -> None:
        """Kept ROIs join the waiting ones, in their order; an id in use gets the lowest free number."""
        have = [*self._rois.values(), *self._roi_waiting.values()]
        rois = [r for r in sorted(rois, key=lambda r: r["seq"]) if not any(_same_roi(r, o) for o in have)]
        offset = max((int(r.get("seq", 0)) for r in have), default=0)
        taken = {r["id"] for r in have} | set(self._roi_reserved)
        renamed = []
        for roi in rois:
            if roi["id"] in taken:
                renamed.append(roi)
            taken.add(roi["id"])
        for roi in renamed:
            number = 1
            while f"R{number}" in taken:
                number += 1
            roi["id"] = f"R{number}"
            taken.add(roi["id"])
        for roi in rois:
            roi["seq"] += offset
            self._roi_seq = max(int(getattr(self, "_roi_seq", 0)), roi["seq"])
            self._roi_waiting[roi["id"]] = roi
        if rois:
            self._publish_rois()
        for roi in rois:
            self._emit_viewer_event("roi_added", id=roi["id"])

    def _keep_add_layers(self, records: list) -> None:
        """Kept layers join the layers that wait for an image (``_take_parked_layers``), in their order; an id
        in use gets a free one."""
        park = self._park
        if park is None:
            park = self._park = {"layers": [], "state": {"dicts": {}, "sets": {}, "ids": {}, "windows": {}},
                                 "space": records[0]["layer"].space, "ready": True}
            if self._external_name is not None:  # they wait for the scan, not for the shown file
                behind = self._scan_behind or {}
                park.update(ready=False, scan=behind.get("scan"), view=None, underlay={"_ul_choice": None})
        report = park.setdefault("report", set())
        dicts, sets, ids = park["state"]["dicts"], park["state"]["sets"], park["state"]["ids"]
        used = set(self._layers.ids()) | self._layers.reserved | {"base"}
        for record in sorted(records, key=lambda r: r["order"]):
            layer = record["layer"]
            while layer.id in used:
                layer.id += "+"
            lid = layer.id
            used.add(lid)
            self._layers.reserved.add(lid)
            park["layers"].append(layer)
            report.add(lid)
            image = record["drawn_on"]  # None: it never belonged to an image
            if isinstance(image, str):
                dicts.setdefault("_label_images", {})[lid] = image
            elif image is False:
                sets.setdefault("_label_image_unknown", set()).add(lid)
            for name, value in (("_layer_data", record["data"]), ("_layer_keys", record["key"]),
                                ("_layer_kept", record["kept"]), ("_layer_label_names", record["names"]),
                                ("_layer_custom_colors", record["colors"]),
                                ("_layer_extra_indices", record["added"]),
                                ("_layer_active_index", record["active"]), ("_layer_lut_source", record["lut"]),
                                ("_layer_3d", record["three_d"]), ("_layer_grid", record["grid"])):
                if name == "_layer_data" or value:  # nothing is made for what the layer does not have
                    dicts.setdefault(name, {})[lid] = value
            for name, value in (("_layer_dirty", record["unsaved"]), ("_layer_carried", record["carried"]),
                                ("_nifti_layer_ids", record["nifti"]), ("_layer_on_scan", record["on_scan"])):
                if value:
                    sets.setdefault(name, set()).add(lid)
            if record["selected"] and layer.editable and self._selected_layer_id is None:
                ids["_selected_layer_id"] = lid
            if record["painted_last"] and self.__dict__.get("_paint_last") is None:
                ids["_paint_last"] = lid

    def _keep_space(self, shown: Dict[str, Any], records: list) -> None:
        """At an opening: the Space of the kept layers, set before the first scan is asked for."""
        space = shown.get("space")
        if space not in SPACES:
            space = records[0]["layer"].space if records else "subject_ras"
        if space not in SPACES:
            return
        st = self.state.viewer
        st.space = space
        self._space_wait = None
        for name, value in (("set_viewer_space", space), ("set_viewer_subject_enabled", space == "subject_ras")):
            setter = getattr(self._view, name, None)
            if callable(setter):
                setter(value)
        if space == "subject_ras":
            kind, pose = shown.get("subject_type"), shown.get("subject_pose")
            if (kind is None or isinstance(kind, str)) and (pose is None or isinstance(pose, str)):
                self._keep_subject = (kind, pose)
                st.subject_type, st.subject_pose = kind, pose
        if self._convert_use_viewer_orientation:
            self._sync_convert_orientation_from_viewer()
        for callback in list(self._viewer_space_listeners):
            try:
                callback(space)
            except Exception:
                logger.debug("Space listener failed", exc_info=True)

    def _keep_apply_subject(self) -> None:
        """The first reco of an opened study: kept values that were chosen by hand, or that differ from the
        recorded ones (work of an earlier version), are chosen by hand again."""
        subject, self._keep_subject = self._keep_subject, None
        marked, self._keep_by_hand = self._keep_by_hand, False
        if subject is None:
            return
        kind, pose = subject
        st = self.state.viewer
        if not marked and (kind, pose) == (st.subject_type, st.subject_pose):
            return
        st.subject_type, st.subject_pose = kind, pose
        if kind and pose:
            self._set_pose_hand((kind, pose))
            study = self._keep
            if study is not None and not study.pose_back:
                study.pose_back = f"the pose {kind}, {pose.replace('_', ' ')}"
                study.restored = True
                self._keep_compose(study)
        self._show_subject()

    def _keep_turn_pending(self, was: tuple, at: Optional[tuple] = None) -> None:
        """The kept layers that are not there yet go with a change of type, pose or flips; a scan that was
        read before is read again."""
        study = self._keep
        if study is None:
            return
        for record in study.pending.values():
            layer, source = record["layer"], record["source"]
            if self._turn_layer(layer, layer.space, was, source, bool(record["kept"].get("nifti")), set(), at,
                                record["on_scan"]):
                record["again"] = self._turn_by_selection
                carried = record["carried"] or not np.array_equal(
                    layer.affine, _matrix(record["kept"].get("affine", layer.affine)))
                record["carried"] = carried
                record["kept"] = {**record["kept"], "affine": _plain(layer.affine), "carried": carried,
                                  "transform": None if layer.transform is None else _plain(layer.transform)}

        def of_scan(record: Dict[str, Any]) -> bool:
            return not record.get("underlay") and (record.get("source") or {}).get("type") == "scan"

        again = [record for record, _result in study.inbox if of_scan(record)]
        study.inbox = deque(item for item in study.inbox if not of_scan(item[0]))
        if study.loading is not None and of_scan(study.loading):
            again.append(study.loading)
            study.loading = study.job = None
        study.waiting.extendleft(reversed(again))

    def _keep_first_scan(self, scan_entries: list) -> int:
        """The scan an opened study starts with: the one shown last when it is still there, else the first."""
        first = scan_entries[0][0]
        study = self._keep
        if study is None:
            return first
        scan, reco = study.shown.get("scan"), study.shown.get("reco")
        if type(scan) is not int or scan not in [s for s, _ in scan_entries]:
            return first
        if type(reco) is int:
            self._reco_back = (scan, reco)
        return scan

    # ----- where a layer or the underlay came from -----

    def _keep_file_note(self, path: Any, kind: str) -> Optional[Dict[str, Any]]:
        """The note of a file as it is now (before it is read); None when it cannot be told."""
        try:
            full = os.path.abspath(str(path))
            facts = os.stat(full)
            relative = None
            study = self.state.dataset.path
            if study is not None and os.path.isdir(study):
                inside = os.path.relpath(full, os.path.abspath(str(study)))
                if inside.split(os.sep)[0] != os.pardir and not os.path.isabs(inside):
                    relative = Path(inside).as_posix()
        except (OSError, ValueError):
            return None
        return {"type": "file", "path": full, "relative": relative, "kind": kind, "size": int(facts.st_size),
                "mtime": int(facts.st_mtime_ns)}

    def _keep_note_source(self, layer_id: str, note: Optional[Dict[str, Any]]) -> None:
        if note is not None and layer_id:
            self.__dict__.setdefault("_layer_source", {})[layer_id] = note
            self._keep_mark()

    # ----- the underlay -----

    def _keep_restore_underlay(self, study: _Study, kept: Any) -> None:
        """Choose the kept underlay, at an opening before the first scan is asked for."""
        if not isinstance(kept, dict):
            return
        study.held_underlay = kept
        if not self._keep_opening:
            return
        try:
            source = _from_of(kept["from"])
            style = dict(kept["style"])
            if source["type"] == "scan" and not self._keep_scan_there(source):
                self._keep_problem(study, _named(source, ""), _MISSING)
                return
        except Exception as exc:
            logger.warning("Kept work %s: the underlay is not shown: %s: %s", study.store.folder,
                           type(exc).__name__, exc)
            return
        of_scan = source["type"] == "scan"
        alone, over = self._scan_alphas()
        if "scan_alpha" in kept:
            try:
                alone = check_alpha(kept.get("scan_alpha_before", alone))
                over = check_alpha(kept["scan_alpha"])
            except ValueError as exc:
                logger.warning("Kept work: scan opacity: %s", exc)
        else:
            # Older work kept the scan's overlay style here. Only the window was the underlay's.
            style = vars(DisplayStyle(interpolation="nearest", window=style.get("window")))
            self._apply_look_chosen("underlay", False)
            over = DEFAULT_SCAN_ALPHA_OVER_UNDERLAY
        for name in _STYLE_STATE:
            if name in style:
                value = style[name]
                try:
                    self._ul_style.update(**{name: tuple(value) if isinstance(value, list) else value})
                except ValueError as exc:
                    logger.warning("Kept work: underlay style: %s", exc)
        self.__dict__["_pending_underlay_window"] = None  # the kept window is the one
        self._ul_visible = bool(kept.get("visible", True))
        self._ul_file = None if of_scan else source["path"]
        self._ul_choice = (source["scan"], source["reco"]) if of_scan else (-1, 0)
        self._restore_scan_alphas(alone, over)
        self._ul_note = study.underlay_wait = source
        if of_scan:
            self._emit_viewer_event("underlay_changed", scan_id=source["scan"], reco_id=source["reco"])
        else:
            study.underlay_key = self._underlay_space_key()
            study.waiting.appendleft({"underlay": True, "source": source})
        self._refresh_space_lock()

    def _keep_underlay_result(self, shape: Optional[tuple]) -> bool:
        """The worker answered for the underlay of a scan (``shape`` None: it could not be read). False when
        the scan is not the kept one: the underlay is not shown."""
        study = self._keep
        source = None if study is None else study.underlay_wait
        if source is not None and (source["type"] != "scan" or self._ul_note is not source):
            source = None
        if self._ul_file is None and self._ul_choice is not None and shape is not None:
            found = [int(n) for n in shape]
            if source is not None and found != source.get("shape", found):
                self._keep_underlay_done(study, source, "the scan has changed")
                return False
            scan, reco = self._ul_choice
            if self._ul_note is None or self._ul_note.get("shape") != found:
                self._ul_note = {**(self._ul_note or {}), "type": "scan", "scan": int(scan), "reco": int(reco),
                                 "shape": found}
        if source is not None:
            self._keep_underlay_done(study, source, None if shape is not None else _UNREAD)
        return True

    def _keep_underlay_done(self, study: _Study, source: Dict[str, Any], why: Optional[str]) -> None:
        study.underlay_wait = None
        if why is None:
            study.held_underlay = None  # it is shown: the person decides about it now
            return
        self._keep_problem(study, _named(source, Path(str(source.get("path", ""))).name.split(".")[0]), why)
        self._keep_compose(study)

    def _keep_forget_underlay(self) -> None:
        """The person chose an underlay or none: the kept one that is not shown goes."""
        study = self._keep
        if study is not None:
            study.held_underlay = study.underlay_wait = None

    def _keep_underlay_entry(self, study: _Study) -> Optional[Dict[str, Any]]:
        """``shown["underlay"]`` of the present state."""
        old = study.shown.get("underlay")
        park = self._park
        shared = park is not None and park.get("shared_underlay")
        if park is not None and not park["ready"] and not shared and "style" in park:
            state, style = park["underlay"], park["style"]
            alone, over = park["scan_alphas"]
        elif self._external_name is None or shared:
            state = {name: getattr(self, name) for name in _UNDERLAY_STATE}
            style = {name: getattr(self._ul_style, name) for name in _STYLE_STATE}
            alone, over = self._scan_alphas()
        else:
            return old
        choice = state.get("_ul_choice")
        if choice is None:
            return study.held_underlay
        source = state.get("_ul_note")
        old = old if isinstance(old, dict) else {}
        if source is None:
            if state.get("_ul_file") is not None:
                return study.held_underlay
            source = {"type": "scan", "scan": int(choice[0]), "reco": int(choice[1])}
        return {**old, "from": dict(source), "visible": bool(state.get("_ul_visible", True)),
                "style": _plain(style), "scan_alpha_before": alone, "scan_alpha": over}

    # ----- reading the sources -----

    def _keep_stage_clear(self) -> bool:
        """The scan is the image and its layers are listed."""
        return (self._external_name is None and self._derived_name is None and self._viewer_volume is not None
                and self._layers.base is not None and self._park is None and self._layer_turn_from is None)

    def _keep_sources_step(self) -> None:
        """Take in what was read and start the next reading (main thread; one source at a time)."""
        study = self._keep
        if study is None or study.busy:
            return
        study.busy = True
        try:
            while study is self._keep:
                park = self._park
                shared = park is not None and park.get("shared_underlay")
                if study.inbox:
                    record, result = study.inbox[0]
                    if record.get("underlay"):
                        parked = self._external_name is not None or (park is not None and not park["ready"])
                        if parked and not shared and study.underlay_wait is record["source"]:
                            break
                    elif not self._keep_stage_clear():
                        break
                    study.inbox.popleft()
                    study.loading = study.job = None
                    self._keep_arrive(study, record, result)
                elif study.loading is None and study.waiting and (
                        self._keep_stage_clear() or (shared and study.waiting[0].get("underlay"))):
                    record = study.loading = study.waiting.popleft()
                    self._keep_read(study, record)
                else:
                    break
        except Exception:
            logger.warning("Kept work: a layer is not put back", exc_info=True)
        finally:
            study.busy = False

    def _keep_read(self, study: _Study, record: Dict[str, Any]) -> None:
        source = record["source"]
        if source["type"] == "scan":
            try:
                if not self._keep_scan_there(source):
                    study.inbox.append((record, _MISSING))
                    return
                study.job = f"{_JOB}{uuid.uuid4().hex}"
                request = self._scan_load_request(study.job, source["scan"], source["reco"])
                space = record["layer"].space  # its transform belongs to this Space
                if space in SPACES and space != request.space:
                    st = self.state.viewer
                    subject = space == "subject_ras"
                    request = dataclasses.replace(
                        request, space=space, subject_type=st.subject_type if subject else None,
                        subject_pose=st.subject_pose if subject else None)
                self._worker.submit(request)
            except Exception as exc:
                logger.warning("Kept work: scan not asked for: %s: %s", type(exc).__name__, exc)
                study.inbox.append((record, _UNREAD))
            return
        folder = self.state.dataset.path
        folder = str(folder) if folder is not None and os.path.isdir(folder) else None

        def read() -> None:
            try:
                path, why = _file_of(source, folder)
                if path is None:
                    result: Any = why
                elif source["kind"] == "label":
                    data = load_label_nifti(path)[0]
                    result = (data, niftiinfo.read_info(path).affine, False, path)
                elif source["kind"] == "overlay":
                    result = (*load_label_nifti(path), False, path)
                else:
                    result = (*self._load_nifti_volume(path), False, path)
            except Exception as exc:
                logger.warning("Kept work: %s not read: %s: %s", source["path"], type(exc).__name__, exc)
                result = _UNREAD
            study.inbox.append((record, result))

        threading.Thread(target=read, name="brkraw-viewer-work-read", daemon=True).start()

    def _keep_scan_result(self, result: Any) -> None:
        """The worker's answer for the scan of a kept layer."""
        study = self._keep
        if study is None or study.job != result.job_id or study.loading is None:
            if result.shm_name is not None:  # of a study that is gone
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            return
        record, study.job = study.loading, None
        source = record["source"]
        try:
            data, affine, partial, shape = self._scan_layer_volume(result, source["scan"], source["reco"])
            read: Any = ((data, affine, partial, None) if list(shape) == source["shape"]
                         else "the scan has changed")
        except ValueError as exc:
            logger.warning("Kept work: scan not read: %s", exc)
            read = _UNREAD
        study.inbox.append((record, read))
        self._keep_sources_step()

    def _keep_arrive(self, study: _Study, record: Dict[str, Any], result: Any) -> None:
        underlay = bool(record.get("underlay"))
        if underlay and (study.underlay_wait is not record["source"] or self._ul_note is not record["source"]):
            return  # the person chose another one, or none
        if not isinstance(result, str):
            try:
                if underlay:
                    data, affine, _partial, path = result
                    self._ul_file = path
                    self._ul_note = {**record["source"], "path": os.path.abspath(path), "restored": True}
                    self._install_underlay(data, affine)
                    self._keep_underlay_done(study, record["source"], None)
                    self._emit_viewer_event("underlay_changed", scan_id=None, reco_id=None, path=str(path))
                    self._keep_compose(study)  # said again: "Underlay loaded." wrote over it
                else:
                    self._keep_join(study, record, *result)
                return
            except Exception as exc:
                logger.warning("Kept work: not put back: %s: %s", type(exc).__name__, exc)
                result = _UNREAD
        if underlay:
            self._reset_underlay(render=True)
            self._keep_underlay_done(study, record["source"], result)
            return
        record["failed"] = True
        study.counts[1] -= 1
        self._keep_problem(study, _named(record["source"], record["layer"].name), result)
        self._keep_compose(study)

    def _keep_join(self, study: _Study, record: Dict[str, Any], data: Any, affine: Any, partial: bool,
                   path: Optional[str]) -> None:
        """The layer of a record whose source was read joins the stack at its place."""
        data = np.asarray(data)
        probe: Layer = record["layer"]
        base = self._layers.base
        lid = record["id"]
        self._layers.reserved.discard(lid)
        while lid in self._layers.ids() or lid in self._layers.reserved:
            lid += "+"
        frames = int(data.shape[3]) if data.ndim >= 4 else 1
        own = affine
        if record["carried"] and path is not None:  # moved into another Space: the file's affine is not it
            affine = probe.affine
        on_scan, transform = record["on_scan"], probe.transform
        laid = None
        if record["nifti"] and path is not None and probe.space == base.space and (on_scan or not record["carried"]):
            laid = self._lay_on_scan(data.shape, own, self._orientation())
        if laid is not None and not on_scan:  # kept by an earlier version: it stays; on the scan it follows
            on_scan = np.allclose(laid[0], own, rtol=0.0, atol=1e-3)
        elif laid is not None and not np.allclose(laid[0], affine, rtol=0.0, atol=1e-6):
            link = laid[0] @ np.linalg.inv(affine)  # e.g. the flips of that time: they are not kept
            affine = laid[0]
            transform = None if transform is None else link @ transform @ np.linalg.inv(link)
        overlay = path is not None and record["source"].get("kind") == "overlay"
        if overlay and record.get("again") and probe.space == base.space:  # turned before it was there
            placed = self._lay_on_scan(data.shape, own, self._orientation())
            if placed is not None:
                link = placed[0] @ np.linalg.inv(affine)
                affine = placed[0]
                transform = None if transform is None else link @ transform @ np.linalg.inv(link)
        layer = dataclasses.replace(
            probe, id=lid, shape=data.shape, affine=np.array(affine, dtype=float), transform=transform,
            dtype=str(data.dtype),
            frames=frames, fixed_frame=min(probe.fixed_frame, frames - 1), nbytes=int(data.nbytes),
            threshold=None if record["target"] is not None else probe.threshold)
        for name, value in (("_layer_data", data), ("_layer_keys", record["key"]), ("_layer_kept", record["kept"]),
                            ("_layer_label_names", record["names"]), ("_layer_custom_colors", record["colors"]),
                            ("_layer_extra_indices", record["added"]), ("_layer_active_index", record["active"]),
                            ("_layer_lut_source", record["lut"]), ("_layer_3d", record["three_d"])):
            if name == "_layer_data" or value:
                self.__dict__.setdefault(name, {})[lid] = value
        note = record["source"]
        if path is not None:
            note = {**note, "path": os.path.abspath(path)}
        self.__dict__.setdefault("_layer_source", {})[lid] = note
        if partial:
            self.__dict__.setdefault("_layer_partial", set()).add(lid)
        if record["carried"] or on_scan:
            self._layer_carried.add(lid)
        if on_scan:
            self._on_scan_ids().add(lid)
        if on_scan or overlay:
            self._keep_file_grid(lid, data.shape, own, accepted=overlay)
        if record["nifti"]:
            self.__dict__.setdefault("_nifti_layer_ids", set()).add(lid)
        if layer.space != base.space:
            link = self._space_link(layer.space, base.space)
            if link is None:  # as a parked layer of another Space: kept hidden
                self._layer_held[lid] = (layer.space, bool(layer.visible))
                layer.space, layer.visible = base.space, False
            else:
                self._carry_layer(layer, link, base.space)
        place = study.placed[record["key"]]
        keys = self.__dict__.get("_layer_keys", {})
        index = len(self._layers)
        for i, other in enumerate(list(self._layers)[1:], 1):
            there = study.placed.get(keys.get(other.id))
            if there is None or there > place:
                index = i
                break
        if record["target"] is not None:
            study.thresholds[record["key"]] = (record["target"], probe.threshold)
        study.pending.pop(record["key"], None)
        self._layers.add(layer, index, check_source=False)
        if record["selected"] and self._selected_layer_id is None:
            self._selected_layer_id = lid
        self._keep_apply_thresholds(study)
        self._refresh_space_lock()
        self._render_viewer_views()

    def _keep_apply_thresholds(self, study: _Study) -> None:
        """A threshold that names another layer is set once both are there."""
        keys = self.__dict__.get("_layer_keys", {})
        ids = {keys.get(lay.id): lay.id for lay in list(self._layers)[1:]}
        for key, (target, value) in list(study.thresholds.items()):
            lid, source = ids.get(key), ids.get(target)
            if lid is None or source is None:
                continue
            del study.thresholds[key]
            layer = self._layers.get(lid)
            if layer.threshold is None and layer.threshold_layer is None:  # else the person has set one
                try:
                    self._layers.update(lid, threshold_layer=source, threshold=value)
                except ValueError as exc:
                    logger.warning("Kept work: threshold of %s not set: %s", layer.name, exc)

    # ----- collecting and saving -----

    def _keep_candidates(self) -> list:
        """``[(layer, per-layer dicts, per-layer sets, single ids)]`` of the study's layers above the base:
        those that wait in ``_park``, then those of the stack (not while a file is shown: they are its own)."""
        out: list = []
        park = self._park
        if park is not None:
            state = park["state"]
            out += [(lay, state["dicts"], state["sets"], state["ids"]) for lay in park["layers"]]
        if self._external_name is None:
            own = self.__dict__
            out += [(lay, own, own, own) for lay in list(self._layers)[1:]]
        # Omit temporary overlays before assigning keys, copying voxels or recording left-out names.
        return [item for item in out if not isinstance(item[0], TemporaryLayer)]

    def _keep_collect_layers(self, study: _Study, leaving: bool) -> Tuple[list, Dict[str, np.ndarray]]:
        """The entries of the kept layers and the voxel copies of the label layers among them."""
        listed: list = []  # (entry, place in the kept order or None)
        arrays: Dict[str, np.ndarray] = {}
        copies, study.copies, study.solid, study.stale = study.copies, {}, False, False
        study.space, study.sourced, study.left_out_now = None, bool(study.pending), []
        unlisted = self._park.get("report", set()) if self._park is not None else set()
        candidates = self._keep_candidates()

        def key_of(dicts: dict, lid: str) -> str:
            key = (dicts.get("_layer_keys") or {}).get(lid)
            if key is None:
                key = dicts.setdefault("_layer_keys", {})[lid] = uuid.uuid4().hex
            return key

        by_source = {layer.id: dicts for layer, dicts, _sets, _ids in candidates
                     if (dicts.get("_layer_source") or {}).get(layer.id) is not None}
        for layer, dicts, sets, ids in candidates:
            lid = layer.id

            def of(name: str, default: Any = None) -> Any:
                return (dicts.get(name) or {}).get(lid, default)

            def has(name: str) -> bool:
                return lid in (sets.get(name) or ())

            data = of("_layer_data")
            source = of("_layer_source")
            voxels = layer.kind == "label" and data is not None and (layer.editable or has("_layer_dirty"))
            if not voxels and source is None:
                if data is not None:  # an image, or a read-only label without unsaved edits
                    study.left_out_now.append(layer.name)
                continue
            key = key_of(dicts, lid)
            stale = False
            if voxels:
                if source is not None and has("_layer_dirty") and not layer.editable:
                    dicts["_layer_source"].pop(lid)  # edited: it is not what the file holds
                editor = of("_layer_editors")
                token = (of("_layer_voxels", 0), id(data), 0 if editor is None else editor.last_step())
                if has("_paint_auto") or not study.has_work:
                    seen = study.empty.get(key)
                    if seen is None or seen[0] != token:
                        seen = study.empty[key] = (token, not data.any())
                    if seen[1] and has("_paint_auto"):
                        continue
                    study.solid = study.solid or not seen[1]
                last, now = copies.get(key), time.monotonic()
                if last is None or (last[0] != token and (leaving or now - last[1] >= _COPY_INTERVAL)):
                    last = (token, now, data.copy(order="K"))
                else:
                    stale = last[0] != token
                    study.stale = study.stale or stale
                study.copies[key] = last
                arrays[f"layer/{key}"] = last[2]

            own_space, visible = of("_layer_held") or (layer.space, layer.visible)
            transform = layer.transform
            if self._reg is not None and self._reg["layer"] == lid:  # not applied yet
                transform = _or_none(self._reg["before"])
            if not of("_layer_held") and lid not in unlisted:
                study.space = str(layer.space)
            affine, carried = layer.affine, has("_layer_carried")
            if self._layer_turn_from is not None:  # the new volume is not there: written as it will lie
                moved = self._turned(dataclasses.replace(layer, transform=transform), str(own_space),
                                     self._layer_turn_from, source, has("_nifti_layer_ids"),
                                     on_scan=has("_layer_on_scan"), own=of("_layer_grid"))
                if moved is not None:
                    affine, transform, carried = moved[0], moved[1], carried or moved[2]
            entry = dict(of("_layer_kept") or {})
            entry.pop("from", None)
            entry.pop("on_scan", None)
            entry.pop("grid", None)
            if has("_layer_on_scan"):
                entry["on_scan"] = True
            entry.update(
                key=key, id=lid, name=layer.name, space=str(own_space), affine=_plain(affine),
                frames=layer.frames, frame_policy=layer.frame_policy, fixed_frame=layer.fixed_frame,
                visible=bool(visible), alpha=float(layer.alpha), cmap=layer.cmap, fill=bool(layer.fill),
                borders=bool(layer.borders), border_color=layer.border_color,
                transparency=_plain(layer.transparency),
                transform=None if transform is None else _plain(transform), editable=bool(layer.editable),
                selected=ids.get("_selected_layer_id") == lid,
                active=_plain(of("_layer_active_index")), names=_plain(of("_layer_label_names", {})),
                colors=_plain(of("_layer_custom_colors", {})),
                added=sorted(int(v) for v in of("_layer_extra_indices", ())),
                carried=carried, nifti=has("_nifti_layer_ids"), lut=of("_layer_lut_source"),
                three_d=_plain(of("_layer_3d")),
            )
            if voxels:
                entry.update(shape=_plain(data.shape), dtype=str(data.dtype),
                             unsaved=has("_layer_dirty") or stale, painted_last=ids.get("_paint_last") == lid)
                entry.pop("drawn_on", None)
                if not has("_label_image_unknown"):
                    entry["drawn_on"] = of("_label_images")
                grid = of("_layer_grid")
                if grid is not None:  # its source is not kept: a selection asks its place from this
                    entry["grid"] = {"shape": list(grid[0]), "affine": _plain(grid[1]), "accepted": grid[2]}
            else:
                study.sourced = True
                threshold, target = layer.threshold, layer.threshold_layer
                if target is not None:
                    if target in by_source:
                        target = key_of(by_source[target], target)
                    else:  # its values are not kept: neither is the threshold
                        threshold = target = None
                wait = study.thresholds.get(key)
                if wait is not None:
                    if layer.threshold is None and layer.threshold_layer is None:
                        there = wait[0] in study.pending or any(
                            (d.get("_layer_keys") or {}).get(i) == wait[0] for i, d in by_source.items())
                        if there:
                            target, threshold = wait
                    else:
                        del study.thresholds[key]
                entry.update(
                    {"from": _plain(source)}, kind=layer.kind, window=_plain(layer.window),
                    interpolation=layer.interpolation, negative=bool(layer.negative), neg_cmap=layer.neg_cmap,
                    neg_window=_plain(layer.neg_window), threshold=threshold, below=layer.below,
                    threshold_layer=target, outline=bool(layer.outline))
            listed.append((entry, study.placed.get(key)))
        held = [(study.placed[key], record["kept"]) for key, record in study.pending.items()]
        return _merged(listed, held), arrays

    def _keep_collect(self, study: _Study, *, leaving: bool = False
                      ) -> Tuple[Dict[str, Any], Dict[str, np.ndarray]]:
        """The document and the arrays of the present state; an unchanged mask or layer keeps its copy."""
        behind = self._scan_behind
        if behind is not None:
            scan, reco = behind["scan"], behind["reco"]
        else:
            scan, reco = self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id
        if scan is not None and reco is not None:
            study.shown = {**study.shown, "scan": int(scan), "reco": int(reco)}
        rois = [(r, r["id"] == self._active_roi_id) for r in self._rois.values()]
        rois += [(r, r.get("was_active", False)) for r in self._roi_waiting.values()]
        entries: list = []
        masks: Dict[str, np.ndarray] = {}
        for roi, active in sorted(rois, key=lambda item: item[0].get("seq", 0)):
            roi = self._nifti_roi_in_file(roi)  # a correction applied to the view only is not kept
            mask = roi["mask"]
            if mask is None or roi.get("grid") is None:
                continue
            name = f"roi/{roi['id']}"
            last = study.masks.get(name)
            if last is None or last.shape != mask.shape or not np.array_equal(last, mask):
                last = np.array(mask, dtype=bool, copy=True)
            masks[name] = last
            entries.append(_entry_of(roi, active))
        layers, voxels = self._keep_collect_layers(study, leaving)
        masks.update(voxels)
        underlay = self._keep_underlay_entry(study)
        shown = dict(study.shown)
        if underlay is None:
            shown.pop("underlay", None)
        else:
            shown["underlay"] = underlay
        of_file = underlay is not None and (underlay.get("from") or {}).get("type") == "file"
        hand = self._pose_hand or (self._keep_subject if self._keep_by_hand else None)
        if layers or of_file:  # the affines of the layers belong to a Space
            st = self.state.viewer
            # the Space the listed layers are in; while a change of Space loads, that is still the old one
            space = study.space or str(behind["space"] if behind is not None else st.space)
            shown["space"] = space
            if space == "subject_ras":
                kind, pose = self._keep_subject or (st.subject_type, st.subject_pose)
                shown.update(subject_type=kind, subject_pose=pose)
            else:
                shown.pop("subject_type", None)
                shown.pop("subject_pose", None)
        elif not study.held_layers:
            for name in ("space", "subject_type", "subject_pose"):
                shown.pop(name, None)
            if hand:
                shown["space"] = str(self.state.viewer.space)
        if hand:
            shown.update(subject_type=hand[0], subject_pose=hand[1], by_hand=True)
        elif shown.pop("by_hand", None) and "subject_pose" in shown:
            shown.update(subject_type=self.state.viewer.subject_type, subject_pose=self.state.viewer.subject_pose)
        study.shown = shown
        document = {**study.extra, "rois": entries + study.held, "shown": shown}
        if layers or study.held_layers:
            document["layers"] = layers + study.held_layers
        if study.left_out_now:
            document["left_out"] = list(study.left_out_now)
        return document, masks

    def _keep_save(self, study: _Study, *, leaving: bool = False, whole: bool = False) -> None:
        study.changed = False
        study.collected = time.monotonic()
        if not study.keeping:
            return
        if leaving and self._paint_stroke is not None:  # a stroke still open: its voxels are taken too
            self._keep_voxels_changed(self._paint_stroke["layer"])
            study.changed = False
        document, masks = self._keep_collect(study, leaving=leaving)
        if not (study.has_work or document["rois"] or study.solid or study.sourced or study.left_out_now
                or "zero" in document["shown"] or "by_hand" in document["shown"]
                or (whole and (document["shown"].get("underlay") or document.get("layers")))):
            return
        if not study.locked:  # the first ROI or layer of a study without a folder
            state = study.store.lock()
            if state == work_store.IN_USE:
                study.keeping, study.why = False, _ELSEWHERE
                self._keep_show(f"{_ELSEWHERE}: changes here are not kept")
                return
            study.locked = state in (work_store.LOCKED, work_store.UNSUPPORTED)
            if study.locked and not study.has_work:
                # another window may have made work since this study was opened: it is taken in, not lost
                if self._keep_take(study, study.store.load()):
                    if not leaving:
                        self._render_viewer_views()
                if not study.keeping:
                    return
                document, masks = self._keep_collect(study, leaving=leaving)
                study.text = None
        if study.stale:
            study.changed = True  # a copy of voxels waits for its time: collected again later
        text = json.dumps(document, sort_keys=True)
        same = (text == study.text and masks.keys() == study.masks.keys()
                and all(masks[name] is study.masks[name] for name in masks))
        if same and (study.saver is None or study.saver.state().ok):
            return
        if study.saver is None:
            study.saver = work_store.Saver(study.store, on_change=self._keep_saver_changed)
        study.saver.submit(document, {**study.arrays, **masks})
        study.text, study.masks, study.has_work = text, masks, True

    def _keep_saver_changed(self, state: work_store.SaveState) -> None:
        """In the thread of the saver: nothing of Tk here; the line waits for the main thread."""
        self._keep_line("Work is saved again" if state.ok else f"Work not saved: {state.error}")

    def _keep_line(self, line: str) -> None:
        if self._keep_lines is not None:
            self._keep_lines.append(line)

    def _keep_poll(self) -> None:
        """From the worker poll, on the main thread."""
        if not self._keep_on:
            return
        self._keep_sources_step()
        try:
            study, saved = self._keep, False
            # never in a stroke, nor while Reorient... is open: what is due stays due
            if (study is not None and self._paint_stroke is None and self._nifti_start is None
                    and ((study.changed and time.monotonic() - study.collected >= _INTERVAL)
                         or (self._keep_failing(study) is not None
                             and time.monotonic() - study.collected >= _RETRY))):
                self._keep_save(study)
                saved = True
            if study is not None and study is self._keep:
                self._keep_refresh_fresh(study, saved)
        except Exception:
            logger.warning("Kept work: not saved", exc_info=True)
        self._keep_say()
        self._keep_watch()

    def _keep_due_now(self) -> bool:
        """Write what is due and wait for it. False: a save is still at work after ``_CLOSE_TIMEOUT``. True: none
        is; a save that failed is told and tried again as any other."""
        study = self._keep
        if study is None:
            return True
        try:
            if study.changed:
                self._keep_save(study, leaving=True)  # with voxels whose copy would wait for its time
            if study.saver is not None:
                study.saver.flush(_CLOSE_TIMEOUT)
        except Exception:
            study.changed = True
            logger.warning("Kept work: not saved", exc_info=True)
        return study.saver is None or not study.saver.busy()

    def _keep_failing(self, study: Optional[_Study]) -> Optional[work_store.SaveState]:
        """The state of the saver while the last save of ``study`` failed, else None."""
        if study is None or study.saver is None or not study.keeping:
            return None
        state = study.saver.state()
        return None if state.ok else state

    def _keep_watch(self) -> None:
        """Keep the note true about saving: a new failure is said once, and so is the end of it."""
        study = self._keep
        if study is None or not study.keeping:
            return
        state = self._keep_failing(study)
        if state is not None:
            # another kind of failure is said again; the same one is not, so a closed note stays closed
            failure = (state.code, str(state.error).split(":")[0])
            if failure != study.failing:
                study.failing = failure
                why = _why_not_saved(state).rstrip(".")
                self._keep_show(f"Your work is not being saved: {why}. Trying again.")
        elif study.failing is not None:
            study.failing = None
            study.saved_until = time.monotonic() + _SAVED_SHOWN
            self._keep_show(_SAVED)
        elif study.said == _SAVED and time.monotonic() >= study.saved_until:
            self._keep_show("")

    def _keep_say(self) -> None:
        """Say what waits, once the image of an opened study is drawn or none is on the way."""
        if not self._keep_on or self._keep_opening:
            return
        try:
            on_the_way = bool(self.__dict__.get("_asked_jobs") or self._full_job_id)
            if self._viewer_volume is None and self._keep_note and on_the_way:
                return
            note, self._keep_note = self._keep_note, ""
            if note and self._keep_failing(self._keep) is None:  # it does not cover a failed save
                self._keep_show(note)
            lines = []
            while self._keep_lines:
                lines.append(self._keep_lines.popleft())
            # the bar says these; only a view without it gets them in the status bar
            if callable(getattr(self._view, "set_work_note", None)):
                lines = []
            # said after the messages of a picture that is on the way, so that they do not cover it
            if self._keep_lost and not on_the_way:
                lines.append(self._keep_lost)
                self._keep_lost = ""
            if lines and self._view is not None:
                self._view.set_status(" | ".join(lines))
        except Exception:
            logger.warning("Kept work: the status line failed", exc_info=True)

    # ----- the study goes -----

    def _keep_leave(self, *, closing: bool = False) -> None:
        """The study is about to go: its state is written and its lock freed. Nothing is dropped here.
        ``closing``: the window closes, so a failed save goes to the log only."""
        self._keep_put_away()
        study = self._keep
        if study is None:
            return
        self._nifti_reorient_stop()  # a preview is never saved
        failed: Optional[work_store.SaveState] = None
        try:
            self._keep_save(study, leaving=True)
        except Exception as exc:
            logger.warning("Kept work: not saved", exc_info=True)
            failed = _failure_of(exc)
        self._keep, self._keep_note, self._roi_reserved, self._keep_subject = None, "", frozenset(), None
        self._layers.reserved.difference_update(record["id"] for record in study.pending.values())
        try:
            self._keep_release(study, failed, closing)
        except Exception:
            logger.warning("Kept work: not closed", exc_info=True)

    def _keep_release(self, study: _Study, failed: Optional[work_store.SaveState], closing: bool) -> None:
        """End the saving of a study that goes and free its lock. ``failed``: why its last state did not
        reach the saver."""
        saver, store = study.saver, study.store
        began = time.monotonic()
        if saver is not None and not saver.close(_CLOSE_TIMEOUT):
            if time.monotonic() - began >= _CLOSE_TIMEOUT:  # still writing: the lock is freed after it
                logger.warning("Kept work %s: the last save takes longer than %g s", store.folder, _CLOSE_TIMEOUT)

                def finish() -> None:
                    written = saver.close()
                    store.unlock()
                    if not written and failed is None:  # nothing of Tk here: the line waits for the main thread
                        self._keep_lose(store, saver.state(), closing)

                threading.Thread(target=finish, name="brkraw-viewer-work-close", daemon=True).start()
                if failed is not None:
                    self._keep_lose(store, failed, closing)
                return
            failed = saver.state()
        store.unlock()
        if failed is not None:
            self._keep_lose(store, failed, closing)

    def _keep_lose(self, store: work_store.WorkStore, state: work_store.SaveState, closing: bool) -> None:
        """The last save of a study that goes failed: nothing tries it again."""
        logger.warning("Kept work %s: the last changes are not saved: %s", store.folder, state.error)
        if not closing:
            why = _why_not_saved(state).rstrip(".")
            self._keep_lost = f"The last changes of the study that was closed are not saved: {why}."

    # ----- keep for next time -----

    def _keep_offered(self, listed: list, parked: list) -> bool:
        """True when "Keep for next time" is true for every layer named: ``listed`` (ids of the stack) and
        ``parked`` (ids of the layers that wait behind a shown file)."""
        study = self._keep
        if study is None or not study.keeping or (listed and self._external_name is not None):
            return False
        if study.saver is not None and not study.saver.state().ok:
            return False
        groups = [(self.__dict__, self.__dict__, listed)]  # (per-layer dicts, per-layer sets, ids)
        if parked:
            groups.append((self._park["state"]["dicts"], self._park["state"]["sets"], parked))
        for dicts, sets, ids in groups:
            for lid in set(ids) & set(sets.get("_paint_auto") or ()):
                data = (dicts.get("_layer_data") or {}).get(lid)
                if data is None or not data.any():
                    return False  # the paint tool's empty layer is not kept
        if study.locked or not study.store.folder.exists():
            return True
        try:  # a folder that this window does not hold yet: look, and free it again
            state = study.store.lock()
            if state not in (work_store.LOCKED, work_store.UNSUPPORTED):
                return False
            loaded = study.store.load()
            study.store.unlock()
            return loaded is None or not (loaded.newer or loaded.error)
        except OSError:
            logger.debug("Kept work: the folder was not looked at", exc_info=True)
            return False

    def _keep_for_next_time(self) -> bool:
        """The present state is on the disk when this returns True; else the status bar says why not."""
        study = self._keep
        if study is None:
            return False
        try:
            self._keep_save_whole(study)
        except Exception as exc:
            logger.warning("Kept work %s: not kept for next time: %s", study.store.folder, exc)
            study.changed = True  # tried again
            why = " ".join(f"{type(exc).__name__}: {exc}".split())
            self._say(f"Not kept for next time, the study stays open: {why}")
            return False
        return True

    # ----- the zero point -----

    def _keep_zero_record(self) -> Optional[Dict[str, Any]]:
        """The kept zero point of the open study, or None (none, or a value that cannot be read)."""
        study = self._keep
        if study is None or "zero" not in study.shown:
            return None
        try:
            return _zero_of(study.shown["zero"])
        except Exception:
            return None

    def _keep_zero_set(self, point: Dict[str, Any], auto: bool) -> None:
        """A zero point was set. ``auto``: by "From zero", not by the person; it never takes a kept one's place."""
        study = self._keep
        if study is None or point["dataset"] != ("study", str(self.state.dataset.path)):
            return  # of a shown file: the study's point stays the kept one
        if auto and self._keep_zero_record() is not None:
            point["stand_in"] = True  # the kept one cannot be shown here; it comes back where it can
            return
        if point["scanner"] is not None:
            record: Dict[str, Any] = {"scanner": _plain(point["scanner"])}
        else:
            scan, reco, pack = point["scan"]
            if scan is None or reco is None:
                return
            record = {"world": _plain(point["world"]), "space": list(point["space"]), "scan": int(scan),
                      "reco": int(reco), "pack": int(pack or 0), "flips": list(point["flips"])}
        study.shown = {**study.shown, "zero": record}
        study.changed = True

    def _keep_zero_cleared(self) -> None:
        """The person cleared the zero point."""
        study = self._keep
        if study is None or self._external_name is not None or self._nifti_current is not None:
            return
        if study.shown.pop("zero", None) is not None:
            study.changed = True

    # ----- the note, start fresh and earlier work -----

    def _keep_show(self, text: str) -> None:
        """The note about the kept work with its buttons; "" takes it away."""
        setter = getattr(self._view, "set_work_note", None)
        if not callable(setter):
            return
        study = self._keep
        fresh, earlier = None, False
        try:
            if text and study is not None:
                earlier = study.earlier > 0
                if study.restored:
                    study.present = self._keep_present_work(study)
                    fresh = self._keep_fresh_state(study)
            if study is not None:
                study.fresh, study.said = fresh, text
            setter(text, fresh=fresh, earlier=earlier)
        except Exception:
            logger.warning("Kept work: the note failed", exc_info=True)

    def _keep_fresh_state(self, study: _Study) -> str:
        """Why the button Start fresh is disabled; "" when it is not."""
        return self._keep_blocked(study) or ("" if study.present else "Nothing to set aside")

    def _keep_refresh_fresh(self, study: _Study, collected: bool) -> None:
        """Keep the button of the note true after it was said (``collected``: the work has just been
        collected). The note itself is not said again, so a closed one stays closed."""
        setter = getattr(self._view, "set_work_fresh", None)
        if study.fresh is None or not callable(setter):
            return
        if collected:
            study.present = self._keep_present_work(study)
        fresh = self._keep_fresh_state(study)
        if fresh != study.fresh:
            study.fresh = fresh
            setter(fresh)

    def _keep_put_away(self) -> None:
        """The note and the window of the study that goes."""
        if not self._keep_on:
            return
        self._keep_show("")
        close = getattr(self._view, "close_kept_work", None)
        if callable(close):
            try:
                close()
            except Exception:
                logger.debug("Kept work: the window was not closed", exc_info=True)

    def _keep_blocked(self, study: _Study) -> str:
        """Why nothing can be set aside or chosen now; "" when it can."""
        if not study.keeping:
            return study.why or "The kept work could not be put back"
        if (self._external_name is not None or self._scan_behind is not None
                or self._derived_name is not None):
            return "A file or an image of an extension is shown: go back to the scan first"
        saver = study.saver
        if saver is not None and not saver.state().ok:
            return f"The last save failed: {saver.state().error}"
        return ""

    def _keep_present_work(self, study: _Study) -> bool:
        """True when the present state has something to set aside (nothing is copied or saved). A type and
        pose chosen by hand are no work."""
        if (self._rois or self._roi_waiting or study.held or study.held_layers or study.pending or study.extra
                or study.held_underlay is not None or self._ul_choice is not None or "zero" in study.shown):
            return True
        for layer, dicts, sets, _ids in self._keep_candidates():
            lid = layer.id
            if (dicts.get("_layer_source") or {}).get(lid) is not None:
                return True
            data = (dicts.get("_layer_data") or {}).get(lid)
            dirty = lid in (sets.get("_layer_dirty") or ())
            if layer.kind != "label" or data is None or not (layer.editable or dirty):
                continue
            if data.any() or (study.has_work and lid not in (sets.get("_paint_auto") or ())):
                return True
        return False

    def kept_work_enabled(self) -> bool:
        """A study is open and work of it is kept (the Load menu's "Work of this study...")."""
        study = self._keep
        if study is None or not self.state.dataset.is_open:
            return False
        try:
            return bool((study.store.folder / work_store.DOCUMENT).exists() or study.store.shelved_names()
                        or self._keep_present_work(study) or self._pose_hand is not None)
        except OSError:
            return False

    def on_open_kept_work(self) -> None:
        """The window with the states set aside; they are read now."""
        study, opener = self._keep, getattr(self._view, "open_kept_work", None)
        if study is None or not callable(opener):
            return
        opener(folder=str(study.store.folder), states=study.store.shelved(), blocked=self._keep_blocked(study),
               can_start_fresh=self._keep_present_work(study), on_go_back=self.on_go_back,
               on_start_fresh=self.on_start_fresh)

    def _keep_save_whole(self, study: _Study) -> None:
        """The present state is on the disk when this returns; raises when it is not."""
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        self._nifti_reorient_stop()  # a preview is never saved
        self._keep_save(study, leaving=True, whole=True)
        if not study.keeping:
            raise work_store.WorkRefused(study.why)
        saver = study.saver
        if saver is not None and not (saver.flush(_CLOSE_TIMEOUT) and saver.state().ok):
            raise OSError(saver.state().error or "the save takes too long")

    def _keep_stop_saver(self, study: _Study) -> None:
        """No save is on its way: the files can be renamed."""
        if study.saver is not None:
            if not study.saver.close(_CLOSE_TIMEOUT):
                raise OSError("the last save takes too long")
            study.saver = None

    def on_start_fresh(self) -> bool:
        """Set the present state aside and show the study as if opened for the first time; a type and pose
        chosen by hand stay."""
        study = self._keep
        if study is None:
            return False
        why = self._keep_blocked(study) or ("" if self._keep_present_work(study) else "Nothing to set aside")
        shown = (self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id)
        if not why:
            try:
                self._keep_save_whole(study)
                self._keep_stop_saver(study)
                study.store.shelve()
            except Exception as exc:
                logger.warning("Kept work %s: not set aside: %s", study.store.folder, exc)
                why = " ".join(f"{type(exc).__name__}: {exc}".split())
        if why:
            study.changed = True  # a failed save is tried again
            self._keep_show(f"Start fresh did not happen: {why}")
            return False
        left, hand, note = list(study.left_out_now), self._pose_hand, _FRESH
        if hand and hand[0] and hand[1]:
            note += f"; the pose {hand[0]}, {hand[1].replace('_', ' ')} stays"
        if left:
            note += f"; not kept: {', '.join(left[:_NAMED])}"
        self._keep_begin_again(study, shown, note, hand=hand)
        again = self._keep
        if hand and again is not None:  # written at once: after a crash the pose is there too
            try:
                self._keep_save(again)
            except Exception:
                again.changed = True
                logger.warning("Kept work %s: the pose is not saved yet", again.store.folder, exc_info=True)
        return True

    def on_go_back(self, name: str) -> bool:
        """Make a set-aside state the current one; the present state is set aside when it has work."""
        study = self._keep
        if study is None:
            return False
        why = self._keep_blocked(study)
        if not why:
            chosen = next((s for s in study.store.shelved() if s.name == name), None)
            why = "it is not there" if chosen is None else chosen.reason
        aside: Optional[str] = None
        if not why:
            try:
                present = self._keep_present_work(study)
                # a pose alone is set aside only when the chosen state does not bring it
                if not present and self._pose_hand is not None:
                    present = not self._keep_brings_pose(study, name, self._pose_hand)
                if present or study.has_work:
                    self._keep_save_whole(study)
                self._keep_stop_saver(study)
                if present:
                    aside = study.store.shelve()
                study.store.unshelve(name)
            except Exception as exc:
                logger.warning("Kept work %s: not gone back: %s", study.store.folder, exc)
                why = " ".join(f"{type(exc).__name__}: {exc}".split())
                if aside is not None:
                    try:
                        study.store.unshelve(aside)
                    except Exception as again:  # both stay in the list
                        logger.warning("Kept work %s: %s stays set aside: %s", study.store.folder, aside, again)
                        study.earlier += 1
                        study.text = None
        if why:
            study.changed = True
            self._keep_show(f"Not gone back: {why}")
            return False
        self._keep_begin_again(study, None, "")
        return True

    def _keep_brings_pose(self, study: _Study, name: str, hand: tuple) -> bool:
        """True when the set-aside state ``name`` brings the type and pose ``hand`` as chosen by hand."""
        try:
            shown = json.loads((study.store.folder / name).read_bytes())["shown"]
            pose = (shown.get("subject_type"), shown.get("subject_pose"))
            if pose != tuple(hand) or not all(isinstance(v, str) and v for v in pose):
                return False
            # work of an earlier version has no mark: values that differ from the recorded ones were chosen
            return (shown.get("by_hand") is True
                    or pose != self._recorded_subject(shown.get("scan"), shown.get("reco")))
        except Exception:
            logger.debug("Kept work: the pose of %s was not read", name, exc_info=True)
            return False

    def _keep_begin_again(self, study: _Study, shown: Optional[tuple], note: str,
                          hand: Optional[tuple] = None) -> None:
        """Clear the study's work from the screen and open the kept work again; the study stays open and
        locked. ``shown``: the scan and reco to show (None: those of the work, as at an opening). ``hand``:
        the type and pose chosen by hand that stay (None: the work that is opened brings its own)."""
        path = self.state.dataset.path
        self._keep_put_away()
        self._layers.reserved.difference_update(record["id"] for record in study.pending.values())
        self._keep, self._keep_note, self._roi_reserved, self._keep_subject = None, "", frozenset(), None
        self._keep_clear_screen()
        self._set_pose_hand(hand)  # set before the first picture is asked for
        self._subject_fresh = True  # the layers come back in the pose of the work, not from the one in use
        self._keep_opening = True
        try:
            self._keep_open(path, store=study.store)
            entries = self.dataset.scan_entries()
            if entries:
                if shown is None or shown[0] is None:
                    scan = self._keep_first_scan(entries)
                else:
                    scan, self._reco_back = shown[0], shown if shown[1] is not None else None
                self.action_select_scan(scan)
        except Exception as exc:
            logger.warning("The scan could not be shown: %s", exc)
        finally:
            self._keep_opening = False
            if note:
                self._keep_note = note
            self._keep_say()

    def _keep_clear_screen(self) -> None:
        """No ROI, no layer above the base, no underlay (nothing is asked: the work is on the disk)."""
        self._stop_playback()
        self._end_derived(restore=False)
        self._reset_underlay()
        self._clear_timecourse()
        self._clear_viewer_volume(status="No image loaded.")
        self._discard_waiting()
        self._drop_study_layers()
        self._center, self._center_note = None, None
        self._roi_seq = 0
