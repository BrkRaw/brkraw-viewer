"""Underlay of the Viewer tab: an image of another scan shown below the functional scan (display only).

``UnderlayMixin`` is a base of ``ViewerController``. The underlay is loaded by the worker like a scan
(first frame, no hook) and held here, reoriented like the shown scan. While one is shown:

- the views are planes of the *render grid* R (the underlay's grid, cut finer where the shown scan is
  finer); the underlay is the base image and the shown scan an overlay with its own colormap and
  opacity, both read at the voxel containing each render pixel;
- the crosshair lives in R (``_ul_cursor``); ``state.viewer.*_index`` stays the index of the voxel of the
  SHOWN scan containing it, and every data path (values, timecourses, ROI statistics, ``get_series``,
  layers, the API) keeps using the shown scan on its own grid.

Nothing here changes the shown scan's data or the fMRI results.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from typing import Any, Optional

import numpy as np

from brkraw_viewer.core import underlay as _ul
from brkraw_viewer.core.background import inverted_gray
from brkraw_viewer.core.layers import DisplayStyle
from brkraw_viewer.core import colormaps
from brkraw_viewer.core.colormaps import LABELS_CMAP, labels_rgba
from brkraw_viewer.core.composite import layer_rgba, rgb_rgba, signed_rgba
from brkraw_viewer.core.resample import Grid, display_to_layer_matrix, grid_matrix, sample_slice
from brkraw_viewer.core.window import default_window
from brkraw_viewer.utils.orientation import ras_display_affine, reorient_to_ras

from ..workers.protocol import LoadVolumeRequest
from ..workers.shm import release_shared_array

logger = logging.getLogger(__name__)

UNDERLAY_NONE = "none"
def _basename(path: str) -> str:
    return str(path).replace("\\", "/").rsplit("/", 1)[-1]


UNDERLAY_ROW_ID = "__underlay__"  # id of the underlay row in the Layers list
#: (plane name, axis, True when the sampled slice is transposed for display)
_PLANES = (("xy", 2, True), ("xz", 1, True), ("zy", 0, False))


class UnderlayMixin:
    # class-level defaults: code paths work on instances built without __init__
    _underlay: Optional[dict] = None  # loaded underlay: data (3D, RAS display), affine, raw_affine, space_key, window
    _ul_choice: Optional[tuple] = None  # (scan_id, reco_id) chosen, loaded or not; (-1, 0) for a NIfTI file
    _ul_file: Optional[str] = None  # path of a NIfTI file used as the underlay (else None)
    _ul_note: Optional[dict] = None  # where the underlay came from (keeping.py)
    _sl_jobs: Optional[dict] = None  # job id -> (scan_id, reco_id, name) of image layers being loaded from scans
    _ul_job: Optional[str] = None
    _ul_job_key: Optional[tuple] = None
    _ul_seq: int = 0
    # one style model (core.layers.DisplayStyle): cmap/alpha/interpolation of the shown scan drawn over the
    # underlay, window = the underlay's own window (None = Auto); _ul_cmap & co. are views of it
    _ul_visible: bool = True  # the underlay row's check box
    _ul_grid: Optional[Grid] = None  # render grid of the last draw
    _ul_n: tuple = (1, 1, 1)
    _ul_cursor: Optional[tuple] = None
    _ul_cursor_key: Optional[tuple] = None
    _ul_warning: Optional[str] = None

    @property
    def _ul_style(self) -> DisplayStyle:
        st = self.__dict__.get("_ul_style_obj")
        if st is None:
            st = DisplayStyle(cmap="gray", alpha=0.6, interpolation="nearest")
            self.__dict__["_ul_style_obj"] = st
        return st

    @property
    def _ul_cmap(self) -> str:
        return self._ul_style.cmap

    @property
    def _ul_alpha(self) -> float:
        return self._ul_style.alpha

    @property
    def _ul_smooth(self) -> bool:
        return self._ul_style.smooth

    @property
    def _ul_window(self) -> Optional[tuple]:
        return self._ul_style.window

    # ----- choice (public through viewer_api) -----

    @property
    def underlay_choice(self) -> Optional[dict]:
        if self._ul_choice is None:
            return None
        if self._ul_file is not None:
            return {"scan_id": None, "reco_id": None, "path": str(self._ul_file)}
        return {"scan_id": int(self._ul_choice[0]), "reco_id": int(self._ul_choice[1])}

    def underlay_data(self) -> Optional[tuple]:
        """``(data, affine)`` copies of the loaded underlay (3D, display grid), or None when none is loaded."""
        ul = self._underlay
        if ul is None or self._ul_choice is None:
            return None
        return np.array(ul["data"], dtype=float), np.array(ul["affine"], dtype=float)

    def _scan_protocol(self, sid: int) -> str:
        try:
            info = (getattr(self.dataset, "_scan_info", None) or {}).get(int(sid)) or {}
            proto = str(info.get("Protocol", "") or "").strip()
        except Exception:
            proto = ""
        return proto

    def underlay_options(self) -> list:
        """``[{"scan_id", "reco_id", "label"}]``: every scan/reco of the open dataset."""
        out = []
        if self.state.dataset.path is None:
            return out
        for sid, _label in self.dataset.scan_entries():
            for rid, _rl in self.dataset.reco_entries(int(sid)):
                label = f"S{int(sid)} R{int(rid)} {self._scan_protocol(int(sid))}".rstrip()
                out.append({"scan_id": int(sid), "reco_id": int(rid), "label": label})
        return out

    def set_underlay(self, scan_id: int, reco_id: int = 1) -> None:
        """Choose scan ``scan_id`` / reco ``reco_id`` of the open dataset as the underlay (ValueError otherwise)."""
        if self.state.dataset.path is None:
            raise ValueError("underlay: got no open dataset, expected an open dataset")
        sid, rid = int(scan_id), int(reco_id)
        scans = [int(s) for s, _ in self.dataset.scan_entries()]
        if sid not in scans:
            raise ValueError(f"scan_id: got {sid}, expected one of {scans}")
        recos = [int(r) for r, _ in self.dataset.reco_entries(sid)]
        if rid not in recos:
            raise ValueError(f"reco_id: got {rid}, expected one of {recos}")
        if self._ul_choice == (sid, rid) and self._ul_file is None:
            return
        self._keep_forget_underlay()
        self._ul_note = None
        self._ul_file = None
        self._ul_choice = (sid, rid)
        self._underlay = None
        self._ul_job = None
        self._ul_grid = None
        self._ul_cursor = None
        self._ul_warning = None
        self._emit_viewer_event("underlay_changed", scan_id=sid, reco_id=rid)
        self._request_underlay()
        self._render_viewer_views()

    def set_underlay_file(self, path: Any) -> None:
        """Choose a NIfTI file (.nii, .nii.gz) as the underlay (ValueError for another file or a missing one)."""
        from pathlib import Path

        src = Path(str(path))
        if not (src.name.endswith(".nii.gz") or src.name.endswith(".nii")):
            raise ValueError(f"path: got {src.name!r}, expected a name ending in .nii or .nii.gz")
        if not src.is_file():
            raise ValueError(f"path: got {str(src)!r}, expected an existing file")
        if not self._force_nifti_space():  # world = the NIfTI's RAS space: the scan is read in subject_ras
            return
        self._keep_forget_underlay()
        self._ul_note = self._keep_file_note(src, "underlay")  # before the file is read
        self._ul_file = str(src)
        self._ul_choice = (-1, 0)
        self._underlay = None
        self._ul_job = None
        self._ul_grid = None
        self._ul_cursor = None
        self._ul_warning = None
        self._emit_viewer_event("underlay_changed", scan_id=None, reco_id=None, path=str(src))
        self._request_underlay()
        self._refresh_space_lock()
        self._render_viewer_views()

    def clear_underlay(self) -> None:
        """Back to no underlay (the scan is drawn alone)."""
        self._keep_forget_underlay()
        self._reset_underlay(render=True)

    def _reset_underlay(self, *, render: bool = False) -> None:
        had = self._ul_choice is not None
        self._ul_visible = True
        self._ul_note = None
        self._ul_file = None
        self._ul_choice = None
        self._underlay = None
        self._ul_job = None
        self._ul_job_key = None
        self._ul_grid = None
        self._ul_cursor = None
        self._ul_cursor_key = None
        self._ul_warning = None
        self._ul_style.window = None
        if had:
            self._emit_viewer_event("underlay_changed", scan_id=None, reco_id=None)
            self._refresh_space_lock()
        if had and render:
            self._render_viewer_views()

    def set_underlay_style(self, *, cmap: Optional[str] = None, alpha: Optional[float] = None,
                           smooth: Optional[bool] = None) -> None:
        """Colormap, opacity (0..1) and linear sampling of the scan drawn over the underlay."""
        fields: dict = {}
        if cmap is not None:
            fields["cmap"] = cmap
        if alpha is not None:
            fields["alpha"] = alpha
        if smooth is not None:
            fields["interpolation"] = "linear" if smooth else "nearest"
        self.set_display_style("underlay", **fields)

    def set_underlay_window(self, window: Optional[tuple]) -> None:
        """The underlay's own window ``(vmin, vmax)``; None = Auto."""
        self.set_display_style("underlay", window=window)

    # ----- GUI callbacks -----

    def viewer_underlay_state(self) -> dict:
        opts = self.underlay_options()
        labels = [UNDERLAY_NONE] + [o["label"] for o in opts]
        selected = UNDERLAY_NONE
        if self._ul_file is not None:
            selected = f"File: {_basename(self._ul_file)}"
        elif self._ul_choice is not None:
            for o in opts:
                if (o["scan_id"], o["reco_id"]) == self._ul_choice:
                    selected = o["label"]
        return {"options": labels, "selected": selected, "cmap": self._ul_cmap,
                "alpha": float(self._ul_alpha), "smooth": bool(self._ul_smooth)}

    def on_use_as_underlay(self, scan_id: int, reco_id: int = 1) -> None:
        """Scan list right-click: use this scan/reco as the underlay (one at most; replaces the previous)."""
        try:
            self.set_underlay(scan_id, reco_id)
        except ValueError as exc:
            if self._view is not None:
                self._view.set_status(f"Underlay: {exc}")

    def on_viewer_underlay_nifti(self, path: Any) -> None:
        try:
            self.set_underlay_file(path)
        except ValueError as exc:
            if self._view is not None:
                self._view.set_status(f"Underlay: {exc}")

    def on_viewer_layer_add_scan(self, scan_id: int, reco_id: int = 1) -> None:
        try:
            self.add_scan_layer(scan_id, reco_id)
        except ValueError as exc:
            if self._view is not None:
                self._view.set_status(f"Image layer: {exc}")

    def on_viewer_layer_add_nifti(self, path: Any) -> None:
        try:
            self.add_nifti_layer(path)
        except Exception as exc:
            if self._view is not None:
                self._view.set_status(f"Image layer: {exc}")

    def on_viewer_underlay_select(self, label: str) -> None:
        if label == UNDERLAY_NONE:
            self.clear_underlay()
            return
        for o in self.underlay_options():
            if o["label"] == label:
                try:
                    self.set_underlay(o["scan_id"], o["reco_id"])
                except ValueError as exc:
                    if self._view is not None:
                        self._view.set_status(f"Underlay: {exc}")
                return

    def on_viewer_underlay_style(self, cmap: str, alpha: float, smooth: bool) -> None:
        try:
            self.set_underlay_style(cmap=cmap, alpha=alpha, smooth=smooth)
        except ValueError as exc:
            if self._view is not None:
                self._view.set_status(f"Underlay: {exc}")

    # ----- loading -----

    def _underlay_space_key(self) -> tuple:
        v = self.state.viewer
        subject = v.space == "subject_ras"
        return (str(v.space), v.subject_type if subject else None, v.subject_pose if subject else None)

    def _underlay_frames(self, sid: int, rid: int) -> int:
        try:
            scan = self.dataset.get_scan(int(sid))
            info = getattr(scan, "image_info", {}).get(int(rid)) if scan is not None else None
            if isinstance(info, dict) and info.get("num_cycles") is not None:
                return max(int(info.get("num_cycles") or 1), 1)
        except Exception:
            pass
        return 1

    def _load_nifti_volume(self, path: str) -> tuple:
        """``(data, affine)`` of a NIfTI file as stored (float data, 3D or 4D)."""
        from brkraw_viewer.core import niftiinfo

        return niftiinfo.load_volume(path)  # world affine: sform when sform_code > 0, else qform

    def _request_underlay(self) -> None:
        if self._ul_file is not None:
            try:
                raw, affine = self._load_nifti_volume(self._ul_file)
            except Exception as exc:
                self._reset_underlay(render=True)
                if self._view is not None:
                    self._view.set_status(f"Underlay failed: {exc}")
                return
            self._install_underlay(raw, affine)
            return
        if self._ul_choice is None or self.state.dataset.path is None:
            return
        sid, rid = self._ul_choice
        self._ul_seq = int(self._ul_seq) + 1
        job_id = f"underlay-{dt.datetime.now().timestamp()}-{self._ul_seq}"
        key = self._underlay_space_key()
        self._ul_job, self._ul_job_key = job_id, key
        req = self._scan_load_request(job_id, sid, rid)
        if self._view is not None:
            self._view.set_status(f"Loading underlay S{sid} R{rid}...")
        self._worker.submit(req)

    def _scan_load_request(self, job_id: str, sid: int, rid: int) -> LoadVolumeRequest:
        """The worker request for the first frame of a scan (no hook), like the underlay."""
        v = self.state.viewer
        first_frame_only = self._underlay_frames(sid, rid) > 1
        keep = [self._memory_key()]
        if (str(self.state.dataset.path), int(sid), int(rid)) not in keep:
            keep.append((str(self.state.dataset.path), int(sid), int(rid)))
        return LoadVolumeRequest(
            job_id=job_id,
            path=str(self.state.dataset.path),
            scan_id=int(sid),
            reco_id=int(rid),
            frame_start=0 if first_frame_only else None,
            frame_count=1 if first_frame_only else None,
            hook_name=None,
            hook_args=None,
            slicepack_index=0,
            space=v.space,
            subject_type=v.subject_type if v.space == "subject_ras" else None,
            subject_pose=v.subject_pose if v.space == "subject_ras" else None,
            memory_limit_bytes=0,
            memory_confirmed=True,
            keep=tuple(keep),
        )

    # ----- image layers from scans and NIfTI files (the Layers "+" menu) -----

    def add_scan_layer(self, scan_id: int, reco_id: int = 1) -> None:
        """Load scan ``scan_id`` / reco ``reco_id`` (first frame) and add it as an image layer when it arrives."""
        if self.state.dataset.path is None:
            raise ValueError("image layer: got no open dataset, expected an open dataset")
        if self._layers.base is None:
            raise ValueError("load a scan before adding layers")
        sid, rid = int(scan_id), int(reco_id)
        opts = [(o["scan_id"], o["reco_id"]) for o in self.underlay_options()]
        if (sid, rid) not in opts:
            raise ValueError(f"scan_id, reco_id: got {(sid, rid)}, expected one of {opts}")
        self._ul_seq = int(self._ul_seq) + 1
        job_id = f"scanlayer-{dt.datetime.now().timestamp()}-{self._ul_seq}"
        if self._sl_jobs is None:
            self._sl_jobs = {}
        name = f"S{sid} R{rid} {self._scan_protocol(sid)}".rstrip()
        self._sl_jobs[job_id] = (sid, rid, name, self._orientation())
        if self._view is not None:
            self._view.set_status(self._loading_image_layer_text(sid, rid))
        self._worker.submit(self._scan_load_request(job_id, sid, rid))

    def _on_scan_layer_result(self, result: Any) -> None:
        info = (self._sl_jobs or {}).pop(result.job_id, None)
        if info is None:
            if result.shm_name is not None:
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            return
        name = info[2]
        try:
            data, disp, partial, shape = self._scan_layer_volume(result, info[0], info[1])
            stack = self._layer_turn_from or self._orientation()
            if info[3] != stack:  # turned since it was asked for: into the orientation the layers are in
                try:
                    space = str(self.state.viewer.space)
                    disp = self._scan_affine(space, stack) @ np.linalg.inv(self._scan_affine(space, info[3])) @ disp
                except Exception:
                    logger.debug("No transform for the orientation of the image layer", exc_info=True)
            note = {"type": "scan", "scan": int(info[0]), "reco": int(info[1]), "shape": list(shape)}
            if self._park is not None:  # asked for on the scan that waits now: it waits with it
                lid = self._add_parked_layer(data, disp, name, partial)
                self._park["state"]["dicts"].setdefault("_layer_source", {})[lid] = note
                self._keep_mark()
                self._say_image_layer_loaded(info)
                return
            lid = self._add_array_layer(data, disp, name=name, kind="image")
            self._keep_note_source(lid, note)
            if partial:
                self.__dict__.setdefault("_layer_partial", set()).add(lid)
                self._render_viewer_views()
            self._say_image_layer_loaded(info)
        except ValueError as exc:
            if self._view is not None:
                self._view.set_status(f"Image layer failed: {exc}")

    @staticmethod
    def _loading_image_layer_text(sid: int, rid: int) -> str:
        return f"Loading image layer S{sid} R{rid}..."

    def _say_image_layer_loaded(self, info: tuple) -> None:
        """The status line of the layer's loading says that it is loaded; a later message stays."""
        if self._view is None:
            return
        read = getattr(self._view, "status_text", None)
        if callable(read) and read() != self._loading_image_layer_text(info[0], info[1]):
            return
        self._view.set_status(f"Image layer loaded: {info[2]}.")

    def _scan_layer_volume(self, result: Any, sid: int, rid: int) -> tuple:
        """``(data, affine, partial, shape of the scan)`` of the worker's answer for the image layer of a scan;
        its shared memory is freed. ValueError when there is no 3D data."""
        if result.error or result.needs_confirm or result.shm_name is None:
            msg = result.error or ("over the memory limit" if result.needs_confirm else "empty result")
            if result.shm_name is not None:
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            raise ValueError(msg)
        try:
            from ..workers.shm import map_shared_array

            raw = np.array(map_shared_array(result.shm_name, result.shape, result.dtype))  # own copy
        except Exception as exc:
            release_shared_array(result.shm_name)
            self._send_release([result.shm_name])
            raise ValueError(str(exc)) from exc
        self._send_release([result.shm_name])
        vol = raw
        if vol.ndim < 3:
            raise ValueError("the scan has no 3D data")
        if vol.ndim > 3:
            vol = vol[(slice(None),) * 3 + (0,) * (vol.ndim - 3)]
        try:
            raw_aff = np.asarray(result.affine, dtype=float) if result.affine is not None else np.eye(4)
            data, _ = reorient_to_ras(vol, raw_aff)
            disp = ras_display_affine(raw_aff, vol.shape[:3])
        except Exception:
            data, disp = vol, np.eye(4)
        partial = raw.size > vol.size or self._underlay_frames(sid, rid) > 1
        return np.asarray(data), np.asarray(disp, dtype=float), partial, tuple(int(n) for n in raw.shape[:3])

    def add_nifti_layer(self, path: Any) -> str:
        """Add a NIfTI file (.nii, .nii.gz) as an image layer on its own affine; returns the layer id."""
        from pathlib import Path

        src = Path(str(path))
        if not (src.name.endswith(".nii.gz") or src.name.endswith(".nii")):
            raise ValueError(f"path: got {src.name!r}, expected a name ending in .nii or .nii.gz")
        if not src.is_file():
            raise ValueError(f"path: got {str(src)!r}, expected an existing file")
        self._require_base()
        note = self._keep_file_note(src, "image")  # the file as it is when it is read
        data, affine = self._load_nifti_volume(str(src))
        return self._add_nifti_array(data, affine, src.name.split(".")[0], "image", note=note)

    def _refresh_underlay(self) -> None:
        """Called before the shown scan is requested: reload the underlay when the space changed."""
        if self._ul_choice is None:
            return
        if self.state.dataset.path is None and self._ul_file is None:
            self._reset_underlay()
            return
        key = self._underlay_space_key()
        if self._underlay is not None:
            if self._underlay["space_key"] != key:
                self._underlay = None
                self._ul_grid = None
                self._ul_cursor = None
                self._request_underlay()
        elif self._ul_file is None and (self._ul_job is None or self._ul_job_key != key):
            self._request_underlay()

    def _on_underlay_result(self, result: Any) -> None:
        if result.job_id != self._ul_job:
            if result.shm_name is not None:
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            return
        self._ul_job = None
        if result.error or result.needs_confirm or result.shm_name is None:
            msg = result.error or ("over the memory limit" if result.needs_confirm else "empty result")
            if result.shm_name is not None:
                release_shared_array(result.shm_name)
                self._send_release([result.shm_name])
            self._keep_underlay_result(None)
            self._reset_underlay(render=True)
            if self._view is not None:
                self._view.set_status(f"Underlay failed: {msg}")
            return
        try:
            from ..workers.shm import map_shared_array

            raw = np.array(map_shared_array(result.shm_name, result.shape, result.dtype))  # own copy
        except Exception as exc:
            release_shared_array(result.shm_name)
            self._send_release([result.shm_name])
            self._keep_underlay_result(None)
            self._reset_underlay(render=True)
            if self._view is not None:
                self._view.set_status(f"Underlay failed: {exc}")
            return
        self._send_release([result.shm_name])
        if not self._keep_underlay_result(raw.shape[:3]):  # a kept underlay whose scan has changed
            self._reset_underlay(render=True)
            return
        self._install_underlay(raw, result.affine)

    def _install_underlay(self, raw: Any, affine: Any) -> None:
        """Keep the first 3D frame of ``raw``, reoriented like the shown scan, as the underlay."""
        vol = np.asarray(raw)
        loaded = vol.size
        if vol.ndim < 3:
            self._reset_underlay(render=True)
            if self._view is not None:
                self._view.set_status("Underlay failed: the scan has no 3D data")
            return
        if vol.ndim > 3:
            vol = vol[(slice(None),) * 3 + (0,) * (vol.ndim - 3)]
        try:
            raw_aff = np.asarray(affine, dtype=float) if affine is not None else np.eye(4)
            data, _ = reorient_to_ras(vol, raw_aff)
            disp = ras_display_affine(raw_aff, vol.shape[:3])
        except Exception:
            raw_aff, data, disp = np.eye(4), vol, np.eye(4)
        self._underlay = {
            "data": np.asarray(data),
            "affine": np.asarray(disp, dtype=float),
            "raw_affine": raw_aff,
            "space_key": self._underlay_space_key(),
            "window": default_window(np.asarray(data)),
            "partial": bool(loaded > np.asarray(data).size or (
                self._ul_file is None and self._ul_choice is not None and self._underlay_frames(*self._ul_choice) > 1
            )),
        }
        self._ul_cursor = None
        self._ul_job_key = None
        self._take_pending_underlay_window(self._underlay["data"])
        if self._view is not None:
            self._view.set_status("Underlay loaded.")
        self._render_viewer_views()

    # ----- drawing -----

    def _underlay_usable(self) -> bool:
        return (
            self._underlay is not None
            and self._ul_choice is not None
            and self._underlay["space_key"] == self._underlay_space_key()
        )

    def _underlay_cursor(self, render: Grid, shown: Grid, indices: tuple) -> tuple:
        key = (render.shape, render.affine.tobytes(), tuple(int(i) for i in indices))
        if self._ul_cursor is not None and self._ul_cursor_key == key:
            return self._ul_cursor
        cur = _ul.view_index_of(shown.affine, indices, render.affine, render.shape)
        self._ul_cursor, self._ul_cursor_key = cur, key
        return cur

    def _underlay_warning(self, under: Grid, shown: Grid) -> Optional[str]:
        if not _ul.overlaps(under, shown):
            return "underlay and scan do not overlap in world space"
        try:
            import nibabel as nib

            a = nib.aff2axcodes(np.asarray(self._viewer_raw_affine, dtype=float))
            b = nib.aff2axcodes(np.asarray(self._underlay["raw_affine"], dtype=float))
            if tuple(a) != tuple(b):
                return f"underlay and scan orientation codes differ ({''.join(b)} vs {''.join(a)})"
        except Exception:
            pass
        return None

    def _underlay_render(self, *, data: np.ndarray, rgb_on: bool, window: Optional[tuple], indices: tuple) -> Optional[dict]:
        """Everything the view needs with an underlay shown, or None (draw the scan alone)."""
        from .viewer import _lut

        shown = self._display_grid()
        ul = self._underlay
        if shown is None or ul is None:
            return None
        under = Grid(tuple(ul["data"].shape[:3]), ul["affine"], shown.space)
        render, n = _ul.render_grid(under, shown)
        self._ul_grid, self._ul_n = render, n
        self._ul_warning = self._underlay_warning(under, shown)
        cur = self._underlay_cursor(render, shown, indices)
        udata = ul["data"]
        uwin = self._ul_window or ul["window"]
        matrix = grid_matrix(render, shown)
        interp = "linear" if self._ul_smooth else "nearest"
        views: dict = {}
        overlay: dict = {}
        white = self.viewer_background() == "white"
        for name, axis, transpose in _PLANES:
            index = cur[axis]
            base = _ul.underlay_plane(udata, n, axis, index)
            if not self._ul_visible:
                base = np.zeros_like(base, dtype=float)
            views[name] = base.T if transpose else base
            if white:  # the underlay is the bottom picture: gray_r, white outside the data
                views[name] = inverted_gray(views[name], uwin, bool(self._ul_visible))
            if rgb_on:
                chans = []
                for c in range(int(data.shape[3])):
                    ch = sample_slice(data[:, :, :, c], matrix, render.shape, axis, index, interpolation=interp, fill=np.nan)
                    chans.append(ch.T if transpose else ch)
                overlay[name] = rgb_rgba(np.stack(chans, axis=-1), alpha=float(self._ul_alpha))
            else:
                saved_labels = colormaps.is_labels(self._ul_cmap)
                vals = sample_slice(data, matrix, render.shape, axis, index,
                                    interpolation="nearest" if saved_labels else interp, fill=np.nan)
                vals = vals.T if transpose else vals
                lo, hi = window if window is not None else default_window(data)
                if saved_labels:
                    overlay[name] = self._saved_labels_rgba(
                        self._ul_cmap, "base", self._viewer_volume, vals, alpha=float(self._ul_alpha))
                elif self._ul_cmap == LABELS_CMAP:
                    overlay[name] = labels_rgba(vals, alpha=float(self._ul_alpha))
                else:
                    st = self._ul_style
                    if st.negative:
                        overlay[name] = signed_rgba(vals, lut=_lut(st.cmap), vmin=lo, vmax=hi, negative=True,
                                                    neg_lut=_lut(st.neg_cmap), neg_window=st.neg_window,
                                                    alpha=float(self._ul_alpha))
                    else:  # the shown scan never loses its negative values
                        overlay[name] = layer_rgba(vals, lut=_lut(st.cmap), vmin=lo, vmax=hi,
                                                   alpha=float(self._ul_alpha))
        res = tuple(float(np.linalg.norm(render.affine[:3, k])) for k in range(3))
        rx, ry, rz = res
        return {
            "grid": render,
            "shape": tuple(int(s) for s in render.shape),
            "cursor": tuple(int(i) for i in cur),
            "views": views,
            "overlay": overlay,
            "window": (float(uwin[0]), float(uwin[1])),
            "res3": res,
            "res": {"xy": (ry, rx), "xz": (rz, rx), "zy": (ry, rz)},
            "crosshair": {"xy": (cur[1], cur[0]), "xz": (cur[2], cur[0]), "zy": (cur[1], cur[2])},
        }

    # ----- input in view (render) pixels -----

    def _ul_active(self) -> bool:
        return self._underlay_usable() and self._ul_grid is not None and self._ul_cursor is not None

    def _ul_set_cursor(self, vc: Any) -> None:
        render, shown = self._ul_grid, self._display_grid()
        if render is None or shown is None:
            return
        vc = tuple(min(max(int(vc[k]), 0), int(render.shape[k]) - 1) for k in range(3))
        idx = _ul.shown_index_of(render.affine, vc, shown.affine, shown.shape)
        st = self.state.viewer
        st.x_index, st.y_index, st.z_index = idx
        self._ul_cursor = vc
        self._ul_cursor_key = (render.shape, render.affine.tobytes(), idx)

    def _ul_axis(self, axis: str, value: int) -> None:
        ai = "xyz".index(axis)
        vc = list(self._ul_cursor)
        cur = vc[ai]
        value = int(value)
        if abs(value - cur) == 1:  # a step moves by one underlay slice, not by one render pixel
            n = int(self._ul_n[ai])
            u = cur // n + (1 if value > cur else -1)
            value = u * n + n // 2
        vc[ai] = value
        self._ul_set_cursor(vc)

    def _ul_jump(self, x: int, y: int, z: int) -> None:
        self._ul_set_cursor((x, y, z))

    def _ul_plane_point(self, plane: str, row: int, col: int) -> None:
        vc = list(self._ul_cursor)
        if plane == "xy":
            vc[1], vc[0] = int(row), int(col)
        elif plane == "xz":
            vc[2], vc[0] = int(row), int(col)
        elif plane == "zy":
            vc[1], vc[2] = int(row), int(col)
        self._ul_set_cursor(vc)

    def set_crosshair_data(self, x: int, y: int, z: int) -> None:
        """Move the crosshair to voxel (x, y, z) of the SHOWN scan (API path; any underlay follows)."""
        if self._ul_active():
            shown = self._display_grid()
            before = (self.state.viewer.x_index, self.state.viewer.y_index, self.state.viewer.z_index)
            st = self.state.viewer
            st.x_index, st.y_index, st.z_index = int(x), int(y), int(z)
            if shown is not None:
                cur = _ul.view_index_of(shown.affine, (x, y, z), self._ul_grid.affine, self._ul_grid.shape)
                self._ul_cursor = cur
                self._ul_cursor_key = (self._ul_grid.shape, self._ul_grid.affine.tobytes(), (int(x), int(y), int(z)))
            self._render_viewer_views()
            self._emit_crosshair(before)
            return
        self.on_viewer_jump(int(x), int(y), int(z))

    # ----- ROIs drawn on the underlay -----

    def _set_roi_from_view(self, shape: str, geometry: Any, axis: int, thickness: int = 1) -> str:
        """A ROI drawn in render pixels: it measures the shown scan's voxels whose centers fall inside."""
        render, shown = self._ul_grid, self._display_grid()
        if render is None or shown is None or self._ul_cursor is None:
            raise ValueError("No image loaded.")
        axis = int(axis)
        vi = int(self._ul_cursor[axis])
        mask, geom_s, axis_s, index_s = _ul.roi_mask_from_view(
            shape, geometry, axis, vi, render.affine, shown.affine, shown.shape, render.shape
        )
        view = (str(shape), tuple(float(g) for g in geometry), axis, vi, render.shape, render.affine.tobytes())
        return self._add_roi(shape, geom_s, axis_s, index_s, mask, view=view, thickness=thickness)

    def _underlay_outline(self, roi: dict) -> Optional[tuple]:
        """``(shape, geometry, axis)`` of a ROI in render pixels, or None when it cannot be placed."""
        render, shown = self._ul_grid, self._display_grid()
        if render is None or shown is None:
            return None
        view = roi.get("view")
        if view is not None and view[4] == render.shape and view[5] == render.affine.tobytes():
            return view[0], view[1], view[2]
        try:
            geom, axis, _index = _ul.map_roi_geometry(
                roi["shape"], roi["geometry"], roi["axis"], roi["index"],
                display_to_layer_matrix(shown.affine, render.affine),
            )
        except ValueError:
            return None
        return roi["shape"], geom, axis
