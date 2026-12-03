"""Mosaic layout (G-0010 C2): pure helpers and a GUI test (Xvfb, BRKRAW_VIEWER_SMOKE=1)."""

from __future__ import annotations

import pytest

from brkraw_viewer.ui.tabs.viewer import mosaic as mo
from test_paint_tool_gui import SHAPE, gui  # noqa: F401  (fixture: window on a 4D phantom)


@pytest.mark.parametrize("n", [1, 6, 20, 40, 64, 128, 256, 400])
def test_defaults_give_about_twenty_tiles_at_most(n):
    start, step, columns = mo.defaults_for(n)
    count = len(mo.tile_indices(n, start, step))
    assert start == 0 and step >= 1 and 1 <= columns <= mo.MAX_COLUMNS
    assert count <= mo.TARGET_TILES
    if n >= 12:
        assert count >= 10


def test_clamp_to_volume_and_bad_input():
    assert mo.clamp_settings(10, -5, 0, 0) == (0, 1, 1)
    assert mo.clamp_settings(10, 99, 99, 99) == (9, 10, mo.MAX_COLUMNS)
    assert mo.clamp_settings(10, "x", None, "3") == (0, 1, 3)


def test_tile_indices_and_grid():
    assert mo.tile_indices(10, 2, 3) == [2, 5, 8]
    assert len(mo.tile_indices(500, 0, 1)) == mo.MAX_TILES
    assert mo.grid_shape(7, 3) == (3, 3)
    assert mo.grid_shape(2, 5) == (1, 2)


def test_click_indices_per_plane():
    cur = (1, 2, 3)
    assert mo.click_indices("xy", cur, 5, 7, 9) == (9, 7, 5)  # row = y, col = x, slice = z
    assert mo.click_indices("xz", cur, 5, 7, 9) == (9, 5, 7)  # row = z, col = x, slice = y
    assert mo.click_indices("zy", cur, 5, 7, 9) == (5, 7, 9)  # row = y, col = z, slice = x


def _setup(gui):
    gui.root.update()
    right = gui.win.tabs.get_tab("Viewer")._tab_instance.right
    right._layout.set_layout("mosaic")
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()
    return right


def test_mosaic_row_tiles_and_click(gui):
    right = _setup(gui)
    controls, view = right._mosaic_controls, right._mosaic
    assert controls.winfo_manager() == "grid"
    assert all(right._axis_boxes[a].winfo_manager() == "" for a in "xyz")
    assert controls.orientation == "Axial" and controls.n == SHAPE[2]
    assert controls.settings() == mo.clamp_settings(SHAPE[2], *mo.defaults_for(SHAPE[2]))
    assert [i for i, _t in view.shown] == list(range(SHAPE[2]))
    assert all(t.winfo_manager() == "grid" for _i, t in view.shown)
    assert right._xy.winfo_manager() == ""
    # tiles reuse the slice rendering: same plane shape as the slice view
    assert view.shown[0][1]._last_base.shape == right._xy._last_base.shape

    # Step 2 shows every second slice
    controls.step_var.set(2)
    controls._edited()
    gui.root.update()
    assert [i for i, _t in view.shown] == [0, 2, 4]

    # a tile click moves the crosshair to that slice and pixel
    _i, tile = view.shown[2]
    view._tile_clicked(2, 5, 7)
    gui.root.update()
    st = gui.ctrl.state.viewer
    assert (st.x_index, st.y_index, st.z_index) == (7, 5, 4)

    # orientation switch: coronal slices along y
    controls.orientation_var.set("Coronal")
    controls._orientation_changed()
    gui.root.update()
    assert controls.n == SHAPE[1] and view._plane == "xz"
    assert all(i < SHAPE[1] for i, _t in view.shown)
    # the cursor is untouched by tile passes
    assert (st.x_index, st.y_index, st.z_index) == (7, 5, 4)

    # leaving mosaic restores the three sliders
    right._layout.set_layout("2x2")
    gui.root.update()
    assert controls.winfo_manager() == ""
    assert all(right._axis_boxes[a].winfo_manager() == "grid" for a in "xyz")
