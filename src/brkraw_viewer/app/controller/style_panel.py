"""Controller side of the Layer box (spec F): style info, histogram, presets and colour table import.

``StylePanelMixin`` is a base of ``ViewerController``. A row of the Layers list (the base scan, the
underlay row, an image or label layer) is addressed by its row id; every change goes through
``set_display_style`` (the one style path). With an underlay shown, the shown scan is drawn over it with the
underlay style (cmap, opacity, sampling), so the base row's cmap/alpha/interpolation edit that style and its
window stays the base window; the underlay row edits the same style and the underlay's own window.
"""
from __future__ import annotations

import logging
import weakref
from pathlib import Path
from typing import Any, Optional

import numpy as np

from brkraw_viewer.core.colormaps import ALL_CMAPS, LABELS_CMAP
from brkraw_viewer.core.histogram import ScanHistogram, log_histogram
from brkraw_viewer.core.layers import DisplayStyle
from brkraw_viewer.core.lutfiles import read_lut_file
from brkraw_viewer.core.window import WINDOW_PRESETS, data_range, preset_window

from .underlay import UNDERLAY_ROW_ID

logger = logging.getLogger(__name__)

LABEL_SOURCE_TABLE = "Label table (Segment tool)"
#: Where a row's Range span and histogram come from: the shown 3D volume, or every volume of the scan.
RANGE_SCOPES = ("volume", "scan")
SCOPE_NEEDS_FULL = "needs Full load"
SCOPE_FIRST_VOLUME = "only the first volume is loaded"


