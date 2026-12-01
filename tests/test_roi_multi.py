"""Section D of notes/specs/viewer-roi-ux.md: several persistent ROIs in the controller (no Tk window).

Same phantom and faked worker as tests/test_roi_timecourse.py (fixture ``env``).

- D5 ids R1, R2, ... and distinct colours; ROIs stay while the slice changes (only hidden); scan or grid
  changes clear all with a status message
- D6/D10 ``rois()`` lists them; ``set_roi`` / ``clear_roi`` / ``roi_timecourse`` act on the active ROI
- D7 one plot window per ROI, title, line colour, a second Plot raises the same window
- D8 a user close of a window deletes its ROI; deleting a ROI closes its window
- D9 single-frame data: the window shows statistics
"""

from __future__ import annotations

import numpy as np
import pytest

from test_roi_timecourse import N, PHANTOM, _View, _Win, env  # noqa: F401  (fixture: controller on a 4D phantom)
from brkraw_viewer.app.controller.viewer import ROI_PALETTE


class _Rec(_View):
    def __init__(self):
        self.status = []
        self.outlines = []
        self.lists = []

    def set_status(self, text):
        self.status.append(text)

    def set_viewer_rois(self, rois):
        self.outlines.append(list(rois))

    def set_viewer_roi_list(self, entries, active):
        self.lists.append((list(entries), active))


def _windows(env, monkeypatch):
    """Make the ROI windows fakes; returns the list of every window made."""
    made = []

    def ensure(roi):
        win = roi["win"]
        if win is not None and win.exists():
            return win
        win = _Win(roi["colour"])
        roi["win"] = win
        made.append(win)
        return win

    monkeypatch.setattr(env, "_ensure_roi_window", ensure)
    return made


def test_every_drag_adds_a_roi_with_id_and_distinct_colour(env):
    ids = [env.set_roi("rect", (0, 1, 0, 1)) for _ in range(len(ROI_PALETTE))]
    assert ids == [f"R{i}" for i in range(1, len(ROI_PALETTE) + 1)]
    rois = env.rois()
    assert [r["id"] for r in rois] == ids
    assert len({r["colour"] for r in rois}) == len(ROI_PALETTE)  # fixed palette, all distinct
    assert [r["active"] for r in rois] == [False] * (len(ROI_PALETTE) - 1) + [True]
    assert {"id", "shape", "geometry", "axis", "index", "n_mask", "colour", "active"} == set(rois[0])


def test_set_roi_keeps_the_crosshair_and_the_older_rois(env):
    st = env.state.viewer
    before = (st.x_index, st.y_index, st.z_index)
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("ellipse", (4.0, 3.0, 2.5, 2.0))
    assert (st.x_index, st.y_index, st.z_index) == before
    assert [r["shape"] for r in env.rois()] == ["rect", "ellipse"]
    assert env.rois()[0]["n_mask"] == 4


def test_each_roi_has_its_own_answer_and_the_active_one_is_reported(env):
    r1 = env.set_roi("rect", (0, 1, 0, 1))
    r2 = env.set_roi("rect", (0, 3, 0, 3))
    assert env.roi_timecourse()["n_mask"] == 16  # R2 is active
    env.on_viewer_roi_select(r1)
    assert env.roi_timecourse()["n_mask"] == 4
    assert [r["active"] for r in env.rois()] == [True, False] and r2 == "R2"
    env.on_viewer_roi_select("nope")  # unknown id: unchanged
    assert env.roi_timecourse()["n_mask"] == 4


def test_clear_roi_deletes_the_active_roi_only(env):
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("rect", (0, 3, 0, 3))
    env.clear_roi()
    assert [r["id"] for r in env.rois()] == ["R1"] and env.roi_timecourse()["n_mask"] == 4
    env.clear_roi()
    assert env.rois() == [] and env.roi_timecourse() is None
    env.clear_roi()  # nothing left: no error


def test_list_and_outlines_are_published(env):
    view = env._view = _Rec()
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("ellipse", (4.0, 3.0, 2.5, 2.0), axis=2)
    entries, active = view.lists[-1]
    assert [(e[0], e[2], e[3]) for e in entries] == [("R1", "rect", 4), ("R2", "ellipse", entries[1][3])]
    assert active == "R2" and entries[1][3] > 0
    assert [o[0] for o in view.outlines[-1]] == ["R1", "R2"]
    assert [o[4] for o in view.outlines[-1]] == [ROI_PALETTE[0], ROI_PALETTE[1]]
    assert all(o[5] for o in view.outlines[-1])  # drawn on the shown slice


