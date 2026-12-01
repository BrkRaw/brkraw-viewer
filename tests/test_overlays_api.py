"""viewer_api.overlays (spec section B); headless, fake view."""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import viewer_config

from test_core_layers_in_viewer import _View, load, raw_volume


@pytest.fixture
def ctrl(monkeypatch, tmp_path):
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: viewer_config.default_viewer_config())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    c = ViewerController()
    c._view = _View()
    load(c, raw_volume())
    return c


def shapes(c):
    x, y, z = c._display_grid().shape
    return {"xy": (y, x), "xz": (z, x), "zy": (y, z)}


def last_layers(c):
    return c._view.calls[-1][1]["layers"]


def rgba(shape, color, a=1.0):
    arr = np.zeros(shape + (4,), dtype=np.float32)
    arr[..., :3] = color
    arr[..., 3] = a
    return arr


def test_reachable_from_facade(ctrl):
    assert ctrl.viewer_api.api_version == "1.0"
    assert ctrl.viewer_api.overlays is ctrl.overlays_api


def test_set_param_draws_on_that_plane_only(ctrl):
    sh = shapes(ctrl)
    ctrl.viewer_api.overlays.set_param("a", "xy", np.arange(np.prod(sh["xy"]), dtype=float).reshape(sh["xy"]),
                                       "viridis", 0.5, None, None)
    lv = last_layers(ctrl)
    assert len(lv["xy"]) == 1 and lv["xz"] == [] and lv["zy"] == []
    rgb, a = lv["xy"][0]
    assert rgb.shape == sh["xy"] + (3,) and np.allclose(a, 0.5)


def test_param_nan_is_transparent(ctrl):
    sh = shapes(ctrl)
    arr = np.ones(sh["xz"], dtype=float)
    arr[0, 0] = np.nan
    ctrl.overlays_api.set_param("a", "xz", arr, "viridis", 1.0, 0.0, 1.0)
    _, a = last_layers(ctrl)["xz"][0]
    assert a[0, 0] == 0.0 and a[1, 1] == 1.0


def test_set_rgba_uint8_and_float(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "zy", np.full(sh["zy"] + (4,), 255, dtype=np.uint8))
    rgb, a = last_layers(ctrl)["zy"][0]
    assert np.allclose(rgb, 255.0) and np.allclose(a, 1.0)
    ctrl.overlays_api.set_rgba("a", "zy", rgba(sh["zy"], 0.5, 0.25))
    rgb, a = last_layers(ctrl)["zy"][0]
    assert len(last_layers(ctrl)["zy"]) == 1 and np.allclose(rgb, 127.5) and np.allclose(a, 0.25)


def test_two_owners_do_not_overwrite_each_other(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
    ctrl.overlays_api.set_rgba("b", "xy", rgba(sh["xy"], 0.0))
    assert len(last_layers(ctrl)["xy"]) == 2
    ctrl.overlays_api.clear("a")
    lv = last_layers(ctrl)["xy"]
    assert len(lv) == 1 and np.allclose(lv[0][0], 0.0)
    assert ctrl.overlays_api.owners() == ["b"]


def test_zindex_orders_composition_ties_by_registration(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("hi", "xy", rgba(sh["xy"], 1.0), zindex=5)
    ctrl.overlays_api.set_rgba("lo", "xy", rgba(sh["xy"], 0.2), zindex=-1)
    ctrl.overlays_api.set_rgba("mid", "xy", rgba(sh["xy"], 0.6))
    order = [float(rgb[0, 0, 0]) for rgb, _ in last_layers(ctrl)["xy"]]
    assert order == pytest.approx([51.0, 153.0, 255.0])


def test_overlays_sit_above_layers(ctrl):
    grid = ctrl._display_grid()
    ctrl.layers_api.add_overlay(np.ones(grid.shape, dtype=np.float32), grid.affine, name="L")
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 0.0))
    lv = last_layers(ctrl)["xy"]
    assert len(lv) == 2 and np.allclose(lv[-1][0], 0.0)


def test_clear_one_plane_and_all(ctrl):
    sh = shapes(ctrl)
    for p in ("xy", "xz", "zy"):
        ctrl.overlays_api.set_rgba("a", p, rgba(sh[p], 1.0))
    ctrl.overlays_api.clear("a", "xy")
    lv = last_layers(ctrl)
    assert lv["xy"] == [] and len(lv["xz"]) == 1
    ctrl.overlays_api.clear("a")
    assert ctrl.overlays_api.owners() == []
    ctrl.overlays_api.clear("nobody")


