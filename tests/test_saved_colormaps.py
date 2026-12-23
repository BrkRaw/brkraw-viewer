"""Saved colour maps (b4 spec F): files, loading, rendering; headless, fake view."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import colormap_store, look_store, viewer_config
from brkraw_viewer.core import colorbar, colormaps
from brkraw_viewer.core.composite import signed_rgba

from test_core_layers_in_viewer import _View, load, raw_volume

RAMP = {"stops": [[0.0, "#000000"], [1.0, "#ff0000"]], "low": "map", "steps": None}


@pytest.fixture
def home(monkeypatch, tmp_path):
    config = tmp_path / "config"
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(config))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: viewer_config.default_viewer_config())
    colormaps.set_saved({})
    yield config
    colormaps.set_saved({})


def _controller():
    ctrl = ViewerController()
    ctrl._view = _View()
    return ctrl


def _folder(home):
    return home / "viewer" / "colormaps"


def test_save_writes_one_file_and_lists_it_after_the_built_in_maps(home, tmp_path):
    ctrl = _controller()
    ctrl.on_viewer_save_colormap("my red", RAMP)
    assert [p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()] == [
        "config/viewer/colormaps/my red.json"]
    assert ctrl.LAYER_CMAPS == colormaps.ALL_CMAPS + ("my red",)
    assert colormaps.image_names() == colormaps.CMAPS + ("my red",)
    assert colormaps.lut("my red")[255].tolist() == [255, 0, 0]


def test_maps_are_loaded_at_start_and_a_copied_file_appears(home):
    _controller().on_viewer_save_colormap("one", RAMP)
    text = (_folder(home) / "one.json").read_text(encoding="utf-8")
    (_folder(home) / "copied.json").write_text(text, encoding="utf-8")
    colormaps.set_saved({})
    ctrl = _controller()
    assert ctrl.LAYER_CMAPS[-2:] == ("copied", "one")
    assert ctrl.viewer_api.layers.list_colormaps() == ctrl.LAYER_CMAPS


def test_a_broken_file_is_skipped_with_a_log_line(home, caplog):
    colormap_store.write_map("good", RAMP)
    bad = {"text": "{not json", "stops": json.dumps({"version": 1, "stops": [[0, "red"], [1, "#000000"]]}),
           "old": json.dumps(RAMP), "gray": json.dumps({"version": 1, **RAMP})}
    for name, content in bad.items():
        (_folder(home) / f"{name}.json").write_text(content, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        ctrl = _controller()
    assert ctrl.LAYER_CMAPS == colormaps.ALL_CMAPS + ("good",)
    for name in bad:
        assert f"{name}.json" in caplog.text


def test_a_pair_saves_two_maps_and_a_pair_file(home):
    ctrl = _controller()
    blue = {"stops": [[0.0, "#000000"], [1.0, "#0000ff"]], "low": "map", "steps": None}
    assert ctrl.on_viewer_save_colormap_pair("act", RAMP, blue) == ("act-pos", "act-neg")
    assert sorted(p.name for p in _folder(home).iterdir()) == ["act-neg.json", "act-pos.json", "act.pair.json"]
    pair = json.loads((_folder(home) / "act.pair.json").read_text(encoding="utf-8"))
    assert pair == {"version": 1, "positive": "act-pos", "negative": "act-neg"}
    colormaps.set_saved({})
    assert colormap_store.load_saved_maps() == ["act-neg", "act-pos"]


@pytest.mark.parametrize("name", ["", "a/b", ".hidden", "Gray", "labels", "x.pair"])
def test_unusable_names_write_nothing(home, name):
    with pytest.raises(ValueError):
        _controller().on_viewer_save_colormap(name, RAMP)
    assert not _folder(home).exists()


def test_stepped_and_white_tables(home):
    rgb, alpha = colormaps.build_table({**RAMP, "steps": 4})
    assert alpha is None
    assert np.unique(rgb[:, 0]).tolist() == [32, 96, 159, 223]  # the colour at each band's centre
    rgb, alpha = colormaps.build_table({**RAMP, "steps": 4, "low": "white"})
    assert alpha is None and rgb[:64].tolist() == [[255, 255, 255]] * 64 and rgb[64].tolist() == [96, 0, 0]
    half = {"stops": [[0.5, "#000000"], [1.0, "#ff0000"]], "low": "white", "steps": None}
    rgb, _ = colormaps.build_table(half)
    assert rgb[0].tolist() == [255, 255, 255] and rgb[128].tolist() == [1, 0, 0]


def test_transparent_low_renders_as_defined(home):
    colormaps.register("steps", {**RAMP, "steps": 4, "low": "transparent"})
    colormaps.register("fade", {"stops": [[0.5, "#ff0000"], [1.0, "#ff0000"]], "low": "transparent", "steps": None})
    values = np.array([0.0, 2.0, 3.0, 10.0])
    rgb, a = signed_rgba(values, lut=colormaps.table("steps"), vmin=0.0, vmax=10.0)
    assert a.tolist() == [0.0, 0.0, 1.0, 1.0] and rgb[3].tolist() == [223.0, 0.0, 0.0]
    _rgb, a = signed_rgba(np.array([0.0, 2.5, 10.0]), lut=colormaps.table("fade"), vmin=0.0, vmax=10.0, alpha=0.5)
    np.testing.assert_allclose(a, [0.0, 0.5 * 63 / 127.5, 0.5], atol=0.003)
    # both sides of a signed layer take the alpha of their own map
    _rgb, a = signed_rgba(np.array([-10.0, -2.0, 2.0, 10.0]), lut=colormaps.table("steps"), vmin=1.0, vmax=10.0,
                          negative=True, neg_lut=colormaps.table("steps"), neg_window=(1.0, 10.0))
    assert a.tolist() == [1.0, 0.0, 0.0, 1.0]
    spec = {"cmap": "steps", "window": (0.0, 10.0), "negative": False, "neg_cmap": "gray", "neg_window": None}
    assert colorbar.bar_image(spec, 8, 1, gap=(1, 2, 3))[0, 0].tolist() == [1, 2, 3]


def test_a_layer_draws_a_saved_map_in_2d_and_3d(home):
    ctrl = _controller()
    raw = raw_volume()
    load(ctrl, raw)
    ctrl.on_viewer_save_colormap("mine", {**RAMP, "low": "transparent", "steps": 4})
    lid = ctrl._add_array_layer(raw, ctrl._viewer_raw_affine, name="img")
    ctrl.on_viewer_style_change(lid, cmap="mine", window=(0.0, 1000.0))
    _views, kw = ctrl._view.calls[-1]
    rgb, a = kw["layers"]["xy"][0]
    assert set(np.unique(rgb[a > 0][:, 0])) <= {96.0, 159.0, 223.0} and (rgb[a > 0][:, 1:] == 0).all()
    assert (a == 0).any() and (a > 0).any()
    tf = ctrl._3d_tf("mine", None)
    assert tf[0] == (0.0, 0.0) and tf[32][1] == 0.0 and tf[-1] == (1.0, 1.0)
    assert ctrl._3d_tf("gray", None) is None
    ctrl.on_viewer_layer_3d(lid, mode="MIP")
    key = ctrl.viewer_3d_key()
    assert key and key[0]
    ctrl.on_viewer_save_colormap("mine", RAMP)  # the same name, other colours: the 3D scene is made again
    assert key != ctrl.viewer_3d_key()


def test_a_look_naming_a_missing_map_opens_with_the_default_and_logs_it(home, caplog):
    path = look_store.presets_dir() / "p.json"
    path.parent.mkdir(parents=True)
    display = {"base": {"cmap": "elsewhere", "chosen": True, "neg_cmap": "other"},
               "image": {"cmap": "elsewhere", "alpha": 0.5}}
    path.write_text(json.dumps({"version": 1, "look": {"display": display}}), encoding="utf-8")
    ctrl = _controller()
    ctrl.set_display_style("base", cmap="hot")
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        assert ctrl.apply_viewer_preset("p") is True
    assert ctrl.state.viewer.style.cmap == "gray" and ctrl.state.viewer.style.neg_cmap == "blues-w"
    assert "'elsewhere' is not on this computer" in caplog.text
    assert look_store.read_look(path)["display"]["image"] == {"cmap": "gray", "alpha": 0.5}


def test_a_look_keeps_a_saved_map_that_is_here(home):
    ctrl = _controller()
    ctrl._view.capture_window_look = lambda: {}  # the real window returns a dict
    ctrl.on_viewer_save_colormap("mine", RAMP)
    ctrl.set_display_style("base", cmap="mine")
    ctrl.save_viewer_preset("p")
    other = _controller()
    assert other.apply_viewer_preset("p") is True
    assert other.state.viewer.style.cmap == "mine"


def test_editor_start_from_a_built_in_map_gives_its_colours(home):
    for name in ("reds-w", "hot", "gray_r", "viridis", "copper"):
        rgb, alpha = colormaps.build_table(colormaps.definition(name))
        assert alpha is None
        assert np.abs(rgb.astype(int) - colormaps.lut(name).astype(int)).max() <= 2, name
