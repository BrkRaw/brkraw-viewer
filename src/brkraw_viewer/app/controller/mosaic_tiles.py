"""The mosaic's tiles: one slice of the SHOWN SCAN each, with and without an underlay.

``MosaicTilesMixin`` is a base of ``ViewerController``. Without an underlay a tile is the scan's own plane. Over
an underlay it is a plane of the *tile grid* T (``core.underlay.tile_grid``): the slices of the scan, each cut
finer within the slice to the resolution of the underlay; behind the scan lies the one underlay slice nearest
to the center of the scan slice. T is only a rule for reading single pixels, so it is as fine as the underlay;
where a whole plane is made of it (border lines, outlines, a movie) its sides are limited.

A tile is first a :class:`TileSource`: its size and what its picture depends on. The screen asks it for the
image pixels that it shows only, and not at all while the source's key is the one already drawn. The movie and
the tests take whole planes (``viewer_mosaic_tiles``).
"""
from __future__ import annotations

import logging
import weakref
from typing import Any, Callable, List, Optional, Sequence, Tuple

import numpy as np

from brkraw_viewer.core import colormaps
from brkraw_viewer.core import underlay as _ul
from brkraw_viewer.core.resample import Grid, display_to_layer_matrix, grid_matrix, sample_slice
from brkraw_viewer.core.window import normalize_window

logger = logging.getLogger(__name__)

#: slice axis letter -> (plane, axis, (row axis, column axis) of the plane)
_TILE_PLANES = {"z": ("xy", 2, (1, 0)), "y": ("xz", 1, (2, 0)), "x": ("zy", 0, (1, 2))}
_PLANE_AXIS = {"xy": "z", "xz": "y", "zy": "x"}


class _Same:
    """Compares by the array itself, without keeping it in memory."""

    __slots__ = ("_ref",)

    def __init__(self, obj: Any) -> None:
        try:
            self._ref = weakref.ref(obj)
        except TypeError:
            self._ref = lambda: obj

    def __eq__(self, other: object) -> bool:
        mine = self._ref()
        return mine is not None and isinstance(other, _Same) and mine is other._ref()

    __hash__ = None  # type: ignore[assignment]


def _same(obj: Any) -> Any:
    return None if obj is None else _Same(obj)


def _frozen(value: Any) -> Any:
    """A field of a layer or style as something that can be compared."""
    return value.tobytes() if isinstance(value, np.ndarray) else repr(value)


def _colors(name: str) -> tuple:
    """A colormap as it is now: a saved one may be other colors under the same name."""
    return name, colormaps.definition(name) if name in colormaps.saved_names() else None


#: Fields of a layer that no picture shows, or that ``_layer_look`` puts into the key in another form.
_NOT_DRAWN = frozenset(("name", "source", "dtype", "nbytes", "editable", "visible", "frames", "frame_policy",
                        "fixed_frame", "shape", "affine", "transform", "threshold_layer"))
_COLOR_FIELDS = frozenset(("cmap", "window", "negative", "neg_cmap", "neg_window"))


def _style_fields(style: Any, unused: frozenset) -> tuple:
    """The fields of a layer or style that its picture depends on, without ``unused`` and those that are off."""
    fields = {k: v for k, v in vars(style).items() if k not in unused}
    if colormaps.is_discrete(fields.get("cmap", "")):  # a color per number: no range, no negative side
        fields.pop("window", None)
        fields.pop("negative", None)
    if not fields.get("negative"):
        fields.pop("neg_cmap", None)
        fields.pop("neg_window", None)
    maps = [_colors(fields[k]) for k in ("cmap", "neg_cmap") if k in fields]
    return tuple((k, _frozen(v)) for k, v in fields.items()), maps


def _on_slice(layer: Any, shape: Sequence[int], grid: Grid, axis: int, index: int) -> bool:
    """False when no voxel of a layer of ``shape`` lies on slice ``index`` of ``grid`` (True when in doubt)."""
    try:
        if layer.space != grid.space:
            return True
        sides = [(0, n - 1) for n in grid.shape]
        sides[axis] = (index, index)
        corners = np.array([[x, y, z] for x in sides[0] for y in sides[1] for z in sides[2]], dtype=float)
        m = display_to_layer_matrix(grid.affine, layer.placed_affine)
        at = corners @ m[:3, :3].T + m[:3, 3]
        ends = np.asarray(shape[:3], dtype=float) - 0.5
        return bool(np.all((at.max(axis=0) >= -0.5 - 1e-3) & (at.min(axis=0) <= ends + 1e-3)))
    except Exception:
        return True


