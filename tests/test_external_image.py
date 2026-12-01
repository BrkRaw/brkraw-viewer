"""External image mode of viewer_api: open_external / close_external / external_mode (spec viewer-external-image)."""
from __future__ import annotations

import numpy as np
import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)
from brkraw_viewer.app.controller import ViewerController

AFFINE = np.diag([2.0, 2.0, 2.0, 1.0])


def _arr(shape=(6, 5, 4, 3)):
    return np.arange(int(np.prod(shape)), dtype=np.float32).reshape(shape)


class _Spy:
    """Records the view calls the controller makes; every other call is a no-op."""

    def __init__(self):
        self.tabs = []
        self.status = []
        self.ranges = []

    def set_tabs_enabled(self, enabled, *, external=False):
        self.tabs.append((bool(enabled), bool(external)))

    def set_status(self, text):
        self.status.append(text)

    def set_viewer_ranges(self, **kw):
        self.ranges.append(kw)

    def __getattr__(self, name):
        return lambda *a, **k: None


def test_external_open_4d_shows_frames_and_get_image_returns_it(env):
    api = env.viewer_api
    spy = env._view = _Spy()
    data = _arr()
    api.open_external(data, AFFINE, name="a.nii.gz", tr=2.0)
    assert api.external_mode is True
    got, affine = api.layers.get_image()
    assert np.array_equal(got, data)
    assert np.allclose(affine, AFFINE)
    assert spy.ranges[-1]["frames"] == 3
    assert "External image: a.nii.gz (read-only, not saved)" in spy.status
    api.view.frame = 2
    assert api.view.frame == 2
    assert spy.ranges[-1]["frame"] == 2
    assert api.view.crosshair == (3, 2, 2)


def test_external_open_3d_and_input_is_copied(env):
    api = env.viewer_api
    data = _arr((4, 4, 4))
    api.open_external(data, AFFINE, name="v")
    data[:] = -1
    got, _ = api.layers.get_image()
    assert got.shape == (4, 4, 4) and got.max() > 0
    assert api.view.crosshair == (2, 2, 2)


def test_external_tabs_disabled_and_restored(env):
    api = env.viewer_api
    spy = env._view = _Spy()
    api.open_external(_arr(), AFFINE, name="x")
    assert spy.tabs[-1] == (False, True)  # Viewer, Extensions (and Config) stay; the rest off
    api.close_external()
    assert api.external_mode is False
    assert spy.tabs[-1] == (False, False)  # no dataset: the normal state, not the external one
    with pytest.raises(ValueError, match="no loaded scan"):
        api.layers.get_image()


def test_external_events(env):
    api = env.viewer_api
    seen = []
    for n in ("external_opened", "external_closed"):
        api.events.subscribe(n, lambda _n=n, **kw: seen.append((_n, kw)))
    api.open_external(_arr(), AFFINE, name="x")
    api.close_external()
    api.close_external()  # no-op outside the mode
    assert seen == [("external_opened", {"name": "x"}), ("external_closed", {"name": "x"})]


def test_external_opening_a_dataset_leaves_the_mode(env, tmp_path, monkeypatch):
    api = env.viewer_api
    api.open_external(_arr(), AFFINE, name="x")
    seen = []
    api.events.subscribe("external_closed", lambda **kw: seen.append(kw))

    class _Summary:
        path = tmp_path / "study"

    monkeypatch.setattr(env.dataset, "open_dataset", lambda path: _Summary())
    monkeypatch.setattr(env.dataset, "scan_entries", lambda: [])
    env.action_open_dataset(tmp_path / "study")
    assert api.external_mode is False
    assert seen == [{"name": "x"}]