def test_leaving_the_slice_hides_the_outline_and_returning_shows_it(env):
    view = env._view = _Rec()
    z = env.state.viewer.z_index
    env.set_roi("rect", (0, 1, 0, 1), axis=2, index=z)
    other = z + 1 if z + 1 < 4 else z - 1
    env.on_viewer_jump(env.state.viewer.x_index, env.state.viewer.y_index, other)
    assert [r["id"] for r in env.rois()] == ["R1"]  # kept
    assert view.outlines[-1][0][5] is False
    env.on_viewer_jump(env.state.viewer.x_index, env.state.viewer.y_index, z)
    assert view.outlines[-1][0][5] is True
    assert env.roi_timecourse() is not None  # the answer survived


def test_scan_change_clears_all_rois_with_a_status_message(env):
    view = env._view = _Rec()
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("rect", (0, 2, 0, 2))
    env._clear_timecourse()  # scan or reco selected, dataset opened or closed
    assert env.rois() == [] and view.outlines[-1] == [] and view.lists[-1] == ([], None)
    assert view.status and "ROIs cleared" in view.status[-1]
    assert env.set_roi("rect", (0, 1, 0, 1)) == "R1"  # numbering starts again


def test_grid_change_clears_all_rois(env):
    view = env._view = _Rec()
    env.set_roi("rect", (0, 1, 0, 1))
    env._roi["mask"] = np.zeros((3, 3), dtype=bool)  # as if the plane no longer matches the image
    env._render_viewer_views()
    assert env.rois() == [] and "grid changed" in view.status[-1]


def test_plot_opens_one_window_per_roi_with_title_and_colour(env, monkeypatch):
    made = _windows(env, monkeypatch)
    z = env.state.viewer.z_index
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("ellipse", (4.0, 3.0, 2.5, 2.0))
    assert env.plot_roi("R1") and env.plot_roi()  # the second is the active one
    assert len(made) == 2 and made[0] is not made[1]
    assert made[0].meta.title == f"R1 - rect - z={z} - 4 voxels"
    n2 = env.rois()[1]["n_mask"]
    assert made[1].meta.title == f"R2 - ellipse - z={z} - {n2} voxels"
    assert made[0].colour == env.rois()[0]["colour"] != made[1].colour
    assert made[0].lines is not None and len(made[0].lines[0]) == N
    assert made[0].vline == float(env.state.viewer.frame_index)


def test_plot_again_raises_the_open_window_instead_of_making_a_new_one(env, monkeypatch):
    made = _windows(env, monkeypatch)
    env.set_roi("rect", (0, 1, 0, 1))
    env.plot_roi()
    env.plot_roi()
    assert len(made) == 1 and made[0].focused == 2


def test_plot_without_a_roi_is_refused_with_a_status(env, monkeypatch):
    _windows(env, monkeypatch)
    view = env._view = _Rec()
    assert env.plot_roi() is False and view.status[-1] == "No ROI to plot."
    env.on_viewer_roi_plot()  # the Plot button without a ROI


def test_deleting_a_roi_closes_its_window(env, monkeypatch):
    made = _windows(env, monkeypatch)
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("rect", (0, 3, 0, 3))
    env.plot_roi("R1")
    env.plot_roi("R2")
    env.on_viewer_roi_delete("R1")
    assert made[0].destroyed and not made[1].destroyed
    assert [r["id"] for r in env.rois()] == ["R2"]


def test_a_stale_answer_of_a_deleted_roi_is_dropped(env):
    env.deferred = True
    env.set_roi("rect", (0, 1, 0, 1))
    (req,) = env.waiting
    env.on_viewer_roi_delete("R1")
    env._on_timecourse_result(env.answer(req))
    assert env.rois() == []


def test_programmatic_drop_closes_every_window(env, monkeypatch):
    made = _windows(env, monkeypatch)
    env.set_roi("rect", (0, 1, 0, 1))
    env.set_roi("rect", (0, 3, 0, 3))
    env.plot_roi("R1")
    env.plot_roi("R2")
    env._clear_timecourse()
    assert all(w.destroyed for w in made) and env.rois() == []


