"""office#386 V3: preview first, Full load (memmap), notices, reopen from the cache, hook frame_range.

Controller and worker are wired in one process on a synthetic 4D phantom written as a real 2dseq-like
file, so the memmap, the per-frame scaling and the scan cache are the real ones; only brkraw's own scan
object is a fake that counts the frames it is asked for.
"""

from __future__ import annotations

import io
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import FULL_NEEDED_TEXT, HOOK_NO_PREVIEW_TEXT, ViewerController
from brkraw_viewer.app.services import memory_limit, scan_cache, viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import (
    FullLoadProgress,
    FullLoadRequest,
    FullLoadResult,
    LoadVolumeRequest,
    LoadVolumeResult,
    TimecourseRequest,
)
from brkraw_viewer.app.workers.shm import map_shared_array
from brkraw_viewer.core.layers import Layer
from brkraw_viewer.core.roi import roi_mask
from brkraw_viewer.utils.orientation import reorient_to_ras

GB = 1024 * 1024 * 1024
N = 6
SHAPE = (6, 5, 3, N)
SLOPE = np.array([1.0, 2.0, 0.5, 1.0, 4.0, 0.25])
OFFS = np.array([0.0, 0.25, 0.0, 1.0, 0.0, 2.0])
_RNG = np.random.default_rng(7)
RAW = _RNG.integers(-500, 500, size=SHAPE).astype("<i2")
SCALED = (RAW.astype(np.float32) * SLOPE.astype(np.float32) + OFFS.astype(np.float32)).astype(np.float32)  # stored*slope+offset per frame


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _Scan:
    """brkraw's scan reduced to what the worker asks; ``frames`` records every get_dataobj read."""

    image_info = {1: {"num_cycles": N, "dataobj": None}}

    def __init__(self):
        self.avail = {1: SimpleNamespace(file_visu_pars={})}
        self.frames = []

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        self.frames.append(frames)
        if frames is None:
            return RAW.astype(np.float32)
        start, stop = frames.split(":")
        return RAW[..., int(start): int(stop or N)].astype(np.float32)


class _View:
    def __init__(self):
        self.states = []
        self.statuses = []

    def set_viewer_load_state(self, state):
        self.states.append(dict(state))

    def set_status(self, text):
        self.statuses.append(text)

    def after(self, ms, func):
        func()

    def __getattr__(self, name):
        return lambda *a, **k: None


class _Plot:
    def __init__(self):
        self.message = None
        self.lines = None

    def set_lines(self, x, ys, meta=None, y_fmt=None, band=None, **kw):
        self.lines = (list(x), [list(y) for y in ys])
        self.message = None

    def set_message(self, text):
        self.message = text

    def set_vline(self, value):
        pass


class _Win:
    def __init__(self):
        self.message = None
        self.lines = None

    def set_lines(self, x, ys, meta=None, y_fmt=None, band=None, **kw):
        self.lines = (list(x), [list(y) for y in ys])
        self.message = None

    def set_message(self, text):
        self.message = text

    def set_stats(self, text):
        pass

    def set_vline(self, value):
        pass

    def exists(self):
        return True


def _write_source(tmp_path: Path, name="2dseq") -> tuple:
    path = tmp_path / name
    path.write_bytes(np.asfortranarray(RAW).tobytes(order="F"))
    st = path.stat()
    layout = dict(
        dtype=RAW.dtype.str, shape=SHAPE, order="F", offset=0, frame_axis=3, num_frames=N,
        bytes_per_frame=int(np.prod(SHAPE[:3])) * 2, slope=[float(v) for v in SLOPE],
        offset_value=[float(v) for v in OFFS], source="2dseq", source_path=str(path), source_member=None,
        source_size=st.st_size, source_mtime_ns=st.st_mtime_ns,
    )
    return path, layout


