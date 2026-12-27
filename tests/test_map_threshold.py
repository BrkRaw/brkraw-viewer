"""Threshold, fading and outline of image layers: the core and the controller, no Tk window.

Also the plane arrays of extensions on the mosaic tiles without an underlay.
"""
from __future__ import annotations

import logging
import time

import numpy as np
import pytest

from brkraw_viewer.app.services import look_store
from brkraw_viewer.core import movie as mv
from brkraw_viewer.core.composite import (
    LayerPlane, border_plane, composite_over, draw_borders, has_borders, outline_plane, screen_borders, signed_rgba,
    threshold_alpha,
)
from brkraw_viewer.core.layers import Layer, LayerError, LayerStack
from brkraw_viewer.core.resample import Grid

from conftest import REPORT_LINES
from test_core_layers_in_viewer import ctrl, load, raw_volume  # noqa: F401  (fixture)

STYLE = dict(cmap="red", window=(0.0, 3.0), negative=True, neg_cmap="blues-w", neg_window=(0.0, 3.0),
             interpolation="nearest")


def _values(shape, seed=5):
    data = np.random.default_rng(seed).uniform(-3.0, 3.0, size=shape).astype(np.float32)
    data[1, 1, :] = np.nan
    return data


def _scan(c):
    load(c, raw_volume())
    c.state.viewer.show_crosshair = False
    return c._display_grid()


def _add(c, data, name="map", **fields):
    grid = c._display_grid()
    return c._add_array_layer(data, grid.affine, name=name, **{**STYLE, **fields})


def _planes(c):
    c._render_viewer_views()
    return c._view.calls[-1][1]["layers"]


def _xy(c, data):
    return data[:, :, c.state.viewer.z_index].T


# ----- H1 -----


def test_without_a_threshold_the_plane_is_what_it_was(ctrl):  # noqa: F811
    from brkraw_viewer.app.controller.viewer import _lut

    grid = _scan(ctrl)
    data = _values(grid.shape)
    lid = _add(ctrl, data, alpha=0.7)
    rgb, a = _planes(ctrl)["xy"][0]
    want_rgb, want_a = signed_rgba(_xy(ctrl, data).astype(np.float64), lut=_lut("red"), vmin=0.0, vmax=3.0,
                                   negative=True, neg_lut=_lut("blues-w"), neg_window=(0.0, 3.0), alpha=0.7)
    np.testing.assert_array_equal(rgb, want_rgb)
    np.testing.assert_array_equal(a, want_a)
    assert not has_borders(_planes(ctrl)["xy"])
    layer = ctrl._layers.get(lid)
    assert (layer.threshold, layer.below, layer.threshold_layer, layer.outline) == (None, "fade", None, False)


@pytest.mark.parametrize("below", ["fade", "hide"])
def test_pixels_follow_the_formula_for_both_signs_and_nan(ctrl, below):  # noqa: F811
    grid = _scan(ctrl)
    data = _values(grid.shape)
    plain = data.copy()
    lid = _add(ctrl, data, alpha=0.8, visible=False)
    under = np.asarray(ctrl.viewer_movie_plane("xy"))  # the scan alone
    ctrl._layers.update(lid, visible=True, threshold=1.5, below=below)
    rgb, a = _planes(ctrl)["xy"][0]
    v = _xy(ctrl, data).astype(np.float64)
    faded = (v / 1.5) ** 2 if below == "fade" else np.zeros_like(v)
    factor = np.nan_to_num(np.where(np.abs(v) >= 1.5, 1.0, faded))
    factor[np.isnan(v)] = 0.0
    assert (v > 1.5).any() and (v < -1.5).any() and (np.abs(v) < 1.5).any() and np.isnan(v).any()
    want = (float(np.float32(0.8)) * factor).astype(np.float32)
    np.testing.assert_array_equal(a, want)
    weight = want[:, :, None].astype(np.float64)
    mixed = weight * rgb + (1.0 - weight) * under[::-1]
    np.testing.assert_array_equal(np.asarray(ctrl.viewer_movie_plane("xy")),
                                  np.floor(mixed + 0.5).astype(np.uint8)[::-1])
    np.testing.assert_array_equal(data, plain)  # display only


