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


def test_play_in_preview_starts_the_full_load_and_does_not_play(gui, monkeypatch):
    asked = _preview_gui(gui, monkeypatch)
    gui.right.set_play_axis("frame")
    gui.right.play_button.invoke()
    assert asked == [1] and not gui.right._player.playing


def test_save_movie_dialog_in_preview_starts_the_full_load_and_disables_save(gui, monkeypatch, tmp_path):
    asked = _preview_gui(gui, monkeypatch)
    ready = {"v": False}
    monkeypatch.setattr(gui.ctrl, "viewer_frame_ready", lambda: ready["v"])
    gui.right.set_play_axis("frame")
    dlg = gui.right.open_movie_dialog()
    assert asked == [1]
    assert dlg.save_button.instate(["disabled"])
    assert "all frames" in dlg._msg.cget("text")
    dlg.start(path=str(tmp_path / "m.png"))  # refused: nothing is written
    assert dlg._job is None and not (tmp_path / "m.png").exists()
    ready["v"] = True
    assert gui.pump(lambda: not dlg.save_button.instate(["disabled"]), 3.0)
    dlg.destroy()


def test_spatial_axes_need_only_the_shown_frame_in_preview(gui, monkeypatch):
    asked = _preview_gui(gui, monkeypatch)
    gui.right.set_play_axis("z")
    dlg = gui.right.open_movie_dialog()
    assert asked == [] and not dlg.save_button.instate(["disabled"])
    dlg.destroy()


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


def test_picking_the_frame_axis_in_an_open_dialog_starts_the_load(gui, monkeypatch):
    st = _axis_gui(gui, monkeypatch)
    gui.right.set_play_axis("z")
    dlg = gui.right.open_movie_dialog()
    assert st["asked"] == 0
    dlg.axis_box.set("Frame")
    dlg._axis_changed()
    assert st["asked"] == 1 and "loading all frames" in dlg._msg.cget("text")
    dlg.axis_box.set("Frame")
    dlg._axis_changed()  # a load is running: no second start
    assert st["asked"] == 1
    dlg.destroy()


def test_after_a_cancel_the_text_says_full_load_and_the_poll_does_not_restart(gui, monkeypatch):
    st = _axis_gui(gui, monkeypatch)
    gui.right.set_play_axis("z")
    dlg = gui.right.open_movie_dialog()
    dlg.axis_box.set("Frame")
    dlg._axis_changed()
    st["loading"] = False  # cancelled
    gui.pump(lambda: False, 1.0)  # several 300 ms polls
    text = dlg._msg.cget("text")
    assert "loading all frames" not in text and "Full load" in text
    assert st["asked"] == 1 and dlg.save_button.instate(["disabled"])
    dlg.axis_box.set("Frame")
    dlg._axis_changed()  # the user picks it again: a new start
    assert st["asked"] == 2
    dlg.destroy()
