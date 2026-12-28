"""Extension overlays over an underlay, flips and the movie crosshair. Synthetic data, no Tk window
(the drawn pictures are in tests/test_underlay_overlays_gui.py).

- U1 sampled onto the render grid, nearest or linear, tilted/finer/partly outside underlay
- U2 order, the base's opacity and window do not change the overlay
- U3 movie, mosaic, registration mode     - U4 only on the slice it was set for
- U5 unchanged without underlay, cost     - U6 value readout and painting
- F1 flips: the grid follows the data     - F2 the movie crosshair has the chosen color
"""
from __future__ import annotations

import time

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.services import viewer_config
from brkraw_viewer.app.workers.convert_worker import _resolve_affine_for_space
from brkraw_viewer.core.composite import composite_over
from brkraw_viewer.core.movie import _hex_rgb
from brkraw_viewer.utils.orientation import ras_display_affine, reorient_to_ras

from test_core_layers_in_viewer import _View, ctrl, load, rot  # noqa: F401  (fixture: controller, no Tk)

SHAPE = (10, 8, 4)
PLANES = ("xy", "xz", "zy")
#: per plane: slice axis, (row, column) axes of the shown grid
AXES = {"xy": (2, (1, 0)), "xz": (1, (2, 0)), "zy": (0, (1, 2))}


def _affine(step, origin):
    a = np.diag([step, step, step, 1.0])
    a[:3, 3] = origin
    return a


FINE = _affine(0.5, (-0.25, -0.25, -0.25))


def _scan(c, shape=SHAPE):
    raw = np.arange(np.prod(shape), dtype=np.float32).reshape(shape) + 1.0
    load(c, raw, np.eye(4))
    return raw


def _underlay(c, affine=FINE, shape=(20, 16, 8)):
    c._ul_choice = (2, 1)
    c._install_underlay((np.arange(np.prod(shape), dtype=np.float32).reshape(shape) % 97) + 1.0, affine)
    assert c._ul_active()


def _kw(c):
    return c._view.calls[-1][1]


def _layers(c):
    return _kw(c)["layers"]


def _shown(c):
    st = c.state.viewer
    return st.x_index, st.y_index, st.z_index


def _plane_shape(plane, shape=SHAPE):
    return tuple(shape[k] for k in AXES[plane][1])


def _rgba(plane, *, hard=True, shape=SHAPE):
    rows, cols = _plane_shape(plane, shape)
    arr = np.random.default_rng(5).random((rows, cols, 4)).astype(np.float32) * 0.9 + 0.1
    if hard:
        arr[0, :, 3] = 0.0
    return arr


def _set_all(c, **kw):
    arrays = {p: _rgba(p, **kw) for p in PLANES}
    for p, a in arrays.items():
        c.overlays_api.set_rgba("ext", p, a)
    return arrays


def _expected(c, plane, array, shape=SHAPE):
    """Independent reference (nearest): every render pixel's world point in the shown grid (identity)."""
    render, cur = c._ul_grid, c._ul_cursor
    axis, (ra, ca) = AXES[plane]
    a, b = [d for d in range(3) if d != axis]
    idx = np.zeros((render.shape[a], render.shape[b], 3))
    idx[..., a], idx[..., b] = np.meshgrid(np.arange(render.shape[a]), np.arange(render.shape[b]), indexing="ij")
    idx[..., axis] = cur[axis]
    world = idx @ render.affine[:3, :3].T + render.affine[:3, 3]
    near = np.floor(world + 0.5 + 1e-7).astype(int)
    if plane != "zy":
        near = near.transpose(1, 0, 2)
    inside = np.all((near >= 0) & (near < np.array(shape)), axis=-1)
    inside &= near[..., axis] == _shown(c)[axis]
    r = np.clip(near[..., ra], 0, array.shape[0] - 1)
    col = np.clip(near[..., ca], 0, array.shape[1] - 1)
    return array[r, col], inside


