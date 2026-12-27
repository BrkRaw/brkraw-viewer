"""Controller side of the Layer box (spec F): style info, histogram, presets and color table import.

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

from brkraw_viewer.app.services import colormap_store
from brkraw_viewer.core import colormaps
from brkraw_viewer.core import labeltable
from brkraw_viewer.core.composite import effective_ranges
from brkraw_viewer.core.histogram import ScanHistogram, log_histogram
from brkraw_viewer.core.layers import LABEL_FIELDS, THRESHOLD_FIELDS, DisplayStyle
from brkraw_viewer.core.lutfiles import read_lut_file
from brkraw_viewer.core.window import WINDOW_PRESETS, data_range, preset_window

from .underlay import UNDERLAY_ROW_ID

logger = logging.getLogger(__name__)

LABEL_SOURCE_TABLE = "Label table"
#: Where a row's Range span and histogram come from: the shown 3D volume, or every volume of the scan.
RANGE_SCOPES = ("volume", "scan")
SCOPE_NEEDS_FULL = "needs Full load"
SCOPE_FIRST_VOLUME = "only the first volume is loaded"


class StylePanelMixin:
    # instance dicts made on first use (instances may be built without __init__):
    # ``_layer_lut_source`` = file name of an imported color table per label layer (absent: the Segment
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
                    "used": tuple(used) if used is not None else None, "data": vol3,
                    **self._signed_fields(None)}
        if target == "base":
            st = self.state.viewer.style
            if ul_on:
                cmap, alpha, interp = self._ul_cmap, float(self._ul_alpha), self._ul_style.interpolation
            else:
                cmap, alpha, interp = st.cmap, float(st.alpha), st.interpolation
            base = self._layers.base
            return {"target": target, "kind": base.kind if base is not None else "image", "cmap": cmap,
                    "alpha": alpha, "interpolation": interp, "window": st.window, "used": self._window_used,
                    "data": self._window_frame, **self._signed_fields(self._ul_style if ul_on else st)}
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
                "interpolation": layer.interpolation, "window": layer.window, "used": used, "data": vol3,
                **self._signed_fields(layer)}

    @staticmethod
    def _signed_fields(style: Any) -> dict:
        style = style if style is not None else DisplayStyle()
        return {"negative": style.negative, "neg_cmap": style.neg_cmap, "neg_window": style.neg_window}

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
        discrete = s["kind"] == "label" or colormaps.is_discrete(s["cmap"])
        return {
            "id": row_id, "target": s["target"], "kind": s["kind"], "cmap": s["cmap"], "alpha": s["alpha"],
            "interpolation": "nearest" if s["kind"] == "label" else s["interpolation"],
            "window": s["window"], "used": used, "range": span, "source": source, "discrete": discrete,
            "label_colors": self._own_label_colors(row_id) if s["kind"] == "label" else None,
            **self._border_fields(s),
            **self._threshold_fields(s),
            "cmaps": self._offered_cmaps(row_id, s), "presets": tuple(WINDOW_PRESETS),
            "scope": scope, "scope_available": available, "scope_note": note, "computing": computing,
        }

    def _border_fields(self, s: dict) -> dict:
        """``fill``, ``borders`` and ``border_color`` of a label layer's row (not the base row)."""
        if s["kind"] != "label" or s["target"] in ("base", "underlay"):
            return {}
        layer = self._layers.get(s["target"])
        return {"fill": layer.fill, "borders": layer.borders, "border_color": layer.border_color}

    def _threshold_fields(self, s: dict) -> dict:
        """The threshold fields and ``border_color`` of an image layer's row (not the base, not the underlay)."""
        if s["kind"] != "image" or s["target"] in ("base", "underlay"):
            return {}
        layer = self._layers.get(s["target"])
        return {key: getattr(layer, key) for key in THRESHOLD_FIELDS + ("border_color",)}

    def on_viewer_label_style(self, row_id: str, **fields: Any) -> None:
        """Set how a label layer is drawn: ``fill``, ``borders`` and ``border_color`` (None: the label colors)."""
        unknown = [k for k in fields if k not in LABEL_FIELDS]
        if unknown:
            raise ValueError(f"style: got {sorted(unknown)}, expected fields within {list(LABEL_FIELDS)}")
        if self._layers.index(row_id) == 0:
            raise ValueError(f"row_id: got {row_id!r}, expected a label layer over the scan")
        if self._layers.update(row_id, **fields):
            self._render_viewer_views()

    def _offered_cmaps(self, row_id: str, s: dict) -> tuple:
        """The maps of the Layer box: those of N colors only where the drawn values are whole numbers."""
        names = colormaps.all_names()
        if not colormaps.label_map_names():
            return names
        data = self._layer_data.get(row_id) if s["target"] not in ("base", "underlay") else self._viewer_volume
        if data is None or self._label_values(row_id, data)[0]:
            return names
        return tuple(n for n in names if n == s["cmap"] or not colormaps.is_labels(n))

    def _label_values(self, key: str, data: Any) -> tuple:
        """(whole numbers only, labels present) of an array, computed once per array."""
        cache = self.__dict__.setdefault("_label_values_cache", {})
        hit = cache.get(key)
        if hit is not None and hit[0]() is data:
            return hit[1], hit[2]
        whole = colormaps.is_integer_data(data)
        present = colormaps.present_labels(data) if whole else None
        if not isinstance(data, np.ndarray):
            data = np.asarray(data)
        cache[key] = (weakref.ref(data), whole, present)
        return whole, present

    def _saved_labels_rgba(self, name: str, key: str, data: Any, values: Any, **kwargs: Any) -> tuple:
        """Color and alpha of a plane of ``data`` with a saved map of N colors."""
        return colormaps.saved_labels_rgba(name, values, self._labels_present(key, data), **kwargs)

    def _labels_present(self, key: str, data: Any) -> np.ndarray:
        """The labels a saved map of N colors counts in ``data``, for the slices and the 3D view."""
        present = self._label_values(key, data)[1]
        if present is None:  # not an image of whole numbers: the rounded values count
            present = colormaps.present_labels(data)
            cache = self.__dict__["_label_values_cache"]
            cache[key] = (cache[key][0], False, present)
        return present

    def _own_label_colors(self, layer_id: str) -> Optional[list]:
        """Colors of a label layer's table in index order; None when it has none of its own (automatic
        palette). The indices are those of ``label_table`` (in the data, plus added ones); the ones in the
        data come from the drawing cache, so the volume is scanned only after the data changed."""
        data = self._layer_data.get(layer_id)
        if not self._layer_custom_colors.get(layer_id) or data is None:
            return None
        layer = self._layers.get(layer_id)
        colors = self._label_colors(layer, data)
        cached = self.__dict__.get("_layer_label_present", {}).get(layer_id)
        present = cached[1] if cached is not None and cached[0] is colors else self._present_counts(data)
        indices = {i for i in present if i > 0} | self._layer_extra_indices.get(layer_id, set())
        return [self._index_color(layer_id, i) for i in sorted(indices)]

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
        self._keep_voxels_changed(row_id)  # asked when the voxels of a row may be other ones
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
        """Apply style fields (cmap, window, alpha, interpolation; for an image layer above the base also the
        threshold fields and ``border_color``) of a row at once; every field is checked first."""
        target = self._style_target(row_id)
        layer_only = () if target in ("base", "underlay") else THRESHOLD_FIELDS + ("border_color",)
        # all-or-nothing: a bad field changes nothing (the layer stack checks the image layer's own fields)
        DisplayStyle().update(**{k: v for k, v in fields.items() if k not in layer_only})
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

    # ----- Colormap card: positive and negative maps, color bar -----

    def viewer_colormap_info(self, row_id: str) -> Optional[dict]:
        """What the Colormap card shows for a row, None for a row without maps (label, rgb, underlay)."""
        s = self._style_state(row_id)
        if s["target"] == "underlay" or s["kind"] != "image" or colormaps.is_discrete(s["cmap"]) or s["used"] is None:
            return None
        window = (float(s["used"][0]), float(s["used"][1]))
        pos, neg = effective_ranges(window, s["negative"], s["neg_window"])
        if neg is None:  # the row is off or has no range yet: what switching it on would take
            neg = s["neg_window"] or self._signed_default(window)
        return {
            "id": row_id, "cmap": s["cmap"], "pos": pos if pos is not None else window,
            "window": window, "negative": s["negative"], "neg_cmap": s["neg_cmap"], "neg": neg,
            "neg_window": s["neg_window"], "cmaps": colormaps.image_names(),
        }

    @staticmethod
    def _signed_default(window: tuple) -> tuple:
        """(Low, High) for both sides when the negative map is switched on."""
        lo, hi = float(window[0]), float(window[1])
        if 0.0 < lo < hi:
            return lo, hi
        top = max(abs(lo), abs(hi)) or 1.0
        return 0.2 * top, top

    def on_viewer_negative(self, row_id: str, on: bool) -> None:
        """Switch the negative map of a row; the first time, both ranges start equal with Low above 0."""
        s = self._style_state(row_id)
        fields: dict = {"negative": bool(on)}
        if on and s["used"] is not None:
            window = (float(s["used"][0]), float(s["used"][1]))
            if window[0] < 0.0 or window[1] <= 0.0:
                window = self._signed_default(window)
                fields["window"] = window
            if s["neg_window"] is None:
                fields["neg_window"] = self._signed_default(window)
        self.on_viewer_style_change(row_id, **fields)

    def on_viewer_signed_range(self, row_id: str, side: str, low: float, high: float) -> None:
        """Set Low and High of the positive (``"+"``) or negative (``"-"``, magnitudes) side."""
        if side not in ("+", "-"):
            raise ValueError(f"side: got {side!r}, expected '+' or '-'")
        low, high = float(low), float(high)
        negative = self._style_state(row_id)["negative"]
        if (side == "-" or negative) and low < 0:
            raise ValueError(f"Low: got {low!r}, expected 0 or more (0 is the center of a signed map)")
        if not low < high:
            raise ValueError(f"Low and High: got {low!r} and {high!r}, expected Low < High")
        self.on_viewer_style_change(row_id, **{"window" if side == "+" else "neg_window": (low, high)})

    def on_viewer_copy_range(self, row_id: str, direction: str) -> None:
        """Copy one side's range to the other: ``"+-"`` (positive to negative) or ``"-+"``."""
        if direction not in ("+-", "-+"):
            raise ValueError(f"direction: got {direction!r}, expected '+-' or '-+'")
        info = self.viewer_colormap_info(row_id)
        if info is None:
            raise ValueError(f"row_id: got {row_id!r}, expected a row with colormaps")
        if direction == "+-":
            lo, hi = max(info["pos"][0], 0.0), info["pos"][1]
            self.on_viewer_signed_range(row_id, "-", lo, hi)
        else:
            self.on_viewer_signed_range(row_id, "+", *info["neg"])

    def viewer_colorbar_enabled(self) -> bool:
        """The Color bar on the main window switch (part of the saved look; off by default)."""
        return bool(self.__dict__.get("_colorbar_on", False))

    def on_viewer_colorbar_change(self, enabled: bool) -> None:
        self.__dict__["_colorbar_on"] = bool(enabled)
        self._render_viewer_views()

    def viewer_colorbar_data(self, row_id: str) -> Optional[dict]:
        """The ``core.colorbar`` spec of a row's maps, or None (bar off, or a row without maps)."""
        if not self.viewer_colorbar_enabled():
            return None
        info = self.viewer_colormap_info(row_id)
        if info is None:
            return None
        return {k: info[k] for k in ("cmap", "window", "negative", "neg_cmap", "neg_window")}

    # ----- colormap editor and saved maps -----

    def viewer_colormap_names(self) -> tuple:
        """The maps the editor can start from: built-in, then saved."""
        return colormaps.image_names()

    def viewer_colormap_definition(self, name: str) -> dict:
        """``{"stops", "low", "steps"}`` of a map (see ``core.colormaps``)."""
        return colormaps.definition(name)

    def viewer_colormap_saved_name(self, name: str) -> Optional[str]:
        """The saved map with this name, ignoring case (one file on some systems), or None."""
        key = str(name).strip().casefold()
        return next((n for n in colormaps.saved_names() if n.casefold() == key), None)

    def viewer_colormap_path(self, name: str) -> str:
        """The file a map of this name is saved in, for display (``~`` for the home folder)."""
        path = colormap_store.colormaps_dir() / f"{str(name).strip()}.json"
        try:
            return "~/" + path.relative_to(Path.home()).as_posix()
        except ValueError:
            return str(path)

    def _checked_map_name(self, name: str) -> str:
        text = colormaps.check_name(name)
        earlier = self.viewer_colormap_saved_name(text)
        if earlier is not None and earlier != text:
            raise ValueError(f"name: got {text!r}, a saved map is named {earlier!r}; use that name or another one")
        return text

    def on_viewer_save_colormap(self, name: str, definition: dict) -> str:
        """Save a map as its own file and list it at once; an existing saved map of the name is replaced."""
        text = self._checked_map_name(name)
        colormap_store.write_map(text, definition)
        colormaps.register(text, definition)
        self._render_viewer_views()
        return text

    # ----- N colors for labels -----

    def viewer_label_map_names(self) -> tuple:
        """The saved maps of N colors."""
        return colormaps.label_map_names()

    def viewer_has_label_table(self, layer_id: str) -> bool:
        """True for a label layer with an integer array (no scan of the voxels)."""
        try:
            self._label_layer(layer_id)
        except ValueError:
            return False
        return True

    def viewer_label_layer_info(self, layer_id: str) -> Optional[dict]:
        """``{"name", "count"}`` of a label layer's table, None for any other row."""
        try:
            table = self.label_table(layer_id)
        except ValueError:
            return None
        return {"name": self._layers.get(layer_id).name, "count": len(table)}

    def on_viewer_apply_label_colors(self, layer_id: str, colors: Any) -> int:
        """Set the colors of a label layer's table in index order (names stay), as one undo step.

        Returns the number of labels; with fewer colors than labels they start over.
        """
        layer, data = self._label_layer(layer_id)
        rgbs = [labeltable.check_rgb(tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))) for c in colors]
        if not rgbs:
            raise ValueError("colors: got none, expected at least one")
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        indices = sorted(self.label_table(layer_id))
        if not indices:
            raise ValueError("layer: got no labels, expected a label layer with at least one label")
        sources = self.__dict__.setdefault("_layer_lut_source", {})
        custom = self._layer_custom_colors.get(layer_id)
        before = (None if custom is None else dict(custom), sources.get(layer_id))

        def restore() -> None:
            for target, value in ((self._layer_custom_colors, before[0]), (sources, before[1])):
                if value is None:
                    target.pop(layer_id, None)
                else:
                    target[layer_id] = value
            self._label_colors_changed(layer_id)

        self._paint_editor(layer_id, data).push_undo(restore)
        if not layer.editable:  # it is never the paint target: Undo finds it here
            self.__dict__["_color_undo_layer"] = layer_id
        self._layer_custom_colors[layer_id] = {
            **(custom or {}), **{index: rgbs[k % len(rgbs)] for k, index in enumerate(indices)}}
        sources.pop(layer_id, None)
        self._label_colors_changed(layer_id)
        return len(indices)

    def _label_colors_changed(self, layer_id: str) -> None:
        self._layer_label_colors.pop(layer_id, None)
        self._render_viewer_views()
        self._schedule_label_plot()

    def _color_undo_target(self) -> Optional[str]:
        """The read-only label layer whose applied colors Undo takes back, or None."""
        layer_id = self.__dict__.get("_color_undo_layer")
        editor = self._layer_editors.get(layer_id) if layer_id is not None else None
        return layer_id if editor is not None and editor.can_undo() else None

    def on_viewer_save_colormap_pair(self, name: str, positive: dict, negative: dict) -> tuple:
        """Save ``<name>-pos``, ``<name>-neg`` and the pair file ``<name>.pair.json``; returns the map names."""
        base = colormaps.check_name(name)
        names = tuple(self._checked_map_name(f"{base}-{side}") for side in ("pos", "neg"))
        for definition in (positive, negative):
            colormaps.check_definition(definition)  # both, before anything is written
        for text, definition in zip(names, (positive, negative)):
            colormap_store.write_map(text, definition)
            colormaps.register(text, definition)
        colormap_store.write_pair(base, *names)
        self._render_viewer_views()
        return names

    def on_viewer_layer_lut_import(self, layer_id: str, path: Any) -> int:
        """Colors and names of a LUT file (ITK-SNAP, FreeSurfer, BIDS dseg.tsv, Slicer .ctbl) onto a label layer.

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
