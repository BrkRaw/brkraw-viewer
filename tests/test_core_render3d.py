"""Unit tests of the numpy 3D engine on synthetic volumes."""
import numpy as np
import pytest

from brkraw_viewer.core import render3d as r3
from brkraw_viewer.core.colormaps import lut

N = 40
SIZE = (64, 64)


def _cube(shape, i, j, k, value=1.0, dtype=np.float32):
    v = np.zeros(shape, dtype=dtype)
    v[i[0]:i[1], j[0]:j[1], k[0]:k[1]] = value
    return v


def _sphere(shape, radius, centre=None, inner=None):
    c = (np.asarray(shape) - 1) / 2.0 if centre is None else np.asarray(centre, dtype=float)
    g = np.indices(shape).astype(float)
    d = np.sqrt(sum((g[a] - c[a]) ** 2 for a in range(3)))
    m = d <= radius
    if inner is not None:
        m &= d > inner
    return m.astype(np.float32)


def _centroid(mask):
    rows, cols = np.nonzero(mask)
    return rows.mean(), cols.mean()


def _scene(layers, **kw):
    return r3.Scene(layers, **kw)


def _mip(vol, **kw):
    return r3.Layer3D(vol, "mip", **kw)


def test_mip_finds_cube_at_expected_pixel():
    vol = _cube((N, N, N), (24, 30), (8, 12), (5, 9))
    sc = _scene([_mip(vol)])
    img = r3.render(sc, r3.Camera(), SIZE)
    assert img.shape == (64, 64, 4) and img.dtype == np.uint8
    scale = r3.pixels_per_unit(sc, r3.Camera(), SIZE)
    row, col = _centroid(img[..., 0] > 128)
    ci, cj = (24 + 29) / 2.0, (8 + 11) / 2.0
    c = (N - 1) / 2.0
    assert col == pytest.approx(32 + (ci - c) * scale - 0.5, abs=1.5)
    assert row == pytest.approx(32 + (cj - c) * scale - 0.5, abs=1.5)
    assert img[0, 0, 3] == 0 and tuple(img[0, 0, :3]) == (0, 0, 0)


def test_composite_zero_band_hides_that_band():
    vol = _cube((N, N, N), (16, 24), (16, 24), (4, 8), 0.2) + _cube((N, N, N), (16, 24), (16, 24), (28, 32), 0.8)
    hide_low = ((0.0, 0.0), (0.7, 0.0), (0.75, 1.0), (1.0, 1.0))
    img = r3.render(_scene([r3.Layer3D(vol, "composite", tf=hide_low)]), size=SIZE)
    assert 150 <= img[32, 32, 0] <= 215  # the 0.8 cube shows, the 0.2 cube in front does not
    none = r3.render(_scene([r3.Layer3D(vol, "composite", tf=((0.0, 0.0), (1.0, 0.0)))]), size=SIZE)
    assert none[..., 3].max() == 0
    # With only the low band visible the pixel shows the low value instead.
    hide_high = ((0.0, 0.0), (0.1, 0.0), (0.15, 1.0), (0.4, 1.0), (0.5, 0.0), (1.0, 0.0))
    low = r3.render(_scene([r3.Layer3D(vol, "composite", tf=hide_high)]), size=SIZE)
    assert 20 <= low[32, 32, 0] <= 60


def test_mask_surface_silhouette_matches_projection():
    mask = _sphere((N, N, N), 11, centre=(15, 22, 19.5)).astype(bool)
    sc = _scene([r3.Layer3D(mask.astype(np.float32), "surface", color=(200, 200, 200))])
    img = r3.render(sc, size=SIZE)
    scale = r3.pixels_per_unit(sc, r3.Camera(), SIZE)
    c = (N - 1) / 2.0
    cc, rr = np.meshgrid(np.arange(64), np.arange(64))
    i = np.rint((cc + 0.5 - 32) / scale + c).astype(int)
    j = np.rint((rr + 0.5 - 32) / scale + c).astype(int)
    ok = (i >= 0) & (i < N) & (j >= 0) & (j < N)
    proj = np.zeros((64, 64), dtype=bool)
    proj[ok] = mask.any(axis=2)[i[ok], j[ok]]
    got = img[..., 3] > 0
    iou = (got & proj).sum() / float((got | proj).sum())
    assert iou > 0.9
    # shaded: a lit sphere is not flat
    assert img[got][:, 0].std() > 3


def _glass_cube_scene(front=False):
    shell = _sphere((N, N, N), 12, inner=None)
    layers = [r3.Layer3D(shell, "surface", glass=True, glass_alpha=0.3, color=(0, 255, 0))]
    if front:
        cube = _cube((N, N, N), (17, 23), (17, 23), (2, 6))
    else:
        cube = _cube((N, N, N), (17, 23), (17, 23), (17, 23))
    layers.append(r3.Layer3D(cube, "surface", color=(255, 0, 0)))
    return _scene(layers)


def test_depth_order_object_inside_glass_shell():
    sc = _glass_cube_scene(front=False)
    front = r3.render(sc, size=SIZE)[32, 32, :3].astype(int)
    back = r3.render(sc, r3.Camera().rotated("y", 180), SIZE)[32, 32, :3].astype(int)
    # The cube sits in the middle: glass in front tints it from both sides.
    assert front[0] > front[1] > 5 and back[0] > back[1] > 5


def test_opaque_object_in_front_of_glass_hides_it_and_behind_it_shows_through():
    sc = _glass_cube_scene(front=True)
    front = r3.render(sc, size=SIZE)[32, 32, :3].astype(int)
    assert front[1] == 0 and front[0] > 40  # cube in front: no glass leaks through
    behind = r3.render(sc, r3.Camera().rotated("y", 180), SIZE)[32, 32, :3].astype(int)
    assert behind[1] > 10 and behind[0] > 20  # cube behind the shell: tinted by glass