def _check(c, arrays):
    seen_in = seen_out = 0
    for plane, array in arrays.items():
        rgb, a = _layers(c)[plane][-1]
        want, inside = _expected(c, plane, array)
        assert rgb.shape[:2] == c._view.calls[-1][0][plane].shape == inside.shape
        np.testing.assert_allclose(a[inside], want[..., 3][inside], atol=1e-6)
        np.testing.assert_allclose(rgb[inside], want[..., :3][inside] * 255.0, atol=1e-3)
        assert np.all(a[~inside] == 0.0)
        seen_in += int(inside.sum())
        seen_out += int((~inside).sum())
    return seen_in, seen_out


# ----- U1 -----


@pytest.mark.parametrize("affine", [
    FINE,  # finer
    rot(0, 20) @ FINE,  # tilted
    rot(2, 15) @ _affine(0.5, (-2.0, 1.0, -0.25)),  # tilted and partly outside the scan
])
def test_u1_overlays_are_sampled_onto_the_underlay_planes(ctrl, affine):
    _scan(ctrl)
    _underlay(ctrl, affine)
    arrays = _set_all(ctrl)
    inside, outside = _check(ctrl, arrays)
    assert inside > 0
    if affine is not FINE:
        assert outside > 0


def test_u1_linear_only_for_soft_arrays(ctrl):
    _scan(ctrl)
    _underlay(ctrl, _affine(0.5, (0.0, 0.0, 0.0)))  # render pixels between the scan's voxel centers
    ctrl.set_underlay_style(smooth=True)
    ramp = np.tile(np.arange(SHAPE[0], dtype=np.float32), (SHAPE[1], 1))
    ov = ctrl.overlays_api

    def red_row():
        rgb, a = _layers(ctrl)["xy"][-1]
        return rgb[2, 1:6, 0].copy(), a

    ov.set_param("e", "xy", ramp, "gray", 1.0, 0.0, 9.0)
    soft, _ = red_row()
    assert np.all(np.diff(soft) > 0)  # half steps are interpolated
    hard = ramp.copy()
    hard[-1, -1] = np.nan
    ov.set_param("e", "xy", hard, "gray", 1.0, 0.0, 9.0)
    assert np.any(np.diff(red_row()[0]) == 0)  # nearest: two pixels per voxel
    ov.set_param("e", "xy", ramp, "labels", 1.0, 0.0, 9.0)
    assert np.any(np.diff(red_row()[0]) == 0)
    rgba = np.ones(ramp.shape + (4,), dtype=np.float32)
    rgba[..., 0] = ramp / 9.0
    ov.set_rgba("e", "xy", rgba)
    assert np.all(np.diff(red_row()[0]) > 0)
    rgba[0, 0, 3] = 0.0  # hard transparency
    ov.set_rgba("e", "xy", rgba)
    assert np.any(np.diff(red_row()[0]) == 0)
    ctrl.set_underlay_style(smooth=False)
    rgba[0, 0, 3] = 1.0
    ov.set_rgba("e", "xy", rgba)
    assert np.any(np.diff(red_row()[0]) == 0)  # as the shown scan is sampled


# ----- U2 -----


def test_u2_order_and_base_style_do_not_change_the_overlay(ctrl):
    raw = _scan(ctrl)
    _underlay(ctrl)
    ctrl._add_array_layer(raw, np.eye(4), name="L", alpha=0.5)
    high = np.zeros(_plane_shape("xy") + (4,), dtype=np.float32)
    high[..., 0], high[..., 3] = 1.0, 0.5
    low = high[..., [1, 0, 2, 3]].copy()
    ctrl.overlays_api.set_rgba("hi", "xy", high, zindex=5)
    ctrl.overlays_api.set_rgba("lo", "xy", low, zindex=1)
    stack = _layers(ctrl)["xy"]
    assert len(stack) == 4  # shown scan, layer, then the two overlays by zindex
    assert stack[2][0][..., 1].max() == 255.0 and stack[3][0][..., 0].max() == 255.0
    before = [(rgb.copy(), a.copy()) for rgb, a in stack[2:]]
    ctrl.set_underlay_style(alpha=0.1)
    ctrl.set_display_style("base", window=(30.0, 40.0))  # the threshold: values outside are cut
    ctrl.set_display_style("base", negative=True, neg_window=(5.0, 9.0), alpha=0.2)
    for (rgb, a), (rgb0, a0) in zip(_layers(ctrl)["xy"][2:], before):
        np.testing.assert_array_equal(rgb, rgb0)
        np.testing.assert_array_equal(a, a0)


