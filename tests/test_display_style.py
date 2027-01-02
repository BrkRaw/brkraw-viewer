"""One display style model: DisplayStyle shared by base, underlay and layers (spec E)."""
import numpy as np
import pytest

from brkraw_viewer.app.controller.underlay import UnderlayMixin
from brkraw_viewer.core.layers import DisplayStyle, Layer, check_window


def test_update_validates_before_changing():
    st = DisplayStyle()
    with pytest.raises(ValueError):
        st.update(cmap="jet", alpha=2.0)
    assert (st.cmap, st.alpha) == ("gray", 1.0)
    st.update(cmap="jet", alpha=0.5, window=(0, 2), interpolation="nearest")
    assert (st.cmap, st.alpha, st.window, st.smooth) == ("jet", 0.5, (0.0, 2.0), False)
    st.update(window=None)
    assert st.window is None


@pytest.mark.parametrize("bad", [(1, 1), (2, 1), (float("nan"), 1), "ab", (1,)])
def test_window_rule(bad):
    with pytest.raises(ValueError):
        check_window(bad)


def test_unknown_field_and_layer_style():
    with pytest.raises(ValueError):
        DisplayStyle().update(color="red")
    lay = Layer(id="a", name="a", kind="image", source="array", space="s", shape=(2, 2, 2),
                affine=np.eye(4), dtype="float32", cmap="hot", alpha=0.3, window=(0, 1), interpolation="nearest")
    st = DisplayStyle.of(lay)
    assert (st.cmap, st.alpha, st.window, st.interpolation) == ("hot", 0.3, (0.0, 1.0), "nearest")


class _Host(UnderlayMixin):
    def __init__(self):
        self.scan = DisplayStyle(interpolation="nearest")

    def set_display_style(self, target, **fields):
        {"base": self.scan, "underlay": self._ul_style}[target].update(**fields)
        self._render_viewer_views()

    def _render_viewer_views(self):
        self.rendered = getattr(self, "rendered", 0) + 1


def test_underlay_setters_use_the_style_model():
    h = _Host()
    assert (h._ul_cmap, h._ul_alpha, h._ul_smooth, h._ul_window) == ("gray", 1.0, False, None)
    h.set_underlay_style(cmap="jet", alpha=0.25, smooth=True)
    h.set_underlay_window((1, 5))
    assert (h.scan.cmap, h.scan.alpha, h.scan.smooth, h.scan.window) == ("jet", 0.25, True, None)
    assert (h._ul_cmap, h._ul_alpha, h._ul_smooth, h._ul_window) == ("gray", 1.0, False, (1.0, 5.0))
    h.on_viewer_underlay_style("red", 0.75, False)
    assert (h._ul_cmap, h._ul_alpha, h._ul_smooth) == ("red", 0.75, False)
    with pytest.raises(ValueError):
        h.set_underlay_style(alpha=1.5)
    with pytest.raises(ValueError):
        h.set_underlay_window((3, 3))
    assert h.scan.alpha == 0.25 and _Host()._ul_cmap == "gray"  # per instance, not shared


# ---- one controller path (set_display_style) and unchanged renders --------------------------------------------

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_underlay import COARSE_AFF, HI, HI_AFF, _ras_frame0, _show, uenv, env  # noqa: E402,F401  (fixtures: controller + underlay)
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID  # noqa: E402
from brkraw_viewer.core.composite import window_to_index  # noqa: E402
from brkraw_viewer.core.layers import LayerError  # noqa: E402
from brkraw_viewer.utils.orientation import reorient_to_ras  # noqa: E402


def _txt(v):
    return f"{float(v):.4g}"


def _ref_planes(vol, ix):
    """Direct numpy reference of the three planes of a RAS volume at the crosshair ``ix``."""
    x, y, z = ix
    return {"xy": vol[:, :, z].T, "xz": vol[:, y, :].T, "zy": vol[x, :, :]}


def _ix(ctl):
    st = ctl.state.viewer
    return (st.x_index, st.y_index, st.z_index)


def test_base_planes_and_value_match_numpy_reference_and_survive_a_style_call(uenv):
    ras = _ras_frame0()
    views = uenv._view.views
    ref = _ref_planes(ras, _ix(uenv))
    for plane in ("xy", "xz", "zy"):
        assert np.array_equal(views[plane], ref[plane])
    assert uenv._layer_values()["base"] == _txt(ras[_ix(uenv)])
    before = {k: np.array(v, copy=True) for k, v in uenv._view.views.items()}
    win = uenv.current_window()
    uenv.set_display_style("base", window=win)  # the same window through the one path
    assert uenv.current_window() == win and uenv.state.viewer.window == win == uenv.state.viewer.style.window
    for plane in before:
        assert np.array_equal(uenv._view.views[plane], before[plane])
    uenv.set_display_style("base", window=None)
    assert uenv.state.viewer.window is None and uenv.state.viewer.style.window is None
    uenv.state.viewer.window = (1.0, 9.0)  # read-through alias, same rule
    assert uenv.state.viewer.style.window == (1.0, 9.0)
    uenv.set_display_style("base", window=None)
    with pytest.raises(ValueError):
        uenv.set_display_style("base", cmap="")  # a bad field is refused (the base style is adjustable, spec F)
    with pytest.raises(ValueError):
        uenv.set_display_style("base", window=(3, 3))


