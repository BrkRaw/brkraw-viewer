"""Display geometry of an underlay (``brkraw_viewer.core.underlay``): numpy only, no Tk."""
from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

from brkraw_viewer.core import underlay as ul
from brkraw_viewer.core.resample import Grid


def _affine(step, origin=(0.0, 0.0, 0.0)):
    a = np.diag([step, step, step, 1.0])
    a[:3, 3] = origin
    return a


SHOWN = Grid((10, 8, 4), _affine(1.0), "scanner")
FINE = Grid((20, 16, 8), _affine(0.5, (-0.25, -0.25, -0.25)), "scanner")
COARSE = Grid((5, 4, 2), _affine(2.0, (0.5, 0.5, 0.5)), "scanner")


def test_finer_underlay_is_its_own_render_grid():
    grid, n = ul.render_grid(FINE, SHOWN)
    assert n == (1, 1, 1)
    assert grid.shape == FINE.shape
    assert np.allclose(grid.affine, FINE.affine)


def test_coarser_underlay_is_cut_to_the_scan_voxel_size():
    grid, n = ul.render_grid(COARSE, SHOWN)
    assert n == (2, 2, 2)
    assert grid.shape == (10, 8, 4)
    # pixel borders coincide with underlay voxel borders: pixel 0 and 1 centers lie +-0.5 mm from voxel 0's
    assert np.allclose(grid.affine[:3, :3], np.eye(3))
    assert np.allclose(grid.affine[:3, 3], (0.5 - 0.5, 0.5 - 0.5, 0.5 - 0.5))


def test_subdivision_is_capped():
    big = Grid((600, 600, 600), _affine(4.0), "scanner")
    fine = Grid((4, 4, 4), _affine(0.1), "scanner")
    _, n = ul.render_grid(big, fine, max_dim=1024)
    assert n == (1, 1, 1)
    _, n = ul.render_grid(Grid((300, 300, 300), _affine(4.0), "scanner"), fine, max_dim=1024)
    assert n == (3, 3, 3)


def test_underlay_plane_repeats_voxels():
    data = np.arange(3 * 4 * 5, dtype=float).reshape(3, 4, 5)
    n = (2, 3, 1)
    plane = ul.underlay_plane(data, n, 2, 3)  # render z index 3 -> voxel 3 (n_z = 1)
    assert plane.shape == (6, 12)
    assert plane[0, 0] == data[0, 0, 3] and plane[1, 2] == data[0, 0, 3]
    assert plane[2, 3] == data[1, 1, 3]
    plane0 = ul.underlay_plane(data, n, 0, 3)  # render x index 3 -> voxel 1
    assert plane0.shape == (12, 5)
    assert plane0[0, 4] == data[1, 0, 4]


def test_index_maps_round_trip_between_the_grids():
    grid, _ = ul.render_grid(FINE, SHOWN)
    # scan voxel 2 (world 2.0) lies between render pixels 4 (1.75 mm) and 5 (2.25 mm): half up gives 5
    r = ul.view_index_of(SHOWN.affine, (2, 2, 2), grid.affine, grid.shape)
    assert r == (5, 5, 5)
    assert ul.shown_index_of(grid.affine, r, SHOWN.affine, SHOWN.shape) == (2, 2, 2)
    # pixels of one scan voxel all map back to that voxel
    assert ul.shown_index_of(grid.affine, (4, 4, 4), SHOWN.affine, SHOWN.shape) == (2, 2, 2)
    # clamped to the volume
    assert ul.shown_index_of(grid.affine, (19, 15, 7), SHOWN.affine, SHOWN.shape) == (9, 7, 3)
    assert ul.shown_index_of(grid.affine, (0, 0, 0), SHOWN.affine, SHOWN.shape) == (0, 0, 0)


def test_overlap():
    assert ul.overlaps(FINE, SHOWN)
    far = Grid((20, 16, 8), _affine(0.5, (100.0, 100.0, 100.0)), "scanner")
    assert not ul.overlaps(far, SHOWN)


def test_axis_map_and_oblique():
    assert ul.axis_map(np.eye(4)) == (0, 1, 2)
    swap = np.eye(4)[[1, 0, 2, 3]]
    assert ul.axis_map(swap) == (1, 0, 2)
    oblique = np.eye(4)
    oblique[0, 1] = 0.5
    assert ul.axis_map(oblique) is None