@pytest.fixture
def penv(monkeypatch, tmp_path):
    cfg = viewer_config.default_viewer_config()
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(memory_limit, "installed_memory", lambda: (64 * GB, False))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", lambda name: {})
    monkeypatch.setattr(viewer_config, "resolve_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(scan_cache, "is_network_path", lambda p: False)
    stores = (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans,
              convert_worker._held_hook_keys, convert_worker._held_hook_data, convert_worker._full_scans,
              convert_worker._held_partial)
    for store in stores:
        store.clear()
    path, layout = _write_source(tmp_path)
    scan = _Scan()
    monkeypatch.setattr(convert_worker, "_CANCEL", None)
    monkeypatch.setattr(convert_worker, "_get_loader", lambda p: object())
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scan)
    monkeypatch.setattr(convert_worker, "_frame_axis_number", lambda s, r: 3)
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: np.eye(4))
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: scan_cache.validate_layout(layout))
    ctrl = ViewerController()
    ctrl.scan = scan
    ctrl.layout = layout
    ctrl.source = path
    ctrl.submitted = []
    ctrl.out = []

    def answer(req):
        out = _Queue()
        convert_worker._process_timecourse(req, out)
        return out.items[0]

    ctrl.answer = answer

    def submit(req):
        ctrl.submitted.append(req)
        out = _Queue()
        if isinstance(req, LoadVolumeRequest):
            convert_worker._process_load_volume(req, out)
            ctrl._on_volume_result(out.items[0])
        elif isinstance(req, FullLoadRequest):
            convert_worker._process_full_load(req, out)
            ctrl.out = list(out.items)
            for item in out.items:
                if isinstance(item, FullLoadProgress):
                    ctrl._on_full_load_progress(item)
                else:
                    ctrl._on_full_load_result(item)
        elif isinstance(req, TimecourseRequest):
            ctrl._on_timecourse_result(answer(req))

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None)
    ctrl.state.dataset.path = tmp_path / "study"
    ctrl.state.dataset.selected_scan_id = 1
    ctrl.state.dataset.selected_reco_id = 1
    ctrl._resolve_cycle_frames = lambda: N
    ctrl._view = _View()
    ctrl._timecourse_plot = _Plot()
    ctrl._timecourse_window = SimpleNamespace(winfo_exists=lambda: True)
    ctrl._request_viewer_volume()
    yield ctrl
    for store in stores:
        store.clear()


def _loads(ctrl):
    return [r for r in ctrl.submitted if isinstance(r, LoadVolumeRequest)]


def _tc_requests(ctrl):
    return [r for r in ctrl.submitted if isinstance(r, TimecourseRequest)]


# ---- 1. preview on open ---------------------------------------------------------------------


def test_open_reads_frame_zero_only_and_shows_the_preview_badge(penv):
    assert penv.scan.frames == ["0:1"]  # one frame block, never the whole series
    assert penv._in_preview() and not penv._is_full()
    state = penv._view.states[-1]
    assert state["mode"] == "preview" and state["frames"] == N
    assert _loads(penv)[0].preview is True
    assert penv._viewer_raw_volume.shape[3] == 1
    ras, _ = reorient_to_ras(SCALED[..., :1], np.eye(4))
    assert np.allclose(penv._viewer_volume, ras)  # frame 0 drawn with frame 0's slope/offset


def test_a_single_frame_scan_has_no_badge(penv):
    penv._viewer_frames = 1
    assert penv._load_state()["frames"] == 1  # the badge shows only for N > 1 (the panel checks it)
    penv._preview = False
    assert penv._load_state()["mode"] == "none"


# ---- 2. features that need every frame do not load by themselves -----------------------------


def test_slider_past_frame_zero_asks_for_a_full_load(penv):
    count = len(_loads(penv))
    penv.on_viewer_frame_change(3)
    assert penv.state.viewer.frame_index == 0
    assert len(_loads(penv)) == count and penv.scan.frames == ["0:1"]
    assert FULL_NEEDED_TEXT in penv._view.statuses[-1]


