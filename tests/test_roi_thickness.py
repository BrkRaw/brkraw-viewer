"""A drawn ROI is 3 voxels thick (brkraw-viewer 0.6.0b3, requirements T1 to T3).

- the slice-range helper and the thickness check (core/roi.py)
- the worker answer, the local (derived) series and a direct numpy computation agree on the same voxels
  (mean, SD, n per frame), with different values in each slice and a NaN voxel
- ``set_roi`` / ``rois.add`` take ``thickness`` (default 1: the results of before); the mouse drag passes 1 or 3
  by the "±1 slice" toggle (off at the first start; saved in ``viewer.ui.roi``)
- the status line, the CSV header and the outline over the slices of the ROI (GUI part: needs a display and
  ``BRKRAW_VIEWER_SMOKE=1``)
"""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import TimecourseRequest
from brkraw_viewer.core.roi import (
    DRAWN_THICKNESS,
    check_thickness,
    roi_csv_text,
    roi_mask,
    roi_slice_range,
)
from brkraw_viewer.utils.orientation import reorient_to_ras
from test_roi_timecourse import N, PHANTOM, env  # noqa: F401  (fixture: controller on a 4D phantom)


# ---- helper ---------------------------------------------------------------------------------------


def test_slice_range_in_the_middle_at_both_ends_and_in_one_slice():
    assert roi_slice_range(5, 3, 10) == (4, 6)
    assert roi_slice_range(0, 3, 10) == (0, 1)  # the first slice: 2 slices, never wrapped
    assert roi_slice_range(9, 3, 10) == (8, 9)  # the last slice
    assert roi_slice_range(0, 3, 1) == (0, 0)  # a single-slice volume
    assert roi_slice_range(4, 1, 10) == (4, 4)  # thickness 1 is the slice itself
    assert roi_slice_range(4, 5, 10) == (2, 6)
    assert DRAWN_THICKNESS == 3


@pytest.mark.parametrize("bad", [0, 2, 4, -1, -3, 1.5, "x", None])
def test_even_zero_and_bad_thickness_are_refused(bad):
    with pytest.raises(ValueError, match="thickness"):
        check_thickness(bad)
    with pytest.raises(ValueError, match="thickness"):
        roi_slice_range(1, bad, 5)


def test_slice_range_rejects_an_index_outside_the_axis():
    with pytest.raises(ValueError):
        roi_slice_range(5, 3, 5)
    with pytest.raises(ValueError):
        roi_slice_range(0, 3, 0)


def test_csv_slices_line_follows_the_index_line():
    common = dict(roi_id="R1", shape="rect", axis="z", index=73, n_voxels=12, scan=1, reco=1,
                  mean=[1.0], sd=[0.5], n=[12])
    lines = roi_csv_text(slices=(72, 74), **common).splitlines()
    assert lines[3] == "# index: 73" and lines[4] == "# slices: 72-74" and lines[5] == "# n voxels: 12"
    assert roi_csv_text(slices=(5, 5), **common).splitlines()[4] == "# slices: 5"
    assert not any(ln.startswith("# slices") for ln in roi_csv_text(**common).splitlines())


# ---- worker, local series and numpy agree --------------------------------------------------------


def _phantom():
    rng = np.random.default_rng(3)
    vol = rng.random((6, 5, 4, 3)) * 10.0
    for k in range(4):
        vol[:, :, k, :] += 100.0 * k  # different values in every slice
    vol[2, 1, 1, 0] = np.nan  # a NaN voxel inside the ROI of slice 1, frame 0
    return vol


MASK = roi_mask("rect", (6, 5), (1, 3, 0, 2))  # 9 pixels


def _direct(vol, first, last):
    """mean, SD (ddof=1) and n per frame over the same voxels, in one pool."""
    pool = np.concatenate([vol[:, :, k, :][MASK] for k in range(first, last + 1)], axis=0)
    fin = np.isfinite(pool)
    n = fin.sum(axis=0)
    mean = np.array([pool[fin[:, f], f].mean() for f in range(pool.shape[1])])
    sd = np.array([pool[fin[:, f], f].std(ddof=1) for f in range(pool.shape[1])])
    return mean, sd, n


