"""viewer_api 1.1 (notes/G-beta/viewer-b3-api.md): rois.selected/update, timecourse, view.layout and friends,
loading, movie and the events roi_selected, load_changed, layout_changed.

Headless parts use the phantom controller (``env``) and the preview controller (``penv``); the parts that
check the control on the screen use the real Tk window (``gui``, run under xvfb with BRKRAW_VIEWER_SMOKE=1).
"""
from __future__ import annotations

import threading

import numpy as np
import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: headless controller on a 4D phantom)
from test_paint_tool_gui import gui  # noqa: F401  (fixture: real Tk window)
from test_preview_fullload import N as PN, penv  # noqa: F401  (fixture: scan opened as a preview)
from brkraw_viewer.app.controller.viewer_api import API_VERSION, EVENT_NAMES


def record(api, *names):
    seen = []
    for name in names:
        api.events.subscribe(name, lambda _n=name, **kw: seen.append((_n, kw)))
    return seen


def _from_thread(fn):
    caught = []

    def work():
        try:
            fn()
        except BaseException as exc:
            caught.append(exc)

    t = threading.Thread(target=work, name="worker-x")
    t.start()
    t.join()
    return caught


def test_version_and_event_names():
    assert API_VERSION == "1.2"
    assert {"roi_selected", "load_changed", "layout_changed"} <= set(EVENT_NAMES)


# ---- P1 rois.selected / update ----------------------------------------------


def test_rois_selected_read_set_and_event(env):
    api = env.viewer_api
    seen = record(api, "roi_selected")
    assert api.rois.selected is None
    a = api.rois.add("rect", (0, 1, 0, 1))
    b = api.rois.add("rect", (2, 3, 2, 3))
    assert api.rois.selected == b
    api.rois.selected = a
    assert api.rois.selected == a and env._active_roi_id == a
    api.rois.selected = None
    assert api.rois.selected is None and env._active_roi_id is None
    assert [kw["id"] for n, kw in seen] == [a, b, a, None]
    api.rois.selected = None  # no change, no event
    assert len(seen) == 4
    with pytest.raises(ValueError, match="roi_id"):
        api.rois.selected = "R99"
    assert api.rois.selected is None


def test_rois_update_redraws_in_place(env):
    api = env.viewer_api
    rid = api.rois.add("rect", (0, 1, 0, 1), axis=2, index=1)
    colour = api.rois.list()[0]["colour"]
    seen = record(api, "roi_changed", "roi_added")
    api.rois.update(rid, geometry=(0, 3, 0, 3))
    n1 = len(seen)
    assert n1 >= 1
    row = api.rois.list()[0]
    assert row["id"] == rid and row["colour"] == colour and row["n"] == 16 and row["thickness"] == 1
    api.rois.update(rid, thickness=3)
    n2 = len(seen)
    assert n2 > n1
    row = api.rois.list()[0]
    assert row["thickness"] == 3 and row["n"] > 16
    api.rois.update(rid, index=2, axis=2)
    assert len(seen) > n2
    assert api.rois.list()[0]["index"] == 2
    assert all(n == "roi_changed" and kw["id"] == rid for n, kw in seen) and len(api.rois.list()) == 1
    assert api.rois.timecourse(rid, wait=True, timeout=5) is not None


def test_rois_update_bad_input_changes_nothing(env):
    api = env.viewer_api
    rid = api.rois.add("rect", (0, 1, 0, 1))
    before = api.rois.list()
    for key, kw in (("thickness", {"thickness": 2}), ("thickness", {"thickness": 0}), ("axis", {"axis": 7}),
                    ("index", {"index": 99}), ("geometry", {"geometry": (0, 1)}),
                    ("geometry", {"geometry": (0, 1, float("nan"), 1)})):
        with pytest.raises(ValueError, match=key):
            api.rois.update(rid, **kw)
    with pytest.raises(ValueError, match="roi_id"):
        api.rois.update("R9", thickness=1)
    assert api.rois.list() == before
    assert env._roi_replace is None


# ---- P2 timecourse -----------------------------------------------------------


def test_timecourse_panel_follows_the_api(gui):
    api = gui.ctrl.viewer_api
    panel = gui.win.viewer_timecourse_panel()
    assert api.timecourse.is_open is (not panel.folded)
    api.timecourse.is_open = False
    assert api.timecourse.is_open is False and panel.folded
    folded_text = str(panel.fold_handle.cget("text"))
    api.timecourse.is_open = True
    assert api.timecourse.is_open is True and not panel.folded
    assert str(panel.fold_handle.cget("text")) != folded_text  # the handle follows
    api.timecourse.is_open = False
    assert panel.folded
    assert api.timecourse.selected == "voxel"
    rid = api.rois.add("rect", (0, 1, 0, 1))
    gui.root.update()
    assert api.timecourse.selected == rid and panel.current == rid
    api.timecourse.selected = "voxel"
    gui.root.update()
    assert panel.current == "voxel" and api.rois.selected is None
    api.timecourse.selected = rid
    gui.root.update()
    assert panel.current == rid and api.rois.selected == rid
    with pytest.raises(ValueError, match="selected"):
        api.timecourse.selected = "R42"
    with pytest.raises(ValueError, match="is_open"):
        api.timecourse.is_open = "yes"