def test_roi_drawn_on_the_underlay_measures_the_scan_voxels_whose_centers_fall_inside():
    # render pixels 0..3 along u span world [-0.5, 1.5]: scan voxels 0 and 1; pixels 0..1 along v: voxel 0 only
    mask, geom, axis, index = ul.roi_mask_from_view(
        "rect", (0, 3, 0, 1), 2, 5, FINE.affine, SHOWN.affine, SHOWN.shape, FINE.shape
    )
    assert axis == 2 and index == 2  # pixel 5 of z has its center at 2.25 mm: scan slice 2
    assert mask.shape == (10, 8)
    assert int(mask.sum()) == 2 and mask[0, 0] and mask[1, 0]
    assert geom == (0.0, 1.0, 0.0, 0.0)


def test_ellipse_roi_on_the_underlay():
    mask, geom, axis, index = ul.roi_mask_from_view(
        "ellipse", (8.0, 8.0, 4.0, 4.0), 2, 4, FINE.affine, SHOWN.affine, SHOWN.shape, FINE.shape
    )
    # center pixel 8 is 3.75 mm: scan voxel 4 (center 4.0 mm) is inside; radius 4 px = 2 mm
    assert mask[4, 4]
    assert mask.sum() >= 9 and not mask[0, 0]
    assert axis == 2 and index == 2


def test_roi_outside_the_scan_is_refused():
    far_z = Grid((20, 16, 8), _affine(0.5, (-0.25, -0.25, 50.0)), "scanner")
    with pytest.raises(ValueError, match="outside the scan"):
        ul.roi_mask_from_view("rect", (0, 3, 0, 1), 2, 1, far_z.affine, SHOWN.affine, SHOWN.shape, far_z.shape)


def test_oblique_roi_is_refused():
    obl = np.array(FINE.affine)
    obl[0, 1] = 0.3
    with pytest.raises(ValueError, match="oblique"):
        ul.roi_mask_from_view("rect", (0, 3, 0, 1), 2, 1, obl, SHOWN.affine, SHOWN.shape, FINE.shape)


def test_map_roi_geometry_scan_to_render():
    m = np.linalg.inv(FINE.affine) @ SHOWN.affine  # scan index -> render index
    geom, axis, index = ul.map_roi_geometry("rect", (2, 5, 1, 3), 2, 2, m)
    assert axis == 2 and index == 5  # world 2.0 -> render 4.5 -> 5
    # scan pixels 2..5 span world [1.5, 5.5] -> render pixels 4..11 (centers 1.75 .. 5.25)
    assert geom == (4.0, 11.0, 2.0, 7.0)


@pytest.mark.parametrize("layout", ["c", "fortran", "flipped"])
@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("n", [(1, 1, 1), (2, 3, 1)])
def test_underlay_plane_is_the_same_for_every_memory_layout_and_owns_its_data(layout, axis, n):
    base = np.arange(5 * 6 * 7, dtype=np.float32).reshape(5, 6, 7)
    data = {"c": base, "fortran": np.asfortranarray(base), "flipped": base[::-1, :, ::-1]}[layout]
    copied = np.array(data, order="C", copy=True)
    for index in (-3, 0, 4, 99):  # indices outside the volume are clamped
        plane = ul.underlay_plane(data, n, axis, index)
        u = min(max(index // n[axis], 0), data.shape[axis] - 1)
        expected = copied.take(u, axis)
        a, b = [d for d in range(3) if d != axis]
        expected = np.repeat(np.repeat(expected, n[a], axis=0), n[b], axis=1)
        assert plane.dtype == data.dtype and plane.shape == expected.shape
        assert plane.flags.c_contiguous
        np.testing.assert_array_equal(plane, expected)
        assert not np.shares_memory(plane, data)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_underlay_plane_does_not_copy_the_volume(axis):
    data = np.zeros((64, 64, 64), dtype=np.float32, order="F")
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before = tracemalloc.get_traced_memory()[0]
        ul.underlay_plane(data, (1, 1, 1), axis, 10)
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        tracemalloc.stop()
    assert peak < data.nbytes // 4
