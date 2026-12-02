"""Window/level of the base image (notes/specs/viewer-window-level.md). Synthetic data, no Tk window."""
from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.core import window as cw
from test_core_window import controller, gradient  # noqa: F401  (fixtures/helpers)




def _show(ctrl, vol, frames=1):
    ctrl._viewer_volume = vol
    ctrl._viewer_shape = vol.shape
    ctrl._viewer_frames = frames
    ctrl._render_viewer_views()


def test_set_get_window_and_auto_restores_percentile(controller):
    vol = gradient()
    _show(controller, vol)
    auto = cw.default_window(vol)
    assert controller.current_window() == pytest.approx(auto)
    controller.set_viewer_window((10.0, 200.0))
    assert controller.current_window() == (10.0, 200.0)
    assert controller._view.windows[-1] == (10.0, 200.0)
    controller.set_viewer_window(None)
    assert controller.current_window() == pytest.approx(auto)
    assert controller.state.viewer.window is None


def test_invalid_window_is_refused(controller):
    _show(controller, gradient())
    for bad in [(5.0, 5.0), (9.0, 1.0), (float("nan"), 1.0), ("a", "b")]:
        with pytest.raises(ValueError, match="window: got"):
            controller.set_viewer_window(bad)
    controller.on_viewer_window_change("x", "1")  # entries: ignored, not raised
    assert controller.state.viewer.window is None


def test_window_kept_across_frames_and_slices(controller):
    v4 = np.stack([gradient(), 10.0 * gradient()], axis=3)
    _show(controller, v4, frames=2)
    controller.set_viewer_window((1.0, 50.0))
    for frame in (1, 0, 1):
        controller.state.viewer.frame_index = frame
        controller.state.viewer.z_index = frame + 2
        controller._render_viewer_views()
        assert controller._view.windows[-1] == (1.0, 50.0)
    controller.set_viewer_window(None)
    controller.state.viewer.frame_index = 1
    controller._render_viewer_views()
    assert controller._view.windows[-1] == pytest.approx(cw.default_window(v4[..., 1]))


def test_window_reset_on_scan_change_and_clear(controller):
    vol = gradient()
    controller.state.dataset.selected_scan_id = 1
    _show(controller, vol)
    controller.set_viewer_window((1.0, 50.0))
    controller.state.dataset.selected_scan_id = 2
    controller._render_viewer_views()
    assert controller.state.viewer.window is None
    assert controller.current_window() == pytest.approx(cw.default_window(vol))
    controller.set_viewer_window((1.0, 50.0))
    controller._clear_viewer_volume()
    assert controller.state.viewer.window is None


def test_presets(controller):
    vol = gradient()
    _show(controller, vol)
    controller.on_viewer_window_preset("Full range")
    assert controller.current_window() == pytest.approx((float(vol.min()), float(vol.max())))
    controller.on_viewer_window_preset("0.5-99.5 %")
    assert controller.current_window() == pytest.approx(tuple(float(v) for v in np.percentile(vol, (0.5, 99.5))))
    controller.on_viewer_window_preset("Auto (1-99 %)")
    assert controller.state.viewer.window is None
    with pytest.raises(ValueError, match="preset: got"):
        controller.on_viewer_window_preset("nope")


def test_drag_window_math():
    span = (0.0, 100.0)
    assert cw.drag_window((20.0, 60.0), 0, 0, span) == pytest.approx((20.0, 60.0))
    # vertical drag moves the level, width unchanged
    lo, hi = cw.drag_window((20.0, 60.0), 0, 30, span, size=300.0)
    assert (hi - lo) == pytest.approx(40.0) and 0.5 * (lo + hi) == pytest.approx(50.0)
    # horizontal drag widens around the same level
    lo, hi = cw.drag_window((20.0, 60.0), 300, 0, span, size=300.0)
    assert 0.5 * (lo + hi) == pytest.approx(40.0) and (hi - lo) == pytest.approx(40.0 * np.e)
    lo, hi = cw.drag_window((20.0, 60.0), -10000, 0, span)
    assert hi > lo


def test_controller_drag_uses_start_window(controller):
    _show(controller, gradient())
    base = controller.current_window()
    controller.on_viewer_window_drag(base, 0, 20)
    controller.on_viewer_window_drag(base, 0, 20)  # same start: same result, no accumulation
    span = cw.data_range(gradient())
    assert controller.current_window() == pytest.approx(cw.drag_window(base, 0, 20, span))


def test_api_property_and_event(controller):
    api = controller.viewer_api
    seen = []
    api.events.subscribe("window_changed", lambda **kw: seen.append(kw))
    _show(controller, gradient())
    auto = api.view.window
    assert auto is not None and auto[1] > auto[0]
    api.view.window = (1.0, 2.0)
    assert api.view.window == (1.0, 2.0)
    assert seen == [{"vmin": 1.0, "vmax": 2.0}]
    api.view.window = (1.0, 2.0)  # unchanged: no event
    assert len(seen) == 1
    api.view.window = None
    assert api.view.window == pytest.approx(auto)
    assert len(seen) == 2
    with pytest.raises(ValueError, match="window: got"):
        api.view.window = (3.0, 3.0)
    with pytest.raises(ValueError, match="window: got"):
        api.view.window = 5