def test_timecourse_plot_roi_and_label_plot_wait_for_the_full_load(penv):
    penv._update_timecourse_plot()
    assert penv._timecourse_plot.message == FULL_NEEDED_TEXT
    penv._request_timecourse((1, 1, 1))
    penv.set_roi("rect", (0, 2, 0, 2), axis=2)
    win = penv._roi["win"] = _Win()
    penv._update_roi_plot(penv._roi)
    assert win.message == FULL_NEEDED_TEXT
    with pytest.raises(ValueError, match="Full load needed"):
        penv.roi_timecourse(wait=True, timeout=0.1)
    label_win = _Win()
    penv.label_window = lambda: label_win
    penv._label_source = lambda: (None, None, viewer_module._LOADING_FULL)
    penv._update_label_plot()
    assert label_win.message == FULL_NEEDED_TEXT
    assert _tc_requests(penv) == []  # nothing was asked of the worker
    assert [r for r in _loads(penv) if r.job_id.startswith("viewer-full-")] == []
    assert penv.scan.frames == ["0:1"]


# ---- 3. Full load -----------------------------------------------------------------------------


def test_full_load_memmaps_the_source_in_place_and_the_features_work(penv):
    assert penv.start_full_load() is True
    assert penv._full_job_id is None and penv._is_full() and not penv._in_preview()
    cached = penv._full["cached"]
    assert isinstance(cached.raw, np.memmap) and Path(cached.path) == penv.source  # in place, no copy
    assert penv._view.states[-1]["mode"] == "none"  # the badge is gone
    assert any(isinstance(o, FullLoadProgress) for o in penv.out)
    assert penv.scan.frames == ["0:1"]  # the series was never read through brkraw
    # frame slider: the frame is read from the memmap and scaled with its own slope/offset, no request
    count = len(_loads(penv))
    penv.on_viewer_frame_change(4)
    assert penv.state.viewer.frame_index == 4 and len(_loads(penv)) == count
    assert np.allclose(penv._viewer_raw_volume[..., 0], SCALED[..., 4])
    # time course of a voxel equals the scaled values of the source (RAS grid)
    ras, _ = reorient_to_ras(SCALED, np.eye(4))
    # the plot re-requests the voxel the viewer sits on, so move the viewer to the asked voxel first
    penv.state.viewer.x_index, penv.state.viewer.y_index, penv.state.viewer.z_index = 2, 3, 1
    penv._request_timecourse((2, 3, 1))
    assert penv._timecourse_series is not None
    assert penv._timecourse_series[0][10] == (2, 3, 1)
    assert np.allclose(penv._timecourse_series[1], ras[2, 3, 1, :])
    # ROI series
    penv.set_roi("rect", (1, 3, 0, 2), axis=2)
    tc = penv.roi_timecourse()
    z = penv.state.viewer.z_index
    plane = np.take(ras, z, axis=2)
    mask = roi_mask("rect", plane.shape[:2], (1, 3, 0, 2))
    assert tc["values"] == pytest.approx([float(plane[mask][:, f].mean()) for f in range(N)])


def test_full_load_for_an_archive_copies_once_and_a_reopen_uses_the_copy(penv, monkeypatch, tmp_path):
    layout = dict(penv.layout, source_path=None, source_member="study.zip/2dseq")
    opened = []

    def opener():
        opened.append(1)
        return io.BytesIO(penv.source.read_bytes())

    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: scan_cache.validate_layout(layout))
    monkeypatch.setattr(convert_worker, "_member_opener", lambda scan, rid: opener)
    penv._reset_load_state()
    penv._request_viewer_volume()
    assert penv._in_preview()
    penv.start_full_load()
    assert penv._is_full() and opened == [1]
    cached = penv._full["cached"]
    assert cached.key is not None and Path(cached.path).parent == tmp_path / "cache" / "viewer" / "scans"
    # reopen: nothing in memory, the cache entry is valid, so the scan opens fully loaded at once
    convert_worker._full_scans.clear()
    convert_worker._meta_cache.clear()
    penv._reset_load_state()
    penv._request_viewer_volume()
    assert penv._is_full() and not penv._in_preview()
    assert opened == [1]  # not copied again
    assert penv._view.states[-1]["mode"] == "none"


