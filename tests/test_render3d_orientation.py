"""The default 3D camera shows the volume like the 2D X-Y slice view (y up, x to the right)."""
import numpy as np

from brkraw_viewer.core import render3d as r3

N = 32
SIZE = (64, 64)


def _volume():
    v = np.zeros((N, N, N), dtype=np.float32)
    v[24:30, 4:10, 8:24] = 1.0  # large x (right), small y (bottom of an upright image)
    return v


def _xy_view(vol):
    # The 2D X-Y view: image (y, x) drawn with y increasing upward (flipped up-down on screen).
    return np.flipud(vol.max(axis=2).T)


def _centroid(mask):
    rows, cols = np.nonzero(mask)
    return rows.mean() / mask.shape[0], cols.mean() / mask.shape[1]


def test_default_camera_matches_xy_view_orientation():
    vol = _volume()
    img = r3.render(r3.Scene([r3.Layer3D(vol, "mip")]), r3.default_camera(), SIZE)
    row, col = _centroid(img[..., 0] > 128)
    erow, ecol = _centroid(_xy_view(vol) > 0.5)
    # Orientation, not exact fit: the offset signs from the image centre must agree.
    assert np.sign(row - 0.5) == np.sign(erow - 0.5) == 1  # lower half
    assert np.sign(col - 0.5) == np.sign(ecol - 0.5) == 1  # right half


def test_identity_camera_is_upside_down():
    vol = _volume()
    img = r3.render(r3.Scene([r3.Layer3D(vol, "mip")]), r3.Camera(), SIZE)
    row, _ = _centroid(img[..., 0] > 128)
    erow, _ = _centroid(_xy_view(vol) > 0.5)
    assert np.sign(row - 0.5) != np.sign(erow - 0.5)


def test_view_reset_uses_default_camera():
    assert np.allclose(r3.default_camera().rot, np.diag([1, -1, -1]))
    assert np.isclose(np.linalg.det(r3.default_camera().rot), 1.0)
