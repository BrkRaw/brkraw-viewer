"""The mosaic follows the scan, also over an underlay, and draws only what is seen (G-0018).

The pictures on the screen are read back and compared with pictures made here: with the slice rendering of the
slice views and the resize of the views (what the tiles were before), or with arrays cut by hand. Needs a display
and ``BRKRAW_VIEWER_SMOKE=1``. The numbers of the test names are the cases of the requirements.
"""
from __future__ import annotations

import time
import tracemalloc
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageTk

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.core import colormaps
from brkraw_viewer.core import movie as mv
from brkraw_viewer.core.composite import draw_borders, has_borders
from brkraw_viewer.core.resample import Grid
from brkraw_viewer.core.underlay import MAX_TILE_DIM, nearest_underlay_slice, tile_grid, tile_underlay
from brkraw_viewer.ui.components.viewport import ViewportCanvas
from brkraw_viewer.ui.tabs.viewer.mosaic import MosaicView, nearest_pixels
from test_mosaic import _setup, _tgen, _tile, _tile_stroke, wait_tiles_settled, wait_views_settled
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)

PLANE = {"z": "xy", "y": "xz", "x": "zy"}
AXIS = {"z": 2, "y": 1, "x": 0}
ORIENTATION = {"z": "Axial", "y": "Coronal", "x": "Sagittal"}
SCAN = (24, 20, 20)
CUT = 12  # slices of the fine underlay per slice of the scan


def _affine(steps, start=(-0.5, -0.5, -0.5)):
    """Voxels of ``steps`` mm whose first corner lies at ``start``."""
    out = np.diag([*steps, 1.0]).astype(float)
    out[:3, 3] = np.asarray(start, dtype=float) + np.asarray(steps, dtype=float) / 2.0
    return out


def _settle(gui):  # noqa: F811
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()
    if gui.right.viewport_layout().layout == "mosaic":
        assert wait_tiles_settled(gui, gui.right, timeout=20.0)