def _worker(vol, index, thickness):
    task = TimecourseRequest(job_id="t", path="p", scan_id=1, reco_id=1, roi_axis=2, roi_index=index,
                             roi_mask=MASK, roi_thickness=thickness)
    return convert_worker._roi_timecourse(task, vol)


def _local(env, vol, index, thickness):  # noqa: F811
    env._viewer_volume = vol
    roi = {"id": "RX", "axis": 2, "index": index, "thickness": thickness, "mask": MASK, "win": None,
           "job_id": "x", "pending": "k", "series": None}
    env._roi_series_local(roi, ("key",))
    return roi["series"]


@pytest.mark.parametrize("index, first, last", [(2, 1, 3), (0, 0, 1), (3, 2, 3)])
def test_worker_local_and_numpy_agree_over_the_slices(env, index, first, last):  # noqa: F811
    vol = _phantom()
    mean, sd, n = _direct(vol, first, last)
    ans = _worker(vol, index, 3)
    assert ans.n_mask == 9 * (last - first + 1)  # the ROI at an end keeps the slices that exist
    assert ans.values == pytest.approx(list(mean)) and ans.sd_per_frame == pytest.approx(list(sd))
    assert ans.n_per_frame == list(n)
    loc = _local(env, vol, index, 3)
    assert loc["values"] == pytest.approx(list(mean)) and loc["sd"] == pytest.approx(list(sd))
    assert loc["n_per_frame"] == list(n) and loc["n_mask"] == 9 * (last - first + 1)
    assert n[0] == 9 * (last - first + 1) - (1 if first <= 1 <= last else 0)  # the NaN voxel is left out


def test_the_pooled_mean_is_not_a_mean_of_slice_means(env):  # noqa: F811
    vol = _phantom()
    ans = _worker(vol, 1, 3)
    slice_means = np.array([_direct(vol, k, k)[0] for k in (0, 1, 2)])
    # frame 0 has one NaN voxel in slice 1: the pooled mean differs from the mean of the three slice means
    assert ans.values[0] != pytest.approx(float(slice_means[:, 0].mean()), abs=1e-12)
    assert ans.values[1] == pytest.approx(float(slice_means[:, 1].mean()))  # equal weights: the same


def test_thickness_one_gives_the_results_of_before(env):  # noqa: F811
    vol = _phantom()
    mean, sd, n = _direct(vol, 2, 2)
    ans = _worker(vol, 2, 1)
    assert ans.n_mask == 9 and ans.values == pytest.approx(list(mean)) and ans.n_per_frame == list(n)
    assert TimecourseRequest(job_id="t", path="p", scan_id=1, reco_id=1).roi_thickness == 1  # the default


def test_the_worker_reads_only_the_slices_of_the_range():
    class Spy(np.ndarray):
        reads: list = []

        def __getitem__(self, key):
            if isinstance(key, tuple) and len(key) > 2 and isinstance(key[2], (int, np.integer)):
                Spy.reads.append(int(key[2]))
            return super().__getitem__(key)

    vol = _phantom().view(Spy)
    Spy.reads = []
    _worker(vol, 3, 3)
    assert sorted(set(Spy.reads)) == [2, 3]  # slices 2..3 of 0..3; nothing else


# ---- controller -----------------------------------------------------------------------------------


def _ras():
    return reorient_to_ras(PHANTOM, np.eye(4))[0]


def test_set_roi_thickness_pools_the_three_slices(env):  # noqa: F811
    ras = _ras()
    env.set_roi("rect", (2, 5, 1, 3), axis=2, index=1, thickness=3)  # slices 0..2 of 4
    mask = roi_mask("rect", ras.shape[:2], (2, 5, 1, 3))
    pool = np.concatenate([ras[:, :, k, :][mask] for k in (0, 1, 2)], axis=0)
    tc = env.roi_timecourse()
    assert tc["n_mask"] == 3 * 12 and tc["n_per_frame"] == [36] * N
    assert tc["values"] == pytest.approx(list(pool.mean(axis=0)))
    assert tc["sd"] == pytest.approx(list(pool.std(axis=0, ddof=1)))
    row = env.rois()[0]
    assert row["thickness"] == 3 and row["n_mask"] == 36 and row["index"] == 1
    assert env.viewer_api.rois.list()[0]["thickness"] == 3 and env.viewer_api.rois.list()[0]["n"] == 36


