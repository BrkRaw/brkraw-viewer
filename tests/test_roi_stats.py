"""Section E (statistics) of notes/specs/viewer-roi-ux.md, Tk-free.

- E1 the worker returns per frame mean, SD (ddof=1) and n finite, plus n_mask
- E2 statistics of the timecourse: temporal mean/SD, min, max, tSNR (core.roi.series_statistics)
- E3 CSV text: header lines (ROI id, shape, axis, index, n voxels, scan/reco) and columns frame, mean, sd, n
- E4 the ROI list entries carry n and the mean of the shown frame
"""

from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import TimecourseRequest
from brkraw_viewer.core.roi import format_series_statistics, roi_csv_text, series_statistics
from test_roi_timecourse import N, PHANTOM, env  # noqa: F401  (fixture: controller on a 4D phantom)
from brkraw_viewer.utils.orientation import reorient_to_ras


def test_worker_returns_mean_sd_and_finite_count_per_frame():
    view = np.zeros((3, 3, 1, 3), dtype=np.float32)
    view[..., 0] = [[[1], [2], [3]]] * 3  # frame 0: columns 1,2,3
    view[..., 1] = 5.0
    view[..., 2] = np.arange(9).reshape(3, 3, 1)
    view[0, 0, 0, 2] = np.nan
    view[1, 1, 0, 2] = np.inf
    mask = np.ones((3, 3), bool)
    task = TimecourseRequest(job_id="j", path="p", scan_id=1, reco_id=1, index=(0, 0, 0),
                             roi_axis=2, roi_index=0, roi_mask=mask)
    res = convert_worker._roi_timecourse(task, view)
    assert res.n_mask == 9 and res.n_per_frame == [9, 9, 7]
    assert res.values[0] == pytest.approx(2.0) and res.values[1] == pytest.approx(5.0)
    assert res.sd_per_frame[0] == pytest.approx(np.std([1, 2, 3] * 3, ddof=1))
    assert res.sd_per_frame[1] == 0.0
    fin = np.array([v for k, v in enumerate(np.arange(9)) if k not in (0, 4)], dtype=float)
    assert res.sd_per_frame[2] == pytest.approx(fin.std(ddof=1))


def test_worker_sd_for_one_voxel_and_none():
    view = np.full((2, 2, 1, 2), np.nan, dtype=np.float32)
    view[0, 0, 0, 0] = 7.0
    mask = np.ones((2, 2), bool)
    task = TimecourseRequest(job_id="j", path="p", scan_id=1, reco_id=1, index=(0, 0, 0),
                             roi_axis=2, roi_index=0, roi_mask=mask)
    res = convert_worker._roi_timecourse(task, view)
    assert res.sd_per_frame[0] == 0.0 and np.isnan(res.sd_per_frame[1])
    assert res.n_per_frame == [1, 0]


def test_series_statistics_values():
    st = series_statistics([10.0, 12.0, 14.0, 16.0], [1, 1, 1, 1], [5, 5, 4, 5], 6)
    assert st["n_voxels"] == 6 and st["n_finite_min"] == 4 and st["n_finite_max"] == 5
    assert st["mean"] == pytest.approx(13.0) and st["sd"] == pytest.approx(np.std([10, 12, 14, 16], ddof=1))
    assert st["min"] == 10.0 and st["max"] == 16.0
    assert st["tsnr"] == pytest.approx(st["mean"] / st["sd"])
    text = format_series_statistics(st)
    assert "n voxels: 6" in text and "n finite per frame: 4 to 5" in text and "tSNR" in text


def test_series_statistics_edge_cases():
    flat = series_statistics([3.0, 3.0], [0, 0], [2, 2], 2)
    assert flat["sd"] == 0.0 and flat["tsnr"] is None
    assert "n finite per frame" not in format_series_statistics(flat)  # constant: not shown
    empty = series_statistics([np.nan, np.nan], [np.nan, np.nan], [0, 0], 2)
    assert empty["mean"] is None and empty["tsnr"] is None
    assert "-" in format_series_statistics(empty)


