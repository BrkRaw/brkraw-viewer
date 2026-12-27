"""NIfTI mode of the Viewer (spec section I): file navigator, world-space alignment, Space lock.

``NiftiModeMixin`` is a base of ``ViewerController``. World coordinates (RAS mm) are the reference: a NIfTI maps
to world by its own affine (sform when ``sform_code > 0``, else qform) and a Bruker scan by its affine in
``subject_ras``; a display pixel reads each image at ``inv(A_image) . world`` (``core.resample``), nothing is
resampled and values do not change. While a NIfTI is part of the view the Space choice is fixed to
``subject_ras``.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional, Union

import numpy as np

from brkraw_viewer.core import niftiinfo, underlay as _ul
from brkraw_viewer.core.labelio import load_label_nifti
from brkraw_viewer.core.labeltable import read_label_table
from brkraw_viewer.core.lutfiles import dseg_beside, read_dseg_tsv
from brkraw_viewer.core.resample import Grid
from brkraw_viewer.app.services.viewer_config import load_viewer_config, save_viewer_config

logger = logging.getLogger(__name__)

SPACE_LOCK_TIP = "Fixed to subject_ras while a NIfTI image is part of the view (world = the NIfTI's RAS space)"
NIFTI_SPACE = "subject_ras"


class NiftiModeMixin:
    _nifti_dir: Optional[str] = None  # folder listed in the tab NIfTI, else None
    _nifti_current: Optional[niftiinfo.NiftiInfo] = None  # the NIfTI shown as the image, else None
    _nifti_root: Optional[str] = None  # the folder the shown file was opened from
    _scan_behind: Optional[dict] = None  # the scan view a shown NIfTI replaced while its dataset stays open
    _reco_back: Optional[tuple] = None  # (scan id, reco id) to show again when that scan is selected

    # ----- state -----

    @property
    def nifti_mode(self) -> bool:
        return self._nifti_dir is not None

    def _nifti_ids(self) -> set:
        return self.__dict__.setdefault("_nifti_layer_ids", set())

    def _nifti_pending(self) -> list:
        return self.__dict__.setdefault("_nifti_pending_list", [])

    def _nifti_in_view(self) -> bool:
        if self._nifti_current is not None or self._ul_file is not None:
            return True
        live = set(self._layers.ids()) if getattr(self, "_layers", None) is not None else set()
        return bool(self._nifti_ids() & live)

    def space_locked(self) -> bool:
        return self._nifti_in_view()

    def _refresh_space_lock(self) -> None:
        view = getattr(self, "_view", None)
        setter = getattr(view, "set_viewer_space_locked", None)
        if callable(setter):
            locked = self._nifti_in_view()
            try:
                setter(locked, SPACE_LOCK_TIP if locked else "")
            except Exception:
                logger.debug("Space lock update failed", exc_info=True)

    def _say(self, text: str) -> None:
        if self._view is not None:
            self._view.set_status(text)

    # ----- alignment -----

    def _force_nifti_space(self) -> bool:
        """Switch the Space to subject_ras (the base scan reloads when it was another space); False when
        unsaved labels kept the Space."""
        return self.state.viewer.space == NIFTI_SPACE or self.on_viewer_space_change(NIFTI_SPACE) is not False

    def _space_ready(self) -> bool:
        base = self._layers.base
        return self.state.viewer.space == NIFTI_SPACE and (base is None or base.space == NIFTI_SPACE)

    def _when_space_ready(self, fn: Callable[[], Any]) -> Any:
        """Run ``fn`` now when the shown scan is in subject_ras, else after it has been reloaded there."""
        if self._space_ready():
            return fn()
        self._nifti_pending().append(fn)
        if not self._force_nifti_space():
            self._nifti_pending().remove(fn)
            return ""
        self._flush_nifti_pending()
        return ""

    def _flush_nifti_pending(self, fresh: bool = False) -> None:
        """Run the waiting NIfTI layer additions; ``fresh`` = a scan volume has just arrived (base layer follows it)."""
        pend = self._nifti_pending()
        if not pend:
            return
        if fresh:
            grid = self._display_grid()
            if grid is not None and grid.space == NIFTI_SPACE:
                self._sync_base_layer(grid)
        if self._layers.base is None or not self._space_ready():
            return
        todo = list(pend)
        pend.clear()
        for fn in todo:
            try:
                fn()
            except Exception as exc:
                self._say(f"NIfTI layer failed: {exc}")

    def _require_base(self) -> None:
        """ValueError when no scan or image is shown; a shown image whose base layer is not made yet gets it."""
        if self._layers.base is None:
            grid = self._display_grid()
            if grid is not None:
                self._sync_base_layer(grid)
        if self._layers.base is None:
            raise ValueError("load a scan before adding layers")

    def _overlap_warning(self, shape: tuple, affine: np.ndarray, what: str) -> None:
        shown = self._display_grid()
        if shown is None:
            return
        try:
            other = Grid(tuple(int(n) for n in shape[:3]), np.asarray(affine, dtype=float), shown.space)
        except ValueError:
            return
        if not _ul.overlaps(other, shown):
            self._say(f"Warning: {what} and the scan do not overlap in world space")

    def _add_nifti_array(self, data: np.ndarray, affine: np.ndarray, name: str, kind: str,
                         table: Optional[dict] = None, table_name: str = "",
                         note: Optional[dict] = None) -> str:
        def add() -> str:
            lid = self._add_array_layer(np.asarray(data), np.asarray(affine, dtype=float), name=name, kind=kind)
            self._nifti_ids().add(lid)
            self._keep_note_source(lid, note)
            if kind == "label":
                self._apply_label_sidecar(lid, table)
                if table and table_name:
                    self.__dict__.setdefault("_layer_lut_source", {})[lid] = table_name
            self._refresh_space_lock()
            self._overlap_warning(np.shape(data), affine, name)
            return lid

        return self._when_space_ready(add)

    # ----- loading helpers -----

    @staticmethod
    def _check_nifti_path(path: Any) -> Path:
        src = Path(str(path))
        if not niftiinfo.is_nifti_name(src.name):
            raise ValueError(f"path: got {src.name!r}, expected a name ending in .nii or .nii.gz")
        if not src.is_file():
            raise ValueError(f"path: got {str(src)!r}, expected an existing file")
        return src

    def add_nifti_label_layer(self, path: Any) -> str:
        """Add an integer NIfTI as a label layer on its own world affine; a ``*_dseg.nii.gz`` with a
        ``dseg.tsv`` beside it (else the viewer's own label sidecar) supplies the index table."""
        src = self._check_nifti_path(path)
        self._require_base()
        note = self._keep_file_note(src, "label")  # the file as it is when it is read
        data, _aff = load_label_nifti(src)
        affine = niftiinfo.read_info(src).affine
        table, table_name = None, ""
        tsv = dseg_beside(src)
        if tsv is not None:
            table, table_name = read_dseg_tsv(tsv), tsv.name
        else:
            table = read_label_table(src)
        return self._add_nifti_array(data, affine, niftiinfo.stem_of(src.name), "label", table, table_name,
                                     note=note)

    # ----- opening -----

    def _dataset_open(self) -> bool:
        ds = self.state.dataset
        return bool(ds.is_open or ds.path is not None)

    def open_nifti_folder(self, path: Union[str, Path], select: Optional[Union[str, Path]] = None) -> None:
        """List the tree of ``path`` in the tab NIfTI; nothing that is shown or loaded is dropped.

        ``select`` (a file inside) is selected, and shown when no dataset is open.
        """
        tree = niftiinfo.scan_folder(path)  # ValueError for a missing folder: nothing changes
        self._nifti_dir = str(path)
        if self._view is not None:
            self._view.show_nifti_navigator(tree, str(select) if select else None)
            self._push_nifti_back()
        if self._dataset_open():
            self._say(f"NIfTI folder: {path} (the dataset stays open; double-click a file or use Show as image)")
            return
        if self._view is not None:
            self._view.set_dataset_path(Path(path))
        self._say(f"NIfTI folder: {path}")
        if select:
            self.nifti_show(select)

    def open_nifti_file(self, path: Union[str, Path]) -> None:
        """List the file's folder with the file selected; it is shown at once when no dataset is open."""
        src = self._check_nifti_path(path)
        self.open_nifti_folder(src.parent, select=src)

    def close_nifti_folder(self) -> bool:
        """Empty the tab NIfTI. A shown file of the folder is closed (the open scan returns). False: kept."""
        root = self._nifti_dir
        if root is None:
            return True
        current = self._nifti_current
        if (current is not None and self._external_name is not None
                and Path(root) in Path(current.path).parents):
            self.close_external()
            if self._external_name is not None:  # canceled at the unsaved-labels question
                return False
        self._nifti_dir = None
        hide = getattr(self._view, "hide_nifti_navigator", None)
        if callable(hide):
            hide()
        if self._view is not None:
            path = self.state.dataset.path
            if path or self._external_name is None:
                self._view.set_dataset_path(Path(path) if path else None)
        return True

    def nifti_show(self, path: Union[str, Path]) -> None:
        """Show a NIfTI file like an external image (read-only) in the world space of its own affine.

        An open dataset stays open: selecting a scan brings the scan back.
        """
        src = self._check_nifti_path(path)
        info = niftiinfo.read_info(src)
        # a file with several frame axes (more than 4 dimensions) is shown flattened or at the first group of the others
        data, affine = niftiinfo.load_volume(src, flatten=bool(self.state.viewer.flatten_frame_groups))
        # labels painted on a shown file go with it; those of a scan wait with the scan, without a question
        if self._external_name is not None and not self._confirm_drop_labels():
            select = getattr(self._view, "select_nifti_path", None)
            if callable(select):  # the list shows the file that stays
                select(None if self._nifti_current is None else str(self._nifti_current.path))
            return
        behind = self._scan_behind
        if behind is None and self._external_name is None and self._dataset_open():
            ds = self.state.dataset
            behind = {"scan": ds.selected_scan_id, "reco": ds.selected_reco_id, "space": self.state.viewer.space}
        self._scan_behind = None  # closing the image shown now must not reload the scan
        if self._external_name is not None:
            self.close_external(replaced=True)
        self._nifti_pending().clear()
        self.state.viewer.space = NIFTI_SPACE
        root = self._nifti_dir
        self._nifti_root = root if root is not None and Path(root) in src.parents else str(src.parent)
        self._nifti_current = info  # before the first drawing: the cards and the mosaic center read it
        self.open_external(data, affine, name=info.name, tr=info.tr, keep_dataset=True)
        self._scan_behind = behind
        self._refresh_space_lock()
        self._push_nifti_back()
        select = getattr(self._view, "select_nifti_path", None)
        if callable(select):
            select(str(src))
        if niftiinfo.is_dseg_name(info.name) and dseg_beside(src) is not None:
            try:
                self.add_nifti_label_layer(src)
            except Exception as exc:
                self._say(f"Label layer: {exc}")

    # ----- the open dataset behind a shown NIfTI -----

    def _step_off_scan(self) -> None:
        """An image takes the scan's place and the dataset stays open: no scan is selected any more."""
        self._stop_playback()
        self._reset_underlay()
        ds = self.state.dataset
        ds.selected_scan_id = None
        ds.selected_reco_id = None
        self._memory_declined.clear()
        self._viewer_hook_enabled = False
        self._viewer_hook_name = None
        self._viewer_hook_args = None
        self._space_wait = None
        self._layer_turn_from = None
        self._viewer_job_id = "external-image"  # a late answer for the scan is dropped
        clear = getattr(self._view, "clear_scan_selection", None)
        if callable(clear):
            clear()
        if self._view is not None:
            self._view.set_viewer_hook_state("None", False, None, allow_toggle=True)
            self._view.set_convert_hook_state("None", False, None)
        self._update_params_summary()
        self._update_subject_summary()
        self._refresh_convert_layout()

    def _back_from_nifti(self, behind: dict, *, unpark: bool = True) -> None:
        """Put back what showing the file changed: underlay off, the Space, and the reco to show again."""
        self._reset_underlay()
        self._nifti_pending().clear()
        space = behind["space"]
        if space != self.state.viewer.space:
            self.state.viewer.space = space
            for name, value in (("set_viewer_space", space), ("set_viewer_subject_enabled", space == NIFTI_SPACE)):
                setter = getattr(self._view, name, None)
                if callable(setter):
                    setter(value)
            if self._convert_use_viewer_orientation:
                self._sync_convert_orientation_from_viewer()
            for cb in list(self._viewer_space_listeners):
                try:
                    cb(space)
                except Exception:
                    logger.debug("Space listener failed", exc_info=True)
        self._reco_back = None if behind["scan"] is None else (behind["scan"], behind["reco"])
        if unpark:  # not when another dataset is being opened: the scan number is of the one before
            self._unpark_study_view()
        self._push_nifti_back()

    def _leave_shown_nifti(self) -> bool:
        """Before a scan is selected while a NIfTI is shown over the dataset. False: the NIfTI stays."""
        if not self._confirm_drop_labels():
            clear = getattr(self._view, "clear_scan_selection", None)
            if callable(clear):
                clear()
            return False
        behind, self._scan_behind = self._scan_behind, None
        assert behind is not None
        self.close_external()
        self._back_from_nifti(behind)
        return True

    # ----- the list's questions -----

    def nifti_click_opens(self) -> bool:
        """A single click shows the file, except while a scan is shown (then it only selects)."""
        return not (self._external_name is None and self._dataset_open()
                    and self.state.dataset.selected_scan_id is not None)

    def nifti_shown_path(self) -> Optional[str]:
        current = self._nifti_current
        return None if current is None or self._external_name is None else str(current.path)

    def nifti_menu_reasons(self, path: str) -> list:
        """Why each menu entry (show, image layer, label layer, underlay) cannot work now; None: it can."""
        try:
            info = niftiinfo.read_info(path)
        except Exception:
            return ["cannot be read"] * 4
        shown = "already shown" if self.nifti_shown_path() == str(path) else None
        base = None if self._display_grid() is not None else "no image shown"
        label = base or ("more than 4 dimensions" if len(info.shape) > 4 else None)
        return [shown, base, label, base]

    def _nifti_status_rows(self, info: niftiinfo.NiftiInfo, zoom: float) -> list:
        from brkraw_viewer.app.controller.viewer import _voxel_status

        tr, tr_source = ("-", "") if info.tr is None else (f"{info.tr:g} s", info.tr_source or "")
        extra = tuple(info.shape)[3:]
        rows: list = [  # "Image" is the head line of the card
            ("Image", info.name, False),
            ("Matrix", info.dims_text, False),
            ("Frames", " x ".join(str(int(n)) for n in extra) if len(extra) > 1 else str(info.frames), False),
            ("Voxel", _voxel_status(info.voxel), False),
            ("TR", tr, False, tr_source),
            ("Space", "Subject RAS", False, f"Affine: {info.affine_source}"),  # NIFTI_SPACE
            ("Zoom", f"{zoom:.2f}x", False),
        ]
        if getattr(self, "_fg", None) is not None:
            rows.append(("Frame groups", self._fg_axes_text(), False))  # type: ignore[attr-defined]
        return rows

    # ----- GUI callbacks -----

    def on_open_nifti_folder(self) -> None:
        if self._view is None:
            return
        path = self._view.prompt_open_nifti_folder()
        if path:
            self._guard("NIfTI folder", lambda: self.open_nifti_folder(path))

    def on_open_nifti_file(self) -> None:
        if self._view is None:
            return
        path = self._view.prompt_open_nifti_file()
        if path:
            self._guard("NIfTI file", lambda: self.open_nifti_file(path))

    def _guard(self, what: str, fn: Callable[[], Any]) -> None:
        try:
            fn()
        except Exception as exc:
            self._say(f"{what}: {exc}")

    def on_nifti_close_folder(self) -> None:
        self._guard("NIfTI folder", self.close_nifti_folder)

    def on_nifti_select(self, path: str) -> None:
        self._guard("NIfTI file", lambda: self.nifti_show(path))

    def on_nifti_add_image(self, path: str) -> None:
        self._guard("Image layer", lambda: self.add_nifti_layer(path))

    def on_nifti_add_label(self, path: str) -> None:
        self._guard("Label layer", lambda: self.add_nifti_label_layer(path))

    def on_viewer_layer_add_label_nifti(self, path: Any) -> None:
        """The Layers "+" menu: Label layer > NIfTI file..."""
        self.on_nifti_add_label(str(path))

    def on_nifti_use_underlay(self, path: str) -> None:
        self._guard("Underlay", lambda: self.set_underlay_file(path))

    def nifti_list_prefs(self) -> dict:
        try:
            ui = load_viewer_config().get("ui", {})
            prefs = ui.get("nifti_list", {}) if isinstance(ui, dict) else {}
        except Exception:
            return {}
        return dict(prefs) if isinstance(prefs, dict) else {}

    def on_nifti_list_prefs_change(self, prefs: dict) -> None:
        try:
            cfg = load_viewer_config()
            ui = cfg.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            old = ui.get("nifti_list") if isinstance(ui.get("nifti_list"), dict) else {}
            merged = dict(old)
            merged.update({k: v for k, v in dict(prefs).items() if v is not None})
            ui["nifti_list"] = merged
            cfg["ui"] = ui
            save_viewer_config(cfg)
        except Exception as exc:
            logger.warning("Could not save the NIfTI list settings: %s", exc)
