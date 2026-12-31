"""What waits while something else is shown: ROIs of another grid, and the layers and underlay of a scan
behind a shown NIfTI file (no Tk here).

``WaitingMixin`` is a base of ``ViewerController``.

ROIs: an ROI belongs to the grid it was drawn on (matrix and position in the scanner; ROIs of a scan and of a
file shown as the image are kept apart). ``_rois`` holds the ROIs of the shown grid only, ``_roi_waiting``
the others. A waiting ROI has no tab, no series and no pending job; it is computed again when it returns.

Study view: layers (with their arrays, editors and unsaved state) and an underlay in another space, parked in
``_park`` from Show as image until a scan is shown again. Parked layers are not in the layer stack.

While Reorient... is open (``_nifti_start`` of nifti_mode.py is set) nothing that waits comes back and nothing is
parked, whatever the preview shows, and the autosave writes nothing (keeping.py); its end drops the flag and draws
once more, which places all as usual.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

import numpy as np

from brkraw_viewer.core.layers import Layer

#: Per-layer state of the controller: dicts keyed by layer id, sets of layer ids, single ids.
_LAYER_DICTS = ("_layer_data", "_layer_label_colors", "_layer_custom_colors", "_layer_editors",
                "_layer_label_names", "_layer_extra_indices", "_layer_active_index", "_layer_held",
                "_style_scope", "_layer_label_present", "_label_values_cache", "_layer_lut_source", "_layer_3d",
                "_layer_keys", "_layer_kept", "_layer_voxels", "_layer_source", "_layer_grid", "_label_images")
_LAYER_SETS = ("_layer_dirty", "_layer_carried", "_layer_partial", "_paint_auto", "_nifti_layer_ids",
               "_cmap_chosen", "_layer_on_scan", "_label_image_unknown")
_LAYER_IDS = ("_selected_layer_id", "_paint_last", "_labels_last_id", "_color_undo_layer")
_UNDERLAY_STATE = ("_ul_choice", "_ul_file", "_underlay", "_ul_visible", "_ul_note", "_ul_cursor_key")
_STYLE_STATE = ("cmap", "alpha", "interpolation", "window", "negative", "neg_cmap", "neg_window")
_NAME_LIMIT = 24  # characters of a file name in the line about waiting ROIs


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _short(name: str) -> str:
    return name if len(name) <= _NAME_LIMIT else name[: _NAME_LIMIT - 3] + "..."


def _same_grid(a: tuple, b: tuple) -> bool:
    return a[:3] == b[:3] and bool(np.allclose(a[3], b[3], rtol=0.0, atol=1e-4))


class WaitingMixin:
    _roi_reserved: frozenset = frozenset()  # see keeping.py
    _park: Optional[dict] = None  # the parked study view, or None
    _return_view: Optional[dict] = None  # position to put back when the parked scan is loaded again
    _roi_after: Any = None  # the volume shown when ROIs were set aside: none returns while it is still shown
    _roi_carry: Any = None  # the volume shown when the Space changed: ROIs on screen keep their pixels in the next

    # ----- ROIs -----

    def _roi_grid(self) -> Optional[tuple]:
        """``(domain, frame of reference, matrix, affine)`` of the shown grid, or None without one."""
        grid = self._display_grid()
        if grid is None:
            return None
        affine = np.array(grid.affine, dtype=float)
        if self._external_name is not None:
            return ("file", "", grid.shape, affine)
        if grid.space != "scanner":
            link = self._roi_scanner_link(grid.space)
            if link is None:
                return ("scan", grid.space, grid.shape, affine)
            affine = link @ affine
        return ("scan", "scanner", grid.shape, affine)

    def _roi_scanner_link(self, space: str) -> Optional[np.ndarray]:
        ds, st = self.state.dataset, self.state.viewer
        key = (str(ds.path), ds.selected_scan_id, ds.selected_reco_id, st.slicepack_index, space, st.subject_type,
               st.subject_pose, st.flip_x, st.flip_y, st.flip_z, self._viewer_hook_enabled,
               repr(self._viewer_hook_args))
        cache = self.__dict__.setdefault("_roi_link_cache", {})
        if key not in cache:
            cache[key] = self._space_link(space, "scanner")
        return cache[key]

    def _roi_stamp(self, roi: dict, grid: Optional[tuple] = None) -> None:
        """Note on a shown ROI its grid and where it is shown (what the waiting line says)."""
        if grid is not None:
            roi["grid"] = grid
        current = self._nifti_current
        roi["on"] = None if current is None else str(current.path)
        derived = self._roi_derived(roi)
        # the correction the file has there; what was drawn on a derived image over it never has it
        roi["matrix"] = None if current is None or derived is not None else self._nifti_matrix
        if self._external_name is not None:
            name = derived or (self._external_name if current is None else Path(current.path).name)
            roi["scan_id"], roi["where"] = None, _short(str(name))
            return
        ds = self.state.dataset
        sid, rid = ds.selected_scan_id, ds.selected_reco_id
        roi["scan_id"] = sid
        roi["where"] = "the image" if sid is None else f"scan {sid}" + ("" if rid in (None, 1) else f" reco {rid}")

    def _roi_drawn(self, roi: dict) -> None:
        """``roi`` was drawn now. On a derived image over a corrected file it belongs to that image, not to the
        file, also when both have the same grid: ``derived`` is then (path of the file, name of the image)."""
        over = self._derived_name if self._nifti_current is not None and self._nifti_matrix is not None else None
        roi["derived"] = None if over is None else (str(self._nifti_current.path), str(over))
        self._roi_stamp(roi, self._roi_grid())

    def _roi_derived(self, roi: dict) -> Optional[str]:
        """Name of the derived image over the present file that ``roi`` belongs to, or None."""
        mark, current = roi.get("derived"), self._nifti_current
        return mark[1] if mark and current is not None and mark[0] == str(current.path) else None

    def _roi_may_return(self, roi: dict) -> bool:
        """False for a waiting ROI that only happens to have the shown grid."""
        derived = self._roi_derived(roi)
        if derived is not None:
            return derived == self._derived_name
        # a file drawn with a correction lies there for now only: no ROI that was not on it so returns on it
        return self._nifti_current is None or self._nifti_matrix is None or self._nifti_of_view(roi)

    def _roi_new(self, roi: dict) -> None:
        self._roi_seq = int(getattr(self, "_roi_seq", 0)) + 1
        roi["seq"] = self._roi_seq
        roi["grid"] = None
        self._roi_drawn(roi)

    def _roi_number(self) -> int:
        """The lowest number no shown, waiting or kept (and not shown) ROI has."""
        number = 1
        while (f"R{number}" in self._rois or f"R{number}" in self._roi_waiting
               or f"R{number}" in self._roi_reserved):
            number += 1
        return number

    def _roi_set_aside(self, roi: dict) -> None:
        """Move one shown ROI to the waiting ones (not deleted: no ``roi_removed``)."""
        roi_id = roi["id"]
        self._rois.pop(roi_id, None)
        if roi["job_id"] is not None:
            self._roi_jobs.pop(roi["job_id"], None)
        self._close_roi_window(roi)
        roi.update(series=None, pending=None, job_id=None, was_active=roi_id == self._active_roi_id)
        if roi_id == self._active_roi_id:
            self._active_roi_id = None
        self._roi_waiting[roi_id] = roi

    def _park_rois(self) -> None:
        """The image changes: every shown ROI waits until a grid it belongs to is drawn."""
        if self._nifti_start is not None:
            return
        self._roi_after = self._viewer_volume
        self._roi_carry = None
        if not self._rois:
            return
        for roi in list(self._rois.values()):
            self._roi_set_aside(roi)
        self._publish_rois()

    def _place_rois(self) -> None:
        """Show the ROIs of the drawn grid; the others wait."""
        if self._nifti_start is not None or (not self._rois and not self._roi_waiting):
            return
        vol = self._viewer_volume
        if vol is None or np.ndim(vol) < 3 or vol is self._roi_after:
            return
        grid = self._roi_grid()
        if grid is None:
            return
        self._roi_after = None
        shape = tuple(int(n) for n in np.shape(vol)[:3])

        def fits(roi: dict) -> bool:
            plane = tuple(n for a, n in enumerate(shape) if a != roi["axis"])
            return roi["mask"] is None or plane == tuple(roi["mask"].shape)

        carry = self._roi_carry is not None and vol is not self._roi_carry
        if carry:
            self._roi_carry = None
        changed = False
        for roi in list(self._rois.values()):
            have = roi.get("grid")
            if have is None or (carry and have[0] == grid[0] and fits(roi)):
                have = grid
            if fits(roi) and _same_grid(have, grid):
                self._roi_stamp(roi, grid)
            else:
                self._roi_set_aside(roi)
                changed = True
        back = [r for r in self._roi_waiting.values()
                if r.get("grid") is not None and _same_grid(r["grid"], grid) and fits(r)
                and self._roi_may_return(r)]
        if back:
            changed = True
            self._roi_bring_back(back, grid)
        if changed:
            self._publish_rois()
            if self._active_roi_id is not None:
                self._sync_panel_selection()

    def _roi_bring_back(self, back: list, grid: tuple) -> None:
        for roi in back:
            self._roi_waiting.pop(roi["id"], None)
            self._roi_stamp(roi, grid)
            if self._active_roi_id is None and roi.get("was_active"):
                self._active_roi_id = roi["id"]
        shown = sorted([*self._rois.values(), *back], key=lambda r: r.get("seq", 0))
        self._rois.clear()
        for roi in shown:
            self._rois[roi["id"]] = roi
        panel = self._timecourse_panel()
        folded = bool(getattr(panel, "folded", False))
        for roi in back:
            roi["n"] = 0 if roi["mask"] is None else self._roi_voxels(roi)
            self._ensure_roi_window(roi)
        if folded and panel is not None:
            panel.fold()  # returning ROIs leave the panel as the user had it

    def _drop_waiting_rois(self) -> None:
        """Delete the waiting ROIs (their dataset goes)."""
        gone = list(self._roi_waiting)
        self._roi_waiting.clear()
        for roi_id in gone:
            self._emit_viewer_event("roi_removed", id=roi_id)

    def _roi_waiting_text(self) -> str:
        """One line about the waiting ROIs ("2 ROIs wait on scan 5"), or ""."""
        n = len(self._roi_waiting)
        if not n:
            return ""
        places = list(dict.fromkeys(str(r.get("where", "another image")) for r in self._roi_waiting.values()))
        where = " and ".join(places) if len(places) <= 2 else f"{len(places)} images"
        return f"{_plural(n, 'ROI')} wait{'s' if n == 1 else ''} on {where}"

    # ----- layers and underlay of the scan behind a shown file -----

    def _take_layer_state(self, ids: set) -> dict:
        """Remove the per-layer state of ``ids`` from the controller and return it."""
        taken: dict = {"dicts": {}, "sets": {}, "ids": {}, "windows": {}}
        for name in _LAYER_DICTS:
            have = self.__dict__.get(name)
            if have:
                taken["dicts"][name] = {k: have.pop(k) for k in [k for k in have if k in ids]}
        for name in _LAYER_SETS:
            have = self.__dict__.get(name)
            if have:
                taken["sets"][name] = have & ids
                have -= ids
        for name in _LAYER_IDS:
            value = self.__dict__.get(name)
            if value in ids:
                taken["ids"][name] = value
                self.__dict__[name] = None
        for key in [k for k in self._layer_windows if k[0] in ids]:
            taken["windows"][key] = self._layer_windows.pop(key)
        return taken

    def _put_layer_state(self, taken: dict) -> None:
        for name, values in taken["dicts"].items():
            self.__dict__.setdefault(name, {}).update(values)
        for name, values in taken["sets"].items():
            self.__dict__.setdefault(name, set()).update(values)
        self.__dict__.update(taken["ids"])
        self._layer_windows.update(taken["windows"])

    def _park_study_view(self) -> None:
        """A file takes the scan's place. A compatible underlay stays live, including cursor moves."""
        ds = self.state.dataset
        sid, rid = ds.selected_scan_id, ds.selected_reco_id
        if sid is None or (self._park is not None and not self._park["ready"]):
            return
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        if self._reg is not None:
            self.cancel_registration()
        if self._layer_turn_from is not None:
            self._settle_space()  # they wait in the orientation that was chosen
        st = self.state.viewer
        park = self._park
        if park is None:
            base = self._layers.base
            space = base.space if base is not None else str(st.space)
            layers = self._layers.park()
            for lay in layers:
                self._forget_scan_histogram(lay.id)
            park = self._park = {"layers": layers, "state": self._take_layer_state({lay.id for lay in layers}),
                                 "space": space}
        shared = self._can_share_underlay()  # nifti_show has already selected the file's Space
        park.update(
            ready=False, scan=int(sid), reco=rid, shared_underlay=shared,
            underlay=None if shared else {name: getattr(self, name) for name in _UNDERLAY_STATE},
            view={"scan": int(sid), "reco": rid, "indices": (st.x_index, st.y_index, st.z_index),
                  "frame": int(st.frame_index), "zoom": float(st.zoom), "slicepack": int(st.slicepack_index or 0),
                  "extra": list(st.extra_indices or [])},
        )
        if not shared:
            park["scan_alphas"] = self._scan_alphas()
            park["style"] = {name: getattr(self._ul_style, name) for name in _STYLE_STATE}

    def _unpark_study_view(self) -> None:
        """A scan is about to be shown again: the underlay now, the layers with the next base layer."""
        park = self._park
        if park is None or park["ready"]:
            return
        park["ready"] = True
        self._return_view = park["view"]
        underlay = park["underlay"]
        if underlay is not None and underlay["_ul_choice"] is not None:
            for name, value in underlay.items():
                setattr(self, name, value)
            self._restore_scan_alphas(*park["scan_alphas"])
            for name, value in park["style"].items():
                setattr(self._ul_style, name, value)
            sid, rid = underlay["_ul_choice"]
            if underlay["_ul_file"] is None:
                self._emit_viewer_event("underlay_changed", scan_id=sid, reco_id=rid)
            else:
                self._emit_viewer_event("underlay_changed", scan_id=None, reco_id=None,
                                        path=str(underlay["_ul_file"]))
            self._refresh_space_lock()
        if not park["layers"]:
            self._park = None

    def _take_parked_layers(self) -> list:
        """The parked layers and their state back, when the scan's base layer is made; else []."""
        park = self._park
        if park is None or not park["ready"]:
            return []
        self._park = None
        self._put_layer_state(park["state"])
        return park["layers"]

    def _put_back_parked(self, grid: Any) -> None:
        """The parked layers join the stack over the base of ``grid``; one of another Space is kept hidden.
        Kept work that was not listed before (``report``) is told as an added layer."""
        if self._nifti_start is not None:
            return
        park = self._park
        report = set(park.get("report", ())) if park is not None else set()
        for lay in self._take_parked_layers():  # silently: they were never reported as removed
            if lay.space != grid.space:
                self._layer_held[lay.id] = (lay.space, bool(lay.visible))
                lay.space, lay.visible = grid.space, False
            self._layers.unpark([lay])
            if lay.id in report:
                self._layers._emit("layer_added", lay.id, {"index": self._layers.index(lay.id)})
            self._refresh_space_lock()

    def _drop_parked_layers(self, gone: list) -> None:
        """``layer_removed`` for those of ``(index, layer)`` that were ever listed."""
        unseen = self._park.get("report", set()) if self._park is not None else set()
        self._layers.reserved.difference_update(lay.id for _i, lay in gone)
        self._layers.drop_parked([(i, lay) for i, lay in gone if lay.id not in unseen])

    def _add_parked_layer(self, data: np.ndarray, affine: np.ndarray, name: str, partial: bool) -> str:
        """An image layer that arrived for the parked scan; returns its id."""
        park = self._park
        assert park is not None
        used = set(self._layers.ids()) | self._layers.reserved
        lid = f"layer-{len(park['layers']) + 1}"
        while lid in used:
            lid += "+"
        layer = Layer(id=lid, name=name, kind="image", source="array", space=park["space"], shape=data.shape,
                      affine=affine, dtype=str(data.dtype), frames=1, nbytes=int(data.nbytes),
                      **self._look_layer_fields("image", data, {}))
        park["layers"].append(layer)
        park["state"]["dicts"].setdefault("_layer_data", {})[lid] = data
        if partial:
            park["state"]["sets"].setdefault("_layer_partial", set()).add(lid)
        self._layers.reserved.add(lid)
        return lid

    def _discard_waiting(self, *, keep_shown: bool = False) -> None:
        """The dataset goes: everything that waits goes with it (``keep_shown``: a file stays the image)."""
        park, self._park = self._park, None
        self._return_view = None
        self._layers.reserved.clear()
        self.__dict__.pop("_roi_link_cache", None)
        if not keep_shown:
            self._drop_roi("the dataset was closed or another one opened")
        self._drop_waiting_rois()
        self._publish_rois()
        self._push_nifti_back()
        if park is not None:
            unseen = park.get("report", set())  # kept work that waited for its first image was never listed
            self._layers.drop_parked([(i, lay) for i, lay in enumerate(park["layers"], 1) if lay.id not in unseen])

    def _parked_dirty(self) -> list:
        """``[(id, name)]`` of the parked layers with unsaved edits."""
        if self._park is None:
            return []
        dirty = self._park["state"]["sets"].get("_layer_dirty", set())
        return [(lay.id, lay.name) for lay in self._park["layers"] if lay.id in dirty]

    @contextmanager
    def _parked_in_place(self, layer_id: str) -> Iterator[None]:
        """One parked layer back in the stack for a save, then parked again (nothing is drawn)."""
        park = self._park
        assert park is not None
        layer = next(lay for lay in park["layers"] if lay.id == layer_id)
        taken = park["state"]
        one: dict = {
            "dicts": {n: {k: v.pop(k) for k in [k for k in v if k == layer_id]} for n, v in taken["dicts"].items()},
            "sets": {n: v & {layer_id} for n, v in taken["sets"].items()},
            "ids": {}, "windows": {},
        }
        for values in taken["sets"].values():
            values.discard(layer_id)
        self._put_layer_state(one)
        self._layers.unpark([layer])
        try:
            yield
        finally:
            self._layers.withdraw(layer_id)
            back = self._take_layer_state({layer_id})
            for name, values in back["dicts"].items():
                taken["dicts"].setdefault(name, {}).update(values)
            for name, values in back["sets"].items():
                taken["sets"].setdefault(name, set()).update(values)

    def _discard_parked(self, ids: list) -> None:
        park = self._park
        if park is None or not ids:
            return
        gone = [(i, lay) for i, lay in enumerate(park["layers"], 1) if lay.id in ids]
        park["layers"] = [lay for lay in park["layers"] if lay.id not in ids]
        for values in park["state"]["dicts"].values():
            for lid in ids:
                values.pop(lid, None)
        for values in park["state"]["sets"].values():
            values.difference_update(ids)
        self._drop_parked_layers(gone)

    # ----- what the window says -----

    def _waiting_sid(self) -> Optional[int]:
        park = self._park
        if park is None or park["ready"] or self._external_name is None:
            return None
        return park["scan"]

    def _waiting_scan_text(self) -> str:
        """"Scan 5 waits with 2 layers and 1 ROI" while a file is shown over a scan, else ""."""
        sid = self._waiting_sid()
        if sid is None:
            return ""
        assert self._park is not None
        layers = len(self._park["layers"])
        rois = sum(1 for r in self._roi_waiting.values() if r.get("scan_id") == sid)
        parts = [_plural(n, word) for n, word in ((layers, "layer"), (rois, "ROI")) if n]
        if (self._park["underlay"] or {}).get("_ul_choice") is not None:
            parts.append("the underlay")
        if not parts:
            return f"Scan {sid} waits"
        listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        return f"Scan {sid} waits with {listed}"

    def _push_nifti_back(self) -> None:
        setter = getattr(self._view, "set_nifti_back", None)
        if not callable(setter):
            return
        sid = self._waiting_sid()
        if sid is None:
            setter(None, "")
        else:
            setter(f"Back to scan {sid}", f"Show scan {sid} again, with its layers, ROIs and underlay")

    def on_nifti_back(self) -> None:
        sid = self._waiting_sid()
        if sid is not None:
            self._guard("Scan", lambda: self.action_select_scan(sid))

    # ----- the position of the waiting scan -----

    def _returning_view(self) -> Optional[dict]:
        back = self._return_view
        ds = self.state.dataset
        if back is None or (ds.selected_scan_id, ds.selected_reco_id) != (back["scan"], back["reco"]):
            return None
        return back

    def _restore_position(self) -> Optional[int]:
        """Crosshair and zoom of the scan that waited, once its volume has arrived; returns the frame to show
        then (None: nothing to restore, or a preview, which holds frame 0 only)."""
        back = self._returning_view()
        if back is None:
            return None
        self._return_view = None
        st = self.state.viewer
        shape = self._viewer_shape or ()
        if len(shape) >= 3 and all(0 <= i < n for i, n in zip(back["indices"], shape)):
            st.x_index, st.y_index, st.z_index = back["indices"]
        if len(back["extra"]) == len(st.extra_indices or []):
            st.extra_indices = list(back["extra"])
        st.zoom = back["zoom"]
        hook = getattr(self._view, "set_viewer_zoom_value", None)
        if callable(hook):
            hook(st.zoom)
        if self._preview or not 0 <= back["frame"] < max(int(self._viewer_frames), 1):
            return None
        return back["frame"]
