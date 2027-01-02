"""A scan selection changes only what is drawn over the underlay."""
from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.app.workers import shm
from brkraw_viewer.app.workers.protocol import FullLoadProgress, FullLoadResult, LoadVolumeResult
from test_roi_timecourse import env  # noqa: F401
from test_underlay import COARSE, COARSE_AFF, HI, HI_AFF, _affine, _show, uenv  # noqa: F401


@pytest.fixture
def reply(uenv, monkeypatch):
    """Choose when each real selection gets its result, without allocating shared memory."""
    monkeypatch.setattr(uenv._worker, "submit", lambda request: None)
    monkeypatch.setattr(uenv, "_resolve_cycle_frames", lambda: 1)
    monkeypatch.setattr(uenv.dataset, "reco_entries", lambda sid: [(1, "R1"), (2, "R2")])

    def finish(shape, affine, *, job=None, error=None, preview_frames=None):
        data = np.arange(np.prod(shape), dtype=np.float32).reshape(shape)
        monkeypatch.setattr(shm, "map_shared_array", lambda *args: data)
        uenv._on_volume_result(LoadVolumeResult(
            job_id=job or uenv._viewer_job_id, shm_name=None if error else "array",
            shape=shape, dtype=str(data.dtype), affine=affine.tolist(), error=error,
            slicepacks=2, preview=preview_frames is not None,
            frames=preview_frames or (shape[3] if len(shape) > 3 else 1)))

    return finish


def _place(c):
    row = next(r for r in c.viewer_layer_rows() if r["id"] == UNDERLAY_ROW_ID)
    voxel = tuple(i // n for i, n in zip(c._view.kw["indices"], c._ul_n))
    return row["name"], row["value"], voxel


def _check(c, place, planes):
    assert _place(c) == place
    assert set(c._view.views) == {"xy", "xz", "zy"}
    for name, expected in planes.items():
        np.testing.assert_array_equal(c._view.views[name], expected)


def test_underlay_controls_during_held_failed_and_successful_reads(uenv, reply, monkeypatch):
    c = uenv
    positions = []
    monkeypatch.setattr(c._view, "set_viewer_position", positions.append)
    _show(c)
    c.on_viewer_jump(4, 6, 2)
    place, planes = _place(c), c._view.views
    shape = (10, 8, 4, 2)
    c.action_select_scan(3)

    for stage, loaded in (("held", False), ("failed", False), ("recovered", True)):
        if stage == "failed":
            reply(shape, np.eye(4), error="unreadable")
            assert "unreadable" in c._view.messages[-1]
        elif stage == "recovered":
            c.action_select_scan(4)
            reply(shape, np.eye(4))
        job = c._viewer_job_id
        _check(c, place, planes)
        assert positions[-1]["place"] == "4, 6, 2"
        assert positions[-1]["ready"] is loaded
        assert not positions[-1]["has_zero"]
        c.on_viewer_position_zero()
        if loaded:
            assert c.mosaic_center() == pytest.approx((1.75, 2.75, 0.75))
            c.on_viewer_position_zero()
        else:
            c.on_viewer_mosaic_center_set()
        assert c.mosaic_center() is None

        assert (c.viewer_mosaic_scan() is not None) is loaded
        assert bool(c.viewer_mosaic_tiles("z", [1])) is loaded
        assert (c.viewer_movie_plane("xy") is not None) is loaded
        assert c._view.ranges["frames"] == (2 if loaded else 1)
        assert c._view.ranges["slicepacks"] == (2 if loaded else 1)
        assert c._timecourse_plot.message == (None if loaded else "No data")
        if loaded:
            assert c._timecourse_plot.lines[0] == [0, 1]
        else:
            c.on_viewer_timecourse_click(1)
            c.on_viewer_frame_change(1, immediate=True)
            c.on_viewer_slicepack_change(1)
            assert c.state.viewer.frame_index == c.state.viewer.slicepack_index == 0
            assert c._viewer_job_id == job
        c.on_viewer_roi_set("rect", (0, 3, 0, 1), 2)
        assert (c._roi is not None) is loaded
        # The Colormap card hides Copy range when there is no scan window.
        assert (c.viewer_colormap_info("base") is not None) is loaded
        if loaded:
            c.on_viewer_negative("base", True)
            c.on_viewer_copy_range("base", "+-")
        _check(c, place, planes)

        assert c.on_viewer_tile_step("xy", 1)
        if loaded:
            assert c.viewer_mosaic_scan()[1] == (2, 3, 2)
        else:
            _check(c, place, planes)
        # Slice wheel and slider arrows both send axis changes. A jump must update their indices too.
        c.on_viewer_jump(8, 6, 2)
        assert c._view.ranges["indices"] == (8, 6, 2)
        c.on_viewer_axis_change("z", 3)
        c.on_viewer_axis_change("x", 7)
        assert c._view.ranges["indices"] == c._ul_cursor == (7, 6, 3)
        c.on_viewer_jump(4, 6, 2)
        _check(c, place, planes)

    # The same button clears an existing zero. A late press must leave it alone too.
    c.on_viewer_position_zero()
    c.action_select_scan(5)
    assert positions[-1]["has_zero"] and not positions[-1]["ready"]
    c.on_viewer_position_zero()
    assert c.mosaic_center() == pytest.approx((1.75, 2.75, 0.75))
    _check(c, place, planes)


@pytest.mark.parametrize("visible", [True, False])
def test_scans_and_recos_keep_the_same_three_underlay_planes(uenv, reply, visible):
    c = uenv
    c.dataset._scan_info = {2: {"Protocol": "Anatomy"}}
    _show(c)
    c.on_viewer_jump(4, 6, 2)  # off center, and not the center of a scan voxel
    place, planes = _place(c), {p: a.copy() for p, a in c._view.views.items()}
    c.on_viewer_layer_visible(UNDERLAY_ROW_ID, visible)

    def check():
        # Unchecked, the underlay counts as none: check the box to see that its place was kept.
        if not visible:
            assert c._ul_grid is None
            c.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
        _check(c, place, planes)

    def uncheck():
        if not visible:
            c.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)

    assert place == ("S2 R1 Anatomy", f"{HI[4, 6, 2]:.4g}", (4, 6, 2))
    # A genuine oblique grid even after RAS axis permutation, with an offset and anisotropic spacing.
    turned = np.array([[0.8, -0.9, 0, 0], [0.6, 1.2, 0, -2], [0, 0, 2, 0], [0, 0, 0, 1]])
    for i in range(10):
        c.action_select_scan(3 + i)
        check()  # still loading
        assert not c._view.kw.get("layers")
        uncheck()
        reply((7, 11, 3), turned)
        check()
        assert c.viewer_api.view.crosshair == (4, 2, 0)
        assert c._layer_values()["base"] == "138"
        uncheck()
        c.action_select_reco(2)
        reply((9, 6, 7), _affine(1.2, (-1, 0, -1)))
        check()
        uncheck()
    c.action_select_scan(1)
    reply((10, 8, 4), np.eye(4))
    check()
    assert c.viewer_api.view.crosshair == (2, 3, 1)
    np.testing.assert_array_equal(c._view.views["xy"], HI[:, :, 2].T)


