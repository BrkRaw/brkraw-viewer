"""Tk-free parts of the 3D options: choices, opacity-curve helpers, settings, the render worker, PNG output."""
import numpy as np
import pytest

from brkraw_viewer.core import render3d as r3


def test_choices_by_layer_kind():
    assert r3.layer_3d_choices("image") == ("Off", "MIP", "Composite")
    mask = np.zeros((4, 4, 4), np.uint8)
    mask[1:3, 1:3, 1:3] = 1
    atlas = mask * 3
    assert r3.layer_3d_choices("label", mask) == ("Off", "Surface")
    assert r3.layer_3d_choices("label", atlas) == ("Off", "Surfaces")
    assert r3.layer_3d_choices("rgb") == ()
    assert r3.is_mask_volume(mask) and not r3.is_mask_volume(atlas)


def test_tf_add_remove_move_keep_order_and_two_points():
    tf = r3.TF_PRESETS["Linear"]
    tf = r3.tf_add_point(tf, 0.5, 0.2)
    assert tf == ((0.0, 0.0), (0.5, 0.2), (1.0, 1.0))
    assert r3.tf_move_point(tf, 1, 2.0, 5.0)[1] == (1.0, 1.0)  # clamped to the next point and to 1
    assert r3.tf_move_point(tf, 1, -1.0, -1.0)[1] == (0.0, 0.0)
    tf2 = r3.tf_remove_point(tf, 1)
    assert tf2 == ((0.0, 0.0), (1.0, 1.0))
    assert r3.tf_remove_point(tf2, 0) == tf2  # a curve keeps two points
    assert r3.tf_nearest(tf, 0.52, 0.21) == 1 and r3.tf_nearest(tf, 0.3, 0.9) is None


def test_edited_curve_hides_a_band():
    vol = np.zeros((16, 16, 16), np.float32)
    vol[4:12, 4:12, 4:12] = 50.0
    on = r3.Layer3D(vol, "composite", vmin=0.0, vmax=100.0, tf=((0.0, 0.0), (0.4, 0.0), (0.5, 1.0), (0.6, 0.0), (1.0, 0.0)))
    off = r3.Layer3D(vol, "composite", vmin=0.0, vmax=100.0, tf=((0.0, 0.0), (0.4, 0.0), (0.5, 0.0), (0.6, 0.0), (1.0, 0.0)))
    assert r3.render(r3.Scene([on]), size=(32, 32))[:, :, 3].max() > 200
    assert r3.render(r3.Scene([off]), size=(32, 32))[:, :, 3].max() == 0


def test_settings_from_config():
    d = r3.settings_from_config(None)
    assert (d.step, d.ambient, d.background) == (1.0, 0.35, (0, 0, 0))
    s = r3.settings_from_config({"step": 2, "ambient": 0.5, "background": "WHITE"})
    assert (s.step, s.ambient, s.background) == (2.0, 0.5, (255, 255, 255))
    bad = r3.settings_from_config({"step": "x", "ambient": None, "background": 3})
    assert (bad.step, bad.ambient, bad.background) == (1.0, 0.35, (0, 0, 0))
    assert r3.settings_from_config({"step": 1e9}).step == 8.0


def _scene(n=24):
    vol = np.zeros((n, n, n), np.float32)
    vol[n // 4: 3 * n // 4, n // 4: 3 * n // 4, n // 4: 3 * n // 4] = 1.0
    return r3.Scene([r3.Layer3D(vol, "mip")])


def test_worker_returns_the_newest_image_and_cancels_the_old_one():
    w = r3.RenderWorker()
    big = _scene(40)
    w.submit(big, r3.Camera(), (192, 192), "full", token="old")
    w.submit(_scene(), r3.Camera(), (32, 32), "fast", token="new")
    assert w.wait(30.0)
    got = w.poll()
    assert got is not None and got[0] == "new" and got[1] == "fast" and got[2].shape == (32, 32, 4)
    assert w.poll() is None and not w.busy
    w.close()


def test_worker_survives_a_bad_scene():
    w = r3.RenderWorker()
    bad = r3.Scene([r3.Layer3D(np.zeros((4, 4, 4)), "mip")])
    w.submit(bad, r3.Camera(), (0, 0), "full")  # size is invalid
    assert w.wait(10.0)
    assert w.error is not None
    w.submit(_scene(), r3.Camera(), (16, 16), "fast", token="ok")
    assert w.wait(10.0) and w.poll()[0] == "ok"
    w.close()


def test_png_output(tmp_path):
    img = r3.render(_scene(), size=(20, 16))
    path = tmp_path / "x.png"
    r3.to_png(img, str(path))
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert r3.png_bytes(img)[:8] == b"\x89PNG\r\n\x1a\n"
    from PIL import Image

    assert Image.open(path).size == (20, 16)
