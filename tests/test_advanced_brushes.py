"""Segment tool section B: threshold brush, 3-D brush and lasso / polygon.

Core tests of LabelEditor run headless; the GUI tests reuse the window fixture of
tests/test_paint_tool_gui.py (xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.core.painter import LabelEditor
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)


# ---- core: threshold ----


def _editor(shape=(10, 10, 5)):
    return LabelEditor(np.zeros(shape, dtype=np.uint8))


def test_threshold_paints_only_voxels_in_range_and_undo_restores():
    ed = _editor()
    src = np.arange(10 * 10 * 5, dtype=np.float64).reshape(10, 10, 5)
    ed.set_brush(5)
    ed.set_shape("square")
    ed.set_threshold(100, 300, src)
    ed.stamp(2, 2, 5, 5)  # axis 2, slice 2, 5x5 footprint around (5, 5)
    painted = ed.data != 0
    assert painted.any()
    assert ((src[painted] >= 100) & (src[painted] <= 300)).all()
    foot = np.zeros_like(painted)
    foot[3:8, 3:8, 2] = True
    assert (painted == (foot & (src >= 100) & (src <= 300))).all()  # nothing in range was skipped
    assert ed.undo() and not ed.data.any()


def test_threshold_ignored_when_erasing_and_cleared():
    ed = _editor()
    ed.set_brush(3)
    ed.stamp(2, 1, 4, 4)
    full = int((ed.data != 0).sum())
    ed.set_threshold(1e9, 2e9, np.zeros(ed.data.shape))
    ed.mode = "erase"
    ed.stamp(2, 1, 4, 4)
    assert not ed.data.any() and full > 0  # erasing does not look at the threshold
    ed.mode = "paint"
    ed.stamp(2, 1, 4, 4)
    assert not ed.data.any()  # the range holds no voxel
    ed.clear_threshold()
    ed.stamp(2, 1, 4, 4)
    assert int((ed.data != 0).sum()) == full and ed.threshold is None


def test_threshold_validates_and_nan_is_excluded():
    ed = _editor()
    with pytest.raises(ValueError, match="threshold"):
        ed.set_threshold(5, 1, np.zeros(ed.data.shape))
    with pytest.raises(ValueError, match="threshold"):
        ed.set_threshold(float("nan"), 1, np.zeros(ed.data.shape))
    with pytest.raises(ValueError, match="source"):
        ed.set_threshold(0, 1, np.zeros((2, 2, 2)))
    src = np.zeros(ed.data.shape)
    src[5, 5, 2] = np.nan
    ed.set_threshold(-1, 1, src)
    ed.set_brush(3)
    ed.stamp(2, 2, 5, 5)
    assert ed.data[5, 5, 2] == 0 and ed.data[4, 5, 2] == 1


# ---- core: 3-D brush ----


def test_three_d_sphere_spans_slices_and_cube_fills_the_box():
    ed = _editor((15, 15, 15))
    ed.set_three_d(True)
    ed.set_brush(7)
    ed.stamp(2, 7, 7, 7)
    zs = np.nonzero(ed.data.any(axis=(0, 1)))[0]
    assert zs.min() == 4 and zs.max() == 10
    xx, yy, zz = np.ogrid[:15, :15, :15]
    sphere = ((xx - 7) ** 2 + (yy - 7) ** 2 + (zz - 7) ** 2) <= 9
    assert (ed.data.astype(bool) == sphere).all()
    assert ed.undo() and not ed.data.any()
    ed.set_shape("square")
    ed.stamp(2, 7, 7, 7)
    assert int(ed.data.sum()) == 7 ** 3 and ed.data[4:11, 4:11, 4:11].all()


def test_three_d_off_stays_in_the_slice_and_works_on_every_axis():
    ed = _editor((9, 9, 9))
    ed.set_brush(3)
    ed.stamp(1, 4, 4, 4)
    assert set(np.nonzero(ed.data.any(axis=(0, 2)))[0]) == {4}
    ed.undo()
    ed.set_three_d(True)
    ed.set_shape("square")
    ed.stamp(1, 4, 2, 6)  # axis 1: rows are x (axis 0), cols are z (axis 2)
    assert ed.data[1:4, 3:6, 5:8].all() and int(ed.data.sum()) == 27


def test_three_d_clips_at_the_volume_edge_and_stroke_is_one_undo():
    ed = _editor((9, 9, 4))
    ed.set_three_d(True)
    ed.set_shape("square")
    ed.set_brush(3)
    ed.stroke(2, 0, [(1, 1), (1, 6)])
    assert ed.data[:, :, 2:].sum() == 0 and ed.data[0:3, 0:8, 0:2].all()
    assert ed.undo() and not ed.data.any() and not ed.undo()


# ---- core: polygon ----


def test_polygon_fills_inside_and_outline_and_undo():
    ed = _editor((12, 12, 3))
    n = ed.fill_polygon(2, 1, [(2, 2), (2, 9), (9, 9), (9, 2)])
    assert n == 64 and ed.data[2:10, 2:10, 1].all() and int(ed.data.sum()) == 64
    assert ed.undo() and not ed.data.any()


def test_polygon_triangle_concave_and_degenerate():
    ed = _editor((12, 12, 1))
    ed.fill_polygon(2, 0, [(1, 1), (1, 10), (10, 1)])  # triangle
    assert ed.data[1, 1] == 1 and ed.data[1, 10] == 1 and ed.data[10, 1] == 1
    assert ed.data[9, 9] == 0 and ed.data[3, 3] == 1
    ed.undo()
    # a "C" shape: the notch stays empty
    c_shape = [(1, 1), (1, 8), (3, 8), (3, 3), (6, 3), (6, 8), (8, 8), (8, 1)]
    ed.fill_polygon(2, 0, c_shape)
    assert ed.data[4, 5] == 0 and ed.data[2, 5] == 1 and ed.data[7, 5] == 1
    with pytest.raises(ValueError, match="points"):
        ed.fill_polygon(2, 0, [(1, 1), (2, 2)])


def test_polygon_erase_mode_and_clipping_and_axes():
    ed = _editor((8, 8, 8))
    ed.fill_polygon(0, 3, [(-5, -5), (-5, 20), (20, 20), (20, -5)])  # larger than the slice: clipped
    assert ed.data[3].all() and int(ed.data.sum()) == 64
    ed.mode = "erase"
    ed.fill_polygon(0, 3, [(2, 2), (2, 4), (4, 4), (4, 2)])
    assert int(ed.data[3].sum()) == 64 - 9
    assert ed.fill_polygon(0, 99, [(1, 1), (1, 3), (3, 3)]) == 0  # slice outside the volume


def test_polygon_ignores_brush_size_and_three_d():
    ed = _editor((12, 12, 4))
    ed.set_three_d(True)
    ed.set_brush(9)
    ed.fill_polygon(2, 1, [(2, 2), (2, 5), (5, 5), (5, 2)])
    assert int(ed.data.sum()) == 16 and set(np.nonzero(ed.data.any(axis=(0, 1)))[0]) == {1}


# ---- GUI ----


def _paint_press(gui, tool):
    gui.box.all_tool_buttons[tool].invoke()
    gui.root.update()


def test_lasso_button_joins_the_exclusive_group_and_esc_returns(gui):
    _new_layer(gui)
    _paint_press(gui, "lasso")
    pressed = [t for t, b in gui.box.all_tool_buttons.items() if b.instate(["selected"])]
    assert pressed == ["lasso"] and gui.box.mode == "drawing" and gui.paint.tool == "lasso"
    gui.key("<Escape>")
    assert gui.box.mode == "crosshair"


def test_threshold_brush_through_the_gui_paints_only_in_range(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    src, _grid = ctrl._source_volume("base")
    lo, hi = np.percentile(src, [30, 60])
    gui.paint.brush_var.set(9)
    gui.paint.shape_var.set("square")
    gui.paint.thr_var.set(True)
    gui.paint.low_var.set(f"{lo:.4f}")
    gui.paint.high_var.set(f"{hi:.4f}")
    gui.mode("paint")
    z = gui.idx()[2]
    gui.press(14, 12)
    gui.release(14, 12)
    painted = data != 0
    assert painted.any() and not painted[:, :, [i for i in range(6) if i != z]].any()
    assert ((src[painted] >= lo) & (src[painted] <= hi)).all()
    foot = np.zeros_like(painted)  # rows = y, cols = x of the axial view: data[x, y, z]
    foot[12 - 4 : 12 + 5, 14 - 4 : 14 + 5, z] = True
    assert (painted == (foot & (src >= lo) & (src <= hi))).all()
    gui.key("<Control-z>")
    assert not data.any()
    gui.paint.thr_var.set(False)  # switched off: the whole footprint is painted
    gui.press(14, 12)
    gui.release(14, 12)
    assert int((data != 0).sum()) == 81


def test_threshold_pick_takes_the_range_at_the_crosshair_and_source_list(gui):
    ctrl = gui.ctrl
    _new_layer(gui)
    src, _ = ctrl._source_volume("base")
    gui.paint.low_var.set("-1")
    gui.paint.high_var.set("-1")  # a range no scan value lies in: the pick replaces both ends
    st = ctrl.state.viewer
    box = src[tuple(slice(max(0, i - 1), i + 2) for i in (st.x_index, st.y_index, st.z_index))]
    gui.paint.pick_threshold()
    assert float(gui.paint.low_var.get()) == pytest.approx(float(box.min()), rel=1e-5)
    assert float(gui.paint.high_var.get()) == pytest.approx(float(box.max()), rel=1e-5)
    grid = ctrl._display_grid()
    ctrl._add_array_layer(np.full(grid.shape, 7.0, np.float32), grid.affine, name="img2")
    gui.root.update()
    gui.paint.refresh()
    names = [n for _i, n in ctrl.viewer_paint_sources()]
    assert names[0] == "scan" and "img2" in names
    gui.paint.source_var.set("img2")
    gui.paint.pick_threshold()
    assert float(gui.paint.low_var.get()) == 7.0
    assert gui.paint.threshold() is None  # the switch is off
    gui.paint.thr_var.set(True)
    assert gui.paint.threshold() == (7.0, 7.0, ctrl.viewer_paint_sources()[-1][0])


def test_threshold_with_a_source_layer_on_another_grid(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    grid = ctrl._display_grid()
    aff = np.array(grid.affine, dtype=float)
    aff[:3, :3] = aff[:3, :3] * 2.0  # coarser layer: half the voxels per axis
    img = np.zeros((16, 14, 3), np.float32)
    img[:8] = 10.0
    iid = ctrl._add_array_layer(img, aff, name="coarse")
    layer = ctrl._layers.get(lid)
    arr = ctrl._threshold_array(layer, data, iid)
    assert arr.shape == data.shape
    assert (arr[:15, :26, :5] == 10.0).all() and (arr[16:31, :26, :5] == 0.0).all()  # nearest voxel of the coarse grid
    assert np.isnan(arr[:, 27, :]).all()  # outside the layer


def test_three_d_brush_through_the_gui_spans_slices_and_undo_is_one_step(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(3)
    gui.paint.shape_var.set("square")
    gui.paint.three_d_var.set(True)
    gui.mode("paint")
    z = gui.idx()[2]
    gui.press(10, 10)
    gui.release(10, 10)
    zs = sorted(set(np.nonzero(data.any(axis=(0, 1)))[0]))
    assert zs == [z - 1, z, z + 1] and int((data != 0).sum()) == 27
    gui.key("<Control-z>")
    assert not data.any()
    gui.paint.three_d_var.set(False)
    gui.press(10, 10)
    gui.release(10, 10)
    assert int((data != 0).sum()) == 9 and ctrl.viewer_paint_state()["can_undo"]


def test_three_d_does_not_apply_to_fill_or_the_old_api_signature(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    gui.paint.three_d_var.set(True)
    gui.box.all_tool_buttons["fill"].invoke()
    gui.press(10, 10)
    gui.release(10, 10)
    assert (data[:, :, z] == 1).all() and int((data != 0).sum()) == data.shape[0] * data.shape[1]
    ctrl.on_viewer_paint_undo()
    assert ctrl.on_viewer_paint_press("xy", 5, 4, "paint", 1) is True  # old five-argument call
    ctrl.on_viewer_paint_release()
    assert data[4, 5, z] == 1 and int((data != 0).sum()) == 1


def test_lasso_free_hand_drag_fills_the_inside_and_undo_covers_it(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    _paint_press(gui, "lasso")
    gui.btn = 1
    path = [(4, 4), (4, 14), (14, 14), (14, 4), (4, 4)]
    gui.press(*path[0])
    for r, c in path[1:]:
        gui.motion(r, c)
    assert gui.paint.lasso_points() and gui.views["xy"]._canvas.find_withtag("lasso")  # outline is drawn
    gui.release(*path[-1])
    assert not gui.views["xy"]._canvas.find_withtag("lasso") and not gui.paint.lasso_points()
    assert (data[4:15, 4:15, z] == 1).all() and int((data != 0).sum()) == 121  # rows = y, cols = x
    assert lid in ctrl._layer_dirty and ctrl._paint_stroke is None
    gui.key("<Control-z>")
    assert not data.any()


def test_lasso_polygon_by_clicks_closes_on_double_click(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    _paint_press(gui, "lasso")
    gui.btn = 1
    for r, c in [(5, 5), (5, 15), (15, 15)]:
        gui.press(r, c)
        gui.release(r, c)
        assert gui.paint.polygon_open
    assert not data.any() and len(gui.paint.lasso_points()) == 3
    x, y = gui.xy_of("xy", 15, 15)
    gui.right._on_tool_double("xy", SimpleNamespace(x=x, y=y))  # the second press of a double-click closes
    gui.root.update()
    filled = data[:, :, z] != 0
    assert not gui.paint.polygon_open and filled.sum() > 40
    # triangle (row, col) = (5,5), (5,15), (15,15): data[x=col, y=row] is set where col >= row
    assert data[5, 5, z] == 1 and data[15, 15, z] == 1 and data[15, 5, z] == 1 and data[5, 15, z] == 0
    gui.key("<Control-z>")
    assert not data.any()


def test_lasso_right_button_erases_and_esc_cancels_an_open_polygon(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    data[:, :, z] = 1
    _paint_press(gui, "lasso")
    gui.btn = 3
    path = [(4, 4), (4, 12), (12, 12), (12, 4)]
    gui.press(*path[0])
    for r, c in path[1:]:
        gui.motion(r, c)
    gui.release(*path[-1])
    assert (data[4:13, 4:13, z] == 0).all() and data[3, 3, z] == 1
    gui.btn = 1
    gui.press(2, 2)
    gui.release(2, 2)
    assert gui.paint.polygon_open
    gui.key("<Escape>")
    assert not gui.paint.polygon_open and not gui.paint.lasso_points()
    assert not gui.views["xy"]._canvas.find_withtag("lasso")


def test_viewer_api_polygon_entry_and_press_keywords(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    z = gui.idx()[2]
    assert ctrl.on_viewer_paint_polygon("xy", [(2, 2), (2, 6), (6, 6), (6, 2)]) == 25
    assert (data[2:7, 2:7, z] == 1).all()
    assert ctrl.on_viewer_paint_polygon("xy", [(3, 3), (3, 4)]) == 0
    assert ctrl.on_viewer_paint_polygon("xy", [(2, 2), (2, 6), (6, 6), (6, 2)], erase=True) == 25 and not data.any()
    assert ctrl.on_viewer_paint_press("xy", 5, 5, "paint", 3, "square", three_d=True, threshold=(-1.0, 1e9)) is True
    ctrl.on_viewer_paint_release()
    assert int((data != 0).sum()) == 27
