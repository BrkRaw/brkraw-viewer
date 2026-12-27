"""A scan whose 2dseq is short: it opens with the frames it has, the lost ones are shown as lost.

Synthetic 4D phantom of M frames of which only the first N were written. Controller and worker are
wired in one process (no real brkraw dataset); lost frames are never padded with values.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import memory_limit, viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, TimecourseRequest
from brkraw_viewer.app.workers.shm import release_shared_array
from brkraw_viewer.core.roi import format_series_statistics, roi_csv_text, series_statistics

GB = 1024 * 1024 * 1024
M = 8  # frames the scan should have
N = 5  # frames acquired
_pos = np.arange(10 * 8 * 4, dtype=np.float32).reshape(10, 8, 4)
PHANTOM = np.stack([_pos + 1000.0 * f for f in range(M)], axis=-1)


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _Scan:
    """get_dataobj raises on a short file unless allow_partial, like brkraw."""

    image_info = {1: {"num_cycles": M, "dataobj": None}}

    def __init__(self):
        self.avail = {1: SimpleNamespace(file_visu_pars={})}
        self.calls = []

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        self.calls.append({"axis": axis, "frames": frames, **kwargs})
        if not kwargs.get("allow_partial"):
            raise ValueError("2dseq size mismatch")
        assert frames is None  # a short file is read whole, then cut by the worker
        return PHANTOM[..., :N].copy()


class _Plot:
    def __init__(self):
        self.kwargs = None
        self.lines = None

    def set_lines(self, x, ys, meta=None, y_fmt=None, band=None, **kwargs):
        self.lines = (list(x), [list(y) for y in ys])
        self.kwargs = kwargs

    def set_message(self, text):
        pass

    def set_vline(self, value):
        pass


class _Win(_Plot):
    color = "#000000"
    panel = None

    def set_panel(self, text):
        self.panel = text

    def set_vline(self, value):
        pass

    def exists(self):
        return True


class _View:
    def __init__(self):
        self.status = []
        self.viewer_status = []
        self.value = []
        self.views = []
        self.ranges = []

    def set_status(self, text):
        self.status.append(text)

    def set_viewer_status(self, text):
        self.viewer_status.append(text)

    def set_viewer_value_display(self, text, plot_enabled=False):
        self.value.append(text)

    def set_viewer_views(self, views, *a, **k):
        self.views.append(views)

    def set_viewer_ranges(self, **kwargs):
        self.ranges.append(kwargs)

    def __getattr__(self, name):
        return lambda *a, **k: None

    def after(self, ms, func):
        func()


@pytest.fixture
def env(monkeypatch, tmp_path):
    cfg = viewer_config.default_viewer_config()
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(memory_limit, "installed_memory", lambda: (64 * GB, False))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    stores = (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans,
              convert_worker._held_hook_keys, convert_worker._held_hook_data, convert_worker._held_partial)
    for store in stores:
        store.clear()
    scan = _Scan()
    monkeypatch.setattr(convert_worker, "_get_loader", lambda path: object())
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scan)
    monkeypatch.setattr(convert_worker, "_frame_axis_number", lambda s, r: 3)
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: np.eye(4))
    # the file holds N of the M frames
    monkeypatch.setattr(convert_worker, "_expected_nbytes", lambda s, r: 1000 * M)
    monkeypatch.setattr(convert_worker, "_file_nbytes", lambda s, r: 1000 * N)
    ctrl = ViewerController()
    ctrl.phantom_scan = scan
    ctrl.submitted = []
    ctrl.answers = []

    def submit(req):
        ctrl.submitted.append(req)
        out = _Queue()
        if isinstance(req, LoadVolumeRequest):
            convert_worker._process_load_volume(req, out)
            ctrl._on_volume_result(out.items[0])
        elif isinstance(req, TimecourseRequest):
            convert_worker._process_timecourse(req, out)
            ctrl.answers.append(out.items[0])
            ctrl._on_timecourse_result(out.items[0])  # hands a ROI answer on by its job id

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None)
    ctrl.state.dataset.path = tmp_path / "study"
    ctrl.state.dataset.selected_scan_id = 1
    ctrl.state.dataset.selected_reco_id = 1
    ctrl._resolve_cycle_frames = lambda: M
    ctrl._view = _View()
    ctrl._timecourse_plot = _Plot()
    ctrl._timecourse_window = SimpleNamespace(winfo_exists=lambda: True)
    ctrl._request_viewer_volume()
    yield ctrl
    for store in stores:
        store.clear()


# ---- load ------------------------------------------------------------------------------------------


def test_truncated_scan_opens_with_allow_partial_and_reports_incomplete(env):
    assert env._viewer_volume is not None
    assert env.phantom_scan.calls and env.phantom_scan.calls[0]["allow_partial"] is True
    assert env._viewer_frames == M and env._frames_available == N
    assert env._viewer_volume.shape[3] == 1  # frame 0 of the acquired ones
    assert env._view.status[-1] == f"Scan incomplete: {N} of {M} frames"
    assert f"Scan incomplete: {N} of {M} frames" in env._view.viewer_status[-1]


def test_complete_scan_is_unchanged(env, monkeypatch):
    monkeypatch.setattr(convert_worker, "_file_nbytes", lambda s, r: 1000 * M)
    convert_worker._meta_cache.clear()
    out = _Queue()
    req = LoadVolumeRequest(job_id="j", path="p", scan_id=1, reco_id=1, frame_start=0, frame_count=1)
    env.phantom_scan.get_dataobj = lambda reco_id, axis=None, frames=None, **kw: PHANTOM[..., :1].copy()
    convert_worker._process_load_volume(req, out)
    assert out.items[0].frames_available is None  # nothing is missing: no incomplete notice


def test_scan_too_short_for_one_cycle_is_unreadable(env, monkeypatch):
    def refuse(reco_id, axis=None, frames=None, **kw):
        raise ValueError("2dseq size mismatch: expected 1 bytes")

    env.phantom_scan.get_dataobj = refuse
    for store in (convert_worker._held_partial, convert_worker._meta_cache):
        store.clear()
    out = _Queue()
    convert_worker._process_load_volume(
        LoadVolumeRequest(job_id="j", path="p", scan_id=1, reco_id=1, frame_start=0, frame_count=1), out
    )
    assert out.items[0].error and "mismatch" in out.items[0].error


# ---- slider ----------------------------------------------------------------------------------------


def test_slider_keeps_m_frames_and_a_lost_frame_says_so(env):
    assert env._view.ranges[-1]["frames"] == M  # not N
    n_requests = len(env.submitted)
    env.on_viewer_frame_change(N + 1)  # a frame that was never acquired
    assert len(env.submitted) == n_requests  # nothing to read
    assert env._view.value[-1] == "frame not acquired"
    assert env._view.views[-1] == {}
    assert "frame not acquired" in env._view.viewer_status[-1]
    env._render_viewer_views()  # another redraw keeps the lost frame empty
    assert env._view.views[-1] == {}
    # back to an acquired frame: it is read again and shows the values
    env.on_viewer_frame_change(N - 1)
    assert env._viewer_volume.shape[3] == 1
    assert np.allclose(env._viewer_volume[..., 0].sum(), PHANTOM[..., N - 1].sum())
    assert env._view.ranges[-1]["frames"] == M


def test_lost_frame_is_never_padded_with_values(env):
    out = _Queue()
    convert_worker._process_load_volume(
        LoadVolumeRequest(job_id="j", path="p", scan_id=1, reco_id=1, frame_start=M - 1, frame_count=1), out
    )
    res = out.items[0]
    release_shared_array(res.shm_name)
    assert res.frames == M and res.frames_available == N  # main sees the frame asked for is lost
    assert tuple(res.shape)[3] == 1  # the last acquired frame, not M-1 frames of zeros


# ---- timecourse, stats, CSV ----------------------------------------------------------------------------


def test_voxel_timecourse_is_n_long_with_the_x_axis_at_m(env):
    env._update_timecourse_plot()
    x, ys = env._timecourse_plot.lines
    assert x == list(range(N)) and len(ys[0]) == N
    assert env._timecourse_plot.kwargs["xlim"] == (0.0, float(M - 1))
    assert env._timecourse_plot.kwargs["lost"] == (float(N), float(M - 1))
    assert env._timecourse_frames == M


def test_roi_timecourse_stats_and_csv_use_available_frames(env):
    env.set_roi("rect", (0, 1, 0, 1))
    win = env._roi["win"] = _Win()
    env._update_roi_plot(env._roi)
    assert len(win.lines[0]) == N
    assert win.kwargs["xlim"] == (0.0, float(M - 1)) and win.kwargs["lost"] == (float(N), float(M - 1))
    assert f"frames: {N} of {M} available" in win.panel
    text = env.roi_csv()
    rows = [r for r in csv.reader(io.StringIO(text)) if r and not r[0].startswith("#")]
    assert rows[0] == ["frame", "mean", "sd", "sem", "n", "available"]
    assert len(rows) == 1 + M
    assert [r[5] for r in rows[1:]] == ["1"] * N + ["0"] * (M - N)
    for r in rows[1 + N:]:
        assert r[1] == "nan" and r[2] == "nan"
    assert all(np.isfinite(float(r[1])) for r in rows[1 : 1 + N])


def test_series_statistics_and_csv_helpers():
    st = series_statistics([1.0, 2.0, 3.0], [0.1] * 3, [4, 4, 4], 4, frames_expected=6)
    assert st["n_frames"] == 3 and st["n_frames_expected"] == 6
    assert st["mean"] == pytest.approx(2.0)  # the three available frames only
    assert "3 of 6 available" in format_series_statistics(st)
    full = series_statistics([1.0, 2.0], [0.1] * 2, [4, 4], 4)
    assert "available" not in format_series_statistics(full)
    kw = dict(roi_id="R1", shape="rect", axis="z", index=0, n_voxels=4, scan=1, reco=1,
              mean=[1.0, 2.0], sd=[0.1, 0.1], n=[4, 4])
    assert "available" not in roi_csv_text(**kw)  # complete scans keep the old columns
    assert "# frames available: 2 of 3" in roi_csv_text(**kw, frames_expected=3)


# ---- plot shading (needs a display) ----------------------------------------------------------------------


def test_plot_shades_lost_frames_gray_with_a_label(gui_gate):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        from brkraw_viewer.ui.components.plotter import PlotCanvas

        root.geometry("400x300")
        plot = PlotCanvas(root)
        plot.pack(fill="both", expand=True)
        root.update()
        y = [float(i) for i in range(N)]
        plot.set_lines(list(range(N)), [y], xlim=(0.0, float(M - 1)), lost=(float(N), float(M - 1)))
        plot._dirty = True
        plot._do_redraw()
        root.update()
        canvas = plot._canvas
        items = canvas.find_withtag("lost")
        kinds = {canvas.type(i) for i in items}
        assert kinds == {"rectangle", "text"}
        texts = [canvas.itemcget(i, "text") for i in items if canvas.type(i) == "text"]
        assert texts == ["!"]  # a compact marker at any width, no inline text
        assert plot._lost_tip_text == f"data lost (frames {N}..{M - 1})"
        marker = canvas.find_withtag("lost_marker")[0]
        assert canvas.tag_bind(marker, "<Enter>") and canvas.tag_bind(marker, "<Leave>")
        ev = type("E", (), {"x_root": 10, "y_root": 10})()
        plot._show_lost_tip(ev)
        assert plot._lost_tip is not None
        assert plot._lost_tip.winfo_children()[0].cget("text") == plot._lost_tip_text
        plot._hide_lost_tip()
        assert plot._lost_tip is None
        rect = [i for i in items if canvas.type(i) == "rectangle"][0]
        x0, _, x1, _ = canvas.coords(rect)
        assert plot._last_x_bounds == (0.0, float(M - 1))  # the axis keeps M frames
        assert x0 > 64 and x1 > x0  # starts inside the plot, right of the data
        plot.set_lines(list(range(N)), [y])  # without lost frames nothing is shaded
        plot._dirty = True
        plot._do_redraw()
        assert not canvas.find_withtag("lost")
    finally:
        root.destroy()


def test_status_rows_report_lost_frames_in_warning(monkeypatch):
    """Image card rows: Frames shows the lost frames flagged as a warning; RGB only for RGB data."""
    import types

    from brkraw_viewer.app.controller.viewer import ViewerController

    ctl = types.SimpleNamespace(
        _viewer_shape=(64, 64, 10, 8), _viewer_frames=8, _frames_available=5, _viewer_hook_enabled=False,
        _tr_status=lambda: ("2500 ms", "method"), _image_title=lambda: "3  EPI", _viewer_res=(0.4, 0.4, 0.4),
        state=types.SimpleNamespace(viewer=types.SimpleNamespace(show_crosshair=True, slicepack_index=0, rgb_mode=False)),
    )
    rows = ViewerController._status_rows(ctl, space_str="Subject RAS", zoom=1.0, slicepacks=1, rgb_eligible=False)
    names = [r[0] for r in rows]
    assert names == ["Image", "Matrix", "Frames", "Voxel", "TR", "Space", "Zoom"]
    # RGB has a pair only while it is on
    for on, value in ((False, None), (True, "On")):
        ctl.state.viewer.rgb_mode = on
        rgb = ViewerController._status_rows(ctl, space_str="Subject RAS", zoom=1.0, slicepacks=1, rgb_eligible=True)
        assert {r[0]: r[1] for r in rgb}.get("RGB") == value
    d = {r[0]: r for r in rows}
    assert d["Matrix"][1] == "64 x 64 x 10" and d["Frames"][2] is True and "lost 3" in d["Frames"][1]
    assert d["TR"][1] == "2500 ms" and d["TR"][3] == "method"
    ctl._frames_available = None
    ctl.state.viewer.rgb_mode = False
    rows = ViewerController._status_rows(ctl, space_str="Scanner", zoom=2.0, slicepacks=2, rgb_eligible=True)
    d = {r[0]: r for r in rows}
    assert "RGB" not in d and d["Frames"] == ("Frames", "8", False)
