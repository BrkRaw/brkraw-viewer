"""Parity and fallback tests of the optional Rust 3D accelerator (skipped when it is not installed)."""
import numpy as np
import pytest

from brkraw_viewer.core import render3d as r3

N = 28
SIZE = (48, 40)
# Accumulators are RGB on a 0..255 scale and alpha on 0..1; 1e-4 of the colour range is 0.0255.
RGB_TOL = 0.05
ALPHA_TOL = 2e-4


def _accel():
    return pytest.importorskip("brkraw_viewer_accel")


def _volume(seed=3, shape=(N, N, N)):
    rng = np.random.default_rng(seed)
    g = np.indices(shape).astype(np.float32)
    c = (np.asarray(shape, dtype=np.float32) - 1) / 2.0
    d = np.sqrt(sum((g[a] - c[a]) ** 2 for a in range(3)))
    vol = np.clip(1.0 - d / (shape[0] / 2.0), 0.0, 1.0) + 0.1 * rng.random(shape, dtype=np.float32)
    vol[2:5, 2:5, 2:5] = np.nan
    return vol.astype(np.float32)


def _ball(shape, radius, inner=None):
    g = np.indices(shape).astype(np.float32)
    c = (np.asarray(shape, dtype=np.float32) - 1) / 2.0
    d = np.sqrt(sum((g[a] - c[a]) ** 2 for a in range(3)))
    m = d <= radius
    if inner is not None:
        m &= d > inner
    return m.astype(np.float32)


def _atlas(shape):
    lab = np.zeros(shape, dtype=np.int32)
    lab[4:14, 4:14, 4:14] = 1
    lab[12:24, 10:22, 8:20] = 2
    lab[6:10, 18:24, 6:12] = 5
    return lab


def _scenes():
    vol = _volume()
    shell = _ball((N, N, N), 11.0)
    out = {
        "mip": r3.Scene([r3.Layer3D(vol, "mip", vmin=0.0, vmax=1.1, opacity=0.9)]),
        "composite": r3.Scene([r3.Layer3D(vol, "composite", vmin=0.0, vmax=1.1, tf=r3.TF_PRESETS["Tissue"])]),
        "composite_linear_tf": r3.Scene([r3.Layer3D(vol, "composite", vmin=0.0, vmax=1.1, opacity=0.7)]),
        "surface": r3.Scene([r3.Layer3D(shell, "surface", color=(200, 120, 40))]),
        "surface_glass": r3.Scene([r3.Layer3D(_ball((N, N, N), 12.0, inner=8.0), "surface", glass=True,
                                              glass_alpha=0.2, opacity=0.8)]),
        "atlas": r3.Scene([r3.Layer3D(_atlas((N, N, N)), "atlas")]),
        "atlas_subset": r3.Scene([r3.Layer3D(_atlas((N, N, N)), "atlas", labels=[2, 5],
                                             label_colors=np.array([[0, 0, 0], [9, 9, 9], [250, 10, 10],
                                                                    [1, 2, 3], [4, 5, 6], [10, 200, 30]]))]),
        "all_layers": r3.Scene(
            [r3.Layer3D(_ball((N, N, N), 13.0, inner=11.0), "surface", glass=True),
             r3.Layer3D(vol, "composite", vmin=0.0, vmax=1.1, tf=r3.TF_PRESETS["Bright structures"]),
             r3.Layer3D(_atlas((N, N, N)), "atlas", opacity=0.8),
             r3.Layer3D(vol, "mip", vmin=0.2, vmax=1.1, opacity=0.5)],
            spacing=(1.0, 1.5, 2.0), settings=r3.Settings3D(background=(10, 20, 30))),
    }
    return out


SCENES = _scenes()
CAMERAS = {
    "identity": r3.Camera(),
    "rotated": r3.Camera().rotated("y", 35.0).rotated("x", -20.0),
    "zoom_pan": r3.Camera(zoom=1.4, pan=(0.05, -0.03)).rotated("z", 12.0),
}


def _acc_pair(scene, camera, step, linear):
    mod = _accel()
    ref = r3.NumpyRenderer()._march_acc(scene, camera, SIZE, step, linear, None)
    got = r3.AccelRenderer(mod)._accel_acc(scene, camera, SIZE, step, linear)
    return ref, got