def test_timecourse_without_window(env):
    api = env.viewer_api
    assert api.timecourse.is_open is False
    assert api.timecourse.selected == "voxel"
    with pytest.raises(ValueError, match="window"):
        api.timecourse.is_open = True


# ---- P3 view -----------------------------------------------------------------


def test_view_layout_single_view_follow_the_icons(gui):
    api = gui.ctrl.viewer_api
    lay = gui.right.viewport_layout()
    seen = record(api, "layout_changed")
    assert api.view.layout == "2x2"
    api.view.layout = "single"
    gui.root.update()
    assert lay.layout == "single" and lay.toggles.value == "single" and api.view.layout == "single"
    api.view.single_view = "x"
    gui.root.update()
    assert lay.single == "x" and api.view.single_view == "x"
    picked = [k for k, b in gui.right._picker_buttons.items() if str(b.cget("background")) == "#3478f6"]
    assert picked == ["x"]
    api.view.layout = "mosaic"
    gui.root.update()
    assert lay.toggles.value == "mosaic"
    assert seen == [
        ("layout_changed", {"layout": "single", "single_view": "z"}),
        ("layout_changed", {"layout": "single", "single_view": "x"}),
        ("layout_changed", {"layout": "mosaic", "single_view": "x"}),
    ]
    lay.toggles.select("2x2")  # the icon click fires the same event
    gui.root.update()
    assert seen[-1][1]["layout"] == "2x2" and api.view.layout == "2x2"
    with pytest.raises(ValueError, match="layout"):
        api.view.layout = "grid"
    with pytest.raises(ValueError, match="single_view"):
        api.view.single_view = "w"


def test_view_fit_and_direction_labels(gui):
    api = gui.ctrl.viewer_api
    gui.ctrl.on_viewer_zoom_change(2.5)
    gui.root.update()
    api.view.fit()
    assert gui.ctrl.state.viewer.zoom == 1.0
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    assert api.view.direction_labels is True and top._dir_labels_var.get() is True
    api.view.direction_labels = False
    gui.root.update()
    assert api.view.direction_labels is False and top._dir_labels_var.get() is False
    api.view.direction_labels = True
    assert top._dir_labels_var.get() is True
    with pytest.raises(ValueError, match="direction_labels"):
        api.view.direction_labels = 1


def test_view_layout_without_window_uses_the_saved_choice(env):
    api = env.viewer_api
    assert api.view.layout == "1x3" and api.view.single_view == "z"
    seen = record(api, "layout_changed")
    saved = []
    env.on_viewport_layout_change = lambda pref, _orig=env.on_viewport_layout_change: (saved.append(pref), _orig(pref))
    api.view.layout = "single"
    assert saved and saved[0]["layout"] == "single" and seen


# ---- P4 loading --------------------------------------------------------------


def test_loading_state_full_load_and_events(penv):
    api = penv.viewer_api
    seen = record(api, "load_changed")
    assert api.loading.state == {"mode": "preview", "frames": PN, "percent": None}
    assert api.loading.full_load(wait=True, timeout=10) is True
    assert api.loading.state == {"mode": "none", "frames": PN, "percent": None}
    assert not penv._in_preview()
    modes = [kw["mode"] for _, kw in seen]
    assert modes[-1] == "none" and "loading" in modes
    assert all(kw["frames"] == PN for _, kw in seen)
    assert api.loading.full_load() is True  # all frames loaded: a no-op
    assert api.loading.full_load(wait=True) is True
    api.loading.cancel()  # nothing runs: a no-op


def test_loading_state_while_loading_and_cancel(penv):
    api = penv.viewer_api
    penv._full_job_id = "fullload-x"
    penv._full_percent = 40.0
    assert api.loading.state == {"mode": "loading", "frames": PN, "percent": 40.0}
    calls = []
    penv._worker.cancel_full_load = lambda: calls.append(1)
    api.loading.cancel()
    assert calls == [1]
    assert api.loading.full_load() is True  # already running
    with pytest.raises(TimeoutError):
        api.loading.full_load(wait=True, timeout=0.05)
    penv._full_job_id = None
    with pytest.raises(ValueError, match="Full load"):
        _end_without_frames(api, penv)


