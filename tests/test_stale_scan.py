"""A scan of the study opened before is never used for the present one (controller, no Tk window).

Two made studies with the same scan and reco numbers; B differs in pose, TR, cycles, slice position, protocol
and acquisition time.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import dataset as dataset_module
from brkraw_viewer.app.controller import underlay as underlay_module
from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, LoadVolumeResult
from synth_study import make_study
from test_roi_timecourse import _View, env  # noqa: F401

FACTS = {"A": ("Head_Supine", 1000, 2, "10:10:10", "0 0 0"), "B": ("Head_Prone", 3000, 4, "11:22:33", "5 5 0")}


def _study(root: Path, name: str, scans=(1,)) -> Path:
    pose, tr, cycles, clock, origin = FACTS[name]
    path = make_study(root / name, {sid: (f"M{name}", cycles) for sid in scans})
    for sid in scans:
        visu = path / str(sid) / "pdata" / "1" / "visu_pars"
        text = visu.read_text().replace("Head_Supine", pose)
        text = text.replace(" ".join(["0 0 0"] * cycles), " ".join([origin] * cycles))
        visu.write_text(text.replace("##END=", f"##$VisuAcqRepetitionTime=( 1 )\n{tr}\n##$VisuAcqScanTime={tr * cycles}\n##END="))
        acqp = path / str(sid) / "acqp"
        acqp.write_text(acqp.read_text().replace("T10:10:10", f"T{clock}"))
    return path


@pytest.fixture
def studies(tmp_path):
    return _study(tmp_path, "A"), _study(tmp_path, "B")


@pytest.fixture
def ctrl(env, monkeypatch):  # noqa: F811
    del env._resolve_cycle_frames  # the fixture fixes the number; here it is read from the scan
    env.submitted.clear()
    env.serve = env._worker.submit  # the worker's answer to one request
    env._worker = SimpleNamespace(submit=env.submitted.append, log_queue=None)  # nothing is answered by itself
    env._view = _View()
    env.state.dataset.path = None
    env.state.dataset.selected_scan_id = env.state.dataset.selected_reco_id = None
    rules = dataset_module.brkapi.rules
    monkeypatch.setattr(env.dataset, "_load_rules", lambda: {
        "converter_hook": [], "info_spec": [{"when": "MA_proto", "use": "a"}, {"when": "MB_proto", "use": "b"}]})
    monkeypatch.setattr(rules, "select_rule_use", lambda scan, *a, **k: "hook-" + _protocol(scan))
    monkeypatch.setattr(rules, "rule_matches", lambda scan, rule, **k: rule["when"] == _protocol(scan))
    monkeypatch.setattr(dataset_module.brkapi.addon_manager, "resolve_spec_reference", lambda use, **k: use)
    return env


def _protocol(scan) -> str:
    return str(scan.acqp.get("ACQ_protocol_name")).strip("<> ")


def _values(c) -> dict:
    d = c.dataset
    link = c._center_affines((1, 1, 0), ("scanner", None, None), (False, False, False))
    return {
        "pose": c.state.viewer.subject_pose,
        "tr": c.repetition_time(),
        "cycles": c._resolve_cycle_frames(),
        "params": repr(d.params_summary(1)),
        "hook": d.get_converter_hook_name(1),
        "spec": d.resolve_addon_spec(1, "info_spec"),
        "link": np.asarray(link[0]).round(3).tolist(),
        "time": d.scan_rows()[0]["time"],
    }


@pytest.mark.parametrize("close_first", [False, True])
def test_every_value_belongs_to_the_open_study(ctrl, studies, close_first):
    a, b = studies
    ctrl.action_open_dataset(b)
    fresh = _values(ctrl)
    ctrl.action_close_dataset()
    ctrl.action_open_dataset(a)
    first = _values(ctrl)
    assert not [k for k in fresh if fresh[k] == first[k]]  # the two studies differ in every value
    if close_first:
        ctrl.action_close_dataset()
    ctrl.action_open_dataset(b)
    assert _values(ctrl) == fresh


def test_reload_reads_the_scan_again_and_a_broken_study_keeps_the_present_one(ctrl, studies, tmp_path):
    a, _b = studies
    ctrl.action_open_dataset(a)
    scan = ctrl.dataset.get_scan(1)
    with pytest.raises(Exception):
        ctrl.action_open_dataset(tmp_path / "no-such-study")
    assert ctrl.dataset.get_scan(1) is scan
    ctrl.action_open_dataset(a)
    assert ctrl.dataset.get_scan(1) is not scan


def _listen(c, seen):
    def look(event):
        # a listener's errors are only logged: note what it finds, the test judges it
        ds = c.state.dataset
        given = None
        if not c.external_mode:  # a shown file is the series then
            try:
                given = c.viewer_api.get_series(timeout=0)
            except ValueError:
                pass
            except TimeoutError as exc:
                given = exc  # a request went out
        seen.append((event, ds.path == c.dataset.summary.path, ds.selected_scan_id, ds.selected_reco_id,
                     c._ul_choice, given))

    c._layers.subscribe(lambda event, lid, detail: look(event) if event == "layer_removed" else None)
    for name in ("underlay_changed", "external_closed"):
        c.viewer_api.events.subscribe(name, lambda n=name, **kw: look(n))


@pytest.mark.parametrize("shown_file", [False, True])
def test_a_listener_during_the_open_is_never_given_the_old_scan_number(ctrl, studies, shown_file):
    a, b = studies
    ctrl.action_open_dataset(a)
    ctrl._add_array_layer(np.ones((4, 4, 1), np.float32), np.eye(4), name="map", kind="image")
    ctrl._ul_choice = (1, 1)
    if shown_file:
        ctrl.open_external(np.ones((4, 4, 2), np.float32), np.eye(4), name="file", keep_dataset=True)
        ctrl._scan_behind = {"scan": 1, "reco": 1, "space": ctrl.state.viewer.space}
        ctrl._ul_choice = (1, 1)
    seen: list = []
    _listen(ctrl, seen)
    ctrl.action_open_dataset(b)
    events = [s[0] for s in seen]
    assert "layer_removed" in events and "underlay_changed" in events
    assert ("external_closed" in events) is shown_file
    assert [s[1:] for s in seen] == [(True, None, None, None, None)] * len(seen)


def _answer(job_id):
    return LoadVolumeResult(job_id=job_id, shm_name=None, shape=(), dtype="", affine=None,
                            slicepacks=1, frames=1, error="old study failed")


@pytest.mark.parametrize("change", ["open", "close", "reload"])
def test_an_answer_on_the_way_for_the_study_before_is_not_taken(ctrl, studies, change):
    a, b = studies
    ctrl.action_open_dataset(a)
    old = [r for r in ctrl.submitted if isinstance(r, LoadVolumeRequest)][-1].job_id
    ctrl._series_jobs["viewer-series-old"] = None
    said: list = []
    ctrl._view = _View()
    if change == "open":
        ctrl.action_open_dataset(b)
    elif change == "close":
        ctrl.action_close_dataset()
    else:
        ctrl.on_refresh()
    assert ctrl._series_jobs["viewer-series-old"][0] == "err"
    ctrl._view.set_status = said.append
    ctrl._on_volume_result(_answer(old))
    ctrl._on_volume_result(_answer("viewer-series-old"))
    assert said == []


def test_reload_asks_again_and_reads_the_underlay_again(ctrl, studies):
    a, _b = studies
    ctrl.action_open_dataset(a)
    ctrl._memory_confirmed.add(ctrl._memory_choice_key())
    ctrl.__dict__["_roi_link_cache"] = {"old": None}
    ctrl._ul_choice = (1, 1)
    ctrl._underlay = {"space_key": ctrl._underlay_space_key(), "data": np.zeros((4, 4, 1))}
    ctrl.submitted.clear()
    ctrl.on_refresh()
    assert not ctrl._memory_confirmed and "old" not in ctrl.__dict__.get("_roi_link_cache", {})
    assert [r for r in ctrl.submitted if str(getattr(r, "job_id", "")).startswith("underlay-")]


# ----- what is on the way when the study is reloaded, replaced or closed -----


def _asked(c, prefix):
    return [r for r in c.submitted if str(getattr(r, "job_id", "")).startswith(prefix)][-1]


@pytest.fixture
def on_the_way(ctrl, studies, monkeypatch):
    """Study A shown; ``serve(request)`` has the worker answer one that was held back."""
    ctrl.action_open_dataset(studies[0])
    ctrl.serve(_asked(ctrl, "viewer-load"))
    freed: list = []
    for module in (viewer_module, underlay_module):
        real = module.release_shared_array
        monkeypatch.setattr(module, "release_shared_array", lambda name, r=real: (freed.append(name), r(name)))
    ctrl.freed = freed
    return ctrl


def _change(c, studies, change):
    if change == "open":
        c.action_open_dataset(studies[1])
    elif change == "close":
        c.action_close_dataset()
    else:
        c.on_refresh()


def _images(c):
    return [lid for lid in c._layers.ids() if lid != "base"]


def test_reload_keeps_the_listed_layers_and_their_data(on_the_way):
    c = on_the_way
    mine = c._add_array_layer(np.full(c._viewer_volume.shape[:3], 5.0, np.float32), np.eye(4), name="map", kind="image")
    c.add_scan_layer(1, 1)
    c.serve(_asked(c, "scanlayer-"))
    before = {lid: np.array(c._layer_data[lid]) for lid in _images(c)}
    assert len(before) == 2 and mine in before
    c.on_refresh()
    c.serve(_asked(c, "viewer-load"))
    assert _images(c) == list(before)
    for lid, data in before.items():
        np.testing.assert_array_equal(c._layer_data[lid], data)


@pytest.mark.parametrize("picture_first", [False, True])
def test_an_image_layer_still_loading_is_added_once_after_a_reload(on_the_way, picture_first):
    c = on_the_way
    c.add_scan_layer(1, 1)
    c.serve(_asked(c, "scanlayer-"))  # what it gives without a Reload
    (lid,) = _images(c)
    expected = np.array(c._layer_data[lid])
    c._layers.remove(lid)
    c._drop_layer_data(lid)

    c.add_scan_layer(1, 1)
    request = _asked(c, "scanlayer-")
    c.on_refresh()
    picture = _asked(c, "viewer-load")
    for held in [picture, request] if picture_first else [request, picture]:
        c.serve(held)
    (added,) = _images(c)
    np.testing.assert_array_equal(c._layer_data[added], expected)


@pytest.mark.parametrize("change", ["open", "close"])
def test_an_image_layer_still_loading_is_dropped_with_its_study(on_the_way, studies, change):
    c = on_the_way
    c.add_scan_layer(1, 1)
    request = _asked(c, "scanlayer-")
    _change(c, studies, change)
    c.freed.clear()
    c.serve(request)
    assert _images(c) == [] and c.freed


@pytest.mark.parametrize("change", ["open", "close", "reload"])
def test_a_picture_asked_before_is_not_taken_and_its_memory_is_freed(on_the_way, studies, change):
    c = on_the_way
    c._request_viewer_volume()
    request = _asked(c, "viewer-load")
    _change(c, studies, change)
    shown = c._viewer_volume
    c.freed.clear()
    c.serve(request)
    assert c._viewer_volume is shown and c.freed


@pytest.mark.parametrize("change", ["open", "close", "reload"])
def test_a_get_series_that_still_waits_ends_with_an_error(on_the_way, studies, monkeypatch, change):
    c = on_the_way
    pumped: list = []

    def pump():
        if not pumped:
            pumped.append(True)
            _change(c, studies, change)

    def submit(request, serve=c._worker.submit):
        if str(getattr(request, "job_id", "")).startswith("viewer-series"):
            held.append(request)
        else:
            serve(request)

    held: list = []
    monkeypatch.setattr(c, "_pump_events", pump)
    monkeypatch.setattr(c._worker, "submit", submit)
    with pytest.raises(ValueError, match="ask again"):
        c.get_series(timeout=5)
    c.freed.clear()
    c.serve(held[0])  # the old series arrives later
    assert c.freed and not c._series_jobs
