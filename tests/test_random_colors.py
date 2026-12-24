"""N colors for an atlas: the colors, the saved map and the drawing; headless, fake view."""
from __future__ import annotations

import json

import numpy as np
import pytest

from brkraw_viewer.app.services import colormap_store
from brkraw_viewer.core import colormaps, randomcolors as rc, render3d as r3d

from test_core_layers_in_viewer import load, raw_volume
from test_saved_colormaps import RAMP, _controller, _folder, home  # noqa: F401  (fixture)


def _rgb(colors):
    return np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in colors])


def _map(n=8, seed=3):
    return {"kind": "labels", "n": n, "seed": seed, "colors": rc.random_colors(n, seed)}


@pytest.mark.parametrize("n", [2, 7, 24, 25, 222, 1024])
def test_colors_are_easy_to_tell_apart(n):
    colors = rc.random_colors(n, 11)
    assert len(colors) == len(set(colors)) == n
    lab = rc.oklab(_rgb(colors))
    assert lab[:, 0].min() >= rc.LIGHTNESS[0] - 1e-9 and lab[:, 0].max() <= rc.LIGHTNESS[1] + 1e-9
    assert np.hypot(lab[:, 1], lab[:, 2]).min() >= rc.MIN_CHROMA - 1e-9
    assert rc.distance(_rgb(colors)[:-1], _rgb(colors)[1:]).min() >= rc.NEIGHBOR_LIMIT
    if n <= rc.PAIR_MAX_N:
        gaps = np.linalg.norm(lab[:, None] - lab[None], axis=-1)
        assert gaps[~np.eye(n, dtype=bool)].min() >= rc.PAIR_LIMIT


def test_the_measure_of_black_white_and_gray():
    assert rc.oklab([0, 0, 0])[0] < rc.LIGHTNESS[0] and rc.oklab([255, 255, 255])[0] > rc.LIGHTNESS[1]
    assert np.hypot(*rc.oklab([128, 128, 128])[1:]) < rc.MIN_CHROMA


def test_the_same_seed_and_n_give_the_same_colors():
    assert rc.random_colors(30, 5) == rc.random_colors(30, 5)
    assert rc.random_colors(30, 5) != rc.random_colors(30, 6)
    for bad in ((1, 0), (1025, 0), (4, -1)):
        with pytest.raises(ValueError):
            rc.random_colors(*bad)


def test_the_saved_file_names_its_kind_and_loads_beside_old_maps(home):  # noqa: F811
    ctrl = _controller()
    ctrl.on_viewer_save_colormap("atlas", _map())
    doc = json.loads((_folder(home) / "atlas.json").read_text(encoding="utf-8"))
    assert (doc["kind"], doc["n"], doc["seed"], len(doc["colors"])) == ("labels", 8, 3, 8)
    # a file of 0.6.0b4 has no kind
    (_folder(home) / "old.json").write_text(json.dumps({"version": 1, **RAMP}), encoding="utf-8")
    colormaps.set_saved({})
    assert colormap_store.load_saved_maps() == ["atlas", "old"]
    assert colormaps.is_labels("atlas") and not colormaps.is_labels("old")
    assert colormaps.definition("atlas")["seed"] == 3
    assert "atlas" in ctrl.LAYER_CMAPS and "atlas" not in colormaps.image_names()
    assert ctrl.viewer_label_map_names() == ("atlas",)


def test_222_labels_with_gaps_take_one_color_each(home):  # noqa: F811
    numbers = np.sort(np.random.default_rng(0).choice(np.arange(1, 500), 222, replace=False))
    colormaps.register("atlas", _map(222, 4))
    data = np.concatenate([[0], numbers]).astype(np.int16)
    present = colormaps.present_labels(data)
    assert present.tolist() == numbers.tolist()
    rgb, a = colormaps.saved_labels_rgba("atlas", data, present)
    assert a[0] == 0.0 and (a[1:] == 1.0).all()
    np.testing.assert_array_equal(rgb[1:].astype(int), _rgb(rc.random_colors(222, 4)))


def test_an_integer_image_layer_draws_the_map_and_a_float_one_does_not_offer_it(home):  # noqa: F811
    ctrl = _controller()
    raw = raw_volume()
    load(ctrl, raw)
    ctrl.on_viewer_save_colormap("atlas", _map(8, 3))
    labels = np.where(np.arange(raw.size).reshape(raw.shape) % 2, 40, 7).astype(np.int16)
    labels[0] = 0
    lid = ctrl._add_array_layer(labels, ctrl._viewer_raw_affine, name="seg")
    assert "atlas" in ctrl.viewer_style_info(lid)["cmaps"]
    ctrl.on_viewer_style_change(lid, cmap="atlas")
    _views, kw = ctrl._view.calls[-1]
    rgb, a = kw["layers"]["xy"][0]
    two = {tuple(c) for c in _rgb(rc.random_colors(8, 3))[:2].tolist()}
    assert {tuple(int(v) for v in c) for c in rgb[a > 0]} <= two and (a == 0).any() and (a > 0).any()
    assert ctrl.viewer_colormap_info(lid) is None and ctrl.viewer_style_info(lid)["discrete"]
    ctrl.on_viewer_style_change("base", cmap="atlas")  # the shown scan itself: whole numbers too
    assert ctrl._view.calls[-1][0]["xy"].shape[-1] == 3
    other = ctrl._add_array_layer(raw.astype(np.float32) + 0.5, ctrl._viewer_raw_affine, name="img")
    assert "atlas" not in ctrl.viewer_style_info(other)["cmaps"]


