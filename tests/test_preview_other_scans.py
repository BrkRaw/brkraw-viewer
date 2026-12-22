"""office#386 V5: preview, Full load and scaled values for scans outside the plain single-pack 4D path.

Same wiring as test_preview_fullload.py (controller and worker in one process, a real 2dseq-like file, the real
scan cache and scaling); brkraw's scan object is a fake that mimics ``get_dataobj`` of the old full-read path
(stored values, brkraw's z-axis swap, one array per slice pack) and counts what it is asked for. The expected
values come from an independent loop over the frames with Bruker's slope/offset list (slice fastest).
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import memory_limit, scan_cache, viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import (
    FullLoadProgress,
    FullLoadRequest,
    LoadVolumeRequest,
    TimecourseRequest,
)
from brkraw_viewer.app.workers.shm import map_shared_array
from brkraw_viewer.utils.orientation import reorient_to_ras

GB = 1024 * 1024 * 1024
RNG = np.random.default_rng(11)

# name -> raw shape, brkraw's z-axis swap (None or 3), slice packs (z ranges after the swap), complete frames
CASES = {
    "packs": dict(shape=(6, 5, 4, 5), zswap=None, packs=[(0, 2), (2, 4)], have=None),
    "swap": dict(shape=(6, 5, 3, 4), zswap=3, packs=[(0, 4)], have=None),
    "truncated": dict(shape=(6, 5, 3, 6), zswap=None, packs=[(0, 3)], have=4),
    # brkraw reports no frame axis (frame_axis None): the viewer's frames still run over the last axis
    "noframeaxis": dict(shape=(6, 5, 3, 4), zswap=None, packs=[(0, 3)], have=None, direct=True),
}


def _norm_shape(shape, zswap):
    out = list(shape)
    if zswap:
        out[2], out[zswap] = out[zswap], out[2]
    return tuple(out)


def _truth(raw, slope, offs, zswap):
    """Stored values scaled with the slope/offset of their own frame (slice fastest), in brkraw's axis order."""
    out = np.empty(raw.shape, dtype=np.float32)
    na = raw.shape[2]
    for a in range(raw.shape[2]):
        for b in range(raw.shape[3]):
            f = a + na * b
            out[:, :, a, b] = raw[:, :, a, b].astype(np.float32) * np.float32(slope[f]) + np.float32(offs[f])
    return np.swapaxes(out, 2, zswap) if zswap else out


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _Scan:
    """What brkraw's old read gives: stored values in the normalized axis order, one array per slice pack."""

    image_info = {1: {"num_cycles": 2, "dataobj": None}}

    def __init__(self, stored_norm, packs):
        self.avail = {1: SimpleNamespace(file_visu_pars={})}
        self.stored = stored_norm
        self.packs = packs
        self.reads = []
        self.image_info = {1: {"num_cycles": int(stored_norm.shape[-1]), "dataobj": None}}

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        self.reads.append(frames)
        data = self.stored
        if frames is not None:
            start, stop = frames.split(":")
            data = data[..., int(start): int(stop or data.shape[-1])]
        parts = [data[:, :, z0:z1] for z0, z1 in self.packs]
        return parts[0] if len(parts) == 1 else tuple(parts)


class _View:
    def __init__(self):
        self.statuses = []

    def set_status(self, text):
        self.statuses.append(text)

    def after(self, ms, func):
        func()

    def __getattr__(self, name):
        return lambda *a, **k: None


def _plain_layout(path: Path, shape, order="F", **extra):
    st = path.stat()
    n = int(np.prod(shape))
    out = dict(
        dtype="<i2", shape=tuple(shape), order=order, offset=0, frame_axis=3, num_frames=shape[3],
        bytes_per_frame=n * 2 // shape[3], source="2dseq", source_path=str(path), source_member=None,
        source_size=st.st_size, source_mtime_ns=st.st_mtime_ns, slope=1.0, offset_value=0.0,
    )
    out.update(extra)
    return out