# ----- U3 -----


def _red(c, plane="xy"):
    arr = np.zeros(_plane_shape(plane) + (4,), dtype=np.float32)
    arr[..., 0], arr[..., 3] = 1.0, 1.0
    c.overlays_api.set_rgba("ext", plane, arr)


def _has_red(picture):
    return bool(np.any(np.all(np.asarray(picture) == (255, 0, 0), axis=-1)))


def test_u3_movie_and_mosaic_over_an_underlay(ctrl):
    _scan(ctrl)
    _underlay(ctrl)
    ctrl.state.viewer.show_crosshair = False
    assert not _has_red(ctrl.viewer_movie_plane("xy"))
    _red(ctrl)
    assert _has_red(ctrl.viewer_movie_plane("xy"))
    z = ctrl._ul_cursor[2]
    tiles = ctrl.viewer_mosaic_tiles("z", list(range(8)))
    drawn = _shown(ctrl)[2]
    assert z in [t["index"] for t in tiles]
    for tile in tiles:  # two underlay slices per scan slice; only the slice the array was set for
        assert _has_red(ctrl.viewer_movie_tile(tile)) == (tile["voxel"][2] == drawn)
    assert sum(t["voxel"][2] == drawn for t in tiles) == 2
    assert _shown(ctrl)[2] == drawn and ctrl._ul_cursor[2] == z


def test_u3_registration_mode_keeps_the_overlay_above(ctrl):
    raw = _scan(ctrl)
    _underlay(ctrl)
    lid = ctrl._add_array_layer(raw, np.eye(4), name="L", alpha=0.5)
    _red(ctrl)
    ctrl.enter_registration(lid)
    above = ctrl._reg["frame"]["above"]["xy"]
    assert len(above) == 1 and above[0][1].shape == ctrl._view.calls[-1][0]["xy"].shape and above[0][1].max() == 1.0
    np.testing.assert_array_equal(above[0][1], _layers(ctrl)["xy"][-1][1])


# ----- U4 -----


def test_u4_an_overlay_is_shown_only_on_its_slice(ctrl):
    _scan(ctrl)
    _underlay(ctrl)
    _red(ctrl)
    z0 = _shown(ctrl)[2]
    drawn = []
    ctrl.on_viewer_axis_change("z", ctrl._ul_cursor[2] + 2)  # to another slice of the scan
    assert _shown(ctrl)[2] != z0
    assert len(_layers(ctrl)["xy"]) == 1  # the shown scan only

    token = ctrl.viewer_api.events.subscribe("crosshair_changed", lambda **k: (drawn.append(k["z"]), _red(ctrl)))
    ctrl.on_viewer_axis_change("z", ctrl._ul_cursor[2] - 4)
    assert drawn and len(_layers(ctrl)["xy"]) == 2
    ctrl.viewer_api.events.unsubscribe(token)


def test_u4_without_underlay_the_array_stays_until_redrawn(ctrl):
    _scan(ctrl)
    _red(ctrl)
    ctrl.on_viewer_axis_change("z", 0)
    assert len(_layers(ctrl)["xy"]) == 1  # as before this change


# ----- U5 -----


def test_u5_without_underlay_the_array_is_drawn_as_it_is(ctrl):
    _scan(ctrl)
    arrays = _set_all(ctrl)
    for plane, array in arrays.items():
        (rgb, a), = _layers(ctrl)[plane]
        np.testing.assert_array_equal(rgb, array[..., :3] * 255.0)
        np.testing.assert_array_equal(a, array[..., 3])


