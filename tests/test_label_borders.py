"""Label layers drawn as region borders: the core, the controller, the exported frames and the saved look.

Small hand-made slices with known answers; no Tk window.
"""
from __future__ import annotations

import time

import numpy as np
import pytest

from brkraw_viewer.app.services import look_store
from brkraw_viewer.core import movie as mv
from brkraw_viewer.core.background import text_color
from brkraw_viewer.core.composite import (
    LayerPlane, border_plane, draw_borders, has_borders, label_borders, label_rgba, screen_borders,
)
from brkraw_viewer.core.layers import Layer, LayerError, LayerStack
from test_core_layers_in_viewer import ctrl, load, raw_volume  # noqa: F401  (fixture)
from test_roi_timecourse import env  # noqa: F401  (fixture under uenv)
from test_underlay import _show, uenv  # noqa: F401  (fixture)

COLORS = {1: (255, 0, 0), 2: (0, 255, 0)}


def _square():
    lab = np.zeros((7, 7), np.uint8)
    lab[1:6, 1:6] = 1
    return lab


def test_border_of_one_region_lies_inside_it_and_the_image_edge_is_no_border():
    expect = _square().astype(bool)
    expect[2:5, 2:5] = False
    np.testing.assert_array_equal(label_borders(_square()), expect)
    assert not label_borders(np.ones((4, 5), np.uint8)).any()  # the edge of the image draws nothing


def test_touching_regions_share_one_line():
    lab = np.ones((4, 8), np.int32)
    lab[:, 4:] = 2
    mask = label_borders(lab)
    assert mask[:, 3].all() and mask.sum() == 4  # one column, inside region 1
    assert label_borders(lab.T).sum() == 4


def test_hidden_labels_count_as_background():
    lab = np.ones((3, 8), np.int32)
    lab[:, 4:] = 2
    plane = border_plane(lab, colors=COLORS, hidden_labels={2})
    np.testing.assert_array_equal(plane.codes != 0, lab == 1)
    got = screen_borders(plane.codes, lab.shape)
    assert got[:, 3].all() and got.sum() == got[:, 3].sum()  # region 1 ends where the hidden one begins