def test_cancel_keeps_the_preview_and_leaves_no_file(penv, monkeypatch, tmp_path):
    layout = dict(penv.layout, source_path=None, source_member="study.zip/2dseq")
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: scan_cache.validate_layout(layout))
    monkeypatch.setattr(convert_worker, "_member_opener", lambda scan, rid: (lambda: io.BytesIO(penv.source.read_bytes())))
    penv._reset_load_state()
    penv._request_viewer_volume()
    event = threading.Event()
    event.set()
    monkeypatch.setattr(convert_worker, "_CANCEL", event)
    penv.start_full_load()
    assert any(isinstance(o, FullLoadResult) and o.cancelled for o in penv.out)
    assert penv._in_preview() and penv._full is None and penv._full_job_id is None
    base = tmp_path / "cache" / "viewer" / "scans"
    assert list(base.glob("*")) == [] if base.exists() else True  # no .partial, no data, no json
    assert "cancelled" in penv._view.statuses[-1]


def test_a_cancel_button_press_sets_the_worker_flag(penv):
    calls = []
    penv._worker.cancel_full_load = lambda: calls.append(1)
    penv._full_job_id = "fullload-x"
    penv.cancel_full_load()
    assert calls == [1]


def test_stale_full_load_results_are_dropped(penv):
    penv._on_full_load_result(FullLoadResult(job_id="not-the-current-one", info={"layout": {}}))
    assert penv._in_preview() and penv._full is None


def test_memmapped_full_load_ignores_the_memory_guard(penv):
    req = FullLoadRequest(job_id="f1", path=str(penv.state.dataset.path), scan_id=1, reco_id=1,
                          memory_limit_bytes=1, peak_limit_bytes=1)
    out = _Queue()
    convert_worker._process_full_load(req, out)
    assert out.items[-1].info is not None and out.items[-1].confirm is None


def test_preview_and_full_load_show_the_same_values_voxel_by_voxel(penv):
    """Per-frame slope/offset scan: preview frame 0, Full load frame 0 and every other frame are the scaled
    values (stored * slope + offset of that frame), equal voxel by voxel between preview and Full load."""
    preview0 = np.array(penv._viewer_volume)
    assert penv.start_full_load()
    assert penv._serve_full_frame(0)
    full0 = np.array(penv._viewer_volume)
    assert preview0.shape == full0.shape
    assert np.array_equal(preview0, full0)  # voxel by voxel, frame 0
    ras0, _ = reorient_to_ras(SCALED[..., :1], np.eye(4))
    assert np.allclose(full0, ras0)
    for f in range(1, N):
        assert penv._serve_full_frame(f)
        ras, _ = reorient_to_ras(SCALED[..., f: f + 1], np.eye(4))
        assert np.allclose(np.asarray(penv._viewer_volume), ras)
    assert not np.allclose(np.asarray(penv._viewer_volume), np.asarray(RAW[..., N - 1: N]))  # slope 0.25 / offset 2


def test_get_series_after_full_load_is_scaled_lazily_not_a_float_copy(penv):
    penv.start_full_load()
    series, aff = penv.get_series(timeout=1.0)
    raw = penv._full["cached"].raw
    assert isinstance(raw, np.memmap)
    assert isinstance(series, scan_cache.ScaledSeries)  # lazy: per-request scaling of memmap reads
    assert np.shares_memory(series._view, raw)
    ras, _ = reorient_to_ras(SCALED, np.eye(4))
    assert series.shape == ras.shape
    assert np.allclose(series[2, 3, 1, :], ras[2, 3, 1, :])
    assert np.allclose(series[..., 4], ras[..., 4])
    assert np.allclose(series[:, :, 1, 1:4], ras[:, :, 1, 1:4])
    assert np.allclose(np.asarray(series), ras)
    assert aff.shape == (4, 4)
    assert [r for r in _loads(penv) if r.job_id.startswith("viewer-series-")] == []  # no worker request


