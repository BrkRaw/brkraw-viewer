"""Layer box (spec F): colormaps, color tables, histogram, pop-up placement and the controller style path.

Pure parts (core/colormaps, core/lutfiles, core/histogram, popup_position) need no display; the controller
parts reuse the faked-worker fixture of tests/test_underlay.py (a 10 x 8 x 4 phantom).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_underlay import HI, HI_AFF, _show, uenv, env  # noqa: E402,F401  (fixtures: controller + underlay)
from test_display_style import _ix, _ras_frame0, _ref_planes  # noqa: E402
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID  # noqa: E402
from brkraw_viewer.app.controller.viewer import _lut  # noqa: E402
from brkraw_viewer.core import colormaps as cm  # noqa: E402
from brkraw_viewer.core.composite import window_to_index  # noqa: E402
from brkraw_viewer.core.histogram import log_histogram  # noqa: E402
from brkraw_viewer.core.layers import LayerError  # noqa: E402
from brkraw_viewer.core.lutfiles import dseg_beside, read_lut_file  # noqa: E402
from brkraw_viewer.core.window import data_range  # noqa: E402
from brkraw_viewer.ui.components.popup import popup_position  # noqa: E402

NEW_CMAPS = ("viridis", "magma", "inferno", "cividis", "gray_r", "coolwarm", "RdBu", "twilight")


# ----- colormaps (own LUT code) -----

@pytest.mark.parametrize("name", cm.CMAPS)
def test_every_colormap_is_a_256_by_3_uint8_table(name):
    t = cm.lut(name)
    assert t.shape == (256, 3) and t.dtype == np.uint8
    assert np.array_equal(t, _lut(name))  # the controller's name is the same table


def test_new_colormaps_are_offered_and_have_known_ends():
    assert set(NEW_CMAPS) <= set(cm.ALL_CMAPS) and cm.ALL_CMAPS[-1] == "labels"
    assert tuple(cm.lut("viridis")[0]) == (68, 1, 84) and tuple(cm.lut("viridis")[255]) == (253, 231, 37)
    assert tuple(cm.lut("gray_r")[0]) == (255, 255, 255) and tuple(cm.lut("gray_r")[255]) == (0, 0, 0)
    assert tuple(cm.lut("RdBu")[0]) == (103, 0, 31) and tuple(cm.lut("RdBu")[255]) == (5, 48, 97)
    assert tuple(cm.lut("twilight")[0]) == tuple(cm.lut("twilight")[255])  # cyclic
    mid = cm.lut("coolwarm")[128].astype(int)
    assert abs(int(mid[0]) - int(mid[2])) < 20 and mid.min() > 200  # light gray in the middle
    for name in ("viridis", "magma", "inferno", "cividis"):  # sequential: brighter at the top
        t = cm.lut(name).astype(int).sum(axis=1)
        assert t[255] > t[0]
    assert np.array_equal(cm.lut("not-a-map"), cm.lut("gray"))  # unknown names give gray


def test_old_colormaps_unchanged():
    assert np.all(np.abs(cm.lut("jet")[127].astype(int) - (122, 255, 125)) <= 1)
    assert tuple(cm.lut("hot")[255]) == (255, 255, 255) and tuple(cm.lut("red")[255]) == (255, 0, 0)


def test_labels_rgba_has_distinct_colors_and_zero_is_transparent():
    plane = np.array([[0, 1, 2], [3, np.nan, -4]], dtype=float)
    rgb, a = cm.labels_rgba(plane, alpha=0.5)
    assert rgb.shape == (2, 3, 3) and a.shape == (2, 3)
    assert a[0, 0] == 0 and a[1, 1] == 0 and a[1, 2] == 0  # 0, NaN and negative
    assert np.allclose(a[[0, 0, 1], [1, 2, 0]], 0.5)
    assert len({tuple(rgb[0, 1]), tuple(rgb[0, 2]), tuple(rgb[1, 0])}) == 3
    _, hidden = cm.labels_rgba(plane, alpha=1.0, visible=False)
    assert not hidden.any()


# ----- color table files -----

def test_itksnap_table(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text('# ITK-SnAP\n    0     0    0    0        0  0  0    "Clear Label"\n'
                 '    1   255    0    0        1  1  1    "Left"\n    2     0  255    0        1  1  1    "Right"\n')
    t = read_lut_file(f)
    assert t[1]["rgb"] == (255, 0, 0) and t[1]["name"] == "Left" and t[2]["rgb"] == (0, 255, 0) and 0 not in t


def test_freesurfer_colorlut(tmp_path):
    f = tmp_path / "FreeSurferColorLUT.txt"
    f.write_text("# comment\n0   Unknown                  0   0   0   0\n"
                 "2   Left-Cerebral-White-Matter  245 245 245 0\n3   Left-Cerebral-Cortex  205 62 78 255\n")
    t = read_lut_file(f)
    assert sorted(t) == [2, 3] and t[3]["rgb"] == (205, 62, 78) and t[3]["name"] == "Left-Cerebral-Cortex"
    assert t[2]["visible"] is False and t[3]["visible"] is True


def test_slicer_ctbl(tmp_path):
    f = tmp_path / "x.ctbl"
    f.write_text("# Color table file\n0 background 0 0 0 0\n1 liver 255 192 203 255\n2 spleen 10 20 30 255\n")
    t = read_lut_file(f)
    assert t[1] == {"name": "liver", "rgb": (255, 192, 203), "visible": True} and t[2]["rgb"] == (10, 20, 30)


def test_bids_dseg_tsv_with_and_without_color(tmp_path):
    f = tmp_path / "atlas_dseg.tsv"
    f.write_text("index\tname\tcolor\n0\tbackground\t#000000\n1\tcortex\t#FF8000\n2\tstriatum\t\n")
    t = read_lut_file(f)
    assert t[1]["rgb"] == (255, 128, 0) and t[1]["name"] == "cortex"
    from brkraw_viewer.core import labeltable
    assert t[2]["rgb"] == labeltable.palette_color(2) and 0 not in t
    (tmp_path / "atlas_dseg.nii.gz").write_bytes(b"")
    assert dseg_beside(tmp_path / "atlas_dseg.nii.gz") == f
    assert dseg_beside(tmp_path / "other.nii.gz") is None


def test_unreadable_table_names_the_file(tmp_path):
    f = tmp_path / "bad.txt"
    f.write_text("nothing here\n")
    with pytest.raises(ValueError, match="bad.txt"):
        read_lut_file(f)
    with pytest.raises(ValueError):
        read_lut_file(tmp_path / "missing.tsv")


# ----- histogram -----

def test_log_histogram_counts_and_range():
    data = np.concatenate([np.zeros(1000), np.ones(10) * 5.0, [np.nan, np.inf]])
    counts, (lo, hi) = log_histogram(data, bins=5)
    assert (lo, hi) == (0.0, 5.0) and counts.shape == (5,)
    assert counts[0] == pytest.approx(np.log10(1001)) and counts[-1] == pytest.approx(np.log10(11))
    assert counts[1:4].tolist() == [0.0, 0.0, 0.0]
    c2, r2 = log_histogram(np.full(10, 3.0))  # constant data still has a range
    assert r2 == (3.0, 4.0)
    c3, r3 = log_histogram(np.full(4, np.nan))
    assert r3 == (0.0, 1.0) and not c3.any()


def test_log_histogram_subsamples_large_volumes():
    big = (np.arange(1_000_000, dtype=np.float32) % 101).reshape(100, 100, 100)
    counts, (lo, hi) = log_histogram(big, max_samples=5000)  # every 200th voxel: 5000 samples, all residues
    total = float(np.sum(10 ** counts - 1))
    assert 4999.5 <= total <= 5000.5 and (lo, hi) == (0.0, 100.0)


# ----- one pop-up placement helper -----

def test_popup_is_right_aligned_below_above_and_clamped():
    screen = (0, 0, 1000, 800)
    main = (100, 100, 800, 600)
    anchor = (700, 300, 80, 24)
    assert popup_position((200, 100), anchor, main, screen) == (580, 326)  # right edges equal, just below
    assert popup_position((200, 100), (700, 740, 80, 24), main, screen) == (580, 638)  # no room below: above
    assert popup_position((300, 100), (10, 300, 40, 24), main, screen)[0] == 0  # clamped at the left
    assert popup_position((200, 100), (900, 300, 80, 24), main, screen)[0] == 780  # right edge 980, still inside
    assert popup_position((200, 100), None, main, screen) == (400, 350)  # centered over the main window
    ox = popup_position((200, 100), (1750, 300, 40, 24), main, (1000, 0, 1000, 800))
    assert 1000 <= ox[0] <= 1800  # the other monitor's box


# ----- controller: the one style path -----

def _plane_alpha(ctl, plane="xy", pos=-1):
    return ctl._view.kw["layers"][plane][pos]


def test_base_cmap_alpha_and_interpolation_are_rendered(uenv):
    ras = _ras_frame0()
    ref = _ref_planes(ras, _ix(uenv))
    seen = []
    uenv._view.set_viewer_smooth = lambda v: seen.append(v)
    uenv.set_display_style("base", window=(0.0, 100.0), cmap="hot")
    lut = cm.lut("hot")
    for plane in ("xy", "xz", "zy"):
        got = uenv._view.views[plane]
        assert got.dtype == np.uint8 and got.shape == ref[plane].shape + (3,)
        assert np.array_equal(got, lut[window_to_index(ref[plane], 0.0, 100.0)])
    uenv.set_display_style("base", alpha=0.5)
    for plane in ("xy", "xz", "zy"):
        full = lut[window_to_index(ref[plane], 0.0, 100.0)].astype(np.float32)
        assert np.array_equal(uenv._view.views[plane], np.floor(full * np.float32(0.5) + 0.5).astype(np.uint8))
    assert seen[-1] is False
    uenv.set_display_style("base", interpolation="linear")
    assert uenv.state.viewer.style.interpolation == "linear" and seen[-1] is True
    uenv.set_display_style("base", cmap="gray", alpha=1.0, interpolation="nearest")  # back to the raw values
    for plane in ("xy", "xz", "zy"):
        assert np.array_equal(uenv._view.views[plane], ref[plane])
    assert seen[-1] is False


def test_a_bad_base_field_changes_nothing(uenv):
    before = (uenv.state.viewer.style.cmap, uenv.state.viewer.style.alpha)
    with pytest.raises(ValueError):
        uenv.set_display_style("base", cmap="hot", alpha=3.0)
    assert (uenv.state.viewer.style.cmap, uenv.state.viewer.style.alpha) == before


def _image_layer(ctl, name="map"):
    grid = ctl._display_grid()
    data = (np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape) % 50) + 1.0
    return ctl._add_array_layer(data, grid.affine, name=name), data


def test_new_colormaps_render_on_an_image_layer(uenv):
    lid, data = _image_layer(uenv)
    ref = _ref_planes(data, _ix(uenv))
    for name in ("viridis", "RdBu", "twilight"):
        uenv.set_display_style(lid, cmap=name, window=(1.0, 50.0), alpha=1.0, interpolation="nearest")
        rgb, a = _plane_alpha(uenv)
        assert np.array_equal(rgb, cm.lut(name)[window_to_index(ref["xy"], 1.0, 50.0)].astype(np.float32))
        assert np.allclose(a, 1.0)


def test_labels_colormap_on_an_integer_image_layer(uenv):
    grid = uenv._display_grid()
    data = np.zeros(grid.shape, dtype=np.int16)
    data[3:7, 2:6, :] = 3
    lid = uenv._add_array_layer(data, grid.affine, name="ints")
    uenv.set_display_style(lid, cmap="labels", alpha=0.8, interpolation="nearest")
    ref = _ref_planes(data, _ix(uenv))
    rgb, a = _plane_alpha(uenv)
    exp_rgb, exp_a = cm.labels_rgba(ref["xy"], alpha=0.8)
    assert np.array_equal(rgb, exp_rgb) and np.allclose(a, exp_a)
    assert float(a.max()) == pytest.approx(0.8) and float(a.min()) == 0.0  # 0 is transparent
    assert uenv.viewer_style_info(lid)["discrete"] is True


def test_style_info_histogram_and_presets_for_base_layer_and_underlay_row(uenv):
    lid, data = _image_layer(uenv)
    info = uenv.viewer_style_info(lid)
    assert info["cmap"] == "gray" and info["window"] is None and info["source"] is None
    assert info["cmaps"] == cm.ALL_CMAPS and "Full range" in info["presets"]
    assert info["used"] is not None and info["range"][0] <= info["used"][0] < info["used"][1] <= info["range"][1]
    hist = uenv.viewer_style_histogram(lid)
    assert hist["counts"].shape == (64,) and (hist["lo"], hist["hi"]) == (1.0, 50.0)
    assert uenv.viewer_style_histogram(lid) is hist  # cached
    uenv.on_viewer_style_preset(lid, "Full range")
    assert uenv._layers.get(lid).window == pytest.approx(data_range(data))
    uenv.on_viewer_style_preset(lid, "Auto (1-99 %)")
    assert uenv._layers.get(lid).window is None
    with pytest.raises(ValueError):
        uenv.on_viewer_style_preset(lid, "nope")
    base_id = uenv._layers.ids()[0]
    binfo = uenv.viewer_style_info(base_id)
    assert binfo["target"] == "base" and binfo["used"] == uenv.current_window()
    assert uenv.viewer_style_histogram(base_id)["counts"].shape == (64,)
    uenv.on_viewer_style_preset(base_id, "Full range")
    assert uenv.state.viewer.style.window == pytest.approx(data_range(uenv._window_frame))
    uenv.on_viewer_style_change(base_id, cmap="magma", alpha=0.7, interpolation="linear")
    assert (uenv.state.viewer.style.cmap, uenv.state.viewer.style.alpha) == ("magma", 0.7)
    rows = {r["id"]: r for r in uenv.viewer_layer_rows()}
    assert rows[base_id]["can_style"] and rows[base_id]["can_opacity"] and rows[base_id]["cmap"] == "magma"
    assert rows[base_id]["alpha"] == pytest.approx(0.7)
    with pytest.raises(ValueError):  # a bad row
        uenv.viewer_style_info("no-such-row")
    with pytest.raises(ValueError):  # no underlay shown yet
        uenv.viewer_style_info(UNDERLAY_ROW_ID)


def test_style_change_is_all_or_nothing(uenv):
    lid, _ = _image_layer(uenv)
    uenv.on_viewer_style_change(lid, cmap="hot", window=(2.0, 9.0))
    with pytest.raises(LayerError):
        uenv.on_viewer_style_change(lid, cmap="jet", alpha=5.0)
    layer = uenv._layers.get(lid)
    assert (layer.cmap, layer.window, layer.alpha) == ("hot", (2.0, 9.0), 1.0)


def test_underlay_row_takes_the_style_controls(uenv):
    _show(uenv)
    rows = {r["id"]: r for r in uenv.viewer_layer_rows()}
    assert rows[UNDERLAY_ROW_ID]["can_style"] and rows[UNDERLAY_ROW_ID]["can_opacity"]
    info = uenv.viewer_style_info(UNDERLAY_ROW_ID)
    assert info["target"] == "underlay" and info["used"] is not None
    hist = uenv.viewer_style_histogram(UNDERLAY_ROW_ID)
    assert (hist["lo"], hist["hi"]) == (float(HI.min()), float(HI.max()))

    def style(row_id):
        info = uenv.viewer_style_info(row_id)
        return {key: info[key] for key in ("window", "cmap", "alpha", "interpolation")}

    base_id = uenv._layers.ids()[0]
    before = style(base_id)
    underlay = dict(window=(5.0, 50.0), cmap="viridis", alpha=0.4, interpolation="linear")
    uenv.on_viewer_style_change(UNDERLAY_ROW_ID, **underlay)
    assert style(UNDERLAY_ROW_ID) == underlay
    assert style(base_id) == before

    scan = dict(window=(0.0, 200.0), cmap="inferno", alpha=0.8, interpolation="nearest")
    uenv.on_viewer_style_change(base_id, **scan)
    assert style(base_id) == scan
    assert style(UNDERLAY_ROW_ID) == underlay


# ----- label layers follow their table; color table import -----

def _label_layer(ctl):
    grid = ctl._display_grid()
    data = np.zeros(grid.shape, dtype=np.uint8)
    data[1:4, 1:4, :] = 2
    return ctl._add_array_layer(data, grid.affine, name="atlas", kind="label"), data


def test_label_layer_shows_its_source_and_imports_a_table(uenv, tmp_path):
    lid, data = _label_layer(uenv)
    info = uenv.viewer_style_info(lid)
    assert info["source"] == "Label table" and info["interpolation"] == "nearest"
    assert info["discrete"] is True and uenv.viewer_style_histogram(lid) is None
    with pytest.raises(LayerError):  # a label layer is sampled nearest only
        uenv.set_display_style(lid, interpolation="linear")
    f = tmp_path / "lut.txt"
    f.write_text("# FreeSurfer\n1 Left-Cortex 10 20 30 255\n2 Right-Cortex 200 100 50 255\n")
    assert uenv.on_viewer_layer_lut_import(lid, f) == 2
    assert uenv.viewer_style_info(lid)["source"] == "Custom (lut.txt)"
    table = uenv.label_table(lid)
    assert table[2]["name"] == "Right-Cortex" and tuple(table[2]["rgb"]) == (200, 100, 50)
    rgb, a = _plane_alpha(uenv)
    inside = np.argwhere(a > 0)
    assert len(inside) and tuple(rgb[tuple(inside[0])].astype(int)) == (200, 100, 50)
    uenv.state.viewer.x_index, uenv.state.viewer.y_index, uenv.state.viewer.z_index = 2, 2, 1
    assert uenv._layer_values()[lid] == "2 Right-Cortex"  # the region name beside the value
    assert uenv.label_name_at_crosshair(lid) == "Right-Cortex"
    base_id = uenv._layers.ids()[0]
    with pytest.raises(ValueError):  # not a label layer
        uenv.on_viewer_layer_lut_import(base_id, f)
    bad = tmp_path / "bad.txt"
    bad.write_text("garbage\n")
    with pytest.raises(ValueError):
        uenv.on_viewer_layer_lut_import(lid, bad)
    assert uenv.viewer_style_info(lid)["source"] == "Custom (lut.txt)"  # a refused file changes nothing


# ----- set_overlay is all-or-nothing again (from WI-0270) -----

def test_set_overlay_validates_every_field_before_applying_any(uenv):
    lid, _ = _image_layer(uenv)
    api = uenv.layers_api
    api.set_overlay(lid, name="first", alpha=0.5, cmap="hot")
    layer = uenv._layers.get(lid)
    assert (layer.name, layer.alpha, layer.cmap) == ("first", 0.5, "hot")
    for bad in (
        {"alpha": 0.2, "name": 7},  # a good style field, then a bad non-style field
        {"name": "second", "alpha": 3.0},  # a good non-style field, then a bad style field
        {"cmap": "jet", "window": (5, 1)},
        {"cmap": "jet", "visible": True, "frame_policy": "nope"},
    ):
        with pytest.raises(LayerError):
            api.set_overlay(lid, **bad)
        layer = uenv._layers.get(lid)
        assert (layer.name, layer.alpha, layer.cmap, layer.window, layer.visible) == ("first", 0.5, "hot", None, True), bad
    api.set_overlay(lid, alpha=0.9, name="third")
    assert (uenv._layers.get(lid).alpha, uenv._layers.get(lid).name) == (0.9, "third")
    with pytest.raises(ValueError):
        api.set_overlay(uenv._layers.ids()[0], alpha=0.5)  # the base id is still refused