def test_a_single_slice_misses_the_place_until_the_cursor_moves(uenv, reply):
    c = uenv
    _show(c)
    c.on_viewer_jump(4, 6, 6)
    place, planes = _place(c), c._view.views
    c.action_select_scan(3)
    reply((10, 8, 1), np.eye(4))
    _check(c, place, planes)
    for plane, rc in c._view.kw["crosshair"].items():
        assert c._view.kw["layers"][plane][0][1][rc] == 0
    assert "outside" in c._view.value
    assert c._layer_values()["base"] == "outside"
    assert "does not cover" in c._view.status[-1] and "does not cover" in c._view.messages[-1]
    assert c.viewer_mosaic_scan() == ((10, 8, 1), (2, 3, 0))
    c.on_viewer_jump(4, 6, 1)
    assert c._layer_values()["base"] == "19"
    assert "outside" not in c._view.value and "does not cover" not in c._view.status[-1]
    c.action_select_scan(1)
    reply((10, 8, 4), np.eye(4))
    assert c._ul_cursor == (4, 6, 1)


def test_full_load_keeps_coverage_warning_until_selection_changes(uenv, reply):
    c = uenv
    _show(c)
    c.on_viewer_jump(4, 6, 6)
    c.action_select_scan(3)
    reply((10, 8, 1), np.eye(4), preview_frames=4)
    preview = c._viewer_volume
    assert preview is not None and c._layer_values()["base"] == "outside"

    def check_status(text):
        message = c._view.messages[-1]
        assert text in message and "does not cover" in message
        c.on_viewer_zoom_step(120)
        assert c._view.messages[-1] == message
        assert c._viewer_volume is preview and c._in_preview()

    assert c.start_full_load()
    check_status("Full load started")
    c._on_full_load_progress(FullLoadProgress(job_id=c._full_job_id, done=1, total=4))
    check_status("25 %")
    c.cancel_full_load()
    check_status("Cancelling")
    c._on_full_load_result(FullLoadResult(job_id=c._full_job_id, cancelled=True))
    check_status("Full load cancelled")
    assert c.start_full_load()
    c._on_full_load_result(FullLoadResult(job_id=c._full_job_id, error="unreadable"))
    check_status("Full load failed: unreadable")

    c._view.messages.clear()
    c.action_select_reco(2)
    c.action_select_scan(4)
    assert "Selected scan 3 reco 2" in c._view.messages and "Selected scan: 4" in c._view.messages
    assert all("does not cover" not in message for message in c._view.messages)


