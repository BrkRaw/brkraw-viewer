"""viewer_api.show_derived / close_derived / derived_name (spec viewer-derived-image)."""
from __future__ import annotations

import numpy as np
import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)
from test_external_image import _Spy
from test_5d_frame_groups import _make
from test_preview_fullload import SCALED, penv  # noqa: F401  (fixture: a scan with a Full load)
from brkraw_viewer.utils.orientation import reorient_to_ras

AFFINE = np.diag([2.0, 2.0, 2.0, 1.0])


def _arr(shape=(6, 5, 4, 3), offset=1000.0):
    return offset + np.arange(int(np.prod(shape)), dtype=np.float32).reshape(shape)


def _scan_shape(api):
    return api.layers.get_image()[0].shape


def test_same_grid_updates_base_and_linked_overlay_on_replace_and_close(env):
    api = env.viewer_api
    api.open_external(_arr((6, 5, 4, 1))[..., 0], AFFINE, name="single")
    base = env._layers.base
    data = np.zeros(base.shape[:3] + (2,), dtype=np.int16)
    data[..., 1] = 9
    lid = api.layers.add_overlay(data, base.affine, name="linked", kind="label")
    overlay = env._layers.get(lid)
    api.show_derived(_arr(data.shape).astype(np.float64), AFFINE, name="pair")
    api.view.frame = 1
    assert env._layers.base is base and env._layers.get(lid) is overlay
    assert (base.frames, base.shape, base.dtype, base.nbytes) == (
        2, data.shape, str(env._viewer_volume.dtype), env._viewer_volume.nbytes)
    assert env._layers.frame_for(lid, 1) == 1
    assert [v for v, _ in env.viewer_3d_label_choices(lid)] == [9]
    api.show_derived(_arr(), AFFINE, name="triple")
    assert base.frames == 3 and env._layers.frame_for(lid, 1) == 0
    assert env.viewer_3d_label_choices(lid) == []
    api.close_derived()
    assert base.frames == 1 and base.shape == data.shape[:3]
    assert env._layers.get(lid) is overlay


@pytest.mark.parametrize("flat", [False, True])
def test_derived_uses_its_own_frame_and_restores_scan_groups(env, flat):
    api = env.viewer_api
    st = env.state.viewer
    st.flatten_frame_groups = flat
    env._fg = {"shape": (2, 3), "names": ("echo", "cycle"), "order": "F"}
    env._viewer_frames = 6 if flat else 2
    st.frame_index, st.extra_indices = (5, []) if flat else (1, [2])
    groups = env.frame_group_info()
    scan, affine = api.layers.get_image()
    before = (st.frame_index, list(st.extra_indices), env._viewer_raw_affine, env._viewer_res, api.repetition_time)
    data = _arr((6, 5, 4, 2))
    api.show_derived(data, AFFINE, name="result", tr=1.25)
    api.view.frame = 1
    assert env.frame_group_info() is None and st.extra_indices == []
    assert not env._flatten_on()
    assert api.repetition_time == 1.25
    shown, _ = api.layers.get_image()
    np.testing.assert_array_equal(env._shown_frame(shown)["data"], shown[..., 1])
    assert np.all(env._shown_frame(shown)["data"] != shown[..., 0])
    api.show_derived(data[..., 0], AFFINE, name="summary")
    assert env.frame_group_info() is None and st.frame_index == 0
    st.flatten_frame_groups = not flat
    api.close_derived()
    assert env.frame_group_info() == groups
    assert (st.frame_index, st.extra_indices) == before[:2]
    assert env._viewer_raw_affine is before[2] and env._viewer_res == before[3]
    assert api.repetition_time == before[4]
    again, restored_affine = api.layers.get_image()
    np.testing.assert_array_equal(again, scan)
    np.testing.assert_array_equal(restored_affine, affine)


def test_derived_restores_group_indices_before_requesting_the_scan(env, monkeypatch):
    st = env.state.viewer
    st.flatten_frame_groups = False
    env._fg = {"shape": (2, 3), "names": ("echo", "cycle"), "order": "C"}
    env._viewer_frames = 2
    st.frame_index, st.extra_indices = 1, [2]
    groups = env.frame_group_info()
    requests = []
    monkeypatch.setattr(env, "_request_viewer_volume", lambda: requests.append(
        (env.frame_group_info(), st.frame_index, list(st.extra_indices))))
    env.viewer_api.show_derived(_arr((6, 5, 4)), AFFINE, name="summary")
    env._derived_snap["volume"] = None
    env.viewer_api.close_derived()
    assert requests == [(groups, 1, [2])]


def test_new_scan_while_derived_drops_both_old_frame_layouts(env):
    env._fg = {"shape": (2, 3), "names": ("echo", "cycle"), "order": "F"}
    env.viewer_api.show_derived(_arr(), AFFINE, name="result")
    assert env.frame_group_info() is None
    env.action_select_reco(1)
    assert env.viewer_api.derived_name is None and env.frame_group_info() is None
    assert env.state.viewer.extra_indices == []