def test_image_layer_planes_and_value_match_numpy_reference(uenv):
    grid = uenv._display_grid()
    data = (np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape) % 50) + 1.0
    lid = uenv._add_array_layer(data, grid.affine, name="map")
    uenv.set_display_style(lid, cmap="gray", window=(5.0, 40.0), alpha=0.5, interpolation="nearest")
    layer = uenv._layers.get(lid)
    assert (layer.cmap, layer.window, layer.alpha, layer.interpolation) == ("gray", (5.0, 40.0), 0.5, "nearest")
    ref = _ref_planes(data, _ix(uenv))
    for plane in ("xy", "xz", "zy"):
        rgb, alpha = uenv._view.kw["layers"][plane][-1]
        assert np.array_equal(rgb[..., 0], window_to_index(ref[plane], 5.0, 40.0).astype(np.float32))
        assert np.allclose(alpha, 0.5)
    assert uenv._layer_values()[lid] == _txt(data[_ix(uenv)])
    # the old callbacks and the layers_api route to the same method
    uenv.on_viewer_layer_alpha(lid, 0.25)
    assert uenv._layers.get(lid).alpha == 0.25
    uenv.on_viewer_layer_style(lid, "hot", (1, 2))
    assert (uenv._layers.get(lid).cmap, uenv._layers.get(lid).window) == ("hot", (1.0, 2.0))
    uenv.layers_api.set_overlay(lid, alpha=0.75, name="renamed")
    assert (uenv._layers.get(lid).alpha, uenv._layers.get(lid).name) == (0.75, "renamed")
    with pytest.raises(LayerError):
        uenv.set_display_style(lid, alpha=2.0)
    with pytest.raises(LayerError):
        uenv.layers_api.set_overlay(lid, window=(2, 1))
    with pytest.raises(ValueError):
        uenv.set_display_style("base-nope", alpha=0.5)
    assert uenv._layers.get(lid).alpha == 0.75  # a refused call changes nothing


def test_underlay_planes_and_values_match_numpy_reference(uenv):
    _show(uenv)
    ul_ras = reorient_to_ras(HI, HI_AFF)[0]
    cur = uenv._ul_cursor
    ref = _ref_planes(ul_ras, cur)
    for plane in ("xy", "xz", "zy"):
        assert np.array_equal(uenv._view.views[plane], ref[plane])
    assert uenv._layer_values()[UNDERLAY_ROW_ID] == _txt(ul_ras[cur])
    # the scan drawn over the underlay: a fixed window through the one path equals the numpy reference
    uenv.set_display_style("base", window=(0.0, 320.0), cmap="gray", alpha=0.6)
    rgb, alpha = uenv._view.kw["layers"]["xy"][0]
    zi = uenv.state.viewer.z_index
    cols, rows = np.meshgrid(np.arange(20), np.arange(16))
    vals = _ras_frame0()[cols // 2, rows // 2, zi]
    assert np.array_equal(rgb[..., 0], window_to_index(vals, 0.0, 320.0).astype(np.float32))
    assert np.allclose(alpha, 0.6)
    # a layer over the underlay keeps drawing on its own grid
    lid = uenv._add_array_layer(np.full((5, 4, 2), 3.0), COARSE_AFF, name="m")
    uenv.set_display_style(lid, alpha=0.4)
    rgb2, alpha2 = uenv._view.kw["layers"]["xy"][1]
    assert rgb2.shape == (16, 20, 3) and np.allclose(alpha2[alpha2 > 0], 0.4)
    # the underlay setters are wrappers of the same path
    uenv.set_underlay_style(alpha=0.25, smooth=True)
    uenv.set_underlay_window((1, 5))
    scan = uenv.state.viewer.style
    assert (scan.alpha, scan.interpolation, scan.window) == (0.25, "linear", (0.0, 320.0))
    assert (uenv._ul_style.alpha, uenv._ul_style.interpolation, uenv._ul_style.window) == (1.0, "nearest", (1.0, 5.0))
    uenv.set_display_style("underlay", interpolation="linear")
    assert uenv._ul_smooth is True
    uenv.clear_underlay()
    assert uenv._ul_window is None
