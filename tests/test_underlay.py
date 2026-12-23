"""Underlay from another scan (notes/specs/viewer-underlay.md): display only, data stays functional.

Same 4D phantom and faked worker as tests/test_roi_timecourse.py (fixture ``env``); the shown scan is a
10 x 8 x 4 grid of 1 mm voxels at the origin. The underlay is installed straight from arrays, so the
tests choose its resolution: a 0.5 mm grid (``HI``), a 2 mm grid (``COARSE``), or one far away.

- grid of the display follows the underlay        - overlay resampling (own voxels, blocks)
- timecourse and ROI statistics unchanged         - ROI drawn on the underlay -> functional voxels
- no-overlap warning                              - viewer_api property, set/clear and event
- stepping by underlay slices, clicks and the API crosshair, layers on their own grids
"""
from __future__ import annotations

import numpy as np
import pytest

from test_roi_timecourse import PHANTOM, N, _View, env  # noqa: F401  (fixture: controller on a 4D phantom)
from brkraw_viewer.core.composite import window_to_index
from brkraw_viewer.utils.orientation import reorient_to_ras


def _affine(step, origin):
    a = np.diag([step, step, step, 1.0])
    a[:3, 3] = origin
    return a


HI_AFF = _affine(0.5, (-0.25, -0.25, -0.25))
HI = (np.arange(20 * 16 * 8, dtype=np.float32).reshape(20, 16, 8) % 97) + 1.0
COARSE_AFF = _affine(2.0, (0.5, 0.5, 0.5))
COARSE = np.arange(5 * 4 * 2, dtype=np.float32).reshape(5, 4, 2) + 10.0
FAR_AFF = _affine(0.5, (100.0, 100.0, 100.0))


class _RecView(_View):
    """Records what the controller sends to the Viewer tab."""

    def __init__(self):
        self.views = None
        self.kw = {}
        self.ranges = {}
        self.status = []  # the Viewer tab's status line
        self.messages = []  # the window's status bar
        self.value = None
        self.rois = []

    def set_viewer_views(self, views, **kw):
        self.views, self.kw = views, kw

    def set_viewer_ranges(self, **kw):
        self.ranges = kw

    def set_viewer_status(self, text):
        self.status.append(text)

    def set_status(self, text):
        self.messages.append(text)

    def set_viewer_value_display(self, text, **kw):
        self.value = text

    def set_viewer_rois(self, rois):
        self.rois = list(rois)


@pytest.fixture
def uenv(env):
    env._view = _RecView()
    env.dataset.scan_entries = lambda: [(1, "E001"), (2, "E002")]
    env.dataset.reco_entries = lambda sid: [(1, "R1")]
    env._render_viewer_views()
    return env


def _show(ctl, data=HI, affine=HI_AFF):
    ctl.set_underlay(2)  # loaded through the faked worker
    ctl._install_underlay(data, affine)


def _ras_frame0():
    return reorient_to_ras(PHANTOM, np.eye(4))[0][..., 0]


def _record(api, name):
    seen = []
    api.events.subscribe(name, lambda **kw: seen.append((name, kw)))
    return seen


def test_display_grid_follows_the_underlay(uenv):
    _show(uenv)
    view = uenv._view
    assert view.views["xy"].shape == (16, 20)  # (y, x) of the underlay, not of the 10 x 8 scan
    assert view.views["xz"].shape == (8, 20)
    assert view.views["zy"].shape == (16, 8)
    assert view.kw["res"]["xy"] == pytest.approx((0.5, 0.5))
    assert (view.ranges["x"], view.ranges["y"], view.ranges["z"]) == (20, 16, 8)
    expected = reorient_to_ras(HI, HI_AFF)[0]
    cz = uenv._ul_cursor[2]
    assert np.array_equal(view.views["xy"], expected[:, :, cz].T)
    assert view.kw["indices"] == uenv._ul_cursor


