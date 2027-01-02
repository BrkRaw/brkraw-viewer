"""Underlay of the Viewer tab: an image of another scan shown below the functional scan (display only).

``UnderlayMixin`` is a base of ``ViewerController``. The underlay is loaded by the worker like a scan
(first frame, no hook) and held here, reoriented like the shown scan. While one is shown:

- the views are planes of the *render grid* R (the underlay's grid, cut finer where the shown scan is
  finer); the underlay and the scan drawn over it each use their own display style.
  The crosshair samples the saved point, other pixels sample their centers;
- the crosshair is kept in fractional raw underlay voxels and drawn in R (``_ul_cursor``);
  ``state.viewer.*_index`` stays the bounded index of the voxel of the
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
from brkraw_viewer.core.layers import DisplayStyle
from brkraw_viewer.core import colormaps
from brkraw_viewer.core.colormaps import LABELS_CMAP, labels_rgba
from brkraw_viewer.core.composite import composite_over, layer_rgba, rgb_rgba, signed_rgba
from brkraw_viewer.core.resample import (
    Grid, display_to_layer_matrix, grid_matrix, map_indices, sample_linear, sample_slice,
)
from brkraw_viewer.core.window import default_window
from brkraw_viewer.utils.orientation import ras_display_affine, reorient_to_ras

from ..workers.protocol import LoadVolumeRequest
from ..workers.shm import release_shared_array
from .overlays_api import plane_shape

logger = logging.getLogger(__name__)

UNDERLAY_NONE = "none"
DEFAULT_SCAN_ALPHA_OVER_UNDERLAY = 0.6
OUTSIDE_SCAN = "The scan does not cover this place."


def _basename(path: str) -> str:
    return str(path).replace("\\", "/").rsplit("/", 1)[-1]


UNDERLAY_ROW_ID = "__underlay__"  # id of the underlay row in the Layers list
#: (plane name, axis, True when the sampled slice is transposed for display)
_PLANES = (("xy", 2, True), ("xz", 1, True), ("zy", 0, False))


class UnderlayMixin:
    # class-level defaults: code paths work on instances built without __init__
    _underlay: Optional[dict] = None  # loaded underlay: data (3D, RAS display), affine, raw_affine, space_key, window
    _ul_source: Optional[tuple] = None  # (scan_id, reco_id) chosen, loaded or not; (-1, 0) for a NIfTI file
    _scan_alpha_before_underlay: Optional[float] = None
    _scan_alpha_over_underlay: float = DEFAULT_SCAN_ALPHA_OVER_UNDERLAY
    _ul_file: Optional[str] = None  # path of a NIfTI file used as the underlay (else None)
    _ul_note: Optional[dict] = None  # where the underlay came from (keeping.py)
    _sl_jobs: Optional[dict] = None  # job id -> (scan_id, reco_id, name) of image layers being loaded from scans
    _ul_job: Optional[str] = None
    _ul_job_key: Optional[tuple] = None
    _ul_seq: int = 0
    _ul_visible: bool = True  # the underlay row's check box
    _ul_grid: Optional[Grid] = None  # render grid of the last draw
    _ul_n: tuple = (1, 1, 1)
    _ul_cursor: Optional[tuple] = None
    _ul_cursor_key: Optional[tuple] = None  # fractional raw voxel, also saved/restored by registration
    _ul_scan_pick: Optional[tuple] = None  # explicit scan voxel beyond the underlay
    _ul_problem: str = ""  # outside the shown scan, or the underlay could not be drawn
    _ul_hidden_at: Optional[tuple] = None  # (image, voxel) of the last draw with the underlay unchecked
    _ul_warning: Optional[str] = None
    _ul_said: str = ""  # the last line about loading the underlay

    @property
    def _ul_choice(self) -> Optional[tuple]:
        return self._ul_source

    @_ul_choice.setter
    def _ul_choice(self, choice: Optional[tuple]) -> None:
        # Follow the choice (including restored work), not individual loads or replacements.
        if self._ul_source is None and choice is not None:
            self._scan_alpha_before_underlay = self.state.viewer.style.alpha
            self.state.viewer.style.update(alpha=self._scan_alpha_over_underlay)
        elif choice is None and self._scan_alpha_before_underlay is not None:
            self.state.viewer.style.update(alpha=self._scan_alpha_before_underlay)
            self._scan_alpha_before_underlay = None
        self._ul_source = choice

    def _scan_alphas(self) -> tuple[float, float]:
        """Scan opacity alone and over an underlay, including live changes to the slider."""
        before = self._scan_alpha_before_underlay
        current = float(self.state.viewer.style.alpha)
        if before is None:
            return current, self._scan_alpha_over_underlay
        return float(before), current

    def _restore_scan_alphas(self, alone: float, over: float) -> None:
        """Apply the opacity for the present choice and keep the other for a change of choice."""
        if self._ul_choice is None:
            self.state.viewer.style.update(alpha=alone)
            self._scan_alpha_over_underlay = over
        else:
            self._scan_alpha_before_underlay = alone
            self.state.viewer.style.update(alpha=over)

    @property
    def _ul_style(self) -> DisplayStyle:
        st = self.__dict__.get("_ul_style_obj")
        if st is None:
            st = DisplayStyle(interpolation="nearest")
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
        self._ul_cursor_key = None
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
        self._ul_cursor_key = None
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
        said, self._ul_said, self._laid_said = self._ul_problem or self._ul_said, "", ""
        self._reset_underlay(render=True)
        read = getattr(self._view, "status_text", None)
        if said and self._view is not None and (not callable(read) or str(read()).endswith(said)):
            self._view.set_status("Underlay removed.")

    def _reset_underlay(self, *, render: bool = False) -> None:
        had = self._ul_choice is not None
        if self._draw_on == UNDERLAY_ROW_ID:
            self._draw_on = "base"
        if self._paint_row == UNDERLAY_ROW_ID:
            self._paint_row = None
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
        self._ul_scan_pick = None
        self._ul_hidden_at = None
        self._ul_warning = None
        self._ul_problem = ""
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
        self.set_display_style("base", **fields)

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
            self.set_display_style("underlay", cmap=cmap, alpha=alpha,
                                   interpolation="linear" if smooth else "nearest")
        except ValueError as exc:
            if self._view is not None:
                self._view.set_status(f"Underlay: {exc}")

    # ----- loading -----

    def _underlay_space_key(self) -> tuple:
        v = self.state.viewer
        subject = v.space == "subject_ras"
        return (str(v.space), v.subject_type if subject else None, v.subject_pose if subject else None)

    def _underlay_load_key(self) -> tuple:
        """A study scan is read with the view flips. Files have their own placement in this Space."""
        space = self._underlay_space_key()
        return space if self._ul_file is not None else (*space, *self._orientation()[2:])

    def _can_share_underlay(self) -> bool:
        """A shown file can share a loaded underlay or a pending scan or kept file in its Space."""
        if self._underlay is not None:  # unchecked too: it keeps its place
            return self._underlay_loaded()
        if self._ul_choice is None:
            return False
        if self._ul_file is not None:
            study = self._keep
            return (study is not None and self._ul_note is not None and study.underlay_wait is self._ul_note
                    and study.underlay_key == self._underlay_space_key())
        return self._ul_job is not None and self._ul_job_key == self._underlay_load_key()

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
        key = self._underlay_load_key()
        self._ul_job, self._ul_job_key = job_id, key
        req = self._scan_load_request(job_id, sid, rid, flips=key[3:])
        self._ul_said = f"Loading underlay S{sid} R{rid}..."
        self._set_scan_status(self._ul_said)
        self._worker.submit(req)

    def _scan_load_request(self, job_id: str, sid: int, rid: int, *,
                           flips: tuple = (False, False, False)) -> LoadVolumeRequest:
        """Request the first frame without a hook. Only the underlay requests the view flips."""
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
            flip_x=flips[0],
            flip_y=flips[1],
            flip_z=flips[2],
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
        """Add a NIfTI file (.nii, .nii.gz) as an image layer on its own affine, or on the scan whose grid it has;
        returns the layer id."""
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
        """Refresh on a scan request or a flip of the held scan. Reuse a study frame for flips alone."""
        if self._ul_choice is None:
            return
        if self.state.dataset.path is None and self._ul_file is None:
            self._reset_underlay()
            return
        key = self._underlay_load_key()
        if self._underlay is not None:
            if self._ul_file is not None:
                self._underlay_follow(self._underlay, self._ul_note)
            elif self._underlay["space_key"] != key and self._underlay["space_key"][:3] == key[:3]:
                self._flip_scan_underlay(key)
            if self._ul_file is not None and self._underlay["space_key"][0] == key[0]:
                self._underlay["space_key"] = key  # a file of another grid lies where it lay
            elif self._underlay["space_key"] != key:
                self._underlay = None
                self._ul_grid = None
                self._ul_cursor = None
                self._request_underlay()
        elif self._ul_file is None and (self._ul_job is None or self._ul_job_key != key):
            self._request_underlay()

    def _flip_scan_underlay(self, key: tuple) -> None:
        """Reorient the held first frame with the affine its worker would use, keeping the raw cursor."""
        ul = self._underlay
        try:
            raw_affine = self._scan_affine(key[0], key[1:], (*self._ul_choice, 0), hook=False)
            data, affine = reorient_to_ras(ul["raw"], raw_affine)
        except Exception:
            # Leave the old key in place so the worker is asked again.
            logger.debug("Cannot flip the held underlay", exc_info=True)
            return
        ul.update(data=data, affine=affine, raw_affine=raw_affine, space_key=key)
        self._ul_grid = self._ul_cursor = None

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

    def _underlay_place(self, shape: tuple, affine: Any) -> tuple:
        """``(affine, laid, what to say)`` of the file used as the underlay. ``laid``: (scan, reco, slice pack) and
        orientation when it lies on a scan by its voxels, else None. The note keeps that place; a file kept
        before notes had it stays where its own affine puts it, and follows only when that is on the scan."""
        note, orient = self._ul_note, self._orientation()
        own = np.asarray(affine, dtype=float)
        laid = self._lay_on_scan(shape, own, orient)
        kept = None if note is None else note.get("affine")
        if note is not None and note.get("restored") and kept is None and self._laid_text(own, laid, shape):
            laid = None
        if note is not None:
            note.pop("restored", None)
        if laid is None:
            if kept is None:
                return own, None, "Underlay loaded."
            ds = self.state.dataset
            laid = (np.array(kept, dtype=float),
                    (ds.selected_scan_id, ds.selected_reco_id, int(self.state.viewer.slicepack_index or 0)))
        if note is not None and (kept is None or not np.allclose(kept, laid[0], rtol=0.0, atol=1e-6)):
            note["affine"] = laid[0].tolist()
        return laid[0], (laid[1], orient), self._laid_text(own, laid, shape) or "Underlay loaded."

    def _underlay_follow(self, ul: Optional[dict], note: Optional[dict], again: bool = False) -> None:
        """An underlay file that lies on a scan goes with a change of type, pose or flips; its voxels stay.
        After a selection its place is asked anew from its own grid, as at loading; ``again``: also when it
        was asked before the volume of the selection was there."""
        at, was = (ul or {}).get("laid") or (None, None)
        now = self._orientation()
        if ul is None or at is None or (was == now and not again) or self.state.viewer.space != "subject_ras":
            return
        laid = self._lay_on_scan(*ul["own"], now) if self._turn_by_selection else None
        try:
            if laid is not None:
                link, at = laid[0] @ np.linalg.inv(ul["raw_affine"]), laid[1]
            else:
                link = (self._scan_affine("subject_ras", now, at)
                        @ np.linalg.inv(self._scan_affine("subject_ras", was, at)))
            if was == now and np.allclose(link, np.eye(4), rtol=0.0, atol=1e-9):
                ul["laid"] = (at, now)
                return
            affine = link @ ul["affine"]
            data, _ = reorient_to_ras(ul["data"], affine)
            place = ras_display_affine(affine, ul["data"].shape[:3])
        except Exception:
            logger.debug("No transform of the underlay for the new orientation", exc_info=True)
            return
        ul.update(data=np.asarray(data), affine=place, raw_affine=link @ ul["raw_affine"], laid=(at, now),
                  space_key=self._underlay_space_key())
        if note is not None and note.get("affine") is not None:
            note["affine"] = ul["raw_affine"].tolist()
        self._ul_grid = None
        self._ul_cursor = None

    def _install_underlay(self, raw: Any, affine: Any) -> None:
        """Keep the first 3D frame of ``raw``, reoriented like the shown scan, as the underlay."""
        if self._underlay is not None:  # replacement, not a reload into another Space
            self._ul_cursor_key = None
        vol = np.asarray(raw)
        loaded = vol.size
        if vol.ndim < 3:
            self._reset_underlay(render=True)
            if self._view is not None:
                self._view.set_status("Underlay failed: the scan has no 3D data")
            return
        if vol.ndim > 3:
            vol = vol[(slice(None),) * 3 + (0,) * (vol.ndim - 3)]
        laid, self._ul_said = None, "Underlay loaded."
        own = None
        if self._ul_file is not None:
            own = (tuple(int(n) for n in vol.shape[:3]), np.array(affine, dtype=float))
            affine, laid, self._ul_said = self._underlay_place(vol.shape[:3], affine)
        try:
            raw_aff = np.asarray(affine, dtype=float) if affine is not None else np.eye(4)
            data, _ = reorient_to_ras(vol, raw_aff)
            disp = ras_display_affine(raw_aff, vol.shape[:3])
        except Exception:
            raw_aff, data, disp, laid = np.eye(4), vol, np.eye(4), None
        self._underlay = {
            "raw": vol,  # the display array is a view of this frame
            "data": np.asarray(data),
            "affine": np.asarray(disp, dtype=float),
            "raw_affine": raw_aff,
            "space_key": self._underlay_load_key(),
            "laid": laid,
            "own": own,
            "window": default_window(np.asarray(data)),
            "partial": bool(loaded > np.asarray(data).size or (
                self._ul_file is None and self._ul_choice is not None and self._underlay_frames(*self._ul_choice) > 1
            )),
        }
        self._ul_grid = None
        self._ul_cursor = None
        self._ul_job_key = None
        self._take_pending_underlay_window(self._underlay["data"])
        self._set_scan_status(self._ul_said)
        if laid is not None and self._ul_said != "Underlay loaded." and not self._space_ready():
            self._laid_said = self._ul_said  # the scan is on its way in this Space: said after it too
        self._render_viewer_views()

    # ----- drawing -----

    def _underlay_loaded(self) -> bool:
        """A row in Layers, including an unchecked one."""
        return (
            self._underlay is not None
            and self._ul_choice is not None
            and self._underlay["space_key"] == self._underlay_load_key()
        )

    def _ul_remember(self, render: Grid, cursor: tuple, *, moved: Optional[set[int]] = None) -> None:
        """Save just the moved render axes, or a whole point for initial placement and clipped picks."""
        to_raw = display_to_layer_matrix(render.affine, self._underlay["raw_affine"])
        if moved is None or self._ul_cursor_key is None:
            raw = map_indices(to_raw, cursor)
        else:
            point = self._ul_point_in(render.affine)
            for axis in moved:
                point[axis] = cursor[axis]
            raw = map_indices(to_raw, point)
            # R only permutes, flips and subdivides raw axes. Avoid round-trip error on fixed axes.
            for axis in set(range(3)) - moved:
                k = np.argmax(np.abs(to_raw[:3, axis]))
                raw[k] = self._ul_cursor_key[k]
        self._ul_cursor_key = tuple(raw)
        self._ul_cursor = cursor
        self._ul_scan_pick = None

    def _underlay_usable(self) -> bool:
        return self._ul_visible and self._underlay_loaded()

    def _under_grid(self, shown: Optional[Grid] = None) -> Grid:
        """The underlay's own grid, in the Space of ``shown``; without a scan, in its own."""
        ul = self._underlay
        space = shown.space if shown is not None else ul["space_key"][0]
        return Grid(tuple(ul["data"].shape[:3]), ul["affine"], space)

    def _ul_follow_hidden(self, shown: Grid, voxel: tuple) -> None:
        """A crosshair moved on the same image while the underlay is unchecked moves the saved place too.
        Another image on screen does not."""
        image = (self._viewer_volume_at, self._nifti_current, self._external_name, self._derived_name,
                 shown.shape, shown.affine.tobytes())
        last, self._ul_hidden_at = self._ul_hidden_at, (image, voxel)
        if last is not None and last[0] == image and last[1] != voxel:
            matrix = display_to_layer_matrix(shown.affine, self._underlay["raw_affine"])
            self._ul_cursor_key = tuple(map_indices(matrix, voxel))

    def _underlay_title(self) -> str:
        """Short image name for the Segment tool, without the NIfTI suffix."""
        if self._ul_file is not None:
            return _basename(self._ul_file).removesuffix(".gz").removesuffix(".nii")
        sid, rid = self._ul_choice
        return f"S{sid} R{rid} {self._scan_protocol(sid)}".rstrip()


    def _underlay_cursor(self, render: Grid, shown: Grid, indices: tuple) -> tuple:
        if self._ul_cursor_key is None:
            self._ul_remember(render, _ul.view_index_of(shown.affine, indices, render.affine, render.shape))
        else:
            self._ul_cursor = _ul.view_index_of(
                self._underlay["raw_affine"], self._ul_cursor_key, render.affine, render.shape)
        return self._ul_cursor

    def _ul_point_in(self, affine: np.ndarray) -> np.ndarray:
        """Map the saved place directly. The render pixel can straddle a scan voxel boundary."""
        matrix = display_to_layer_matrix(self._underlay["raw_affine"], affine)
        return map_indices(matrix, self._ul_cursor_key)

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

    def _set_scan_status(self, message: str) -> None:
        """Keep the reason for blank planes visible throughout selection and loading."""
        if self._view is not None:
            # Coverage belongs to the displayed scan, which can outlast a reco or pack selection.
            if self._tile_problem:
                message += f" | {self._tile_problem}"
            elif self._ul_problem and (
                self._ul_problem != OUTSIDE_SCAN
                or self._nifti_current is not None
                or (self._viewer_volume_at is not None and self._viewer_volume_at == self._selected_at())
            ):
                message += f" | {self._ul_problem}"
            self._view.set_status(message)

    def _show_draw_problem(self, problem: str) -> None:
        """A redraw must not replace a load message that already includes the warning."""
        read = getattr(self._view, "status_text", None)
        current = read() if callable(read) else None
        if not current or not current.endswith(problem):
            self._view.set_status(problem)

    def _clear_ul_status(self, previous: str) -> None:
        """Remove just the resolved warning, preserving any current load message."""
        read = getattr(self._view, "status_text", None)
        current = read() if callable(read) else None
        if not current or current == previous:
            self._view.set_status("")
        elif current.endswith(" | " + previous):
            self._view.set_status(current[:-(len(previous) + 3)])

    def _ul_draw(self, **kwargs: Any) -> Optional[dict]:
        """A failed underlay must never turn into a picture of the scan alone."""
        try:
            result = self._underlay_render(**kwargs)
            if result is None or (kwargs.get("planes", True) and not result["views"]):
                raise ValueError("no display grid")
            return result
        except Exception as exc:
            logger.warning("Underlay drawing failed: %s", exc, exc_info=True)
            self._ul_problem = f"Underlay drawing failed: {exc}"
            self._view.set_viewer_status(self._ul_problem)
            self._view.set_status(self._ul_problem)
            return None

    def _show_underlay_only(self) -> None:
        """No volume to overlay (including a failed load). Keep the last underlay slices and value."""
        previous = self._ul_problem
        if previous == OUTSIDE_SCAN or self._ul_choice is None:
            self._ul_problem = ""
        result = None
        if self._underlay_usable() and self._ul_cursor_key is not None and not self._mosaic_shown():
            result = self._ul_draw(data=None, rgb_on=False, window=None, indices=(),
                                   planes=self._planes_to_make())
            if result is not None and previous:
                self._ul_problem = ""
                self._clear_ul_status(previous)
                self._view.set_viewer_status("")
        if self._viewer_volume is None and self._ul_active():
            # Slice controls follow the underlay. The previous scan's frames and packs are gone.
            x, y, z = self._ul_grid.shape
            self._view.set_viewer_ranges(x=x, y=y, z=z, indices=self._ul_cursor,
                                         frames=1, frame=0, slicepacks=1, slicepack=0)
            self._update_timecourse_plot()
        self._position_push()
        if result is None:
            self._view.set_viewer_views({})
        else:
            st = self.state.viewer
            self._view.set_viewer_views(
                result["views"], indices=result["cursor"], res=result["res"], crosshair=result["crosshair"],
                show_crosshair=st.show_crosshair, window=result["window"],
                direction_labels=self._direction_labels_for(result),
                **self._viewer_scale_args(result["shape"], result["res3"]))
        self._view.set_viewer_value_display("[ - ]", plot_enabled=False)

    def _underlay_render(self, *, data: Optional[np.ndarray], rgb_on: bool, window: Optional[tuple], indices: tuple,
                         planes: Any = True) -> Optional[dict]:
        """Draw on the underlay grid. While the scan loads keep its last subdivision, without the overlay.

        ``planes``: True makes all three, False none (mosaic), a tuple of names those alone; for the others
        ``views`` then holds an empty plane of their size."""
        shown = self._display_grid()
        ul = self._underlay
        if ul is None or not self._ul_visible:
            return None
        under = self._under_grid(shown)
        if data is None:
            if self._ul_cursor_key is None:
                return None
            render, n = (self._ul_grid, self._ul_n) if self._ul_grid is not None else (under, (1, 1, 1))
            cur = self._underlay_cursor(render, under, indices)
            self._ul_warning = None
        else:
            if shown is None:
                return None
            render, n = _ul.render_grid(under, shown)
            matrix = grid_matrix(render, shown)
            cur = self._underlay_cursor(render, shown, indices)
            self._ul_warning = self._underlay_warning(under, shown)
            # Use the same half-open voxel boundaries as sample_slice. Only the scan controls
            # need a bounded index. Clipping must never turn a miss into an edge value.
            point = self._ul_point_in(shown.affine)
            voxel = np.floor(point + 0.5).astype(int)
            bounded = np.clip(voxel, 0, np.asarray(shown.shape) - 1)
            self._ul_problem = OUTSIDE_SCAN if np.any(voxel != bounded) else ""
            # A mosaic/API pick beyond the underlay belongs only to that reconstruction and pack.
            if self._ul_scan_pick != (self._viewer_volume_at, shown.shape, shown.affine.tobytes(), indices,
                                      self._ul_cursor_key):
                self._ul_scan_pick = None
                st = self.state.viewer
                st.x_index, st.y_index, st.z_index = map(int, bounded)
        self._ul_grid, self._ul_n = render, n
        udata = ul["data"]
        uwin = self._ul_window or ul["window"]
        linear = self._ul_smooth and not colormaps.is_discrete(self._ul_cmap)
        under_matrix = grid_matrix(render, under) if planes and linear else None
        if data is not None and planes:
            # Only the crosshair pixel represents the saved point. Its neighbors still
            # sample their own centers, even when a new scan changes the subdivision.
            if self._ul_problem == OUTSIDE_SCAN:
                at_cursor = np.nan
            elif self._scan_interpolation(rgb_on) == "nearest":
                at_cursor = data[tuple(voxel)]
            elif rgb_on:
                at_cursor = [sample_linear(data[..., c], point) for c in range(data.shape[3])]
            else:
                at_cursor = sample_linear(data, point)
        views: dict = {}
        overlay: dict = {}
        for name, axis, transpose in _PLANES if planes is not False else ():
            if planes is not True and name not in planes:  # not seen: its size alone
                views[name] = np.broadcast_to(np.uint8(0), plane_shape(render.shape, name))
                continue
            index = cur[axis]
            if under_matrix is None:
                base = _ul.underlay_plane(udata, n, axis, index)
            else:
                base = sample_slice(udata, under_matrix, render.shape, axis, index, interpolation="linear")
            views[name] = self._styled_underlay_plane(base.T if transpose else base, uwin)
            if data is not None:
                overlay[name] = self._scan_plane(data, rgb_on, window, matrix, render.shape, axis, index,
                                                 cursor=cur, at_cursor=at_cursor)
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

    def _scan_interpolation(self, rgb_on: bool) -> str:
        st = self.state.viewer.style
        return "nearest" if not rgb_on and colormaps.is_discrete(st.cmap) else st.interpolation

    def _scan_plane(self, data: np.ndarray, rgb_on: bool, window: Optional[tuple], matrix: np.ndarray,
                    shape: tuple, axis: int, index: int, pick: Optional[tuple] = None, *,
                    cursor: Optional[tuple] = None, at_cursor: Any = None) -> tuple:
        """Sample a scan slice. Only the slice views substitute the exact saved point at the crosshair."""
        interp = self._scan_interpolation(rgb_on)

        def sample(volume: np.ndarray) -> np.ndarray:
            return sample_slice(volume, matrix, shape, axis, index, interpolation=interp, fill=np.nan, pick=pick)

        if rgb_on:
            values = np.stack([sample(data[..., c]) for c in range(data.shape[3])], axis=-1)
        else:
            values = sample(data)
        if cursor is not None:
            values[tuple(cursor[k] for k in range(3) if k != axis)] = at_cursor
        if axis != 0:
            values = values.swapaxes(0, 1)
        if rgb_on:
            return rgb_rgba(values, alpha=self.state.viewer.style.alpha)
        return self._scan_over_underlay(values, window if window is not None else default_window(data))

    def _styled_underlay_plane(self, values: np.ndarray, window: tuple) -> np.ndarray:
        """The bottom image over the background. Opaque gray can use the viewport's raw plane path."""
        st = self._ul_style
        white = self.viewer_background() == "white"
        if not self._ul_visible or st.alpha == 0:
            return np.full(values.shape + (3,), 255 if white else 0, dtype=np.uint8)
        if not white and st.cmap == "gray" and st.alpha == 1 and not st.negative:
            return values
        if np.iscomplexobj(values):
            values = np.abs(values)
        rgba = self._image_rgba(values, window, st, UNDERLAY_ROW_ID, self._underlay["data"])
        background = np.broadcast_to(np.uint8(255 if white else 0), values.shape + (3,))
        return composite_over(background, [rgba])

    def _scan_over_underlay(self, vals: np.ndarray, window: tuple) -> tuple:
        """Color and alpha of values of the shown scan drawn over the underlay."""
        return self._image_rgba(vals, window, self.state.viewer.style, "base", self._viewer_volume)

    def _image_rgba(self, vals: np.ndarray, window: tuple, st: DisplayStyle, key: str, data: np.ndarray) -> tuple:
        from .viewer import _lut

        lo, hi = window
        alpha = float(st.alpha)
        if colormaps.is_labels(st.cmap):
            return self._saved_labels_rgba(st.cmap, key, data, vals, alpha=alpha)
        if st.cmap == LABELS_CMAP:
            return labels_rgba(vals, alpha=alpha)
        if st.negative:
            return signed_rgba(vals, lut=_lut(st.cmap), vmin=lo, vmax=hi, negative=True, neg_lut=_lut(st.neg_cmap),
                               neg_window=st.neg_window, alpha=alpha)
        return layer_rgba(vals, lut=_lut(st.cmap), vmin=lo, vmax=hi, alpha=alpha)  # negative values stay

    # ----- input in view (render) pixels -----

    def _ul_active(self) -> bool:
        return self._underlay_usable() and self._ul_grid is not None and self._ul_cursor is not None

    def _ul_set_cursor(self, changes: dict[int, int], *, current: Optional[tuple] = None) -> None:
        """Compare pixels for sliders and clicks (which echo the fixed slider), fractional indices for mm."""
        render = self._ul_grid
        if render is None:
            return
        if current is None:
            current = self._ul_cursor
        cursor = list(self._ul_cursor)
        moved = set()
        for axis, value in changes.items():
            value = min(max(int(value), 0), render.shape[axis] - 1)
            if value != current[axis]:
                cursor[axis] = value
                moved.add(axis)
        if not moved:
            return
        self._ul_remember(render, tuple(cursor), moved=moved)
        shown = self._display_grid()
        if shown is not None:
            st = self.state.viewer
            st.x_index, st.y_index, st.z_index = _ul.shown_index_of(
                self._underlay["raw_affine"], self._ul_cursor_key, shown.affine, shown.shape)

    def viewer_wheel_state(self) -> dict:
        """For the merged wheel steps of the slice views: ``scene``, what a waiting step belongs to;
        ``stride``, the render pixels of one wheel step per axis; ``tiles``, the mosaic wheel steps itself."""
        st, ds, under = self.state.viewer, self.state.dataset, self._ul_active()
        return {
            "scene": (ds.selected_scan_id, ds.selected_reco_id, self._external_name, self._ul_choice,
                      st.slicepack_index, st.space, st.flip_x, st.flip_y, st.flip_z),
            "stride": tuple(int(n) for n in self._ul_n) if under else (1, 1, 1),
            "tiles": under or self._viewer_volume is None,
        }

    def _ul_axis(self, axis: str, value: int) -> None:
        ai = "xyz".index(axis)
        cur = self._ul_cursor[ai]
        value = int(value)
        if abs(value - cur) == 1:  # a step moves by one underlay slice, not by one render pixel
            n = int(self._ul_n[ai])
            u = cur // n + (1 if value > cur else -1)
            value = u * n + n // 2
        self._ul_set_cursor({ai: value})

    def _ul_jump(self, x: int, y: int, z: int) -> None:
        self._ul_set_cursor({0: x, 1: y, 2: z})

    def _ul_plane_point(self, plane: str, row: int, col: int) -> None:
        if plane in _ul.OVERLAY_PLANES:
            _, (ra, ca), _ = _ul.OVERLAY_PLANES[plane]
            self._ul_set_cursor({ra: row, ca: col})

    def set_crosshair_data(self, x: int, y: int, z: int) -> None:
        """Move the crosshair to voxel (x, y, z) of the SHOWN scan (API path; any underlay follows)."""
        # a wheel step that still waits to be drawn is applied first: this newer position then counts
        getter = getattr(self, "_right_panel", None)
        flush = getattr(getter() if callable(getter) else None, "flush_wheel", None)
        if callable(flush):
            flush()
        if self._ul_active():
            before = (self.state.viewer.x_index, self.state.viewer.y_index, self.state.viewer.z_index)
            self._ul_put_cursor((int(x), int(y), int(z)))
            self._render_viewer_views()
            self._emit_crosshair(before)
            return
        self.on_viewer_jump(int(x), int(y), int(z))

    def _ul_put_cursor(self, voxel: tuple, *, axes: Optional[tuple] = None) -> None:
        """API picks name a center. Mosaic controls move only the scan axes they change."""
        shown = self._display_grid()
        st = self.state.viewer
        st.x_index, st.y_index, st.z_index = voxel
        if shown is None:
            return
        grid = self._ul_grid
        to_raw = display_to_layer_matrix(shown.affine, self._underlay["raw_affine"])
        point = np.asarray(voxel, dtype=float)
        if axes is not None and self._ul_cursor_key is not None and self._ul_scan_pick is None:
            point = self._ul_point_in(shown.affine)
            moved = [k for k in axes if np.floor(point[k] + 0.5) != voxel[k]]
            if not moved:
                return
            point[moved] = np.asarray(voxel)[moved]
            raw = map_indices(to_raw, point)
            # A flip or permutation can change which raw components need updating.
            fixed = np.all(np.abs(to_raw[:3, moved]) < 1e-12, axis=1)
            raw[fixed] = np.asarray(self._ul_cursor_key)[fixed]
        else:
            raw = map_indices(to_raw, point)
        # The displayed underlay may have different axis order and lengths from the raw one.
        pixel = np.floor(map_indices(grid_matrix(shown, grid), point) + 0.5).astype(int)
        if np.all((pixel >= 0) & (pixel < grid.shape)):
            self._ul_cursor_key = tuple(raw)
            self._ul_cursor = tuple(map(int, pixel))
            self._ul_scan_pick = None
        else:
            # Keep the bounded underlay place and the scan-only selection as before.
            self._ul_remember(grid, _ul.view_index_of(shown.affine, voxel, grid.affine, grid.shape))
            self._ul_scan_pick = (self._viewer_volume_at, shown.shape, shown.affine.tobytes(), voxel,
                                  self._ul_cursor_key)

    # ----- ROIs drawn on the underlay -----

    def _set_roi_from_view(self, shape: str, geometry: Any, axis: int, thickness: int = 1) -> str:
        """A ROI drawn in render pixels: it measures the shown scan's voxels whose centers fall inside."""
        if self._tile_roi is not None:
            return self._set_roi_from_tile(shape, geometry, int(axis), thickness)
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
