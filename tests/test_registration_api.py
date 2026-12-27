"""Registration mode in the controller and ``viewer_api.registration`` (no Tk window).

Acceptance A1, A2 (painting off), A5 to A9 of the registration mode. The scan is the 4D phantom of
tests/test_roi_timecourse.py (identity affine).
"""
from __future__ import annotations

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.app.controller import registration as regctl
from brkraw_viewer.core.registration import draft_slice
from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)


def _shift(x=0.0, y=0.0, z=0.0):
    m = np.eye(4)
    m[:3, 3] = (x, y, z)
    return m


def _label(env, name="atlas", editable=False):
    arr, affine = env.layers_api.get_image()
    data = np.zeros(arr.shape[:3], np.uint8)
    data[2:5, 2:5, 1:3] = 1
    return env.layers_api.add_overlay(data, affine, name=name, kind="label", editable=editable), data, affine


def _xy(env, lid, z=1):
    planes = env._layer_planes(env._display_grid(), (0, 0, z), 0, only=lid)
    return planes["xy"][0][1] > 0  # (y, x)


@pytest.fixture
def events(env):
    seen = []
    for name in ("registration_action", "registration_finished"):
        env.viewer_api.events.subscribe(name, lambda _n=name, **kw: seen.append((_n, kw)))
    return seen


def test_scan_underlay_and_rgb_are_refused_with_the_reason(env):
    lid, _data, _aff = _label(env)
    assert env.registration_refusal(lid) is None
    assert "scan stays" in env.registration_refusal("base")
    assert "underlay stays" in env.registration_refusal("underlay")
    with pytest.raises(ValueError, match="the scan stays"):
        env.viewer_api.registration.enter("base")
    with pytest.raises(ValueError, match="not a layer"):
        env.viewer_api.registration.set_transform("nope", np.eye(4))


def test_get_set_clear_never_change_the_layer(env):
    lid, data, affine = _label(env)
    api = env.viewer_api.registration
    assert api.get_transform(lid) is None
    api.set_transform(lid, _shift(3))
    assert np.allclose(api.get_transform(lid), _shift(3))
    info = env.layers_api.list_layers()[-1]
    assert np.allclose(info.affine, affine)
    assert np.array_equal(env.layers_api.get_overlay_array(lid), data)
    assert np.array_equal(np.flatnonzero(_xy(env, lid).any(axis=0)), [5, 6, 7])
    api.clear_transform(lid)
    assert api.get_transform(lid) is None
    assert np.array_equal(np.flatnonzero(_xy(env, lid).any(axis=0)), [2, 3, 4])


def test_apply_keeps_and_cancel_restores_with_events(env, events):
    lid, _data, _aff = _label(env)
    api = env.viewer_api.registration
    api.enter(lid)
    assert api.active == lid
    with pytest.raises(ValueError, match="Apply or Cancel"):
        api.enter(lid)
    with pytest.raises(ValueError, match="registration mode"):
        env.set_viewport_layout(layout="mosaic")
    api.set_transform(lid, _shift(2))
    api.apply()
    assert api.active is None and np.allclose(api.get_transform(lid), _shift(2))
    assert [n for n, _ in events] == ["registration_action", "registration_finished"]
    assert events[-1][1]["applied"] is True
    api.enter(lid)
    api.set_transform(lid, _shift(1))
    api.cancel()
    assert np.allclose(api.get_transform(lid), _shift(2)) and events[-1][1]["applied"] is False


def test_numbers_undo_redo_reset_and_fit(env, events):
    lid, _data, _aff = _label(env)
    env.enter_registration(lid)
    env.on_viewer_registration_numbers("move", (1, 0, 0))
    env.on_viewer_registration_numbers("size", (200, 100, 100))
    state = env.registration_state()
    assert state["numbers"]["move"] == pytest.approx((1, 0, 0)) and state["changed"] and state["can_undo"]
    assert env.registration_undo() and env.registration_state()["numbers"]["size"] == pytest.approx((100,) * 3)
    assert env.registration_redo() and env.registration_state()["numbers"]["size"] == pytest.approx((200, 100, 100))
    env.registration_reset()
    assert env.layer_transform(lid) is None
    env.registration_undo()
    assert env.layer_transform(lid) is not None
    env.registration_fit(None)  # the layer is on the scan's own grid: its box is the scan's box
    assert env.layer_transform(lid) is None


def test_fit_on_a_mask_uses_the_labeled_voxels(env):
    lid, _data, _aff = _label(env)
    mask_id, mask, affine = _label(env, name="mask")
    env.layers_api.remove_overlay(mask_id)
    mask[:] = 0
    mask[4:10, 2:5, 1:3] = 7
    mask_id = env.layers_api.add_overlay(mask, affine, name="mask", kind="label")
    env.enter_registration(lid)
    assert (mask_id, "mask") in env.registration_state()["fit_targets"]
    env.registration_fit(mask_id)
    assert np.array_equal(_xy(env, lid), _xy(env, mask_id))