def test_set_roi_at_the_first_slice_keeps_two_slices(env):  # noqa: F811
    env.set_roi("rect", (2, 5, 1, 3), axis=2, index=0, thickness=3)
    assert env.rois()[0]["n_mask"] == 2 * 12 and env.roi_timecourse()["n_mask"] == 24


def test_the_default_thickness_is_one_slice_as_before(env):  # noqa: F811
    env.set_roi("rect", (2, 5, 1, 3), axis=2)
    assert env.rois()[0]["thickness"] == 1 and env.rois()[0]["n_mask"] == 12
    assert env.viewer_api.rois.add("rect", (0, 1, 0, 1), axis=2, index=1) == "R2"
    assert env.rois()[1]["n_mask"] == 4


@pytest.mark.parametrize("bad", [0, 2, 4])
def test_set_roi_refuses_an_even_thickness(env, bad):  # noqa: F811
    with pytest.raises(ValueError, match="thickness"):
        env.set_roi("rect", (2, 5, 1, 3), axis=2, thickness=bad)
    assert env.rois() == []


def test_the_thickness_is_part_of_the_key(env):  # noqa: F811
    env.set_roi("rect", (2, 5, 1, 3), axis=2, index=1, thickness=1)
    key1 = env._roi_key(env._roi)
    env._roi["thickness"] = 3
    assert env._roi_key(env._roi) != key1


class _Rec:
    def __init__(self):
        self.status = []

    def __getattr__(self, name):
        return lambda *a, **k: None

    def set_status(self, text):
        self.status.append(text)

    def after(self, ms, func):
        func()


def test_a_drag_makes_a_three_slice_roi_with_status_and_csv(env):  # noqa: F811
    view = _Rec()
    env._view = view
    env.on_viewer_roi_thickness(True)
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)  # 6 pixels
    roi = env._roi
    z = env.state.viewer.z_index
    assert roi["thickness"] == 3 and roi["n"] == 18 and env.rois()[0]["thickness"] == 3
    assert view.status[-1] == "ROI1 drawn: 18 voxels in 3 slices."
    first, last = z - 1, z + 1
    assert env.roi_csv().splitlines()[4] == f"# slices: {first}-{last}"
    assert env.roi_csv().splitlines()[3] == f"# index: {z}"
    env.on_viewer_roi_set("rect", (1, 4, 1, 2), 2)  # a redraw keeps 3
    assert env._roi["thickness"] == 3 and env._roi["n"] == 24
    assert view.status[-1] == "ROI1 drawn: 24 voxels in 3 slices."


def test_a_drag_at_the_first_slice_says_two_slices(env):  # noqa: F811
    view = _Rec()
    env._view = view
    env.on_viewer_roi_thickness(True)
    env.on_viewer_axis_change("z", 0)
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)
    assert env._roi["n"] == 12 and view.status[-1] == "ROI1 drawn: 12 voxels in 2 slices."
    assert env.roi_csv().splitlines()[4] == "# slices: 0-1"


def test_the_frame_values_of_a_roi_pool_the_slices(env):  # noqa: F811
    env.set_roi("rect", (2, 5, 1, 3), axis=2, index=1, thickness=3)
    f = int(env.state.viewer.frame_index)
    ras = _ras()[..., f]
    mask = roi_mask("rect", ras.shape[:2], (2, 5, 1, 3))
    vals = np.concatenate([ras[:, :, k][mask] for k in (0, 1, 2)])
    got = env._roi_frame_values(env._roi)
    assert got is not None and got.size == 36 and float(got.mean()) == pytest.approx(float(vals.mean()))
    st = env.roi_statistics()
    assert st["n_voxels"] == 36 and st["mean"] == pytest.approx(float(vals.mean()))