def _show(gui, raw, affine=None):  # noqa: F811
    """Show ``raw`` (1 mm voxels, index = mm) as the scan."""
    ctrl = gui.ctrl
    ctrl._viewer_raw_volume = raw
    ctrl._viewer_raw_affine = np.eye(4) if affine is None else affine
    ctrl._viewer_volume = ctrl._reorient_viewer_volume()
    ctrl._viewer_shape = ctrl._viewer_volume.shape
    ctrl._viewer_frames = 1
    st = ctrl.state.viewer
    st.frame_index = 0
    st.show_crosshair = False
    st.x_index, st.y_index, st.z_index = (n // 2 for n in raw.shape)
    ctrl._render_viewer_views()
    _settle(gui)


def _scan(shape=SCAN):
    return (np.arange(np.prod(shape), dtype=np.float32).reshape(shape) * 7.0) % 1009.0


def _underlay(gui, data, affine):  # noqa: F811
    gui.ctrl._ul_choice = (2, 1)
    gui.ctrl._install_underlay(data, affine)
    assert gui.ctrl._ul_active()
    _settle(gui)


def _fine(gui):  # noqa: F811
    """An underlay over the whole scan: 0.5 mm in the plane of the axial slices, 240 slices."""
    shape = (SCAN[0] * 2, SCAN[1] * 2, SCAN[2] * CUT)
    data = (np.arange(np.prod(shape), dtype=np.float32).reshape(shape) * 3.0) % 811.0
    _underlay(gui, data, _affine((0.5, 0.5, 1.0 / CUT)))
    return data


def _orientation(gui, axis):  # noqa: F811
    controls = gui.right._mosaic_controls
    controls.orientation_var.set(ORIENTATION[axis])
    controls._orientation_changed()
    _settle(gui)


def _numbers(gui):  # noqa: F811
    """Start, End, Step and Columns as the row holds them."""
    return tuple(gui.right._mosaic_controls._applied)


def _drawn(tile):
    """The pixels of the image item of a tile that lie inside its canvas."""
    return _seen(tile, np.asarray(ImageTk.getimage(tile._tk_img).convert("RGB")))


def _seen(tile, picture):
    _h, _w, ox, oy, tw, th = tile._render_state
    assert picture.shape[:2] == (th, tw)
    cw, ch = tile._canvas.winfo_width(), tile._canvas.winfo_height()
    return picture[max(0, -oy):min(th, ch - oy), max(0, -ox):min(tw, cw - ox)]


def _on_screen(tile, base, window, layers, smooth=False):
    """The picture a view makes of whole planes: colors and layers first, then the resize and the lines."""
    _h, _w, _ox, _oy, tw, th = tile._render_state
    rgb = ViewportCanvas._composite_layers(ViewportCanvas._base_to_rgb(np.asarray(base), window), layers or [])
    method = Image.Resampling.BILINEAR if smooth else Image.Resampling.NEAREST
    picture = Image.fromarray(np.flipud(rgb), mode="RGB").resize((tw, th), method)
    if has_borders(layers):
        picture = Image.fromarray(draw_borders(np.array(picture), layers, np.shape(base)[:2]), mode="RGB")
    return _seen(tile, np.asarray(picture))


def _planes_before(ctrl, axis, index):
    """The slice rendering of the slice views at one slice, which made the tiles before."""
    st = ctrl.state.viewer
    saved = getattr(st, f"{axis}_index")
    setattr(st, f"{axis}_index", index)
    try:
        got = ctrl._movie_capture()
    finally:
        setattr(st, f"{axis}_index", saved)
    return got["views"][PLANE[axis]], got["window"], (got["layers"] or {}).get(PLANE[axis])


def _check_as_before(gui, axis="z", smooth=False):  # noqa: F811
    assert gui.right._mosaic.shown
    for index, tile in gui.right._mosaic.shown:
        want = _on_screen(tile, *_planes_before(gui.ctrl, axis, index), smooth=smooth)
        np.testing.assert_array_equal(_drawn(tile), want, err_msg=f"{axis} {index}")


def _count(ctrl):
    """Record every plane made for a tile: (plane, slice, image pixels colored)."""
    made: list = []
    planes, layer_planes, overlay_planes = ctrl._tile_planes, ctrl._layer_planes, ctrl.overlays_api.planes
    other: list = []

    def tile_planes(plane, axis, index, *args):
        base, layers = planes(plane, axis, index, *args)
        made.append((plane, index, int(np.prod(np.shape(base)[:2]))))
        return base, layers

    def of_layers(*args, **kw):
        out = layer_planes(*args, **kw)
        other.append(("layers", sorted(p for p, found in out.items() if found)))
        return out

    def of_overlays(*args, **kw):
        out = overlay_planes(*args, **kw)
        other.append(("overlays", sorted(p for p, found in out.items() if found)))
        return out

    ctrl._tile_planes, ctrl._layer_planes, ctrl.overlays_api.planes = tile_planes, of_layers, of_overlays
    return SimpleNamespace(made=made, other=other)


def _label(gui, name="atlas", **fields):  # noqa: F811
    """A label layer with a region in every slice."""
    grid = gui.ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    nx, ny, _nz = grid.shape
    data[nx // 4:nx // 2, ny // 4:ny // 2] = 1
    data[nx // 2:3 * nx // 4, ny // 4:3 * ny // 4] = 2
    return gui.ctrl._add_array_layer(data, grid.affine, name=name, kind="label", alpha=0.5, **fields)


def _image(gui, name="map"):  # noqa: F811
    grid = gui.ctrl._display_grid()
    data = np.random.default_rng(4).normal(size=grid.shape).astype(np.float32)
    return gui.ctrl._add_array_layer(data, grid.affine, name=name, alpha=0.6, cmap="hot", interpolation="nearest")


# ----- 1, 2: the numbers of the row are slices of the scan -----


def test_case_1_a_scan_of_20_slices_over_an_underlay_of_240(gui):  # noqa: F811
    raw = _scan()
    _show(gui, raw)
    _setup(gui)
    _every(gui, 1)
    data = _fine(gui)
    controls, view = gui.right._mosaic_controls, gui.right._mosaic
    assert controls.n == SCAN[2] and _numbers(gui)[:2] == (0, SCAN[2] - 1)
    assert [index for index, _tile in view.shown] == list(range(SCAN[2])) and len(view.shown) <= 20
    assert [tile._last_title for _i, tile in view.shown] == [str(k) for k in range(SCAN[2])]
    ctrl = gui.ctrl
    for info in ctrl.viewer_mosaic_tiles("z", range(SCAN[2])):
        k = info["index"]
        assert info["voxel"][2] == k
        # the center of scan slice k lies between two underlay slices: the higher one is taken
        np.testing.assert_array_equal(info["base"], data[:, :, k * CUT + CUT // 2].T)
        values = np.repeat(np.repeat(raw[:, :, k].T, 2, axis=0), 2, axis=1)
        rgb, alpha = ctrl._scan_over_underlay(values, ctrl.current_window())
        np.testing.assert_array_equal(info["layers"][0][0], rgb)
        np.testing.assert_array_equal(info["layers"][0][1], alpha)
        np.testing.assert_array_equal(_drawn(view.shown[k][1]), _on_screen(
            view.shown[k][1], info["base"], info["window"], info["layers"]))


@pytest.mark.parametrize("by_hand", [False, True])
def test_case_2_an_underlay_changes_no_number_of_the_row(gui, by_hand):  # noqa: F811
    _show(gui, _scan())
    _setup(gui)
    controls = gui.right._mosaic_controls
    if by_hand:
        for var, value in ((controls.start_var, 3), (controls.end_var, 15), (controls.step_var, 2),
                           (controls.columns_var, 4)):
            var.set(value)
            controls._edited()
        assert _numbers(gui) == (3, 15, 2, 4)
    before, shown = _numbers(gui), [i for i, _t in gui.right._mosaic.shown]
    _fine(gui)  # chosen
    assert _numbers(gui) == before and [i for i, _t in gui.right._mosaic.shown] == shown
    _underlay(gui, np.ones((12, 10, 7), np.float32), _affine((2.0, 2.0, 3.0)))  # changed
    assert _numbers(gui) == before and [i for i, _t in gui.right._mosaic.shown] == shown
    gui.ctrl._reset_underlay(render=True)  # removed
    _settle(gui)
    assert not gui.ctrl._ul_active()
    assert _numbers(gui) == before and [i for i, _t in gui.right._mosaic.shown] == shown
    _check_as_before(gui)


# ----- 3, 4, 5: what lies on a tile -----


@pytest.mark.parametrize("axis", ["z", "y", "x"])
def test_case_3_every_orientation_shows_the_slices_of_the_scan(gui, axis):  # noqa: F811
    raw = _scan()
    _show(gui, raw)
    _setup(gui)
    shape = tuple(2 * n for n in SCAN)
    data = (np.arange(np.prod(shape), dtype=np.float32).reshape(shape) * 3.0) % 811.0
    _underlay(gui, data, _affine((0.5, 0.5, 0.5)))
    _orientation(gui, axis)
    k = AXIS[axis]
    assert gui.right._mosaic_controls.n == SCAN[k] and _numbers(gui)[1] <= SCAN[k] - 1
    view = gui.right._mosaic
    assert view.shown and all(index < SCAN[k] for index, _t in view.shown)
    tiles = gui.ctrl.viewer_mosaic_tiles(axis, [i for i, _t in view.shown])
    for info, (index, tile) in zip(tiles, view.shown):
        assert info["index"] == index == info["voxel"][k]
        under, scan = data.take(2 * index + 1, axis=k), raw.take(index, axis=k)
        scan = np.repeat(np.repeat(scan, 2, axis=0), 2, axis=1)
        under, scan = (under, scan) if axis == "x" else (under.T, scan.T)
        np.testing.assert_array_equal(info["base"], under)
        rgb, alpha = gui.ctrl._scan_over_underlay(scan, gui.ctrl.current_window())
        np.testing.assert_array_equal(info["layers"][0][0], rgb)
        np.testing.assert_array_equal(info["layers"][0][1], alpha)
        np.testing.assert_array_equal(_drawn(tile), _on_screen(tile, info["base"], info["window"], info["layers"]))


@pytest.mark.parametrize("background", ["black", "white"])
def test_case_4_an_underlay_that_covers_a_part_leaves_the_rest_empty(gui, background):  # noqa: F811
    raw = _scan()
    _show(gui, raw)
    gui.ctrl.on_viewer_background_change(background)
    _setup(gui)
    _every(gui, 1)
    data = np.random.default_rng(6).uniform(100.0, 900.0, (8, 8, 5)).astype(np.float32)  # from slice 10 on
    _underlay(gui, data, _affine((1.0, 1.0, 1.0), start=(3.5, 5.5, 9.5)))
    tiles = gui.ctrl.viewer_mosaic_tiles("z", range(SCAN[2]))
    assert [i for i, _t in gui.right._mosaic.shown] == [t["index"] for t in tiles] == list(range(SCAN[2]))
    for info, (index, tile) in zip(tiles, gui.right._mosaic.shown):
        inside = np.zeros((SCAN[1], SCAN[0]), bool)
        inside[6:14, 4:12] = 10 <= index < 15
        rgb = ViewportCanvas._base_to_rgb(info["base"], info["window"])
        assert (rgb[~inside] == (255 if background == "white" else 0)).all()
        if 10 <= index < 15:
            assert (rgb[inside] != rgb[0, 0]).any()
        over, alpha = info["layers"][0]
        want, want_alpha = gui.ctrl._scan_over_underlay(raw[:, :, index].T, gui.ctrl.current_window())
        np.testing.assert_array_equal(over, want)
        np.testing.assert_array_equal(alpha, want_alpha)
        assert alpha.max() > 0.0
        np.testing.assert_array_equal(_drawn(tile), _on_screen(tile, info["base"], info["window"], info["layers"]))


def test_case_5_a_turned_underlay_gives_its_slice_nearest_to_the_center_of_the_scan_slice(gui):  # noqa: F811
    """The rule: along the underlay's own slice axis, the slice whose center lies nearest to the center of the
    scan slice. The tile shows that one slice, each pixel at its foot on it."""
    raw = _scan()
    _show(gui, raw)
    _setup(gui)
    angle = np.deg2rad(10.0)
    turn = np.array([[1, 0, 0], [0, np.cos(angle), -np.sin(angle)], [0, np.sin(angle), np.cos(angle)]])
    shape = (24, 24, 30)
    affine = np.eye(4)
    affine[:3, :3] = turn
    middle = (np.array(SCAN) - 1) / 2.0
    affine[:3, 3] = middle - turn @ ((np.array(shape) - 1) / 2.0)
    data = np.zeros(shape, np.float32) + np.arange(shape[2], dtype=np.float32)  # the value is the slice
    _underlay(gui, data, affine)
    held = gui.ctrl._underlay
    np.testing.assert_allclose(held["affine"], affine, atol=1e-9)
    centers = np.array([affine[:3, :3] @ [11.5, 11.5, s] + affine[:3, 3] for s in range(shape[2])])
    normal = turn[:, 2]
    shown = gui.ctrl._display_grid()
    under = Grid(shape, affine, shown.space)
    tile, n = tile_grid(shown, under, 2)
    for info in gui.ctrl.viewer_mosaic_tiles("z", range(SCAN[2])):
        k = info["index"]
        point = np.array([middle[0], middle[1], float(k)])
        distance = np.abs((centers - point) @ normal)
        want = int(np.argmin(distance))
        assert nearest_underlay_slice(tile, under, 2, k) == (2, want)
        seen = info["base"][np.isfinite(info["base"])]
        assert seen.size and set(np.unique(seen)) == {float(want)}
    # within the slice: the voxel at the foot of the pixel
    rows = np.arange(data.shape[1], dtype=np.float32)[None, :, None]
    got = tile_underlay(np.broadcast_to(rows, shape), tile, under, 2, 9, (np.arange(tile.shape[0]),
                                                                       np.arange(tile.shape[1])))
    at = tile.affine[:3, :3] @ [tile.shape[0] // 2, tile.shape[1] // 2, 9] + tile.affine[:3, 3]
    along = (np.linalg.inv(affine) @ [*at, 1.0])[1]
    assert abs(got[tile.shape[0] // 2, tile.shape[1] // 2] - along) <= 0.5 + 1e-6
    assert n[2] == 1


def test_a_tile_without_a_whole_plane_is_never_coarser_than_the_underlay():
    under = Grid((3072, 6144, 4), _affine((0.5, 0.25, 1.0)))
    scan = Grid((1536, 1536, 4), np.array(_affine((1.0, 1.0, 1.0))))
    assert tile_grid(scan, under, 2)[1] == (2, 4, 1)
    # a whole plane: limited, but never coarser than the scan
    assert tile_grid(scan, under, 2, MAX_TILE_DIM)[1] == (1, 1, 1)
    small = Grid((600, 600, 4), _affine((2.56, 2.56, 1.0)))
    n = tile_grid(small, under, 2, MAX_TILE_DIM)
    assert n[1] == (3, 3, 1) and max(n[0].shape) <= MAX_TILE_DIM
    large = Grid((3000, 1536, 4), _affine((0.512, 1.0, 1.0)))
    assert tile_grid(large, under, 2, MAX_TILE_DIM)[0].shape == large.shape


def test_every_underlay_column_can_be_reached_behind_a_large_scan(gui):  # noqa: F811
    """1536 columns over 3072 half as wide: at full zoom each underlay column is on some part of the tile."""
    ctrl = gui.ctrl
    columns, slices = 3072, 2
    raw = np.random.default_rng(5).integers(0, 4000, size=(1536, 1536, slices)).astype(np.uint16)
    _show(gui, raw)
    _setup(gui)
    label = _label(gui)
    data = np.empty((columns, columns, slices), np.uint16)
    data[:] = np.arange(columns, dtype=np.uint16)[:, None, None]  # the value is the column
    _underlay(gui, data, _affine((0.5, 0.5, 1.0)))
    view = gui.right._mosaic
    assert [i for i, _t in view.shown] == [0, 1]
    tile = view.shown[1][1]
    assert tile.source.shape == (columns, columns)

    seen: set = set()
    planes = ctrl._tile_planes

    def recorded(*args):
        base, layers = planes(*args)
        seen.update(np.unique(base).astype(int).tolist())
        return base, layers

    ctrl._tile_planes = recorded
    cw, _ch = tile.get_canvas_size()
    wide = 3200  # an image of 800 pixels at the largest zoom, 4
    for ox in range(0, -wide, -cw):  # the picture moved along under the canvas
        tile._screen_picture(wide, 40, ox, 0)
    assert seen == set(range(columns))
    ctrl._tile_planes = planes

    # no array of the whole grid: not even one byte for each of its pixels
    rows, cols = np.arange(0, columns, 32), np.arange(1, columns, 24)
    tracemalloc.start()
    try:
        base, layers = tile.source.planes((rows, cols))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < columns * columns
    np.testing.assert_array_equal(base, np.broadcast_to(cols, (rows.size, cols.size)))
    values = raw[:, :, 1].T[np.ix_(rows // 2, cols // 2)]
    np.testing.assert_array_equal(layers[0][0], ctrl._scan_over_underlay(values, ctrl.current_window())[0])

    # a movie, and a tile with border lines, make the whole plane: limited, not coarser than the scan
    whole = ctrl.viewer_mosaic_tiles("z", [1])[0]
    assert whole["base"].shape == (1536, 1536)
    ctrl._layers.update(label, borders=True)
    ctrl._render_viewer_views()
    _settle(gui)
    assert tile.source.shape == (1536, 1536)
    for info, (_i, shown) in zip(ctrl.viewer_mosaic_tiles("z", range(slices)), view.shown):
        np.testing.assert_array_equal(
            _drawn(shown), _on_screen(shown, info["base"], info["window"], info["layers"]))


@pytest.mark.parametrize("smooth", [False, True])
@pytest.mark.parametrize("way", ["Delete button", "row menu"])
def test_case_2_a_removed_underlay_leaves_the_scan_alone_drawn_once(gui, way, smooth):  # noqa: F811
    ctrl, box = gui.ctrl, gui.layers
    _show(gui, _scan())
    view = _setup(gui)._mosaic
    ctrl.on_viewer_style_change("base", interpolation="linear" if smooth else "nearest")
    _fine(gui)
    box.tree.selection_set("__underlay__")
    _quiet(gui)
    puts: dict = {}
    for _index, tile in view.shown:
        create = tile._canvas.create_image

        def counted(*args, _tile=tile, _create=create, **kw):
            puts[_tile] = puts.get(_tile, 0) + 1
            return _create(*args, **kw)

        tile._canvas.create_image = counted
    count = _count(ctrl)
    if way == "Delete button":
        box.delete_button.invoke()
    else:
        menu = box.build_layer_menu("__underlay__")
        menu.invoke(menu.index("Remove underlay"))
    _quiet(gui)
    assert not ctrl._ul_active() and ctrl.underlay_choice is None
    assert puts == {tile: 1 for _i, tile in view.shown}
    assert sorted(i for _p, i, _size in count.made) == [i for i, _t in view.shown]
    _check_as_before(gui, smooth=smooth)


# ----- 6, 7: a tile names the slice of the scan -----


def test_case_6_click_roi_and_set_center_on_a_tile_mean_the_scan_voxel(gui):  # noqa: F811
    _show(gui, _scan())
    right = _setup(gui)
    _every(gui, 1)
    _fine(gui)
    ctrl = gui.ctrl
    assert right._mosaic.shown[7][1]._render_state[:2] == (2 * SCAN[1], 2 * SCAN[0])
    _tgen(gui, _tile(right, 7), "<ButtonPress-1>", 2 * 5 + 1, 2 * 9)
    _tgen(gui, _tile(right, 7), "<ButtonRelease-1>", 2 * 5 + 1, 2 * 9)
    assert gui.idx() == (9, 5, 7)
    ctrl.state.viewer.show_crosshair = True
    ctrl._render_viewer_views()
    _settle(gui)
    assert [i for i, t in right._mosaic.shown if t._show_crosshair] == [7]
    row, col = _tile(right, 7)._crosshair_rc
    assert (row // 2, col // 2) == (5, 9)

    ctrl.on_viewer_mosaic_center_set()  # Set center: the voxel the tile named
    _settle(gui)
    assert ctrl.mosaic_center() == pytest.approx((9.0, 5.0, 7.0))
    assert [t._last_title for _i, t in right._mosaic.shown][6:9] == ["-1.0 mm", "0.0 mm", "+1.0 mm"]

    gui.roi("Square")  # a square on the tile of slice 12, tile rows 4..11 and columns 6..13
    tile = _tile(right, 12)
    _tgen(gui, tile, "<ButtonPress-1>", 4, 6)
    _tgen(gui, tile, "<B1-Motion>", 9, 10, state=0x100)
    _tgen(gui, tile, "<B1-Motion>", 11, 13, state=0x100)
    _tgen(gui, tile, "<ButtonRelease-1>", 11, 13)
    roi = ctrl._rois[ctrl._active_roi_id]
    want = np.zeros(SCAN[:2], bool)
    want[3:7, 2:6] = True
    assert (roi["axis"], roi["index"]) == (2, 12)
    np.testing.assert_array_equal(roi["mask"], want)
    assert gui.idx()[2] == 12
    drawn = {i: list(t._roi_shapes) for i, t in right._mosaic.shown}
    assert [i for i, found in drawn.items() if found] == [12]
    _shape, r0, r1, c0, c1 = drawn[12][0][:5]
    assert (r0, r1, c0, c1) == (4, 12, 6, 14)


def test_case_6_label_painting_on_a_tile_without_an_underlay(gui):  # noqa: F811
    _show(gui, _scan())
    right = _setup(gui)
    _every(gui, 1)
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    _tile_stroke(gui, _tile(right, 13), (4, 5), (9, 12))
    assert data[5, 4, 13] == 1 and data[12, 9, 13] == 1
    assert set(np.nonzero(data)[2]) == {13} and gui.idx()[2] == 13
    _settle(gui)
    _check_as_before(gui)


def test_click_on_a_single_slice_between_underlay_pixels(gui):  # noqa: F811
    ctrl = gui.ctrl
    _show(gui, _scan((10, 8, 1)), _affine((1, 1, 1), start=(-0.5, -0.5, 0)))
    right = _setup(gui)
    _underlay(gui, _scan((5, 4, 2)), _affine((2, 2, 2)))
    ctrl.state.viewer.show_crosshair = True
    tile = _tile(right, 0)
    _tgen(gui, tile, "<ButtonPress-1>", 4, 5)
    _tgen(gui, tile, "<ButtonRelease-1>", 4, 5)
    _settle(gui)
    assert ctrl._layer_values()["base"] == "308"
    assert "does not cover" not in gui.win.status_text()
    assert tile._show_crosshair and tile._crosshair_rc == (4, 5)
    info = ctrl.viewer_mosaic_tiles("z", [0])[0]
    assert info["layers"][0][1][4, 5] > 0
    np.testing.assert_array_equal(_drawn(tile), _on_screen(tile, info["base"], info["window"], info["layers"]))


def test_tile_paint_uses_the_pointed_voxel_on_the_drawn_slice(gui):  # noqa: F811
    ctrl = gui.ctrl
    _show(gui, _scan(), _affine((1, 1, 1), start=(-0.5, -0.5, 0)))
    right = _setup(gui)
    _every(gui, 1)
    _underlay(gui, _scan((48, 40, 11)), _affine((0.5, 0.5, 2)))
    ctrl.set_crosshair_data(9, 5, 7)
    assert ctrl._ul_cursor_key == (18.5, 10.5, 3.5)
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    _settle(gui)
    # Two tile pixels per scan voxel in-plane. Slice 13 is at 13.5 mm,
    # between render pixels, and the selected tile was previously slice 7.
    _tile_stroke(gui, _tile(right, 13), (9, 10), (9, 10))
    assert np.argwhere(data).tolist() == [[5, 4, 13]]
    assert gui.idx()[2] == 13
    assert ctrl._ul_cursor_key[2] == 6.5


@pytest.mark.parametrize("failure", ["_tile_grid", "_tile_over_underlay"])
def test_mosaic_drawing_failure_clears_tiles_until_recovery(gui, monkeypatch, failure):  # noqa: F811
    ctrl = gui.ctrl
    _show(gui, _scan())
    right = _setup(gui)
    _fine(gui)
    indices = [i for i, _ in right._mosaic.shown]
    assert indices

    def fail(*args, **kwargs):
        raise ValueError("broken tile")

    with monkeypatch.context() as patch:
        patch.setattr(ctrl, failure, fail)
        for opacity in (0.4, 0.8):  # invalidate cached images and retry the draw
            ctrl.set_display_style("base", alpha=opacity)
            assert gui.pump(lambda: not right._mosaic.shown)
            assert not right._mosaic._pictures
            assert any(row["id"] == UNDERLAY_ROW_ID and row["visible"] for row in ctrl.viewer_layer_rows())
            assert "broken tile" in gui.win.status_text()
        ctrl._set_scan_status("Full load: 25 %")
        assert "broken tile" in gui.win.status_text()

    ctrl._render_viewer_views()
    _settle(gui)
    assert [i for i, _ in right._mosaic.shown] == indices
    assert gui.win.status_text() == "Full load: 25 %"
    for info, (_, tile) in zip(ctrl.viewer_mosaic_tiles("z", indices), right._mosaic.shown):
        assert info["layers"]
        np.testing.assert_array_equal(_drawn(tile), _on_screen(tile, info["base"], info["window"], info["layers"]))


def test_case_6_wheel_and_zoom_on_a_tile_over_an_underlay(gui):  # noqa: F811
    _show(gui, _scan())
    right = _setup(gui)
    _fine(gui)
    gui.ctrl.set_crosshair_data(9, 5, 7)
    right._on_tile_scroll(1)
    assert gui.idx() == (9, 5, 8)
    right._on_tile_scroll(-1)
    right._on_tile_scroll(-1)
    assert gui.idx() == (9, 5, 6)
    right._on_tile_zoom(_tile(right, 2), 120.0, (2 * 3, 2 * 11 + 1))
    _settle(gui)
    assert gui.idx() == (11, 3, 6) and gui.ctrl.state.viewer.zoom > 1.0


def test_case_7_the_titles_are_the_positions_of_the_scan_slices(gui):  # noqa: F811
    affine = _affine((1.0, 1.0, 2.0), start=(-0.5, -0.5, 10.0))  # slice k at 11 + 2 k mm
    _show(gui, _scan(), affine)
    _setup(gui)
    _every(gui, 1)
    view, ctrl = gui.right._mosaic, gui.ctrl

    def titles():
        return [t._last_title for _i, t in view.shown]

    plain = titles()
    shape = (48, 40, 160)
    under = _affine((0.5, 0.5, 0.25), start=(-0.5, -0.5, 10.0))
    _underlay(gui, np.random.default_rng(2).random(shape).astype(np.float32), under)
    assert titles() == plain == [str(k) for k in range(SCAN[2])]
    ctrl.set_mosaic_center((0.0, 0.0, 11.0 + 2.0 * 4))
    _settle(gui)
    over = titles()
    assert over[3:6] == ["-2.0 mm", "0.0 mm", "+2.0 mm"]
    ctrl._reset_underlay(render=True)
    _settle(gui)
    assert titles() == over


# ----- 8, 9: nothing is made that is not shown -----


@pytest.mark.parametrize("under", [False, True])
def test_case_8_one_plane_is_made_for_each_tile(gui, under):  # noqa: F811
    _show(gui, _scan())
    _label(gui, borders=True)
    _image(gui)
    gui.ctrl.overlays_api.set_rgba("ext", "xy", np.full((SCAN[1], SCAN[0], 4), 0.5, np.float32))
    _setup(gui)
    _every(gui, 1)
    if under:
        _fine(gui)
    view = gui.right._mosaic
    count = _count(gui.ctrl)
    view._pictures.clear()
    gui.ctrl._render_viewer_views()
    _settle(gui)
    n = len(view.shown)
    assert n == SCAN[2]
    assert sorted((p, i) for p, i, _size in count.made) == [("xy", k) for k in range(n)]
    assert len([1 for what, _p in count.other if what == "layers"]) == n
    assert all(planes == ["xy"] for what, planes in count.other if what == "layers")
    # the extension overlay belongs to one slice; no other plane is asked for
    assert all(planes in ([], ["xy"]) for what, planes in count.other if what == "overlays")


def test_case_9_a_change_of_layout_draws_each_shown_view_once(gui):  # noqa: F811
    _show(gui, _scan())
    _label(gui)
    right, ctrl = gui.right, gui.ctrl
    _setup(gui)  # the tiles exist
    puts: dict = {}
    for vp in [right._xz, right._xy, right._zy] + list(right._mosaic.tiles):
        create = vp._canvas.create_image

        def counted(*args, _vp=vp, _create=create, **kw):
            puts[_vp] = puts.get(_vp, 0) + 1
            return _create(*args, **kw)

        vp._canvas.create_image = counted
    count = _count(ctrl)
    styled = ctrl._styled_base_views
    three: list = []

    def of_views(views, *args, **kw):
        if len(views) == 3:
            three.append(1)
        return styled(views, *args, **kw)

    ctrl._styled_base_views = of_views
    names = ("1x3", "2x2", "single", "mosaic")
    pairs = [(a, b) for a in names for b in names if a != b]
    for start, end in pairs:
        right._layout.set_layout(start)
        _quiet(gui)
        right._mosaic._pictures.clear()
        puts.clear()
        del count.made[:], three[:]
        right._layout.set_layout(end)
        _quiet(gui)
        shown = right._shown_views()
        assert shown and {vp: puts.get(vp, 0) for vp in shown} == {vp: 1 for vp in shown}, (start, end)
        assert set(puts) == set(shown), (start, end)
        if end == "mosaic":
            assert sorted(i for _p, i, _size in count.made) == [i for i, _t in right._mosaic.shown], start
            assert not three, start
        else:
            assert not count.made and len(three) == 1, (start, end)


def _quiet(gui, seconds=0.3):  # noqa: F811
    """Run until nothing is left to draw."""
    right = gui.right
    since, end = time.monotonic(), time.monotonic() + 30.0
    while time.monotonic() - since < seconds:
        assert time.monotonic() < end, "the layout never came to rest"
        gui.root.update()
        if right._refit.due or any(vp._render_state is None for vp in right._shown_views()):
            since = time.monotonic()
        time.sleep(0.01)


# ----- 10, 12: without an underlay every pixel is as before -----


@pytest.mark.parametrize("smooth", [False, True])
@pytest.mark.parametrize("axis", ["z", "y", "x"])
def test_case_10_pictures_without_an_underlay_are_as_before(gui, axis, smooth):  # noqa: F811
    _show(gui, _scan())
    _setup(gui)
    _orientation(gui, axis)
    _check_as_before(gui, axis)
    _label(gui, borders=True)
    _image(gui)
    grid = gui.ctrl._display_grid()
    shifted = grid.affine.copy()
    shifted[:3, 3] += 0.3
    gui.ctrl._add_array_layer(_scan(), shifted, name="linear", alpha=0.4, cmap="hot", interpolation="linear",
                              threshold=300.0, outline=True)
    gui.ctrl.on_viewer_style_change("base", interpolation="linear" if smooth else "nearest")
    _settle(gui)
    _check_as_before(gui, axis, smooth)
    gui.ctrl.on_viewer_style_change("base", cmap="hot", alpha=0.7)
    gui.ctrl.on_viewer_zoom_change(3.0)
    _settle(gui)
    _check_as_before(gui, axis, smooth)
    gui.ctrl.on_viewer_background_change("white")
    _settle(gui)
    _check_as_before(gui, axis, smooth)


def test_case_12_the_chosen_pixels_are_those_of_the_resize():
    rng = np.random.default_rng(1)
    for source, target in [(1024, 211), (1024, 1023), (64, 64), (20, 333), (7, 3), (1, 5), (333, 334), (240, 97)]:
        line = rng.integers(0, 2 ** 24, size=source).astype(np.int32)
        wide = Image.fromarray(np.tile(line, (3, 1))).resize((target, 3), Image.Resampling.NEAREST)
        np.testing.assert_array_equal(np.asarray(wide)[1], line[nearest_pixels(source, target)])
        tall = Image.fromarray(np.tile(line[:, None], (1, 3))).resize((3, target), Image.Resampling.NEAREST)
        np.testing.assert_array_equal(np.asarray(tall)[:, 1], line[nearest_pixels(source, target)])


@pytest.mark.parametrize("labels", [False, True])
def test_case_12_a_large_image_colors_no_more_than_the_screen(gui, labels):  # noqa: F811
    raw = np.random.default_rng(3).integers(0, 4000, size=(1024, 1024, 40)).astype(np.uint16)
    _show(gui, raw)
    if labels:
        _label(gui)
    count = _count(gui.ctrl)
    _setup(gui)
    shown = gui.right._mosaic.shown
    assert len(shown) >= 10 and len(count.made) == len(shown)
    for (index, tile), (_plane, made, size) in zip(shown, sorted(count.made, key=lambda m: m[1])):
        assert index == made
        assert size <= tile._render_state[4] * tile._render_state[5] < 1024 * 1024
    _check_as_before(gui)
    del count.made[:]
    gui.ctrl.on_viewer_zoom_change(4.0)
    _settle(gui)
    for (index, tile), (_plane, made, size) in zip(shown, sorted(count.made, key=lambda m: m[1])):
        assert index == made and size <= tile._canvas.winfo_width() * tile._canvas.winfo_height()
    assert len(count.made) == len(shown)
    _check_as_before(gui)


# ----- 11: movie and screenshot -----


def test_case_11_movie_and_screenshot_show_the_same_tiles(gui):  # noqa: F811
    _show(gui, _scan())
    _label(gui)
    right = _setup(gui)
    _fine(gui)
    view, controls = right._mosaic, right._mosaic_controls
    tiles = gui.ctrl.viewer_mosaic_tiles("z", controls.indices())
    assert [t["index"] for t in tiles] == [i for i, _t in view.shown]
    parts = [gui.ctrl.viewer_movie_tile(t) for t in tiles]
    frame = right._movie_mosaic()
    np.testing.assert_array_equal(frame, mv.mosaic_rgb(parts, controls.settings()[2], fill=0))
    rows, cols = view._grid
    assert frame.shape[:2] == (rows * 2 * SCAN[1], cols * 2 * SCAN[0])
    for info, (_i, tile) in zip(tiles, view.shown):
        picture = np.asarray(tile.snapshot_image(crosshair=False, title=False))
        _h, _w, ox, oy, tw, th = tile._render_state
        want = _on_screen(tile, info["base"], info["window"], info["layers"])
        np.testing.assert_array_equal(_drawn(tile), want)
        top, left = max(oy, 0), max(ox, 0)
        np.testing.assert_array_equal(picture[top:top + want.shape[0], left:left + want.shape[1]], want)
    saved = view.snapshot_image()
    tw = min(t.winfo_width() for _i, t in view.shown)
    th = min(t.winfo_height() for _i, t in view.shown)
    assert saved.size == (cols * tw, rows * th)


# ----- 13: a picture is made again when, and only when, what it shows changed -----


def _pictures(gui):  # noqa: F811
    return [_drawn(tile).copy() for _i, tile in gui.right._mosaic.shown]


def _check_fresh(gui):  # noqa: F811
    """What is on the screen equals a draw that remembers nothing."""
    seen = _pictures(gui)
    gui.right._mosaic._pictures.clear()
    gui.ctrl._render_viewer_views()
    _settle(gui)
    for k, (kept, fresh) in enumerate(zip(seen, _pictures(gui))):
        np.testing.assert_array_equal(kept, fresh, err_msg=f"tile {k}")


@pytest.mark.parametrize("under", [False, True])
def test_case_13_moving_the_crosshair_makes_no_plane(gui, under):  # noqa: F811
    _show(gui, _scan())
    _label(gui, borders=True)
    right = _setup(gui)
    if under:
        _fine(gui)
    gui.ctrl.state.viewer.show_crosshair = True
    gui.ctrl._render_viewer_views()
    _settle(gui)
    before = _pictures(gui)
    count = _count(gui.ctrl)
    for voxel in ((3, 4, 5), (11, 2, 5), (11, 2, 17)):
        gui.ctrl.set_crosshair_data(*voxel)
        _settle(gui)
        assert [i for i, t in right._mosaic.shown if t._show_crosshair] == [voxel[2]]
    assert not count.made and not count.other
    for a, b in zip(before, _pictures(gui)):
        np.testing.assert_array_equal(a, b)


def test_case_13_every_change_gives_a_new_picture(gui):  # noqa: F811
    ctrl = gui.ctrl
    ctrl.state.viewer.show_crosshair = False
    right = _setup(gui)
    grid = ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    data[4:12, 4:12] = 1
    label = ctrl._add_array_layer(data, grid.affine, name="atlas", kind="label", alpha=1.0, editable=True)
    image = _image(gui)
    _settle(gui)

    def frame():
        ctrl.on_viewer_frame_change(1)
        assert gui.pump(lambda: not ctrl.viewer_frame_busy() and ctrl.state.viewer.frame_index == 1, 5.0)

    def paint():
        ctrl._layer_data[label][20:26, 10:20, :] = 1
        ctrl._paint_refresh(label)

    def by_extension():
        ctrl._layer_data[image][:] *= -1.0
        ctrl.viewer_api.layers.set_overlay(image)

    added: list = []

    def added_by_extension():
        values = np.random.default_rng(7).normal(size=grid.shape).astype(np.float32)
        added.append(ctrl.viewer_api.layers.add_overlay(values, grid.affine, name="ext", alpha=0.8, cmap="jet"))

    def under():
        shape = tuple(2 * n for n in grid.shape)
        values = np.random.default_rng(8).random(shape).astype(np.float32)
        _underlay(gui, values, _affine((0.5, 0.5, 0.5)))

    def other_under():
        values = np.random.default_rng(9).random((16, 14, 6)).astype(np.float32)
        _underlay(gui, values, _affine((2.0, 2.0, 1.0)))

    changes = [
        ("frame", frame),
        ("window", lambda: ctrl.on_viewer_window_change(20.0, 60.0)),
        ("colors", lambda: ctrl.on_viewer_style_change("base", cmap="hot")),
        ("painted", paint),
        ("changed by an extension", by_extension),
        ("added by an extension", added_by_extension),
        ("styled by an extension", lambda: ctrl.viewer_api.layers.set_overlay(added[0], alpha=0.5)),
        ("removed by an extension", lambda: ctrl.viewer_api.layers.remove_overlay(added[0])),
        ("layer opacity", lambda: ctrl.on_viewer_layer_alpha(image, 0.9)),
        ("layer order", lambda: ctrl.on_viewer_layer_move(label, "up")),
        ("layer hidden", lambda: ctrl.on_viewer_layer_visible(label, False)),
        ("smooth", lambda: ctrl.on_viewer_style_change("base", interpolation="linear")),
        ("underlay", under),
        ("another underlay", other_under),
        ("scan colors over it", lambda: ctrl.on_viewer_style_change("base", alpha=0.3)),
        ("underlay hidden", lambda: ctrl.on_viewer_layer_visible("__underlay__", False)),
        ("underlay shown again", lambda: ctrl.on_viewer_layer_visible("__underlay__", True)),
        ("no underlay", lambda: ctrl._reset_underlay(render=True)),
        ("zoom", lambda: ctrl.on_viewer_zoom_change(2.0)),
        ("window size", lambda: gui.root.geometry("1100x760+0+0")),
    ]
    count = _count(ctrl)
    for k, (name, change) in enumerate(changes):
        before = _pictures(gui)
        change()
        gui.pump(limit=0.3, cond=lambda: False)
        _settle(gui)
        after = _pictures(gui)
        assert len(before) == len(after) == len(right._mosaic.shown)
        assert all(a.shape != b.shape or not np.array_equal(a, b) for a, b in zip(before, after)), name
        # the draw of the change is the only one: a crosshair move after it makes no plane
        del count.made[:]
        ctrl.set_crosshair_data(3 + k % 2, 4, 1 + k % 2)
        _settle(gui)
        assert not count.made, name
        for a, b in zip(after, _pictures(gui)):
            np.testing.assert_array_equal(a, b, err_msg=name)
        _check_fresh(gui)


def test_case_13_leaving_and_coming_back_draws_what_changed_meanwhile(gui):  # noqa: F811
    _show(gui, _scan())
    right = _setup(gui)
    count = _count(gui.ctrl)
    right._layout.set_layout("2x2")
    assert wait_views_settled(gui)
    right._layout.set_layout("mosaic")
    _settle(gui)
    assert not count.made  # nothing changed: the pictures are still there
    before = _pictures(gui)
    right._layout.set_layout("2x2")
    assert wait_views_settled(gui)
    gui.ctrl.on_viewer_window_change(100.0, 300.0)
    assert not count.made
    right._layout.set_layout("mosaic")
    _settle(gui)
    assert all(not np.array_equal(a, b) for a, b in zip(before, _pictures(gui)))
    _check_as_before(gui)


ALL = "all"  # a change that reaches every tile


def _stops(low, high):
    return {"stops": ((0.0, low), (1.0, high)), "low": "map", "steps": None}


@pytest.fixture
def saved_maps():
    """Two saved colormaps, put away again after the test."""
    before = {name: colormaps.definition(name) for name in colormaps.saved_names()}
    colormaps.register("tiles used", _stops("#0000ff", "#ff0000"))
    colormaps.register("tiles other", _stops("#00ff00", "#ff00ff"))
    yield
    colormaps.set_saved(before)


def _run_table(gui, axis, rows):  # noqa: F811
    """Each row ``(name, change, slices[, seen])``: the tiles computed are the shown ones among ``slices``, and
    (unless ``seen`` is False) just those look different after it; each picture equals a fresh draw."""
    view = gui.right._mosaic
    shown = [index for index, _t in view.shown]
    count = _count(gui.ctrl)
    for name, change, slices, *seen in rows:
        before = _pictures(gui)
        del count.made[:]
        change()
        gui.pump(limit=0.1, cond=lambda: False)
        _settle(gui)
        after = _pictures(gui)
        assert [index for index, _t in view.shown] == shown, name
        want = shown if slices is ALL else [index for index in shown if index in slices]
        assert sorted((p, i) for p, i, _size in count.made) == [(PLANE[axis], i) for i in want], name
        changed = [i for i, a, b in zip(shown, before, after) if a.shape != b.shape or not np.array_equal(a, b)]
        assert set(changed) <= set(want), name
        if not seen:
            assert changed == want, name
        _check_fresh(gui)


def _every(gui, step):  # noqa: F811
    """Show every ``step``-th slice."""
    controls = gui.right._mosaic_controls
    if controls.settings()[1] == step:  # Step set by hand: it does not grow with the range
        controls.step_var.set(step + 1)
        controls._edited()
    controls.start_var.set(0)
    controls.end_var.set(controls.n - 1)
    controls.step_var.set(step)
    controls._edited()
    _settle(gui)
    shown = [index for index, _t in gui.right._mosaic.shown]
    assert shown == list(range(0, controls.n, step))
    return shown


def _slab(gui, axis, first, seed=11):  # noqa: F811
    """An editable label layer of three slices of the scan, from ``first`` on."""
    grid, k = gui.ctrl._display_grid(), AXIS[axis]
    shape = list(grid.shape)
    shape[k] = 3
    shift = np.eye(4)
    shift[k, 3] = first
    data = np.random.default_rng(seed).integers(0, 3, size=shape).astype(np.uint8)
    return gui.ctrl._add_array_layer(data, grid.affine @ shift, name="slab", kind="label", alpha=0.5, editable=True)


def _overlay_calls(gui, axis):  # noqa: F811
    """``put(slice, seed)`` an overlay on a slice of the shown planes, and ``other(seed)`` on another plane."""
    ctrl, k = gui.ctrl, AXIS[axis]
    away = PLANE["y" if axis == "z" else "z"]

    def values(plane, seed):
        x, y, z = ctrl._display_grid().shape
        return np.random.default_rng(seed).random({"xy": (y, x), "xz": (z, x), "zy": (y, z)}[plane])

    def put(index, seed, owner="ext", **fields):
        voxel = [2, 2, 2]
        voxel[k] = index
        ctrl.set_crosshair_data(*voxel)
        ctrl.overlays_api.set_param(owner, PLANE[axis], values(PLANE[axis], seed), alpha=0.8, **fields)

    return put, lambda seed: ctrl.overlays_api.set_param("away", away, values(away, seed)), away


@pytest.mark.parametrize("axis", ["z", "y", "x"])
def test_case_13_a_change_computes_the_tiles_it_reaches(gui, axis, saved_maps):  # noqa: F811
    ctrl = gui.ctrl
    ctrl.state.viewer.show_crosshair = False
    _setup(gui)
    _orientation(gui, axis)
    shown = _every(gui, 2 if axis == "z" else 4)
    a, c = shown[1], shown[2]
    b = a + 1  # not shown
    put, away, away_plane = _overlay_calls(gui, axis)
    api, layers = ctrl.overlays_api, ctrl.viewer_api.layers
    ids: dict = {}

    def add(name, make):
        ids[name] = make()

    def frame():
        ctrl.on_viewer_frame_change(1)
        assert gui.pump(lambda: not ctrl.viewer_frame_busy() and ctrl.state.viewer.frame_index == 1, 5.0)

    def voxels(name):
        data = ctrl._layer_data[ids[name]]
        data[:] = np.flip(data, axis=(0, 1, 2)).copy()
        if name == "slab":
            ctrl._paint_refresh(ids[name])
        else:
            layers.set_overlay(ids[name])

    slab = {a - 1, a, b}
    _run_table(gui, axis, [
        # one slice of one plane
        ("overlay on a shown slice", lambda: put(a, 1, cmap="tiles used"), {a}),
        ("overlay changed", lambda: put(a, 2, cmap="tiles used"), {a}),
        ("its colormap changed", lambda: (colormaps.register("tiles used", _stops("#ffff00", "#00ff00")),
                                          ctrl._render_viewer_views()), {a}),
        ("a colormap changed that nothing uses", lambda: (
            colormaps.register("tiles other", _stops("#ffffff", "#000000")), ctrl._render_viewer_views()), ()),
        ("overlay of another owner on a slice not shown", lambda: put(b, 3, owner="second"), {b}),
        ("that one changed", lambda: put(b, 4, owner="second"), {b}),
        ("that one removed", lambda: api.clear("second"), {b}),
        ("overlay on another slice", lambda: put(c, 5, cmap="hot"), {a, c}),
        ("second overlay above it", lambda: put(c, 6, owner="second", zindex=1), {c}),
        ("second overlay below it", lambda: put(c, 6, owner="second", zindex=-1), {c}),
        ("overlay removed", lambda: api.clear("ext"), {c}),
        ("the last overlay removed", lambda: api.clear("second"), {c}),
        # another orientation
        ("overlay on another plane", lambda: away(7), ()),
        ("that one changed", lambda: away(8), ()),
        ("that one removed", lambda: api.clear("away", away_plane), ()),
        # one layer
        ("image layer", lambda: add("map", lambda: _image(gui)), ALL),
        ("label layer on some slices", lambda: add("slab", lambda: _slab(gui, axis, a - 1)), slab),
        ("its opacity", lambda: ctrl.on_viewer_layer_alpha(ids["slab"], 0.7), slab),
        ("its color", lambda: ctrl.set_label_color(ids["slab"], 1, (1, 2, 250)), slab),
        ("its borders", lambda: layers.set_overlay(ids["slab"], borders=True), slab),
        ("its voxels", lambda: voxels("slab"), slab),
        ("layer order", lambda: ctrl.on_viewer_layer_move(ids["slab"], "down"), slab),
        ("layer renamed", lambda: layers.set_overlay(ids["map"], name="other name"), ()),
        ("hidden", lambda: ctrl.on_viewer_layer_visible(ids["slab"], False), slab),
        ("hidden: opacity", lambda: ctrl.on_viewer_layer_alpha(ids["slab"], 0.4), ()),
        ("hidden: voxels", lambda: voxels("slab"), ()),
        ("hidden: order", lambda: ctrl.on_viewer_layer_move(ids["slab"], "up"), ()),
        ("shown again", lambda: ctrl.on_viewer_layer_visible(ids["slab"], True), slab),
        ("layer colors", lambda: ctrl.on_viewer_style_change(ids["map"], cmap="tiles used"), ALL),
        ("layer window", lambda: ctrl.on_viewer_style_change(ids["map"], window=(-1.0, 1.0)), ALL),
        ("another image layer", lambda: add("source", lambda: _image(gui, "source")), ALL),
        ("hidden", lambda: ctrl.on_viewer_layer_visible(ids["source"], False), ALL),
        ("hidden: colors", lambda: ctrl.on_viewer_style_change(ids["source"], cmap="jet"), ()),
        ("threshold of the hidden layer", lambda: ctrl.on_viewer_style_change(
            ids["map"], threshold=0.8, threshold_layer=ids["source"], below="hide"), ALL),
        ("voxels of the hidden layer", lambda: voxels("source"), ALL),
        ("hidden: opacity", lambda: ctrl.on_viewer_layer_alpha(ids["source"], 0.2), ()),
        ("label layer removed", lambda: _remove_layer(ctrl, ids["slab"]), slab),
        ("image layer removed", lambda: _remove_layer(ctrl, ids["map"]), ALL),
        # the whole picture
        ("frame", frame, ALL),
        ("window", lambda: ctrl.on_viewer_window_change(20.0, 60.0), ALL),
        ("colors", lambda: ctrl.on_viewer_style_change("base", cmap="hot", alpha=0.6), ALL),
        ("background", lambda: ctrl.on_viewer_background_change("white"), ALL),
        ("smooth", lambda: ctrl.on_viewer_style_change("base", interpolation="linear"), ALL),
        ("sharp", lambda: ctrl.on_viewer_style_change("base", interpolation="nearest"), ALL),
        ("zoom", lambda: ctrl.on_viewer_zoom_change(2.0), ALL),
    ])


def _remove_layer(ctrl, layer_id):
    ctrl._layer_dirty.discard(layer_id)  # no question about painted voxels
    assert ctrl._remove_layer(layer_id)


def test_case_13_over_an_underlay_a_change_computes_the_tiles_it_reaches(gui):  # noqa: F811
    ctrl = gui.ctrl
    _show(gui, _scan())
    _setup(gui)
    shown = _every(gui, 2)
    affine = _affine((1.0, 1.0, 1.0), start=(3.5, 5.5, 9.5))  # slices 10 to 14 of the scan
    data = np.random.default_rng(6).uniform(100.0, 900.0, (8, 8, 5)).astype(np.float32)
    data[:] = (data + data[::-1, ::-1, ::-1]) / 2.0 + np.linspace(-90.0, 90.0, 8)[:, None, None]
    _underlay(gui, data, affine)
    ctrl.on_viewer_style_change("base", alpha=0.5)
    _settle(gui)
    put, away, away_plane = _overlay_calls(gui, "z")
    under = set(range(10, 15))
    ids: dict = {}

    def add():
        ids["slab"] = _slab(gui, "z", 7)

    def turned():  # the same values, so the same window
        ctrl._install_underlay(ctrl._underlay["data"][::-1].copy(), affine)

    assert shown == list(range(0, SCAN[2], 2))
    _run_table(gui, "z", [
        ("voxels of the underlay", turned, under),
        ("overlay on a shown slice", lambda: put(8, 1), {8}),
        ("overlay changed", lambda: put(8, 2), {8}),
        ("overlay on a slice not shown", lambda: put(7, 3, owner="second"), {7}),
        ("overlay on another plane", lambda: away(4), ()),
        ("overlay removed", lambda: ctrl.overlays_api.clear("ext"), {8}),
        ("label layer on some slices", add, {7, 8, 9}),
        ("its opacity", lambda: ctrl.on_viewer_layer_alpha(ids["slab"], 0.9), {7, 8, 9}),
        ("hidden", lambda: ctrl.on_viewer_layer_visible(ids["slab"], False), {7, 8, 9}),
        ("hidden: opacity", lambda: ctrl.on_viewer_layer_alpha(ids["slab"], 0.3), ()),
        ("colors of the scan", lambda: ctrl.on_viewer_style_change("base", cmap="hot"), ALL),
        ("opacity of the scan", lambda: ctrl.on_viewer_style_change("base", alpha=0.3), ALL),
        ("window of the scan", lambda: ctrl.on_viewer_window_change(100.0, 600.0), ALL),
        # drawn on all tiles, seen where the underlay is
        ("window of the underlay", lambda: ctrl.on_viewer_style_change("__underlay__", window=(300.0, 700.0)),
         ALL, False),
        ("underlay hidden", lambda: ctrl.on_viewer_layer_visible("__underlay__", False), ALL, False),
        ("hidden: voxels of the underlay", turned, ()),
        ("underlay shown again", lambda: ctrl.on_viewer_layer_visible("__underlay__", True), ALL, False),
        ("background", lambda: ctrl.on_viewer_background_change("white"), ALL),
        ("no underlay", lambda: ctrl._reset_underlay(render=True), ALL),
    ])


def test_case_13_a_tile_that_is_not_shown_is_never_drawn(gui):  # noqa: F811
    ctrl = gui.ctrl
    _show(gui, _scan())
    _setup(gui)
    ctrl.state.viewer.show_crosshair = True
    ctrl.set_crosshair_data(3, 4, 3)  # the tile of slice 3 draws the crosshair, then is put away
    _every(gui, 1)
    shown = _every(gui, 2)
    count = _count(ctrl)
    ctrl.on_viewer_background_change("white")  # the crosshair's color changes too
    _settle(gui)
    assert sorted(index for _p, index, _size in count.made) == shown
    _check_fresh(gui)


def test_a_new_tile_takes_the_linear_setting_over(gui):  # noqa: F811
    view = MosaicView(gui.root, on_click=lambda *_args: None)
    assert view._tile(0)._smooth is False
    view.set_smooth(True)
    assert [view._tile(i)._smooth for i in range(3)] == [True] * 3
    view.set_smooth(False)
    assert [view._tile(i)._smooth for i in range(4)] == [False] * 4
    view.destroy()

    _show(gui, _scan())
    gui.ctrl.on_viewer_style_change("base", interpolation="linear")
    _setup(gui)
    _every(gui, 4)
    count, tiles = _count(gui.ctrl), len(gui.right._mosaic.tiles)
    _every(gui, 1)
    assert len(gui.right._mosaic.tiles) >= tiles and all(t._smooth for _i, t in gui.right._mosaic.shown)
    assert len(count.made) == len({made[:2] for made in count.made})  # none drawn twice
    _check_as_before(gui, smooth=True)