def test_removing_the_layer_ends_the_mode(env, events):
    lid, _data, _aff = _label(env)
    env.enter_registration(lid)
    env.layers_api.remove_overlay(lid)
    assert env.registration_layer() is None and events[-1][0] == "registration_finished"


def test_a_step_of_an_extension_is_one_action(env, events):
    lid, _data, _aff = _label(env)
    api = env.viewer_api.registration
    token = api.add_step("Automatic", lambda layer_id, matrix: _shift(4))
    api.enter(lid)
    assert env.registration_state()["steps"] == [(token, "Automatic")]
    env.run_registration_step(token)
    assert np.allclose(api.get_transform(lid), _shift(4)) and events[-1][0] == "registration_action"
    env.registration_undo()
    assert api.get_transform(lid) is None
    api.remove_step(token)
    assert env.registration_state()["steps"] == []
    with pytest.raises(ValueError, match="token"):
        api.remove_step(token)


def test_values_and_label_statistics_follow_the_transform(env):
    lid, _data, _aff = _label(env)
    env.state.viewer.x_index, env.state.viewer.y_index, env.state.viewer.z_index = 6, 3, 1
    assert env._layer_values()[lid] == "0"
    env.viewer_api.registration.set_transform(lid, _shift(3))
    assert env._layer_values()[lid] == "1"
    values = env.viewer_api.rois.label_timecourse(lid)[1]
    under = np.asarray(env._viewer_volume)[5:8, 2:5, 1:3]
    assert np.allclose(values, np.atleast_1d(under.mean(axis=(0, 1, 2))))


def test_the_3d_view_uses_the_transform(env):
    lid, _data, _aff = _label(env)
    grid, layer = env._display_grid(), env._layers.get(lid)
    before = env._3d_volume(layer, 1, grid, nearest=True).copy()
    env.viewer_api.registration.set_transform(lid, _shift(3))
    after = env._3d_volume(layer, 1, grid, nearest=True)
    assert np.array_equal(after[3:], before[:-3]) and not np.array_equal(after, before)


def test_painting_is_off_while_a_layer_has_a_transform(env):
    lid, data, _aff = _label(env, editable=True)
    env.select_layer(lid)
    env.viewer_api.registration.set_transform(lid, _shift(1))
    assert "has a transform" in env._paint_refusal(env._layers.get(lid))
    assert env.on_viewer_paint_press("xy", 6, 6, "paint", 1) is False
    assert env.on_viewer_paint_polygon("xy", [(0, 0), (0, 5), (5, 5)]) == 0
    assert np.array_equal(env.layers_api.get_overlay_array(lid), data)
    env.viewer_api.registration.clear_transform(lid)
    assert env._paint_refusal(env._layers.get(lid)) is None


def test_save_on_the_scan_grid_and_transform_files(env, tmp_path):
    lid, data, affine = _label(env)
    env.viewer_api.registration.set_transform(lid, _shift(3))
    out = env.save_layer_on_scan_grid(lid, tmp_path / "moved.nii.gz")
    img = nib.load(str(out))
    assert np.allclose(img.affine, affine)
    assert np.array_equal(np.asarray(img.dataobj)[3:], data[:-3])
    path = env.save_layer_transform(lid, tmp_path / "t.json")
    env.viewer_api.registration.clear_transform(lid)
    env.load_layer_transform(lid, path)
    assert np.allclose(env.layer_transform(lid), _shift(3))
    with pytest.raises(ValueError, match="nearest"):
        env.save_layer_on_scan_grid(lid, tmp_path / "x.nii.gz", interpolation="linear")


def test_image_is_saved_linear_from_the_original(env, tmp_path):
    arr, affine = env.layers_api.get_image()
    ramp = np.broadcast_to(np.arange(arr.shape[0], dtype=np.float32)[:, None, None], arr.shape[:3]).copy()
    lid = env.layers_api.add_overlay(ramp, affine, name="img")
    env.viewer_api.registration.set_transform(lid, _shift(0.5))
    out = env.save_layer_on_scan_grid(lid, tmp_path / "img.nii.gz")
    assert np.allclose(np.asarray(nib.load(str(out)).dataobj)[1:, 0, 0], ramp[1:, 0, 0] - 0.5)


def test_draft_sampling_reads_every_second_voxel():
    volume = np.arange(7 * 5 * 2, dtype=np.float32).reshape(7, 5, 2)
    out = draft_slice(volume, np.eye(4), (7, 5, 2), 2, 0, 2)
    assert out.shape == (4, 3)  # ceil(n / 2) pixels per axis
    assert out[1, 1] == volume[3, 3, 0]  # the voxel nearest the middle of the 2 x 2 block, halves up
    assert np.array_equal(draft_slice(volume, np.eye(4), (7, 5, 2), 2, 0, 1), volume[..., 0])
    assert regctl.DRAFT_SIZE == 256