def test_threshold_alpha_at_the_edges():
    values = np.array([0.0, 1.0, -1.0, 2.0, -2.0, np.nan])
    np.testing.assert_allclose(threshold_alpha(1.0, values, 2.0, "fade"), [0, 0.25, 0.25, 1, 1, 0])
    np.testing.assert_array_equal(threshold_alpha(1.0, values, 2.0, "hide"), [0, 0, 0, 1, 1, 0])
    np.testing.assert_array_equal(threshold_alpha(1.0, values, 0.0, "fade"), [1, 1, 1, 1, 1, 0])


def _reference_alpha(alpha, values, threshold, below):
    """The formula as written out, pixel rule by pixel rule."""
    magnitude = np.abs(np.asarray(values, dtype=np.float64))
    reached = magnitude >= threshold
    if below == "fade" and threshold > 0:
        with np.errstate(invalid="ignore"):
            factor = np.where(reached, 1.0, np.nan_to_num(np.square(magnitude / threshold), nan=0.0))
    else:
        factor = reached.astype(np.float64)
    return (np.asarray(alpha, dtype=np.float64) * factor).astype(np.float32)


def _reference_borders(picture, planes):
    """The lines taken from ``screen_borders``, which builds the whole array of the size of the picture."""
    for border in sorted((p.border for p in planes), key=lambda b: not b.under):
        codes = screen_borders(np.flipud(border.codes), picture.shape[:2])
        picture[codes != 0] = border.palette[codes[codes != 0]]
    return picture


@pytest.mark.parametrize("below", ["fade", "hide"])
@pytest.mark.parametrize("threshold", [0.0, 0.3, 1.5, 3.0, np.inf])
def test_threshold_alpha_equals_the_reference_on_random_values(below, threshold):
    rng = np.random.default_rng(7)
    values = rng.uniform(-4.0, 4.0, size=(40, 30))
    values[rng.random(values.shape) < 0.1] = np.nan
    values[0, :6] = [np.inf, -np.inf, 1.5, -1.5, np.nextafter(1.5, 0.0), 0.0]
    alpha = rng.random(values.shape).astype(np.float32)
    got = threshold_alpha(alpha, values, threshold, below)
    assert got.dtype == np.float32
    np.testing.assert_array_equal(got, _reference_alpha(alpha, values, threshold, below))


@pytest.mark.parametrize("size", [(9, 13), (36, 52), (37, 61), (9, 60), (50, 13), (5, 7), (40, 7), (5, 40)])
def test_drawn_lines_equal_the_reference_on_random_layers(size):
    rng = np.random.default_rng(11)
    shape = (9, 13)
    colors = {1: (255, 0, 0), 2: (0, 255, 0), 3: (0, 0, 255)}
    for fill in (0.0, 0.05, 0.4, 0.9, 1.0):
        labels = np.where(rng.random(shape) < fill, rng.integers(1, 4, size=shape), 0)
        planes = [
            LayerPlane(None, None, border_plane(labels, colors=colors)),
            LayerPlane(None, None, outline_plane(rng.random(shape) < fill, "#102030")),
        ]
        for chosen in ([planes[0]], [planes[1]], planes):
            back = rng.integers(0, 256, size=size + (3,), dtype=np.uint8)
            want = _reference_borders(back.copy(), chosen)
            np.testing.assert_array_equal(draw_borders(back.copy(), chosen, shape), want)
            flipped = back[::-1].copy()[::-1]  # a picture that is not contiguous in memory
            np.testing.assert_array_equal(draw_borders(flipped, chosen, shape), want)


def test_the_values_under_the_crosshair_do_not_change(ctrl):  # noqa: F811
    grid = _scan(ctrl)
    lid = _add(ctrl, _values(grid.shape))
    before = ctrl._layer_values()
    kept = ctrl.viewer_api.layers.get_overlay_array(lid)
    ctrl._layers.update(lid, threshold=100.0, below="hide", outline=True)
    ctrl._render_viewer_views()
    assert ctrl._layer_values() == before
    np.testing.assert_array_equal(ctrl.viewer_api.layers.get_overlay_array(lid), kept)