@pytest.mark.parametrize("factor", [4, 10])
def test_lines_are_one_pixel_wide_when_voxels_are_large(factor):
    lab = np.zeros((5, 5), np.int32)
    lab[1:4, 1:4] = 3
    out = screen_borders(lab, (5 * factor, 5 * factor))
    row = out[5 * factor // 2]
    np.testing.assert_array_equal(np.flatnonzero(row), [factor, 4 * factor - 1])  # along the voxel edges
    assert set(np.unique(out)) == {0, 3}


@pytest.mark.parametrize("size", [(10, 10), (13, 7), (40, 9)])
def test_no_line_is_lost_when_voxels_are_smaller_than_a_pixel(size):
    lab = np.zeros((40, 40), np.int32)
    lab[17, 23] = 5  # one voxel
    out = screen_borders(lab, size)
    assert out.shape == size and np.count_nonzero(out) >= 1 and out.max() == 5


def test_draw_borders_one_color_own_color_and_wrong_shape():
    lab = _square()
    own = LayerPlane(None, None, border_plane(lab, colors=COLORS))
    one = LayerPlane(None, None, border_plane(lab, colors=COLORS, color="#0a0b0c"))
    for layer, color in ((own, (255, 0, 0)), (one, (10, 11, 12))):
        picture = draw_borders(np.zeros((14, 14, 3), np.uint8), [layer], lab.shape)
        assert tuple(picture[2, 2]) == color and tuple(picture[7, 7]) == (0, 0, 0)
    assert not draw_borders(np.zeros((14, 14, 3), np.uint8), [own], (3, 3)).any()


def test_the_crosshair_of_a_frame_is_drawn_above_the_borders():
    lab = _square()
    layer = LayerPlane(np.zeros(lab.shape + (3,), np.float32), np.zeros(lab.shape, np.float32),
                       border_plane(lab, colors=COLORS, color="#00ff00"))
    frame = mv.plane_rgb(np.zeros(lab.shape, np.uint8), None, [layer], crosshair=(3, 3), color="#0000ff", scale=4)
    assert (frame == (0, 255, 0)).all(axis=2).any()
    assert (frame[12:16] == (0, 0, 255)).all() and (frame[:, 12:16] == (0, 0, 255)).all()


@pytest.mark.parametrize("keys", [[0, 1, 2, 7], [-3, 4, 300], [5, 614_454_277]])
def test_label_rgba_lookup_gives_the_colors_of_the_loop(keys):
    lab = np.random.default_rng(1).choice(np.array(keys + [9], np.int64), size=(20, 30))
    colors = {k: (i + 1, i + 2, i + 3) for i, k in enumerate(keys)}
    hidden = {keys[-1]}
    rgb, a = label_rgba(lab, colors=colors, alpha=0.5, hidden_labels=hidden)
    expect = np.zeros(lab.shape + (3,), np.float32)
    for k, c in colors.items():
        if k != 0:
            expect[lab == k] = c
    np.testing.assert_array_equal(rgb, expect)
    mask = np.isin(lab, keys) & (lab != 0) & ~np.isin(lab, list(hidden))
    np.testing.assert_array_equal(a, np.where(mask, 0.5, 0.0).astype(np.float32))


@pytest.mark.speed
def test_borders_of_a_large_plane_with_many_labels_are_fast():
    ids = np.arange(1, 1201).reshape(30, 40)
    lab = np.kron(ids, np.ones((18, 13), np.int64))[:512, :512]
    colors = {int(k): (1, 2, 3) for k in range(1, 1201)}
    best = float("inf")
    for _ in range(7):
        began = time.perf_counter()
        screen_borders(border_plane(lab, colors=colors).codes, lab.shape)
        best = min(best, time.perf_counter() - began)
    assert best < 0.030


def test_layer_style_fields_are_checked():
    layer = Layer(id="l", name="l", kind="label", source="array", space="s", shape=(2, 2, 2), affine=np.eye(4),
                  dtype="uint8", border_color=(255, 0, 16))
    assert layer.fill and not layer.borders and layer.border_color == "#ff0010"
    stack = LayerStack()
    stack.add(layer)
    for bad in ({"fill": 0}, {"borders": "on"}, {"border_color": "red"}, {"border_color": (1, 2, 300)}):
        with pytest.raises(LayerError):
            stack.update("l", **bad)
    with pytest.raises(LayerError):
        Layer(id="i", name="i", kind="image", source="array", space="s", shape=(2, 2, 2), affine=np.eye(4),
              dtype="uint8", borders=True)


def _label_volume(shape):
    lab = np.zeros(shape, np.uint8)
    lab[1:-1, 1:-1, 1:-1] = 1
    return lab


def _with_label(c, **fields):
    load(c, raw_volume())
    grid = c._display_grid()
    return c._add_array_layer(_label_volume(grid.shape), grid.affine, name="atlas", kind="label", **fields)


def _planes(c):
    return c._view.calls[-1][1]["layers"]


def test_fill_and_borders_switches_in_the_three_views(ctrl):  # noqa: F811
    lid = _with_label(ctrl, alpha=0.5)
    fill = {p: _planes(ctrl)[p][0] for p in ("xy", "xz", "zy")}
    assert all(getattr(v, "border", None) is None for v in fill.values())  # the default is as before
    ctrl._layers.update(lid, borders=True)  # the fill stays as it was
    ctrl._render_viewer_views()
    for p, plane in _planes(ctrl).items():
        rgb, a = plane[0]
        np.testing.assert_array_equal(a, fill[p][1])
        assert plane[0].border.codes.shape == a.shape and plane[0].border.codes.any()
    ctrl._layers.update(lid, fill=False, alpha=0.0)  # borders are opaque: opacity 0 keeps them
    ctrl._render_viewer_views()
    for plane in _planes(ctrl).values():
        assert not plane[0][1].any() and plane[0].border.codes.any()
    ctrl._layers.update(lid, alpha=0.5)  # fill off: no fill at any opacity
    ctrl._render_viewer_views()
    assert not _planes(ctrl)["xy"][0][1].any()
    ctrl._layers.update(lid, borders=False)  # neither: the layer draws nothing
    ctrl._render_viewer_views()
    assert all(v == [] for v in _planes(ctrl).values())
    ctrl._layers.update(lid, borders=True, transparency={"values": [1]})
    ctrl._render_viewer_views()
    assert not _planes(ctrl)["xy"][0].border.codes.any()
    ctrl._layers.update(lid, visible=False)
    ctrl._render_viewer_views()
    assert all(v == [] for v in _planes(ctrl).values())


def test_movie_and_mosaic_frames_keep_thin_lines(ctrl, tmp_path):  # noqa: F811
    ctrl.state.viewer.show_crosshair = False
    _with_label(ctrl, fill=False, borders=True, border_color="#00ff00")
    frame = ctrl.viewer_movie_plane("xy")
    assert isinstance(frame, mv.ScaledFrame)
    w, h = frame.size
    large = frame.at_scale(6)
    assert large.shape == (h * 6, w * 6, 3)
    green = (large == (0, 255, 0)).all(axis=2)
    assert green.any() and green[green.shape[0] // 2].sum() == 2  # two edges, one pixel each
    tiles = ctrl.viewer_mosaic_tiles("z", [1, 2])
    mosaic = mv.mosaic_frame([ctrl.viewer_movie_tile(t) for t in tiles], 2)
    assert mosaic.size == (2 * w, h) and mosaic.at_scale(3).shape == (3 * h, 6 * w, 3)
    assert mv.write_movie([frame, frame], tmp_path / "a.png", scale=3) == 2
    from PIL import Image

    saved = np.asarray(Image.open(tmp_path / "a.png").convert("RGB"))
    np.testing.assert_array_equal(saved, frame.at_scale(3))


def test_presets_keep_the_display_of_label_layers_and_reset_restores_fill(ctrl, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "conf"))
    lid = _with_label(ctrl, borders=True, border_color="#112233")
    ctrl._view = None  # no window: only the settings count here
    saved = ctrl.capture_look()["display"]["label"]
    assert saved["fill"] is True and saved["borders"] is True and saved["border_color"] == "#112233"
    assert look_store.sanitize({"display": {"label": saved}})["display"]["label"] == saved
    ctrl._layers.update(lid, fill=False, borders=False, border_color=None)
    ctrl.apply_look({"display": {"label": saved}})
    assert ctrl._layers.get(lid).fill and ctrl._layers.get(lid).borders and ctrl._layers.get(lid).border_color == "#112233"
    ctrl.reset_viewer_look()
    got = ctrl._layers.get(lid)
    assert got.fill and not got.borders and got.border_color is None


def test_viewer_api_sets_the_switches(ctrl):  # noqa: F811
    from brkraw_viewer.core.layer_handle import LayerHandle

    load(ctrl, raw_volume())
    handle = LayerHandle(ctrl._layers, ctrl._layer_data)
    base = ctrl._layers.base
    lid = handle.add_overlay(np.zeros(base.shape[:3], np.uint8), base.affine, name="a", kind="label",
                             borders=True)
    handle.set_overlay(lid, fill=False, border_color="#ABCDEF")
    assert ctrl._layers.get(lid).borders and not ctrl._layers.get(lid).fill
    assert ctrl._layers.get(lid).border_color == "#abcdef"


def test_defaults_leave_the_picture_as_it_was(ctrl):  # noqa: F811
    ctrl.state.viewer.show_crosshair = False
    lid = _with_label(ctrl, alpha=0.5)
    assert all(not has_borders(v) for v in _planes(ctrl).values())
    before = ctrl.viewer_movie_plane("xy")
    assert isinstance(before, np.ndarray)  # no border lines: a plain native frame, as before
    ctrl._layers.update(lid, borders=True)
    assert isinstance(ctrl.viewer_movie_plane("xy"), mv.ScaledFrame)
    ctrl._layers.update(lid, borders=False)
    np.testing.assert_array_equal(ctrl.viewer_movie_plane("xy"), before)


def test_borders_lie_above_an_image_layer_higher_in_the_list(ctrl):  # noqa: F811
    ctrl.state.viewer.show_crosshair = False
    lid = _with_label(ctrl, borders=True, border_color="#00ff00")
    grid = ctrl._display_grid()
    over = ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="map", kind="image",
                                 cmap="red", window=(0.0, 1.0), alpha=1.0)
    assert ctrl._layers.ids().index(over) > ctrl._layers.ids().index(lid)
    picture = ctrl.viewer_movie_plane("xy").at_scale(4)
    green = (picture == (0, 255, 0)).all(axis=2)
    assert green.any()
    assert green.sum() < green.size // 4  # lines only: the map shows everywhere else
    assert (picture[~green][:, 0] > 0).all() and not picture[~green][:, 1:].any()


