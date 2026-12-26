"""Cut-away of the 3D engine (clip range per axis, rough brain mask); no display needed."""
import numpy as np
import pytest

from brkraw_viewer.core import brainmask
from brkraw_viewer.core import render3d as r3

N = 24
SIZE = (48, 48)


def _scene(mode, **cut):
    vol = np.zeros((N, N, N), np.float32)
    vol[4:20, 4:20, 4:20] = 1.0
    return r3.Scene([r3.Layer3D(vol, mode, vmin=0.0, vmax=1.0)], **cut)


def _covered(scene):
    """Columns of the identity-camera image (they follow volume axis 0) that hold something."""
    rgba = r3.NumpyRenderer().render(scene, r3.Camera(), SIZE, "full")
    return np.flatnonzero(rgba[..., 3].max(axis=0))


@pytest.mark.parametrize("mode", ["mip", "composite", "surface", "atlas"])
def test_clip_removes_the_voxels_outside_the_range(mode):
    full = _covered(_scene(mode))
    low = _covered(_scene(mode, clip=((0.0, 0.5), (0.0, 1.0), (0.0, 1.0))))
    assert low.size and low.max() < SIZE[0] // 2 + 1 < full.max()
    assert abs(int(low.min()) - int(full.min())) <= 1
    assert _covered(_scene(mode, clip=((0.0, 0.0), (0.0, 1.0), (0.0, 1.0)))).size == 0


def test_full_clip_cuts_nothing():
    assert r3.keep_voxels(_scene("mip", clip=r3.FULL_CLIP)) is None


def test_clip_does_not_change_the_layer_volume():
    scene = _scene("mip", clip=((0.5, 1.0), (0.0, 1.0), (0.0, 1.0)))
    before = scene.layers[0].volume.copy()
    r3.NumpyRenderer().render(scene, r3.Camera(), SIZE, "full")
    assert np.array_equal(scene.layers[0].volume, before)


def test_mask_hides_voxels_outside_it():
    mask = np.zeros((N, N, N), bool)
    mask[:N // 2] = True
    cols = _covered(_scene("surface", mask=mask))
    assert cols.size and cols.max() < SIZE[0] // 2 + 1
    with pytest.raises(ValueError):
        r3.keep_voxels(_scene("mip", mask=np.ones((2, 2, 2), bool)))


@pytest.mark.parametrize("mode", ["mip", "surface"])
def test_accelerator_path_receives_the_cut_arrays(mode):
    seen = {}

    class Fake:
        def march(self, *args):
            seen["layer"] = args[-1][0]
            return np.zeros((SIZE[0] * SIZE[1], 4), np.float32)

    scene = _scene(mode, clip=((0.0, 0.5), (0.0, 1.0), (0.0, 1.0)))
    renderer = r3.AccelRenderer(Fake())
    renderer.render(scene, r3.Camera(), SIZE, "full")
    assert not renderer.failed
    flat = seen["layer"][2] if mode == "mip" else seen["layer"][3]
    vol = np.asarray(flat).reshape(N, N, N)
    assert (vol[N // 2:] <= 0).all() and (vol[:N // 2] > 0).any()


@pytest.mark.parametrize("mode", ["mip", "composite", "surface"])
def test_accelerator_image_matches_numpy_with_a_cut(mode):
    mod = pytest.importorskip("brkraw_viewer_accel")
    scene = _scene(mode, clip=((0.25, 0.75), (0.0, 1.0), (0.0, 0.6)))
    camera = r3.Camera().rotated("y", 30.0).rotated("x", -20.0)
    ref = r3.NumpyRenderer().render(scene, camera, SIZE, "full")
    got = r3.AccelRenderer(mod).render(scene, camera, SIZE, "full")
    assert np.abs(got.astype(np.int16) - ref.astype(np.int16)).max() <= 1


def test_brain_mask_is_the_largest_bright_object_with_holes_filled():
    rng = np.random.default_rng(1)
    vol = rng.random((N, N, N)).astype(np.float32) * 0.05
    vol[3:15, 3:15, 3:15] = 1.0
    vol[7:10, 7:10, 7:10] = 0.0  # a dark ventricle inside
    vol[19:22, 19:22, 19:22] = 1.0  # a smaller bright blob apart
    vol[0, 0, 0] = np.nan
    mask = brainmask.brain_mask(vol)
    expected = np.zeros(vol.shape, bool)
    expected[3:15, 3:15, 3:15] = True
    assert np.array_equal(mask, expected)


def test_largest_component_joins_a_u_shape():
    m = np.zeros((5, 5, 5), bool)
    m[1, 1, 0:5] = m[3, 1, 0:5] = m[2, 1, 4] = True
    m[0, 4, 0] = True
    out = brainmask.largest_component(m)
    assert out.sum() == 11 and not out[0, 4, 0]


def test_brain_mask_without_contrast_is_none():
    assert brainmask.brain_mask(np.zeros((4, 4, 4))) is None
    assert brainmask.brain_mask(np.full((4, 4, 4), np.nan)) is None
