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
    _nifti_dir: Optional[str] = None  # folder shown in the navigator (NIfTI mode), else None
    _nifti_current: Optional[niftiinfo.NiftiInfo] = None  # the NIfTI shown as the image, else None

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

    def _force_nifti_space(self) -> None:
        """Switch the Space to subject_ras (the base scan reloads when it was another space)."""
        if self.state.viewer.space != NIFTI_SPACE:
            self.on_viewer_space_change(NIFTI_SPACE)

    def _space_ready(self) -> bool:
        base = self._layers.base
        return self.state.viewer.space == NIFTI_SPACE and (base is None or base.space == NIFTI_SPACE)

    def _when_space_ready(self, fn: Callable[[], Any]) -> Any:
        """Run ``fn`` now when the shown scan is in subject_ras, else after it has been reloaded there."""
        if self._space_ready():
            return fn()
        self._nifti_pending().append(fn)
        self._force_nifti_space()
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
                         table: Optional[dict] = None, table_name: str = "") -> str:
        def add() -> str:
            lid = self._add_array_layer(np.asarray(data), np.asarray(affine, dtype=float), name=name, kind=kind)
            self._nifti_ids().add(lid)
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
        data, _aff = load_label_nifti(src)
        affine = niftiinfo.read_info(src).affine
        table, table_name = None, ""
        tsv = dseg_beside(src)
        if tsv is not None:
            table, table_name = read_dseg_tsv(tsv), tsv.name
        else:
            table = read_label_table(src)
        return self._add_nifti_array(data, affine, niftiinfo.stem_of(src.name), "label", table, table_name)

    # ----- opening -----

    def open_nifti_folder(self, path: Union[str, Path], select: Optional[Union[str, Path]] = None) -> None:
        """NIfTI mode: the navigator shows the tree of ``path``; ``select`` (a file inside) is shown."""
        tree = niftiinfo.scan_folder(path)  # ValueError for a missing folder: nothing changes
        self._end_derived(restore=False)
        if self._external_name is not None:
            self.close_external()
        elif self.state.dataset.is_open or self.state.dataset.path is not None:
            self.action_close_dataset()
        self._reset_underlay()
        self._clear_all_layers()
        self._nifti_dir = str(path)
        self._nifti_current = None
        if self._view is not None:
            self._view.show_nifti_navigator(tree, str(select) if select else None)
            self._view.set_dataset_path(Path(path))
        self._say(f"NIfTI folder: {path}")
        self._refresh_space_lock()
        if select:
            self.nifti_show(select)

    def open_nifti_file(self, path: Union[str, Path]) -> None:
        """Open the file's folder in the navigator with the file selected and shown."""
        src = self._check_nifti_path(path)
        self.open_nifti_folder(src.parent, select=src)

    def nifti_show(self, path: Union[str, Path]) -> None:
        """Show a NIfTI file like an external image (read-only) in the world space of its own affine."""
        src = self._check_nifti_path(path)
        info = niftiinfo.read_info(src)
        # a file with several frame axes (more than 4 dimensions) is shown flattened or at the first group of the others
        data, affine = niftiinfo.load_volume(src, flatten=bool(self.state.viewer.flatten_frame_groups))
        if self._external_name is not None:
            self.close_external()
        self._nifti_current = info
        self.state.viewer.space = NIFTI_SPACE
        self.open_external(data, affine, name=info.name, tr=info.tr)
        self._nifti_current = info
        self._refresh_space_lock()
        if niftiinfo.is_dseg_name(info.name) and dseg_beside(src) is not None:
            try:
                self.add_nifti_label_layer(src)
            except Exception as exc:
                self._say(f"Label layer: {exc}")

    def _leave_nifti_mode(self) -> None:
        if self._nifti_dir is None and self._nifti_current is None:
            return
        self._nifti_dir = None
        self._nifti_current = None
        view = getattr(self, "_view", None)
        hide = getattr(view, "hide_nifti_navigator", None)
        if callable(hide):
            hide()
        self._refresh_space_lock()

    def _nifti_status_rows(self, info: niftiinfo.NiftiInfo, zoom: float) -> list:
        tr, tr_source = ("-", "") if info.tr is None else (f"{info.tr:g} s", info.tr_source or "")
        return [
            ("Space", NIFTI_SPACE, False),
            ("Dims", " x ".join(str(int(n)) for n in info.shape), False),
            ("Voxel size", info.voxel_text, False),
            ("TR", tr, False, tr_source),
            ("Affine", info.affine_source, False),
            ("Zoom", f"{zoom:.2f}x", False),
            ("Crosshair", "On" if self.state.viewer.show_crosshair else "Off", False),
        ]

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

    def on_nifti_select(self, path: str) -> None:
        self._guard("NIfTI file", lambda: self.nifti_show(path))

    def on_nifti_add_image(self, path: str) -> None:
        self._guard("Image layer", lambda: self.add_nifti_layer(path))

    def on_nifti_add_label(self, path: str) -> None:
        self._guard("Label layer", lambda: self.add_nifti_label_layer(path))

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
