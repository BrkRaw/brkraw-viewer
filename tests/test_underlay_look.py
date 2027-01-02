"""Each Layers row controls only its own pixels, including in captured frames and mosaic tiles."""

import numpy as np
import pytest

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.core.composite import window_to_index
from brkraw_viewer.utils.orientation import reorient_to_ras
from test_underlay import COARSE, COARSE_AFF, FAR_AFF, HI, HI_AFF, _ras_frame0, _show, env, uenv  # noqa: F401


def _color(values, cmap, window):
    rgb = np.zeros(values.shape + (3,), dtype=np.uint8)
    rgb[..., ("red", "green", "blue").index(cmap)] = window_to_index(values, *window)
    return rgb


def _over(rgb, alpha, background):
    return np.floor(rgb * alpha + background * (1 - alpha) + 0.5).astype(np.uint8)


def test_both_rows_color_only_their_own_planes(uenv):
    c = uenv
    c.state.viewer.show_crosshair = False
    scan = dict(cmap="red", window=(0, 320), alpha=0.25)
    under = dict(cmap="blue", window=(0, 100), alpha=0.5)
    c.on_viewer_style_change("base", **scan)
    _show(c)
    scan["alpha"] = 0.6
    c.on_viewer_style_change(UNDERLAY_ROW_ID, **under)
    z = c.state.viewer.z_index
    scan_values = _ras_frame0()[:, :, z].T.repeat(2, axis=0).repeat(2, axis=1)
    under_values = reorient_to_ras(HI, HI_AFF)[0][:, :, 2 * z + 1].T

    def check():
        base = _over(_color(under_values, under["cmap"], under["window"]), under["alpha"], 0)
        rgb = _color(scan_values, scan["cmap"], scan["window"])
        tile = c.viewer_mosaic_tiles("z", [z])[0]
        for bottom, layers in ((c._view.views["xy"], c._view.kw["layers"]["xy"]), (tile["base"], tile["layers"])):
            np.testing.assert_array_equal(bottom, base)
            np.testing.assert_array_equal(layers[0][0], rgb)
            np.testing.assert_allclose(layers[0][1], scan["alpha"])
        expected = _over(rgb, float(np.float32(scan["alpha"])), base)
        np.testing.assert_array_equal(c.viewer_movie_plane("xy"), expected[::-1])
        for row, style in (("base", scan), (UNDERLAY_ROW_ID, under)):
            info = c.viewer_style_info(row)
            assert {k: info[k] for k in style} == style
        source = c.viewer_mosaic_sources("z", [z])[0]["source"]
        pick = (np.array([0, 5, 14]), np.array([2, 9]))
        picked, layers = source.planes(pick)
        np.testing.assert_array_equal(picked, base[np.ix_(*pick)])
        np.testing.assert_array_equal(layers[0][0], rgb[np.ix_(*pick)])
        return source.key()

    key = check()
    for row, style, changes in (
        (UNDERLAY_ROW_ID, under, dict(cmap="green", window=(25, 80), alpha=0.25)),
        ("base", scan, dict(cmap="blue", window=(50, 230), alpha=0.75)),
    ):
        for field, value in changes.items():
            style[field] = value
            c.on_viewer_style_change(row, **{field: value})
            new_key = check()
            assert new_key != key
            key = new_key


@pytest.mark.parametrize("background, level", [("black", 0), ("white", 255)])
def test_underlay_opacity_and_visibility_are_over_the_background(uenv, background, level):
    c = uenv
    _show(c)
    c.on_viewer_background_change(background)
    c.on_viewer_style_change("base", cmap="red", alpha=0.25, window=(0, 320))
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="blue", window=(0, 100), alpha=0.5)
    values = c._underlay["data"][:, :, c._ul_cursor[2]].T
    expected = _over(_color(values, "blue", (0, 100)), 0.5, level)
    np.testing.assert_array_equal(c._view.views["xy"], expected)
    overlay = c._view.kw["layers"]["xy"][0]
    c.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    # Unchecking returns to the scan grid. Zero opacity keeps both images on the render grid.
    scan = _ras_frame0()[:, :, c.state.viewer.z_index].T
    np.testing.assert_array_equal(c._view.views["xy"], _over(_color(scan, "red", (0, 320)), 0.25, level))
    assert not c._view.kw["layers"]
    c.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
    c.on_viewer_style_change(UNDERLAY_ROW_ID, alpha=0.0)
    assert np.all(c._view.views["xy"] == level)
    for before, after in zip(overlay, c._view.kw["layers"]["xy"][0]):
        np.testing.assert_array_equal(after, before)