@pytest.fixture
def stores():
    names = ("_meta_cache", "_held_recos", "_held_scans", "_held_hook_keys", "_held_hook_data", "_full_scans", "_held_partial")
    got = [getattr(convert_worker, n) for n in names]
    for store in got:
        store.clear()
    yield got
    for store in got:
        store.clear()


def _setup(monkeypatch, tmp_path, stores, case):
    spec = CASES[case]
    shape, zswap, packs, have = spec["shape"], spec["zswap"], spec["packs"], spec["have"]
    nframes_raw = int(np.prod(shape[2:]))
    slope = [float(v) for v in RNG.uniform(0.25, 3.0, nframes_raw)]
    offs = [float(v) for v in RNG.uniform(-2.0, 2.0, nframes_raw)]
    raw = RNG.integers(-500, 500, size=shape).astype("<i2")
    truth = _truth(raw, slope, offs, zswap)  # brkraw's axis order, every frame the metadata promises
    path = tmp_path / "2dseq"
    body = np.asfortranarray(raw if have is None else raw[..., :have]).tobytes(order="F")
    path.write_bytes(body + (b"\x01" * 7 if have is not None else b""))
    avail_shape = shape if have is None else shape[:3] + (have,)
    nshape = _norm_shape(shape, zswap)
    frames = nshape[3]
    rfa = 2 if zswap else 3
    layout = _plain_layout(path, avail_shape, slope=slope, offset_value=offs)
    layout.update(
        frame_axis=rfa, num_frames=avail_shape[rfa], zswap=zswap, packs=packs,
        scale_axis=None if spec.get("direct") else 3, direct=bool(spec.get("direct")),
        bytes_per_frame=int(np.prod(avail_shape)) * 2 // avail_shape[rfa],
    )
    if have is not None:
        layout.update(full_shape=tuple(shape), truncated=True, frames_expected=shape[3])
        layout["source_size"] = path.stat().st_size
    spec_scale = dict(shape=tuple(shape), frame_axis=3, scale_axis=layout["scale_axis"], slope=slope, offset_value=offs, zswap=zswap, packs=packs)

    cfg = viewer_config.default_viewer_config()
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(memory_limit, "installed_memory", lambda: (64 * GB, False))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", lambda name: {})
    monkeypatch.setattr(viewer_config, "resolve_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(scan_cache, "is_network_path", lambda p: False)
    scan = _Scan(truth_stored(raw, zswap), packs)
    monkeypatch.setattr(convert_worker, "_CANCEL", None)
    monkeypatch.setattr(convert_worker, "_get_loader", lambda p: object())
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scan)
    monkeypatch.setattr(convert_worker, "_frame_axis_number", lambda s, r: 3)
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: np.eye(4))
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: scan_cache.validate_layout(layout))
    monkeypatch.setattr(convert_worker, "_scale_spec", lambda s, key: spec_scale)
    ctrl = ViewerController()
    ctrl.scan, ctrl.layout, ctrl.source, ctrl.packs = scan, layout, path, packs
    ctrl.truth, ctrl.frames, ctrl.have = truth, frames, (have if have is not None else frames)
    ctrl.submitted = []

    def submit(req):
        ctrl.submitted.append(req)
        out = _Queue()
        if isinstance(req, LoadVolumeRequest):
            convert_worker._process_load_volume(req, out)
            ctrl._on_volume_result(out.items[0])
        elif isinstance(req, FullLoadRequest):
            convert_worker._process_full_load(req, out)
            for item in out.items:
                if isinstance(item, FullLoadProgress):
                    ctrl._on_full_load_progress(item)
                else:
                    ctrl._on_full_load_result(item)
        elif isinstance(req, TimecourseRequest):
            out = _Queue()
            convert_worker._process_timecourse(req, out)
            ctrl._on_timecourse_result(out.items[0])

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None)
    ctrl.state.dataset.path = tmp_path / "study"
    ctrl.state.dataset.selected_scan_id = 1
    ctrl.state.dataset.selected_reco_id = 1
    ctrl._resolve_cycle_frames = lambda: frames
    ctrl._view = _View()
    ctrl._request_viewer_volume()
    return ctrl


