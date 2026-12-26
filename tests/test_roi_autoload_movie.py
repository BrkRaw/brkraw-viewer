"""WI-0650: automatic Full load for a ROI drawn on a preview; no Frame movie or playback from a preview.

The controller tests reuse the preview phantom of test_preview_fullload.py; the panel and dialog tests use the
4D phantom window of test_paint_tool_gui.py (Xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

import pytest

from brkraw_viewer.app.controller.viewer import FULL_NEEDED_TEXT
from brkraw_viewer.app.workers.protocol import FullLoadRequest, FullLoadResult
from test_paint_tool_gui import N, gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_preview_fullload import N as PN, _Win, penv  # noqa: F401  (fixture: controller on a preview)


def _full_requests(ctrl):
    return [r for r in ctrl.submitted if isinstance(r, FullLoadRequest)]


def _hold_worker(ctrl):
    """A worker that takes requests and never answers: the Full load stays running."""
    ctrl._worker.submit = lambda req: ctrl.submitted.append(req)


# ---- P1: a ROI drawn by hand starts the Full load -------------------------------------------------


def test_a_drawn_roi_loads_every_frame_and_shows_its_timecourse(penv):
    assert penv._in_preview()
    penv.on_viewer_roi_set("rect", (0, 2, 0, 2), 2)
    assert len(_full_requests(penv)) == 1
    assert penv._is_full() and not penv._in_preview()
    ans = penv.roi_timecourse()
    assert ans is not None and len(ans["values"]) == PN  # no other click


def test_the_roi_tab_says_all_frames_are_loading_then_needs_a_full_load_after_cancel(penv):
    _hold_worker(penv)
    penv.on_viewer_roi_set("rect", (0, 2, 0, 2), 2)
    roi = penv._roi
    win = roi["win"] = _Win()
    penv._refresh_roi_full_messages()
    assert penv._full_job_id is not None and "Loading all frames" in win.message
    penv._on_full_load_progress(type("P", (), {"job_id": penv._full_job_id, "done": 3, "total": 6})())
    assert "50 %" in win.message
    penv._on_full_load_result(FullLoadResult(job_id=penv._full_job_id, cancelled=True))
    assert win.message == FULL_NEEDED_TEXT
    # the same ROI does not start the load again by itself ...
    penv._request_roi(roi)
    penv._sync_roi()
    assert len(_full_requests(penv)) == 1
    # ... a newly drawn one does
    penv.on_viewer_roi_set("rect", (1, 3, 0, 2), 2)
    assert len(_full_requests(penv)) == 2


def test_an_error_also_leaves_the_full_load_needed_text(penv):
    _hold_worker(penv)
    penv.on_viewer_roi_set("rect", (0, 2, 0, 2), 2)
    win = penv._roi["win"] = _Win()
    penv._on_full_load_result(FullLoadResult(job_id=penv._full_job_id, error="boom"))
    assert win.message == FULL_NEEDED_TEXT and penv._in_preview()
    assert len(_full_requests(penv)) == 1


def test_a_roi_drawn_while_a_full_load_runs_starts_no_second_one(penv):
    _hold_worker(penv)
    penv.on_viewer_roi_set("rect", (0, 2, 0, 2), 2)
    penv.on_viewer_roi_set("rect", (1, 3, 0, 2), 2)
    penv.on_viewer_roi_add()
    assert len(_full_requests(penv)) == 1


def test_a_single_frame_scan_loads_nothing_extra(penv):
    penv._viewer_frames = 1
    penv._viewer_raw_volume = penv._viewer_raw_volume[..., :1]
    penv.on_viewer_roi_set("rect", (0, 2, 0, 2), 2)
    assert _full_requests(penv) == []


def test_the_api_roi_does_not_load_and_its_blocking_call_still_raises(penv):
    penv.set_roi("rect", (0, 2, 0, 2), axis=2)
    assert _full_requests(penv) == [] and penv._in_preview()
    with pytest.raises(ValueError, match="Full load needed"):
        penv.roi_timecourse(wait=True, timeout=0.1)


def test_the_crosshair_never_starts_a_full_load(penv):
    penv.on_viewer_jump(1, 1, 1)
    assert _full_requests(penv) == []


# ---- P2: no Frame movie or playback from a preview -------------------------------------------------


def test_the_controller_says_when_frames_are_missing(penv):
    assert penv.viewer_frame_ready() is False
    assert penv.viewer_request_frames() is True
    assert len(_full_requests(penv)) == 1 and penv.viewer_frame_ready() is True


def _preview_gui(gui, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(gui.ctrl, "viewer_frame_ready", lambda: False, raising=False)  # frames are really missing
    monkeypatch.setattr(gui.ctrl, "viewer_request_frames", lambda: asked.append(1) or True, raising=False)
    return asked


def test_play_in_preview_is_off_and_starts_no_full_load(gui, monkeypatch):
    asked = _preview_gui(gui, monkeypatch)
    gui.right.set_play_axis("frame")
    assert gui.right.play_button.instate(["disabled"])
    gui.right.play_button.invoke()
    gui.right._toggle_play()
    assert asked == [] and not gui.right._player.playing


def _axis_gui(gui, monkeypatch):  # noqa: F811
    st = {"ready": False, "loading": False, "asked": 0}

    def ask():
        st["asked"] += 1
        st["loading"] = True
        return True

    monkeypatch.setattr(gui.ctrl, "viewer_frame_ready", lambda: st["ready"], raising=False)
    monkeypatch.setattr(gui.ctrl, "viewer_frames_loading", lambda: st["loading"], raising=False)
    monkeypatch.setattr(gui.ctrl, "viewer_request_frames", ask, raising=False)
    return st


def _choices(dlg):
    return [str(v) for v in dlg.axis_box.cget("values")]


def test_save_movie_on_the_frame_axis_is_off_in_preview_until_the_full_load(gui, monkeypatch):
    st = _axis_gui(gui, monkeypatch)
    gui.right.set_play_axis("frame")
    button = gui.right.save_movie_button
    assert button.instate(["disabled"]) and button.tooltip.text == "needs Full load"
    button.invoke()
    assert gui.right.open_movie_dialog() is None and st["asked"] == 0
    st["ready"] = True
    gui.right.set_load_state({"mode": "full"})
    assert button.instate(["!disabled"]) and button.tooltip.text == "Save movie..."
    dlg = gui.right.open_movie_dialog()
    assert dlg is not None and "Frame" in _choices(dlg) and not dlg.save_button.instate(["disabled"])
    dlg.destroy()


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_save_movie_works_on_a_slice_axis_in_preview_without_a_frame_choice(gui, monkeypatch, axis):
    st = _axis_gui(gui, monkeypatch)
    gui.right.set_play_axis(axis)
    button = gui.right.save_movie_button
    assert button.instate(["!disabled"]) and button.tooltip.text == "Save movie..."
    dlg = gui.right.open_movie_dialog()
    assert dlg is not None and dlg.axis_name() == axis and not dlg.save_button.instate(["disabled"])
    assert _choices(dlg) == ["X", "Y", "Z"] and dlg._axis_tip.text == "needs Full load"
    dlg.axis_box.set("Frame")  # not a choice: the pick is undone
    dlg._axis_changed()
    assert dlg.axis_name() == axis and st["asked"] == 0
    st["ready"] = True  # a Full load ran elsewhere
    assert gui.pump(lambda: "Frame" in _choices(dlg), 3.0)
    assert dlg._axis_tip.text == "" and st["asked"] == 0
    dlg.destroy()


def test_an_open_frame_dialog_that_goes_back_to_preview_saves_nothing(gui, monkeypatch, tmp_path):
    st = _axis_gui(gui, monkeypatch)
    st["ready"] = True
    gui.right.set_play_axis("frame")
    dlg = gui.right.open_movie_dialog()
    st["ready"] = False
    dlg.start(path=str(tmp_path / "m.png"))  # refused: nothing is written
    assert dlg._job is None and not (tmp_path / "m.png").exists()
    assert dlg.save_button.instate(["disabled"]) and "Full load" in dlg._msg.cget("text")
    assert "Frame" not in _choices(dlg)
    st["ready"] = True
    assert gui.pump(lambda: not dlg.save_button.instate(["disabled"]), 3.0)
    assert st["asked"] == 0
    dlg.destroy()


@pytest.mark.parametrize("axis", ["x", "y", "z"])
def test_a_single_volume_scan_has_nothing_gated(gui, monkeypatch, axis):
    st = _axis_gui(gui, monkeypatch)
    right = gui.right
    right.set_ranges(x=5, y=5, z=5, frames=1, slicepacks=1)
    right.set_play_axis(axis)
    for button in (right.play_button, right.save_movie_button):
        assert button.instate(["!disabled"]) and button.tooltip.text != "needs Full load"
    dlg = right.open_movie_dialog()
    assert dlg is not None and not dlg.save_button.instate(["disabled"])
    assert dlg._axis_tip.text == "" and st["asked"] == 0
    dlg.destroy()