def test_show_derived_4d_replaces_image_and_keeps_dataset(env):
    api = env.viewer_api
    spy = env._view = _Spy()
    scan_before, _ = api.layers.get_image()
    sid = env.state.dataset.selected_scan_id
    api.show_derived(_arr((6, 5, 4, 2)), AFFINE, name="ALFF", tr=2.0)
    assert api.derived_name == "ALFF"
    assert "ALFF (derived)" in spy.status
    assert spy.ranges[-1]["frames"] == 2
    got, _ = api.layers.get_image()
    assert got.shape == (6, 5, 4, 2) and got.min() >= 1000
    assert api.repetition_time == 2.0
    assert env.state.dataset.selected_scan_id == sid and env.state.dataset.path is not None
    api.close_derived()
    assert api.derived_name is None
    again, _ = api.layers.get_image()
    assert np.array_equal(again, scan_before)


def test_show_derived_3d_and_replace(env):
    api = env.viewer_api
    api.show_derived(_arr((6, 5, 4, 1))[..., 0], AFFINE, name="a")
    assert api.layers.get_image()[0].shape == (6, 5, 4)
    api.show_derived(_arr((3, 3, 3)), AFFINE, name="b")
    assert api.derived_name == "b"
    assert api.layers.get_image()[0].shape == (3, 3, 3)
    api.close_derived()
    assert api.layers.get_image()[0].shape != (3, 3, 3)
    api.close_derived()  # no-op


def test_get_series_stays_the_scan_while_derived(env):
    api = env.viewer_api
    base, _ = api.get_series()
    api.show_derived(_arr(offset=1e6), AFFINE, name="d")
    series, _ = api.get_series()
    assert np.array_equal(series, base)
    assert series.max() < 1e6


def test_derived_events(env):
    api = env.viewer_api
    seen = []
    for n in ("derived_shown", "derived_closed"):
        api.events.subscribe(n, lambda _n=n, **kw: seen.append((_n, kw)))
    api.show_derived(_arr(), AFFINE, name="x")
    api.close_derived()
    assert seen == [("derived_shown", {"name": "x"}), ("derived_closed", {"name": "x"})]


def test_scan_change_closes_derived(env):
    api = env.viewer_api
    seen = []
    api.events.subscribe("derived_closed", lambda **kw: seen.append(kw))
    api.show_derived(_arr(), AFFINE, name="x")
    env.action_select_reco(1)
    assert api.derived_name is None
    assert seen == [{"name": "x"}]


def test_roi_timecourse_uses_derived(env, monkeypatch):
    monkeypatch.setattr(env, "_ensure_roi_window", lambda roi: None)
    api = env.viewer_api
    data = _arr((6, 5, 4, 3))
    api.show_derived(data, AFFINE, name="x")
    env.set_roi("rect", (0, 6, 0, 5), axis=2)
    tc = env.roi_timecourse()
    assert tc is not None and len(tc["values"]) == 3
    assert min(tc["values"]) >= 1000


def test_bad_input_raises(env):
    api = env.viewer_api
    with pytest.raises(ValueError, match="name"):
        api.show_derived(_arr(), AFFINE, name=" ")
    with pytest.raises(ValueError, match="dimensions"):
        api.show_derived(np.zeros((3, 3)), AFFINE, name="x")
    with pytest.raises(ValueError, match="affine"):
        api.show_derived(_arr(), np.eye(3), name="x")
    with pytest.raises(ValueError, match="tr"):
        api.show_derived(_arr(), AFFINE, name="x", tr=-1)
    assert api.derived_name is None


def test_show_derived_without_image_raises(env):
    api = env.viewer_api
    env.action_close_dataset()
    with pytest.raises(ValueError, match="no shown image|got no shown image"):
        api.show_derived(_arr(), AFFINE, name="x")


def test_derived_on_external_image(env):
    api = env.viewer_api
    ext = _arr((4, 4, 4, 2), offset=0.0)
    api.open_external(ext, AFFINE, name="e")
    api.show_derived(_arr((4, 4, 4, 3)), AFFINE, name="d")
    assert api.external_mode is True and api.derived_name == "d"
    assert np.array_equal(api.get_series()[0], ext)
    api.close_derived()
    assert np.array_equal(api.layers.get_image()[0], ext)


def test_close_after_show_derived_inside_frame_changed_loads_the_selected_frame(penv):
    assert penv.start_full_load()
    api = penv.viewer_api
    ras, _ = reorient_to_ras(SCALED, np.eye(4))
    values = []
    penv._view.set_viewer_value_display = lambda text, **kw: values.append(text)
    penv.on_viewer_frame_change(1)
    expected = values[-1]  # the crosshair value of frame 1
    penv.on_viewer_frame_change(0)
    assert values[-1] != expected

    def derive(**kw):
        if api.derived_name is None:
            api.show_derived(np.zeros((4, 5, 6), np.float32), AFFINE, name="summary")

    api.events.subscribe("frame_changed", derive)
    penv.on_viewer_frame_change(1)
    assert api.derived_name == "summary"
    api.close_derived()
    assert penv.state.viewer.frame_index == 1
    np.testing.assert_array_equal(np.asarray(penv._viewer_volume)[..., 0], ras[..., 1])
    assert values[-1] == expected


def test_close_while_a_slice_pack_loads_asks_for_the_selected_pack(monkeypatch, tmp_path):
    ctl = _make(monkeypatch, tmp_path, ("SLICE", "ECHO", "CYCLE"), packs=(2, 2)).ctrl
    sent = []
    monkeypatch.setattr(ctl._worker, "submit", sent.append)  # the worker has not answered yet
    ctl.on_viewer_slicepack_change(1)
    ctl.show_derived(np.zeros((4, 5, 6), np.float32), AFFINE, name="summary")
    ctl.close_derived()
    assert [r.slicepack_index for r in sent] == [1, 1]