def _coarse_place(c, reply):
    _show(c, COARSE, COARSE_AFF)
    c.action_select_scan(3)
    reply(COARSE.shape, COARSE_AFF)
    c.on_viewer_jump(1, 1, 0)  # (2.5, 2.5, 0.5) mm on the unsubdivided grid
    assert c._ul_n == (1, 1, 1)
    return _place(c)


@pytest.mark.parametrize("pick", ["mosaic", "api"])
def test_pick_of_a_single_slice_between_render_pixels(uenv, reply, pick):
    c = uenv
    _show(c, COARSE, COARSE_AFF)
    c.on_viewer_jump(1, 1, 3)
    c.action_select_scan(3)
    reply((10, 8, 1), _affine(1, (0, 0, 0.5)))
    _check_outside(c)
    c.set_viewer_window((0, 255))
    if pick == "mosaic":
        assert c.on_viewer_tile_jump("xy", 0, 4, 5)
    else:
        c.viewer_api.view.crosshair = (5, 4, 0)
    assert c.crosshair_position("scanner") == (5, 4, 0.5)
    assert c._ul_cursor_key == (2.25, 1.75, 0)
    assert c._ul_cursor == (5, 4, 1)  # the pixel center itself misses the slice
    assert c._layer_values()["base"] == "44" and "44.000" in c._view.value
    assert "does not cover" not in c._view.status[-1] and "does not cover" not in c._view.messages[-1]
    for plane, rc in c._view.kw["crosshair"].items():
        rgb, alpha = c._view.kw["layers"][plane][0]
        assert alpha[rc] > 0 and rgb[rc][0] == 44


@pytest.mark.parametrize("action, args, expected", [
    ("jump", ("xy", 1, 5, 4), (4, 5, 0.5)),
    ("jump", ("xy", 1, 3, 4), (4, 2.5, 0.5)),
    ("jump", ("xz", 3, 2, 4), (4, 2.5, 2)),
    ("jump", ("zy", 3, 5, 2), (2.5, 5, 2)),
    ("jump", ("xy", 1, 3, 3), (2.5, 2.5, 0.5)),
    ("step", ("xy", 1), (2.5, 2.5, 2)),
    ("step", ("xz", -1), (2.5, 2, 0.5)),
    ("step", ("zy", 1), (4, 2.5, 0.5)),
    ("zoom", (120, "xy", 2, (5, 4)), (4, 5, 0.5)),
])
def test_mosaic_changes_only_moved_axes(uenv, reply, action, args, expected):
    c = uenv
    _coarse_place(c, reply)
    c.action_select_scan(4)
    reply((10, 8, 4), np.eye(4))
    assert c.viewer_mosaic_scan()[1] == (3, 3, 1)
    before = c._ul_cursor_key
    assert getattr(c, "on_viewer_tile_" + action)(*args)
    assert c.crosshair_position("scanner") == expected
    assert c._ul_cursor_key == tuple((v - 0.5) / 2 for v in expected)
    if expected == (2.5, 2.5, 0.5):
        assert c._ul_cursor_key is before


def test_mosaic_step_on_a_turned_underlay_preserves_the_other_raw_axes(uenv, reply):
    c = uenv
    turned = np.array([[0, -2, 0, 6.5], [2, 0, 0, 0.5], [0, 0, 2, 0.5], [0, 0, 0, 1]])
    _show(c, COARSE, turned)
    c.action_select_scan(3)
    reply((8, 10, 4), _affine(1, (0, 0, 0.5)))
    c.viewer_api.view.crosshair = (3, 9, 0)
    assert c._ul_cursor_key == (4.25, 1.75, 0)
    assert c.on_viewer_tile_step("zy", 1)
    assert c._ul_cursor_key == (4.25, 1.25, 0)
    assert c.crosshair_position("scanner") == (4, 9, 0.5)