def _end_without_frames(api, penv):
    penv._full_job_id = "fullload-y"
    penv._pump_events = lambda: setattr(penv, "_full_job_id", None)  # the job ends, still a preview
    api.loading.full_load(wait=True, timeout=2)


def test_full_load_that_cannot_start_returns_false(penv):
    penv.state.dataset.path = None
    assert penv._in_preview()
    assert penv.viewer_api.loading.full_load() is False


# ---- P5 movie ----------------------------------------------------------------


def test_movie_export_writes_the_frames(gui, tmp_path):
    from PIL import Image

    api = gui.ctrl.viewer_api
    out = tmp_path / "m.png"
    n = api.movie.export(out, view="xy", axis="frame", fps=5)
    assert n == 3 and out.exists()
    with Image.open(out) as im:
        assert getattr(im, "n_frames", 1) == 3
    n = api.movie.export(tmp_path / "s.png", view="xy", axis="frame", start=1, scale=2)
    assert n == 2
    n = api.movie.export(tmp_path / "t.png", view="xz", axis="z", start=0, stop=6, step=2)
    assert n == 3
    g = tmp_path / "g"  # the suffix is added; gif by fmt
    assert api.movie.export(g, view="zy", axis="frame", fmt="gif") == 3
    assert (tmp_path / "g.gif").exists()
    assert gui.ctrl.state.viewer.frame_index == 0  # the viewer is put back


def test_movie_export_bad_input(gui, tmp_path):
    api = gui.ctrl.viewer_api
    p = tmp_path / "x.png"
    bad = [
        {"view": "mosaic", "axis": "frame"},
        {"view": "xy", "axis": "t"},
        {"view": "xy", "axis": "frame", "start": 3},
        {"view": "xy", "axis": "frame", "start": 2, "stop": 2},
        {"view": "xy", "axis": "frame", "stop": 9},
        {"view": "xy", "axis": "frame", "step": 0},
        {"view": "xy", "axis": "frame", "fps": 0},
        {"view": "xy", "axis": "frame", "fps": 61},
        {"view": "xy", "axis": "frame", "scale": 9},
        {"view": "xy", "axis": "frame", "scale": 1.5},
        {"view": "xy", "axis": "frame", "fmt": "mp4"},
    ]
    for kw in bad:
        with pytest.raises(ValueError):
            api.movie.export(p, **kw)
    with pytest.raises(ValueError, match="path"):
        api.movie.export("", view="xy", axis="frame")
    assert not p.exists()


def test_movie_frame_axis_from_a_preview_is_refused(gui, tmp_path):
    gui.ctrl.viewer_frame_ready = lambda: False
    api = gui.ctrl.viewer_api
    with pytest.raises(ValueError, match="Full load"):
        api.movie.export(tmp_path / "p.png", view="xy", axis="frame")
    assert not (tmp_path / "p.png").exists()
    assert api.movie.export(tmp_path / "z.png", view="xy", axis="z") > 0  # a slice axis needs no frames


def test_movie_without_window(env, tmp_path):
    with pytest.raises(ValueError, match="window"):
        env.viewer_api.movie.export(tmp_path / "a.png", view="xy", axis="frame")


# ---- main thread only ----------------------------------------------------------


def test_every_new_call_refuses_another_thread(env, tmp_path):
    api = env.viewer_api
    rid = api.rois.add("rect", (0, 1, 0, 1))
    calls = {
        "rois.selected get": lambda: api.rois.selected,
        "rois.selected set": lambda: setattr(api.rois, "selected", None),
        "rois.update": lambda: api.rois.update(rid, thickness=3),
        "timecourse.is_open get": lambda: api.timecourse.is_open,
        "timecourse.is_open set": lambda: setattr(api.timecourse, "is_open", True),
        "timecourse.selected get": lambda: api.timecourse.selected,
        "timecourse.selected set": lambda: setattr(api.timecourse, "selected", "voxel"),
        "view.layout get": lambda: api.view.layout,
        "view.layout set": lambda: setattr(api.view, "layout", "single"),
        "view.single_view get": lambda: api.view.single_view,
        "view.single_view set": lambda: setattr(api.view, "single_view", "x"),
        "view.fit": api.view.fit,
        "view.direction_labels get": lambda: api.view.direction_labels,
        "view.direction_labels set": lambda: setattr(api.view, "direction_labels", False),
        "loading.state": lambda: api.loading.state,
        "loading.full_load": api.loading.full_load,
        "loading.cancel": api.loading.cancel,
        "movie.export": lambda: api.movie.export(tmp_path / "a.png", view="xy", axis="frame"),
    }
    for label, call in calls.items():
        caught = _from_thread(call)
        assert len(caught) == 1 and isinstance(caught[0], RuntimeError), label
        assert "thread" in str(caught[0]), label
    assert api.rois.list()[0]["thickness"] == 1 and api.view.layout == "1x3"