@pytest.mark.parametrize("smooth_scan", [True, False])
def test_interpolation_only_resamples_the_selected_image(uenv, smooth_scan):
    c = uenv
    if smooth_scan:
        _show(c)
    else:
        _show(c, COARSE, COARSE_AFF)
    z = c.state.viewer.z_index

    def planes():
        tile = c.viewer_mosaic_tiles("z", [z])[0]
        return [(c._view.views["xy"], c._view.kw["layers"]["xy"][0][0]),
                (tile["base"], tile["layers"][0][0])]

    before = planes()
    c.on_viewer_style_change("base" if smooth_scan else UNDERLAY_ROW_ID, interpolation="linear")
    for old, new in zip(before, planes()):
        changed = 1 if smooth_scan else 0
        assert not np.array_equal(old[changed], new[changed])
        np.testing.assert_array_equal(old[1 - changed], new[1 - changed])


def test_underlay_keeps_its_colors_outside_the_scan_and_while_loading(uenv, monkeypatch):
    c = uenv
    _show(c, HI, FAR_AFF)
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="green", window=(10, 85), alpha=0.5)
    values = HI[:, :, c._ul_cursor[2]].T
    expected = _over(_color(values, "green", (10, 85)), 0.5, 0)
    np.testing.assert_array_equal(c._view.views["xy"], expected)
    assert not c._view.kw["layers"]["xy"][0][1].any()

    monkeypatch.setattr(c, "_viewer_volume", None)
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="blue")
    assert not c._view.kw.get("layers")
    np.testing.assert_array_equal(c._view.views["xy"], _over(_color(values, "blue", (10, 85)), 0.5, 0))


def test_saved_crosshair_uses_scan_interpolation_and_color(uenv):
    c = uenv
    _show(c, COARSE, COARSE_AFF)
    # The saved point (2.5, 2.5, 0.5) lies between scan voxels. The render pixel is at (3, 3, 1).
    c._ul_cursor_key = (1, 1, 0)
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="blue", interpolation="nearest")
    c.on_viewer_style_change("base", cmap="red", window=(0, 255), interpolation="linear")
    assert c._ul_cursor == (3, 3, 1)
    scan = _ras_frame0()
    expected = int(scan[2:4, 2:4, :2].mean())
    for plane, rc in c._view.kw["crosshair"].items():
        rgb, alpha = c._view.kw["layers"][plane][0]
        np.testing.assert_array_equal(rgb[rc], [expected, 0, 0])
        assert alpha[rc] == pytest.approx(0.6)
    # Tiles still sample pixel centers, including at the crosshair.
    tile = c.viewer_mosaic_tiles("z", [1])[0]
    np.testing.assert_array_equal(tile["layers"][0][0][3, 3], [scan[3, 3, 1], 0, 0])


def test_linear_mosaic_stays_within_one_underlay_slice(uenv):
    data = np.zeros_like(COARSE)
    data[:, :, 1] = 100
    _show(uenv, data, COARSE_AFF)
    uenv.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="blue", interpolation="linear", window=(0, 100))
    low, high = uenv.viewer_mosaic_tiles("z", [1, 2])
    assert np.all(low["base"] == 0)
    assert np.all(high["base"] == [0, 0, 255])


def test_scan_style_in_3d_is_independent_of_the_underlay(uenv, monkeypatch):
    from brkraw_viewer.core import brainmask

    c = uenv
    _show(c)
    c.on_viewer_layer_3d("base", mode="MIP")
    key = c.viewer_3d_key()
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="blue", window=(10, 40), alpha=0.1)
    assert c.viewer_3d_key() == key
    c.on_viewer_style_change("base", cmap="red", window=(20, 200), alpha=0.75)
    assert c.viewer_3d_key() != key
    monkeypatch.setattr(brainmask, "brain_mask", lambda vol: vol > 50)
    c.on_viewer_3d_mask(True)
    layer = c.viewer_3d_scene().layers[0]
    assert (layer.vmin, layer.vmax, layer.opacity) == (20, 200, 0.75)
    assert np.all(layer.lut[:, 1:] == 0)
    key = c.viewer_3d_key()
    c.on_viewer_style_change("base", interpolation="linear")
    assert c.viewer_3d_key() != key
    scene = c.viewer_3d_scene()
    assert not np.array_equal(scene.layers[0].volume, layer.volume)
    np.testing.assert_array_equal(scene.mask, scene.layers[0].volume > 50)


def test_chosen_gray_belongs_to_one_row_and_looks_round_trip(uenv):
    c = uenv
    c._view.capture_window_look = lambda: {}
    _show(c)
    c.on_viewer_cmap_chosen("base")
    c.on_viewer_background_change("white")
    assert c.state.viewer.style.cmap == "gray" and c._ul_style.cmap == "gray_r"
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="red", window=(5, 70), alpha=0.5)
    look = c.capture_look()
    c.on_viewer_style_change(UNDERLAY_ROW_ID, cmap="blue", alpha=0.1)
    c.apply_look({"display": look["display"]})
    assert c.state.viewer.style.cmap == "gray" and c.state.viewer.style.alpha == 0.6
    assert (c._ul_style.cmap, c._ul_style.window, c._ul_style.alpha) == ("red", (5, 70), 0.5)
