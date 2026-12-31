"""Zero point of the position display (for example the AC): "From zero" counts from it.

``MosaicCenterMixin`` is a base of ``ViewerController``. The point is kept in world coordinates (mm) with the
dataset and the space it belongs to. The point of a study is also kept with the study's work
(``keeping.py``). Within one Bruker
dataset it is also kept in scanner space, so that another scan, reco, space, subject type, pose or flip shows
it at the same place (the same voxel after a flip), whatever the shown grid's affine says. A NIfTI takes a
``subject_ras`` point as it is (its world). Where no such link exists the point is cleared, and the status bar
says so.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence, Tuple

import numpy as np

from brkraw_viewer.core.position import plane_values
from brkraw_viewer.core.slice_distance import distance_texts, slice_distances
from brkraw_viewer.utils.orientation import ras_display_affine

OUTSIDE_NOTE = "The zero point lies outside this volume"
CLEARED = "Zero point cleared: "
ZERO_SET = "Zero point set at the crosshair."


class MosaicCenterMixin:
    # class-level defaults: code paths work on instances built without __init__
    _center: Optional[dict] = None  # dataset, scan, space, flips, view, world, scanner, physical
    _center_note: Optional[str] = None  # why the point was cleared, for a status line written after the render
    _center_tag_of: Any = None  # the raw affine object ``_center_tag_value`` was read for
    _center_tag_value: Optional[tuple] = None  # (dataset, scan, space) of that affine
    _center_unlinked: Optional[tuple] = None  # the view a kept scanner point found no link for

    def _center_tag(self) -> tuple:
        """``(dataset, scan, space)`` of the loaded affine, read when it arrives (a space or scan already
        chosen but not loaded yet does not count)."""
        affine = self._viewer_raw_affine
        if self._center_tag_value is None or affine is None or affine is not self._center_tag_of:
            if self._nifti_current is not None:
                path = str(self._nifti_current.path)
                dataset, scan = ("nifti", self._nifti_root or str(Path(path).parent)), ("nifti", path)
            elif self._external_name is not None:
                dataset = scan = ("external", self._external_name)
            else:
                ds = self.state.dataset
                dataset = ("study", str(ds.path))
                scan = (ds.selected_scan_id, ds.selected_reco_id, self.state.viewer.slicepack_index)
            self._center_tag_of = affine
            self._center_tag_value = (dataset, scan, self._underlay_space_key())
        return self._center_tag_value

    def _center_flips(self) -> tuple:
        st = self.state.viewer
        return bool(st.flip_x), bool(st.flip_y), bool(st.flip_z)

    def _center_grid(self) -> Optional[tuple]:
        """``(display affine, raw shape)`` of the scan image (the one a derived image replaces), or None."""
        if self._derived_name is None:
            grid = self._display_grid()
            raw = self._viewer_raw_volume
            return None if grid is None else (grid.affine, grid.shape if raw is None else np.shape(raw)[:3])
        snap = self._derived_snap
        shape = np.shape(snap["raw"])[:3]
        return ras_display_affine(np.asarray(snap["affine"], dtype=float), shape), shape

    def _center_affines(self, scan: tuple, space: tuple, flips: tuple) -> Optional[tuple]:
        """Affines of the raw voxels of ``scan``: scanner, ``space`` and ``space`` with ``flips`` (the one the
        shown data is oriented by). None when the scan cannot give them."""
        from ..workers.convert_worker import _filter_hook_kwargs, _resolve_affine_for_space

        try:
            sid, rid, pack = scan
            loader = self.dataset.get_scan(int(sid))
            if loader is None:
                return None
            hook_args = dict(self._viewer_hook_args or {}) if self._viewer_hook_enabled else {}

            def one(affine: Any) -> np.ndarray:
                if isinstance(affine, tuple):
                    affine = affine[int(pack or 0) if 0 <= int(pack or 0) < len(affine) else 0]
                out = np.array(affine, dtype=float)
                if out.shape != (4, 4) or not np.all(np.isfinite(out)):
                    raise ValueError(f"affine of scan {sid}: got {affine!r}, expected a 4x4 matrix")
                return out

            def shown(flip: tuple) -> np.ndarray:  # as the load worker resolves the chosen space
                name, subject_type, subject_pose = space
                return one(_resolve_affine_for_space(
                    loader, reco_id=int(rid), space=name, subject_type=subject_type, subject_pose=subject_pose,
                    flip_x=flip[0], flip_y=flip[1], flip_z=flip[2], hook_args=hook_args,
                ))

            # the link space itself: asked directly, never replaced by the raw affine
            kwargs = _filter_hook_kwargs(loader.get_affine, hook_args)
            scanner = one(loader.get_affine(int(rid), space="scanner", **kwargs))
            return scanner, shown((False, False, False)), shown(flips)
        except Exception:
            return None

    def _center_link(self, scan: tuple, space: tuple, flips: tuple, grid: tuple) -> Optional[tuple]:
        """``(shown world from scanner, unflipped space world from scanner)`` matrices, or None."""
        affines = self._center_affines(scan, space, flips)
        if affines is None:
            return None
        scanner, plain, used = affines
        shown, raw_shape = grid
        try:
            to_raw = np.linalg.inv(used) @ ras_display_affine(used, raw_shape)  # display voxel to raw voxel
            raw_from_scanner = np.linalg.inv(scanner)
            return shown @ np.linalg.inv(to_raw) @ raw_from_scanner, plain @ raw_from_scanner
        except (np.linalg.LinAlgError, ValueError):
            return None

    def _center_clear_with(self, reason: str) -> None:
        self._center = None
        self._center_note = CLEARED + reason
        self._say(self._center_note)

    def _center_sync(self) -> None:
        """Bring the point to what is loaded now: keep it, convert it or clear it."""
        if self._viewer_volume is None or self._derived_name is not None:
            return  # a derived image lies in the world of its scan
        dataset, scan, space = self._center_tag()  # first: read when the affine arrives
        lookup = getattr(self, "_keep_zero_record", None)
        record = None if lookup is None else lookup()
        if self._center is None and record is None:
            return
        grid = self._center_grid()
        if grid is None:
            return
        flips = self._center_flips()
        if record is not None and dataset == ("study", str(self.state.dataset.path)):
            self._center_put_back(record, dataset, scan, space, flips, grid)
        point = self._center
        if point is None:
            return
        view = (scan, space, flips, np.asarray(grid[0], dtype=float).tobytes())
        if dataset == point["dataset"] and view == point["view"]:
            return
        same_view = dataset == point["dataset"] and scan == point["scan"] and space == point["space"]
        both_ras = point["space"][0] == "subject_ras" and space[0] == "subject_ras"
        world, scanner, physical = point["world"], point["scanner"], point["physical"]
        if dataset[0] == "nifti" and not same_view:
            if not both_ras:
                self._center_clear_with("a NIfTI keeps it only from subject_ras.")
                return
            world, scanner = physical, None
        elif dataset != point["dataset"]:
            self._center_clear_with("another dataset is shown.")
            return
        elif dataset[0] == "study":
            link = None if scanner is None else self._center_link(scan, space, flips, grid)
            if link is not None:
                world = (link[0] @ np.append(scanner, 1.0))[:3]
                physical = (link[1] @ np.append(scanner, 1.0))[:3]
            elif not same_view or flips != point["flips"]:  # without a link a flip cannot be followed either
                self._center_clear_with("it cannot be carried to this scan, space or flip.")
                return
        self._center = {"dataset": dataset, "scan": scan, "space": space, "flips": flips, "view": view,
                        "world": world, "scanner": scanner, "physical": physical,
                        "stand_in": point.get("stand_in", False)}

    def _center_put_back(self, record: dict, dataset: tuple, scan: tuple, space: tuple, flips: tuple,
                         grid: tuple) -> None:
        """The kept point of the study takes the place of no point, of one of another dataset or of one that only
        stands in for it, where it can be shown; the sync that follows carries it to what is loaded."""
        point = self._center
        if point is not None and point["dataset"] == dataset and not point.get("stand_in"):
            return
        if "scanner" in record:
            view = (dataset, scan, space, flips, np.asarray(grid[0], dtype=float).tobytes(),
                    bool(self._viewer_hook_enabled))
            if view == self._center_unlinked:
                return  # asked before: this view cannot show it
            if self._center_link(scan, space, flips, grid) is None:
                self._center_unlinked = view
                return
            here = record["scanner"]  # "view" None: the sync carries it from the scanner to what is loaded
            self._center = {"dataset": dataset, "scan": scan, "space": space, "flips": flips, "view": None,
                            "world": here, "scanner": here, "physical": here}
        elif (scan, space, flips) == (record["scan"], record["space"], record["flips"]):
            here = record["world"]
            self._center = {"dataset": dataset, "scan": scan, "space": space, "flips": flips, "view": None,
                            "world": here, "scanner": None, "physical": here}

    def mosaic_center(self) -> Optional[Tuple[float, float, float]]:
        """The center point in world mm of the shown space, or None."""
        if self._center is None:
            return None
        x, y, z = (float(v) for v in self._center["world"])
        return x, y, z

    def set_mosaic_center(self, world: Sequence[float]) -> None:
        """Set the point (world mm of the shown space), show "From zero" and redraw; ValueError without an image."""
        self._center_set(world)
        self._position_mode = "zero"
        self._render_viewer_views()

    def _position_zero_here(self) -> None:
        """Zero point at the crosshair, said in the status bar (no draw)."""
        cursor = self._tile_cursor() or self._position_cursor()
        if cursor is None:
            return
        grid, voxel = cursor
        self._center_set((grid.affine @ np.append(np.asarray(voxel, dtype=float), 1.0))[:3], auto=True)
        note = self._center_note
        keep = note is not None and note.startswith(CLEARED) and not note.endswith(ZERO_SET)
        self._center_note = f"{note} {ZERO_SET}" if keep else ZERO_SET
        self._say(self._center_note)

    def _center_set(self, world: Sequence[float], *, auto: bool = False) -> None:
        if self._viewer_volume is None:
            raise ValueError("center: got no loaded image, expected a loaded scan")
        point = np.array(world, dtype=float)
        if point.shape != (3,) or not np.all(np.isfinite(point)):
            raise ValueError(f"center: got {world!r}, expected three finite numbers")
        dataset, scan, space = self._center_tag()
        grid, flips = self._center_grid(), self._center_flips()
        if grid is None:
            raise ValueError("center: got no display grid, expected a loaded scan")
        scanner, physical = None, point
        link = self._center_link(scan, space, flips, grid) if dataset[0] == "study" else None
        if link is not None:
            try:
                scanner = (np.linalg.inv(link[0]) @ np.append(point, 1.0))[:3]
                physical = (link[1] @ np.append(scanner, 1.0))[:3]
            except np.linalg.LinAlgError:
                scanner = None
        view = (scan, space, flips, np.asarray(grid[0], dtype=float).tobytes())
        self._center = {"dataset": dataset, "scan": scan, "space": space, "flips": flips, "view": view,
                        "world": point, "scanner": scanner, "physical": physical}
        keep = getattr(self, "_keep_zero_set", None)
        if keep is not None:
            keep(self._center, auto)

    def clear_mosaic_center(self) -> None:
        """Remove the zero point; "From zero" turns back to "Number" (it would set a new one at once)."""
        lookup = getattr(self, "_keep_zero_record", None)
        if self._center is None and self._position_mode != "zero" and (lookup is None or lookup() is None):
            return
        self._center = None
        cleared = getattr(self, "_keep_zero_cleared", None)
        if cleared is not None:
            cleared()
        if self._position_mode == "zero":
            self._position_mode = "number"
        self._render_viewer_views()

    def on_viewer_mosaic_center_set(self) -> None:
        """Zero here: the point of the shown grid under the crosshair, or the scan voxel a mosaic tile chose."""
        cursor = self._tile_cursor() or self._position_cursor()
        if cursor is None:
            return
        grid, voxel = cursor
        self.set_mosaic_center((grid.affine @ np.append(np.asarray(voxel, dtype=float), 1.0))[:3])

    def on_viewer_mosaic_center_clear(self) -> None:
        self.clear_mosaic_center()

    def _center_label_tiles(self, axis: int, tiles: list) -> None:
        """Give each tile dict its position text (``label``) for "Scanner" and "From zero"; a zero point
        outside the volume also a ``note``. The tiles are slices of the shown scan, also over an underlay."""
        self._center_sync()
        mode = self._position_mode
        if mode == "number" or not tiles:
            return
        grid = self._display_grid()
        if grid is None:
            return
        frame = self._position_frame(mode, grid)
        if frame is None:
            return
        outside = False
        if mode == "zero":
            values, outside = slice_distances(frame, grid.shape[axis], axis, (0.0, 0.0, 0.0))
        else:
            values = plane_values(frame, grid.shape[axis], axis)
        for info, text in zip(tiles, distance_texts([values[t["index"]] for t in tiles])):
            info["label"] = text
            if outside:
                info["note"] = OUTSIDE_NOTE
