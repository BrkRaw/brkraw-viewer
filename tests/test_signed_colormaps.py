"""Colormap card, signed maps and colour bar (b4 spec E); headless, fake view."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.view3d import View3DMixin
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import look_store, viewer_config
from brkraw_viewer.core import colorbar, colormaps, movie
from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.core.composite import effective_ranges, signed_rgba
from brkraw_viewer.ui.components.viewport import ViewportCanvas

from test_core_layers_in_viewer import _View, load, raw_volume

POS, NEG = colormaps.lut("reds-w"), colormaps.lut("blues-w")
#: one value per band: below -High, inside the negative range, the gap (both sides), the positive range, above High
VALUES = np.array([-20.0, -6.0, -1.0, 0.0, 1.0, 6.0, 20.0, np.nan])


def _rgba(values, **kw):
    rgb, a = signed_rgba(values, lut=POS, neg_lut=NEG, **kw)
    return np.concatenate([rgb, a[..., None]], axis=-1)


def _expect(table, index, a=1.0):
    return [*table[index].astype(float), a]


def test_three_bands_have_exact_rgba():
    out = _rgba(VALUES, vmin=2.0, vmax=10.0, negative=True, neg_window=(4.0, 8.0))
    np.testing.assert_array_equal(out[0], _expect(NEG, 255))
    np.testing.assert_array_equal(out[1], _expect(NEG, 127))  # (6-4)/(8-4)
    np.testing.assert_array_equal(out[5], _expect(POS, 127))  # (6-2)/(10-2)
    np.testing.assert_array_equal(out[6], _expect(POS, 255))
    assert not out[[2, 3, 4, 7], 3].any()  # between -Low(neg) and +Low, and NaN


def test_negative_off_makes_negative_values_transparent_and_keeps_the_single_map():
    out = _rgba(VALUES, vmin=2.0, vmax=10.0)
    assert not out[[0, 1, 2, 7], 3].any() and out[[3, 4, 5, 6], 3].all()
    np.testing.assert_array_equal(out[4], _expect(POS, 0))  # below Low: the first colour, as before
    signed = _rgba(VALUES, vmin=-10.0, vmax=10.0)  # a single map over a signed window keeps negative values
    assert signed[:7, 3].all()


def test_raw_gray_planes_keep_negative_values_in_a_window_below_zero():
    plane = np.array([[-5.0, 0.0, 5.0, 10.0]])
    assert ViewportCanvas._base_to_rgb(plane, (-10.0, 10.0))[0, :, 0].tolist() == [63, 127, 191, 255]
    assert movie.plane_rgb(plane, window=(-10.0, 10.0))[0, :, 0].tolist() == [63, 127, 191, 255]


def test_ranges_in_use():
    assert effective_ranges((-3.0, 9.0), False) == ((-3.0, 9.0), None)
    assert effective_ranges((-3.0, 9.0), True) == ((0.0, 9.0), (0.0, 9.0))  # mirrored
    assert effective_ranges((2.0, 9.0), True, (1.0, 5.0)) == ((2.0, 9.0), (1.0, 5.0))


def test_colour_bar_values():
    spec = {"cmap": "reds-w", "window": (2.0, 10.0), "negative": True, "neg_cmap": "blues-w", "neg_window": (4.0, 8.0)}
    assert colorbar.bar_axis(spec) == (-10.0, 10.0)
    assert colorbar.bar_ticks(spec) == [-8.0, -4.0, 0.0, 2.0, 10.0]
    rgb, shown = colorbar.bar_colours(spec, 21)  # one sample per unit
    assert shown[:7].all() and not shown[7:12].any() and shown[12:].all()
    np.testing.assert_array_equal(rgb[0], NEG[255])
    np.testing.assert_array_equal(rgb[20], POS[255])
    single = {**spec, "negative": False}
    assert colorbar.bar_axis(single) == (2.0, 10.0) and colorbar.bar_ticks(single) == [2.0, 6.0, 10.0]
    assert colorbar.bar_image(spec, 21, 3).shape == (3, 21, 3)


def test_white_maps_start_white_and_darken():
    for name in ("reds-w", "blues-w", "greens-w", "grays-w", "purples-w", "hot-w"):
        table = colormaps.lut(name).astype(int)
        assert table[0].tolist() == [255, 255, 255] and table[255].sum() < 200, name


def test_3d_signed_layers_split_the_two_sides():
    vol = np.zeros((2, 2, 2), dtype=np.float32)
    vol[0, 0, 0], vol[1, 1, 1] = 5.0, -5.0
    out = View3DMixin._3d_signed_layers(vol, "mip", (2.0, 10.0), {"neg_window": None, "neg_cmap": "blues-w"},
                                        cmap="reds-w", opacity=1.0, tf=None, name="m")
    assert [(layer.vmin, layer.vmax) for layer in out] == [(2.0, 10.0), (2.0, 10.0)]
    assert out[1].volume[1, 1, 1] == 5.0 and out[0].tf[0] == (0.0, 0.0)


def _sides_volume():
    vol = np.zeros((12, 12, 12), dtype=np.float32)
    vol[1:5, 1:5, 1:5], vol[7:11, 7:11, 7:11] = 10.0, -10.0
    return vol


def _colour(layer):
    """Mean colour of the solid pixels of one 3D layer drawn alone."""
    rgba = r3d.NumpyRenderer().render(r3d.Scene([layer]), r3d.default_camera(), (64, 64))
    solid = rgba[..., 3] > 200
    assert solid.any()
    return rgba[solid][:, :3].astype(float).mean(axis=0)


@pytest.mark.parametrize("mode", r3d.MODES)
def test_3d_signed_map_draws_both_sides_in_every_mode(mode):
    out = View3DMixin._3d_signed_layers(_sides_volume(), mode, (2.0, 10.0), {"neg_window": None, "neg_cmap": "blues-w"},
                                        cmap="reds-w", opacity=1.0, tf=None, name="m")
    assert [layer.mode for layer in out] == [mode, mode]
    red, blue = _colour(out[0]), _colour(out[1])
    assert red[0] > red[2] + 10 and blue[2] > blue[0] + 10


@pytest.fixture
def ctrl(monkeypatch, tmp_path):
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: viewer_config.default_viewer_config())
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    c = ViewerController()
    c._view = _View()
    load(c, raw_volume())
    return c


def _signed_layer(c):
    grid = c._display_grid()
    data = (np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape) % 41) - 20.0
    return c._add_array_layer(data, grid.affine, name="map"), data


def test_layer_is_drawn_with_both_maps(ctrl):
    lid, data = _signed_layer(ctrl)
    ctrl.set_display_style(lid, cmap="reds-w", window=(2.0, 10.0), negative=True, neg_cmap="blues-w",
                           neg_window=(4.0, 8.0), interpolation="nearest")
    rgb, a = ctrl._view.calls[-1][1]["layers"]["xy"][-1]
    values = data[:, :, ctrl.state.viewer.z_index].T
    want = _rgba(values, vmin=2.0, vmax=10.0, negative=True, neg_window=(4.0, 8.0))
    np.testing.assert_array_equal(rgb[a > 0], want[..., :3][a > 0])
    np.testing.assert_array_equal(a, want[..., 3].astype(np.float32))


def test_switch_copy_range_and_off(ctrl):
    lid, _ = _signed_layer(ctrl)
    ctrl.set_display_style(lid, window=(-20.0, 20.0))
    ctrl.on_viewer_negative(lid, True)
    layer = ctrl._layers.get(lid)
    assert layer.negative and layer.window == layer.neg_window == (4.0, 20.0)
    ctrl.on_viewer_signed_range(lid, "+", 2.0, 10.0)
    ctrl.on_viewer_copy_range(lid, "+-")
    assert ctrl._layers.get(lid).neg_window == (2.0, 10.0)
    ctrl.on_viewer_signed_range(lid, "-", 3.0, 7.0)
    ctrl.on_viewer_copy_range(lid, "-+")
    assert ctrl._layers.get(lid).window == (3.0, 7.0)
    with pytest.raises(ValueError):
        ctrl.on_viewer_signed_range(lid, "+", -1.0, 7.0)
    ctrl.on_viewer_negative(lid, False)
    assert ctrl._layers.get(lid).negative is False


def test_colour_bar_follows_the_switch_and_the_row(ctrl):
    lid, _ = _signed_layer(ctrl)
    ctrl.set_display_style(lid, window=(2.0, 10.0))
    assert ctrl.viewer_colorbar_data(lid) is None
    ctrl.on_viewer_colorbar_change(True)
    assert ctrl.viewer_colorbar_data(lid)["window"] == (2.0, 10.0)
    assert ctrl.viewer_colorbar_data("base")["negative"] is False


def test_api_round_trip(ctrl):
    lid, _ = _signed_layer(ctrl)
    api = ctrl.viewer_api.layers
    for target in (lid, "base"):
        api.set_style(target, cmap="reds-w", window=(1.0, 9.0), negative=True, neg_cmap="greens-w",
                      neg_window=(2.0, 8.0))
        style = api.get_style(target)
        assert (style["cmap"], style["window"], style["negative"], style["neg_cmap"], style["neg_window"]) == (
            "reds-w", (1.0, 9.0), True, "greens-w", (2.0, 8.0))
    info = next(i for i in api.list_layers() if i.id == lid)
    assert (info.window, info.negative, info.neg_cmap, info.neg_window) == ((1.0, 9.0), True, "greens-w", (2.0, 8.0))
    with pytest.raises(ValueError):
        api.set_style(lid, neg_window=(-1.0, 2.0))
    assert api.get_style(lid)["neg_window"] == (2.0, 8.0)


@pytest.mark.parametrize("mode", ["MIP", "Composite"])
def test_scene_applies_the_maps_in_each_image_3d_mode(ctrl, mode):
    lid, _ = _signed_layer(ctrl)
    ctrl.set_display_style(lid, window=(-20.0, 20.0))
    ctrl.on_viewer_layer_3d(lid, mode=mode)
    single = ctrl.viewer_3d_scene().layers
    assert len(single) == 1 and np.any(single[0].volume < 0)  # a single map keeps a window below 0
    assert (single[0].vmin, single[0].vmax) == (-20.0, 20.0)
    ctrl.set_display_style(lid, window=(2.0, 10.0), negative=True, neg_cmap="blues-w", neg_window=(4.0, 8.0))
    assert [(layer.vmin, layer.vmax) for layer in ctrl.viewer_3d_scene().layers] == [(2.0, 10.0), (4.0, 8.0)]


# ----- white background, session and presets -----

#: below the negative range end, inside the gap, 0, inside the positive range, outside the data
PLANE = np.array([[-6.0, -1.0, 0.0, 6.0, np.nan]], dtype=np.float32)


def _base_pixels(ctrl, window=(2.0, 10.0)):
    return ctrl._styled_base_views({"xy": PLANE}, window, False)["xy"][0].tolist()


@pytest.mark.parametrize("background, gap", [("black", [0, 0, 0]), ("white", [255, 255, 255])])
def test_signed_base_image_is_laid_over_the_background(background, gap):
    c = ViewerController()
    c.on_viewer_background_change(background)
    c.state.viewer.style.update(cmap="reds-w", negative=True, neg_cmap="blues-w", neg_window=(4.0, 8.0))
    assert _base_pixels(c) == [NEG[127].tolist(), gap, gap, POS[127].tolist(), gap]


def test_a_plain_gray_base_keeps_its_raw_planes():
    c = ViewerController()
    views = {"xy": PLANE[:, :4]}
    for background in ("black", "white"):
        c.on_viewer_background_change(background)
        c.state.viewer.style.update(cmap="gray")
        assert c._styled_base_views(views, (-10.0, 10.0), False) is views
    c.on_viewer_background_change("black")
    with_nan = {"xy": PLANE}
    assert c._styled_base_views(with_nan, (-10.0, 10.0), False) is with_nan


def test_a_single_coloured_base_map_keeps_negative_values():
    c = ViewerController()
    c.state.viewer.style.update(cmap="jet")
    jet = colormaps.lut("jet")
    pixels = _base_pixels(c, window=(0.0, 12.0))
    assert pixels == [jet[0].tolist(), jet[0].tolist(), jet[0].tolist(), jet[127].tolist(), jet[0].tolist()]


def test_colour_bar_gap_takes_the_background_colour():
    spec = {"cmap": "reds-w", "window": (2.0, 10.0), "negative": True, "neg_cmap": "blues-w", "neg_window": (4.0, 8.0)}
    for gap in ((255, 255, 255), (17, 17, 17)):
        strip = colorbar.bar_image(spec, 21, 2, gap=gap)
        assert (strip[:, 7:12] == np.asarray(gap, dtype=np.uint8)).all()
        np.testing.assert_array_equal(strip[0, 0], NEG[255])


def _signed_fields_of(look, key):
    got = look["display"][key]
    return got["negative"], got["neg_cmap"], got["neg_window"]


def test_session_and_preset_keep_the_negative_row_and_the_colour_bar(monkeypatch, tmp_path):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "conf"))
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)
    first = ViewerController()
    first.restore_session()
    first.set_display_style("base", cmap="reds-w", window=(2.0, 10.0), negative=True, neg_cmap="greens-w",
                            neg_window=(3.0, 7.0))
    first.on_viewer_colorbar_change(True)
    first.save_viewer_preset("signed")
    first.on_save_session()

    second = ViewerController()
    assert second.restore_session() is True
    style = second.state.viewer.style
    assert (style.negative, style.neg_cmap, style.neg_window) == (True, "greens-w", (3.0, 7.0))
    assert second.viewer_colorbar_enabled() is True
    assert second.capture_look()["display"]["base"]["window"] == [2.0, 10.0]

    second.reset_viewer_look()
    assert second.state.viewer.style.negative is False and second.viewer_colorbar_enabled() is False
    assert _signed_fields_of(second.capture_look(), "base") == (False, "blues-w", None)

    assert second.apply_viewer_preset("signed") is True
    assert _signed_fields_of(second.capture_look(), "base") == (True, "greens-w", [3.0, 7.0])
    assert second.viewer_colorbar_enabled() is True


def test_unusable_signed_values_of_a_saved_look_are_dropped():
    look = look_store.sanitize({"colorbar": 1, "display": {"base": {
        "negative": "yes", "neg_cmap": "nope", "neg_window": [-1.0, 2.0], "alpha": 0.5}}})
    assert look == {"display": {"base": {"alpha": 0.5}}}


def test_reset_switches_off_the_negative_row_of_layers(ctrl):
    ctrl._view.capture_window_look = lambda: {}  # the real window returns a dict
    lid, _ = _signed_layer(ctrl)
    ctrl.set_display_style(lid, window=(2.0, 10.0), negative=True, neg_cmap="greens-w", neg_window=(3.0, 7.0))
    assert ctrl.capture_look()["display"]["image"]["neg_window"] == [3.0, 7.0]
    ctrl.reset_viewer_look()
    layer = ctrl._layers.get(lid)
    assert (layer.negative, layer.neg_cmap, layer.neg_window) == (False, "blues-w", None)