def truth_stored(raw, zswap):
    """The stored values in brkraw's axis order: what the old read returns."""
    return np.swapaxes(raw, 2, zswap) if zswap else raw


@pytest.fixture(params=sorted(CASES))
def env(request, monkeypatch, tmp_path, stores):
    return _setup(monkeypatch, tmp_path, stores, request.param)


def _shown(ctrl, frame, pack):
    z0, z1 = ctrl.packs[pack]
    expect, _ = reorient_to_ras(ctrl.truth[:, :, z0:z1, frame: frame + 1], np.eye(4))
    return expect


# ---- preview: frame 0 of the selected pack, read without brkraw ------------------------------------------


def test_preview_is_frame_zero_scaled_and_reads_only_frame_zero(env):
    assert env._in_preview()
    assert env.scan.reads == []  # a direct block read of the 2dseq, not a series read through brkraw
    assert np.asarray(env._viewer_raw_volume).shape[3] == 1
    assert env._viewer_frames == env.frames
    assert np.allclose(np.asarray(env._viewer_volume), _shown(env, 0, 0))


def test_preview_of_another_slice_pack_reads_that_pack_only(env):
    if len(env.packs) < 2:
        pytest.skip("one slice pack")
    env.on_viewer_slicepack_change(1)
    assert env._in_preview() and env.scan.reads == []
    z0, z1 = env.packs[1]
    assert np.asarray(env._viewer_raw_volume).shape[2] == z1 - z0
    assert np.allclose(np.asarray(env._viewer_volume), _shown(env, 0, 1))


def test_truncated_preview_marks_the_lost_frames(env):
    if env.have == env.frames:
        pytest.skip("complete 2dseq")
    assert env._frames_available == env.have and env._viewer_frames == env.frames
    assert "incomplete" in env._incomplete_text()


# ---- Full load: the memmap in place, every frame a view served scaled ------------------------------------


def test_full_load_serves_every_frame_voxel_by_voxel_from_the_memmap(env):
    assert env.start_full_load() is True
    assert env._is_full() and not env._in_preview()
    cached = env._full["cached"]
    assert isinstance(cached.raw, np.memmap) and Path(cached.path) == env.source  # in place, no copy
    assert cached.num_frames == env.have  # only the complete frames are mapped
    view = env._full_display_view()
    assert np.shares_memory(view, cached.raw)  # the display grid is a view, not a copy
    for pack in range(len(env.packs)):
        env.state.viewer.slicepack_index = pack
        for f in range(env.have):
            assert env._serve_full_frame(f)
            assert np.allclose(np.asarray(env._viewer_volume), _shown(env, f, pack)), (pack, f)
    assert env.scan.reads == []  # brkraw never read the series


def test_switching_slice_pack_after_full_load_does_not_read_the_file_again(env, monkeypatch):
    if len(env.packs) < 2:
        pytest.skip("one slice pack")
    env.start_full_load()
    opened = []
    real_map, real_read = scan_cache._memmap, convert_worker._read_plan_block
    monkeypatch.setattr(scan_cache, "_memmap", lambda *a, **k: opened.append("map") or real_map(*a, **k))
    monkeypatch.setattr(convert_worker, "_read_plan_block", lambda *a, **k: opened.append("read") or real_read(*a, **k))
    env.on_viewer_slicepack_change(1)
    assert opened == [] and env.scan.reads == []
    assert env._is_full()
    assert np.allclose(np.asarray(env._viewer_volume), _shown(env, 0, 1))
    env.on_viewer_frame_change(2)
    assert np.allclose(np.asarray(env._viewer_volume), _shown(env, 2, 1))


