"""Synthetic fit checks on a physical grid. No display or scan files needed."""
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.core import fit

UNIT = (1.0, 1.0, 1.0)


def _dice(a, b):
    return 2 * np.count_nonzero(a & b) / (a.sum() + b.sum())


def _example(start="small", slope=0.0, spacing=UNIT):
    x, y, z = np.ogrid[-18:19, -16:17, -12:13]
    x, y, z = x * spacing[0], y * spacing[1], z * spacing[2]

    def ellipsoid(offset=0, shift=0):
        return (((x - shift) / (12 + offset)) ** 2 + (y / (10 + offset)) ** 2
                + (z / (8 + offset)) ** 2 <= 1)

    truth = ellipsoid()
    drawn = {"small": ellipsoid(-2), "large": ellipsoid(2), "moved": ellipsoid(shift=2)}[start]
    noise = np.random.default_rng(22).normal(0, 0.035, truth.shape)
    image = np.where(truth, 1.0, 0.18) * (1 + slope * x / 18) + noise
    return truth, drawn, image


@pytest.mark.parametrize("start", ["small", "large", "moved"])
@pytest.mark.parametrize("slope", [0.0, 0.85])
def test_noisy_ellipsoid(start, slope):
    truth, drawn, image = _example(start, slope)
    before = drawn.copy(), image.copy()
    result = fit.fit_mask(drawn, image, UNIT, distance=4)
    assert result.dtype == bool and result.shape == drawn.shape
    assert _dice(result, truth) >= 0.97
    assert _dice(result, truth) > _dice(drawn, truth)
    np.testing.assert_array_equal(drawn, before[0])
    np.testing.assert_array_equal(image, before[1])


def test_steep_slope():
    truth, drawn, image = _example("large")
    x = np.linspace(0.12, 1.88, len(image))[:, None, None]
    image = (image + 0.28) * x
    raw = fit.fit_mask(drawn, image, UNIT, distance=4, even_out=False)
    corrected = fit.fit_mask(drawn, image, UNIT, distance=4)
    assert _dice(corrected, truth) >= 0.97
    # The local half height follows a slope without the correction too.
    assert _dice(raw, truth) >= 0.97


def test_repeated_calls_start_from_the_current_rim():
    x, y, z = np.ogrid[-17:18, -17:18, -17:18]
    radius = x * x + y * y + z * z
    truth = radius <= 13 ** 2
    image = np.where(truth, 1.0, 0.12)
    small = radius <= 7 ** 2
    good = truth.copy()
    for press in range(5):
        small = fit.fit_mask(small, image, UNIT, distance=3)
        good = fit.fit_mask(good, image, UNIT, distance=3)
        if press == 0:
            assert not small[radius > 10 ** 2].any()
            assert _dice(small, truth) < 0.97
    assert _dice(small, truth) >= 0.97
    assert _dice(good, truth) >= 0.97


def test_anisotropic_band():
    spacing = (0.8, 1.2, 2.0)
    truth, drawn, image = _example("moved", spacing=spacing)
    result = fit.fit_mask(drawn, image, spacing, distance=4)
    assert _dice(result, truth) >= 0.97
    assert _dice(result, truth) > _dice(drawn, truth)

    mask = np.zeros((15, 15, 7), bool)
    mask[4:11, 4:11, 3] = True
    image = np.zeros(mask.shape)
    image[2:13, 2:13, 3] = 1
    grown = fit.fit_mask(mask, image, (1, 1, 3), distance=2)
    assert grown.sum() > mask.sum()
    assert not grown[:, :, [2, 4]].any()
    assert not grown[2, 2, 3]  # diagonal is sqrt(8) mm from the drawing


def test_directions_and_locked_voxels():
    truth, drawn, image = _example("moved")
    blocked = truth & ~drawn & (np.indices(truth.shape)[1] < 16)
    image[6, 16, 12] = np.nan  # an undrawn voxel
    image[31, 16, 12] = np.nan  # a drawn voxel
    before = image.copy()
    for direction in ("both", "grow", "shrink"):
        result = fit.fit_mask(drawn, image, UNIT, distance=4, direction=direction, blocked=blocked)
        assert not result[blocked].any()
        np.testing.assert_array_equal(result[np.isnan(image)], drawn[np.isnan(image)])
        assert _dice(result, truth) > _dice(drawn, truth)
        if direction == "grow":
            assert result[drawn].all()
        if direction == "shrink":
            assert not result[~drawn].any()
    np.testing.assert_array_equal(image, before)


