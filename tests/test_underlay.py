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
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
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

    def status_text(self):
        return self.messages[-1] if self.messages else ""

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
    # render pixels 0..3 x 0..1 span -0.5..1.5 mm x -0.5..0.5 mm: scan voxels (0,0) and (1,0) have their centers inside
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
    assert "outside" in uenv._view.value and "does not cover" in uenv._view.status[-1]


def test_a_drawing_failure_never_substitutes_the_scan_for_the_underlay(uenv, monkeypatch):
    _show(uenv)
    uenv.on_viewer_jump(4, 6, 2)
    before = uenv._view.views

    def fail(**kwargs):
        raise ValueError("broken plane")

    with monkeypatch.context() as patch:
        patch.setattr(uenv, "_underlay_render", fail)
        uenv.action_select_reco(1)
        assert uenv._view.views == {}
        assert "Underlay drawing failed" in uenv._view.status[-1]
        assert "broken plane" in uenv._view.messages[-1]
        assert any(r["kind"] == "underlay" for r in uenv.viewer_layer_rows())
    uenv._render_viewer_views()
    for name, plane in before.items():
        np.testing.assert_array_equal(uenv._view.views[name], plane)


def test_a_pending_underlay_does_not_show_the_scan_alone(uenv, monkeypatch):
    monkeypatch.setattr(uenv._worker, "submit", lambda request: None)
    uenv.set_underlay(2)
    assert uenv._view.views == {}
    uenv._render_viewer_views()
    assert uenv._view.views == {}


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


@pytest.mark.parametrize("original", [0.0, 0.85, 1.0])
def test_scan_opacity_follows_add_replace_remove(uenv, original):
    scan = uenv.state.viewer.style
    uenv.on_viewer_style_change("base", cmap="green", alpha=original, interpolation="linear", window=(1, 300))
    alone = uenv._view.views["xy"].copy()
    uenv.viewer_api.set_underlay(2)
    assert scan.alpha == 0.6
    assert (scan.cmap, scan.interpolation, scan.window) == ("green", "linear", (1, 300))
    uenv.on_viewer_style_change("base", alpha=0.35)
    uenv.viewer_api.set_underlay(1)
    assert scan.alpha == 0.35
    uenv.viewer_api.set_underlay(1)
    assert scan.alpha == 0.35
    uenv.viewer_api.clear_underlay()
    assert scan.alpha == original
    np.testing.assert_array_equal(uenv._view.views["xy"], alone)
    uenv.on_viewer_style_change("base", alpha=0.7)
    uenv.clear_underlay()
    assert scan.alpha == 0.7


def test_file_underlay_and_scan_share_one_opacity_restore(uenv, tmp_path, monkeypatch):
    path = tmp_path / "anatomy.nii"
    path.touch()
    monkeypatch.setattr(uenv, "_force_nifti_space", lambda: True)
    monkeypatch.setattr(uenv, "_load_nifti_volume", lambda path: (HI, HI_AFF))
    uenv.set_display_style("base", alpha=0.9)
    uenv.set_underlay_file(path)
    assert uenv.state.viewer.style.alpha == 0.6
    uenv.set_underlay_style(alpha=0.2)
    uenv.set_underlay(2)
    assert uenv.state.viewer.style.alpha == 0.2
    uenv.set_underlay_file(path)
    assert uenv.state.viewer.style.alpha == 0.2
    uenv.clear_underlay()
    assert uenv.state.viewer.style.alpha == 0.9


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


def test_a_mosaic_pick_can_still_reach_scan_slices_beyond_the_underlay(uenv):
    _show(uenv, HI[:, :, :2])
    assert uenv.on_viewer_tile_jump("xy", 3, 2, 4)
    assert uenv.viewer_mosaic_scan()[1][2] == 3
    assert uenv._ul_cursor[2] == 1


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


def test_unchecked_underlay_matches_scan_and_restores_the_exact_render_pixel(uenv):
    view = uenv._view
    # Compare with the same scan style that will be in use when the underlay is unchecked.
    uenv.on_viewer_style_change("base", cmap="red", alpha=0.25, interpolation="linear")
    uenv.set_crosshair_data(2, 3, 1)
    uenv.set_roi("rect", (1, 4, 2, 5), axis=2)
    scan, args, ranges, outlines = view.views, view.kw, view.ranges, view.rois
    _show(uenv)
    uenv.set_underlay_window((10.0, 60.0))
    uenv.set_underlay_style(cmap="red", alpha=0.25, smooth=True)
    uenv.on_viewer_jump(4, 6, 2)  # same scan voxel, away from its default render pixel
    shown, over = view.views, view.kw
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    assert not uenv._ul_active() and uenv._ul_grid is None
    assert uenv.viewer_api.view.crosshair == (2, 3, 1)
    assert view.ranges == ranges and view.rois == outlines
    for key in ("indices", "crosshair", "res", "window", "layers"):
        assert view.kw[key] == args[key]
    for plane in scan:
        np.testing.assert_array_equal(view.views[plane], scan[plane])
    assert uenv.viewer_api.underlay == {"scan_id": 2, "reco_id": 1}
    row = uenv.viewer_layer_rows()[-1]
    assert row["id"] == UNDERLAY_ROW_ID and not row["visible"] and row["window"] == (10.0, 60.0)
    assert uenv.viewer_style_info(UNDERLAY_ROW_ID)["window"] == (10.0, 60.0)
    assert uenv.viewer_style_info("base")["cmap"] == uenv.state.viewer.style.cmap
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
    assert view.kw["indices"] == (4, 6, 2) and view.kw["window"] == over["window"]
    for plane in shown:
        np.testing.assert_array_equal(view.views[plane], shown[plane])
        for actual, expected in zip(view.kw["layers"][plane][0], over["layers"][plane][0]):
            np.testing.assert_array_equal(actual, expected)