def test_label_plot_after_full_load_reads_the_memmap_in_chunks(penv, monkeypatch):
    from brkraw_viewer.core import labelstats

    penv.start_full_load()
    raw = penv._full["cached"].raw
    ras, _ = reorient_to_ras(SCALED, np.eye(4))
    labels = np.zeros(ras.shape[:3], dtype=np.int32)
    labels[:3, :2, :] = 1
    labels[3:, 3:, :] = 2
    seen = []
    real_series = labelstats.label_series
    real_chunked = labelstats.label_series_chunked

    def spy(data, lab):
        seen.append((data.shape[3], data.dtype))
        return real_series(data, lab)

    voxels = int(np.prod(ras.shape[:3]))
    monkeypatch.setattr(labelstats, "label_series", spy)
    monkeypatch.setattr(labelstats, "label_series_chunked", lambda d, l: real_chunked(d, l, chunk_bytes=8 * voxels * 2))
    win = _Win()
    got = {}
    win.set_data = lambda entries, x, single_frame=False: got.update(entries=entries, x=x)
    penv.label_window = lambda: win
    layer = Layer(id="l", name="l", kind="label", source="array", space="scanner", shape=labels.shape,
                  affine=np.eye(4), dtype=str(labels.dtype), editable=True)
    penv._paint_target = lambda: (layer, labels)
    penv._label_colors = lambda layer, lab: {}
    penv._update_label_plot()
    assert seen and all(n <= 2 and dt == np.float32 for n, dt in seen)  # scaled chunks of the memmap
    assert sum(n for n, _ in seen) == N and got["x"] == list(range(N))
    first = {e["value"]: e for e in got["entries"]}
    assert first[1]["mean"] == pytest.approx(ras[labels == 1].astype(np.float64).mean(axis=0))
    assert first[2]["stats"]["tsnr"] is not None
    assert [r for r in _loads(penv) if r.job_id.startswith("viewer-full-")] == []  # no full volume request


# ---- hooks -------------------------------------------------------------------------------------


class _HookScan:
    image_info = {1: {"num_cycles": N, "dataobj": None}}

    def __init__(self, frame_range, progress=False):
        self.avail = {1: SimpleNamespace(file_visu_pars={
            "VisuCoreSize": [SHAPE[0], SHAPE[1]], "VisuCoreFrameCount": SHAPE[2] * N,
            "VisuCoreWordType": "_16BIT_SGN_INT",
        })}
        self.frames = []
        self.blocking_seen = []
        self._with_progress = progress
        self._converter_hook = {"get_dataobj": self._read_progress if progress else self._read}
        if frame_range:
            self._converter_hook["frame_range"] = True

    def _read(self, scan, reco_id, **kw):  # never called: the scan's own method below stands in
        raise AssertionError

    def _read_progress(self, scan, reco_id, progress=None, **kw):
        raise AssertionError

    def get_dataobj(self, reco_id, axis=None, frames=None, progress=None, **kwargs):
        self.frames.append(frames)
        ev = convert_worker._BLOCKING
        self.blocking_seen.append(bool(ev is not None and ev.is_set()))
        if frames is None:
            for i in range(N):
                if progress is not None:
                    progress(i + 1, N)
            return (RAW * 3).astype(np.float32)
        start, stop = frames.split(":")
        return (RAW[..., int(start): int(stop or N)] * 3).astype(np.float32)


@pytest.fixture
def henv(monkeypatch, tmp_path):
    monkeypatch.setattr(viewer_config, "resolve_cache_dir", lambda: tmp_path / "cache")
    stores = (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans,
              convert_worker._held_hook_keys, convert_worker._held_hook_data, convert_worker._full_scans)
    for store in stores:
        store.clear()
    box = SimpleNamespace(scan=None)
    monkeypatch.setattr(convert_worker, "_CANCEL", None)
    monkeypatch.setattr(convert_worker, "_get_loader", lambda p: object())
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: box.scan)
    monkeypatch.setattr(convert_worker, "_frame_axis_number", lambda s, r: 3)
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: np.eye(4))
    monkeypatch.setattr(convert_worker, "_affine_for_request", lambda scan, task, hook_args: np.eye(4).tolist())
    yield box
    for store in stores:
        store.clear()