def test_apply_colors_the_table_in_index_order_as_one_undo_step(home):  # noqa: F811
    ctrl = _controller()
    raw = raw_volume()
    load(ctrl, raw)
    data = np.zeros((6, 7, 6), np.int16)  # room for 222 labels
    data.flat[:222] = np.arange(222) * 2 + 3
    lid = ctrl._add_array_layer(data, ctrl._viewer_raw_affine, name="atlas", kind="label")
    index = sorted(ctrl.label_table(lid))
    ctrl.set_label_name(lid, index[0], "cortex")
    before = ctrl.label_table(lid)
    ctrl.on_viewer_layer_3d(lid, mode=[m for m in ctrl.viewer_3d_choices(lid) if m != r3d.OFF][0])
    key = ctrl.viewer_3d_key()
    assert key and key[0]
    colors = rc.random_colors(222, 9)
    assert ctrl.on_viewer_apply_label_colors(lid, colors) == 222
    after = ctrl.label_table(lid)
    np.testing.assert_array_equal([after[i]["rgb"] for i in index], _rgb(colors))
    assert after[index[0]]["name"] == "cortex"
    assert ctrl.viewer_3d_key() != key  # the 3D pane draws it again
    assert ctrl.viewer_paint_state()["can_undo"]
    assert ctrl.on_viewer_paint_undo()
    assert ctrl.label_table(lid) == before and not ctrl.viewer_paint_state()["can_undo"]
    assert lid not in ctrl._layer_dirty


def _draw_3d(ctrl, lid):
    """The one 3D layer of the scene with ``lid`` turned on."""
    ctrl.on_viewer_layer_3d(lid, mode="Surfaces")
    (drawn,) = ctrl.viewer_3d_scene().layers
    assert drawn.mode == "atlas"
    return drawn


def test_an_image_layer_with_the_map_has_the_slice_colors_in_3d(home):  # noqa: F811
    ctrl = _controller()
    load(ctrl, raw_volume())
    ctrl.on_viewer_save_colormap("atlas", _map(8, 3))
    ctrl.on_viewer_save_colormap("other", _map(8, 5))
    grid = ctrl._display_grid()
    numbers = np.array([0, 7, 40, 300], np.int16)
    data = np.zeros(grid.shape, np.int16)
    data[:] = numbers[np.arange(grid.shape[0]) % 4][:, None, None]
    lid = ctrl._add_array_layer(data, grid.affine, name="seg")
    assert ctrl.viewer_3d_choices(lid) == (r3d.OFF, "MIP", "Composite")
    keys = []
    for name in ("atlas", "other"):
        ctrl.on_viewer_style_change(lid, cmap=name)
        assert ctrl.viewer_3d_choices(lid) == (r3d.OFF, "Surfaces")
        rgb, _a = ctrl._view.calls[-1][1]["layers"]["xy"][0]
        drawn = _draw_3d(ctrl, lid)
        np.testing.assert_array_equal(np.unique(drawn.volume), numbers)
        for x in (1, 2, 3):
            np.testing.assert_array_equal(drawn.label_colors[numbers[x]], rgb[0, x].astype(np.uint8))
        keys.append(ctrl.viewer_3d_key())
    assert keys[0] != keys[1]
    assert [v for v, _n in ctrl.viewer_3d_label_choices(lid)] == [7, 40, 300]


def test_the_shown_scan_with_the_map_has_the_slice_colors_in_3d(home):  # noqa: F811
    ctrl = _controller()
    numbers = np.array([0, 7, 40, 300], np.float32)
    load(ctrl, numbers[np.arange(6 * 7 * 5).reshape(6, 7, 5) % 4])
    ctrl.on_viewer_save_colormap("atlas", _map(8, 3))
    ctrl.on_viewer_style_change("base", cmap="atlas")
    assert ctrl.viewer_3d_choices("base") == (r3d.OFF, "Surfaces")
    rgb = ctrl._view.calls[-1][0]["xy"]
    drawn = _draw_3d(ctrl, "base")
    plane = ctrl._viewer_volume[:, :, ctrl.state.viewer.z_index].T
    for value in (7, 40, 300):
        assert (plane == value).any()
        assert (rgb[plane == value].astype(int) == drawn.label_colors[value].astype(int)).all()
