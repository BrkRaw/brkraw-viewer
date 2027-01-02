"""The 3D view follows a label that is drawn on, and other caches follow voxels changed in place.

Set-up of tests/test_paint_tool_gui.py (``gui``: real window on a phantom). The voxels of a label change in
place, so nothing may be told apart by the identity of the array alone.
"""

from __future__ import annotations

import numpy as np

from brkraw_viewer.app.controller import view3d as view3d_module
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)


def _drawing(gui):
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    return lid, data


def _shown(gui):
    """The voxels of the only 3D layer of the scene."""
    scene = gui.ctrl.viewer_3d_scene()
    assert scene is not None and len(scene.layers) == 1
    return np.asarray(scene.layers[0].volume)


def _assert_present(gui, data):
    np.testing.assert_array_equal(_shown(gui), data)


def _wait_pane(gui):
    pane = gui.right.pane3d
    assert gui.pump(lambda: pane.wait_idle(5.0) and pane._resize_job is None, 15.0)
    return pane


def test_drawing_more_after_the_first_3d_view_shows_the_new_voxels(gui):
    ctrl = gui.ctrl
    lid, data = _drawing(gui)
    gui.stroke((5, 4), (5, 14))
    ctrl.on_viewer_layer_3d(lid, mode="Surface")
    _assert_present(gui, data)
    gui.stroke((10, 4), (10, 14))
    _assert_present(gui, data)
    ctrl.on_viewer_layer_3d(lid, mode="Off")
    gui.stroke((15, 4), (15, 14))
    ctrl.on_viewer_layer_3d(lid, mode="Surface")
    _assert_present(gui, data)


def test_erase_polygon_undo_and_cancel_show_the_present_label(gui):
    ctrl = gui.ctrl
    lid, data = _drawing(gui)
    gui.stroke((5, 4), (5, 14))
    ctrl.on_viewer_layer_3d(lid, mode="Surface")
    _assert_present(gui, data)
    gui.mode("erase")
    gui.stroke((5, 8), (5, 10))
    _assert_present(gui, data)
    gui.key("<Control-z>")
    _assert_present(gui, data)
    assert ctrl.on_viewer_paint_polygon("xy", [(10, 4), (10, 14), (18, 14), (18, 4)]) > 0
    _assert_present(gui, data)
    gui.mode("paint")
    gui.press(22, 10)
    gui.motion(24, 12)
    gui.key("<Escape>")
    _assert_present(gui, data)
    gui.release(24, 12)


def test_a_second_index_offers_surfaces_and_removing_it_offers_surface(gui):
    ctrl = gui.ctrl
    lid, data = _drawing(gui)
    gui.stroke((5, 4), (5, 14))
    ctrl.on_viewer_layer_3d(lid, mode="Surface")
    assert ctrl.viewer_3d_choices(lid) == ("Off", "Surface")
    index = ctrl.on_viewer_label_add()
    gui.stroke((12, 4), (12, 14))
    assert ctrl.viewer_3d_choices(lid) == ("Off", "Surfaces")
    row = next(r for r in ctrl.viewer_layer_rows() if r["id"] == lid)
    assert row["mode3d"] == "Surfaces" and row["in3d"]
    assert set(np.unique(_shown(gui))) == {0, 1, index}
    _assert_present(gui, data)
    assert ctrl.remove_label_index(lid, index, confirm=True)
    row = next(r for r in ctrl.viewer_layer_rows() if r["id"] == lid)
    assert row["choices3d"] == ("Off", "Surface") and row["mode3d"] == "Surface"
    _assert_present(gui, data)


def test_an_open_stroke_keeps_the_scene_and_its_end_makes_it_once(gui, monkeypatch):
    ctrl = gui.ctrl
    lid, data = _drawing(gui)
    gui.stroke((5, 4), (5, 14))
    made = []
    real = ctrl.viewer_3d_scene

    def counted():
        made.append(1)
        return real()

    monkeypatch.setattr(ctrl, "viewer_3d_scene", counted)
    ctrl.on_viewer_layer_3d(lid, mode="Surface")
    pane = _wait_pane(gui)
    assert made
    made.clear()
    key = ctrl.viewer_3d_key()
    gui.press(10, 4)
    for col in (6, 9, 12, 14):
        gui.motion(10, col)
        _wait_pane(gui)
    assert not made and ctrl.viewer_3d_key() == key
    gui.release(10, 14)
    _wait_pane(gui)
    assert len(made) == 1
    np.testing.assert_array_equal(np.asarray(pane._scene.layers[0].volume), data)