def _hook_load(path, **kw):
    base = dict(job_id="j", path=str(path), scan_id=1, reco_id=1, frame_start=0, frame_count=1,
                hook_name="fake", hook_args=None, preview=True)
    base.update(kw)
    out = _Queue()
    convert_worker._process_load_volume(LoadVolumeRequest(**base), out)
    res = out.items[0]
    data = map_shared_array(res.shm_name, res.shape, res.dtype) if res.shm_name else None
    return res, data


def test_hook_with_frame_range_previews_frame_zero_then_full_loads_into_the_cache(henv, tmp_path):
    henv.scan = scan = _HookScan(frame_range=True)
    res, data = _hook_load(tmp_path / "study")
    assert scan.frames == ["0:1"] and res.preview and res.frames == N and not res.hook_no_preview
    assert data.shape[3] == 1 and np.allclose(data[..., 0], RAW[..., 0] * 3)
    assert convert_worker._held_hook_data == {}  # the preview holds no result
    out = _Queue()
    convert_worker._process_full_load(
        FullLoadRequest(job_id="f", path=str(tmp_path / "study"), scan_id=1, reco_id=1, hook_name="fake"), out)
    done = out.items[-1]
    assert done.info["kind"] == "npy" and scan.frames == ["0:1", None]
    assert Path(done.info["path"]).suffix == ".npy"
    cached = scan_cache.attach(done.info["layout"], done.info["path"], kind="npy")
    assert np.allclose(cached.frame(3), RAW[..., 3] * 3)
    # a later frame comes from the memmap: the hook is not called again
    res2, data2 = _hook_load(tmp_path / "study", frame_start=3, preview=False)
    assert scan.frames == ["0:1", None] and np.allclose(data2[..., 0], RAW[..., 3] * 3) and not res2.preview
    # reopen after a restart: the cache entry is found, no hook call, fully loaded at once
    convert_worker._full_scans.clear()
    convert_worker._held_hook_data.clear()
    res3, data3 = _hook_load(tmp_path / "study")
    assert res3.full is not None and not res3.preview and scan.frames == ["0:1", None]
    assert np.allclose(data3[..., 0], RAW[..., 0] * 3)


def test_hook_without_frame_range_asks_main_for_a_cancellable_full_load_with_a_notice(henv, tmp_path, monkeypatch):
    henv.scan = scan = _HookScan(frame_range=False)
    res, data = _hook_load(tmp_path / "study")
    assert scan.frames == []  # nothing is reconstructed inside the load request: no progress, no Cancel there
    assert res.hook_no_preview and res.needs_full and res.shm_name is None
    assert convert_worker._held_hook_data == {}
    ctrl = ViewerController()
    ctrl._view = _View()
    started = []
    ctrl.start_full_load = lambda: started.append(1) or True
    ctrl._viewer_job_id = "j"
    ctrl._on_volume_result(res)
    assert started == [1]
    assert ctrl._load_state()["notice"] == HOOK_NO_PREVIEW_TEXT


def test_hook_without_progress_is_an_indeterminate_blocking_full_load(henv, tmp_path, monkeypatch):
    henv.scan = scan = _HookScan(frame_range=False)
    flag = threading.Event()
    monkeypatch.setattr(convert_worker, "_BLOCKING", flag)
    out = _Queue()
    convert_worker._process_full_load(
        FullLoadRequest(job_id="f", path=str(tmp_path / "study"), scan_id=1, reco_id=1, hook_name="fake"), out)
    assert scan.blocking_seen == [True] and not flag.is_set()  # marked only while the hook call runs
    assert isinstance(out.items[0], FullLoadProgress) and out.items[0].total == 0  # indeterminate
    assert out.items[-1].info is not None
    # the first frame is then served from the cache (held result of the memmap), values of the hook
    res, data = _hook_load(tmp_path / "study", preview=False)
    assert res.shm_name and np.allclose(data[..., 0], RAW[..., 0] * 3) and res.frames == N


