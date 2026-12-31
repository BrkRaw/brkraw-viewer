"""Draw on uses native image grids. Pointer coordinates belong to the rendered slice or tile."""
from __future__ import annotations

import json

import numpy as np
import pytest
from PIL import Image

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.app.controller.viewer import _same_paint_grid
from brkraw_viewer.core.resample import Grid, sample_slice
from brkraw_viewer.ui.components.viewport import ViewportCanvas
from test_keep_store_rois import _document, _open, _poll, _work, make  # noqa: F401  (fixture)
from test_underlay import COARSE, COARSE_AFF, HI, HI_AFF, _affine, _show, env, uenv  # noqa: F401
from test_underlay_place import _coarse_place, reply  # noqa: F401


def _turned():
    c, s = np.cos(0.24), np.sin(0.24)
    turn = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    affine = HI_AFF.copy()
    affine[:3, :3] = turn * 0.5
    affine[:3, 3] = [4.17, 3.08, 1.38] - affine[:3, :3] @ [9, 7, 3]
    return affine


def _options(ctrl):
    return dict(ctrl.viewer_paint_state()["draw_options"])


def _dab(ctrl, plane="xy", row=6, col=8, **kwargs):
    assert ctrl.on_viewer_paint_press(plane, row, col, "paint", 1, **kwargs)
    ctrl.on_viewer_paint_release()


@pytest.mark.parametrize("plane,rc,xyz", [
    ("xy", (5, 11), (11, 5, 3)),
    ("xz", (4, 11), (11, 7, 4)),
    ("zy", (5, 4), (9, 5, 4)),
])
@pytest.mark.parametrize("image", ["base", UNDERLAY_ROW_ID])
@pytest.mark.parametrize("affine", [HI_AFF, _turned()], ids=["offset", "turned"])
def test_pointer_hits_the_rendered_voxel(uenv, plane, rc, xyz, image, affine):
    _show(uenv, HI, affine)
    uenv.on_viewer_jump(9, 7, 3)
    assert uenv.viewer_paint_state()["draw_on"] == "base"
    uenv.on_viewer_paint_draw_on(image)
    lid = uenv.on_viewer_paint_new_layer()
    label = uenv._layers.get(lid)
    assert label.shape == (HI.shape if image == UNDERLAY_ROW_ID else (10, 8, 4))
    np.testing.assert_allclose(label.affine, affine if image == UNDERLAY_ROW_ID else np.eye(4))
    world = affine @ np.array([*xyz, 1])
    expected = np.floor(np.linalg.solve(label.affine, world)[:3] + 0.5).astype(int)
    _dab(uenv, plane, *rc)
    np.testing.assert_array_equal(np.argwhere(uenv._layer_data[lid]), [expected])
    assert uenv._view.kw["layers"][plane][-1][1][rc] > 0
    assert uenv.on_viewer_paint_undo()
    assert not uenv._layer_data[lid].any()


