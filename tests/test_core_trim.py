"""Trim a 3D mask in millimeters, including thin strips left by Fit to image."""
import os
import time

import numpy as np
import pytest

from brkraw_viewer.core.trim import trim_mask


def _ellipsoid(dz):
    # Diameters 15 x 10 x 8 mm, with room on the right for a strip.
    x, y, z = np.ogrid[-80:86, -55:56, -45:46]
    return (x / 75) ** 2 + (y / 50) ** 2 + (z * dz / 4) ** 2 <= 1


@pytest.mark.parametrize("dz", [0.1, 0.5])
@pytest.mark.parametrize("strip", ["none", "separate", "bridged"])
def test_keep_ellipsoid_and_remove_strip(dz, strip):
    body = _ellipsoid(dz)
    mask = body.copy()
    if strip != "none":
        # The tip is at x index 155. Leave two empty columns before the strip.
        mask[158:160, 15:96, 43:47] = True
    if strip == "bridged":
        mask[154:158, 54:56, 44:46] = True
    before = mask.copy()
    result = trim_mask(mask, (0.1, 0.1, dz), width=0.4)
    np.testing.assert_array_equal(mask, before)
    assert result.dtype == bool and result.shape == mask.shape
    assert not np.any(result & ~mask)
    assert not result[156:].any()
    assert np.count_nonzero(body & ~result) < 0.005 * body.sum()


def test_subvoxel_width_only_removes_separate_parts():
    body = _ellipsoid(0.1)
    body[154:158, 54:56, 44:46] = True
    body[158:160, 15:96, 43:47] = True
    mask = body.copy()
    mask[162:164, 15:96, 43:47] = True
    np.testing.assert_array_equal(trim_mask(mask, (0.1,) * 3, width=0.08), body)


def test_choose_largest_after_erosion_and_respect_array_faces():
    mask = np.zeros((20, 20, 20), bool)
    mask[:3, :3, :3] = True  # One core voxel survives at the array corner.
    mask[8:10, :, :] = True  # Much larger, but only two voxels thick.
    result = trim_mask(mask, (1, 1, 1), width=4)
    assert result[0, 0, 0] and result[2, 0, 0]
    assert not result[8:].any()
    assert not result[2, 2, 2]  # Beyond the ball plus one voxel.


def test_bridge_separates_two_surviving_cores():
    mask = np.zeros((30, 15, 15), bool)
    mask[2:13, 2:13, 2:13] = True
    mask[20:27, 4:11, 4:11] = True
    mask[13:20, 6:8, 6:8] = True
    result = trim_mask(mask, (1, 1, 1), width=4)
    assert result[7, 7, 7]
    assert not result[15:].any()


def test_ball_uses_mm_and_restores_corners_inside_mask():
    # A 2 mm ball fits exactly at one center, with no through-plane step.
    mask = np.zeros((13, 11, 5), bool)
    x, y = np.ogrid[-5:6, -4:5]
    mask[1:-1, 1:-1, 2] = (0.5 * x) ** 2 + y ** 2 <= 4
    mask[11, 5, 2] = True  # Thin spur past the ball.
    mask[10, 6, 2] = True  # Corner between two faces of the ball.
    result = trim_mask(mask, (0.5, 1, 3), width=4)
    expected = mask.copy()
    expected[11, 5, 2] = False
    np.testing.assert_array_equal(result, expected)


def test_empty_or_too_thin_keeps_input():
    mask = np.zeros((12, 12, 12), bool)
    with pytest.raises(ValueError, match="empty"):
        trim_mask(mask, (1, 1, 1), width=4)
    mask[2:10, 3:5, 2:10] = True
    before = mask.copy()
    with pytest.raises(ValueError, match="narrow"):
        trim_mask(mask, (1, 1, 1), width=4)
    np.testing.assert_array_equal(mask, before)


def test_include_offsets_exactly_on_the_ball_in_decimal_mm():
    # Three 0.1 mm steps reach the 0.3 mm radius on either side.
    mask = np.zeros((10, 5, 5), bool)
    mask[2:8, :, :] = True
    with pytest.raises(ValueError, match="narrow"):
        trim_mask(mask, (0.1, 1, 1), width=0.6)


@pytest.mark.parametrize("mask", [np.zeros((4, 4), bool), np.ones((3, 3, 3), int)])
def test_wrong_mask(mask):
    with pytest.raises(ValueError, match="mask"):
        trim_mask(mask, (1, 1, 1), width=1)


@pytest.mark.parametrize("width", [0, -1, np.nan, np.inf, True, None])
def test_wrong_width(width):
    with pytest.raises(ValueError, match="Width"):
        trim_mask(np.ones((4, 4, 4), bool), (1, 1, 1), width=width)


@pytest.mark.parametrize("spacing", [(1, 1), (1, 0, 1), (1, np.inf, 1)])
def test_wrong_voxel_size(spacing):
    with pytest.raises(ValueError, match="Voxel"):
        trim_mask(np.ones((4, 4, 4), bool), spacing, width=1)


@pytest.mark.skipif(os.environ.get("BRKRAW_VIEWER_SPEED") != "1", reason="set BRKRAW_VIEWER_SPEED=1")
def test_trim_speed():
    x, y, z = np.ogrid[-128:128, -128:128, -64:64]
    mask = ((x + 0.5) / 128) ** 2 + ((y + 0.5) / 128) ** 2 + ((z + 0.5) / 32) ** 2 <= 1
    start = time.perf_counter()
    result = trim_mask(mask, (1, 1, 1), width=4)
    elapsed = time.perf_counter() - start
    print(f"Trim on 256 x 256 x 128 with a half-volume box took {elapsed:.3f} s", flush=True)
    assert result.sum() >= 0.995 * mask.sum()
    assert elapsed <= 1.5
