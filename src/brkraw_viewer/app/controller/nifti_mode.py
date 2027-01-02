"""NIfTI mode of the Viewer (spec section I): file navigator, world-space alignment, Space lock.

``NiftiModeMixin`` is a base of ``ViewerController``. World coordinates (RAS mm) are the reference: a NIfTI maps
to world by its own affine (sform when ``sform_code > 0``, else qform) and a Bruker scan by its affine in
``subject_ras``; a display pixel reads each image at ``inv(A_image) . world`` (``core.resample``), nothing is
resampled and values do not change. While a NIfTI is part of the view the Space choice is fixed to
``subject_ras``.

A file whose grid is that of a scan of the open study (same matrix, and the scan's affine in a space brkraw writes)
is laid on that scan by its voxels instead, in the position now set, and goes with it (``_lay_on_scan``). The
place of any other file is that of its own affine.
"""
from __future__ import annotations

import itertools
import logging
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Union

import numpy as np
from brkraw import api as brkapi

from brkraw_viewer.core import niftiinfo, reorient as _reorient, underlay as _ul
from brkraw_viewer.core.labelio import load_label_nifti
from brkraw_viewer.core.labeltable import read_label_table
from brkraw_viewer.core.lutfiles import dseg_beside, read_dseg_tsv
from brkraw_viewer.core.resample import Grid
from brkraw_viewer.app.services.viewer_config import load_viewer_config, save_viewer_config
from brkraw_viewer.utils.orientation import ras_display_affine, reorient_to_ras

from .waiting import _same_grid as _same_roi_grid

logger = logging.getLogger(__name__)

SPACE_LOCK_TIP = "Fixed to subject_ras while a NIfTI image is part of the view (world = the NIfTI's RAS space)"
ORIENT_LOCK_TIP = "A NIfTI's orientation comes from its header. Use Reorient... to correct it."
ORIENT_DERIVED_TIP = "A NIfTI's orientation comes from its header."
REORIENT_DERIVED_TIP = "The image {} is shown over the NIfTI file. Close it to correct the file."
NOT_SAVED = "orientation corrected (not saved)"
STILL_SAVING = "your work is still being saved, try again in a moment"
NIFTI_SPACE = "subject_ras"

GRID_MM = 1e-3  # two grids are the same when no corner of the volume differs by more
#: every pose a file can have been written in (the other subject types are placed as a phantom is)
_POSES = tuple((kind, f"{end}_{side}") for kind in ("Biped", "Quadruped", "Phantom") for end in ("Head", "Foot")
               for side in ("Supine", "Prone", "Left", "Right"))
#: the parameters the affine of a reco is made of, by file
_GEOMETRY = {
    "method": ("PVM_NSPacks", "PVM_SPackArrNSlices", "PVM_SPackArrSliceOrient", "PVM_SPackArrSliceDistance",
               "PVM_SPackArrSliceGap", "PVM_SliceThick"),
    "acqp": ("ACQ_scaling_phase",),
    "visu_pars": ("VisuCoreDim", "VisuCoreSize", "VisuCoreExtent", "VisuCoreOrientation", "VisuCorePosition",
                  "VisuCoreSlicePacksSlices", "VisuSubjectType", "VisuSubjectPosition"),
}


@lru_cache(maxsize=None)
def _pose_link(kind: str, pose: str) -> np.ndarray:
    """Scanner frame to subject_ras of a pose (a turn or mirror about the origin)."""
    return np.asarray(brkapi.affine_resolver.wrap_to_subject_ras(np.eye(4), kind, pose), dtype=float)


def _corners(shape: tuple, edge: float = 0.5) -> np.ndarray:
    """The 8 corners of a volume as voxel indices (4x8); ``edge`` 0: the centers of the corner voxels."""
    ends = [(-edge, n - 1 + edge) for n in shape]
    return np.array([(*c, 1.0) for c in itertools.product(*ends)]).T


def _same_grid(a: np.ndarray, b: np.ndarray, shape: tuple) -> bool:
    return bool(np.linalg.norm(((a - b) @ _corners(shape))[:3], axis=0).max() <= GRID_MM)


def _voxel_order(file_affine: np.ndarray, shape: tuple, affine: np.ndarray, grid: tuple) -> Optional[np.ndarray]:
    """Voxel of the file to voxel of the scan (4x4: axes in another order or direction) when both have the same
    grid, else None."""
    try:
        turn = np.rint((np.linalg.inv(affine) @ file_affine)[:3, :3])
    except np.linalg.LinAlgError:
        return None
    size = np.abs(turn)
    if not (np.all(size.sum(axis=0) == 1) and np.all(size.sum(axis=1) == 1)):
        return None
    if tuple(int(n) for n in size @ np.array(shape)) != tuple(grid):
        return None
    order = np.eye(4)
    order[:3, :3] = turn
    order[:3, 3] = [n - 1 if row.sum() < 0 else 0 for row, n in zip(turn, grid)]
    return order if _same_grid(affine @ order, file_affine, shape) else None


def _picture(order: np.ndarray, grid: tuple) -> tuple:
    """What tells two voxel orders apart: the direction along an axis of one voxel does not."""
    out = order.copy()
    for axis, n in enumerate(grid):
        if n == 1:
            out[axis, :3] = np.abs(out[axis, :3])
    return tuple(out.ravel().tolist())


