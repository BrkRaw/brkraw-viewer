"""Contract tests of Section A of notes/specs/viewer-api.md: ``ViewerController.viewer_api``.

Same 4D phantom and faked worker as tests/test_roi_timecourse.py (fixture ``env``); no Tk window.

- A1 one entry point and api_version      - A2 layers is the existing LayersAPI
- A3 rois: list, add, remove, clear, timecourse, label timecourse
- A4 view: crosshair, frame, extra indices, scan/reco, space; ValueError, no clamping
- A5 events: subscribe/unsubscribe, delivery, error isolation
- A6 main thread only                      - A7 (this file)
"""
from __future__ import annotations

import logging
import math
import threading

import numpy as np
import pytest

from test_roi_timecourse import N, PHANTOM, env  # noqa: F401  (fixture: controller on a 4D phantom)
from brkraw_viewer.app.controller.layers_api import LayersAPI
from brkraw_viewer.app.controller.viewer_api import EVENT_NAMES, ViewerAPI


@pytest.fixture
def api(env):
    return env.viewer_api


def record(api, *names):
    """Subscribe to ``names``; returns the list of (name, payload) in delivery order."""
    seen = []
    for name in names:
        api.events.subscribe(name, lambda _n=name, **kw: seen.append((_n, kw)))
    return seen


def _from_thread(fn):
    caught = []

    def work():
        try:
            fn()
        except BaseException as exc:  # captured for the assertion
            caught.append(exc)

    t = threading.Thread(target=work, name="worker-x")
    t.start()
    t.join()
    return caught


# ---- A1, A2 ----------------------------------------------------------------


def test_entry_point_and_version(env):
    api = env.viewer_api
    assert isinstance(api, ViewerAPI)
    assert env.viewer_api is api
    assert api.api_version == "1.4" and isinstance(api.api_version, str)
    assert getattr(env, "viewer_api", None) is api


def test_layers_is_the_existing_layers_api(env, api):
    assert api.layers is env.layers_api
    assert isinstance(api.layers, LayersAPI)
    assert [i.id for i in api.layers.list_layers()] == ["base"]


def test_provisional_aliases_keep_working(env, api):
    rid = env.set_roi("rect", (0, 1, 0, 1))
    assert [r["id"] for r in env.rois()] == [rid]
    assert [r["id"] for r in api.rois.list()] == [rid]
    assert env.roi_timecourse() is not None
    env.clear_roi()
    assert api.rois.list() == []


# ---- A3 --------------------------------------------------------------------


def test_rois_add_list_remove_clear(env, api):
    a = api.rois.add("rect", (0, 1, 0, 1), axis=2, index=1)
    b = api.rois.add("ellipse", (4.0, 3.0, 2.5, 2.0))
    assert (a, b) == ("R1", "R2")
    rows = api.rois.list()
    assert [r["id"] for r in rows] == ["R1", "R2"]
    assert set(rows[0]) == {"id", "shape", "axis", "index", "thickness", "n", "color", "geometry"}
    assert rows[0]["shape"] == "rect" and rows[0]["axis"] == 2 and rows[0]["index"] == 1 and rows[0]["n"] == 4
    assert rows[0]["color"] != rows[1]["color"]
    api.rois.remove("R1")
    assert [r["id"] for r in api.rois.list()] == ["R2"]
    api.rois.clear()
    assert api.rois.list() == []
    api.rois.clear()  # an empty list is fine


def test_rois_errors(env, api):
    with pytest.raises(ValueError, match="roi_id: got 'R9'"):
        api.rois.remove("R9")
    with pytest.raises(ValueError, match="roi_id: got 'R9'"):
        api.rois.timecourse("R9")
    with pytest.raises(ValueError):
        api.rois.add("triangle", (0, 1, 0, 1))
    with pytest.raises(ValueError):
        api.rois.add("rect", (0, 1, 0, 1), axis=3)
    with pytest.raises(ValueError):
        api.rois.add("rect", (0, 1, 0, 1), axis=2, index=99)
    assert api.rois.list() == []


def test_roi_timecourse_mean_sd_sem_n(env, api):
    rid = api.rois.add("rect", (0, 1, 0, 1), axis=2, index=1)
    tc = api.rois.timecourse(rid)
    assert set(tc) == {"mean", "sd", "sem", "n"}
    assert len(tc["mean"]) == len(tc["sd"]) == len(tc["sem"]) == len(tc["n"]) == N
    assert tc["n"] == [4] * N
    old = env.roi_timecourse()
    assert tc["mean"] == pytest.approx(old["values"])
    for sd, sem, n in zip(tc["sd"], tc["sem"], tc["n"]):
        assert sem == pytest.approx(sd / math.sqrt(n))