def test_external_unloads_a_dataset_and_replaces_a_previous_image(env):
    api = env.viewer_api
    assert env.state.dataset.path is not None
    api.open_external(_arr(), AFFINE, name="one")
    assert env.state.dataset.path is None and env.state.dataset.selected_scan_id is None
    api.open_external(_arr((3, 3, 3)), AFFINE, name="two")
    assert api.layers.get_image()[0].shape == (3, 3, 3)
    assert [i.id for i in api.layers.list_layers()] == ["base"]


def test_external_save_overlay_and_output_refused(env, tmp_path):
    api = env.viewer_api
    api.open_external(_arr(), AFFINE, name="x")
    lid = api.layers.add_overlay(np.ones((6, 5, 4), dtype=np.uint8), AFFINE, name="m", kind="label")
    with pytest.raises(ValueError, match="external image"):
        api.layers.save_overlay(lid, tmp_path / "m.nii.gz")
    assert not (tmp_path / "m.nii.gz").exists()
    with pytest.raises(ValueError, match="external image"):
        api.output_base(1)
    spy = env._view = _Spy()
    env.on_convert_submit(
        output_dir=str(tmp_path), base_name="b", space="scanner", subject_type=None, subject_pose=None,
        flip=(False, False, False), hook_enabled=False, hook_name="", hook_args=None,
        sidecar_enabled=False, sidecar_format="json",
    )
    assert any("Convert refused" in s for s in spy.status)
    assert env.export_roi_csv(path=str(tmp_path / "r.csv")) is False
    assert env.export_labels_csv(path=str(tmp_path / "l.csv")) is False
    assert list(tmp_path.glob("*.csv")) == []
    api.close_external()
    assert api.external_mode is False


def test_external_roi_works_on_the_image_grid(env, monkeypatch):
    monkeypatch.setattr(env, "_ensure_roi_window", lambda roi: None)
    api = env.viewer_api
    api.open_external(_arr(), AFFINE, name="x")
    rid = api.rois.add("rect", (0, 2, 0, 2), axis=2, index=1)
    assert api.rois.list()[0]["id"] == rid and api.rois.list()[0]["n"] > 0


@pytest.mark.parametrize(
    "kwargs, match",
    [
        (dict(data=np.zeros((4, 4)), affine=AFFINE, name="x"), "3 or 4"),
        (dict(data=np.zeros((2, 2, 2, 2, 2)), affine=AFFINE, name="x"), "3 or 4"),
        (dict(data=np.zeros((2, 2, 2)), affine=np.eye(3), name="x"), "4x4"),
        (dict(data=np.zeros((2, 2, 2)), affine=AFFINE, name=""), "name"),
        (dict(data=np.zeros((2, 2, 2)), affine=AFFINE, name="x", tr=-1.0), "tr"),
        (dict(data=np.full((2, 2, 2), "a"), affine=AFFINE, name="x"), "numeric"),
    ],
)
def test_external_bad_input_is_refused(env, kwargs, match):
    api = env.viewer_api
    with pytest.raises(ValueError, match=match):
        api.open_external(kwargs.pop("data"), kwargs.pop("affine"), **kwargs)
    assert api.external_mode is False


def test_external_gui_smoke(tk_roots):
    from brkraw_viewer.ui.main import MainWindow

    root = tk_roots()
    controller = ViewerController()
    win = MainWindow(root, controller)
    root.update_idletasks()
    api = controller.viewer_api
    api.open_external(_arr(), AFFINE, name="smoke.nii.gz")
    root.update_idletasks()
    nb = win.tabs.notebook
    states = {str(nb.tab(t, "text")): str(nb.tab(t, "state")) for t in nb.tabs()}
    assert states["Viewer"] == "normal" and states["Extensions"] == "normal"
    for title in ("Addons", "Params", "Convert"):
        assert states[title] == "disabled"
    api.close_external()
    root.update_idletasks()
    states = {str(nb.tab(t, "text")): str(nb.tab(t, "state")) for t in nb.tabs()}
    assert states["Viewer"] == "normal" and states["Params"] == "disabled"  # no dataset: normal state
    tk_roots.destroy(root)