def test_only_the_changed_layer_is_resampled(gui, monkeypatch):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    other = np.zeros(grid.shape, np.uint8)
    other[2:6, 2:6, 1:3] = 1
    other_id = ctrl._add_array_layer(other, grid.affine, name="other", kind="label")
    lid, data = _drawing(gui)
    gui.stroke((5, 4), (5, 14))
    ctrl.on_viewer_layer_3d(other_id, mode="Surface")
    ctrl.on_viewer_layer_3d(lid, mode="Surface")
    assert len(ctrl.viewer_3d_scene().layers) == 2
    _wait_pane(gui)
    planes = []
    real = view3d_module.sample_slice

    def counted(*args, **kwargs):
        planes.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(view3d_module, "sample_slice", counted)
    gui.stroke((10, 4), (10, 14))  # the visible pane makes the scene again by itself
    _wait_pane(gui)
    assert len(ctrl.viewer_3d_scene().layers) == 2
    assert len(planes) == grid.shape[2]
    assert [k[0] for k in ctrl._3d_cache].count(lid) == 1  # the replaced volume left the cache


def test_an_extension_change_in_place_reaches_the_3d_view_and_the_histogram(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    image = np.zeros(grid.shape, np.float32)
    image[4:10, 4:10, 1:3] = 5.0
    lid = ctrl._add_array_layer(image, grid.affine, name="image", kind="image")
    ctrl.on_viewer_layer_3d(lid, mode="MIP")
    assert float(np.nanmax(_shown(gui))) == 5.0
    assert ctrl.viewer_style_histogram(lid)["hi"] == 5.0
    ctrl._layer_data[lid][12:16, 12:16, 1:3] = 9.0
    ctrl.viewer_api.layers.set_overlay(lid)
    assert float(np.nanmax(_shown(gui))) == 9.0
    assert ctrl.viewer_style_histogram(lid)["hi"] == 9.0


def test_an_extension_change_in_place_reaches_the_labels_of_a_moved_layer(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    labels = np.zeros(grid.shape, np.uint8)
    labels[4:10, 4:10, 1:3] = 1
    lid = ctrl._add_array_layer(labels, grid.affine, name="moved", kind="label")
    shift = np.eye(4)
    shift[0, 3] = 1.0
    ctrl.set_layer_transform(lid, shift)
    layer = ctrl._layers.get(lid)
    data = ctrl._layer_data[lid]
    assert set(np.unique(ctrl._labels_on_scan(layer, data))) == {0, 1}
    data[14:20, 14:20, 1:3] = 2
    ctrl.viewer_api.layers.set_overlay(lid)
    assert set(np.unique(ctrl._labels_on_scan(layer, data))) == {0, 1, 2}


def test_a_replaced_array_takes_the_old_volumes_out_of_the_cache(gui):
    ctrl = gui.ctrl
    lid, data = _drawing(gui)
    gui.stroke((5, 4), (5, 14))
    grid = ctrl._display_grid()
    pos, layer = next((i, lay) for i, lay in enumerate(ctrl._layers) if lay.id == lid)
    for nearest in (True, False):
        ctrl._3d_volume(layer, pos, grid, nearest)
    assert [k[0] for k in ctrl._3d_cache].count(lid) == 2  # same array and count: both stay
    replaced = data.copy()  # "Draw on" puts a new array in place of the old one (``data`` keeps its id in use)
    ctrl._layer_data[lid] = replaced
    ctrl._3d_volume(layer, pos, grid, True)
    assert [k[1] for k in ctrl._3d_cache if k[0] == lid] == [id(replaced)]


def test_the_shown_scan_changed_in_place_gives_another_key_and_a_new_volume(gui, monkeypatch):
    ctrl = gui.ctrl
    shown = ctrl._display_grid()
    affine = np.array(shown.affine, dtype=float)
    affine[0, 3] += 1.0  # a 3D grid other than the shown one, so the scan is resampled and cached
    grid = view3d_module.Grid(shown.shape, affine, shown.space)
    monkeypatch.setattr(ctrl, "_3d_grid", lambda: grid)
    assert isinstance(ctrl._viewer_volume, np.ndarray)
    key = ctrl.viewer_3d_key()
    before = ctrl._3d_volume(None, 0, grid, False).copy()
    ctrl._viewer_volume[...] += 1000.0
    ctrl._keep_voxels_changed("base")
    assert ctrl.viewer_3d_key() != key
    after = ctrl._3d_volume(None, 0, grid, False)
    assert float(np.nanmin(after)) >= float(np.nanmin(before)) + 999.0