@pytest.mark.parametrize("quality", ["fast", "full"])
@pytest.mark.parametrize("cam", sorted(CAMERAS))
@pytest.mark.parametrize("name", sorted(SCENES))
def test_accumulator_parity(name, cam, quality):
    scene, camera = SCENES[name], CAMERAS[cam]
    step = max(float(scene.settings.step), 0.1) * (2.0 if quality == "fast" else 1.0)
    (rc, ra), (gc, ga) = _acc_pair(scene, camera, step, quality == "full")
    assert gc.shape == rc.shape and ga.shape == ra.shape
    if name == "mip":
        np.testing.assert_allclose(gc, rc, atol=1e-4)
        np.testing.assert_allclose(ga, ra, atol=1e-6)
    else:
        assert np.max(np.abs(gc - rc)) <= RGB_TOL
        assert np.max(np.abs(ga - ra)) <= ALPHA_TOL
    assert ra.max() > 0  # the scene is not empty


@pytest.mark.parametrize("quality", ["fast", "full"])
@pytest.mark.parametrize("name", sorted(SCENES))
def test_rendered_image_parity(name, quality, monkeypatch):
    mod = _accel()
    scene, camera = SCENES[name], CAMERAS["rotated"]
    ref = r3.NumpyRenderer().render(scene, camera, SIZE, quality)
    got = r3.AccelRenderer(mod).render(scene, camera, SIZE, quality)
    assert got.shape == ref.shape and got.dtype == np.uint8
    diff = np.abs(got.astype(np.int16) - ref.astype(np.int16))
    if name == "mip":
        assert diff.max() <= 1
    else:
        assert diff.max() <= 1 and (diff > 0).mean() < 0.02


def test_cancel_before_start_returns_none():
    mod = _accel()
    assert r3.AccelRenderer(mod).render(SCENES["mip"], r3.Camera(), SIZE, "full", cancel=lambda: True) is None


def test_default_renderer_uses_accel_when_installed(monkeypatch):
    _accel()
    monkeypatch.delenv(r3.ENV_ENGINE, raising=False)
    r = r3.default_renderer()
    assert isinstance(r, r3.AccelRenderer) and r.name == "accel"


def test_runtime_error_falls_back_to_numpy_once(caplog):
    class Broken:
        def march(self, *args, **kwargs):
            raise RuntimeError("boom")

    r = r3.AccelRenderer(Broken())
    scene = SCENES["surface"]
    ref = r3.NumpyRenderer().render(scene, r3.Camera(), SIZE, "full")
    r3._warned = False
    with caplog.at_level("WARNING"):
        got = r.render(scene, r3.Camera(), SIZE, "full")
        again = r.render(scene, r3.Camera(), SIZE, "full")
    assert np.array_equal(got, ref) and np.array_equal(again, ref)
    assert r.failed
    assert sum("accelerator failed" in rec.message for rec in caplog.records) == 1
    saved = r3._renderer
    try:
        r3.set_renderer(r)
        assert r3.engine() == "numpy"
    finally:
        r3.set_renderer(saved)


def test_bad_output_shape_falls_back():
    class Bad:
        def march(self, *args, **kwargs):
            return np.zeros((3, 4), dtype=np.float32)

    r = r3.AccelRenderer(Bad())
    scene = SCENES["mip"]
    ref = r3.NumpyRenderer().render(scene, r3.Camera(), SIZE, "full")
    assert np.array_equal(r.render(scene, r3.Camera(), SIZE, "full"), ref) and r.failed


def test_env_var_forces_numpy(monkeypatch):
    monkeypatch.setenv(r3.ENV_ENGINE, "numpy")
    assert type(r3.default_renderer()) is r3.NumpyRenderer


def test_missing_module_gives_numpy(monkeypatch):
    import builtins

    monkeypatch.delenv(r3.ENV_ENGINE, raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "brkraw_viewer_accel":
            raise ImportError("no module")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert type(r3.default_renderer()) is r3.NumpyRenderer


def test_module_without_march_gives_numpy(monkeypatch):
    import sys
    import types

    monkeypatch.delenv(r3.ENV_ENGINE, raising=False)
    monkeypatch.setitem(sys.modules, "brkraw_viewer_accel", types.ModuleType("brkraw_viewer_accel"))
    assert type(r3.default_renderer()) is r3.NumpyRenderer


def test_engine_reports_active_name():
    saved = r3._renderer
    try:
        r3.set_renderer(None)
        assert r3.engine() == "numpy" and r3.get_renderer().name == "numpy"
        mod = pytest.importorskip("brkraw_viewer_accel")
        r3.set_renderer(r3.AccelRenderer(mod))
        assert r3.engine() == "accel"
    finally:
        r3.set_renderer(saved)
