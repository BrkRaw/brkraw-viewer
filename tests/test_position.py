"""Position display: voxel number, scanner mm or mm from a zero point, in every view (G-0018).

Math and controller state without a window, and two tests with a real window (Xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.services import look_store
from brkraw_viewer.core import position as pos
from test_mosaic import wait_tiles_settled
from test_mosaic_center import _affine, _controller
from test_paint_tool_gui import SHAPE, gui  # noqa: F401  (fixture: window on a 4D phantom)

ANGLE = np.deg2rad(20.0)
TILT = np.array([[1, 0, 0], [0, np.cos(ANGLE), -np.sin(ANGLE)], [0, np.sin(ANGLE), np.cos(ANGLE)]])
AFFINES = {
    "plain": _affine(columns=(0.5, 0.5, 1.5), origin=(-2.0, -3.0, -4.0)),
    "oblique": _affine(columns=(0.5, 0.5, 1.5), origin=(-2.0, -3.0, -4.0), rotation=TILT),
    "flipped": _affine(columns=(-0.5, 0.5, -1.5), origin=(2.0, -3.0, 4.0)),
}
VOXEL = (1, 2, 4)


def _at(ctrl, voxel=VOXEL):
    st = ctrl.state.viewer
    st.x_index, st.y_index, st.z_index = voxel


def test_texts_and_decimals():
    assert pos.format_mm(1.5, 2) == "+1.50" and pos.format_mm(-0.001, 2) == "0.00"
    assert pos.decimals(np.diag([1.0, 1.0, 2.0, 1.0])) == 1
    assert pos.decimals(AFFINES["plain"]) == 2
    with pytest.raises(ValueError):
        pos.check_mode("mm")


def test_permuted_frame_names_its_axis():
    swapped = np.array([[1.0, 0, 0, 0], [0, 0, 2.0, 0], [0, 1.0, 0, 0], [0, 0, 0, 1]])
    assert pos.frame_axes(swapped) == (0, 2, 1)
    assert [pos.plane_name(swapped, k) for k in range(3)] == ["x", "z", "y"]
    assert pos.plane_values(swapped, 3, 2) == [0.0, 2.0, 4.0]


@pytest.mark.parametrize("kind", ["plain", "oblique", "flipped"])
def test_scanner_numbers_follow_the_affine(kind):
    affine = AFFINES[kind]
    ctrl = _controller("scanner", affine=affine)
    _at(ctrl)
    grid = ctrl._display_grid()
    expected = (grid.affine @ [*VOXEL, 1.0])[:3]
    # the same point, from the raw affine: the display grid only mirrors axes
    raw_voxel = np.array([n - 1 - v if affine[k, k] < 0 else v for k, (v, n) in enumerate(zip(VOXEL, grid.shape))])
    assert expected == pytest.approx((affine @ [*raw_voxel, 1.0])[:3])
    assert ctrl.viewer_api.view.crosshair_in("scanner") == pytest.approx(tuple(expected))
    assert ctrl.viewer_api.view.crosshair_in("number") == VOXEL
    ctrl.viewer_api.view.position = "scanner"
    state = ctrl._position_state()
    assert state["axes"] == ["X", "Y", "Z"] and state["world"] == "Scanner"
    assert state["values"] == [pos.format_mm(v, 2) for v in expected]
    assert state["crosshair"] == " ".join(state["values"]) + " mm"
    for plane, k in (("zy", 0), ("xz", 1), ("xy", 2)):
        a, b = [grid.affine[:3, d] for d in range(3) if d != k]
        normal = np.cross(a, b) / np.linalg.norm(np.cross(a, b))
        normal = normal if normal[k] > 0 else -normal
        name = "d" if kind == "oblique" and k else "xyz"[k]
        value = float(normal @ expected) if name == "d" else float(expected[k])
        assert f"({name}={pos.format_mm(value, 2)} mm)" in state["titles"][plane]


def test_from_zero_sets_at_the_crosshair_says_so_and_clears():
    ctrl = _controller("scanner", affine=AFFINES["plain"])
    view = ctrl.viewer_api.view
    _at(ctrl)
    with pytest.raises(ValueError):
        view.crosshair_in("zero")
    assert view.center is None
    view.position = "zero"
    assert view.center == pytest.approx(tuple((ctrl._display_grid().affine @ [*VOXEL, 1.0])[:3]))
    assert ctrl.said[-1] == "Zero point set at the crosshair."
    assert ctrl._position_state()["values"] == ["0.00", "0.00", "0.00"]
    _at(ctrl, (3, 2, 2))
    assert view.crosshair_in("zero") == pytest.approx((1.0, 0.0, -3.0))
    titles = ctrl._position_state()["titles"]
    assert "(x=+1.00 mm)" in titles["zy"] and "(y=0.00 mm)" in titles["xz"] and "(z=-3.00 mm)" in titles["xy"]
    ctrl.on_viewer_position_zero()
    assert view.center is None and view.position == "number"
    assert ctrl._position_state()["titles"] is None
    ctrl.on_viewer_position_zero()
    assert view.center is not None and view.position == "zero"


@pytest.mark.parametrize("kind", ["plain", "flipped", "oblique"])
def test_a_typed_coordinate_moves_the_crosshair(kind):
    ctrl = _controller("scanner", affine=AFFINES[kind])
    _at(ctrl)
    ctrl.viewer_api.view.position = "scanner"
    grid = ctrl._display_grid()
    target = (grid.affine @ [6.0, VOXEL[1], VOXEL[2], 1.0])[:3]
    ctrl.on_viewer_position_entry("x", float(target[0]))
    assert ctrl.viewer_api.view.crosshair == (6, VOXEL[1], VOXEL[2])
    ctrl.on_viewer_position_entry("x", 1000.0)  # outside: the last voxel
    assert ctrl.viewer_api.view.crosshair[0] == 7


def test_mosaic_tiles_carry_the_scanner_coordinate():
    ctrl = _controller("scanner", affine=AFFINES["plain"])
    ctrl.viewer_api.view.position = "scanner"
    tiles = [{"index": i} for i in range(3)]
    ctrl._center_label_tiles(2, tiles)
    assert [t["label"] for t in tiles] == ["-4.0 mm", "-2.5 mm", "-1.0 mm"]
    ctrl.viewer_api.view.position = "number"
    tiles = [{"index": 0}]
    ctrl._center_label_tiles(2, tiles)
    assert "label" not in tiles[0]


def test_the_choice_is_remembered_and_the_zero_point_is_not():
    assert look_store.default_look()["position"] == "number"
    assert look_store.sanitize({"position": "scanner"}) == {"position": "scanner"}
    assert look_store.sanitize({"position": "mm"}) == {}
    ctrl = _controller()
    ctrl._apply_look_controls({"position": "zero"})
    assert ctrl.position_mode() == "zero" and ctrl.viewer_api.view.center is None


# ----- real window -----


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _choose(gui, text):
    box = gui.right._position_box
    box.var.set(text)
    box._chosen()
    _settle(gui)


def test_window_same_point_in_every_view_and_typing(gui):
    right = gui.right
    gui.ctrl.state.viewer.x_index, gui.ctrl.state.viewer.y_index, gui.ctrl.state.viewer.z_index = (3, 5, 2)
    _choose(gui, "Scan")
    fields = {a: right._axis_entries[a] for a in "xyz"}
    assert [fields[a].get() for a in "xyz"] == ["+3.0", "+5.0", "+2.0"]
    assert gui.views["xy"]._last_title == "X-Y (z=+2.0 mm)"
    assert gui.views["xz"]._last_title == "X-Z (y=+5.0 mm)"
    assert gui.views["zy"]._last_title == "Z-Y (x=+3.0 mm)"
    widths = {str(f.cget("width")) for f in fields.values()}
    right.viewport_layout().set_layout("single")
    _settle(gui)
    assert gui.ctrl.position_mode() == "scanner" and {str(f.cget("width")) for f in fields.values()} == widths
    right.viewport_layout().set_layout("mosaic")
    _settle(gui)
    assert wait_tiles_settled(gui, right)
    assert [t._last_title for _i, t in right._mosaic.shown][2] == "+2.0 mm"
    right.viewport_layout().set_layout("2x2")
    _settle(gui)
    fields["x"].focus_force()
    gui.root.update()
    fields["x"].delete(0, "end")
    fields["x"].insert(0, "7")
    fields["x"].event_generate("<Return>")
    _settle(gui)
    assert gui.ctrl.state.viewer.x_index == 7 and fields["x"].get() == "+7.0"
    _choose(gui, "No.")
    assert fields["x"].get() == "7" and gui.views["zy"]._last_title == "Z-Y (x=7)"
    assert gui.views["xy"].capture_title == "" and SHAPE[0] > 7


def test_smallest_window_nothing_of_the_row_is_cut(gui):
    right = gui.right
    _choose(gui, "Scan")
    width, height = gui.root.minsize()
    gui.root.geometry(f"{width}x{height}")
    for layout in ("1x3", "single", "mosaic"):
        right.viewport_layout().set_layout(layout)
        _settle(gui)
        box = right._position_box
        bar = box.master
        edge = bar.winfo_rootx() + bar.winfo_width()
        parts = [box.combo, box.button, right._layout.toggles]
        if layout != "mosaic":
            parts += [e for e in right._axis_entries.values() if e.winfo_ismapped()]
        for part in parts:
            assert part.winfo_ismapped(), layout
            assert part.winfo_width() >= part.winfo_reqwidth(), layout
            assert part.winfo_rootx() + part.winfo_width() <= edge, layout