def test_rotation_by_90_degrees_maps_axes():
    r = r3.rotation_matrix("y", 90)
    assert np.allclose(r @ [0, 0, 1], [1, 0, 0], atol=1e-9)
    assert np.allclose(r @ [1, 0, 0], [0, 0, -1], atol=1e-9)
    vol = _cube((N, N, N), (17, 23), (10, 14), (28, 34))
    sc = _scene([_mip(vol)])
    cam = r3.Camera().rotated("y", 90)
    img = r3.render(sc, cam, SIZE)
    scale = r3.pixels_per_unit(sc, cam, SIZE)
    row, col = _centroid(img[..., 0] > 128)
    c = (N - 1) / 2.0
    assert col == pytest.approx(32 + (30.5 - c) * scale - 0.5, abs=1.5)  # world z became view x
    assert row == pytest.approx(32 + (11.5 - c) * scale - 0.5, abs=1.5)  # y unchanged


def test_atlas_label_subset_and_colours():
    vol = np.zeros((N, N, N), dtype=np.int32)
    vol[6:16, 14:26, 10:30] = 1
    vol[24:34, 14:26, 10:30] = 2
    table = np.zeros((3, 3), dtype=np.uint8)
    table[1] = (255, 0, 0)
    table[2] = (0, 0, 255)
    sc = _scene([r3.Layer3D(vol, "atlas", label_colors=table)])
    both = r3.render(sc, size=SIZE)
    scale = r3.pixels_per_unit(sc, r3.Camera(), SIZE)
    c = (N - 1) / 2.0
    col1 = int(round(32 + (10.5 - c) * scale - 0.5))
    col2 = int(round(32 + (28.5 - c) * scale - 0.5))
    assert both[32, col1, 0] > both[32, col1, 2] and both[32, col2, 2] > both[32, col2, 0]
    only2 = r3.render(_scene([r3.Layer3D(vol, "atlas", labels=[2], label_colors=table)]), size=SIZE)
    assert only2[32, col1, 3] == 0 and only2[32, col2, 3] > 0


def test_fast_and_full_same_shape_and_agree():
    vol = _cube((N, N, N), (14, 26), (14, 26), (14, 26))
    sc = _scene([_mip(vol)])
    full = r3.render(sc, size=(80, 64), quality="full")
    fast = r3.render(sc, size=(80, 64), quality="fast")
    assert full.shape == fast.shape == (64, 80, 4)
    assert np.mean((full[..., 3] > 0) == (fast[..., 3] > 0)) > 0.9
    with pytest.raises(ValueError):
        r3.render(sc, size=SIZE, quality="best")


def test_zoom_and_pan_move_the_image():
    vol = _cube((N, N, N), (24, 30), (17, 23), (17, 23))
    sc = _scene([_mip(vol)])
    base = _centroid(r3.render(sc, r3.Camera(), SIZE)[..., 0] > 128)
    zoom = _centroid(r3.render(sc, r3.Camera().zoomed(2.0), SIZE)[..., 0] > 128)
    assert (zoom[1] - 32) == pytest.approx(2 * (base[1] - 32), abs=2.0)
    pan = _centroid(r3.render(sc, r3.Camera().panned(0.25, 0.0), SIZE)[..., 0] > 128)
    assert pan[1] - base[1] == pytest.approx(0.25 * 64, abs=1.5)


def test_mip_and_composite_share_one_pass_in_depth_order():
    # A bright MIP cube behind a fully opaque composite slab is hidden; in front of it, it shows.
    slab = _cube((N, N, N), (8, 32), (8, 32), (10, 14), 1.0)
    cube = _cube((N, N, N), (16, 24), (16, 24), (26, 30), 1.0)
    comp = r3.Layer3D(slab, "composite", lut=lut("red"))
    mip = _mip(cube, lut=lut("blue"))
    sc = _scene([comp, mip])
    pix = r3.render(sc, size=SIZE)[32, 32, :3].astype(int)
    assert pix[0] > 200 and pix[2] < 20  # slab in front
    pix = r3.render(sc, r3.Camera().rotated("y", 180), SIZE)[32, 32, :3].astype(int)
    assert pix[2] > 200 and pix[0] < 20  # cube now in front, MIP enters at its own depth


def test_cancel_returns_none_and_renderer_swap():
    sc = _scene([_mip(_cube((N, N, N), (10, 20), (10, 20), (10, 20)))])
    assert r3.render(sc, size=SIZE, cancel=lambda: True) is None

    class Fake(r3.Renderer):
        name = "fake"

        def render(self, scene, camera, size, quality="full", cancel=None):
            return np.zeros((size[1], size[0], 4), dtype=np.uint8)

    try:
        assert r3.set_renderer(Fake()).name == "fake"
        assert r3.render(sc, size=(8, 4)).shape == (4, 8, 4)
    finally:
        assert r3.set_renderer(None).name == "numpy"


def test_input_validation():
    with pytest.raises(ValueError):
        r3.Layer3D(np.zeros((4, 4)), "mip")
    with pytest.raises(ValueError):
        r3.Layer3D(np.zeros((4, 4, 4)), "bogus")
    with pytest.raises(ValueError):
        r3.Scene([_mip(np.zeros((4, 4, 4))), _mip(np.zeros((5, 4, 4)))]).shape
    with pytest.raises(ValueError):
        r3.Scene([]).shape