def test_csv_text_header_and_columns():
    text = roi_csv_text(roi_id="R2", shape="rect", axis="z", index=3, n_voxels=12, scan=5, reco=1,
                        mean=[1.5, 2.5], sd=[0.1, 0.2], n=[12, 11])
    lines = text.splitlines()
    assert lines[:7] == ["# ROI: R2", "# shape: rect", "# axis: z", "# index: 3", "# n voxels: 12",
                         "# scan: 5", "# reco: 1"]
    assert lines[7] == "frame,mean,sd,sem,n"
    assert lines[8:] == ["0,1.5,0.1,0.02886751346,12", "1,2.5,0.2,0.06030226892,11"]


def test_controller_answer_carries_sd_and_export_csv(env, tmp_path):  # noqa: F811
    env.set_roi("rect", (2, 5, 1, 3), axis=2)
    tc = env.roi_timecourse()
    z = env.state.viewer.z_index
    ras, _ = reorient_to_ras(PHANTOM, np.eye(4))
    plane = np.take(ras, z, axis=2)
    from brkraw_viewer.core.roi import roi_mask

    mask = roi_mask("rect", plane.shape[:2], (2, 5, 1, 3))
    exp_sd = [float(plane[mask][:, f].std(ddof=1)) for f in range(N)]
    assert tc["sd"] == pytest.approx(exp_sd)
    path = tmp_path / "r1.csv"
    assert env.export_roi_csv(path=str(path))
    lines = path.read_text().splitlines()
    assert lines[0] == "# ROI: R1" and "# shape: rect" in lines and "# axis: z" in lines
    assert f"# index: {z}" in lines and "# n voxels: 12" in lines
    assert f"# slices: {z}" in lines
    assert lines[6] == "# scan: 1" and lines[7] == "# reco: 1"
    rows = lines[9:]
    assert lines[8] == "frame,mean,sd,sem,n" and len(rows) == N
    assert rows[2].split(",")[0] == "2" and rows[2].split(",")[4] == "12"
    assert float(rows[2].split(",")[1]) == pytest.approx(tc["values"][2], rel=1e-8)


def test_export_without_a_roi_writes_nothing(env, tmp_path):  # noqa: F811
    path = tmp_path / "none.csv"
    assert env.export_roi_csv(path=str(path)) is False and not path.exists()


def test_list_entries_carry_n_and_the_mean_of_the_shown_frame(env):  # noqa: F811
    seen = []

    class V:
        def set_viewer_rois(self, outlines):
            pass

        def set_viewer_roi_list(self, entries, active):
            seen.append(list(entries))

        def set_status(self, text):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None

    env._view = V()
    env.set_roi("rect", (2, 5, 1, 3), axis=2)
    tc = env.roi_timecourse()
    env.state.viewer.frame_index = 3
    env._publish_rois()
    rid, _colour, shape, n, mean = seen[-1][0]
    assert (rid, shape, n) == ("R1", "rect", 12)
    assert mean == pytest.approx(tc["values"][3])
    env.state.viewer.frame_index = 0
    env._publish_rois()
    assert seen[-1][0][4] == pytest.approx(tc["values"][0])


def test_sem_series_and_band():
    from brkraw_viewer.core.roi import sem_band, sem_series

    sem = sem_series([2.0, 0.0, float("nan")], [4, 9, 0])
    assert sem[0] == pytest.approx(1.0) and sem[1] == 0.0 and np.isnan(sem[2])
    lo, hi = sem_band([10.0, 10.0], [2.0, 3.0], [4, 9])
    assert list(lo) == pytest.approx([9.0, 9.0]) and list(hi) == pytest.approx([11.0, 11.0])
    assert sem_band([1.0], [1.0, 2.0], [4, 4]) is None