def test_slices_are_independent():
    truth, drawn, image = _example()
    slices = [11, 12, 13]
    mask = drawn[:, :, slices]
    mask[:, :, 1] = False
    values = image[:, :, slices]
    values[:, :, 2] *= 40
    result = fit.fit_mask(mask, values, UNIT, distance=4, three_d=False)
    assert not result[:, :, 1].any()
    for i in (0, 2):
        one = fit.fit_mask(mask[:, :, i:i + 1], values[:, :, i:i + 1], UNIT, distance=4)
        np.testing.assert_array_equal(result[:, :, i], one[:, :, 0])
        assert _dice(one[:, :, 0], truth[:, :, slices[i]]) >= 0.97


def test_separate_parts_and_drawn_hole():
    x, y, z = np.ogrid[-19:20, -10:11, -10:11]
    left = (x + 9) ** 2 + y ** 2 + z ** 2
    right = (x - 10) ** 2 + y ** 2 + z ** 2
    mask = ((left <= 6 ** 2) & (left > 1)) | (right <= 2 ** 2)
    image = ((left <= 7 ** 2) | (right <= 4 ** 2)).astype(float)
    result = fit.fit_mask(mask, image, UNIT, distance=3)
    assert not result[10, 10, 10]
    assert result[left <= 7 ** 2].sum() > mask[left <= 7 ** 2].sum()
    assert result[29, 10, 10]
    assert not result[19].any()


def test_only_new_holes_and_islands_are_removed():
    mask = np.zeros((12, 12, 1), bool)
    mask[2:9, 2:9] = True
    mask[3, 3] = False
    changed = mask.copy()
    changed[6, 6] = False
    changed[10, 10] = True
    np.testing.assert_array_equal(fit._clean(mask, changed, np.zeros_like(mask)), mask)


def test_nothing_to_fit():
    _, mask, image = _example()
    for drawing, values, distance in (
        (np.zeros_like(mask), image, 4), (np.ones_like(mask), image, 4),
        (mask, np.ones_like(image), 4), (mask, np.full_like(image, np.nan), 4),
        (mask, image, 0.9), (mask, image, 0),
    ):
        result = fit.fit_mask(drawing, values, UNIT, distance=distance)
        np.testing.assert_array_equal(result, drawing)
        assert not np.shares_memory(drawing, result)


@pytest.mark.parametrize("option", [
    dict(distance=-1), dict(distance=np.nan), dict(direction="up"), dict(smoothness=0),
    dict(smoothness=11), dict(three_d=1), dict(even_out=None), dict(voxel_size=(1, 1)),
    dict(voxel_size=(1, 0, 1)), dict(voxel_size=(1, 1, np.inf)), dict(blocked=np.ones(3)),
    dict(image=np.zeros((4, 4))), dict(mask=np.zeros((4, 4, 4))),
])
def test_bad_input(option):
    args = dict(mask=np.zeros((4, 4, 4), bool), image=np.ones((4, 4, 4)),
                voxel_size=UNIT, distance=1)
    with pytest.raises(ValueError):
        fit.fit_mask(**{**args, **option})


def test_missing_old_and_failed_accelerator(monkeypatch):
    truth, drawn, image = _example()
    monkeypatch.setattr(fit, "_accel", None)
    expected = fit.fit_mask(drawn, image, UNIT, distance=4)
    assert _dice(expected, truth) >= 0.97

    def fail(*args):
        raise RuntimeError("accelerator unavailable")

    for module in (SimpleNamespace(), SimpleNamespace(fit_distance=fail, fit_mask=fail)):
        monkeypatch.setattr(fit, "_accel", module)
        np.testing.assert_array_equal(fit.fit_mask(drawn, image, UNIT, distance=4), expected)