def test_scan_is_an_overlay_at_its_own_resolution(uenv):
    uenv.set_viewer_window((0.0, 320.0))
    _show(uenv)
    rgb, alpha = uenv._view.kw["layers"]["xy"][0]
    assert rgb.shape == (16, 20, 3) and alpha.shape == (16, 20)
    assert np.allclose(alpha, 0.6)  # default opacity
    zi = uenv.state.viewer.z_index
    cols, rows = np.meshgrid(np.arange(20), np.arange(16))
    vals = _ras_frame0()[cols // 2, rows // 2, zi]  # each pixel reads the scan voxel containing it
    assert np.array_equal(rgb[..., 0], window_to_index(vals, 0.0, 320.0).astype(np.float32))
    assert np.array_equal(rgb[0:2, 0:2, 0], np.full((2, 2), rgb[0, 0, 0]))  # a scan voxel is a 2 x 2 block


def test_overlay_colormap_and_opacity(uenv):
    _show(uenv)
    uenv.set_underlay_style(cmap="red", alpha=0.25)
    rgb, alpha = uenv._view.kw["layers"]["xy"][0]
    assert np.allclose(alpha, 0.25)
    assert np.all(rgb[..., 1] == 0) and np.all(rgb[..., 2] == 0)
    with pytest.raises(ValueError, match="alpha"):
        uenv.set_underlay_style(alpha=1.5)


def test_smooth_overlay_option_only_changes_sampling(uenv):
    _show(uenv)
    blocky = uenv._view.kw["layers"]["xy"][0][0].copy()
    uenv.set_underlay_style(smooth=True)
    smooth = uenv._view.kw["layers"]["xy"][0][0]
    assert smooth.shape == blocky.shape and not np.array_equal(smooth, blocky)


def test_timecourse_and_roi_statistics_are_unchanged_by_the_underlay(uenv):
    uenv.set_roi("rect", (2, 5, 1, 3), axis=2)
    before = uenv.roi_timecourse()
    value_before = uenv._view.value
    crosshair_before = uenv.viewer_api.view.crosshair
    _show(uenv)
    after = uenv.roi_timecourse()
    assert after["values"] == pytest.approx(before["values"]) and after["n_mask"] == before["n_mask"] == 12
    assert uenv._view.value == value_before  # the crosshair value still comes from the scan
    assert uenv.viewer_api.view.crosshair == crosshair_before
    # the ROI outline is drawn in the underlay's pixels: scan pixels 2..5 x 1..3 span render pixels 4..11 x 2..7
    outline = uenv._view.rois[0]
    assert outline[2] == (4.0, 11.0, 2.0, 7.0) and outline[3] == 2


def test_roi_drawn_on_the_underlay_covers_the_functional_voxels_inside_it(uenv):
    _show(uenv)
    assert uenv._ul_cursor[2] == 5 and uenv.state.viewer.z_index == 2
    # render pixels 0..3 x 0..1 span -0.5..1.5 mm x -0.5..0.5 mm: scan voxels (0,0) and (1,0) have their centres inside
    uenv.on_viewer_roi_set("rect", (0, 3, 0, 1), 2)
    roi = uenv._roi
    assert roi is not None and roi["axis"] == 2 and roi["index"] == 2 and roi["n"] == 2
    assert roi["mask"][0, 0] and roi["mask"][1, 0] and int(roi["mask"].sum()) == 2
    tc = uenv.roi_timecourse()
    assert tc["n_mask"] == 2
    assert tc["values"] == pytest.approx(list(PHANTOM[[0, 1], 0, 2, :].mean(axis=0)))
    assert uenv._view.rois[-1][2] == (0.0, 3.0, 0.0, 1.0)  # the outline stays where it was drawn


def test_no_overlap_warns_in_the_status_line_and_still_draws(uenv):
    _show(uenv, HI, FAR_AFF)
    assert uenv._view.views["xy"].shape == (16, 20)
    assert "do not overlap" in uenv._view.status[-1]


def test_orientation_codes_that_differ_are_reported(uenv):
    flipped = _affine(0.5, (-0.25, -0.25, -0.25))
    flipped[:3, 0] = [0.0, 0.5, 0.0]
    flipped[:3, 1] = [0.5, 0.0, 0.0]  # x and y swapped: another orientation code
    _show(uenv, HI, flipped)
    assert "orientation codes differ" in uenv._view.status[-1] or "do not overlap" in uenv._view.status[-1]


def test_api_property_set_clear_and_event(uenv):
    api = uenv.viewer_api
    seen = _record(api, "underlay_changed")
    assert api.underlay is None
    api.set_underlay(2)
    assert api.underlay == {"scan_id": 2, "reco_id": 1}
    api.set_underlay(2, 1)  # the same choice again changes nothing
    api.clear_underlay()
    assert api.underlay is None
    api.clear_underlay()  # nothing to clear: no event
    assert seen == [
        ("underlay_changed", {"scan_id": 2, "reco_id": 1}),
        ("underlay_changed", {"scan_id": None, "reco_id": None}),
    ]
    with pytest.raises(ValueError, match="scan_id: got 9"):
        api.set_underlay(9)
    with pytest.raises(ValueError, match="reco_id: got 7"):
        api.set_underlay(2, 7)
    with pytest.raises(ValueError, match="scan_id"):
        api.set_underlay("x")


def test_clear_returns_to_the_scan_alone(uenv):
    scan_alone = uenv._view.views["xy"].shape
    _show(uenv)
    uenv.clear_underlay()
    assert uenv._view.views["xy"].shape == scan_alone and uenv._ul_grid is None
    assert uenv._view.kw["layers"] in (None, {})


def test_underlay_survives_changing_the_shown_scan_and_keeps_results(uenv):
    uenv.set_roi("rect", (0, 1, 0, 1))
    _show(uenv)
    assert uenv._roi is not None  # setting it dropped nothing
    uenv.action_select_reco(1)
    assert uenv.viewer_api.underlay == {"scan_id": 2, "reco_id": 1}


def test_dataset_close_resets_the_underlay(uenv):
    api = uenv.viewer_api
    seen = _record(api, "underlay_changed")
    _show(uenv)
    uenv.action_close_dataset()
    assert api.underlay is None and seen[-1][1] == {"scan_id": None, "reco_id": None}


def test_click_on_the_underlay_maps_to_the_functional_voxel(uenv):
    _show(uenv)
    uenv.on_viewer_jump(4, 4, 5)  # render pixels (1.75, 1.75, 2.25 mm)
    assert uenv._ul_cursor == (4, 4, 5)
    assert uenv.viewer_api.view.crosshair == (2, 2, 2)


def test_api_crosshair_is_in_functional_voxels_and_the_underlay_follows(uenv):
    _show(uenv)
    uenv.viewer_api.view.crosshair = (7, 6, 1)
    assert uenv.viewer_api.view.crosshair == (7, 6, 1)
    assert uenv._ul_cursor == (15, 13, 3)
    assert uenv._view.kw["indices"] == (15, 13, 3)


def test_slice_stepping_uses_the_underlay_slice_spacing(uenv):
    _show(uenv, COARSE, COARSE_AFF)
    assert uenv._ul_grid.shape == (10, 8, 4) and uenv._ul_n == (2, 2, 2)
    assert uenv._ul_cursor[0] == 5
    uenv.on_viewer_axis_change("x", 6)  # one step up: the next underlay voxel (render pixels 6, 7), not one pixel
    assert uenv._ul_cursor[0] == 7 and uenv.state.viewer.x_index == 7
    uenv.on_viewer_axis_change("x", 6)  # one step down
    assert uenv._ul_cursor[0] == 5


def test_layers_are_drawn_on_their_own_grids_over_the_underlay(uenv):
    _show(uenv)
    uenv._add_array_layer(np.full((5, 4, 2), 3.0), COARSE_AFF, name="map")
    planes = uenv._view.kw["layers"]["xy"]
    assert len(planes) == 2  # the scan, then the layer
    rgb, alpha = planes[1]
    assert rgb.shape == (16, 20, 3) and np.all(alpha > 0.0)


def test_painting_is_refused_while_an_underlay_is_shown(uenv):
    _show(uenv)
    assert uenv.on_viewer_paint_press("xy", 1, 1, "paint", 1) is False
    assert "underlay" in uenv._view.messages[-1]


def test_options_label_every_scan_and_reco(uenv):
    uenv.dataset._scan_info = {1: {"Protocol": "T2_TurboRARE"}, 2: {"Protocol": "FLASH"}}
    opts = uenv.underlay_options()
    assert [o["label"] for o in opts] == ["S1 R1 T2_TurboRARE", "S2 R1 FLASH"]
    state = uenv.viewer_underlay_state()
    assert state["options"][0] == "none" and state["selected"] == "none"
    uenv.on_viewer_underlay_select("S2 R1 FLASH")
    assert uenv.viewer_underlay_state()["selected"] == "S2 R1 FLASH"
    uenv.on_viewer_underlay_select("none")
    assert uenv.underlay_choice is None


def test_a_failed_underlay_load_is_dropped_with_a_message(uenv):
    from types import SimpleNamespace

    uenv.set_underlay(2)
    uenv._ul_job = "underlay-x"
    uenv._on_underlay_result(SimpleNamespace(job_id="underlay-x", error="boom", needs_confirm=False, shm_name=None))
    assert uenv.underlay_choice is None and "Underlay failed: boom" in uenv._view.messages[-1]


def test_get_underlay_none_without_underlay(uenv):
    assert uenv.viewer_api.get_underlay() is None


def test_get_underlay_shape_affine_and_copy(uenv):
    _show(uenv)
    got = uenv.viewer_api.get_underlay()
    assert got is not None
    data, aff = got
    assert data.ndim == 3 and data.shape == uenv._underlay["data"].shape
    assert aff.shape == (4, 4)
    assert np.array_equal(aff, uenv._underlay["affine"])
    before = np.array(uenv._underlay["data"])
    data[...] = -1.0
    aff[...] = 0.0
    assert np.array_equal(uenv._underlay["data"], before)
    assert not np.array_equal(uenv._underlay["affine"], aff)
    uenv.viewer_api.clear_underlay()
    assert uenv.viewer_api.get_underlay() is None


def test_3d_layers_use_the_underlay_grid_like_the_slice_views(uenv):
    """With an underlay the 3D scene lives in the underlay's render grid, where the slice views draw."""
    base = uenv._layers.ids()[0]
    uenv.on_viewer_layer_3d(base, mode="MIP")
    scene = uenv.viewer_3d_scene()  # no underlay: the shown scan's own grid
    assert scene.layers[0].volume.shape == (10, 8, 4)
    _show(uenv)
    scene = uenv.viewer_3d_scene()
    vol = scene.layers[0].volume
    assert vol.shape == (20, 16, 8)
    assert scene.spacing == pytest.approx((0.5, 0.5, 0.5))
    # the scan covers the underlay grid only where the slice view overlays it: same position in 3D
    cz = uenv._ul_cursor[2]
    _rgb, alpha = uenv._view.kw["layers"]["xy"][0]
    assert np.array_equal(np.isfinite(vol[:, :, cz]).T, alpha > 0)
    assert np.isfinite(vol).any()


def test_scan_over_the_underlay_keeps_negative_values_without_a_negative_map(uenv):
    _show(uenv)
    st = uenv.state.viewer
    frame = np.abs(_ras_frame0()) + 1.0

    def alpha(data):
        got = uenv._underlay_render(data=data, rgb_on=False, window=(0.0, 100.0),
                                    indices=(st.x_index, st.y_index, st.z_index))
        return got["overlay"]["xy"][1]

    assert np.array_equal(alpha(-frame), alpha(frame)) and alpha(-frame).max() > 0
