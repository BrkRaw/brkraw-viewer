"""Center point of the mosaic: the tiles show their distance from it (G-0018).

Math and controller state without a window, and one test with a real window (Xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.core import movie as mv
from brkraw_viewer.core.background import text_color
from brkraw_viewer.core.resample import Grid
from brkraw_viewer.core.slice_distance import distance_texts, slice_distances
from test_mosaic import _save_png, _setup, wait_tiles_settled
from test_paint_tool_gui import SHAPE, gui  # noqa: F401  (fixture: window on a 4D phantom)


def _affine(columns=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.0), rotation=None):
    out = np.eye(4)
    out[:3, :3] = np.diag(columns) if rotation is None else rotation @ np.diag(columns)
    out[:3, 3] = origin
    return out


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_distance_and_sign_on_each_axis(axis):
    aff = _affine(columns=(2.0, 3.0, 1.5), origin=(-4.0, -6.0, -3.0))
    values, outside = slice_distances(aff, 5, axis, (0.0, 0.0, 0.0))
    step = (2.0, 3.0, 1.5)[axis]
    assert not outside and values[2] == 0.0
    assert np.allclose(values, step * (np.arange(5) - 2))


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_flipped_axis_keeps_plus_toward_positive_world(axis):
    columns = [1.0, 1.0, 1.0]
    columns[axis] = -1.0
    values, _ = slice_distances(_affine(columns=columns), 5, axis, (-2.0 * (axis == 0), -2.0 * (axis == 1),
                                                                    -2.0 * (axis == 2)))
    assert values[2] == 0.0 and values[0] == 2.0 and values[4] == -2.0


def test_gap_and_off_center_point_count_from_the_slice_of_the_point():
    values, outside = slice_distances(_affine(columns=(1, 1, 1.5)), 6, 2, (7.0, -3.0, 3.3))  # 1 mm + 0.5 gap
    assert not outside and values[2] == 0.0 and values[3] == 1.5 and values[1] == -1.5


def test_oblique_distance_is_along_the_slice_normal():
    angle = np.deg2rad(30.0)
    rot = np.array([[1, 0, 0], [0, np.cos(angle), -np.sin(angle)], [0, np.sin(angle), np.cos(angle)]])
    aff = _affine(columns=(1.0, 1.0, 2.0), rotation=rot)
    aff[:3, 2] += 0.5 * aff[:3, 1]  # sheared stack: the step along the normal stays 2 mm
    point = (aff @ [3.0, 1.0, 2.0, 1.0])[:3]
    values, _ = slice_distances(aff, 5, 2, point)
    assert values[2] == 0.0
    assert np.allclose(np.diff(values), 2.0)


def test_outside_the_volume_counts_from_the_point():
    values, outside = slice_distances(np.eye(4), 4, 2, (0.0, 0.0, 6.25))
    assert outside and np.allclose(values, [-6.25, -5.25, -4.25, -3.25])
    values, outside = slice_distances(np.eye(4), 4, 2, (0.0, 0.0, 3.4))
    assert not outside and values[3] == 0.0


def test_decimals():
    assert distance_texts([-1.0, 0.0, 0.9999999]) == ["-1.0 mm", "0.0 mm", "+1.0 mm"]
    assert distance_texts([-0.25, 0.0, 0.25]) == ["-0.25 mm", "0.00 mm", "+0.25 mm"]
    assert distance_texts([0.0, 1.5]) == ["0.0 mm", "+1.5 mm"]
    assert distance_texts([0.0, 0.002]) == ["0.000 mm", "+0.002 mm"]


# ----- controller state, no window -----


class _Scan:
    """The affines of one scan: one per space, the flips mirror world axes as brkraw does."""

    def __init__(self, affines):
        self.affines = affines

    def get_affine(self, reco_id=None, *, space, override_subject_type=None, override_subject_pose=None,
                   flip_x=False, flip_y=False, flip_z=False):
        mirror = np.diag([-1.0 if f else 1.0 for f in (flip_x, flip_y, flip_z)] + [1.0])
        return mirror @ self.affines[space]


def _controller(space="scanner", shape=(8, 8, 6), affine=None, scan=1):
    ctrl = ViewerController()
    scans = ctrl._test_scans = {}
    ctrl.dataset = SimpleNamespace(get_scan=scans.get)
    ctrl.said = []
    ctrl._convert_use_viewer_orientation = False
    ctrl._say = ctrl.said.append
    ctrl.state.dataset.path = "study"
    ctrl._render_viewer_views = ctrl._center_sync  # what a render does for the center
    ctrl.state.viewer.space = space
    _load(ctrl, shape=shape, affine=affine, scan=scan)
    return ctrl


def _load(ctrl, *, shape=(8, 8, 6), affine=None, scan=1, scanner=None):
    """Show ``scan`` in the chosen space with ``affine``; ``scanner`` is its scanner affine if another."""
    affine = np.eye(4) if affine is None else affine
    ctrl._test_scans[scan] = _Scan({"raw": affine, "scanner": affine if scanner is None else scanner,
                                    "subject_ras": affine})
    ctrl.state.dataset.selected_scan_id = scan
    ctrl.state.dataset.selected_reco_id = 1
    ctrl._viewer_volume = ctrl._viewer_raw_volume = np.zeros(shape, np.float32)
    ctrl._viewer_raw_affine = affine.tolist()
    ctrl._center_sync()


def _labels(ctrl, axis=2, count=6):
    tiles = [{"index": i} for i in range(count)]
    ctrl._center_label_tiles(axis, tiles)
    return [t.get("label") for t in tiles], [t.get("note") for t in tiles]


@pytest.mark.parametrize("space", ["raw", "scanner", "subject_ras"])
def test_set_at_the_crosshair_and_clear(space):
    ctrl = _controller(space)
    st = ctrl.state.viewer
    st.x_index, st.y_index, st.z_index = 1, 2, 3
    ctrl.on_viewer_mosaic_center_set()
    assert ctrl.viewer_api.view.center == (1.0, 2.0, 3.0)
    assert _labels(ctrl)[0] == ["-3.0 mm", "-2.0 mm", "-1.0 mm", "0.0 mm", "+1.0 mm", "+2.0 mm"]
    ctrl.viewer_api.view.clear_center()
    assert ctrl.viewer_api.view.center is None and _labels(ctrl)[0] == [None] * 6


def test_api_refuses_bad_values():
    ctrl = _controller()
    with pytest.raises(ValueError):
        ctrl.viewer_api.view.set_center(0.0, float("nan"), 0.0)
    with pytest.raises(ValueError):
        ctrl.viewer_api.view.set_center(0.0, "1", 0.0)
    ctrl._viewer_volume = None
    with pytest.raises(ValueError):
        ctrl.viewer_api.view.set_center(0.0, 0.0, 0.0)


def test_another_scan_with_other_slices_uses_the_same_point():
    ctrl = _controller()
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    _load(ctrl, affine=_affine(columns=(1, 1, 0.5), origin=(0, 0, 1.0)), scan=2)
    labels, notes = _labels(ctrl)
    assert labels[2] == "0.0 mm" and labels[3] == "+0.5 mm" and notes == [None] * 6
    _load(ctrl, affine=_affine(origin=(0, 0, 10.0)), scan=3)
    labels, notes = _labels(ctrl)
    assert labels[0] == "+8.0 mm" and all(notes)


def test_space_change_moves_the_point_with_its_scan():
    ctrl = _controller("scanner")
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    ctrl.state.viewer.space = "subject_ras"
    ctrl._center_sync()  # chosen, not loaded yet: the old affine is still shown
    assert ctrl.mosaic_center() == (0.0, 0.0, 2.0)
    _load(ctrl, affine=_affine(origin=(5.0, 0.0, -1.0)), scanner=np.eye(4))
    assert ctrl.mosaic_center() == pytest.approx((5.0, 0.0, 1.0))


def test_another_scan_in_another_space_goes_through_scanner_space():
    ctrl = _controller("scanner")
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    ctrl.state.viewer.space = "raw"
    turned = np.array([[1.0, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])
    _load(ctrl, affine=turned, scan=2, scanner=_affine(origin=(0.0, 0.0, -1.0)))
    # scanner (0, 0, 2) is voxel (0, 0, 3) of scan 2, which raw space puts at (0, -3, 0)
    assert ctrl.mosaic_center() == pytest.approx((0.0, -3.0, 0.0))
    ctrl.state.viewer.space = "subject_ras"
    _load(ctrl, affine=_affine(origin=(7.0, 0.0, 0.0)), scan=1, scanner=np.eye(4))
    assert ctrl.mosaic_center() == pytest.approx((7.0, 0.0, 2.0))
    assert not ctrl.said


def test_clear_only_without_a_link_and_say_so():
    ctrl = _controller("scanner")
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    ctrl.state.dataset.selected_scan_id = 9  # no affines for it
    ctrl._viewer_raw_affine = np.eye(4).tolist()
    ctrl._center_sync()
    assert ctrl.mosaic_center() is None and "cannot be carried" in ctrl.said[-1]
    _load(ctrl)
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    ctrl.state.dataset.path = "other"
    _load(ctrl, scan=2)
    assert ctrl.mosaic_center() is None and "another dataset" in ctrl.said[-1]


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_a_flip_without_a_link_clears_the_point_and_says_so(axis):
    ctrl = _controller("scanner")
    ctrl.dataset = SimpleNamespace(get_scan=lambda sid: None)  # a scan that gives no affines
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    ctrl._viewer_raw_affine = np.eye(4).tolist()  # reloaded, nothing changed: the point stays
    ctrl._center_sync()
    assert ctrl.mosaic_center() == (0.0, 0.0, 2.0) and not ctrl.said
    ctrl.on_viewer_flip_change(axis, True)
    ctrl._center_sync()
    assert ctrl.mosaic_center() is None and "cannot be carried" in ctrl.said[-1]


@pytest.mark.parametrize("space,kept", [("subject_ras", True), ("scanner", False)])
def test_a_nifti_keeps_the_point_only_from_subject_ras(space, kept):
    ctrl = _controller(space)
    ctrl.viewer_api.view.set_center(0.0, 0.0, 2.0)
    ctrl.state.viewer.space = "subject_ras"
    ctrl._nifti_current = SimpleNamespace(path="/data/a.nii")
    ctrl._viewer_raw_affine = np.eye(4).tolist()
    ctrl._center_sync()
    assert ctrl.mosaic_center() == ((0.0, 0.0, 2.0) if kept else None)
    assert bool(ctrl.said) is not kept


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_a_flip_keeps_the_point_on_its_voxel(axis):
    ctrl = _controller("scanner")
    raw = np.arange(8 * 8 * 6, dtype=np.float32).reshape(8, 8, 6)
    ctrl._viewer_volume = ctrl._viewer_raw_volume = raw
    st = ctrl.state.viewer
    st.x_index, st.y_index, st.z_index = voxel = (1, 2, 4)
    ctrl.on_viewer_mosaic_center_set()
    mirrored = list(voxel)
    mirrored[axis] = raw.shape[axis] - 1 - voxel[axis]
    name = "xyz"[axis]
    ctrl.on_viewer_flip_change(name, True)
    grid = ctrl._display_grid()
    at = np.linalg.inv(grid.affine) @ np.append(ctrl.mosaic_center(), 1.0)
    assert at[:3] == pytest.approx(mirrored)
    assert ctrl._viewer_volume[tuple(mirrored)] == raw[voxel]
    labels = _labels(ctrl, axis=axis, count=raw.shape[axis])[0]
    assert labels[mirrored[axis]] == "0.0 mm"
    # a reload brings the flipped affine (the flip path left the old one): still the same voxel
    ctrl._viewer_raw_affine = ctrl._test_scans[1].get_affine(1, space="scanner", **{f"flip_{name}": True}).tolist()
    ctrl._center_sync()
    grid = ctrl._display_grid()
    at = np.linalg.inv(grid.affine) @ np.append(ctrl.mosaic_center(), 1.0)
    assert at[:3] == pytest.approx(mirrored)
    ctrl.on_viewer_flip_change(name, False)
    grid = ctrl._display_grid()
    at = np.linalg.inv(grid.affine) @ np.append(ctrl.mosaic_center(), 1.0)
    assert at[:3] == pytest.approx(voxel) and not ctrl.said


def test_the_tiles_count_the_slices_of_the_scan_also_over_an_underlay():
    ctrl = _controller("scanner")
    render = Grid((16, 16, 12), _affine(columns=(0.5, 0.5, 0.5)), "scanner")
    ctrl._ul_grid, ctrl._ul_cursor = render, (0, 0, 4)
    ctrl._ul_active = lambda: True
    ctrl.on_viewer_mosaic_center_set()
    assert ctrl.mosaic_center() == (0.0, 0.0, 2.0)
    assert _labels(ctrl, count=6)[0] == ["-2.0 mm", "-1.0 mm", "0.0 mm", "+1.0 mm", "+2.0 mm", "+3.0 mm"]


def test_movie_tile_carries_the_text():
    ctrl = _controller()
    info = {"index": 3, "base": np.zeros((64, 64), np.float32), "window": (0.0, 1.0)}
    plain = ctrl.viewer_movie_tile(info)
    labeled = ctrl.viewer_movie_tile(dict(info, label="+1.0 mm"))
    ink = text_color("#000000")  # the default view background is black
    assert np.array_equal(labeled, mv.draw_title(np.zeros_like(plain), "+1.0 mm", ink,
                                                  backing="#000000"))
    assert plain.any() and not np.array_equal(plain, labeled)


# ----- real window -----


def test_window_set_clear_screenshot_and_row_fit(gui, tmp_path, monkeypatch):
    from PIL import Image

    right = _setup(gui)
    controls, view, box = right._mosaic_controls, right._mosaic, right._position_box
    assert box.button.cget("text") == "0" and str(box.button.cget("state")) == "normal"
    gui.ctrl.state.viewer.z_index = 2
    box.button.invoke()
    gui.root.update()
    assert wait_tiles_settled(gui, right)
    titles = [t._last_title for _i, t in view.shown]
    assert titles[2] == "0.0 mm" and titles[3] == "+1.0 mm" and titles[1] == "-1.0 mm"
    assert len(titles) == SHAPE[2] and box.button.cget("text") == "\u00d7"
    png = np.asarray(Image.open(_save_png(gui, right, tmp_path, monkeypatch)).convert("RGB"))
    tile = view.shown[2][1]
    tw, th = min(t.winfo_width() for _i, t in view.shown), min(t.winfo_height() for _i, t in view.shown)
    rows, cols = view._grid
    r, c = divmod(2, cols)
    assert np.array_equal(png[r * th:(r + 1) * th, c * tw:(c + 1) * tw],
                          np.asarray(tile.snapshot_image().convert("RGB"))[:th, :tw])
    assert not np.array_equal(np.asarray(tile.snapshot_image()), np.asarray(tile.snapshot_image(title=False)))
    # every control of the row lies inside it, also in a narrow window
    for width in (1310, 900):
        gui.root.geometry(f"{width}x900")
        gui.root.update()
        assert wait_tiles_settled(gui, right)
        edge = controls.winfo_rootx() + controls.winfo_width()
        for button in (box.combo, box.button):
            assert button.winfo_ismapped()
            assert button.winfo_width() >= button.winfo_reqwidth()
            assert button.winfo_rootx() + button.winfo_width() <= box.winfo_rootx() + box.winfo_width()
        assert edge <= box.winfo_rootx()  # the row ends before the position choice
    box.button.invoke()
    gui.root.update()
    assert [t._last_title for _i, t in view.shown] == [str(i) for i, _t in view.shown]
    assert box.button.cget("text") == "0" and gui.ctrl.position_mode() == "number"