def _may_be_grid(visu: Any, shape: tuple, reach: np.ndarray) -> bool:
    """False when a reco cannot have the grid of the file, from the parameters in memory. The spaces differ by
    turns and mirrors about the origin, so the distances of the corner voxels from it (``reach``) stay."""
    size = [int(n) for n in np.atleast_1d(visu.get("VisuCoreSize"))]
    if len(size) not in (2, 3) or Counter(size) - Counter(shape):
        return False
    step = np.atleast_1d(np.asarray(visu.get("VisuCoreExtent"), dtype=float)) / size
    axes = np.asarray(visu.get("VisuCoreOrientation"), dtype=float).reshape(-1, 9)
    first = np.asarray(visu.get("VisuCorePosition"), dtype=float).reshape(-1, 3)
    if len(axes) != len(first) and 1 not in (len(axes), len(first)):
        return True
    row, col = axes[:, 0:3] * step[0] * (size[0] - 1), axes[:, 3:6] * step[1] * (size[1] - 1)
    far = np.stack([np.linalg.norm(first + a * row + b * col, axis=1) for a in (0, 1) for b in (0, 1)], axis=1)
    return bool(np.abs(far[:, :, None] - reach).min(axis=2).max(axis=1).min() <= 5 * GRID_MM)


def _geometry_of(scan: Any, reco: Any) -> Optional[tuple]:
    """Equal for two recos of the same geometry; None when it cannot be told."""
    try:
        out = []
        for name, keys in _GEOMETRY.items():
            pars = getattr(reco if name == "visu_pars" else scan, name)
            for key in keys:
                value = pars.get(key)
                array = np.asarray(value)
                out.append((array.shape, array.tobytes()) if array.dtype.kind in "biuf" else repr(value))
        return tuple(out)
    except Exception:
        return None


def _file_grid(affine: np.ndarray, shape: tuple) -> tuple:
    """The grid, as ROIs note it, of a shown file with ``affine`` (``waiting._roi_grid``)."""
    data, shown = reorient_to_ras(np.broadcast_to(False, tuple(int(n) for n in shape[:3])), affine)
    return "file", "", data.shape, shown


def _voxel_map(new: np.ndarray, was: np.ndarray, shape: tuple) -> np.ndarray:
    """Shown voxel with the affine ``was`` -> shown voxel with ``new`` (flips and exchanged axes only)."""
    link = new @ np.linalg.inv(was)
    return np.rint(np.linalg.inv(ras_display_affine(new, shape)) @ link @ ras_display_affine(was, shape))


def _roi_moved(roi: dict, voxels: np.ndarray, grid: tuple) -> dict:
    """The fields of a drawn ROI on the same voxels of ``grid``. The mask is carried voxel by voxel: what an ROI
    measures need not follow from its geometry, which is mapped for the outline only."""
    geometry, axis, index = _ul.map_roi_geometry(roi["shape"], roi["geometry"], roi["axis"], roi["index"], voxels)
    was = int(roi["axis"])
    rows, cols = np.nonzero(roi["mask"])
    points = np.full((len(rows), 3), float(roi["index"]))
    points[:, [a for a in range(3) if a != was]] = np.column_stack((rows, cols))
    moved = np.rint(points @ voxels[:3, :3].T + voxels[:3, 3]).astype(int)
    plane = [a for a in range(3) if a != axis]
    mask = np.zeros(tuple(int(grid[2][a]) for a in plane), dtype=bool)
    mask[moved[:, plane[0]], moved[:, plane[1]]] = True
    return {"geometry": geometry, "axis": axis, "index": index, "mask": mask, "view": None, "grid": grid}


def _unchanged(a: tuple, b: tuple) -> bool:
    return all(x is y or (isinstance(x, (int, tuple)) and isinstance(y, (int, tuple)) and x == y)
               for x, y in zip(a, b))