def test_unchecked_slider_steps_on_scan_and_underlay_follows_the_new_voxel(uenv):
    _show(uenv, COARSE, COARSE_AFF)
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    uenv.on_viewer_axis_change("x", 6)
    assert uenv._view.kw["indices"][0] == 6
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
    assert uenv._ul_cursor[0] == 6


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_unchecked_mosaic_is_the_scan_mosaic(uenv, axis):
    uenv.set_roi("rect", (1, 4, 2, 5), axis=2)
    uenv.on_viewer_style_change("base", alpha=0.6)  # same opacity as after adding the underlay
    scan = uenv.viewer_mosaic_tiles(axis, [0, 1])
    _show(uenv)
    assert uenv.viewer_tile_rois()
    assert uenv.viewer_mosaic_tiles(axis, [0])[0]["base"].shape != scan[0]["base"].shape
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    assert uenv.viewer_tile_rois() is None
    assert not uenv.on_viewer_tile_jump("xy", 0, 1, 1)
    tiles = uenv.viewer_mosaic_tiles(axis, [0, 1])
    assert len(tiles) == len(scan) == 2
    for tile, expected in zip(tiles, scan):
        np.testing.assert_array_equal(tile["base"], expected["base"])
        for key in ("voxel", "crosshair", "res", "window", "layers"):
            assert tile[key] == expected[key]


@pytest.mark.parametrize("tool", ["paint", "erase", "fill", "fill_erase", "lasso"])
@pytest.mark.parametrize("visible", [True, False])
def test_tools_use_the_render_pixels_only_while_checked(uenv, tool, visible):
    lid = uenv.on_viewer_paint_new_layer()
    mask = uenv._layer_data[lid]
    erase = tool in ("erase", "fill_erase")
    if erase:
        mask.fill(1)
    _show(uenv)
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, visible)
    z = uenv.state.viewer.z_index
    if tool == "lasso":
        assert uenv.on_viewer_paint_polygon("xy", [(2, 4), (2, 8), (6, 8), (6, 4)])
    else:
        uenv.on_viewer_paint_press("xy", 4, 6, tool, 1)
        uenv.on_viewer_paint_release()
    x, y = (3, 2) if visible else (6, 4)
    assert mask[x, y, z] == int(not erase)
    if tool in ("paint", "erase"):
        assert np.count_nonzero(mask != int(erase)) == 1
    assert uenv.on_viewer_paint_undo()
    assert np.all(mask == int(erase))


def test_derived_name_in_base_row_even_on_the_same_grid(uenv):
    original = uenv.viewer_layer_rows()[-1]["name"]
    uenv.viewer_api.show_derived(_ras_frame0(), np.eye(4), name="Anatomy")
    row = uenv.viewer_layer_rows()[-1]
    assert row["base"] and row["name"] == "Anatomy"
    uenv.viewer_api.close_derived()
    assert uenv.viewer_layer_rows()[-1]["name"] == original


@pytest.mark.parametrize("remove", [False, True])
@pytest.mark.parametrize("close", [False, True])
def test_crosshair_in_world_mm_when_leaving_underlay_after_grid_change(uenv, remove, close):
    # Render pixels coincide with the derived voxels. Every other one is also a scan voxel center.
    fine = _affine(0.5, (0.0, 0.0, 0.0))
    _show(uenv, HI, fine)
    uenv.on_viewer_jump(6, 4, 2)
    uenv.viewer_api.show_derived(HI, fine, name="Anatomy")
    assert uenv.viewer_api.view.crosshair == (6, 4, 2)
    uenv.on_viewer_jump(8, 6, 4)
    if close:
        uenv.viewer_api.close_derived()
    assert uenv._view.kw["indices"] == (8, 6, 4)
    if remove:
        uenv.clear_underlay()
    else:
        uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    grid, voxel = uenv._position_cursor()
    assert tuple(voxel) == uenv._view.kw["indices"]
    np.testing.assert_allclose(grid.affine @ np.append(voxel, 1), [4.0, 3.0, 2.0, 1.0])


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

    uenv.set_display_style("base", alpha=0.75)
    uenv.set_underlay(2)
    uenv._ul_job = "underlay-x"
    uenv._on_underlay_result(SimpleNamespace(job_id="underlay-x", error="boom", needs_confirm=False, shm_name=None))
    assert uenv.underlay_choice is None and "Underlay failed: boom" in uenv._view.messages[-1]
    assert uenv.state.viewer.style.alpha == 0.75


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