def test_a_changed_line_color_is_drawn(ctrl):  # noqa: F811
    lid = _with_label(ctrl, borders=True)
    own = ctrl._label_colors(ctrl._layers.get(lid), ctrl._layer_data[lid])[1]
    for color, expect in (("#00ff00", (0, 255, 0)), ("#0000ff", (0, 0, 255)), (None, own)):
        ctrl._layers.update(lid, border_color=color)
        ctrl._render_viewer_views()
        border = _planes(ctrl)["xy"][0].border
        used = border.palette[border.codes[border.codes != 0]]
        np.testing.assert_array_equal(np.unique(used, axis=0), [expect])


def test_borders_are_drawn_over_an_underlay(uenv):  # noqa: F811
    grid = uenv._display_grid()
    uenv._add_array_layer(_label_volume(grid.shape), grid.affine, name="atlas", kind="label", fill=False,
                          borders=True, border_color="#00ff00")
    uenv.state.viewer.x_index, uenv.state.viewer.y_index, uenv.state.viewer.z_index = (n // 2 for n in grid.shape)
    _show(uenv)
    for name, planes in uenv._view.kw["layers"].items():
        lines = [p for p in planes if getattr(p, "border", None) is not None]
        assert len(lines) == 1 and lines[0].border.codes.shape == uenv._view.views[name].shape
    shape = uenv._view.views["xy"].shape
    picture = draw_borders(np.zeros(shape + (3,), np.uint8), uenv._view.kw["layers"]["xy"], shape)
    assert (picture == (0, 255, 0)).all(axis=2).any()


def test_saved_mosaic_frame_shows_the_distance_text_and_the_borders(ctrl, tmp_path):  # noqa: F811
    from PIL import Image

    ctrl.state.viewer.show_crosshair = False
    # large slices: the backing of the text covers only a corner of the tile, the border lines stay in the frame
    load(ctrl, np.random.default_rng(3).integers(0, 1000, size=(64, 64, 5)).astype(np.float32))
    grid = ctrl._display_grid()
    ctrl._add_array_layer(_label_volume(grid.shape), grid.affine, name="atlas", kind="label", borders=True,
                          border_color="#00ff00")
    ctrl.viewer_api.view.set_center(*(ctrl._display_grid().affine @ [0.0, 0.0, 1.0, 1.0])[:3])
    tiles = ctrl.viewer_mosaic_tiles("z", [1, 2])
    assert all(t["label"].endswith("mm") for t in tiles)
    frame = mv.mosaic_frame([ctrl.viewer_movie_tile(t) for t in tiles], 2)
    assert mv.write_movie([frame, frame], tmp_path / "m.png", scale=6) == 2
    saved = np.asarray(Image.open(tmp_path / "m.png").convert("RGB"))
    ink = text_color("#000000")  # the default view background is black
    width = saved.shape[1] // 2
    for i, tile in enumerate(tiles):
        lines = mv.plane_rgb(tile["base"], tile["window"], tile["layers"], scale=6)
        expect = mv.draw_title(lines, tile["label"], ink, scale=6, backing="#000000")
        np.testing.assert_array_equal(saved[:, i * width:(i + 1) * width], expect)
        assert (expect == (0, 255, 0)).all(axis=2).any()  # borders
        assert not np.array_equal(expect, lines)  # the distance text
    # enlarged, the text is the native text with whole-pixel replication, as without borders
    black = np.zeros((32, 48, 3), np.uint8)
    np.testing.assert_array_equal(mv.draw_title(mv.upscale(black, 3), "+1.0 mm", ink, scale=3),
                                  mv.upscale(mv.draw_title(black, "+1.0 mm", ink), 3))