def _overlay_over_underlay(ctrl, kind):
    """One overlay over a 256 x 256 underlay; returns the time of each of 15 compositions."""
    shape = (128, 128, 8)
    _scan(ctrl, shape)
    _underlay(ctrl, FINE, (256, 256, 16))
    ctrl.set_underlay_style(smooth=True)
    if kind == "param-linear":
        ctrl.overlays_api.set_param("e", "xy", np.random.default_rng(1).random((128, 128)), "viridis", 0.5)
    else:
        ctrl.overlays_api.set_rgba("e", "xy", _rgba("xy", hard=kind == "rgba-nearest", shape=shape))
    render, cur, view = ctrl._ul_grid, ctrl._ul_cursor, ctrl._view.calls[-1][0]["xy"]
    assert view.shape == (256, 256)
    onto = (render, ctrl._display_grid(), cur, _shown(ctrl), True)
    base = np.zeros(view.shape + (3,), dtype=np.uint8)
    times = []
    for _ in range(15):
        start = time.perf_counter()
        layers = ctrl.overlays_api.planes(shape, onto=onto)["xy"]
        composite_over(base, layers)
        times.append(time.perf_counter() - start)
    assert layers
    return times


U5_KINDS = ["param-linear", "rgba-linear", "rgba-nearest"]


@pytest.mark.parametrize("kind", U5_KINDS)
def test_u5_one_overlay_is_composed_over_an_underlay_at_256(ctrl, kind):
    _overlay_over_underlay(ctrl, kind)


@pytest.mark.speed
@pytest.mark.parametrize("kind", U5_KINDS)
def test_u5_cost_of_one_overlay_over_an_underlay_at_256(ctrl, capsys, kind):
    ms = 1000.0 * float(np.median(_overlay_over_underlay(ctrl, kind)))
    with capsys.disabled():  # the number belongs in the check log
        print(f"\noverlay over underlay, 256 x 256, {kind}: {ms:.2f} ms per view")
    assert ms <= 15.0


# ----- U6 -----


def test_u6_readout_and_painting_are_unchanged(ctrl):
    _scan(ctrl)
    _underlay(ctrl)
    before = ctrl._layer_values()
    _red(ctrl)
    assert ctrl._layer_values() == before
    assert ctrl.on_viewer_paint_press("xy", 1, 1, "paint", 3) is False


def test_u6_roi_drawing_over_an_underlay_is_the_same_with_an_overlay(ctrl):
    _scan(ctrl)
    _underlay(ctrl)

    def drawn():
        ctrl.on_viewer_roi_set("rect", (2, 9, 2, 7), 2)
        roi = ctrl._roi
        got = (roi["axis"], roi["index"], roi["mask"].copy())
        ctrl.on_viewer_roi_clear()
        return got

    before = drawn()
    _red(ctrl)
    after = drawn()
    assert before[:2] == after[:2] and before[2].sum() > 0
    np.testing.assert_array_equal(before[2], after[2])


# ----- F1 -----


