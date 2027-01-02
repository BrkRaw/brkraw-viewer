"""Parity and fallback tests of the optional Rust 3D accelerator (parity is skipped without ``brkraw_viewer._accel``)."""
import importlib
import sys
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import brkraw_viewer
from brkraw_viewer.core import render3d as r3

N = 28
SIZE = (48, 40)
# Accumulators are RGB on a 0..255 scale and alpha on 0..1; 1e-4 of the color range is 0.0255.
RGB_TOL = 0.05
ALPHA_TOL = 2e-4
ACCEL = Path(__file__).resolve().parents[1] / "src" / "accel"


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


def _acc_pair(mod, scene, camera, step, linear):
    ref = r3.NumpyRenderer()._march_acc(scene, camera, SIZE, step, linear, None)
    got = r3.AccelRenderer(mod)._accel_acc(scene, camera, SIZE, step, linear)
    return ref, got


@pytest.mark.parametrize("quality", ["fast", "full"])
@pytest.mark.parametrize("cam", sorted(CAMERAS))
@pytest.mark.parametrize("name", sorted(SCENES))
def test_accumulator_parity(name, cam, quality, rust):
    scene, camera = SCENES[name], CAMERAS[cam]
    step = max(float(scene.settings.step), 0.1) * (2.0 if quality == "fast" else 1.0)
    (rc, ra), (gc, ga) = _acc_pair(rust, scene, camera, step, quality == "full")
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
def test_rendered_image_parity(name, quality, rust):
    scene, camera = SCENES[name], CAMERAS["rotated"]
    ref = r3.NumpyRenderer().render(scene, camera, SIZE, quality)
    got = r3.AccelRenderer(rust).render(scene, camera, SIZE, quality)
    assert got.shape == ref.shape and got.dtype == np.uint8
    diff = np.abs(got.astype(np.int16) - ref.astype(np.int16))
    if name == "mip":
        assert diff.max() <= 1
    else:
        assert diff.max() <= 1 and (diff > 0).mean() < 0.02


def test_cancel_before_start_returns_none(rust):
    assert r3.AccelRenderer(rust).render(SCENES["mip"], r3.Camera(), SIZE, "full", cancel=lambda: True) is None


def test_default_renderer_uses_accel_when_present(rust, monkeypatch):
    monkeypatch.delenv(r3.ENV_ENGINE, raising=False)
    r = r3.default_renderer()
    assert isinstance(r, r3.AccelRenderer) and r.name == "accel" and r._mod is rust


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


@pytest.fixture
def choose(monkeypatch):
    """``choose(module)`` puts ``module`` in the place of the compiled engine; None: absent."""
    def put(module):
        # an imported module is also an attribute of the package, and that one comes first
        monkeypatch.delattr(brkraw_viewer, "_accel", raising=False)
        monkeypatch.setitem(sys.modules, "brkraw_viewer._accel", module)

    monkeypatch.delenv(r3.ENV_ENGINE, raising=False)
    monkeypatch.setattr(r3, "_warned", False)
    return put


@pytest.mark.parametrize("content", [None, b"not a compiled module"], ids=["no file", "broken file"])
def test_numpy_draws_without_a_file_that_loads(content, choose, monkeypatch, tmp_path):
    choose(None)
    monkeypatch.delitem(sys.modules, "brkraw_viewer._accel")
    monkeypatch.setattr(brkraw_viewer, "__path__", [str(tmp_path)])
    if content is not None:
        (tmp_path / ("_accel" + EXTENSION_SUFFIXES[0])).write_bytes(content)
    with pytest.raises(ImportError) as caught:
        importlib.import_module("brkraw_viewer._accel")
    assert isinstance(caught.value, ModuleNotFoundError) == (content is None)
    assert type(r3.default_renderer()) is r3.NumpyRenderer


class _Unusable:
    @property
    def march(self):
        raise OSError("boom")


@pytest.mark.parametrize("module, warnings", [(SimpleNamespace(), 0), (_Unusable(), 1)], ids=["no march", "unusable"])
def test_module_without_a_usable_march_gives_numpy(module, warnings, choose, caplog):
    choose(module)
    with caplog.at_level("WARNING"):
        assert type(r3.default_renderer()) is r3.NumpyRenderer
    assert sum("accelerator unusable" in rec.message for rec in caplog.records) == warnings


def test_installed_old_engine_package_is_never_used(choose, monkeypatch):
    def march(*args):
        raise AssertionError("the old engine was called")

    old, new = SimpleNamespace(march=march), SimpleNamespace(march=march)
    monkeypatch.setitem(sys.modules, "brkraw_viewer_accel", old)
    choose(None)
    assert type(r3.default_renderer()) is r3.NumpyRenderer
    choose(new)
    renderer = r3.default_renderer()
    assert isinstance(renderer, r3.AccelRenderer) and renderer._mod is new


@pytest.mark.skipif(not ACCEL.is_dir(), reason="no src/accel here: not a source tree")
def test_rust_source_builds_the_module_of_that_name():
    def text(name):
        return (ACCEL / name).read_text(encoding="utf-8")

    assert '[package]\nname = "brkraw-viewer-accel"\n' in text("Cargo.toml")
    assert '[lib]\nname = "_accel"\n' in text("Cargo.toml")
    assert '\nmodule-name = "_accel"\n' in text("pyproject.toml")
    assert "#[pymodule]\nfn _accel(" in text("src/lib.rs")


def test_engine_reports_active_name(rust):
    saved = r3._renderer
    try:
        r3.set_renderer(None)
        assert r3.engine() == "numpy" and r3.get_renderer().name == "numpy"
        r3.set_renderer(r3.AccelRenderer(rust))
        assert r3.engine() == "accel"
    finally:
        r3.set_renderer(saved)