def test_roi_timecourse_of_each_roi_and_pending(env, api):
    env.deferred = True
    first = api.rois.add("rect", (0, 1, 0, 1), axis=2, index=0)
    assert api.rois.timecourse(first) is None  # answer still pending
    with pytest.raises(TimeoutError):
        api.rois.timecourse(first, wait=True, timeout=0.05)
    env.deferred = False
    second = api.rois.add("rect", (0, 2, 0, 2), axis=2, index=0)
    assert api.rois.timecourse(second)["n"] == [9] * N


def test_label_timecourse_as_today(env, api):
    shape = env._viewer_volume.shape[:3]
    data = np.zeros(shape, dtype=np.uint8)
    data[1:3, 1:3, 1] = 2
    lid = api.layers.add_overlay(data, env._display_grid().affine, name="lab", kind="label")
    out = api.rois.label_timecourse(lid, 2)
    assert list(out) == [2] and len(out[2]) >= 1
    assert out == env.roi_timecourse(layer=lid, label=2)
    with pytest.raises(ValueError, match="layer: got"):
        api.rois.label_timecourse("nope")


# ---- A4 --------------------------------------------------------------------


def test_crosshair_get_and_set(env, api):
    api.view.crosshair = (1, 2, 3)
    st = env.state.viewer
    assert (st.x_index, st.y_index, st.z_index) == (1, 2, 3)
    assert api.view.crosshair == (1, 2, 3)


@pytest.mark.parametrize("bad", [(10, 0, 0), (0, 8, 0), (0, 0, 4), (-1, 0, 0), (0, 0)])
def test_crosshair_out_of_range_raises_and_does_not_clamp(env, api, bad):
    api.view.crosshair = (1, 2, 3)
    with pytest.raises(ValueError):
        api.view.crosshair = bad
    assert api.view.crosshair == (1, 2, 3)


def test_crosshair_non_integer_raises(env, api):
    with pytest.raises(ValueError, match="x: got"):
        api.view.crosshair = (1.5, 0, 0)
    with pytest.raises(ValueError, match="crosshair: got"):
        api.view.crosshair = 5


def test_frame_get_and_set(env, api):
    api.view.frame = 3
    assert api.view.frame == 3 == env.state.viewer.frame_index
    for bad in (N, -1):
        with pytest.raises(ValueError, match="frame: got"):
            api.view.frame = bad
    with pytest.raises(ValueError):
        api.view.frame = 1.0
    assert api.view.frame == 3


def test_extra_indices(env, api, monkeypatch):
    assert api.view.extra_indices == []
    api.view.extra_indices = []
    with pytest.raises(ValueError, match="extra_indices"):
        api.view.extra_indices = [0]
    monkeypatch.setattr(env, "_viewer_shape", (10, 8, 4, N, 3, 2))
    monkeypatch.setattr(env, "_render_viewer_views", lambda: None)
    env.state.viewer.extra_indices = [0, 0]
    api.view.extra_indices = [2, 1]
    assert api.view.extra_indices == [2, 1]
    for bad in ([3, 0], [0, 2], [0], [0, 0, 0], [-1, 0]):
        with pytest.raises(ValueError):
            api.view.extra_indices = bad
    assert api.view.extra_indices == [2, 1]


def test_space_get_and_set(env, api):
    assert api.view.space == env.state.viewer.space
    api.view.space = "raw"
    assert api.view.space == "raw" == env.state.viewer.space
    with pytest.raises(ValueError, match="space: got 'sky'"):
        api.view.space = "sky"
    assert api.view.space == "raw"


def test_scan_and_reco_read_and_show(env, api, monkeypatch):
    assert (api.view.scan_id, api.view.reco_id) == (1, 1)
    monkeypatch.setattr(env.dataset, "scan_entries", lambda: [(1, "a"), (2, "b")])
    monkeypatch.setattr(env.dataset, "reco_entries", lambda sid: [(1, "r1"), (3, "r3")])
    shown = []

    def select_scan(sid):
        shown.append(("scan", sid))
        env.state.dataset.selected_scan_id = sid

    monkeypatch.setattr(env, "action_select_scan", select_scan)
    monkeypatch.setattr(env, "action_select_reco", lambda rid: shown.append(("reco", rid)))
    api.view.show(2, 3)
    assert shown == [("scan", 2), ("reco", 3)]
    for scan, reco in ((9, None), (1, 7), (1.5, None)):
        with pytest.raises(ValueError):
            api.view.show(scan, reco)
    assert shown == [("scan", 2), ("reco", 3)]  # nothing changed on a bad call
    shown.clear()
    monkeypatch.setattr(env, "action_select_scan", lambda sid: shown.append(("scan", sid)))  # canceled
    api.view.show(1, 3)
    assert shown == [("scan", 1)]  # no reco is selected then


