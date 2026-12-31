"""Headless tests for the pure parts of ui/components/viewport.py (no Tk window)."""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.ui.components.viewport import OverlaySpec, ViewportCanvas

GRAY = np.stack([np.arange(256, dtype=np.uint8)] * 3, axis=1)


def _canvas(state=None, base=None):
    vp = ViewportCanvas.__new__(ViewportCanvas)  # only the attributes the helper reads
    vp._render_state = state
    vp._last_base = base
    return vp


def test_base_to_rgb_float_rgb_is_scaled_and_clipped():
    base = np.array([[[0.0, 0.5, 2.0], [-1.0, 1.0, 0.25]]])
    out = ViewportCanvas._base_to_rgb(base)
    assert out.dtype == np.uint8
    assert out.tolist() == [[[0, 127, 255], [0, 255, 63]]]


def test_base_to_rgb_integer_rgb_is_clipped_to_uint8():
    base = np.array([[[-5, 100, 300]]], dtype=np.int32)
    assert ViewportCanvas._base_to_rgb(base).tolist() == [[[0, 100, 255]]]


def test_base_to_rgb_uint8_rgb_is_returned_as_is():
    base = np.zeros((2, 2, 3), dtype=np.uint8)
    assert ViewportCanvas._base_to_rgb(base) is base


def test_base_to_rgb_gray_uses_the_window_and_three_equal_channels():
    img = np.array([[0.0, 5.0, 10.0]])
    out = ViewportCanvas._base_to_rgb(img, (0.0, 10.0))
    assert out.shape == (1, 3, 3)
    assert np.array_equal(out[..., 0], out[..., 1]) and np.array_equal(out[..., 1], out[..., 2])
    assert out[0, 0, 0] == 0 and out[0, 2, 0] == 255 and 0 < out[0, 1, 0] < 255


def test_base_to_rgb_complex_input_shows_the_magnitude():
    img = np.array([[3 + 4j, 0j]])
    out = ViewportCanvas._base_to_rgb(img, (0.0, 5.0))
    assert out[0, 0, 0] == 255 and out[0, 1, 0] == 0


def test_canvas_to_image_none_without_a_render():
    assert _canvas().canvas_to_image(1, 1) is None


def test_canvas_to_image_maps_pixels_with_the_row_axis_flipped():
    # image 4 rows x 8 cols drawn at offset (10, 20), 80 x 40 px: 10 px per column and per row
    vp = _canvas((4, 8, 10, 20, 80, 40))
    assert vp.canvas_to_image(10, 20) == (3, 0)  # top-left pixel is the last row, first column
    assert vp.canvas_to_image(89, 59) == (0, 7)  # bottom-right pixel
    assert vp.canvas_to_image(25, 35) == (2, 1)


@pytest.mark.parametrize("tw, th", [(4, 3), (9, 7), (14, 11)])
def test_canvas_to_image_matches_every_pixel_of_the_nearest_resize(tw, th):
    # Encode the source row and column in the first two color channels.
    h, w, ox, oy = 7, 9, 10, 20
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    rgb[..., 0], rgb[..., 1] = np.indices((h, w))
    vp = _canvas((h, w, ox, oy, tw, th), rgb)
    vp._last_window = vp._last_overlay = None
    vp._last_layers = []
    vp._smooth = False
    picture = vp._screen_picture(tw, th, ox, oy)
    for y in range(th):
        for x in range(tw):
            assert vp.canvas_to_image(ox + x, oy + y) == picture.getpixel((x, y))[:2]


@pytest.mark.parametrize("x, y", [(9, 30), (10, 19), (90, 30), (30, 60)])
def test_canvas_to_image_outside_the_drawn_image_is_none(x, y):
    assert _canvas((4, 8, 10, 20, 80, 40)).canvas_to_image(x, y) is None


def test_canvas_to_image_empty_image_is_none():
    assert _canvas((0, 8, 0, 0, 80, 40)).canvas_to_image(1, 1) is None


def test_get_image_shape():
    assert _canvas().get_image_shape() is None
    assert _canvas(base=np.zeros((5, 7))).get_image_shape() == (5, 7)
    assert _canvas(base=np.zeros((5, 7, 3))).get_image_shape() == (5, 7)
    assert _canvas(base=np.zeros(4)).get_image_shape() is None


def _spec(data, **kw):
    return OverlaySpec(data=data, lut=GRAY, **kw)


def test_apply_overlay_shape_mismatch_returns_the_base():
    base = np.zeros((4, 4, 3), dtype=np.uint8)
    assert ViewportCanvas._apply_overlay(None, base, _spec(np.ones((3, 3)))) is base


def test_apply_overlay_alpha_one_replaces_masked_pixels_only():
    base = np.zeros((2, 2, 3), dtype=np.uint8)
    mask = np.array([[True, False], [False, False]])
    out = ViewportCanvas._apply_overlay(None, base, _spec(np.ones((2, 2)), alpha=1.0, mask=mask))
    assert out[0, 0].tolist() == [255, 255, 255]
    assert out[0, 1].tolist() == [0, 0, 0] and out[1, 1].tolist() == [0, 0, 0]
    assert base.sum() == 0  # the base is not changed in place


def test_apply_overlay_zero_alpha_leaves_the_image():
    base = np.full((2, 2, 3), 7, dtype=np.uint8)
    out = ViewportCanvas._apply_overlay(None, base, _spec(np.ones((2, 2)), alpha=0.0))
    assert np.array_equal(out, base)


def test_apply_overlay_constant_alpha_blends():
    base = np.zeros((2, 2, 3), dtype=np.uint8)
    out = ViewportCanvas._apply_overlay(None, base, _spec(np.ones((2, 2)), alpha=0.5))
    assert np.all(out == 127)


def test_apply_overlay_wrong_lut_shape_returns_the_base():
    base = np.zeros((2, 2, 3), dtype=np.uint8)
    spec = OverlaySpec(data=np.ones((2, 2)), lut=np.zeros((10, 3), dtype=np.uint8), alpha=1.0)
    assert ViewportCanvas._apply_overlay(None, base, spec) is base


def test_apply_overlay_explicit_range_normalizes_the_data():
    base = np.zeros((1, 3, 3), dtype=np.uint8)
    out = ViewportCanvas._apply_overlay(None, base, _spec(np.array([[0.0, 5.0, 10.0]]), alpha=1.0, vmin=0.0, vmax=10.0))
    assert out[0, 0, 0] == 0 and out[0, 2, 0] == 255 and out[0, 1, 0] in (127, 128)