def test_series_and_time_course_are_scaled_lazily_per_voxel(env):
    env.start_full_load()
    pack = len(env.packs) - 1
    env.state.viewer.slicepack_index = pack
    env._viewer_raw_affine = np.eye(4).tolist()
    series, _ = env.get_series(timeout=1.0)
    assert isinstance(series, scan_cache.ScaledSeries)
    assert np.shares_memory(series._view, env._full["cached"].raw)  # no float copy of the series
    assert 0 in series._s.strides  # the scaling is a broadcast of a few values, not an array of the data's size
    z0, z1 = env.packs[pack]
    expect, _ = reorient_to_ras(env.truth[:, :, z0:z1, : env.have], np.eye(4))
    assert series.shape == expect.shape
    assert np.allclose(series[2, 3, 1, :], expect[2, 3, 1, :])
    assert np.allclose(series[:, :, 0, 1:3], expect[:, :, 0, 1:3])
    assert np.allclose(np.asarray(series), expect)


def test_time_course_of_a_voxel_in_the_selected_pack(env):
    env.start_full_load()
    pack = len(env.packs) - 1
    env.state.viewer.slicepack_index = pack
    z0, z1 = env.packs[pack]
    expect, _ = reorient_to_ras(env.truth[:, :, z0:z1, : env.have], np.eye(4))
    req = TimecourseRequest(
        job_id="tc", path=str(env.state.dataset.path), scan_id=1, reco_id=1, index=(2, 3, 1),
        slicepack_index=pack, space="scanner",
    )
    out = _Queue()
    convert_worker._process_timecourse(req, out)
    assert out.items[0].error is None
    assert np.allclose(out.items[0].values, expect[2, 3, 1, :])
    assert out.items[0].frames_expected == (env.frames if env.have < env.frames else None)  # the lost-frame marker


# ---- every other scan: the same scaled values on the old paths --------------------------------------------


def _old_path_env(monkeypatch, tmp_path, stores, case):
    ctrl = _setup(monkeypatch, tmp_path, stores, case)
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: None)  # outside the preview path
    convert_worker._meta_cache.clear()
    return ctrl


@pytest.mark.parametrize("case", ["packs", "swap"])
def test_old_read_path_shows_scaled_values_per_frame_and_slice(case, monkeypatch, tmp_path, stores):
    ctrl = _old_path_env(monkeypatch, tmp_path, stores, case)
    ctrl.scan.reads.clear()
    for pack in range(len(ctrl.packs)):
        for f in (0, ctrl.frames - 1):
            req = LoadVolumeRequest(
                job_id=f"old-{pack}-{f}", path=str(ctrl.state.dataset.path), scan_id=1, reco_id=1,
                frame_start=f, frame_count=1, slicepack_index=pack, preview=False,
            )
            out = _Queue()
            convert_worker._process_load_volume(req, out)
            res = out.items[0]
            assert res.error is None and not res.preview
            data = np.array(map_shared_array(res.shm_name, res.shape, res.dtype))
            z0, z1 = ctrl.packs[pack]
            assert data.dtype == np.float32
            assert np.allclose(data, ctrl.truth[:, :, z0:z1, f: f + 1]), (pack, f)
    assert ctrl.scan.reads  # the old path, one frame block per request


def test_single_frame_scan_shows_scaled_values(monkeypatch, tmp_path, stores):
    ctrl = _old_path_env(monkeypatch, tmp_path, stores, "packs")
    slope, offs = [0.5, 2.0, 4.0, 0.25] * 1, [1.0, -1.0, 0.0, 3.0]
    stored = RNG.integers(-100, 100, size=(6, 5, 4)).astype("<i2")
    ctrl.scan.stored, ctrl.scan.packs = stored, [(0, 4)]
    spec = dict(shape=(6, 5, 4), frame_axis=None, scale_axis=None, slope=slope, offset_value=offs, zswap=None, packs=[(0, 4)])
    monkeypatch.setattr(convert_worker, "_scale_spec", lambda s, key: spec)
    ctrl.scan.image_info = {1: {"num_cycles": 1, "dataobj": None}}
    req = LoadVolumeRequest(job_id="single", path=str(ctrl.state.dataset.path), scan_id=1, reco_id=1,
                            frame_start=None, frame_count=None, preview=False)
    out = _Queue()
    convert_worker._process_load_volume(req, out)
    res = out.items[0]
    assert res.error is None
    data = np.array(map_shared_array(res.shm_name, res.shape, res.dtype))
    expect = stored.astype(np.float32) * np.asarray(slope, dtype=np.float32)[None, None, :] + np.asarray(offs, dtype=np.float32)[None, None, :]
    assert data.shape == (6, 5, 4) and np.allclose(data, expect)