# ----- H2 -----


def _coarse_source(c, shape):
    """A layer on a grid of twice the voxel size whose value is its x index."""
    grid = c._display_grid()
    small = tuple(n // 2 + 1 for n in shape)
    data = np.broadcast_to(np.arange(small[0], dtype=np.float32)[:, None, None], small).copy()
    affine = grid.affine @ np.diag([2.0, 2.0, 2.0, 1.0])
    return c._add_array_layer(data, affine, name="t", visible=False), small[0]


@pytest.mark.parametrize("interpolation", ["nearest", "linear"])
def test_another_layer_gives_the_threshold_values_from_its_own_grid(ctrl, interpolation):  # noqa: F811
    grid = _scan(ctrl)
    shown = _add(ctrl, np.full(grid.shape, -2.0, np.float32), interpolation=interpolation)
    source, m = _coarse_source(ctrl, grid.shape)
    ctrl._layers.update(shown, threshold=1.2, below="hide", threshold_layer=source)
    a = _planes(ctrl)["xy"][0][1]
    x = np.arange(grid.shape[0]) / 2.0
    t = np.floor(x + 0.5) if interpolation == "nearest" else np.minimum(x, m - 1)
    reached = (t >= 1.2) & (x < m - 0.5)
    np.testing.assert_array_equal(a > 0, np.broadcast_to(reached, a.shape))


def test_removing_the_source_switches_the_threshold_off_and_says_so_once(ctrl):  # noqa: F811
    grid = _scan(ctrl)
    api = ctrl.viewer_api.layers
    one = np.ones(grid.shape, np.float32)
    for remove in (api.remove_overlay, ctrl.on_viewer_layer_delete):
        source = api.add_overlay(one, grid.affine, name="t")
        shown = api.add_overlay(one, grid.affine, name="effect", threshold=2.0, threshold_layer=source)
        del ctrl._view.status[:]
        remove(source)
        layer = ctrl._layers.get(shown)
        assert layer.threshold_layer is None and layer.threshold is None
        assert len(ctrl._view.status) == 1 and "effect" in ctrl._view.status[0], ctrl._view.status
        api.remove_overlay(shown)


def test_a_new_scan_grid_keeps_the_source(ctrl):  # noqa: F811
    grid = _scan(ctrl)
    one = np.ones(grid.shape, np.float32)
    shown, source = _add(ctrl, one, "effect"), _add(ctrl, one, "t")
    ctrl._layers.update(shown, threshold=2.0, threshold_layer=source)
    moved = grid.affine.copy()
    moved[0, 3] += 1.0
    ctrl._sync_base_layer(Grid(grid.shape, moved, grid.space))
    layer = ctrl._layers.get(shown)
    assert layer.threshold_layer == source and layer.threshold == 2.0


def test_wrong_sources_and_cycles_are_refused_and_change_nothing(ctrl):  # noqa: F811
    grid = _scan(ctrl)
    one = np.ones(grid.shape, np.float32)
    a, b, c = (_add(ctrl, one, name) for name in "abc")
    label = ctrl._add_array_layer(one.astype(np.uint8), grid.affine, name="lab", kind="label")
    ctrl._layers.update(a, threshold_layer=b)
    ctrl._layers.update(b, threshold_layer=c)
    for target, source in ((a, a), (b, a), (c, a), (a, "base"), (a, label), (a, "nobody")):
        with pytest.raises(LayerError):
            ctrl._layers.update(target, alpha=0.5, threshold_layer=source)
    assert [ctrl._layers.get(i).alpha for i in (a, b, c)] == [1.0, 1.0, 1.0]
    assert ctrl._layers.get(c).threshold_layer is None
    count = len(ctrl._layers)
    with pytest.raises(LayerError):
        ctrl.viewer_api.layers.add_overlay(one, grid.affine, name="x", layer_id="me", threshold_layer="me")
    assert len(ctrl._layers) == count and "me" not in ctrl._layer_data


# ----- H3 -----


def test_outline_lies_around_what_reaches_the_threshold(ctrl):  # noqa: F811
    grid = _scan(ctrl)
    data = np.zeros(grid.shape, np.float32)
    data[1:5, 1:5] = -2.0
    lid = _add(ctrl, data, window=(0.1, 3.0), neg_window=(0.1, 3.0), threshold=1.0)
    assert not has_borders(_planes(ctrl)["xy"])  # off by default
    ctrl._layers.update(lid, outline=True)
    plane = _planes(ctrl)["xy"][0]
    np.testing.assert_array_equal(plane.border.codes != 0, _xy(ctrl, data) != 0)
    assert plane.border.palette[1].tolist() == [0, 0, 0] and plane.border.under
    ctrl._layers.update(lid, border_color="#00ff00", alpha=0.0)  # opaque, as border lines are
    plane = _planes(ctrl)["xy"][0]
    assert plane.border.palette[1].tolist() == [0, 255, 0] and not plane[1].any() and plane.border.codes.any()
    frame = ctrl.viewer_movie_plane("xy")
    assert isinstance(frame, mv.ScaledFrame) and (frame.at_scale(4) == (0, 255, 0)).all(axis=2).any()


def test_region_borders_are_drawn_above_outlines():
    mask = np.zeros((6, 6), bool)
    mask[1:5, 1:5] = True
    region = LayerPlane(None, None, border_plane(mask.astype(np.uint8), colors={1: (255, 0, 0)}))
    line = LayerPlane(None, None, outline_plane(mask, "#00ff00"))
    for order in ([region, line], [line, region]):
        picture = draw_borders(np.zeros((12, 12, 3), np.uint8), order, mask.shape)
        assert (picture == (255, 0, 0)).all(axis=2).any() and not (picture == (0, 255, 0)).all(axis=2).any()


# ----- H4 and H7 -----


def test_fields_through_the_api_are_checked_before_anything_is_applied(ctrl):  # noqa: F811
    grid = _scan(ctrl)
    api = ctrl.viewer_api.layers
    one = np.ones(grid.shape, np.float32)
    lid = api.add_overlay(one, grid.affine, name="m", threshold=1, below="hide", outline=True)
    style = api.get_style(lid)
    assert (style["threshold"], style["below"], style["threshold_layer"], style["outline"],
            style["border_color"]) == (1.0, "hide", None, True, None)
    api.set_style(lid, threshold=None, below="fade", outline=False, border_color="#ABCDEF", alpha=0.5)
    style = api.get_style(lid)
    assert (style["threshold"], style["below"], style["outline"], style["border_color"]) == (
        None, "fade", False, "#abcdef")
    for bad in ({"threshold": -1}, {"threshold": float("nan")}, {"threshold": True}, {"threshold": "2"},
                {"below": "gone"}, {"outline": 1}, {"threshold_layer": 3}):
        with pytest.raises(ValueError):
            api.set_style(lid, alpha=0.1, **bad)
        with pytest.raises(ValueError):
            api.set_overlay(lid, alpha=0.1, **bad)
        with pytest.raises(ValueError):
            api.add_overlay(one, grid.affine, name="bad", **bad)
    assert api.get_style(lid)["alpha"] == 0.5 and len(ctrl._layers) == 2
    label = api.add_overlay(one.astype(np.uint8), grid.affine, name="lab", kind="label")
    assert "threshold" not in api.get_style("base") and "threshold" not in api.get_style(label)
    for target in ("base", label):
        for fields in ({"threshold": 1.0}, {"outline": True}, {"below": "hide"}):
            with pytest.raises(ValueError):
                api.set_style(target, **fields)
    with pytest.raises(LayerError):
        api.add_overlay(one.astype(np.uint8), grid.affine, name="l2", kind="label", threshold=1.0)
    with pytest.raises(LayerError):
        LayerStack().add(Layer(id="base", name="b", kind="image", source="scan", space="scanner",
                               shape=(2, 2, 2), affine=np.eye(4), dtype="float32", threshold=1.0))


def test_the_saved_look_keeps_the_settings_and_reset_removes_them(ctrl, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "conf"))
    grid = _scan(ctrl)
    one = np.ones(grid.shape, np.float32)
    lid = _add(ctrl, one, threshold=2.5, below="hide", outline=True, border_color="#112233")
    ctrl._view = None  # no window: only the settings count here
    saved = ctrl.capture_look()["display"]["image"]
    assert (saved["threshold"], saved["below"], saved["outline"], saved["border_color"]) == (
        2.5, "hide", True, "#112233")
    assert look_store.sanitize({"display": {"image": saved}})["display"]["image"] == saved
    ctrl.reset_viewer_look()
    got = ctrl._layers.get(lid)
    assert (got.threshold, got.below, got.outline, got.border_color) == (None, "fade", False, None)
    ctrl.apply_look({"display": {"image": saved}})
    got = ctrl._layers.get(lid)
    assert (got.threshold, got.below, got.outline, got.border_color) == (2.5, "hide", True, "#112233")
    source = _add(ctrl, one, "t")
    ctrl._layers.update(source, threshold=None, outline=False)
    ctrl._layers.move(lid, 2)  # the topmost image layer is remembered
    ctrl._layers.update(lid, threshold_layer=source)
    assert "threshold" not in ctrl.capture_look()["display"]["image"]  # it counts another layer's values
    ctrl.apply_look({"display": {"image": {"threshold": 9.0}}})
    assert ctrl._layers.get(lid).threshold == 2.5