def _single_slice_above_place(c, reply, smooth=False):
    place = _coarse_place(c, reply)
    c.set_underlay_style(smooth=smooth)
    c.action_select_scan(4)
    reply((10, 8, 1), _affine(1, (0, 0, 1.25)))
    # The new pixel center is z=1 mm, inside [0.75, 1.75). The saved place is below it.
    assert c._ul_n == (2, 2, 2) and c._ul_cursor == (3, 3, 1)
    assert _place(c) == place
    assert c.crosshair_position("scanner") == (2.5, 2.5, 0.5)


def _check_outside(c):
    assert c._layer_values()["base"] == "outside" and "outside" in c._view.value
    assert "does not cover" in c._view.messages[-1] and "does not cover" in c._view.status[-1]
    for plane, rc in c._view.kw["crosshair"].items():
        assert c._view.kw["layers"][plane][0][1][rc] == 0


@pytest.mark.parametrize("smooth", [False, True])
def test_coverage_at_the_saved_point_when_the_render_pixel_moves_inside(uenv, reply, smooth):
    c = uenv
    _single_slice_above_place(c, reply, smooth)
    _check_outside(c)
    c.on_viewer_axis_change("x", 4)  # one underlay slice, leaving the fractional depth alone
    assert c.crosshair_position("scanner") == (5, 2.5, 0.5)
    _check_outside(c)
    c.on_viewer_jump(4, 3, 1)  # the fixed Z slider still reads 1
    assert c.crosshair_position("scanner") == (4, 2.5, 0.5)
    _check_outside(c)
    c.set_position_mode("scanner")
    c.on_viewer_position_entry("z", 1.0)  # deliberate move to z=1 mm within the same pixel
    assert c.crosshair_position("scanner") == (4, 2.5, 1)
    assert c._layer_values()["base"] == "35" and "35.000" in c._view.value
    assert "does not cover" not in c._view.messages[-1] and "does not cover" not in c._view.status[-1]
    for plane, rc in c._view.kw["crosshair"].items():
        assert c._view.kw["layers"][plane][0][1][rc] > 0


@pytest.mark.parametrize("writer, args, expected", [
    # Slider, typed number, step buttons, wheel and arrow keys share the axis callback.
    pytest.param("axis_change", ("x", 6), (6, 2.5, 0.5), id="slider"),
    pytest.param("axis_change", ("y", 0), (2.5, 0, 0.5), id="number"),
    pytest.param("axis_change", ("x", 4), (5, 2.5, 0.5), id="step-button"),
    pytest.param("axis_change", ("y", 2), (2.5, 1, 0.5), id="wheel"),
    pytest.param("axis_change", ("z", 2), (2.5, 2.5, 3), id="arrow-key"),
    # The panel sends the fixed slider too. Zoom supplies only row and column.
    pytest.param("jump", (4, 5, 1), (4, 5, 0.5), id="xy-click"),
    pytest.param("jump", (4, 3, 2), (4, 2.5, 2), id="xz-click"),
    pytest.param("jump", (3, 5, 2), (2.5, 5, 2), id="zy-click"),
    pytest.param("zoom_step", (120, "xy", (5, 4)), (4, 5, 0.5), id="xy-zoom"),
    pytest.param("zoom_step", (120, "xz", (2, 4)), (4, 2.5, 2), id="xz-zoom"),
    pytest.param("zoom_step", (120, "zy", (5, 2)), (2.5, 5, 2), id="zy-zoom"),
    pytest.param("jump", (4, 5, 2), (4, 5, 2), id="jump"),
    pytest.param("position_entry", ("x", 4.0), (4, 2.5, 0.5), id="scanner-mm"),
    pytest.param("axis_change", ("x", 3), (2.5, 2.5, 0.5), id="same-slider"),
    pytest.param("jump", (3, 3, 1), (2.5, 2.5, 0.5), id="same-jump"),
    pytest.param("position_entry", ("z", 0.5), (2.5, 2.5, 0.5), id="same-mm"),
])
def test_only_moved_axes_change_the_saved_underlay_point(uenv, reply, writer, args, expected):
    c = uenv
    _single_slice_above_place(c, reply)
    if writer == "position_entry":
        c.set_position_mode("scanner")
    before = c._ul_cursor_key
    getattr(c, "on_viewer_" + writer)(*args)
    assert c.crosshair_position("scanner") == expected
    assert c._ul_cursor_key == tuple((v - 0.5) / 2 for v in expected)
    if expected == (2.5, 2.5, 0.5):
        assert c._ul_cursor_key is before
    _check_outside(c)