def test_toggle_off_is_the_one_slice_roi_of_before_and_on_first_start(env):  # noqa: F811
    view = _Rec()
    env._view = view
    assert env.roi_three_slices() is False
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)
    assert env._roi["thickness"] == 1 and env._roi["n"] == 6
    assert view.status[-1] == "ROI1 drawn: 6 voxels in 1 slice."
    assert env.roi_csv().splitlines()[4] == f"# slices: {env.state.viewer.z_index}"


def test_toggle_changes_only_the_selected_roi_both_ways(env):  # noqa: F811
    env._view = _Rec()
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)  # R1, one slice
    env.on_viewer_roi_add()
    env.on_viewer_roi_set("rect", (0, 1, 0, 1), 2)  # R2 fills the empty "+" ROI, one slice
    env.on_viewer_roi_select("R1")
    env.on_viewer_roi_thickness(True)
    r1, r2 = env._rois["R1"], env._rois["R2"]
    assert r1["thickness"] == 3 and r1["n"] == 18 and r2["thickness"] == 1 and r2["n"] == 4
    assert env.roi_timecourse()["n_mask"] == 18 and [r["thickness"] for r in env.rois()] == [3, 1]
    assert (r1["id"], r1["color"]) == ("R1", env.rois()[0]["color"]) and r1["mask"].sum() == 6
    env.on_viewer_roi_thickness(False)
    assert r1["thickness"] == 1 and r1["n"] == 6 and env.roi_timecourse()["n_mask"] == 6
    assert r2["thickness"] == 1 and env.roi_timecourse()["values"] == pytest.approx(
        list(np.mean([_ras()[:, :, env.state.viewer.z_index, :][r1["mask"]]], axis=1)[0])
    )


def test_selecting_rois_of_different_thickness_moves_the_checkbox_and_asks_nothing(env):  # noqa: F811
    env._view = _Rec()
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)
    env.on_viewer_roi_thickness(True)  # R1: ±1 slice
    env.on_viewer_roi_add()
    env.on_viewer_roi_thickness(False)  # the "+" ROI is empty: only the next drawing
    env.on_viewer_roi_set("rect", (0, 1, 0, 1), 2)  # R2: one slice
    env.on_viewer_roi_select("R1")
    assert env.roi_three_slices() is True
    env.on_viewer_roi_select("R2")
    assert env.roi_three_slices() is False
    asked = len(env.submitted)
    env.on_viewer_roi_select("R1")
    env.on_viewer_roi_select("R2")
    assert len(env.submitted) == asked and env._rois["R1"]["thickness"] == 3


def test_no_selected_roi_or_empty_plus_roi_sets_the_next_drawing_only(env):  # noqa: F811
    env._view = _Rec()
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)
    env.on_viewer_roi_select(None)
    env.on_viewer_roi_thickness(True)
    assert env._rois["R1"]["thickness"] == 1
    env.on_viewer_roi_add()  # an empty ROI
    env.on_viewer_roi_thickness(False)
    env.on_viewer_roi_thickness(True)
    assert env._rois["R2"]["mask"] is None
    env.on_viewer_roi_set("rect", (0, 1, 0, 1), 2)
    assert env._rois["R2"]["thickness"] == 3 and env._rois["R1"]["thickness"] == 1


def test_the_saved_choice_is_read_at_start_and_written_on_a_click(env, monkeypatch):  # noqa: F811
    from brkraw_viewer.app.controller import viewer as viewer_module

    cfg = {"ui": {"roi": {"three_slices": True}}}
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    assert type(env)().roi_three_slices() is True
    saved = {}
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda c, root=None: saved.update(c))
    env._three_slices = None
    env.on_viewer_roi_thickness(False)
    assert saved["ui"]["roi"]["three_slices"] is False
    env.on_viewer_roi_set("rect", (1, 3, 1, 2), 2)
    env.on_viewer_roi_select("R1")  # selecting saves nothing new
    assert saved["ui"]["roi"]["three_slices"] is False


# ---- GUI: the checkbox, the outline and the status of a real drag --------------------------------

from test_paint_tool_gui import gui  # noqa: E402,F401  (fixture: window on a 4D phantom)