class NiftiModeMixin:
    _nifti_dir: Optional[str] = None  # folder listed in the tab NIfTI, else None
    _nifti_current: Optional[niftiinfo.NiftiInfo] = None  # the NIfTI shown as the image, else None
    _nifti_root: Optional[str] = None  # the folder the shown file was opened from
    _scan_behind: Optional[dict] = None  # the scan view a shown NIfTI replaced while its dataset stays open
    _laid_said: str = ""  # of a file laid while the volume loads: said again after "Volume loaded."
    _reco_back: Optional[tuple] = None  # (scan id, reco id) to show again when that scan is selected
    _nifti_matrix: Optional[np.ndarray] = None  # the correction the shown file is drawn with, else None
    _nifti_start: Optional[dict] = None  # the state from before Reorient... while it is open, else None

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
        setter = getattr(view, "set_viewer_nifti_shown", None)
        if callable(setter):
            path = self.nifti_shown_path()
            over = self._derived_name if path is not None else None
            tip = "" if path is None else ORIENT_LOCK_TIP if over is None else ORIENT_DERIVED_TIP
            setter(path, tip, "" if over is None else REORIENT_DERIVED_TIP.format(over))

    def _say(self, text: str) -> None:
        if self._view is not None:
            self._view.set_status(text)

    # ----- a file on the grid of a scan -----

    def _on_scan_ids(self) -> set:
        """Layers of files that lie on a scan by their voxels: they go with it."""
        return self.__dict__.setdefault("_layer_on_scan", set())

    def _file_grids(self) -> dict:
        """The note of a layer whose file lies on a scan: (shape, affine) of the file's own header and whether it
        is a label file accepted on the grid of the shown scan. It holds whether or not the voxels are still those
        of the file, and is written with a layer kept by its voxels."""
        return self.__dict__.setdefault("_layer_grid", {})

    def _keep_file_grid(self, layer_id: str, shape: Any, affine: Any, accepted: bool = False) -> None:
        self._file_grids()[layer_id] = (tuple(int(n) for n in shape[:3]), np.array(affine, dtype=float),
                                        bool(accepted))

    def _scan_grids(self, shape: tuple, affine: np.ndarray, failed: set) -> Iterator[tuple]:
        """``(scan, reco, slice pack, shape, held)`` of the grids of the study that can be that of a file; the
        shown one first, recos of the same geometry once. Only parameters are read, no image. ``held``: the shape
        is that of the held volume (with a converter hook it can be another one than the parameters say).

        ``failed``: the caller puts ``(scan, reco)`` there when it cannot have the place of a grid it was given;
        such a reco does not stand for the others of its geometry."""
        shown = self._selected_at() or (None, None, 0)
        # until the last request is answered the volume of the one before is held: its shape says nothing of what
        # is selected now, which then goes by its parameters like every other reco
        current = self._volume_is_current() and self._viewer_volume_at == shown
        volume = self._viewer_raw_volume if current else None
        first = None
        if volume is not None and np.ndim(volume) >= 3:
            first = shown
            yield (*shown, tuple(int(n) for n in np.shape(volume)[:3]), True)
        reach = np.linalg.norm((affine @ _corners(shape, 0.0))[:3], axis=0)
        recos = []
        for s, _ in self.dataset.scan_entries():
            try:
                recos += [(int(s), int(r)) for r, _ in self.dataset.reco_entries(s)]
            except Exception:
                logger.debug("No recos of scan %s", s, exc_info=True)
        seen, facts_of = set(), self.__dict__.setdefault("_geometry_facts", {})
        for sid, rid in sorted(recos, key=lambda at: at != shown[:2]):  # stable: the shown one, then in order
            try:
                scan = self.dataset.get_scan(sid)
                reco = scan.avail[rid]
                known = facts_of.get((sid, rid))
                if known is None or known[0] is not scan:  # also after a reload of the study
                    known = facts_of[(sid, rid)] = (scan, _geometry_of(scan, reco))
                if known[1] is not None and known[1] in seen:
                    continue
                packs = []
                if _may_be_grid(reco.visu_pars, shape, reach):
                    size = [int(n) for n in np.atleast_1d(reco.visu_pars.get("VisuCoreSize"))]
                    packs = [size] if len(size) == 3 else [[*size, int(n)]
                                                           for n in scan.affine_info[rid]["num_slices"]]
            except Exception:
                logger.debug("No grid of scan %s reco %s", sid, rid, exc_info=True)
                continue
            for pack, grid in enumerate(packs):
                if (sid, rid, pack) != first and Counter(grid) == Counter(shape):
                    yield sid, rid, pack, tuple(grid), False
            if (sid, rid) not in failed:
                seen.add(known[1])

    def _hook_moves(self, orient: tuple, at: tuple, shape: tuple) -> bool:
        """The options of the converter hook now on (``rad_z``) change the affine of ``at``: with them it is not
        that of the image the parameters describe."""
        if not (self._viewer_hook_enabled and self._viewer_hook_args):
            return False
        plain, hooked = (self._read_affine(NIFTI_SPACE, orient, at, hook=hook) for hook in (False, True))
        return not _same_grid(plain, hooked, shape)

    def _read_affine(self, space: str, orient: tuple, at: tuple, hook: bool = True) -> np.ndarray:
        """The affine of ``(scan, reco, slice pack)`` read for exactly this space. Unlike ``_scan_affine``, which
        takes another space as the shown picture does, it raises when that one cannot be read."""
        from ..workers.convert_worker import _filter_hook_kwargs

        sid, rid, pack = at
        scan = self.dataset.get_scan(int(sid))
        hook_args = dict(self._viewer_hook_args or {}) if hook and self._viewer_hook_enabled else {}
        kwargs = _filter_hook_kwargs(scan.get_affine, hook_args)
        kwargs.update(zip(("flip_x", "flip_y", "flip_z"), orient[2:]))
        kind, pose = orient[:2] if space == NIFTI_SPACE else (None, None)
        affine = scan.get_affine(int(rid), space=space, override_subject_type=kind, override_subject_pose=pose,
                                 **kwargs)
        packs = affine if isinstance(affine, tuple) else (affine,)
        out = np.array(packs[pack], dtype=float)  # None: no number
        if out.shape != (4, 4) or not np.all(np.isfinite(out)):
            raise ValueError(f"affine: got no finite 4x4 matrix in {space} for {at}")
        return out

    def _lay_on_scan(self, shape: Any, affine: Any, orient: tuple) -> Optional[tuple]:
        """``(affine, (scan, reco, slice pack))`` of a file that has the grid of a scan of the study: its voxels
        lie on those of the scan in the orientation ``orient``. None: the file stays by its own affine.

        The grid is that of the scan in Space raw, scanner, or subject_ras with any pose. The file counts when one
        placement is possible only: so the answer does not depend on the pose now set, and a change of position
        before or after the loading gives the same place. When more fit (a centered grid), a file in the scan's
        own voxel order is taken as written in raw, scanner, the recorded pose or the orientation now set.
        """
        shape = tuple(int(n) for n in shape[:3])
        if self._external_name is not None or self.state.dataset.path is None or len(shape) < 3:
            return None  # a file shown as the image lies by its own affine: so does what is laid over it
        if self.state.viewer.space != NIFTI_SPACE:
            return None
        own = np.asarray(affine, dtype=float)
        recorded, now = (None, None, False, False, False), (*orient[:2], False, False, False)
        spaces = dict.fromkeys([("raw", recorded), ("scanner", recorded), (NIFTI_SPACE, recorded),
                                (NIFTI_SPACE, now), (NIFTI_SPACE, tuple(orient))])
        found: list = []  # (affine, that affine without what one voxel cannot tell, at)
        failed: set = set()  # (scan, reco) whose place cannot be had: each is left out alone
        try:
            for sid, rid, pack, grid, held in self._scan_grids(shape, own, failed):
                at = (sid, rid, pack)
                try:
                    if not held and self._hook_moves(tuple(orient), at, grid):
                        continue
                    affines = {key: self._read_affine(*key, at) for key in spaces}
                    there = affines[(NIFTI_SPACE, tuple(orient))]
                    if grid == shape and any(_same_grid(own, a, shape) for a in affines.values()):
                        return there, at
                    # flips are no position a file is looked for in: with those set now the answer would
                    # depend on them
                    written = [a for (_, by), a in affines.items() if not any(by[2:])]
                    written += [_pose_link(*pose) @ affines[("scanner", recorded)] for pose in _POSES]
                    fits: dict = {}
                    for placed in written:
                        order = _voxel_order(own, shape, placed, grid)
                        if order is not None:
                            fits.setdefault(_picture(order, grid), order)
                    found += [(there @ order, there @ np.reshape(key, (4, 4)), at) for key, order in fits.items()]
                except Exception:
                    logger.debug("No place of %s", at, exc_info=True)
                    failed.add((sid, rid))
        except Exception:
            logger.debug("The grids of the study are not known", exc_info=True)
            return None
        if not found or not all(_same_grid(found[0][1], other[1], shape) for other in found[1:]):
            return None
        return found[0][0], found[0][2]

    def _on_shown_grid(self, shape: tuple, affine: np.ndarray, orient: tuple) -> bool:
        """The file has the grid of the selected scan in ``orient``, in some voxel order: a label file is accepted
        there by its own affine. By the parameters, so the same before and after the volume is there."""
        shown = self._selected_at()
        if shown is None or self._external_name is not None:
            return False
        try:
            sid, rid, pack, grid, _held = next(self._scan_grids(shape, affine, set()))
            placed = self._read_affine(NIFTI_SPACE, orient, shown)
            return (sid, rid, pack) == shown and _voxel_order(affine, shape, placed, grid) is not None
        except Exception:  # also: no scan has such a grid
            logger.debug("The grid of the shown scan is not known", exc_info=True)
            return False

    def _laid_text(self, own: Any, laid: Optional[tuple], shape: Any) -> str:
        """What the status line says of a file that was laid otherwise than by its own affine, else ""."""
        if laid is None or _same_grid(np.asarray(own, dtype=float), laid[0], tuple(shape[:3])):
            return ""
        return f"On the grid of scan {laid[1][0]}: follows the position."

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
            out = fn()
            self._laid_said = ""  # no volume is on its way that would write over the line
            return out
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
            self._laid_said = ""
        if self._layers.base is None or not self._space_ready():
            return
        todo = list(pend)
        pend.clear()
        for fn in todo:
            try:
                fn()
            except Exception as exc:
                self._say(f"NIfTI layer failed: {exc}")
        if not fresh:
            self._laid_said = ""

    def _require_base(self) -> None:
        """ValueError when no scan or image is shown; a shown image whose base layer is not made yet gets it."""
        if self._layers.base is None:
            grid = self._display_grid()
            if grid is not None:
                self._sync_base_layer(grid)
        if self._layers.base is None:
            raise ValueError("load a scan before adding layers")

    def _overlap_warning(self, shape: tuple, affine: np.ndarray, what: str) -> str:
        """The warning for the status line, or ""."""
        shown = self._display_grid()
        if shown is None:
            return ""
        try:
            other = Grid(tuple(int(n) for n in shape[:3]), np.asarray(affine, dtype=float), shown.space)
        except ValueError:
            return ""
        return "" if _ul.overlaps(other, shown) else f"Warning: {what} and the scan do not overlap in world space"

    def _add_nifti_array(self, data: np.ndarray, affine: np.ndarray, name: str, kind: str,
                         table: Optional[dict] = None, table_name: str = "",
                         note: Optional[dict] = None) -> str:
        def add() -> str:
            laid = self._lay_on_scan(np.shape(data), affine, self._layer_turn_from or self._orientation())
            place = np.asarray(affine if laid is None else laid[0], dtype=float)
            lid = self._add_array_layer(np.asarray(data), place, name=name, kind=kind)
            self._nifti_ids().add(lid)
            if laid is not None:
                self._on_scan_ids().add(lid)
                self._keep_file_grid(lid, np.shape(data), affine)
                self._layer_carried.add(lid)  # its voxels need not be in the order of the display grid
            self._keep_note_source(lid, note)
            if kind == "label":
                self._apply_label_sidecar(lid, table)
                if table and table_name:
                    self.__dict__.setdefault("_layer_lut_source", {})[lid] = table_name
            self._refresh_space_lock()
            self._nifti_join(lid, np.shape(data), affine)
            self._laid_said = self._laid_text(affine, laid, np.shape(data))
            said = [text for text in (self._overlap_warning(np.shape(data), place, name), self._laid_said) if text]
            if said:
                self._say(". ".join(said))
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
        """Add an integer NIfTI as a label layer on its own world affine, or on the scan whose grid it has; a
        ``*_dseg.nii.gz`` with a ``dseg.tsv`` beside it (else the viewer's own label sidecar) supplies the index
        table."""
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

    def nifti_show(self, path: Union[str, Path], *, keep_layers: bool = False) -> None:
        """Show a NIfTI file like an external image (read-only) in the world space of its own affine.

        An open dataset stays open: selecting a scan brings the scan back. When browsing from one
        shown file to another, ``keep_layers`` changes only the image below the added layers.
        """
        src = self._check_nifti_path(path)
        info = niftiinfo.read_info(src)
        # a file with several frame axes (more than 4 dimensions) is shown flattened or at the first group of the others
        data, affine = niftiinfo.load_volume(src, flatten=bool(self.state.viewer.flatten_frame_groups))
        keep_layers = keep_layers and self.nifti_shown_path() is not None
        behind = self._scan_behind
        if behind is None and self._external_name is None and self._dataset_open():
            ds = self.state.dataset
            behind = {"scan": ds.selected_scan_id, "reco": ds.selected_reco_id, "space": self.state.viewer.space}
        self._scan_behind = None  # closing the image shown now must not reload the scan
        if self._external_name is not None:
            self.close_external(replaced=True, keep_layers=keep_layers)
            if self._external_name is not None:  # canceled at the unsaved-labels question
                self._scan_behind = behind
                select = getattr(self._view, "select_nifti_path", None)
                if callable(select):
                    select(self.nifti_shown_path())
                return
        self._nifti_pending().clear()
        self.state.viewer.space = NIFTI_SPACE
        root = self._nifti_dir
        self._nifti_root = root if root is not None and Path(root) in src.parents else str(src.parent)
        self._nifti_current = info  # before the first drawing: the cards and the mosaic center read it
        self.open_external(data, affine, name=info.name, tr=info.tr, keep_dataset=True, keep_layers=keep_layers)
        self._scan_behind = behind
        self._refresh_space_lock()
        self._push_nifti_back()
        select = getattr(self._view, "select_nifti_path", None)
        if callable(select):
            select(str(src))
        if not keep_layers and niftiinfo.is_dseg_name(info.name) and dseg_beside(src) is not None:
            try:
                self.add_nifti_label_layer(src)
            except Exception as exc:
                self._say(f"Label layer: {exc}")
        kept = self._nifti_kept(info)
        if kept is not None:  # "Apply to view only" of this session
            self.nifti_reorient_preview(kept["matrix"])
            self._set_scan_status(f"{info.name}: {NOT_SAVED}")

    # ----- the open dataset behind a shown NIfTI -----

    def _step_off_scan(self) -> None:
        """An image takes the scan's place and the dataset stays open: no scan is selected any more."""
        self._stop_playback()
        if not self._can_share_underlay():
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
        """Restore the Space and reco. The shared underlay already has its current place."""
        if not unpark or not (self._park or {}).get("shared_underlay"):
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
        if self._nifti_matrix is not None:
            rows.insert(-1, ("Orientation", "corrected (not saved)", False))
        if getattr(self, "_fg", None) is not None:
            rows.append(("Frame groups", self._fg_axes_text(), False))  # type: ignore[attr-defined]
        return rows

    # ----- the orientation of the shown file corrected (Reorient...) -----

    @staticmethod
    def _nifti_key(info: niftiinfo.NiftiInfo) -> str:
        return str(Path(info.path).resolve())

    def _nifti_corrections(self) -> dict:
        """File -> ``matrix``, ``choice`` (the dialog's fields), ``affine`` and ``shape`` of "Apply to view only";
        of this session, never written."""
        return self.__dict__.setdefault("_nifti_corrected", {})

    def _nifti_kept(self, info: niftiinfo.NiftiInfo) -> Optional[dict]:
        """The correction applied to the view of this file, or None (also when its header is another one now)."""
        kept = self._nifti_corrections().get(self._nifti_key(info))
        if kept is None or kept["shape"] != info.shape or not np.array_equal(kept["affine"], info.affine):
            return None
        return kept

    def nifti_reorient_info(self) -> niftiinfo.NiftiInfo:
        """The NIfTI shown as the image; ValueError when the image is not a NIfTI file, or another one is over it."""
        info = self._nifti_current
        if info is None or self._external_name is None:
            raise ValueError("Reorient needs a NIfTI file shown as the image")
        if self._derived_name is not None:
            raise ValueError(REORIENT_DERIVED_TIP.format(self._derived_name))
        return info

    def nifti_reorient_begin(self) -> tuple:
        """The dialog opens: ``(info, fields of the correction in use)``. ValueError when it cannot start."""
        info = self.nifti_reorient_info()
        if self._reg is not None:
            raise ValueError("apply or cancel the registration first")
        if self._ul_job is not None or self._sl_jobs:
            raise ValueError("an image layer or the underlay is still loading, try again when it is there")
        if not self._keep_due_now():  # until the dialog ends nothing more is written
            raise ValueError(STILL_SAVING)
        before = self._nifti_lying()
        self._nifti_start = {
            "layers": set(self._layers.ids()), "underlay": (self._ul_choice, self._ul_file),
            "matrix": self._nifti_matrix, "affine": self._viewer_raw_affine, "moved": False,
            "before": before, "placed": before, "carried": set(self._layer_carried),
            "rois": {roi["id"]: {"grid": roi["grid"], "view": roi["view"]} for roi in self._rois.values()},
            "overlays": self.overlays_api.held()}
        kept = self._nifti_kept(info)
        return info, {} if kept is None else dict(kept["choice"])

    def _nifti_local_underlay(self) -> bool:
        """Only an underlay local to this file participates in the Reorient dialog."""
        return self._underlay is not None and not (self._park or {}).get("shared_underlay")

    def nifti_reorient_notes(self) -> list:
        """What goes with the file, and what cannot, one line each."""
        names = [self._layers.get(lid).name for lid in self._layers.ids()[1:]]
        if self._nifti_local_underlay():
            names.append("the underlay")
        if self._rois:
            names.append(f"{len(self._rois)} ROI{'' if len(self._rois) == 1 else 's'}")
        lines = [f"Goes with it: {', '.join(names)}."] if names else []
        owners = self.overlays_api.owners()
        if owners:
            lines.append(f"Cannot go with it and is removed: what {', '.join(owners)} drew on the slices.")
        return lines

    def nifti_reorient_affine(self, matrix: Optional[np.ndarray]) -> np.ndarray:
        """The affine of the shown file for correction ``matrix`` (None: the file's own)."""
        info = self.nifti_reorient_info()
        if matrix is None or _reorient.is_identity(matrix):
            return np.array(info.affine, dtype=float)
        return _reorient.centered_affine(matrix, info.affine, info.shape)

    def nifti_reorient_preview(self, matrix: Optional[np.ndarray], *, draw: bool = True) -> None:
        """Show the file with ``matrix`` (display only, the data are untouched); None: as its header says.
        Returning to the starting position restores only items untouched throughout the dialog."""
        affine = self.nifti_reorient_affine(matrix)
        plain = matrix is None or _reorient.is_identity(matrix)
        self._nifti_matrix = None if plain else np.array(matrix, dtype=float)
        start = self._nifti_start
        if start is None:
            self._nifti_move(affine, draw=draw)
            return
        # Check for edits before each move replaces the last preview's placements.
        # Once edited, an item travels with the file even on later trips home.
        now = self._nifti_lying()
        start["before"] = {
            key: value for key, value in start["before"].items()
            if key in now and key in start["placed"] and _unchanged(now[key], start["placed"][key])
        }
        home = bool(np.allclose(affine, start["affine"], rtol=0.0, atol=1e-9))
        if home and start["moved"]:
            self._nifti_move(start["affine"], draw=draw, settle=lambda: self._nifti_settle(start))
        else:
            self._nifti_move(affine, draw=draw)
        start["moved"], start["placed"] = not home, self._nifti_lying()

    def nifti_reorient_cancel(self) -> None:
        """Back to the view the dialog started from."""
        start = self._nifti_start
        if self.nifti_shown_path() is None or self._derived_name is not None:
            self._nifti_reorient_end()
            return
        if start is None:
            kept = self._nifti_kept(self.nifti_reorient_info())
            self.nifti_reorient_preview(None if kept is None else kept["matrix"])
            return
        try:
            self.nifti_reorient_preview(start["matrix"])
        finally:
            self._nifti_reorient_end()  # also after a failure: what waits must be able to come back
        self._render_viewer_views()  # the usual look at what waits, on the final grid

    def _nifti_reorient_end(self) -> None:
        """The dialog is over: what waits may come back again, and the autosave has its turn."""
        if self._nifti_start is not None:
            self._nifti_start = None
            self._keep_mark()

    def _nifti_reorient_stop(self) -> None:
        """The dialog has to go although its file is still shown: it ends as by Cancel."""
        if self._nifti_start is None:
            return
        try:
            self.nifti_reorient_cancel()
        except Exception:
            logger.warning("Reorient: the view was not put back", exc_info=True)
        close = getattr(self._view, "close_reorient_dialog", None)
        if callable(close):
            close()

    def _nifti_lying(self) -> dict:
        """Where everything on the shown file is: what a move of the file changes, by its name."""
        st = self.state.viewer
        out: dict = {("cursor", ""): (st.x_index, st.y_index, st.z_index), ("zero", ""): (self._center,)}
        if self._nifti_local_underlay():
            out["underlay", ""] = (self._underlay,)
            out["underlay cursor", ""] = (self._ul_cursor_key,)
        for lid in self._layers.ids()[1:]:
            layer = self._layers.get(lid)
            out["layer", lid] = (layer.affine, layer.transform)
        for roi in self._rois.values():
            out["roi", roi["id"]] = (roi["geometry"], roi["axis"], roi["index"], roi["mask"])
        return out

    def _nifti_settle(self, start: dict) -> None:
        """Restore exact starting values for untouched items and put back extension drawings."""
        st = self.state.viewer
        for (kind, name), value in start["before"].items():
            if kind == "cursor":
                st.x_index, st.y_index, st.z_index = value
            elif kind == "zero":
                self._center = value[0]
            elif kind in ("underlay", "underlay cursor"):
                if start["underlay"] != (self._ul_choice, self._ul_file):
                    continue  # another one, or none, was chosen while the dialog was open: it stays
                if kind == "underlay":
                    self._underlay = value[0]
                else:
                    self._ul_cursor_key = value[0]
            elif kind == "layer":
                layer = self._layers.get(name)
                layer.affine, layer.transform = value
                if name not in start["carried"]:
                    self._layer_carried.discard(name)
            elif name in self._rois:
                self._rois[name].update(zip(("geometry", "axis", "index", "mask"), value), series=None, pending=None,
                                        **start["rois"][name])
        self.overlays_api.put_back(start["overlays"])

    def nifti_reorient_apply_view(self, matrix: np.ndarray, choice: Optional[dict] = None) -> None:
        """Keep ``matrix`` for this file until the program ends; no change takes a kept one away."""
        info = self.nifti_reorient_info()
        self.nifti_reorient_preview(matrix)
        self._nifti_reorient_end()
        self._render_viewer_views()  # the usual look at what waits, on the final grid
        if self._nifti_matrix is None:
            self._nifti_corrections().pop(self._nifti_key(info), None)
            self._say("orientation as in the file")
            return
        self._nifti_corrections()[self._nifti_key(info)] = {
            "matrix": self._nifti_matrix, "choice": dict(choice or {}), "affine": info.affine, "shape": info.shape}
        self._set_scan_status(NOT_SAVED)

    def nifti_reorient_save(self, matrix: np.ndarray, out: Union[str, Path], details: Optional[dict] = None,
                            progress: Optional[Callable[[int], Any]] = None) -> Path:
        """Write a NEW NIfTI (same data, corrected header, JSON file) and show it in the place of the original:
        the picture is the same, so layers, unsaved labels and ROIs stay on it."""
        info = self.nifti_reorient_info()
        self.nifti_reorient_preview(matrix)
        written = _reorient.save_reoriented(Path(info.path), Path(out), matrix, details, shown=info,
                                            progress=progress)
        new = niftiinfo.read_info(written)
        for one in (info, new):  # the original is again what its header says
            self._nifti_corrections().pop(self._nifti_key(one), None)
        root = self._nifti_dir
        if root is None or Path(root) not in written.parents:
            root = str(written.parent)
        self._nifti_matrix = None
        self._nifti_current, self._nifti_dir, self._nifti_root = new, root, root
        self._external_name, self._external_tr = new.name, new.tr
        window = self.state.viewer.window
        self._nifti_move(new.affine)  # as it reads from the file: rounded to its precision
        if window is not None:  # another name counts as another image, with its own range
            self.set_viewer_window(window)
        self._nifti_reorient_end()
        self._render_viewer_views()  # the file lies there now: what waits for this grid may return
        self._refresh_space_lock()
        self._guard("NIfTI folder", lambda: self._nifti_list(root, written))
        self._emit_viewer_event("external_opened", name=new.name)
        self._say(f"Saved {written.name}")
        return written

    def _nifti_list(self, root: str, select: Path) -> None:
        if self._view is None:
            return
        self._view.show_nifti_navigator(niftiinfo.scan_folder(root), str(select))
        self._push_nifti_back()
        if not self._dataset_open():
            self._view.set_dataset_path(Path(root))

    def _nifti_uncorrect(self) -> None:
        """The shown file is about to go: its ROIs and the zero point wait where its own header puts them."""
        start, there = self._nifti_start, self._nifti_current is not None and self._viewer_raw_volume is not None
        if start is not None and there:  # the dialog goes with its file, as by Cancel
            self.nifti_reorient_preview(start["matrix"], draw=False)
        self._nifti_reorient_end()
        if self._nifti_matrix is None:
            return
        if there:
            self.close_derived()  # while the correction is known: only the ROIs of this view return
        self._nifti_matrix = None
        if self._nifti_current is not None and there:
            self._nifti_move(self._nifti_current.affine, draw=False)

    def _nifti_of_view(self, roi: dict) -> bool:
        """True when ``roi`` was last shown over this file with the very correction it is drawn with now."""
        info, matrix, had = self._nifti_current, self._nifti_matrix, roi.get("matrix")
        return (info is not None and matrix is not None and had is not None and roi.get("on") == str(info.path)
                and bool(np.allclose(had, matrix, rtol=0.0, atol=1e-9)))

    def _nifti_roi_in_file(self, roi: dict) -> dict:
        """``roi`` as it is kept on the disk after "Apply to view only", which changes nothing kept: one that lies
        on the corrected file is written where the file's own header puts it. Never asked during the dialog."""
        info, matrix = self._nifti_current, self._nifti_matrix
        if (info is None or matrix is None or roi["mask"] is None or roi.get("grid") is None
                or not self._nifti_of_view(roi)):
            return roi
        here = _reorient.centered_affine(matrix, info.affine, info.shape)
        if not _same_roi_grid(roi["grid"], _file_grid(here, info.shape)):
            return roi
        shape = tuple(int(n) for n in info.shape[:3])
        return {**roi, **_roi_moved(roi, _voxel_map(info.affine, here, shape), _file_grid(info.affine, shape))}

    def _nifti_join(self, lid: str, shape: tuple, affine: np.ndarray) -> None:
        """A file on the very grid of the shown one (a mask of it) lies on it, also when that is corrected."""
        info = self._nifti_current
        if (info is None or self._external_name is None or self._viewer_raw_affine is None
                or tuple(shape[:3]) != tuple(info.shape[:3])
                or not np.allclose(affine, info.affine, rtol=0.0, atol=1e-4)):
            return
        if self._nifti_start is not None:
            self._nifti_start["layers"].add(lid)
        if self._nifti_matrix is not None:
            layer = self._layers.get(lid)
            link = np.asarray(self._viewer_raw_affine, dtype=float) @ np.linalg.inv(info.affine)
            self._carry_layer(layer, link, layer.space)
            self._render_viewer_views()

    def _nifti_move(self, affine: np.ndarray, *, draw: bool = True,
                    settle: Optional[Callable[[], None]] = None) -> None:
        """Give the shown file another affine. Its layers, ROIs, crosshair and zero point keep their voxels.
        Only an explicit preview can carry a local underlay. A shared underlay always defines the space.
        ``settle`` runs when all is moved, before anything is drawn."""
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        self.close_derived()
        new, was = np.array(affine, dtype=float), np.asarray(self._viewer_raw_affine, dtype=float)
        if np.allclose(new, was, rtol=0.0, atol=1e-9):
            self._viewer_raw_affine = new
            if settle is not None:
                settle()
            if draw:
                self._render_viewer_views()
            return
        if self._reg is not None:
            self.cancel_registration()
        self._grid_changed()  # while the old grid is still known
        self._reset_voxel_timecourse()
        self._clear_frame_cache()
        shape = tuple(int(n) for n in np.shape(self._viewer_raw_volume)[:3])
        link = new @ np.linalg.inv(was)
        voxels = _voxel_map(new, was, shape)
        start, sources = self._nifti_start, self.__dict__.get("_layer_source", {})
        for lid in self._layers.ids()[1:]:
            own = lid in self._nifti_ids() or (sources.get(lid) or {}).get("type") == "scan"
            if start is None or not own or lid in start["layers"]:
                layer = self._layers.get(lid)
                self._carry_layer(layer, link, layer.space)
        under = self._underlay
        if (start is not None and self._nifti_local_underlay()
                and start["underlay"] == (self._ul_choice, self._ul_file)):
            placed = link @ under["affine"]
            data, shown_affine = reorient_to_ras(under["data"], placed)
            self._underlay = {**under, "data": data, "affine": shown_affine, "raw_affine": link @ under["raw_affine"]}
        # Rebuild the render grid at the same fractional raw underlay voxel.
        self._ul_grid = self._ul_cursor = None
        self._viewer_raw_affine = new
        volume = np.asarray(self._reorient_viewer_volume())
        self._viewer_volume, self._viewer_shape = volume, volume.shape
        st = self.state.viewer
        st.x_index, st.y_index, st.z_index = (
            int(v) for v in (voxels @ [st.x_index, st.y_index, st.z_index, 1.0])[:3])
        self._update_viewer_indices_from_shape()
        base, shown = self._layers.base, self._display_grid()
        if base is not None and shown is not None and base.space == shown.space:
            # moved here: a new base layer would take the others off the list and put them back
            base.affine, base.shape = np.array(shown.affine), tuple(shown.shape) + tuple(base.shape[3:])
        self._roi_after = self._roi_carry = None
        grid = self._roi_grid()
        moved = [roi for roi in self._rois.values() if roi["mask"] is not None]
        for roi in self._rois.values():
            self._roi_stamp(roi)  # it goes with the correction
            if roi["mask"] is None:  # still to be drawn, on what is shown
                roi["grid"] = grid
            else:
                roi.update(_roi_moved(roi, voxels, grid), series=None, pending=None)
        point = self._center
        if point is not None and point["dataset"][0] == "nifti":
            there = {name: (link @ np.append(point[name], 1.0))[:3] for name in ("world", "physical")}
            self._center = {**point, **there, "view": None}
        if settle is not None:
            settle()
        if not draw:
            return
        self._render_viewer_views()
        self._emit_viewer_event("viewer_ready", scan_id=None, reco_id=None, shape=tuple(volume.shape))
        for roi in moved:
            self._emit_viewer_event("roi_changed", id=roi["id"])

    # ----- GUI callbacks -----

    def on_nifti_reorient(self) -> None:
        opener = getattr(self._view, "open_reorient_dialog", None)

        def start() -> None:
            self.nifti_reorient_info()
            if callable(opener):
                try:
                    opener(self)
                except Exception:
                    self._nifti_reorient_stop()  # without a window nothing would end it
                    raise

        self._guard("Reorient", start)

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
        # Both actions share this callback. A click runs in DeferredOpen, whereas "Show as image"
        # flushes it before calling us, even when its target is already selected.
        opener = getattr(getattr(self._view, "nifti_nav", None), "_opener", None)
        browsing = opener is not None and opener._running
        self._guard("NIfTI file", lambda: self.nifti_show(path, keep_layers=browsing))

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