def test_survives_tab_detach_attach(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
    ctrl._view.schedule_poll = lambda fn, delay: fn()
    ctrl.on_tab_detached("Viewer")
    ctrl._render_viewer_views()
    assert len(last_layers(ctrl)["xy"]) == 1


def test_cleared_on_grid_change_after_invalidated_fires(ctrl):
    sh = shapes(ctrl)
    seen = []
    ctrl.viewer_api.events.subscribe("viewer_invalidated", lambda: seen.append(ctrl.overlays_api.owners()))
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
    load(ctrl, np.zeros((4, 4, 4), dtype=np.float32))
    assert seen == [["a"]]  # fired before the clear
    assert ctrl.overlays_api.owners() == []
    assert not (ctrl._view.calls[-1][1].get("layers") or {}).get("xy")


def test_cleared_on_scan_change_same_grid(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
    ctrl.state.dataset.selected_scan_id = 7
    ctrl._render_viewer_views()
    assert ctrl.overlays_api.owners() == []


def test_frame_change_keeps_overlays(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
    ctrl.state.viewer.x_index = 0
    ctrl._render_viewer_views()
    assert len(last_layers(ctrl)["xy"]) == 1


def test_cleared_when_volume_cleared(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
    seen = []
    ctrl.viewer_api.events.subscribe("viewer_invalidated", lambda: seen.append(ctrl.overlays_api.owners()))
    ctrl._clear_viewer_volume()
    assert seen == [["a"]]
    assert ctrl.overlays_api.owners() == []


@pytest.mark.parametrize("plane", ["xy", "xz", "zy"])
def test_shape_mismatch_raises_value_error(ctrl, plane):
    with pytest.raises(ValueError, match="array shape: got"):
        ctrl.overlays_api.set_param("a", plane, np.zeros((1, 1)), "viridis", 1.0, 0, 1)
    with pytest.raises(ValueError, match="array shape: got"):
        ctrl.overlays_api.set_rgba("a", plane, np.zeros((1, 1, 4)))
    assert ctrl.overlays_api.owners() == []


def test_argument_errors(ctrl):
    sh = shapes(ctrl)
    ok = np.zeros(sh["xy"])
    with pytest.raises(ValueError, match="plane: got"):
        ctrl.overlays_api.set_param("a", "ab", ok, "viridis", 1.0, 0, 1)
    with pytest.raises(ValueError, match="owner: got"):
        ctrl.overlays_api.set_param("", "xy", ok, "viridis", 1.0, 0, 1)
    with pytest.raises(ValueError, match="alpha: got"):
        ctrl.overlays_api.set_param("a", "xy", ok, "viridis", 2.0, 0, 1)
    with pytest.raises(ValueError, match="cmap: got"):
        ctrl.overlays_api.set_param("a", "xy", ok, 3, 1.0, 0, 1)
    with pytest.raises(ValueError, match="zindex: got"):
        ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 0), zindex=1.5)
    with pytest.raises(ValueError, match="array dtype: got"):
        ctrl.overlays_api.set_rgba("a", "xy", np.zeros(sh["xy"] + (4,), dtype=int))
    with pytest.raises(ValueError, match="plane: got"):
        ctrl.overlays_api.clear("a", "qq")


def test_no_scan_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: viewer_config.default_viewer_config())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    c = ViewerController()
    c._view = _View()
    with pytest.raises(ValueError, match="overlay: got no loaded scan"):
        c.overlays_api.set_rgba("a", "xy", np.zeros((2, 2, 4)))


def test_main_thread_only(ctrl):
    sh = shapes(ctrl)
    errs = []

    def run():
        try:
            ctrl.overlays_api.set_rgba("a", "xy", rgba(sh["xy"], 1.0))
        except RuntimeError as e:
            errs.append(e)

    t = threading.Thread(target=run)
    t.start()
    t.join()
    assert len(errs) == 1 and ctrl.overlays_api.owners() == []


def test_failing_overlay_never_stops_rendering(ctrl):
    sh = shapes(ctrl)
    ctrl.overlays_api.set_rgba("bad", "xy", rgba(sh["xy"], 1.0))
    ctrl.overlays_api.set_rgba("good", "xz", rgba(sh["xz"], 1.0))
    ctrl.overlays_api._store[("bad", "xy")].data = "broken"  # corrupt the stored entry
    n = len(ctrl._view.calls)
    ctrl._render_viewer_views()
    lv = last_layers(ctrl)
    assert len(ctrl._view.calls) == n + 1 and lv["xy"] == [] and len(lv["xz"]) == 1
    assert ("bad", "xy") not in ctrl.overlays_api._store

    # a failure inside the whole overlay stage still renders the scan
    ctrl.overlays_api.planes = lambda shape: 1 / 0
    ctrl._render_viewer_views()
    assert len(ctrl._view.calls) == n + 2