class TileSource:
    """A tile before its pixels are made.

    ``shape``: rows and columns of the whole plane. ``key()``: what the picture depends on now, apart from its
    size on the screen. ``planes(pick)``: ``(base, layers)`` as ``ViewportCanvas.set_view`` takes them, of the
    whole plane (``pick`` None) or of the pixels where the rows and columns of ``pick`` cross; border lines
    always belong to the whole plane. ``whole``: the colors need the whole plane.
    """

    __slots__ = ("shape", "window", "whole", "key", "planes")

    def __init__(self, shape: Tuple[int, int], window: Optional[tuple], whole: bool, key: Callable[[], tuple],
                 planes: Callable[..., Tuple[np.ndarray, list]]) -> None:
        self.shape, self.window, self.whole, self.key, self.planes = shape, window, whole, key, planes


class MosaicTilesMixin:
    # class-level defaults: code paths work on instances built without __init__
    _tile_roi: Optional[int] = None  # the slice of the tile a ROI is being set on
    _tile_problem: str = ""
    _tile_generation: int = 0  # invalidate all sources and pictures of a failed draw

    def _tiles_changed(self, layer_id: str) -> None:
        """The voxels of a layer may have changed in place: no tile picture made with it before is used again.

        To be called before the draw that shows the change. The counts outlive the layer: its id may return."""
        counts = self.__dict__.setdefault("_tile_voxels", {})
        counts[layer_id] = counts.get(layer_id, 0) + 1

    def _mosaic_shown(self) -> bool:
        """True while the mosaic is the layout on the screen (registration keeps its slice planes)."""
        if self._reg is not None:
            return False
        panel = getattr(self._view, "viewer_right_panel", None)
        try:
            return bool(panel().viewport_layout().layout == "mosaic") if callable(panel) else False
        except Exception:
            return False

    # ----- geometry -----

    def _tile_lines(self) -> bool:
        """True when a shown layer draws border lines or an outline: these need the whole plane."""
        return any(layer.visible and (layer.borders if layer.kind == "label" else
                                      layer.kind == "image" and layer.threshold is not None and layer.outline)
                   for layer in list(self._layers)[1:])

    def _tile_grid(self, axis: int, whole: bool = False) -> Optional[Tuple[Grid, Tuple[int, int, int], Grid]]:
        """``(tile grid, its cut of a scan voxel, grid of the scan)`` over an underlay, else None. ``whole``:
        whole planes will be made; the tiles on the screen need them for lines only."""
        shown = self._display_grid() if self._underlay_usable() else None
        if shown is None:
            return None
        limit = _ul.MAX_TILE_DIM if whole or self._tile_lines() else None
        return (*_ul.tile_grid(shown, self._under_grid(shown), axis, limit), shown)

    def _tile_index(self) -> tuple:
        """The crosshair as a voxel of the shown scan."""
        st = self.state.viewer
        shape = np.shape(self._viewer_volume)[:3]
        return tuple(min(max(int(v), 0), int(n) - 1) for v, n in zip((st.x_index, st.y_index, st.z_index), shape))

    def _tile_crosshair(self, tile: Grid, shown: Grid) -> tuple:
        """The crosshair as a tile pixel: at the cursor of the slice views while it lies in the crosshair's scan
        voxel, else (that voxel lies beside the underlay) at the center of the voxel."""
        voxel = self._tile_index()
        if self._ul_active() and self._ul_cursor_key is not None:
            at = self._ul_point_in(shown.affine)
            if np.array_equal(np.floor(at + 0.5), voxel):
                return _ul.view_index_of(shown.affine, at, tile.affine, tile.shape)
        return _ul.view_index_of(shown.affine, voxel, tile.affine, tile.shape)

    def viewer_mosaic_scan(self) -> Optional[Tuple[tuple, tuple]]:
        """``(shape, crosshair voxel)`` of the shown scan, which the mosaic counts in; over an underlay the sliders
        of the slice views count the underlay's slices. None without an image."""
        if self._viewer_volume is None or np.ndim(self._viewer_volume) < 3:
            return None
        return tuple(int(n) for n in np.shape(self._viewer_volume)[:3]), self._tile_index()

    # ----- making the tiles -----

    def viewer_mosaic_tiles(self, orientation_axis: str, indices: Sequence[int]) -> list:
        """Planes for the mosaic tiles: one slice of the shown scan per index along ``orientation_axis`` ('x',
        'y' or 'z'), at their native size.

        Returns dicts ``index, base, res, crosshair, window, layers`` and ``voxel``, the (x, y, z) of the shown
        scan at that slice. With a position in mm also ``label`` (the distance text) and, when the zero point
        lies outside the volume, ``note``.
        """
        tiles = self.viewer_mosaic_sources(orientation_axis, indices, whole=True)
        for info in tiles:
            info["base"], info["layers"] = info.pop("source").planes(None)
        return tiles

    def viewer_mosaic_sources(self, orientation_axis: str, indices: Sequence[int], *,
                              whole: bool = False) -> List[dict]:
        """As ``viewer_mosaic_tiles``, but with a :class:`TileSource` as ``source`` in place of ``layers``;
        ``base`` only has the size of the plane. ``whole``: the sources will be asked for whole planes, whose
        size over an underlay is limited."""
        if whole:  # movie/export errors go back to their caller
            return self._build_tiles(orientation_axis, indices, whole=True)
        try:
            return self._build_tiles(orientation_axis, indices, whole=False)
        except Exception as exc:
            self._tile_failed(exc)
            return []  # the panel clears the mosaic

    def _tile_failed(self, exc: Exception) -> None:
        logger.warning("Mosaic drawing failed: %s", exc, exc_info=True)
        self._tile_generation += 1
        self._tile_problem = f"Mosaic drawing failed: {str(exc) or type(exc).__name__}"
        if self._view is not None:
            self._view.set_viewer_status(self._tile_problem)
            self._show_draw_problem(self._tile_problem)

    def _tile_recovered(self) -> None:
        previous, self._tile_problem = self._tile_problem, ""
        if previous and self._view is not None:
            self._clear_ul_status(previous)
            self._view.set_viewer_status("")

    def _build_tiles(self, orientation_axis: str, indices: Sequence[int], *, whole: bool) -> List[dict]:
        vol = self._viewer_volume
        if orientation_axis not in _TILE_PLANES or vol is None or self._is_lost_frame():
            return []
        plane, axis, (ra, ca) = _TILE_PLANES[orientation_axis]
        shown = self._shown_frame(vol)
        data = shown["data"]
        if data.ndim < 3:
            return []
        grid = self._display_grid()
        self._tile_pass_begins(grid, shown["rgb_on"])
        cut = self._tile_grid(axis, whole)
        if cut is None and self._ul_choice is not None and self._ul_visible:
            if not self._underlay_usable():
                return []  # still loading
            raise ValueError("no tile grid for the underlay")
        voxel = self._tile_index()
        if cut is None:
            shape, res3, cross, window = data.shape[:3], self._viewer_res, voxel, shown["window"]
            colors = not shown["rgb_on"] and normalize_window(window) is None  # taken from the whole plane
        else:
            tile = cut[0]
            shape = tile.shape
            res3 = tuple(float(np.linalg.norm(tile.affine[:3, k])) for k in range(3))
            cross = self._tile_crosshair(tile, cut[2])
            low, high = self._ul_window or self._underlay["window"]
            window, colors = (float(low), float(high)), False
        size = (int(shape[ra]), int(shape[ca]))
        st = self.state.viewer
        out: List[dict] = []
        for index in indices:
            index = int(index)
            if not 0 <= index < int(data.shape[axis]):
                continue
            at = [int(st.x_index), int(st.y_index), int(st.z_index)]
            at[axis] = index
            out.append({
                "index": index,
                "voxel": tuple(at),
                "base": np.broadcast_to(np.uint8(0), size),
                "res": (res3[ra], res3[ca]),
                "crosshair": (int(cross[ra]), int(cross[ca])),
                "window": window,
                "source": self._tile_source(plane, axis, index, size, colors, shown, grid, cut, window,
                                            screen=not whole),
            })
        self._center_label_tiles(axis, out)
        return out

    def _tile_pass_begins(self, grid: Optional[Grid], rgb_on: bool) -> None:
        """Once for all tiles: the base layer and the extension overlays belong to the shown scan."""
        if grid is None:
            return
        try:
            if not rgb_on:
                self._sync_base_layer(grid)
            self.overlays_api.check_grid(
                grid, (self.state.dataset.selected_scan_id, self.state.dataset.selected_reco_id))
        except Exception as exc:
            logger.warning("Mosaic layers failed: %s", exc, exc_info=True)

    def _tile_source(self, plane: str, axis: int, index: int, size: Tuple[int, int], whole: bool, shown: dict,
                     grid: Optional[Grid], cut: Optional[tuple], window: Optional[tuple], *, screen: bool) -> TileSource:
        rgb_on = shown["rgb_on"]  # its channels are drawn as they are, without a window
        generation = self._tile_generation
        frame = (generation, plane, index, _same(self._viewer_volume), shown["key"], rgb_on,
                 None if rgb_on else shown["window"], None if rgb_on and cut is None else window,
                 None if grid is None else (grid.shape, grid.affine.tobytes(), grid.space),
                 None if cut is None else cut[1])

        def failed(exc: Exception) -> None:
            self._tile_failed(exc)

            def clear() -> None:
                # show_tiles may still be iterating over the tiles. A resize can
                # also sample them later, outside the controller's redraw.
                if self._tile_problem and self._mosaic_shown():
                    self._view.set_viewer_views({})

            if self._view is not None:
                self._view.after(0, clear)

        def key() -> tuple:
            try:
                return frame + self._tile_look(plane, axis, index, shown, grid, cut)
            except Exception as exc:
                if not screen:
                    raise
                if generation == self._tile_generation:
                    failed(exc)
                return frame

        def planes(pick: Optional[tuple] = None) -> Tuple[np.ndarray, list]:
            if not screen:
                return self._tile_planes(plane, axis, index, shown, grid, cut, window, pick)
            if generation == self._tile_generation:
                try:
                    result = self._tile_planes(plane, axis, index, shown, grid, cut, window, pick)
                except Exception as exc:
                    failed(exc)
                else:
                    if self._tile_problem:
                        self._tile_recovered()
                    return result
            # Finish the current canvas callback without showing the scan alone.
            shape = size if pick is None else tuple(map(len, pick))
            return np.broadcast_to(np.uint8(0), shape), []

        return TileSource(size, window, whole, key, planes)

    def _tile_look(self, plane: str, axis: int, index: int, shown: dict, grid: Optional[Grid],
                   cut: Optional[tuple]) -> tuple:
        """What the tile of slice ``index`` shows besides the scan's frame, as it is now.

        The parts of the key of a tile, and the tiles that a change of each reaches:

        - volume, frame, RGB, windows, grids (in ``_tile_source``): all; plane and slice: the tile itself
        - size on the screen, zoom, smooth resize (in ``TileCanvas``): all
        - style of the scan, background where it is seen, voxels of the
          scan changed in place: all
        - a layer (style, place, frame, voxels, colors, the layer it takes its threshold from) and the order of
          the layers: the tiles whose slice it lies on, none while it is hidden
        - an extension overlay: the one slice of the one plane it was set on
        - a fit preview: the slices of its visible label, even when the label has no fill or borders
        - style, voxels and place of the underlay: tiles with a slice of it, none while it is hidden; hiding it: all
        """
        layers = []
        if grid is not None and not shown["rgb_on"]:
            onto, nearest = (grid, False) if cut is None else (cut[0], not self.state.viewer.style.smooth)
            looks = (self._layer_look(layer, onto, nearest, axis, index) for layer in list(self._layers)[1:])
            layers = [look for look in looks if look is not None]
            outline = self._fit_outline() if self._fit_preview is not None else None
            if outline is not None:
                layer, mask = outline
                if layer.visible and _on_slice(layer, mask.shape, onto, axis, index):
                    layers.append(("fit", self._fit_revision, layer.id, layer.space, layer.placed_affine.tobytes()))
        entries = [] if grid is None else [
            e for k, e in self.overlays_api._store.items() if k[1] == plane and e.slice_index == index]
        extra = [(e.seq, _colors(e.cmap) if e.kind == "param" else None)
                 for e in sorted(entries, key=lambda e: (e.zindex, e.seq))]
        base = self._layers.base
        changed = 0 if base is None else self.__dict__.get("_tile_voxels", {}).get(base.id, 0)
        return changed, self._scan_look(shown, cut), layers, extra, self._under_look(axis, index, cut)

    def _scan_look(self, shown: dict, cut: Optional[tuple]) -> tuple:
        """Style of the scan and the background, as far as they are drawn (the windows are in the frame)."""
        style = self.state.viewer.style
        if cut is not None:
            fields = (style.alpha, style.interpolation) if shown["rgb_on"] else _style_fields(
                style, frozenset(("window",)))
            return fields, self.viewer_background()
        if shown["rgb_on"]:
            return ()
        covered = (style.cmap == "gray" and style.alpha >= 1.0 and not style.negative
                   and not np.issubdtype(shown["data"].dtype, np.floating))  # no pixel can be empty
        return (_style_fields(style, frozenset(("window", "interpolation"))),
                None if covered else self.viewer_background())

    def _under_look(self, axis: int, index: int, cut: Optional[tuple]) -> Optional[tuple]:
        """The underlay behind the scan slice."""
        if cut is None:
            return None
        ul, under = self._underlay, self._under_grid(cut[2])
        along, at = _ul.nearest_underlay_slice(cut[0], under, axis, index)
        if not 0 <= at < under.shape[along]:
            return (True,)
        return (True, _same(ul["data"]), np.asarray(ul["affine"]).tobytes(),
                _style_fields(self._ul_style, frozenset(("window",))))

    def _layer_look(self, layer: Any, grid: Grid, nearest: bool, axis: int, index: int) -> Optional[tuple]:
        """What slice ``index`` of ``grid`` shows of a layer; None when nothing of it is drawn there.
        ``nearest``: images are sampled so, whatever they are set to."""
        data = self._layer_data.get(layer.id)
        if not layer.visible or data is None or layer.id in self._layer_held:
            return None
        label, image = layer.kind == "label", layer.kind == "image"
        lines = layer.borders if label else image and layer.threshold is not None and layer.outline
        if not lines and not (layer.alpha > 0.0 and (layer.fill or not label)):
            return None
        # an image sampled to nearest is drawn as 0 outside its voxels; all others are transparent there
        zeros = image and (nearest or layer.interpolation == "nearest" or colormaps.is_discrete(layer.cmap))
        if not zeros and not _on_slice(layer, data.shape, grid, axis, index):
            return None
        unused = set(_NOT_DRAWN)
        if not image:
            unused |= _COLOR_FIELDS
        if not image or layer.threshold is None:
            unused |= {"threshold", "below", "outline"}
        if not lines:
            unused.add("border_color")
        if layer.kind == "rgb":
            unused.add("transparency")
        if label and not layer.fill:
            unused.add("alpha")  # lines are opaque
        source = None
        if image and layer.threshold is not None and layer.threshold_layer in self._layers.ids():
            source = self._layer_voxels_look(self._layers.get(layer.threshold_layer))
        return (_style_fields(layer, frozenset(unused)), self._layer_voxels_look(layer), source,
                repr(self._layer_custom_colors.get(layer.id)) if label else None)

    def _layer_voxels_look(self, layer: Any) -> tuple:
        """Which voxels of a layer are drawn, and where."""
        return (_same(self._layer_data.get(layer.id)), self.__dict__.get("_tile_voxels", {}).get(layer.id, 0),
                self._layers.frame_for(layer.id, int(self.state.viewer.frame_index)),
                layer.space, layer.placed_affine.tobytes())

    def _tile_planes(self, plane: str, axis: int, index: int, shown: dict, grid: Optional[Grid],
                     cut: Optional[tuple], window: Optional[tuple], pick: Optional[tuple]) -> Tuple[np.ndarray, list]:
        """``(base, layers)`` of one tile; this plane only, and of it only the picked pixels."""
        data, rgb_on = shown["data"], shown["rgb_on"]
        voxel = list(self._tile_index())
        voxel[axis] = index
        smooth = False
        if cut is None:
            raw = data[(slice(None),) * axis + (index,)]
            raw = raw if axis == 0 else np.swapaxes(raw, 0, 1)
            if pick is not None:
                raw = raw[np.ix_(*pick)]
            base = self._styled_base_views({plane: raw}, window, rgb_on)[plane]
            layers: list = []
            onto_grid, onto = grid, None
        else:
            onto_grid, smooth = cut[0], self.state.viewer.style.smooth
            base, over = self._tile_over_underlay(axis, index, shown, cut, window, pick)
            layers = [over]
            onto = (onto_grid, cut[2], tuple(voxel), tuple(voxel), smooth)  # the slices of both grids are the same
        if onto_grid is None:
            return base, layers
        # a failure of a layer never hides the scan
        try:
            if not rgb_on and len(self._layers) > 1:
                layers += self._layer_planes(
                    onto_grid, tuple(voxel), int(self.state.viewer.frame_index),
                    force_nearest=cut is not None and not smooth, plane_of=plane, pick=pick)[plane]
        except Exception as exc:
            logger.warning("Layer drawing failed: %s", exc, exc_info=True)
        try:
            layers += self.overlays_api.planes(grid.shape, onto=onto, tile=tuple(voxel), only=plane, pick=pick)[plane]
        except Exception as exc:
            logger.warning("Overlay drawing failed: %s", exc, exc_info=True)
        return base, layers

    def _tile_over_underlay(self, axis: int, index: int, shown: dict, cut: tuple, window: tuple,
                            pick: Optional[tuple]) -> tuple:
        """The underlay slice behind scan slice ``index`` and the scan's slice over it."""
        tile, _n, scan = cut
        turned = axis != 0  # planes xy and xz are drawn transposed
        rows, cols = pick if pick is not None else tuple(
            np.arange(tile.shape[k]) for k in {2: (1, 0), 1: (2, 0), 0: (1, 2)}[axis])
        at = (cols, rows) if turned else (rows, cols)

        under, data = self._under_grid(scan), self._underlay["data"]
        if self._ul_smooth and not colormaps.is_discrete(self._ul_cmap):
            # Keep the one nearest underlay slice even when interpolating within it.
            along, nearest = _ul.nearest_underlay_slice(tile, under, axis, index)
            matrix = grid_matrix(tile, under)
            matrix[along, :3], matrix[along, 3] = 0.0, float(nearest)
            values = sample_slice(data, matrix, tile.shape, axis, index, interpolation="linear", pick=at)
        else:
            values = _ul.tile_underlay(data, tile, under, axis, index, at)
        base = self._styled_underlay_plane(values.T if turned else values, window)
        over = self._scan_plane(shown["data"], shown["rgb_on"], shown["window"],
                                grid_matrix(tile, scan), tile.shape, axis, index, at)
        return base, over

    # ----- input on a tile (over an underlay its pixels are finer than the scan's voxels) -----

    def _tile_paint_cursor(self, axis: int) -> Optional[tuple]:
        """A tile press has already selected its scan slice. Only the in-plane axes are subdivided."""
        cut = self._tile_grid(axis)
        return (cut[0], self._tile_index()) if cut is not None else None

    def _tile_voxel(self, plane: str, index: int, row: Optional[int], col: Optional[int]) -> Optional[tuple]:
        """The scan voxel under pixel ``(row, col)`` of the tile of slice ``index`` (without a pixel: the
        crosshair moved to that slice), or None without an underlay."""
        _name, axis, (ra, ca) = _TILE_PLANES[_PLANE_AXIS[plane]]
        cut = self._tile_grid(axis)
        if cut is None:
            return None
        voxel = list(self._tile_index())
        voxel[axis] = int(index)
        if row is not None and col is not None:
            voxel[ra], voxel[ca] = int(row) // cut[1][ra], int(col) // cut[1][ca]
        return tuple(min(max(v, 0), n - 1) for v, n in zip(voxel, cut[2].shape))

    def on_viewer_tile_jump(self, plane: str, index: int, row: Optional[int] = None,
                            col: Optional[int] = None) -> bool:
        """The crosshair goes to the scan voxel of a tile. False without an underlay: tile pixels are then
        voxels and the panel uses ``on_viewer_jump``."""
        voxel = self._tile_voxel(plane, index, row, col)
        if voxel is None or not self._ul_active():
            return False
        before = self._tile_index()
        if voxel != before or row is not None:
            axis = _TILE_PLANES[_PLANE_AXIS[plane]][1]
            self._ul_put_cursor(voxel, axes=(axis,) if row is None else (0, 1, 2))
            self._render_viewer_views()
            self._emit_crosshair(before)
        return True

    def on_viewer_tile_step(self, plane: str, direction: int) -> bool:
        """The wheel on a tile over an underlay: one slice of the scan. False without an underlay."""
        axis = _TILE_PLANES[_PLANE_AXIS[plane]][1]
        return self.on_viewer_tile_jump(plane, self._tile_index()[axis] + (1 if int(direction) > 0 else -1))

    def on_viewer_tile_zoom(self, delta: float, plane: str, index: int, rc: Optional[tuple]) -> bool:
        """Zoom at a tile pixel over an underlay; as in a slice view the crosshair goes to that pixel and stays
        in its slice. False without an underlay."""
        voxel = self._tile_voxel(plane, index, *(rc if rc is not None else (None, None)))
        if voxel is None:
            return False
        if rc is not None and self._ul_active():
            voxel = list(voxel)
            _, axis, in_plane = _TILE_PLANES[_PLANE_AXIS[plane]]
            voxel[axis] = self._tile_index()[axis]
            self._ul_put_cursor(tuple(voxel), axes=in_plane)
        self.on_viewer_zoom_step(delta)
        return True

    def on_viewer_tile_roi_set(self, shape: str, geometry: Sequence[float], axis: int, index: int) -> None:
        """A ROI drag ended on the tile of slice ``index``."""
        self._tile_roi = int(index)
        try:
            self.on_viewer_roi_set(shape, geometry, axis)
        finally:
            self._tile_roi = None

    def _set_roi_from_tile(self, shape: str, geometry: Any, axis: int, thickness: int) -> str:
        """A ROI drawn in tile pixels: the voxels of that scan slice whose centers fall inside."""
        cut = self._tile_grid(axis)
        if cut is None:
            raise ValueError("No image loaded.")
        tile, _n, shown = cut
        mask, geom, on_axis, index = _ul.roi_mask_from_view(
            shape, geometry, axis, int(self._tile_roi), tile.affine, shown.affine, shown.shape, tile.shape)
        return self._add_roi(shape, geom, on_axis, index, mask, thickness=thickness)

    def viewer_tile_rois(self) -> Optional[list]:
        """``(id, shape, geometry, axis, color, True)`` of the ROIs in tile pixels over an underlay, else None."""
        if not self._underlay_usable():
            return None
        out = []
        for roi in self._rois.values():
            cut = self._tile_grid(int(roi["axis"])) if roi["mask"] is not None else None
            if cut is None:
                continue
            try:
                geom, axis, _index = _ul.map_roi_geometry(
                    roi["shape"], roi["geometry"], roi["axis"], roi["index"],
                    display_to_layer_matrix(cut[2].affine, cut[0].affine))
            except ValueError:
                continue
            out.append((roi["id"], roi["shape"], geom, axis, roi["color"], True))
        return out

    def _tile_cursor(self) -> Optional[tuple]:
        """``(grid, voxel)`` of the scan voxel the mosaic's crosshair names, for the zero point; None where the
        slice views give it."""
        if self._viewer_volume is None or not self._ul_active() or not self._mosaic_shown():
            return None
        grid = self._display_grid()
        return None if grid is None else (grid, self._tile_index())