def test_closing_the_voxel_window_keeps_the_rois(env):
    env.set_roi("rect", (0, 1, 0, 1))
    env._reset_voxel_timecourse()  # what closing the voxel timecourse window does
    assert [r["id"] for r in env.rois()] == ["R1"]


def test_single_frame_data_shows_statistics_instead_of_a_timecourse(env, monkeypatch):
    made = _windows(env, monkeypatch)
    vol = np.asarray(env._viewer_volume)[..., 0]
    env._viewer_volume = vol
    env._viewer_frames = 1
    z = env.state.viewer.z_index
    env.set_roi("rect", (1, 3, 0, 2), axis=2, index=z)
    assert env.plot_roi()
    win = made[0]
    assert win.lines is None and win.stats is not None and "requires 4D" not in (win.message or "")
    from brkraw_viewer.core.roi import roi_mask

    mask = roi_mask("rect", vol.shape[:2], (1, 3, 0, 2))
    vals = vol[:, :, z][mask]
    st = env.roi_statistics()
    assert st["n_voxels"] == 9 == st["n_finite"]
    assert st["mean"] == pytest.approx(float(vals.mean()))
    assert st["sd"] == pytest.approx(float(vals.std(ddof=1)))
    assert (st["min"], st["max"]) == (float(vals.min()), float(vals.max()))
    for key in ("n voxels: 9", "mean:", "SD:", "min:", "max:"):
        assert key in win.stats


def test_frame_stats_ignores_non_finite_values():
    from brkraw_viewer.core.roi import frame_stats

    st = frame_stats(np.array([1.0, 3.0, np.nan, np.inf]))
    assert (st["n_voxels"], st["n_finite"], st["mean"], st["min"], st["max"]) == (4, 2, 2.0, 1.0, 3.0)
    assert st["sd"] == pytest.approx(np.sqrt(2.0))
    assert frame_stats(np.array([5.0]))["sd"] == 0.0
    empty = frame_stats(np.array([np.nan]))
    assert empty["n_finite"] == 0 and empty["mean"] is None


def test_new_roi_takes_the_lowest_free_id_and_its_colour(env):
    for _ in range(3):
        env.set_roi("rect", (0, 1, 0, 1))
    env.on_viewer_roi_delete("R2")
    assert env.set_roi("rect", (0, 1, 0, 1)) == "R2"  # the gap is reused
    assert [r["id"] for r in env.rois()] == ["R1", "R3", "R2"]
    assert {r["id"]: r["colour"] for r in env.rois()}["R2"] == ROI_PALETTE[1]  # default colour follows the id
    env.on_viewer_roi_delete("R1")
    assert env.set_roi("rect", (0, 1, 0, 1)) == "R1"
    for rid in ("R1", "R2", "R3"):
        env.on_viewer_roi_delete(rid)
    assert env.rois() == [] and env.set_roi("rect", (0, 1, 0, 1)) == "R1"


def test_set_roi_colour_updates_outline_list_and_plot_line(env, monkeypatch):
    view = env._view = _Rec()
    made = _windows(env, monkeypatch)
    rid = env.set_roi("rect", (0, 1, 0, 1))
    env.plot_roi(rid)
    env.on_viewer_roi_colour(rid, "#112233")
    assert env.rois()[0]["colour"] == "#112233"
    assert view.outlines[-1][0][4] == "#112233" and view.lists[-1][0][0][1] == "#112233"
    assert made[0].colour == "#112233"
    with pytest.raises(ValueError):
        env.set_roi_colour(rid, "red")
    with pytest.raises(ValueError):
        env.set_roi_colour("R9", "#112233")


@pytest.mark.parametrize("shape", ["rect", "ellipse"])
def test_api_rois_list_carries_geometry(env, monkeypatch, shape):  # noqa: F811
    _windows(env, monkeypatch)
    rid = env.set_roi(shape, (2, 5, 1, 3), axis=2)
    entry = env.viewer_api.rois.list()[0]
    assert entry["id"] == rid and entry["shape"] == shape
    assert entry["geometry"] == [float(v) for v in env.rois()[0]["geometry"]]
    assert all(isinstance(v, (int, float)) for v in entry["geometry"])