def test_scan_without_a_scaling_spec_keeps_the_stored_values(monkeypatch, tmp_path, stores):
    ctrl = _old_path_env(monkeypatch, tmp_path, stores, "packs")
    monkeypatch.setattr(convert_worker, "_scale_spec", lambda s, key: None)  # layout unknown: never guess
    req = LoadVolumeRequest(job_id="plain", path=str(ctrl.state.dataset.path), scan_id=1, reco_id=1,
                            frame_start=1, frame_count=1, slicepack_index=0, preview=False)
    out = _Queue()
    convert_worker._process_load_volume(req, out)
    res = out.items[0]
    data = np.array(map_shared_array(res.shm_name, res.shape, res.dtype))
    assert np.array_equal(data, ctrl.scan.stored[:, :, 0:2, 1:2])


# ---- scaling grids ---------------------------------------------------------------------------------------


def test_scale_grids_follow_the_frame_order_of_bruker():
    shape = (4, 3, 2, 3)  # 2 slices x 3 cycles = 6 frames, slice fastest
    slope = [1, 2, 3, 4, 5, 6]
    sg, _ = scan_cache.scale_grids(dict(shape=shape, frame_axis=3, slope=slope, offset_value=0.0))
    assert sg.shape == (1, 1, 2, 3)
    assert sg[0, 0, 1, 2] == 6 and sg[0, 0, 0, 1] == 3 and sg[0, 0, 1, 0] == 2


def test_scale_grids_for_one_value_per_cycle_and_for_a_scalar():
    sg, og = scan_cache.scale_grids(dict(shape=(4, 3, 2, 5), frame_axis=3, slope=[1, 2, 3, 4, 5], offset_value=2.0))
    assert sg.shape == (1, 1, 1, 5) and og.shape == (1, 1, 1, 1)


def test_scale_grids_refuse_a_list_that_fits_no_axis():
    with pytest.raises(ValueError):
        scan_cache.scale_grids(dict(shape=(4, 3, 2, 5), frame_axis=3, slope=[1, 2, 3], offset_value=0.0))


def test_a_truncated_layout_accepts_the_partial_tail_but_nothing_shorter(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(b"\x00" * (4 * 2 * 2 + 5))
    lay = _plain_layout(path, (2, 2, 1, 2), frame_axis=3)
    lay["bytes_per_frame"] = 8
    with pytest.raises(ValueError):
        scan_cache.validate_layout(lay)
    assert scan_cache.validate_layout(dict(lay, truncated=True))["shape"] == (2, 2, 1, 2)
    path.write_bytes(b"\x00" * 8)
    lay = _plain_layout(path, (2, 2, 1, 2), frame_axis=3)
    with pytest.raises(ValueError):
        scan_cache.validate_layout(dict(lay, truncated=True))


def test_archive_member_preview_reads_the_first_frame_through_the_stream(monkeypatch, tmp_path, stores):
    env = _setup(monkeypatch, tmp_path, stores, "truncated")
    size = env.source.stat().st_size
    layout = dict(env.layout, source_path=None, source_member="study.zip/2dseq", source_member_size=size,
                  source_size=size, source_mtime_ns=1)
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: scan_cache.validate_layout(layout))
    monkeypatch.setattr(convert_worker, "_member_opener", lambda scan, rid: (lambda: io.BytesIO(env.source.read_bytes())))
    env._reset_load_state()
    env.scan.reads.clear()
    env._request_viewer_volume()
    assert env._in_preview() and env.scan.reads == []
    assert np.allclose(np.asarray(env._viewer_volume), _shown(env, 0, 0))