class _Scan:
    """Flips as brkraw makes them: a mirror of the world axes."""

    def __init__(self, affine):
        self.affine = affine

    def get_affine(self, reco_id, space=None, flip_x=False, flip_y=False, flip_z=False, **kwargs):
        return np.diag([-1.0 if f else 1.0 for f in (flip_x, flip_y, flip_z)] + [1.0]) @ self.affine


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_f1_flip_keeps_grid_positions_and_layers_right(ctrl, monkeypatch, axis):
    affine = _affine(1.0, (-3.0, -3.0, -1.0))
    scan = _Scan(affine)
    ctrl.state.viewer.space = "scanner"
    ctrl.state.dataset.path = "study"
    ctrl.state.dataset.selected_scan_id = 1
    ctrl.state.dataset.selected_reco_id = 1
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: scan)
    raw = np.arange(np.prod(SHAPE), dtype=np.float32).reshape(SHAPE) + 1.0
    load(ctrl, raw, affine)
    ctrl.state.viewer.x_index, ctrl.state.viewer.y_index, ctrl.state.viewer.z_index = 2, 1, 1
    ctrl._add_array_layer(raw, affine, name="fixed", alpha=1.0)  # in world coordinates
    layer0 = [rgb.copy() for p in PLANES for rgb, _a in _layers(ctrl)[p]]
    scanner0 = ctrl.crosshair_position("scanner")
    world0 = (ctrl._display_grid().affine @ np.r_[_shown(ctrl), 1.0])[:3]
    k = "xyz".index(axis)

    def mirrored():  # the display index of the same raw voxel after the mirror
        idx = list(_shown(ctrl))
        idx[k] = SHAPE[k] - 1 - idx[k]
        return idx

    ctrl.on_viewer_flip_change(axis, True)
    used = scan.get_affine(1, flip_x=axis == "x", flip_y=axis == "y", flip_z=axis == "z")
    data, _ = reorient_to_ras(raw, used)
    grid = ctrl._display_grid()
    reloaded = _resolve_affine_for_space(  # what the load worker gets with the same flip flags
        scan, reco_id=1, space="scanner", subject_type=None, subject_pose=None,
        flip_x=axis == "x", flip_y=axis == "y", flip_z=axis == "z", hook_args={})
    np.testing.assert_array_equal(ctrl._viewer_raw_affine, reloaded)
    np.testing.assert_allclose(grid.affine, ras_display_affine(used, SHAPE))
    np.testing.assert_array_equal(ctrl._viewer_volume, data)
    ctrl.set_crosshair_data(*mirrored())  # the same raw voxel
    np.testing.assert_allclose(ctrl.crosshair_position("scanner"), scanner0)
    mirror = np.ones(3)
    mirror[k] = -1.0
    np.testing.assert_allclose((grid.affine @ np.r_[_shown(ctrl), 1.0])[:3], world0 * mirror)
    # the fixed layer is read at the world points of the flipped grid
    xi, yi, zi = _shown(ctrl)
    ijk = np.stack(np.meshgrid(np.arange(SHAPE[0]), np.arange(SHAPE[1]), indexing="ij"), -1)
    ijk = np.dstack([ijk, np.full(ijk.shape[:2], zi)])
    world = ijk @ grid.affine[:3, :3].T + grid.affine[:3, 3]
    lidx = np.rint((world - affine[:3, 3]) @ np.linalg.inv(affine[:3, :3]).T).astype(int)
    inside = np.all((lidx >= 0) & (lidx < np.array(SHAPE)), axis=-1).T
    (_rgb, a), = _layers(ctrl)["xy"]
    assert inside.any()
    np.testing.assert_array_equal(a > 0, inside)

    ctrl.on_viewer_flip_change(axis, False)
    ctrl.set_crosshair_data(*mirrored())
    np.testing.assert_allclose(ctrl._display_grid().affine, ras_display_affine(affine, SHAPE))
    np.testing.assert_allclose(ctrl.crosshair_position("scanner"), scanner0)
    np.testing.assert_allclose((ctrl._display_grid().affine @ np.r_[_shown(ctrl), 1.0])[:3], world0)
    for got, want in zip((rgb for p in PLANES for rgb, _a in _layers(ctrl)[p]), layer0):
        np.testing.assert_array_equal(got, want)


# ----- F2 -----


@pytest.mark.parametrize("color, rgb", [([0, 255, 0], (0, 255, 0)), ([10, 20, 250], (10, 20, 250))])
def test_f2_the_movie_crosshair_has_the_chosen_color(ctrl, monkeypatch, color, rgb):
    cfg = viewer_config.default_viewer_config()
    cfg.setdefault("ui", {})["crosshair"] = {"color": color}
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    _scan(ctrl)
    frame = ctrl.viewer_movie_plane("xy")
    x, y, _z = _shown(ctrl)
    assert tuple(frame[frame.shape[0] - 1 - y, 0]) == rgb and tuple(frame[0, x]) == rgb
    tile = ctrl.viewer_mosaic_tiles("z", [1])[0]
    assert tuple(ctrl.viewer_movie_tile(tile, crosshair=True)[0, x]) == rgb


def test_f2_hex_and_triples():
    assert _hex_rgb((1, 2, 3)) == (1, 2, 3)
    assert _hex_rgb("#0000ff") == (0, 0, 255)
    assert _hex_rgb(None) == (255, 255, 0)