def test_x_step_changes_only_raw_y_on_a_turned_underlay(uenv, reply):
    c = uenv
    turned = np.array([[0, -2, 0, 6.5], [2, 0, 0, 0.5], [0, 0, 2, 0.5], [0, 0, 0, 1]])
    _show(c, COARSE, turned)
    c.action_select_scan(3)
    reply((12, 15, 6), _affine(2 / 3, (0, 0, 0)))
    assert c._ul_n == (3, 3, 3)
    c.on_viewer_jump(5, 5, 0)
    before = c._ul_cursor_key
    assert before == pytest.approx((4 / 3, 5 / 3, -1 / 3))
    c.action_select_scan(4)
    reply((10, 8, 1), _affine(1, (0, 0, 1.25)))
    assert c._ul_cursor == (3, 3, 0)
    c.on_viewer_axis_change("x", 4)
    assert c._ul_cursor_key == (before[0], 0.75, before[2])
    _check_outside(c)


@pytest.mark.parametrize("depth", [1, 2])
def test_the_saved_point_is_inside_even_if_the_pixel_hits_another_voxel_or_misses(uenv, reply, depth):
    c = uenv
    place = _coarse_place(c, reply)
    c.action_select_reco(2)
    reply((10, 8, depth), _affine(1, (0.5, 0.5, 0.25)))
    c.set_viewer_window((0, 255))
    assert _place(c) == place and c.viewer_api.view.crosshair == (2, 2, 0)
    expected = 18 * depth  # array[2, 2, 0], not the render center's [3, 3, 1]
    assert c._layer_values()["base"] == str(expected)
    assert f"{expected}.000" in c._view.value
    for plane, rc in c._view.kw["crosshair"].items():
        rgb, alpha = c._view.kw["layers"][plane][0]
        assert alpha[rc] > 0 and rgb[rc][0] == expected


def test_mosaic_center_uses_the_displayed_crosshair_without_a_saved_place(uenv):
    _show(uenv)
    uenv.on_viewer_jump(4, 6, 2)
    uenv._ul_cursor_key = None  # the displayed grid and crosshair are still available
    uenv.on_viewer_mosaic_center_set()
    assert uenv.mosaic_center() == pytest.approx((1.75, 2.75, 0.75))


def test_mosaic_pick_beyond_the_underlay_belongs_to_the_previous_reco(uenv, reply):
    c = uenv
    _show(c, HI[:, :, :2])
    assert c.on_viewer_tile_jump("xy", 3, 2, 4)
    assert c.viewer_mosaic_scan()[1][2] == 3
    place, planes = _place(c), c._view.views
    c.action_select_reco(2)
    reply((10, 8, 4), np.eye(4))
    _check(c, place, planes)
    assert c.viewer_mosaic_scan()[1][2] == 0  # underlay z=0.25 mm