# ---- V5 rework: frames not on brkraw's frame axis, archive with z swap, old-path truncated -----------------


def test_plan_layout_covers_a_frame_axis_that_is_not_last_and_names_the_exceptions(tmp_path):
    path = tmp_path / "2dseq"
    shape = (4, 3, 2, 5)
    path.write_bytes(b"\x00" * (int(np.prod(shape)) * 2))
    raw = dict(_plain_layout(path, shape, slope=1.0, offset_value=0.0), frame_axis=None)
    scale = dict(shape=shape)
    lay = convert_worker._plan_layout(raw, list(shape), None, None, scale)
    assert lay is not None and lay["direct"] is True and lay["frame_axis"] == 3 and lay["num_frames"] == 5
    # exceptions kept on the old path (spec item 6): non-4D, truncated with the z axis swapped
    assert convert_worker._plan_layout(raw, [4, 3, 2], None, None, scale) is None
    short = _plain_layout(path, shape, slope=1.0, offset_value=0.0)
    short["source_size"] = short["source_size"] - 30
    assert convert_worker._plan_layout(short, [4, 3, 5, 2], 3, None, scale) is None


def test_archive_member_with_z_swap_previews_through_brkraw_and_full_load_copies_once(monkeypatch, tmp_path, stores):
    env = _setup(monkeypatch, tmp_path, stores, "swap")
    size = env.source.stat().st_size
    layout = dict(env.layout, source_path=None, source_member="study.zip/2dseq", source_member_size=size,
                  source_size=size, source_mtime_ns=1)
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: scan_cache.validate_layout(layout))
    opened = []

    def opener(scan, rid):
        def open_member():
            opened.append(1)
            return io.BytesIO(env.source.read_bytes())
        return open_member

    monkeypatch.setattr(convert_worker, "_member_opener", opener)
    env._reset_load_state()
    env.scan.reads.clear()
    env._request_viewer_volume()
    assert env._in_preview() and env.scan.reads == ["0:1"]  # frame 0 only, read by brkraw, scaled values
    assert np.allclose(np.asarray(env._viewer_volume), _shown(env, 0, 0))
    assert opened == []
    assert env.start_full_load() is True
    assert env._is_full() and opened == [1]  # copied once
    cached = env._full["cached"]
    assert Path(cached.path) != env.source and isinstance(cached.raw, np.memmap)
    assert np.shares_memory(env._full_display_view(), cached.raw)
    reads = list(env.scan.reads)
    for f in range(env.have):
        assert env._serve_full_frame(f)
        assert np.allclose(np.asarray(env._viewer_volume), _shown(env, f, 0)), f
    assert env.scan.reads == reads and opened == [1]  # views of the copy; nothing read again


def test_old_path_truncated_z_swap_shows_scaled_values_of_the_complete_frames(monkeypatch, tmp_path, stores):
    ctrl = _old_path_env(monkeypatch, tmp_path, stores, "swap")
    cut = 2  # complete raw frames (raw axis 3); they are the first slices of the normalized z axis
    ctrl.scan.stored = ctrl.scan.stored[:, :, :cut]
    ctrl.scan.packs = [(0, cut)]
    monkeypatch.setattr(convert_worker, "_truncated_frames", lambda scan, key: ctrl.frames)
    for f in range(ctrl.frames):
        req = LoadVolumeRequest(job_id=f"trunc-{f}", path=str(ctrl.state.dataset.path), scan_id=1, reco_id=1,
                                frame_start=f, frame_count=1, slicepack_index=0, preview=False)
        out = _Queue()
        convert_worker._process_load_volume(req, out)
        res = out.items[0]
        assert res.error is None and res.frames_available == ctrl.frames
        data = np.array(map_shared_array(res.shm_name, res.shape, res.dtype))
        assert data.dtype == np.float32
        assert np.allclose(data, ctrl.truth[:, :, :cut, f: f + 1]), f