class StylePanelMixin:
    # instance dicts made on first use (instances may be built without __init__):
    # ``_layer_lut_source`` = file name of an imported colour table per label layer (absent: the Segment
    # tool's own table), ``_style_hist_cache`` = histogram per row, ``_style_scope`` = chosen range scope per row,
    # ``_scan_hist_cache`` / ``_scan_hist_jobs`` = scan histogram per row (done / running), ``_layer_partial`` =
    # image layers that hold the first volume of a multi-frame scan only

    def _style_target(self, row_id: str) -> str:
        """``"base"``, ``"underlay"`` or the layer id of a row; ValueError for an unknown row."""
        if row_id == UNDERLAY_ROW_ID:
            if not self._underlay_usable():
                raise ValueError(f"row_id: got {row_id!r}, expected a row of the Layers list (no underlay is shown)")
            return "underlay"
        if self._layers.index(row_id) == 0:
            return "base"
        return row_id

    def _style_state(self, row_id: str) -> dict:
        """Style fields, the 3D data the range refers to, and the window in use for a row."""
        target = self._style_target(row_id)
        ul_on = self._underlay_usable()
        if target == "underlay":
            ul = self._underlay
            vol3 = np.asarray(ul["data"])
            used = self._ul_window or ul["window"]
            return {"target": target, "kind": "image", "cmap": self._ul_cmap, "alpha": float(self._ul_alpha),
                    "interpolation": self._ul_style.interpolation, "window": self._ul_window,
                    "used": tuple(used) if used is not None else None, "data": vol3}
        if target == "base":
            st = self.state.viewer.style
            if ul_on:
                cmap, alpha, interp = self._ul_cmap, float(self._ul_alpha), self._ul_style.interpolation
            else:
                cmap, alpha, interp = st.cmap, float(st.alpha), st.interpolation
            base = self._layers.base
            return {"target": target, "kind": base.kind if base is not None else "image", "cmap": cmap,
                    "alpha": alpha, "interpolation": interp, "window": st.window, "used": self._window_used,
                    "data": self._window_frame}
        layer = self._layers.get(row_id)
        data = self._layer_data.get(row_id)
        vol3 = None
        used = None
        if data is not None and layer.kind != "rgb":
            frame = self._layers.frame_for(layer.id, int(self.state.viewer.frame_index))
            vol3 = data[:, :, :, frame] if data.ndim >= 4 else data
            while vol3.ndim > 3:
                vol3 = vol3[..., 0]
            if layer.kind == "image":
                used = self._layer_window(layer, frame, vol3)
        return {"target": target, "kind": layer.kind, "cmap": layer.cmap, "alpha": float(layer.alpha),
                "interpolation": layer.interpolation, "window": layer.window, "used": used, "data": vol3}

    def viewer_style_info(self, row_id: str) -> dict:
        """What the Layer box shows for a row: cmap, opacity, range (user, in use, data) and label source."""
        s = self._style_state(row_id)
        vol3 = s["data"]
        span = None
        if vol3 is not None and s["kind"] != "label":
            try:
                span = data_range(vol3)
            except Exception:
                span = None
        if s["target"] == "base" and self._window_span is not None and not self._underlay_usable():
            span = tuple(self._window_span)
        used = s["used"]
        scope, available, note, computing = "volume", False, "", False
        if vol3 is not None and s["kind"] not in ("label", "rgb"):
            source = self._scan_source(row_id, s)
            if isinstance(source, str):
                note = source
            else:
                available = True
                if self.__dict__.get("_style_scope", {}).get(row_id) == "scan":
                    scope = "scan"
                    done = self._scan_result(row_id, source)
                    if done is None:
                        computing = True  # the Volume values stay until it is ready
                    elif "error" in done:
                        note = f"scan histogram failed: {done['error']}"
                    else:
                        span = (done["lo"], done["hi"])
        if used is not None and span is not None:  # the handles stay on the track even for a window outside the data
            span = (min(span[0], used[0]), max(span[1], used[1]))
        source = None
        if s["kind"] == "label":
            custom = self.__dict__.get("_layer_lut_source", {}).get(row_id)
            source = f"Custom ({custom})" if custom else LABEL_SOURCE_TABLE
        discrete = s["kind"] == "label" or s["cmap"] == LABELS_CMAP
        return {
            "id": row_id, "target": s["target"], "kind": s["kind"], "cmap": s["cmap"], "alpha": s["alpha"],
            "interpolation": "nearest" if s["kind"] == "label" else s["interpolation"],
            "window": s["window"], "used": used, "range": span, "source": source, "discrete": discrete,
            "cmaps": tuple(ALL_CMAPS), "presets": tuple(WINDOW_PRESETS),
            "scope": scope, "scope_available": available, "scope_note": note, "computing": computing,
        }

    def viewer_style_histogram(self, row_id: str) -> Optional[dict]:
        """``{"counts": log10(1+n) per bin, "lo", "hi"}`` over the row's data range (cached), None without data."""
        s = self._style_state(row_id)
        vol3 = s["data"]
        if vol3 is None or s["kind"] in ("label", "rgb"):
            return None
        if self.__dict__.get("_style_scope", {}).get(row_id) == "scan":
            source = self._scan_source(row_id, s)
            if not isinstance(source, str):
                done = self._scan_result(row_id, source)
                return None if done is None or "error" in done else done  # None while computing
        key = (id(vol3), tuple(vol3.shape), s["target"])
        cache = self.__dict__.setdefault("_style_hist_cache", {})
        hit = cache.get(row_id)
        if hit is not None and hit[0] == key:
            return hit[1]
        counts, (lo, hi) = log_histogram(vol3)
        out = {"counts": counts, "lo": lo, "hi": hi}
        cache[row_id] = (key, out)
        return out

    # ----- range scope: the shown volume or the whole scan -----

    def on_viewer_style_scope(self, row_id: str, scope: str) -> None:
        """Choose ``"volume"`` or ``"scan"`` for the Range span and histogram of a row; the window is kept."""
        self._style_target(row_id)  # ValueError for an unknown row
        if scope not in RANGE_SCOPES:
            raise ValueError(f"scope: got {scope!r}, expected one of {list(RANGE_SCOPES)}")
        self.__dict__.setdefault("_style_scope", {})[row_id] = scope
        self._render_viewer_views()

    def _forget_scan_histogram(self, row_id: str) -> None:
        for name in ("_scan_hist_cache", "_scan_hist_jobs"):
            self.__dict__.get(name, {}).pop(row_id, None)

    def _scan_source(self, row_id: str, s: dict) -> Any:
        """``(key, data object, volume count, get(i))`` of every volume of a row's scan, or why there is none."""
        if s["target"] == "underlay":
            ul = self._underlay
            if ul.get("partial"):
                return SCOPE_FIRST_VOLUME
            return self._array_source(ul["data"])
        if s["target"] != "base":
            if row_id in self.__dict__.get("_layer_partial", set()):
                return SCOPE_FIRST_VOLUME
            data = self._layer_data.get(row_id)
            return SCOPE_NEEDS_FULL if data is None else self._array_source(data)
        if self._in_preview():
            return SCOPE_NEEDS_FULL
        if self._derived_name is None and self._external_name is None and self._is_full():
            cached = self._full["cached"]
            pack = self._full_pack()
            key = ("full", id(cached), tuple(np.shape(cached.raw)), pack, self._full["key"])
            if cached.fg_shape:
                index = list(np.ndindex(*cached.fg_shape))
                return key, cached, len(index), lambda i: cached.volume(index[i], pack=pack)
            count = int(cached.num_frames) if cached.frame_axis is not None else 1
            return key, cached, count, lambda i: cached.frame(i, pack=pack)
        data = self._viewer_raw_volume
        frames = int(self._viewer_frames)
        if data is None or (frames > 1 and (np.ndim(data) < 4 or np.shape(data)[3] < frames)):
            return SCOPE_NEEDS_FULL  # only one frame of the scan is held
        return self._array_source(data, hook=(bool(self._viewer_hook_enabled), self._viewer_hook_name))

    @staticmethod
    def _array_source(data: Any, hook: tuple = ()) -> tuple:
        index = list(np.ndindex(*np.shape(data)[3:]))  # one empty index for a 3D array
        key = ("array", id(data), tuple(np.shape(data)), hook)
        return key, data, len(index), lambda i: data[(slice(None),) * 3 + index[i]]

    def _scan_result(self, row_id: str, source: tuple) -> Optional[dict]:
        """The scan histogram of ``source`` (computed once), or None while it is being computed."""
        key, obj, count, get = source
        hit = self.__dict__.get("_scan_hist_cache", {}).get(row_id)
        if hit is not None and hit[0] == key and hit[1]() is obj:
            return hit[2]
        jobs = self.__dict__.setdefault("_scan_hist_jobs", {})
        job = jobs.get(row_id)
        if job is not None and job["key"] == key and job["obj"] is obj:
            return None
        job = jobs[row_id] = {"key": key, "obj": obj, "hist": ScanHistogram(count, get)}
        if callable(getattr(self._view, "schedule_poll", None)):
            self._view.schedule_poll(lambda: self._scan_step(row_id, job), 1)
            return None
        while not self._run_scan_step(row_id, job):  # no window to keep responsive
            pass
        return self.__dict__["_scan_hist_cache"][row_id][2]

    def _run_scan_step(self, row_id: str, job: dict) -> bool:
        """One chunk of a job; True when it ended (result or error cached)."""
        try:
            if not job["hist"].step():
                return False
            out: dict = job["hist"].result()
        except Exception as exc:
            logger.warning("Scan histogram failed", exc_info=True)
            out = {"error": str(exc)}
        self.__dict__.get("_scan_hist_jobs", {}).pop(row_id, None)
        self.__dict__.setdefault("_scan_hist_cache", {})[row_id] = (job["key"], weakref.ref(job["obj"]), out)
        return True

    def _scan_step(self, row_id: str, job: dict) -> None:
        jobs = self.__dict__.get("_scan_hist_jobs", {})
        if jobs.get(row_id) is not job:
            return  # replaced or forgotten
        try:
            source = self._scan_source(row_id, self._style_state(row_id))
        except Exception:
            source = ""
        if isinstance(source, str) or source[0] != job["key"] or source[1] is not job["obj"]:
            jobs.pop(row_id, None)  # the row shows other data now
            return
        if self._run_scan_step(row_id, job):
            self._render_viewer_views()  # the Layer box follows
        else:
            self._view.schedule_poll(lambda: self._scan_step(row_id, job), 1)

    def on_viewer_style_change(self, row_id: str, **fields: Any) -> None:
        """Apply style fields (cmap, window, alpha, interpolation) of a row at once; every field is checked first."""
        target = self._style_target(row_id)
        DisplayStyle().update(**fields)  # all-or-nothing: a bad field changes nothing
        if target == "base" and self._underlay_usable():
            rest = {k: v for k, v in fields.items() if k != "window"}
            if "window" in fields:
                self.set_display_style("base", window=fields["window"])
            if rest:
                self.set_display_style("underlay", **rest)
            return
        self.set_display_style(target, **fields)

    def on_viewer_style_preset(self, row_id: str, name: str) -> None:
        """Apply a window preset of ``WINDOW_PRESETS`` to a row ("Auto (1-99 %)" is Auto)."""
        if name not in WINDOW_PRESETS:
            raise ValueError(f"preset: got {name!r}, expected one of {sorted(WINDOW_PRESETS)}")
        s = self._style_state(row_id)
        if name == "Auto (1-99 %)" or s["data"] is None:
            self.on_viewer_style_change(row_id, window=None)
            return
        if name == "Full range":  # the data span, so it follows the range scope
            info = self.viewer_style_info(row_id)
            if info["scope"] == "scan" and not info["computing"] and not info["scope_note"]:
                done = self.viewer_style_histogram(row_id)
                self.on_viewer_style_change(row_id, window=(done["lo"], done["hi"]))
                return
        self.on_viewer_style_change(row_id, window=preset_window(s["data"], name))

    def on_viewer_layer_lut_import(self, layer_id: str, path: Any) -> int:
        """Colours and names of a LUT file (ITK-SNAP, FreeSurfer, BIDS dseg.tsv, Slicer .ctbl) onto a label layer.

        Returns the number of indices found; the layer then follows that table (the Segment tool edits it too).
        """
        self._label_layer(layer_id)  # ValueError for a non-label layer
        table = read_lut_file(path)  # ValueError names a file that fits no format; nothing changes
        self._apply_label_sidecar(layer_id, table)
        self.__dict__.setdefault("_layer_lut_source", {})[layer_id] = Path(str(path)).name
        self._render_viewer_views()
        return len(table)

    def label_name_at_crosshair(self, layer_id: str) -> str:
        """Region name of a label layer at the crosshair ("" when none)."""
        text = self._layer_values().get(layer_id, "")
        parts = text.split(" ", 1)
        return parts[1] if len(parts) > 1 else ""