# ----- H8 -----


@pytest.mark.speed
def test_threshold_and_outline_cost_at_most_5_ms_a_view():
    rng = np.random.default_rng(2)
    values = rng.normal(size=(128, 128))
    values = (values + np.roll(values, 1, 0) + np.roll(values, 1, 1)).astype(np.float64)
    lut = np.stack([np.arange(256, dtype=np.uint8)] * 3, axis=1)
    base = np.zeros((128, 128, 3), np.uint8)

    def view(cut: bool) -> float:
        start = time.perf_counter()
        rgb, a = signed_rgba(values, lut=lut, vmin=0.0, vmax=3.0, alpha=1.0)
        plane = (rgb, a)
        if cut:
            faded = threshold_alpha(a * np.float32(0.8), values, 1.5, "fade")
            reached = np.abs(values) >= 1.5
            plane = LayerPlane(rgb, faded, outline_plane((a > 0) & reached, None))
        picture = composite_over(base, [plane])
        picture = np.repeat(np.repeat(picture[::-1], 4, axis=0), 4, axis=1)  # 512 x 512 drawn pixels
        draw_borders(picture, [plane], (128, 128))
        return time.perf_counter() - start

    view(True), view(False)
    # the lowest of three medians: other work on the machine only adds time
    medians = [float(np.median([view(True) - view(False) for _ in range(31)])) for _ in range(3)]
    median = min(medians) * 1000.0
    line = (f"threshold and outline of a 128 x 128 layer at 512 x 512: +{median:.2f} ms per view "
            "(lowest of three medians of 31)")
    REPORT_LINES.append(line)
    logging.getLogger("brkraw_viewer.test").info(line)
    assert median <= 5.0, line


# ----- H9 -----


@pytest.mark.parametrize("axis, plane", [("z", "xy"), ("y", "xz"), ("x", "zy")])
def test_extension_arrays_are_on_the_mosaic_tile_of_their_slice_only(ctrl, axis, plane):  # noqa: F811
    grid = _scan(ctrl)
    x, y, z = grid.shape
    shape = {"xy": (y, x), "xz": (z, x), "zy": (y, z)}[plane]
    ctrl.viewer_api.overlays.set_param("ext", plane, np.ones(shape, np.float32))
    set_for = getattr(ctrl.state.viewer, f"{axis}_index")
    count = grid.shape["xyz".index(axis)]
    tiles = ctrl.viewer_mosaic_tiles(axis, list(range(count)))
    assert len(tiles) == count
    assert [t["index"] for t in tiles if t["layers"]] == [set_for]
    setattr(ctrl.state.viewer, f"{axis}_index", (set_for + 1) % count)
    assert len(_planes(ctrl)[plane]) == 1  # the slice views are as before
    tiles = ctrl.viewer_mosaic_tiles(axis, list(range(count)))
    assert [t["index"] for t in tiles if t["layers"]] == [set_for]