def test_view_setters_without_a_scan_raise(env, api):
    env._clear_viewer_volume()
    for setter in (
        lambda: setattr(api.view, "crosshair", (0, 0, 0)),
        lambda: setattr(api.view, "frame", 0),
        lambda: setattr(api.view, "extra_indices", []),
    ):
        with pytest.raises(ValueError, match="image: got"):
            setter()


# ---- A5 --------------------------------------------------------------------


def test_event_names_are_the_specified_set():
    assert set(EVENT_NAMES) == {
        "crosshair_changed", "frame_changed", "scan_changed", "roi_added", "roi_removed",
        "roi_changed", "viewer_ready", "viewer_invalidated", "external_opened", "external_closed", "derived_shown", "derived_closed",
        "window_changed", "underlay_changed", "roi_selected", "load_changed", "layout_changed",
        "registration_action", "registration_finished",
    }


def test_subscribe_validates(api):
    with pytest.raises(ValueError, match="name: got 'nope'"):
        api.events.subscribe("nope", lambda **kw: None)
    with pytest.raises(ValueError, match="callback: got"):
        api.events.subscribe("frame_changed", "not callable")
    with pytest.raises(ValueError, match="token: got"):
        api.events.unsubscribe(12345)


def test_tokens_are_distinct(api):
    t1 = api.events.subscribe("frame_changed", lambda **kw: None)
    t2 = api.events.subscribe("frame_changed", lambda **kw: None)
    assert t1 != t2


def test_crosshair_changed_from_api_and_from_the_ui(env, api):
    seen = record(api, "crosshair_changed")
    api.view.crosshair = (1, 2, 3)
    assert seen == [("crosshair_changed", {"x": 1, "y": 2, "z": 3})]
    env.on_viewer_axis_change("x", 4)  # a UI slider
    assert seen[-1] == ("crosshair_changed", {"x": 4, "y": 2, "z": 3})
    n = len(seen)
    env.on_viewer_axis_change("x", 4)  # no change, no event
    assert len(seen) == n


def test_frame_changed(env, api):
    seen = record(api, "frame_changed")
    api.view.frame = 2
    api.view.frame = 2  # same value: no event
    env.on_viewer_frame_change(4)
    assert seen == [("frame_changed", {"frame": 2}), ("frame_changed", {"frame": 4})]


def test_roi_events(env, api):
    seen = record(api, "roi_added", "roi_removed", "roi_changed")
    a = api.rois.add("rect", (0, 1, 0, 1), axis=2, index=1)
    b = api.rois.add("rect", (0, 1, 0, 1), axis=2, index=2)
    names = [n for n, _ in seen]
    assert names.count("roi_added") == 2
    assert ("roi_added", {"id": a}) in seen and ("roi_added", {"id": b}) in seen
    assert ("roi_changed", {"id": a}) in seen  # its timecourse answer arrived
    del seen[:]
    env.set_roi_color(a, "#123456")
    assert seen == [("roi_changed", {"id": a})]
    del seen[:]
    api.rois.remove(a)
    assert seen == [("roi_removed", {"id": a})]
    del seen[:]
    api.rois.clear()
    assert seen == [("roi_removed", {"id": b})]


def test_scan_changed_on_reco_and_scan_selection(env, api, monkeypatch):
    for name in ("_apply_subject_defaults_from_reco", "_update_params_summary", "_update_subject_summary",
                 "_refresh_convert_layout"):
        monkeypatch.setattr(env, name, lambda *a, **k: None)
    seen = record(api, "scan_changed")
    env.action_select_reco(1)
    assert seen == [("scan_changed", {"scan_id": 1, "reco_id": 1})]


def test_viewer_invalidated_fires_before_the_state_is_dropped(env, api):
    seen = []
    api.events.subscribe("viewer_invalidated", lambda **kw: seen.append(env._viewer_volume is not None))
    env._clear_viewer_volume()
    assert seen == [True]
    env._clear_viewer_volume()  # nothing shown any more: no second event
    assert seen == [True]