def test_hook_with_progress_reports_frames_and_cancel_stops_it_and_leaves_nothing(henv, tmp_path, monkeypatch):
    henv.scan = scan = _HookScan(frame_range=False, progress=True)
    flag = threading.Event()
    monkeypatch.setattr(convert_worker, "_BLOCKING", flag)
    out = _Queue()
    req = FullLoadRequest(job_id="f", path=str(tmp_path / "study"), scan_id=1, reco_id=1, hook_name="fake")
    convert_worker._process_full_load(req, out)
    progress = [o for o in out.items if isinstance(o, FullLoadProgress)]
    assert scan.blocking_seen == [False]  # interruptible: the hook gets progress=, no worker restart is needed
    assert progress[0].done == 1 and progress[0].total == N  # frames done / total, from the hook
    assert any(p.done == N and p.total == N for p in progress)
    # Cancel pressed during the hook: the hook's next progress call stops it
    for store in (convert_worker._full_scans, convert_worker._held_hook_data):
        store.clear()
    shutil_target = tmp_path / "cache"
    for f in shutil_target.rglob("*") if shutil_target.exists() else []:
        if f.is_file():
            f.unlink()
    event = threading.Event()
    monkeypatch.setattr(convert_worker, "_CANCEL", event)
    real = scan.get_dataobj

    def cancelling(reco_id, **kw):
        event.set()
        return real(reco_id, **kw)

    scan.get_dataobj = cancelling
    out2 = _Queue()
    convert_worker._process_full_load(
        FullLoadRequest(job_id="g", path=str(tmp_path / "study"), scan_id=1, reco_id=1, hook_name="fake",
                        hook_args={"x": 1}), out2)
    assert out2.items[-1].cancelled and out2.items[-1].info is None
    assert convert_worker._held_hook_data == {} and convert_worker._full_scans == {}
    assert not [f for f in (tmp_path / "cache").rglob("*.partial")] if (tmp_path / "cache").exists() else True


def test_the_memory_guard_stays_for_a_hook_full_load_but_not_for_its_preview(henv, tmp_path):
    henv.scan = _HookScan(frame_range=True)
    res, _ = _hook_load(tmp_path / "study", memory_limit_bytes=1)
    assert res.preview and not res.needs_confirm
    out = _Queue()
    convert_worker._process_full_load(
        FullLoadRequest(job_id="f", path=str(tmp_path / "study"), scan_id=1, reco_id=1, hook_name="fake",
                        memory_limit_bytes=1), out)
    assert out.items[-1].confirm is not None and out.items[-1].confirm.needs_confirm
    assert out.items[-1].info is None


# ---- 9. config default --------------------------------------------------------------------------


def test_the_scan_cache_default_bound_is_the_config_default():
    assert viewer_config.default_viewer_config()["cache"]["max_gb"] == 20
    assert scan_cache.DEFAULT_MAX_GB == viewer_config.default_viewer_config()["cache"]["max_gb"]


def test_full_load_worker_timecourse_uses_the_ras_mapping_on_every_axis(penv, monkeypatch):
    """A flipped and permuted affine: the display voxel maps to a different source voxel on every axis."""
    penv.start_full_load()
    aff = np.array([[0, -1, 0, 0], [0, 0, 1, 0], [-1, 0, 0, 0], [0, 0, 0, 1]], dtype=float)
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: aff)
    convert_worker._meta_cache.clear()  # the eye affine of the earlier requests is memoized
    ras, _ = reorient_to_ras(SCALED, aff)
    assert ras.shape[:3] != SCALED.shape[:3] or not np.allclose(ras[..., 0], SCALED[..., 0])
    req = TimecourseRequest(
        job_id="t", path=str(penv.state.dataset.path), scan_id=1, reco_id=1, index=(1, 2, 3),
        extra_indices=(), slicepack_index=0, space="raw", subject_type=None, subject_pose=None,
        flip_x=False, flip_y=False, flip_z=False, hook_name=None, hook_args=None,
    )
    res = penv.answer(req)
    assert res.error is None
    assert np.allclose(res.values, ras[1, 2, 3, :])