@pytest.mark.parametrize("even_out", [True, False])
def test_rust_and_numpy_agree_in_the_band(monkeypatch, even_out):
    if not hasattr(fit._accel, "fit_mask"):
        pytest.skip("Build the viewer accelerator for parity checks")
    spacing = np.array([0.8, 1.2, 2.0])
    _, mask, image = _example("moved", 0.8, spacing)
    image[6:9, 15, 12] = np.nan
    blocked = np.zeros_like(mask)
    blocked[4:8, 12:15, 10:14] = True
    options = dict(distance=4, blocked=blocked, even_out=even_out)
    with monkeypatch.context() as patch:
        patch.setattr(fit, "_accel", None)
        expected = fit.fit_mask(mask, image, spacing, **options)

    def forbid_fallback(*args):
        pytest.fail("Rust fit fell back to numpy")

    monkeypatch.setattr(fit._Numpy, "distance", staticmethod(forbid_fallback))
    actual = fit.fit_mask(mask, image, spacing, **options)
    band = (fit._distance(mask, spacing)[0] <= 16) & (fit._distance(~mask, spacing)[0] <= 16)
    assert np.count_nonzero(actual != expected) <= 0.001 * band.sum()
    np.testing.assert_array_equal(fit.fit_mask(mask, image, spacing, **options), actual)


RIM_SPACING = (0.2, 0.2, 0.5)


@pytest.fixture(scope="module")
def fill_fraction():
    shape = (95, 75, 25)
    radii = (7.0, 5.0, 4.0)
    axes = []
    for n, step, radius in zip(shape, RIM_SPACING, radii):
        centers = np.arange(5 * n) - (5 * n - 1) / 2
        axes.append((centers * step / (5 * radius)) ** 2)
    x, y, z = axes
    fine = x[:, None, None] + y[None, :, None] + z[None, None, :] <= 1
    return fine.reshape(shape[0], 5, shape[1], 5, shape[2], 5).mean(axis=(1, 3, 5))


@pytest.fixture(params=["numpy", "rust"])
def rim_engine(request, monkeypatch):
    if request.param == "numpy":
        monkeypatch.setattr(fit, "_accel", None)
    else:
        if not hasattr(fit._accel, "fit_mask"):
            pytest.skip("Build the viewer accelerator for Rust fit checks")

        def forbid_fallback(*args):
            pytest.fail("Rust fit fell back to numpy")

        monkeypatch.setattr(fit._Numpy, "distance", staticmethod(forbid_fallback))


def _magnitude(signal, sigma):
    rng = np.random.default_rng(22)
    real = signal + rng.normal(0, sigma, signal.shape)
    return np.hypot(real, rng.normal(0, sigma, signal.shape))


@pytest.fixture(params=["small", "large"])
def rim_start(fill_fraction, request):
    truth = fill_fraction > 0.5
    if request.param == "small":
        return fit._distance(~truth, RIM_SPACING)[0] > 0.36 ** 2
    return fit._distance(truth, RIM_SPACING)[0] <= 0.36 ** 2


def test_partial_volume_rim(fill_fraction, rim_start, rim_engine):
    truth = fill_fraction > 0.5
    image = _magnitude(0.05 + 0.95 * fill_fraction, 0.05)
    result = rim_start
    for press in range(1, 6):
        result = fit.fit_mask(result, image, RIM_SPACING, distance=0.6)
        if press in (1, 5):
            assert abs(result.sum() / truth.sum() - 1) <= 0.025
            assert _dice(result, truth) >= 0.985


def test_dark_partial_volume_rim(fill_fraction, rim_start, rim_engine):
    image = _magnitude(1.0 - 0.95 * fill_fraction, 0.05)
    result = fit.fit_mask(rim_start, image, RIM_SPACING, distance=0.6)
    assert _dice(result, fill_fraction > 0.5) >= 0.98


def test_no_edge_with_noise(fill_fraction, rim_start, rim_engine):
    image = _magnitude(np.ones_like(fill_fraction), 0.02)
    result = fit.fit_mask(rim_start, image, RIM_SPACING, distance=0.6)
    assert np.count_nonzero(result != rim_start) / rim_start.sum() < 0.05