def test_viewer_ready_when_a_volume_arrives(env, api):
    seen = record(api, "viewer_ready")
    env._clear_viewer_volume()
    env._request_viewer_volume()
    assert len(seen) == 1
    name, payload = seen[0]
    assert name == "viewer_ready" and payload["scan_id"] == 1 and payload["reco_id"] == 1
    assert payload["shape"][:3] == env._viewer_volume.shape[:3]


def test_invalidated_comes_before_ready(env, api):
    seen = record(api, "viewer_invalidated", "viewer_ready")
    env._clear_viewer_volume()
    env._request_viewer_volume()
    assert [n for n, _ in seen] == ["viewer_invalidated", "viewer_ready"]


def test_unsubscribe_stops_delivery(env, api):
    seen = []
    token = api.events.subscribe("frame_changed", lambda **kw: seen.append(kw))
    api.view.frame = 1
    api.events.unsubscribe(token)
    api.view.frame = 2
    assert seen == [{"frame": 1}]
    with pytest.raises(ValueError, match="token: got"):
        api.events.unsubscribe(token)


def test_unsubscribe_inside_a_callback(env, api):
    seen = []
    box = {}

    def once(**kw):
        seen.append(kw)
        api.events.unsubscribe(box["t"])

    box["t"] = api.events.subscribe("frame_changed", once)
    api.view.frame = 1
    api.view.frame = 2
    assert seen == [{"frame": 1}]


def test_failing_callback_is_logged_and_never_stops_the_viewer(env, api, caplog):
    seen = []

    def boom(**kw):
        raise RuntimeError("extension bug")

    api.events.subscribe("frame_changed", boom)
    api.events.subscribe("frame_changed", lambda **kw: seen.append(kw))
    with caplog.at_level(logging.ERROR, logger="brkraw_viewer.viewer_api"):
        api.view.frame = 3
    assert env.state.viewer.frame_index == 3  # the viewer moved on
    assert seen == [{"frame": 3}]  # the next subscriber still ran
    assert "extension bug" in caplog.text
    api.view.frame = 4  # and it keeps working
    assert seen[-1] == {"frame": 4}


def test_callbacks_run_on_the_main_thread(env, api):
    threads = []
    api.events.subscribe("frame_changed", lambda **kw: threads.append(threading.current_thread()))
    api.view.frame = 1
    assert threads == [threading.main_thread()]


def test_no_subscriber_no_cost(env):
    assert not hasattr(env, "_viewer_api")
    env.on_viewer_frame_change(1)  # events without the API in use must not fail
    env._emit_viewer_event("frame_changed", frame=1)


# ---- A6 --------------------------------------------------------------------


def test_every_call_refuses_another_thread(env, api):
    rid = api.rois.add("rect", (0, 1, 0, 1))
    token = api.events.subscribe("frame_changed", lambda **kw: None)
    calls = {
        "layers": lambda: api.layers,
        "rois.list": lambda: api.rois.list(),
        "rois.add": lambda: api.rois.add("rect", (0, 1, 0, 1)),
        "rois.remove": lambda: api.rois.remove(rid),
        "rois.clear": lambda: api.rois.clear(),
        "rois.timecourse": lambda: api.rois.timecourse(rid),
        "rois.label_timecourse": lambda: api.rois.label_timecourse("x"),
        "view.crosshair get": lambda: api.view.crosshair,
        "view.crosshair set": lambda: setattr(api.view, "crosshair", (0, 0, 0)),
        "view.frame get": lambda: api.view.frame,
        "view.frame set": lambda: setattr(api.view, "frame", 0),
        "view.extra get": lambda: api.view.extra_indices,
        "view.extra set": lambda: setattr(api.view, "extra_indices", []),
        "view.scan_id": lambda: api.view.scan_id,
        "view.reco_id": lambda: api.view.reco_id,
        "view.show": lambda: api.view.show(1),
        "view.space get": lambda: api.view.space,
        "view.space set": lambda: setattr(api.view, "space", "raw"),
        "events.subscribe": lambda: api.events.subscribe("frame_changed", lambda **kw: None),
        "events.unsubscribe": lambda: api.events.unsubscribe(token),
    }
    for label, call in calls.items():
        caught = _from_thread(call)
        assert len(caught) == 1 and isinstance(caught[0], RuntimeError), label
        assert "thread" in str(caught[0]), label
    # nothing changed off-thread
    assert [r["id"] for r in api.rois.list()] == [rid]
    api.events.unsubscribe(token)  # the token survived