def test_underlay_draw_failure_stays_visible_through_selection_and_failed_load(uenv, reply, monkeypatch):
    c = uenv
    _show(c)
    place, planes = _place(c), c._view.views
    render = c._underlay_render

    def fail_without_scan(**kwargs):
        if kwargs["data"] is None:
            raise ValueError("broken plane")
        return render(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(c, "_underlay_render", fail_without_scan)
        c._view.messages.clear()
        c.action_select_scan(3)
        error = "Underlay drawing failed: broken plane"
        assert c._view.views == {} and error in c._view.status[-1]
        assert "Loading volume" in c._view.messages[-1] and error in c._view.messages[-1]
        selected = [m for m in c._view.messages if m.startswith("Selected scan")]
        assert len(selected) == 2 and all(error in m for m in selected)
        reply((3, 3, 3), np.eye(4), error="unreadable")
        assert "unreadable" in c._view.messages[-1] and error in c._view.messages[-1]
        patch.setattr(c.dataset, "reco_entries", lambda sid: [] if sid == 4 else [(1, "R1")])
        c.action_select_scan(4)
        assert c._view.views == {} and c.state.dataset.selected_reco_id is None
        assert "Scan 4 has no image." in c._view.messages[-1] and error in c._view.messages[-1]
    c._render_viewer_views()
    _check(c, place, planes)
    assert c._view.messages[-1] == "Scan 4 has no image." and error not in c._view.status[-1]


def test_zoomed_underlay_keeps_its_scale_during_loading_failure_and_success(uenv, reply):
    c = uenv
    _show(c)
    c.on_viewer_zoom_change(2.5)
    place, planes = _place(c), c._view.views

    def scale():
        return {key: c._view.kw[key] for key in (
            "res", "lock_scale", "zoom_scale", "allow_overflow", "overflow_blend")}

    before = scale()
    assert before["lock_scale"] and before["zoom_scale"] == 2.5
    assert before["allow_overflow"] and before["overflow_blend"] == pytest.approx(0.4)
    for scan, error in ((3, "unreadable"), (4, None)):
        c.action_select_scan(scan)
        _check(c, place, planes)
        assert scale() == before
        reply((7, 11, 3), np.eye(4), error=error)
        _check(c, place, planes)
        assert scale() == before


def test_missing_image_keeps_the_underlay_and_reports_the_scan(uenv, reply, monkeypatch):
    c = uenv
    _show(c)
    place, planes = _place(c), c._view.views
    c.action_select_scan(3)
    reply((), np.eye(4), error="No data returned")
    assert c._view.messages[-1] == "Scan 3 has no image."
    _check(c, place, planes)
    reco = c.state.dataset.path / "4" / "pdata" / "1"
    reco.mkdir(parents=True)
    c.action_select_scan(4)
    reply((), np.eye(4), error="'NoneType' object has no attribute 'read'")
    assert c._view.messages[-1] == "Scan 4 has no image."
    _check(c, place, planes)
    (reco / "2dseq").write_bytes(b"short")
    c.action_select_scan(4)
    reply((), np.eye(4), error="2dseq size mismatch")
    assert "2dseq size mismatch" in c._view.messages[-1]
    _check(c, place, planes)
    monkeypatch.setattr(c.dataset, "reco_entries", lambda sid: [] if sid == 5 else [(1, "R1")])
    c.action_select_scan(5)
    assert c._view.messages[-1] == "Scan 5 has no image."
    _check(c, place, planes)


def test_fast_selection_failure_pack_and_full_load_keep_subvoxel_place(uenv, reply, monkeypatch):
    c = uenv
    _show(c, COARSE, COARSE_AFF)
    c.on_viewer_jump(2, 5, 1)
    place, planes = _place(c), c._view.views
    c.action_select_scan(3)
    old = c._viewer_job_id
    c.action_select_scan(4)
    released = []
    monkeypatch.setattr("brkraw_viewer.app.controller.viewer.release_shared_array", released.append)
    reply((3, 3, 3), np.eye(4), job=old)
    assert released == ["array"] and c._viewer_volume is None
    reply((3, 3, 3), np.eye(4), error="unreadable")
    assert "unreadable" in c._view.messages[-1]
    _check(c, place, planes)
    c.action_select_scan(5)
    reply((6, 7, 4), COARSE_AFF)
    assert c._ul_n == (1, 1, 1) and _place(c) == place
    c.on_viewer_slicepack_change(1)
    reply((10, 8, 4), np.eye(4))
    _check(c, place, planes)
    assert c._ul_cursor == (2, 5, 1)
    c._request_full_viewer_volume()
    reply((10, 8, 4, 3), np.eye(4))
    _check(c, place, planes)


def test_no_underlay_centers_the_new_scan(uenv, reply):
    uenv.on_viewer_jump(1, 1, 1)
    uenv.action_select_scan(3)
    reply((7, 10, 5), np.eye(4))
    assert uenv.viewer_api.view.crosshair == (3, 5, 2)


@pytest.mark.parametrize("underlay_first", [True, False])
def test_a_space_change_follows_the_same_raw_underlay_voxel(uenv, reply, underlay_first):
    c = uenv
    _show(c, np.arange(HI.size, dtype=np.float32).reshape(HI.shape), HI_AFF)
    c.on_viewer_jump(4, 6, 2)
    name, value, _ = _place(c)
    turn = np.array([[0, -1, 0, 7], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
    c.on_viewer_space_change("subject_ras")
    jobs = [(c._ul_job, HI.shape, turn @ HI_AFF), (c._viewer_job_id, (10, 8, 4), turn)]
    for job, shape, affine in jobs if underlay_first else reversed(jobs):
        reply(shape, affine, job=job)
    # RAS display now has raw y reversed on x and raw x on y.
    assert _place(c) == (name, value, (9, 4, 2))
    assert c.viewer_api.view.crosshair == (4, 2, 1)