@pytest.mark.parametrize("plane,axis", [("xy", 2), ("xz", 1), ("zy", 0)])
@pytest.mark.parametrize("mode", ["paint", "erase", "fill"])
def test_paint_uses_the_displayed_slice_after_subdivision_changes(uenv, reply, plane, axis, mode):
    _coarse_place(uenv, reply)
    uenv.action_select_reco(2)
    reply((10, 8, 2), _affine(1, (0.5, 0.5, 0.25)))
    # The saved place maps to scan voxel (2, 2, 0), the displayed pixel to (3, 3, 1).
    assert uenv.viewer_api.view.crosshair == (2, 2, 0)
    assert uenv._view.kw["indices"] == (3, 3, 1)
    mask = uenv._layer_data[uenv.on_viewer_paint_new_layer()]
    if mode == "erase":
        mask.fill(1)
    before = mask.copy()
    # Away from the crosshair, the entire plane samples the displayed pixel centers.
    if uenv.on_viewer_paint_press(plane, 1, 1, mode, 1):
        uenv.on_viewer_paint_release()
    changed = np.nonzero(mask != before)
    assert len(changed[axis]) == (mask.size // mask.shape[axis] if mode == "fill" else 1)
    assert np.all(changed[axis] == (3, 3, 1)[axis])


def _turned_region(ctrl, monkeypatch, plane, mosaic):
    """Render flat voxel IDs so every pixel identifies the label voxel it displays."""
    _show(ctrl, HI, _turned())
    ctrl.on_viewer_jump(9, 7, 3)
    axis = {"xy": 2, "xz": 1, "zy": 0}[plane]
    if mosaic:
        # Tiles follow the scan. A label on the underlay crosses slices here.
        monkeypatch.setattr(ctrl, "_mosaic_shown", lambda: True)
        ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
        index = 1
        assert ctrl.on_viewer_tile_jump(plane, index)
        grid = ctrl._tile_grid(axis)[0]
    else:
        grid, index = ctrl._ul_grid, ctrl._ul_cursor[axis]
    lid = ctrl.on_viewer_paint_new_layer()
    mask = ctrl._layer_data[lid]
    matrix = np.linalg.solve(ctrl._layers.get(lid).affine, grid.affine)
    ids = sample_slice(np.arange(mask.size).reshape(mask.shape), matrix, grid.shape, axis, index,
                       interpolation="nearest", fill=-1)
    return mask, ids if plane == "zy" else ids.T


def test_click_on_reduced_turned_underlay_paints_the_displayed_voxel(uenv, monkeypatch):
    mask, ids = _turned_region(uenv, monkeypatch, "xy", False)
    h, w = ids.shape
    tw, th = w // 2, h // 2
    picture = Image.fromarray(np.flipud(ids).astype(np.int32)).resize((tw, th), Image.Resampling.NEAREST)
    view = ViewportCanvas.__new__(ViewportCanvas)
    view._render_state = (h, w, 0, 0, tw, th)
    x, y = 5, 2
    expected = picture.getpixel((x, y))
    assert expected >= 0
    _dab(uenv, "xy", *view.canvas_to_image(x, y))
    np.testing.assert_array_equal(np.flatnonzero(mask), [expected])
    assert uenv.on_viewer_paint_undo() and not mask.any()


@pytest.mark.parametrize("plane,mosaic", [("xy", False), ("xz", False), ("zy", False), ("xy", True)])
@pytest.mark.parametrize("erase", [False, True])
def test_turned_lasso_changes_only_voxels_shown_inside(uenv, monkeypatch, plane, mosaic, erase):
    mask, ids = _turned_region(uenv, monkeypatch, plane, mosaic)
    mask.fill(7 if erase else 0)
    before = mask.copy()
    bottom, right = ids.shape[0] - 3, ids.shape[1] - 3
    points = [(2, 2), (2, right), (bottom, right), (bottom, 2)]
    inside = ids[2:bottom + 1, 2:right + 1]
    expected = before.copy()
    expected.flat[inside[inside >= 0]] = 0 if erase else 1
    changed = expected != before
    axis = {"xy": 2, "xz": 1, "zy": 0}[plane]
    assert np.unique(np.nonzero(changed)[axis]).size > 1
    threshold = (-2, -1) if erase else None  # ignored for erase
    assert uenv.on_viewer_paint_polygon(plane, points, erase, threshold=threshold) == changed.sum()
    np.testing.assert_array_equal(mask, expected)
    assert uenv.on_viewer_paint_undo()
    np.testing.assert_array_equal(mask, before)


def test_turned_threshold_filters_lasso_and_refuses_an_out_of_range_seed(uenv, monkeypatch):
    mask, ids = _turned_region(uenv, monkeypatch, "xy", False)
    values = np.indices(mask.shape)[2]
    source = uenv._add_array_layer(values, np.eye(4), name="slice number")
    threshold = (2, 2, source)
    assert values.flat[ids[7, 9]] == 1
    assert not uenv.on_viewer_paint_press("xy", 7, 9, "fill", 1, threshold=threshold)
    assert "outside Low to High" in uenv._view.status_text()
    assert not mask.any() and not uenv.on_viewer_paint_undo()
    points = [(4, 5), (4, 14), (12, 14), (12, 5)]
    inside = ids[4:13, 5:15]
    expected = np.zeros_like(mask)
    expected.flat[inside[inside >= 0]] = 1
    expected[values != 2] = 0
    assert uenv.on_viewer_paint_polygon("xy", points, threshold=threshold) == expected.sum() > 0
    np.testing.assert_array_equal(mask, expected)
    assert uenv.on_viewer_paint_undo() and not mask.any()


@pytest.mark.parametrize("mosaic", [False, True])
@pytest.mark.parametrize("barrier", ["label", "threshold", "erase"])
def test_turned_flood_stops_at_the_wall_on_screen(uenv, monkeypatch, mosaic, barrier):
    mask, ids = _turned_region(uenv, monkeypatch, "xy", mosaic)
    wall = mask.shape[0] // 2
    erase = barrier == "erase"
    mask.fill(7 if erase else 0)
    threshold = (-2, -1) if erase else None
    if barrier == "threshold":
        values = np.zeros_like(mask)
        values[wall] = 1
        label = uenv._layers.get(uenv.viewer_selected_layer())
        source = uenv._add_array_layer(values, label.affine, name="wall")
        threshold = (0, 0, source)
    else:
        mask[wall] = 3
    before = mask.copy()
    # The wall runs from top to bottom across the tilted cut. The other side
    # holds the seed value as well. Nothing outside the label may join them.
    shown = np.zeros_like(mask, dtype=bool)
    shown.flat[ids[ids >= 0]] = True
    assert shown[wall + 1:].any()
    shown[wall:] = False
    assert np.unique(np.nonzero(shown)[2]).size > 1
    expected = before.copy()
    expected[shown] = 0 if erase else 1
    mode = "fill_erase" if erase else "fill"
    assert not uenv.on_viewer_paint_press("xy", 7, 6, mode, 1, threshold=threshold)
    np.testing.assert_array_equal(mask, expected)
    assert uenv.on_viewer_paint_undo()
    np.testing.assert_array_equal(mask, before)


@pytest.mark.parametrize("tool", ["lasso", "fill"])
def test_finer_label_has_no_holes_between_turned_pixels(uenv, tool):
    _show(uenv, HI, _turned())
    uenv.on_viewer_jump(9, 7, 3)
    # Three label voxels per pixel. On display slice 3, label z = 1 + label y / 5.
    to_label = np.diag([3., 3., 3., 1.])
    to_label[2, 1], to_label[2, 3] = 0.6, -8
    mask = np.zeros((58, 46, 12), dtype=np.uint8)
    lid = uenv._add_array_layer(mask, _turned() @ np.linalg.inv(to_label), name="fine", kind="label", editable=True)
    uenv.select_layer(lid)
    if tool == "lasso":
        assert uenv.on_viewer_paint_polygon("xy", [(3, 4), (3, 14), (11, 14), (11, 4)])
        assert not mask[:12].any() and not mask[43:].any()
    else:
        assert not uenv.on_viewer_paint_press("xy", 7, 9, "fill", 1)
    y = np.arange(9, 34)
    assert mask[12:43, y, np.floor(1.5 + y / 5).astype(int)].all()
    assert uenv.on_viewer_paint_undo() and not mask.any()


def test_draw_on_lists_only_scan_and_checked_underlay_with_native_sizes(uenv):
    _show(uenv, COARSE, COARSE_AFF)
    assert uenv._ul_grid.shape != COARSE.shape
    other = uenv._add_array_layer(HI, np.diag([0.1, 0.1, 0.5, 1]), name="thin")
    moved = uenv._add_array_layer(HI, HI_AFF, name="moved")
    shift = np.eye(4)
    shift[0, 3] = 1
    uenv.viewer_api.registration.set_transform(moved, shift)
    options = _options(uenv)
    assert list(options) == ["base", UNDERLAY_ROW_ID]
    assert options["base"].endswith("(1 mm)")
    assert options[UNDERLAY_ROW_ID].startswith("Underlay: ") and options[UNDERLAY_ROW_ID].endswith("(2 mm)")
    assert other in dict(uenv.viewer_paint_sources())
    for image in (other, moved):
        with pytest.raises(ValueError):
            uenv.on_viewer_paint_draw_on(image)
        uenv.on_viewer_layer_select(image)
        assert uenv.viewer_paint_state()["draw_on"] == "base"
    uenv.on_viewer_layer_select(UNDERLAY_ROW_ID)
    lid = uenv.on_viewer_paint_new_layer()
    assert uenv._layer_data[lid].shape == COARSE.shape
    np.testing.assert_array_equal(uenv._layers.get(lid).affine, COARSE_AFF)
    _dab(uenv, row=4, col=6)
    assert uenv._layer_data[lid][3, 2, uenv._ul_cursor[2] // 2] == 1
    uenv.on_viewer_layer_select("base")
    _show(uenv, HI, np.diag([0.1, 0.1, 0.5, 1]))
    assert _options(uenv)[UNDERLAY_ROW_ID].endswith("(0.1 x 0.1 x 0.5 mm)")


def test_label_grid_matches_every_corner_in_label_voxels_and_space(uenv):
    _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = uenv.on_viewer_paint_new_layer()
    label = uenv._layers.get(lid)
    near = HI_AFF.copy()
    near[0, 3] += 0.005  # exactly one hundredth of a voxel
    _show(uenv, HI, near)
    assert set(_options(uenv)) == {UNDERLAY_ROW_ID}
    drift = HI_AFF.copy()
    drift[1, 0] += 0.0003  # small step but the far corner is over the limit
    for data, affine in ((HI, drift), (HI[:-1], HI_AFF)):
        _show(uenv, data, affine)
        assert uenv.viewer_paint_state()["draw_on"] is None
        with pytest.raises(ValueError):
            uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    _show(uenv, HI, near)
    np.testing.assert_array_equal(label.affine, HI_AFF)
    assert not _same_paint_grid(Grid(HI.shape, HI_AFF, "scanner"), Grid(HI.shape, HI_AFF, "subject_ras"))
    uenv.on_viewer_layer_select("base")
    uenv.select_layer(lid)
    assert uenv.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID


def test_empty_tool_label_can_switch_grids_until_painted(uenv):
    _show(uenv)
    uenv._add_array_layer(HI, HI_AFF, name="other")
    lid = uenv.on_viewer_paint_new_layer()
    assert set(_options(uenv)) == {"base"}  # an explicit new label already owns its grid
    uenv.on_viewer_paint_auto_layer(lid)
    choices = {"base", UNDERLAY_ROW_ID}
    assert set(_options(uenv)) == choices
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = uenv.viewer_selected_layer()
    label = uenv._layers.get(lid)
    data = uenv._layer_data[lid]
    assert label.shape == data.shape == HI.shape and label.nbytes == data.nbytes
    np.testing.assert_array_equal(label.affine, HI_AFF)
    assert not data.any() and not uenv.on_viewer_paint_undo()
    assert uenv.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID
    assert uenv._layer_data[lid] is data and set(_options(uenv)) == choices
    _dab(uenv)
    assert data[8, 6, uenv._ul_cursor[2]] == 1
    assert set(_options(uenv)) == {UNDERLAY_ROW_ID}
    with pytest.raises(ValueError):
        uenv.on_viewer_paint_draw_on("base")
    assert uenv.on_viewer_paint_undo() and not data.any()
    assert set(_options(uenv)) == {UNDERLAY_ROW_ID}
    assert not uenv.on_viewer_paint_undo()


def test_grid_change_preserves_color_undo_and_a_cancelled_stroke_does_not_lock_it(uenv):
    _show(uenv)
    lid = uenv.on_viewer_paint_new_layer()
    uenv.on_viewer_paint_auto_layer(lid)
    uenv.add_label_index(lid)
    before = uenv.label_table(lid)
    uenv.on_viewer_apply_label_colors(lid, ["#010203"])
    assert uenv.on_viewer_paint_press("xy", 6, 8, "paint", 1)
    uenv.on_viewer_paint_cancel()
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    data = uenv._layer_data[lid]
    assert data.shape == HI.shape and not data.any()
    assert uenv.label_table(lid)[1]["rgb"] == (1, 2, 3)
    _dab(uenv)
    assert data.sum() == 1
    assert uenv.on_viewer_paint_undo() and not data.any()
    assert uenv.on_viewer_paint_undo() and uenv.label_table(lid) == before
    assert not uenv.on_viewer_paint_undo()


def test_another_grid_starts_fresh_and_api_selection_returns_to_the_label(uenv):
    _show(uenv)
    older = uenv.on_viewer_paint_new_layer()
    uenv.on_viewer_layer_select(UNDERLAY_ROW_ID)
    first = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    before = uenv._layer_data[first].copy()
    assert before.any()
    uenv.on_viewer_layer_select("base")
    assert uenv.viewer_selected_layer() is None
    assert set(_options(uenv)) == {"base", UNDERLAY_ROW_ID}
    assert uenv.viewer_paint_state()["draw_on"] == "base"
    assert not uenv.on_viewer_paint_resume()
    _dab(uenv, row=4, col=6)
    second = uenv.viewer_selected_layer()
    assert second not in (first, older) and uenv.viewer_paint_state()["draw_on"] == "base"
    assert uenv._layer_data[second].shape == (10, 8, 4)
    assert np.count_nonzero(uenv._layer_data[second]) == 1
    assert uenv.on_viewer_paint_undo() and not uenv._layer_data[second].any()
    np.testing.assert_array_equal(uenv._layer_data[first], before)
    uenv.select_layer(first)
    assert uenv.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID
    assert set(_options(uenv)) == {UNDERLAY_ROW_ID}
    _dab(uenv, row=4, col=6)
    assert np.count_nonzero(uenv._layer_data[first]) == 2


@pytest.mark.parametrize("clicks", [1, 2, 3])
@pytest.mark.parametrize("source,destination,way", [
    (UNDERLAY_ROW_ID, "base", "row"),
    ("base", UNDERLAY_ROW_ID, "row"),
    (UNDERLAY_ROW_ID, "base", "row_then_list"),
    ("base", UNDERLAY_ROW_ID, "row_then_list"),
    (UNDERLAY_ROW_ID, "base", "api"),
])
def test_repeated_image_selection_on_another_grid_starts_fresh(uenv, source, destination, clicks, way):
    _show(uenv)
    uenv.on_viewer_layer_select(source)
    first = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    uenv.on_viewer_layer_select(destination)
    second = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    before = {lid: uenv._layer_data[lid].copy() for lid in (first, second)}

    uenv.on_viewer_layer_select(first)
    choose = uenv.select_layer if way == "api" else uenv.on_viewer_layer_select
    choose(destination)
    if way == "row_then_list":
        choose = uenv.on_viewer_paint_draw_on
    for _ in range(clicks - 1):
        choose(destination)
    assert uenv.viewer_paint_state()["draw_on"] == destination
    assert not uenv.on_viewer_paint_resume()
    _dab(uenv, row=4, col=6)
    fresh = uenv.viewer_selected_layer()
    assert fresh not in before
    assert uenv._layer_data[fresh].shape == before[second].shape
    assert np.count_nonzero(uenv._layer_data[fresh]) == 1
    for lid, data in before.items():
        np.testing.assert_array_equal(uenv._layer_data[lid], data)


@pytest.mark.parametrize("last_on_scan", [True, False])
def test_no_selection_resumes_last_painted_or_another_label_on_draw_on(uenv, last_on_scan):
    _show(uenv)
    first = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    newer = uenv.on_viewer_paint_new_layer()
    if not last_on_scan:
        uenv.on_viewer_layer_select(UNDERLAY_ROW_ID)
        uenv.on_viewer_paint_new_layer()
        _dab(uenv)
        uenv.select_layer(newer)  # Draw on is the scan again
    ids = uenv._layers.ids()
    uenv.select_layer(None)
    assert uenv.viewer_paint_state()["draw_on"] == "base"
    assert uenv.on_viewer_paint_resume()
    expected = first if last_on_scan else newer
    assert uenv.viewer_selected_layer() == expected and uenv._layers.ids() == ids
    _dab(uenv, row=4, col=6)
    assert uenv._layer_data[expected].sum() == (2 if last_on_scan else 1)


def test_read_only_label_limits_choices_without_becoming_editable(uenv):
    _show(uenv)
    lid = uenv._add_array_layer(np.zeros(HI.shape, np.uint8), HI_AFF, name="atlas", kind="label")
    uenv.on_viewer_layer_select(lid)
    assert not uenv.viewer_paint_state()["target"]
    assert set(_options(uenv)) == {UNDERLAY_ROW_ID}
    assert not uenv.on_viewer_paint_press("xy", 6, 8, "paint", 1)


@pytest.mark.parametrize("kind", ["image", "label"])
def test_api_selection_of_a_noneditable_layer_clears_the_paint_target(uenv, kind):
    grid = uenv._display_grid()
    overlay = uenv._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name="overlay", kind=kind)
    label = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    uenv.select_layer(overlay)
    state = uenv.viewer_paint_state()
    assert uenv.viewer_selected_layer() == overlay
    assert not state["enabled"] and not state["target"] and state["layer"] is None
    uenv.select_layer(label)
    assert uenv.viewer_paint_state()["target"]


def test_scan_highlight_redraws_only_when_the_paint_selection_changes(uenv, monkeypatch):
    label = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    selections = []
    monkeypatch.setattr(uenv, "_render_viewer_views", lambda: selections.append(uenv.viewer_selected_layer()))

    def highlight():
        uenv.on_viewer_layer_select("base")

    uenv._highlight_scan_after_paint(highlight, scan_changed=False)
    assert selections == [None]
    assert uenv.viewer_paint_state()["layer"] == label
    uenv._highlight_scan_after_paint(highlight, scan_changed=False)
    assert selections == [None]


def test_api_selection_of_extension_label_sets_draw_on(uenv):
    _show(uenv)
    grid = uenv._display_grid()
    extension = uenv.layers_api.add_overlay(np.zeros(grid.shape, np.uint8), grid.affine,
                                            name="extension", kind="label", editable=True)
    uenv.on_viewer_layer_select(UNDERLAY_ROW_ID)
    uenv.select_layer(extension)
    assert uenv.viewer_paint_state()["draw_on"] == "base" and set(_options(uenv)) == {"base"}
    _dab(uenv)
    assert uenv._layer_data[extension].sum() == 1


@pytest.mark.parametrize("same_grid", [True, False])
@pytest.mark.parametrize("resume", [True, False])
def test_image_row_on_the_labels_grid_continues_that_label(uenv, same_grid, resume):
    if same_grid:
        _show(uenv, np.ones((10, 8, 4), np.float32), np.eye(4))
    else:
        _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    data = uenv._layer_data[lid]
    before = data.copy()
    row = "base" if same_grid else UNDERLAY_ROW_ID
    uenv.on_viewer_layer_select(row)
    assert uenv.viewer_selected_layer() is None
    assert uenv.viewer_paint_state()["draw_on"] == row
    if resume:
        assert uenv.on_viewer_paint_resume()
    _dab(uenv, row=4, col=6)
    assert uenv.viewer_selected_layer() == lid and data.sum() == 2
    assert uenv.viewer_paint_state()["draw_on"] == row
    assert uenv.on_viewer_paint_undo()
    np.testing.assert_array_equal(data, before)


@pytest.mark.parametrize("match", ["scan", "underlay", "neither"])
def test_other_scan_keeps_label_and_resumes_only_on_a_matching_grid(uenv, match):
    lid = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    before = uenv._layer_data[lid].copy()
    if match == "underlay":
        _show(uenv, np.ones(before.shape, np.float32), np.eye(4))
    uenv.state.dataset.selected_scan_id = 3
    if match != "scan":
        uenv._viewer_raw_affine = np.diag([1.25, 1., 1., 1.])
    uenv._render_viewer_views()
    assert uenv.viewer_paint_state()["draw_on"] == (UNDERLAY_ROW_ID if match == "underlay" else "base")
    assert uenv.on_viewer_paint_resume() == (match != "neither")
    _dab(uenv, row=4, col=6)
    current = uenv.viewer_selected_layer()
    if match == "neither":
        assert current != lid and uenv._layer_data[current].sum() == 1
        np.testing.assert_array_equal(uenv._layers.get(current).affine, uenv._display_grid().affine)
        np.testing.assert_array_equal(uenv._layer_data[lid], before)
    else:
        assert current == lid and uenv._layer_data[lid].sum() == 2


@pytest.mark.parametrize("keep_selected", [True, False])
def test_scan_change_keeps_the_selected_underlay_label_or_a_fresh_scan_choice(uenv, keep_selected):
    _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    a = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    uenv.on_viewer_layer_select("base")
    b = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    before = {lid: uenv._layer_data[lid].copy() for lid in (a, b)}
    uenv.select_layer(a)
    if not keep_selected:
        uenv.on_viewer_layer_select("base")  # a different grid from A, so start fresh
    uenv.state.dataset.selected_scan_id = 3
    uenv._render_viewer_views()
    assert uenv.viewer_paint_state()["layer"] == (a if keep_selected else None)
    assert uenv.on_viewer_paint_resume() == keep_selected
    _dab(uenv, row=4, col=6)
    current = uenv.viewer_selected_layer()
    np.testing.assert_array_equal(uenv._layer_data[b], before[b])
    if keep_selected:
        assert current == a and uenv._layer_data[a].sum() == 2
    else:
        assert current not in before and uenv._layer_data[current].sum() == 1
        np.testing.assert_array_equal(uenv._layer_data[a], before[a])
        np.testing.assert_array_equal(uenv._layers.get(current).affine, uenv._display_grid().affine)


@pytest.mark.parametrize("change", ["unchecked", "removed", "replaced"])
@pytest.mark.parametrize("source", ["tool", "api_before_underlay"])
def test_missing_underlay_stops_painting_until_the_grid_returns(uenv, change, source):
    if source == "api_before_underlay":
        mask = np.zeros(HI.shape, np.uint8)
        lid = uenv._add_array_layer(mask, HI_AFF, name="extension", kind="label", editable=True)
        uenv.select_layer(lid)
        assert uenv.viewer_paint_state()["draw_on"] is None
        _show(uenv)
        assert uenv.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID
    else:
        _show(uenv)
        uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
        lid = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    before = uenv._layer_data[lid].copy()
    assert before.sum() == 1
    uenv._add_array_layer(HI, HI_AFF, name="matching image layer")
    if change == "unchecked":
        uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
        assert UNDERLAY_ROW_ID not in dict(uenv.viewer_paint_sources())
    elif change == "removed":
        uenv.clear_underlay()
    else:
        _show(uenv, COARSE, COARSE_AFF)
    state = uenv.viewer_paint_state()
    assert state["layer"] == lid and not state["target"] and state["draw_on"] is None
    assert "0.5 mm" in state["paint_reason"]
    assert not uenv.on_viewer_paint_resume()
    with pytest.raises(ValueError, match="Choose the scan"):
        uenv.on_viewer_paint_new_layer()
    assert not uenv.on_viewer_paint_press("xy", 2, 3, "paint", 1)
    assert "0.5 mm" in uenv._view.status_text()
    assert not uenv.on_viewer_paint_polygon("xy", [(1, 1), (1, 4), (4, 4)])
    np.testing.assert_array_equal(uenv._layer_data[lid], before)
    if change == "unchecked":
        uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
    else:
        _show(uenv)
    assert uenv.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID
    assert uenv.viewer_paint_state()["target"]
    _dab(uenv, row=4, col=6)
    assert uenv.viewer_selected_layer() == lid and uenv._layer_data[lid].sum() == 2


def test_highlighting_the_unchecked_row_does_not_change_the_label_to_resume(uenv):
    _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    uenv.on_viewer_layer_select(UNDERLAY_ROW_ID)
    assert set(_options(uenv)) == {"base"} and not uenv.on_viewer_paint_resume()
    uenv.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
    assert uenv.on_viewer_paint_resume() and uenv.viewer_selected_layer() == lid
    assert uenv.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID


def test_replacing_the_selected_underlay_does_not_request_a_new_label(uenv):
    _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = uenv.on_viewer_paint_new_layer()
    _dab(uenv)
    uenv.on_viewer_layer_select(UNDERLAY_ROW_ID)
    ids = uenv._layers.ids()
    _show(uenv, COARSE, COARSE_AFF)
    assert "0.5 mm" in uenv.viewer_paint_state()["paint_reason"]
    assert not uenv.on_viewer_paint_press("xy", 2, 3, "paint", 1)
    assert uenv._layers.ids() == ids and uenv._layer_data[lid].sum() == 1
    _show(uenv)
    _dab(uenv, row=4, col=6)
    assert uenv.viewer_selected_layer() == lid and uenv._layer_data[lid].sum() == 2


def test_3d_threshold_and_drag_on_the_underlay(uenv):
    _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    mask = uenv._layer_data[uenv.on_viewer_paint_new_layer()]
    uenv.on_viewer_jump(8, 6, 2)
    region = np.s_[7:10, 5:8, 1:4]
    assert uenv.viewer_threshold_pick(UNDERLAY_ROW_ID) == (HI[region].min(), HI[region].max())
    assert uenv.on_viewer_paint_press("xy", 6, 8, "paint", 3, "square", three_d=True,
                                      threshold=(1, 50, UNDERLAY_ROW_ID))
    uenv.on_viewer_paint_release()
    expected = np.zeros_like(mask)
    expected[region] = HI[region] <= 50
    assert 0 < expected.sum() < 27
    np.testing.assert_array_equal(mask, expected)
    assert uenv.on_viewer_paint_undo()
    assert uenv.on_viewer_paint_press("xy", 6, 8, "paint", 1)
    uenv.on_viewer_paint_move("xy", 6, 14)
    uenv.on_viewer_paint_release()
    assert mask[8:15, 6, 2].all() and mask.sum() == 7


@pytest.mark.parametrize("image", ["base", UNDERLAY_ROW_ID])
def test_mosaic_uses_the_tile_pixels_and_the_selected_scan_slice(uenv, monkeypatch, image):
    _show(uenv)
    monkeypatch.setattr(uenv, "_mosaic_shown", lambda: True)
    uenv.on_viewer_paint_draw_on(image)
    lid = uenv.on_viewer_paint_new_layer()
    assert uenv.on_viewer_tile_jump("xy", 1)
    _dab(uenv, row=6, col=8)
    expected = (4, 3, 1) if image == "base" else (8, 6, 3)
    np.testing.assert_array_equal(np.argwhere(uenv._layer_data[lid]), [expected])
    tile = uenv.viewer_mosaic_tiles("z", [1])[0]
    assert tile["layers"][-1][1][6, 8] > 0


@pytest.mark.parametrize("affine", [HI_AFF, _turned()])
@pytest.mark.parametrize("shape", ["disc", "square"])
def test_preview_matches_the_rendered_stamp(uenv, affine, shape):
    _show(uenv, HI, affine)
    uenv.on_viewer_jump(9, 7, 3)
    uenv.on_viewer_paint_new_layer()
    preview = np.zeros(uenv._view.views["xy"].shape, bool)
    y, x, patch = uenv.viewer_paint_preview("xy", 6, 8, 3, shape, False, *map(np.arange, preview.shape))
    preview[y:y + len(patch), x:x + patch.shape[1]] = patch
    assert uenv.on_viewer_paint_press("xy", 6, 8, "paint", 3, shape)
    uenv.on_viewer_paint_release()
    assert preview[6, 8]
    np.testing.assert_array_equal(preview, uenv._view.kw["layers"]["xy"][-1][1] > 0)


def test_matching_grid_preview_at_fractional_zoom_covers_exactly_the_painted_pixels(uenv):
    _show(uenv)
    uenv.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    uenv.on_viewer_paint_new_layer()
    h, w = uenv._view.views["xy"].shape
    tw, th = 32, 26
    assert w == 20
    view = ViewportCanvas.__new__(ViewportCanvas)
    view._render_state = (h, w, 0, 0, tw, th)
    rows = np.array([view.canvas_to_image(0, y)[0] for y in range(th)])
    cols = np.array([view.canvas_to_image(x, 0)[1] for x in range(tw)])
    # Column 1 occupies just pixel 2. Rounding its width separately would also cover pixel 3.
    row, col = view.canvas_to_image(2, 12)
    assert col == 1
    y, x, patch = uenv.viewer_paint_preview("xy", row, col, 1, "disc", False, rows, cols)
    preview = np.zeros((th, tw), bool)
    preview[y:y + patch.shape[0], x:x + patch.shape[1]] = patch
    _dab(uenv, "xy", row, col)
    alpha = uenv._view.kw["layers"]["xy"][-1][1]
    screen = Image.fromarray(np.flipud(alpha)).resize((tw, th), Image.Resampling.NEAREST)
    assert preview[12, 2] and not preview[12, 3]
    np.testing.assert_array_equal(preview, np.asarray(screen) > 0)


def test_the_image_of_a_label_is_known_again_after_a_start(make, tmp_path):  # noqa: F811
    affine = np.diag([0.37, 0.37, 0.37, 1.0])

    def underlay(ctrl):
        _show(ctrl, np.ones((7, 6, 5), np.float32), affine)

    def crash(ctrl):
        _poll(ctrl)
        study = ctrl._keep
        ctrl._keep_stop_saver(study)
        ctrl._keep, ctrl._keep_on = None, False
        study.store.unlock()

    ctrl = _open(make(), tmp_path)
    underlay(ctrl)
    ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_data[lid][1, 2, 3] = 1
    ctrl._layer_dirty.add(lid)
    ctrl._paint_refresh(lid)
    ctrl.clear_underlay()
    crash(ctrl)
    assert [e["drawn_on"] for e in _document(tmp_path)["layers"]] == [UNDERLAY_ROW_ID]

    again = _open(make(), tmp_path)
    before = again._layer_data[lid].copy()
    state = again.viewer_paint_state()
    assert state["layer"] == lid and not state["target"] and "0.37 mm" in state["paint_reason"]
    assert not again.on_viewer_paint_press("xy", 1, 1, "paint", 1)
    np.testing.assert_array_equal(again._layer_data[lid], before)
    underlay(again)
    assert again.viewer_paint_state()["target"] and again.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID

    # Make a distinct save after restoring the matching image and removing it again.
    again.clear_underlay()
    again.on_viewer_layer_alpha(lid, 0.25)
    crash(again)
    path = _work(tmp_path) / "work.json"
    document = json.loads(path.read_text())
    assert [entry["alpha"] for entry in document["layers"]] == [0.25]

    # Work of an earlier version has no entry: the image of the same grid is taken when one is there.
    for entry in document["layers"]:
        del entry["drawn_on"]
    path.write_text(json.dumps(document))
    old = _open(make(), tmp_path)
    assert old._label_image_unknown == {lid}
    underlay(old)
    assert old._label_images[lid] == UNDERLAY_ROW_ID and not old._label_image_unknown
    old.clear_underlay()
    assert "0.37 mm" in old.viewer_paint_state()["paint_reason"]