def test_gui_checkbox_stands_between_add_and_delete_in_one_row(gui):  # noqa: F811
    box = gui.box
    gui.root.update()
    add, chk, dele = box.add_button, box.three_check, box.delete_button
    assert chk.master is add.master
    assert chk.grid_info()["row"] == add.grid_info()["row"]
    assert chk.winfo_rootx() >= add.winfo_rootx() + add.winfo_width()
    assert chk.winfo_rootx() + chk.winfo_width() <= dele.winfo_rootx()
    cy = chk.winfo_rooty() + chk.winfo_height() / 2
    assert abs(cy - (add.winfo_rooty() + add.winfo_height() / 2)) <= 3
    list_row = box.tree.master
    assert add.master.winfo_reqwidth() <= list_row.winfo_reqwidth()


def test_gui_checkbox_off_by_default_in_the_row_and_the_drag_follows_it(gui):  # noqa: F811
    ctrl, box = gui.ctrl, gui.box
    assert box.three_check.cget("text") == "\u00b11 slice" and box.three_var.get() is False
    assert int(box.three_check.grid_info()["row"]) == 0  # in the ROI / + Add ROI row
    assert str(box.all_tool_buttons["square"].tooltip.text) == "ROI (press again or Esc to leave)"
    gui.roi("square")
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    roi = ctrl._roi
    assert roi["thickness"] == 1 and roi["n"] == int(roi["mask"].sum())
    for z in range(int(np.shape(ctrl._viewer_volume)[2])):
        ctrl.on_viewer_axis_change("z", z)
        gui.root.update()
        assert len(gui.views["xy"].roi_outlines()) == (1 if z == roi["index"] else 0), z
    ctrl.on_viewer_axis_change("z", roi["index"])


def test_gui_click_makes_the_selected_roi_three_slices_outline_on_neighbors_not_beyond(gui):  # noqa: F811
    ctrl, box = gui.ctrl, gui.box
    gui.roi("square")
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    box.three_check.invoke()  # on: the selected ROI changes at once
    gui.root.update()
    roi = ctrl._roi
    first, last = ctrl._roi_range(roi)
    assert box.three_var.get() is True and roi["thickness"] == 3 and last - first == 2
    assert roi["n"] == 3 * int(roi["mask"].sum()) and box.roi_rows()[0]["n"] == roi["n"]
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None and ctrl.roi_timecourse()["n_mask"] == roi["n"])
    for z in range(int(np.shape(ctrl._viewer_volume)[2])):
        ctrl.on_viewer_axis_change("z", z)
        gui.root.update()
        assert len(gui.views["xy"].roi_outlines()) == (1 if first <= z <= last else 0), z
    ctrl.on_viewer_axis_change("z", roi["index"])
    gui.root.update()
    gui.stroke((3, 3), (9, 9))  # a redraw follows the checkbox
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    assert ctrl._roi["thickness"] == 3 and ctrl._roi["n"] == 3 * int(ctrl._roi["mask"].sum())
    box.three_check.invoke()  # off again
    gui.root.update()
    assert ctrl._roi["thickness"] == 1 and ctrl._roi["n"] == int(ctrl._roi["mask"].sum())


def test_gui_selecting_a_roi_moves_the_checkbox(gui):  # noqa: F811
    ctrl, box = gui.ctrl, gui.box
    gui.roi("square")
    gui.stroke((5, 4), (12, 14))
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None)
    box.three_check.invoke()
    box._on_add()
    gui.root.update()
    box.three_check.invoke()  # the empty "+" ROI: the next drawing, one slice
    box.three_check.invoke()
    gui.stroke((3, 3), (9, 9))  # R2: three slices
    assert gui.pump(lambda: len(ctrl.rois()) == 2)
    assert [r["thickness"] for r in ctrl.rois()] == [3, 3]
    box.three_check.invoke()  # R2 selected: only R2 goes to one slice
    gui.root.update()
    assert [r["thickness"] for r in ctrl.rois()] == [3, 1] and box.three_var.get() is False
    box.select_roi("R1")
    gui.root.update()
    assert box.three_var.get() is True and [r["thickness"] for r in ctrl.rois()] == [3, 1]
