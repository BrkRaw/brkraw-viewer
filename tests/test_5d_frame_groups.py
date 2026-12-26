"""WI-0622 (A-0018, spec V6): scans with several frame groups (5-D and more) in preview, Full load and the flatten option.

A real synthetic study (tests/synth_5d.py: FG_SLICE, FG_ECHO and FG_CYCLE with one slope/offset per frame) goes through
the real worker functions and the real brkraw loader; the controller and the worker run in one process, as in
test_preview_other_scans.py. The expected values come from an independent loop over the frames with Bruker's
slope/offset list (first frame group fastest) and are checked against brkraw's own convert output, so the order
checks compare with brkraw (``convert(flatten_fg=True)``), not with a second opinion of the viewer.

- preview reads the first volume only; Full load maps the 2dseq in place and serves every (group 1, group 2) volume
- the flattened frame axis equals the order ``brkraw convert -F`` writes; the label names the frame groups
- the toggle is a change of views: no request to the worker, no read of the file
- time course and ROI series over the flattened axis, or over the first group with the other index fixed
- every feature a 5-D scan can reach works with the toggle off and on (the dimension audit of spec V6 item 6)
- the toggle's config default is off; Convert carries the option
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest

from brkraw import api as brkapi
from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import memory_limit, scan_cache, viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import (
    ConvertRequest,
    FullLoadProgress,
    FullLoadRequest,
    LoadVolumeRequest,
    TimecourseRequest,
)
from brkraw_viewer.core import framegroups, niftiinfo
from brkraw_viewer.core.labelstats import label_series_chunked
from brkraw_viewer.core.roi import series_statistics
from brkraw_viewer.utils.orientation import reorient_to_ras
from synth_5d import make_study_5d

GB = 1024 * 1024 * 1024

# FG order of the 2dseq -> (brkraw's z-axis swap, normalized group names, normalized group sizes, flatten order)
ORDERS = {
    ("SLICE", "ECHO", "CYCLE"): (None, ("echo", "cycle"), (3, 4), "F"),
    ("ECHO", "SLICE", "CYCLE"): (3, ("echo", "cycle"), (3, 4), "C"),
    ("ECHO", "CYCLE", "SLICE"): (4, ("cycle", "echo"), (4, 3), "C"),
}


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _View:
    """The parts of the window the 5-D features talk to; everything else is ignored."""

    def __init__(self):
        self.statuses = []
        self.ranges = {}
        self.groups = {}
        self.views = {}
        self.convert_flatten = None

    def set_status(self, text):
        self.statuses.append(text)

    def set_viewer_ranges(self, **kw):
        self.ranges = kw

    def set_viewer_views(self, views, **kw):
        self.views = dict(views)

    def set_viewer_frame_groups(self, state):
        self.groups = dict(state)

    def set_convert_flatten(self, enabled):
        self.convert_flatten = bool(enabled)

    def after(self, ms, func):
        func()

    def __getattr__(self, name):
        return lambda *a, **k: None


def _truth(stored, slope, offset, zswap):
    """Stored values scaled with the slope/offset of their own frame (first group fastest), brkraw's axis order."""
    out = np.empty(stored.shape, dtype=np.float32)
    groups = stored.shape[2:]
    for idx in np.ndindex(*groups):
        f = int(np.ravel_multi_index(idx, groups, order="F"))
        out[(slice(None), slice(None)) + idx] = stored[(slice(None), slice(None)) + idx].astype(np.float32) * np.float32(
            slope[f]
        ) + np.float32(offset[f])
    return np.swapaxes(out, 2, zswap) if zswap else out


class Env(SimpleNamespace):
    pass


def _make(monkeypatch, tmp_path, order, *, flatten=False, config_flatten=None, packs=()):
    root, stored, slope, offset = make_study_5d(tmp_path / "study", order=order, packs=packs)
    zswap, names, sizes, flat_order = ORDERS[order]
    cfg = viewer_config.default_viewer_config()
    if config_flatten is not None:
        cfg["view"]["flatten_frame_groups"] = config_flatten
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(memory_limit, "installed_memory", lambda: (64 * GB, False))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", lambda name: {})
    monkeypatch.setattr(viewer_config, "resolve_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(scan_cache, "is_network_path", lambda p: False)
    monkeypatch.setattr(convert_worker, "_CANCEL", None)
    for store in ("_meta_cache", "_held_recos", "_held_scans", "_held_hook_keys", "_held_hook_data", "_full_scans",
                  "_held_partial", "_loader_cache"):
        getattr(convert_worker, store).clear()
    env = Env(stored=stored, slope=slope, offset=offset, root=root, order=order, zswap=zswap, names=names,
              sizes=sizes, flat_order=flat_order, reads=[], submitted=[], volumes=[])
    env.truth = _truth(stored, slope, offset, zswap)  # (x, y, z, g1, g2), brkraw's axis order

    real_ensure = convert_worker._ensure_hook_state

    def ensure(loader, sid, enable_hook):
        scan = real_ensure(loader, sid, enable_hook=enable_hook)
        if not getattr(scan, "_spied", False):
            orig = scan.get_dataobj

            def spy(*a, **k):
                env.reads.append((a, k))
                return orig(*a, **k)

            scan.get_dataobj = spy
            scan._spied = True
        return scan

    monkeypatch.setattr(convert_worker, "_ensure_hook_state", ensure)
    real_nd = convert_worker._nd_volume
    monkeypatch.setattr(
        convert_worker, "_nd_volume",
        lambda layout, fg, pack, opener=None: env.volumes.append(tuple(fg)) or real_nd(layout, fg, pack, opener),
    )

    ctrl = ViewerController()
    if flatten:
        ctrl.state.viewer.flatten_frame_groups = True
    env.ctrl = ctrl

    def submit(req):
        env.submitted.append(req)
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
            convert_worker._process_timecourse(req, out)
            if req.job_id.startswith("roitc"):
                ctrl._on_roi_result(out.items[0])
            else:
                ctrl._on_timecourse_result(out.items[0])

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None)
    ctrl.state.dataset.path = root
    ctrl.state.dataset.selected_scan_id = 1
    ctrl.state.dataset.selected_reco_id = 1
    ctrl._resolve_cycle_frames = lambda: sizes[-1]
    ctrl._view = _View()
    ctrl._request_viewer_volume()
    return env


@pytest.fixture(params=list(ORDERS), ids=lambda o: "-".join(o).lower())
def env(request, monkeypatch, tmp_path):
    return _make(monkeypatch, tmp_path, request.param)


@pytest.fixture
def env_flat(monkeypatch, tmp_path):
    return _make(monkeypatch, tmp_path, ("SLICE", "ECHO", "CYCLE"), flatten=True)


def _affine(env):
    return np.asarray(env.ctrl._viewer_raw_affine, dtype=float)


def _shown(env, g1, g2):
    """The expected display-grid volume (x, y, z, 1) of group indices (g1, g2)."""
    vol = env.truth[:, :, :, g1, g2][..., np.newaxis]
    return reorient_to_ras(vol, _affine(env))[0]


def _oriented(env, arr):
    return reorient_to_ras(arr, _affine(env))[0]


def _timecourse(env, **kw):
    out = _Queue()
    req = TimecourseRequest(
        job_id=kw.pop("job_id", "tc"), path=str(env.ctrl.state.dataset.path), scan_id=1, reco_id=1, space="scanner", **kw
    )
    convert_worker._process_timecourse(req, out)
    assert out.items[0].error is None, out.items[0].error
    return out.items[0]


# ---- truth: my independent scaling is brkraw's -------------------------------------------------------------------


def test_expected_values_equal_brkraw_convert(env):
    """The loop that makes the expected values gives what brkraw convert (no -F) writes, so the checks are brkraw's."""
    scan = brkapi.BrukerLoader(env.root, disable_hook=True).get_scan(1)
    img = scan.convert(1)
    assert np.allclose(np.asarray(img.dataobj), env.truth, atol=1e-3)


# ---- preview: the first volume, nothing else read ----------------------------------------------------------------


def test_preview_reads_only_the_first_volume(env):
    ctrl = env.ctrl
    assert ctrl._in_preview()
    assert env.volumes == [(0, 0)]  # one volume, every frame-group index 0, read straight from the 2dseq
    assert env.reads == []  # brkraw never read the series
    raw = np.asarray(ctrl._viewer_raw_volume)
    assert raw.shape == env.truth.shape[:3] + (1,)
    assert np.allclose(np.asarray(ctrl._viewer_volume), _shown(env, 0, 0))
    info = ctrl.frame_group_info()
    assert info["shape"] == env.sizes and info["names"] == env.names and info["order"] == env.flat_order
    assert ctrl._viewer_frames == env.sizes[0] and info["extra_dims"] == [env.sizes[1]]
    # another volume needs a Full load: the sliders go back
    ctrl.on_viewer_frame_change(1)
    assert ctrl.state.viewer.frame_index == 0 and env.volumes == [(0, 0)]
    ctrl.on_viewer_extra_dim_change(0, 1)
    assert list(ctrl.state.viewer.extra_indices) == [0]


def test_extra_slider_names_are_brkraw_axis_names(env):
    ctrl = env.ctrl
    assert env.ctrl._view.groups["names"] == env.names[1:]
    assert env.ctrl._view.groups["frame_name"] == env.names[0]
    assert env.ctrl._view.ranges["extra_dims"] == [env.sizes[1]]


# ---- Full load: every volume from the memmap ---------------------------------------------------------------------


def test_full_load_serves_every_volume_voxel_by_voxel(env):
    ctrl = env.ctrl
    assert ctrl.start_full_load() is True
    assert ctrl._is_full() and not ctrl._in_preview()
    cached = ctrl._full["cached"]
    assert isinstance(cached.raw, np.memmap) and cached.raw.shape == env.stored.shape  # the 2dseq in place
    assert cached.fg_shape == env.sizes and cached.fg_order == env.flat_order
    n1, n2 = env.sizes
    for g1 in range(n1):
        for g2 in range(n2):
            ctrl.state.viewer.extra_indices = [g2]
            ctrl.on_viewer_frame_change(g1)
            assert ctrl._viewer_frames == n1
            assert np.allclose(np.asarray(ctrl._viewer_volume), _shown(env, g1, g2)), (g1, g2)
    # the same through the extra-index slider
    ctrl.on_viewer_frame_change(0)
    for g2 in range(n2):
        ctrl.on_viewer_extra_dim_change(0, g2)
        assert np.allclose(np.asarray(ctrl._viewer_volume), _shown(env, 0, g2)), g2
    assert env.reads == []  # not one byte through brkraw's series read
    assert sum(isinstance(r, LoadVolumeRequest) for r in env.submitted) == 1  # only the preview asked the worker


def test_full_load_equals_the_old_whole_series_read_scaled(env):
    """The old path (whole series through brkraw, scaled per block) and the memmap give the same volumes."""
    ctrl = env.ctrl
    ctrl.start_full_load()
    scan = brkapi.BrukerLoader(env.root, disable_hook=True).get_scan(1)
    whole = scan.get_dataobj(1)  # stored values, brkraw's axis order
    assert whole.shape == env.truth.shape
    cached = ctrl._full["cached"]
    for g1 in range(env.sizes[0]):
        for g2 in range(env.sizes[1]):
            expect = whole[:, :, :, g1, g2].astype(np.float32)
            assert np.allclose(cached.volume((g1, g2), scaled=False), expect)
            assert np.allclose(cached.volume((g1, g2)), env.truth[:, :, :, g1, g2], atol=1e-4)


def test_slope_per_group_values_follow_brkraws_trailing_axes_rule(monkeypatch, tmp_path):
    """One slope/offset per (echo, cycle) value, the same for every slice: brkraw's BRK-0036 trailing-axes layout."""
    root, stored, slope, offset = make_study_5d(tmp_path / "study", per_groups=True)
    n_e, n_r = stored.shape[3:]
    expect = np.empty(stored.shape, dtype=np.float32)
    for e in range(n_e):
        for r in range(n_r):
            f = e + n_e * r
            expect[:, :, :, e, r] = stored[:, :, :, e, r].astype(np.float32) * np.float32(slope[f]) + np.float32(offset[f])
    scan = brkapi.BrukerLoader(root, disable_hook=True).get_scan(1)
    assert np.allclose(np.asarray(scan.convert(1).dataobj), expect, atol=1e-3)  # brkraw's own scaling
    layout = scan_cache.validate_layout(
        dict(brkapi.raw_layout(scan, 1), frame_axis=3, num_frames=n_e, bytes_per_frame=stored.nbytes // n_e, scale_axis=4)
    )
    sg, og = scan_cache.scale_grids(layout)
    got = stored.astype(np.float32) * sg + og
    assert np.allclose(got, expect, atol=1e-3)


# ---- flatten: brkraw convert -F order ----------------------------------------------------------------------------


def test_flattened_order_equals_brkraw_convert_flatten(env):
    ctrl = env.ctrl
    ctrl.start_full_load()
    scan = brkapi.BrukerLoader(env.root, disable_hook=True).get_scan(1)
    flat = np.asarray(scan.convert(1, flatten_fg=True).dataobj)  # brkraw's own flatten of the same data
    assert flat.shape[3] == env.sizes[0] * env.sizes[1]
    ctrl.on_viewer_flatten_change(True)
    assert ctrl._flatten_on() and ctrl._viewer_frames == flat.shape[3]
    for f in range(flat.shape[3]):
        ctrl.on_viewer_frame_change(f)
        assert np.allclose(np.asarray(ctrl._viewer_volume)[..., 0], _oriented(env, flat[:, :, :, f]), atol=1e-3), f
    series, _ = ctrl.get_series(timeout=1.0)
    assert series.shape[3] == flat.shape[3]
    assert np.allclose(np.asarray(series), _oriented(env, flat), atol=1e-3)
    assert ctrl.frame_group_info()["order"] == env.flat_order


def test_frame_label_names_the_groups_of_the_frame(env_flat):
    env = env_flat
    ctrl = env.ctrl
    ctrl.start_full_load()
    assert ctrl.frame_group_info()["names"] == ("echo", "cycle")
    ctrl.on_viewer_frame_change(0)
    assert ctrl._fg_frame_label() == "frame 1 = echo 1, cycle 1"
    ctrl.on_viewer_frame_change(7)  # F order, echo fastest: 7 = echo 1 + 3 * cycle 2
    assert ctrl._fg_frame_label() == "frame 8 = echo 2, cycle 3"
    assert env.ctrl._view.groups["label"] == "frame 8 = echo 2, cycle 3"
    assert env.ctrl._view.groups["flatten"] is True and env.ctrl._view.groups["names"] == ()
    assert framegroups.frame_text(16, ("echo", "rep"), (1, 5)) == "frame 17 = echo 2, rep 6"


def test_toggle_is_views_only_and_keeps_the_position(env):
    ctrl = env.ctrl
    ctrl.start_full_load()
    ctrl.state.viewer.extra_indices = [2]
    ctrl.on_viewer_frame_change(1)
    n_requests = len(env.submitted)
    opened = []
    real_map, real_serve = scan_cache._memmap, convert_worker._serve_nd
    scan_cache._memmap = lambda *a, **k: opened.append("map") or real_map(*a, **k)
    convert_worker._serve_nd = lambda *a, **k: opened.append("serve") or real_serve(*a, **k)
    try:
        ctrl.on_viewer_flatten_change(True)
        flat_frame = ctrl.state.viewer.frame_index
        assert flat_frame == framegroups.ravel_groups((1, 2), env.sizes, env.flat_order)
        assert ctrl.state.viewer.extra_indices == [] and ctrl._view.ranges["extra_dims"] == []
        assert np.allclose(np.asarray(ctrl._viewer_volume), _shown(env, 1, 2))  # the same volume
        ctrl.on_viewer_flatten_change(False)
        assert ctrl.state.viewer.frame_index == 1 and ctrl.state.viewer.extra_indices == [2]
        assert np.allclose(np.asarray(ctrl._viewer_volume), _shown(env, 1, 2))
    finally:
        scan_cache._memmap, convert_worker._serve_nd = real_map, real_serve
    assert opened == [] and len(env.submitted) == n_requests and env.reads == []  # no reread, no worker request


def test_toggle_in_preview_changes_the_slider_length_only(env):
    ctrl = env.ctrl
    n = len(env.submitted)
    ctrl.on_viewer_flatten_change(True)
    assert ctrl._viewer_frames == env.sizes[0] * env.sizes[1] and ctrl._view.ranges["frames"] == ctrl._viewer_frames
    assert ctrl._view.ranges["extra_dims"] == []
    ctrl.on_viewer_frame_change(3)  # preview: the first volume only
    assert ctrl.state.viewer.frame_index == 0
    ctrl.on_viewer_flatten_change(False)
    assert ctrl._viewer_frames == env.sizes[0] and ctrl._view.ranges["extra_dims"] == [env.sizes[1]]
    assert len(env.submitted) == n and env.volumes == [(0, 0)]


# ---- time course, ROI series -------------------------------------------------------------------------------------


@pytest.mark.parametrize("flatten", [False, True])
def test_time_course_over_the_flat_axis_or_the_first_group(env, flatten):
    ctrl = env.ctrl
    ctrl.start_full_load()
    shown = _oriented(env, env.truth)  # (x, y, z, g1, g2) on the display grid
    if flatten:
        expect = shown.reshape(shown.shape[:3] + (-1,), order=env.flat_order)[2, 3, 1, :]
        got = _timecourse(env, index=(2, 3, 1), flatten=True)
    else:
        expect = shown[2, 3, 1, :, 1]
        got = _timecourse(env, index=(2, 3, 1), extra_indices=(1,), flatten=False)
    assert got.frames == len(expect) and np.allclose(got.values, expect, atol=1e-3)


@pytest.mark.parametrize("flatten", [False, True])
def test_roi_series_over_the_flat_axis_or_the_first_group(env, flatten):
    ctrl = env.ctrl
    ctrl.start_full_load()
    mask = np.zeros((4, 4), dtype=bool)
    mask[1:3, 0:2] = True
    shown = _oriented(env, env.truth)
    plane = shown[:, :, 1]  # axis 2, index 1: (x, y, g1, g2)
    if flatten:
        vals = plane.reshape(plane.shape[:2] + (-1,), order=env.flat_order)
        got = _timecourse(env, roi_axis=2, roi_index=1, roi_mask=mask, flatten=True, job_id="roi")
    else:
        vals = plane[:, :, :, 2]
        got = _timecourse(env, roi_axis=2, roi_index=1, roi_mask=mask, extra_indices=(2,), flatten=False, job_id="roi")
    expect = vals[mask].astype(np.float64)
    assert got.frames == expect.shape[1] and got.n_mask == int(mask.sum())
    assert np.allclose(got.values, expect.mean(axis=0), atol=1e-3)
    assert np.allclose(got.sd_per_frame, expect.std(axis=0, ddof=1), atol=1e-3)


def test_timecourse_key_follows_the_toggle(env):
    ctrl = env.ctrl
    ctrl.start_full_load()
    a = ctrl._timecourse_key((1, 1, 1))
    ctrl.on_viewer_flatten_change(True)
    b = ctrl._timecourse_key((1, 1, 1))
    assert a != b and a[-1] is False and b[-1] is True


# ---- archive member and slice packs: the same volumes ------------------------------------------------------------


def test_archive_member_and_slice_packs_serve_the_same_volumes(env, tmp_path):
    import io

    scan = convert_worker._ensure_hook_state(convert_worker._get_loader(str(env.root)), 1, enable_hook=False)
    layout = convert_worker._preview_layout(scan, (str(env.root), 1, 1))
    assert layout["fg_shape"] == env.sizes and layout["fg_order"] == env.flat_order
    body = Path(layout["source_path"]).read_bytes()
    member = dict(layout, source_path=None, source_member="study.zip/2dseq", source_member_size=len(body))
    member = scan_cache.validate_layout(member)
    n1, n2 = env.sizes
    for g1 in range(n1):
        for g2 in range(n2):
            local = convert_worker._nd_volume(layout, (g1, g2), 0)
            stream = convert_worker._nd_volume(member, (g1, g2), 0, lambda: io.BytesIO(body))
            assert np.allclose(local, env.truth[:, :, :, g1, g2], atol=1e-4) and np.array_equal(local, stream)
    # a copy made once into the scan cache, mapped, then every volume a view
    cached = scan_cache.open_full(
        member, study=str(env.root), scan_id=1, reco_id=1, opener=lambda: io.BytesIO(body), cache_dir=tmp_path / "scans"
    )
    assert cached.key is not None and cached.fg_shape == env.sizes
    assert np.allclose(cached.volume((n1 - 1, n2 - 1)), env.truth[:, :, :, n1 - 1, n2 - 1], atol=1e-4)
    # two slice packs: each one its own z range, and brkraw cuts the data like that, so the flatten order is "C"
    packs = [(0, 1), (1, 2)]
    two = dict(layout, packs=packs, fg_order=convert_worker._fg_plan(layout["shape"], layout["zswap"], packs, list(env.names))["order"])
    assert two["fg_order"] == "C"
    for pack, (z0, z1) in enumerate(packs):
        assert np.allclose(
            convert_worker._nd_volume(two, (1, 2), pack), env.truth[:, :, z0:z1, 1, 2], atol=1e-4
        )
        assert np.allclose(
            scan_cache.attach(two, two["source_path"]).volume((1, 2), pack=pack), env.truth[:, :, z0:z1, 1, 2], atol=1e-4
        )


# ---- the whole series held (the old path): the same volumes, picked in main ----------------------------------------


@pytest.mark.parametrize("flatten", [False, True])
def test_old_path_whole_series_serves_the_same_volumes(env, flatten, monkeypatch):
    ctrl = env.ctrl
    monkeypatch.setattr(convert_worker, "_preview_layout", lambda s, key: None)  # outside the plain-scan path
    ctrl._clear_viewer_volume()
    ctrl._request_viewer_volume()
    assert np.ndim(ctrl._viewer_raw_volume) == 5 and not ctrl._in_preview()  # the whole series, scaled
    assert ctrl.frame_group_info()["names"] == env.names and ctrl.frame_group_info()["order"] == env.flat_order
    ctrl.on_viewer_flatten_change(flatten)
    n1, n2 = env.sizes
    frames = n1 * n2 if flatten else n1
    assert ctrl._viewer_frames == frames
    zi = ctrl.state.viewer.z_index
    for g1 in range(n1):
        for g2 in range(n2):
            if flatten:
                ctrl.on_viewer_frame_change(framegroups.ravel_groups((g1, g2), env.sizes, env.flat_order))
            else:
                ctrl.on_viewer_extra_dim_change(0, g2)
                ctrl.on_viewer_frame_change(g1)
            expect = _shown(env, g1, g2)[:, :, :, 0]
            assert np.allclose(ctrl._view.views["xy"], expect[:, :, zi].T), (g1, g2)
    # series and label data of the held series: flattened, or the first group at the shown group index
    series, _ = ctrl.get_series(timeout=1.0)
    shown = _oriented(env, env.truth)
    if flatten:
        expect = shown.reshape(shown.shape[:3] + (-1,), order=env.flat_order)
    else:
        expect = shown[:, :, :, :, ctrl.state.viewer.extra_indices[0]]
    assert series.shape == expect.shape and np.allclose(series, expect, atol=1e-3)
    grid = ctrl._display_grid()
    lid = ctrl._add_array_layer(np.ones(grid.shape, dtype=np.int16), grid.affine, name="lab", kind="label", editable=True)
    ctrl._selected_layer_id = lid
    data, lab, msg = ctrl._label_source()
    assert msg is None and data.shape[3] == frames
    assert ctrl._source_volume("base")[0].shape == env.truth.shape[:3]


# ---- the dimension audit: every feature a 5-D scan reaches, toggle off and on ------------------------------------


@pytest.mark.parametrize("flatten", [False, True])
def test_every_feature_works_on_a_5d_scan(env, flatten, tmp_path):
    ctrl = env.ctrl
    ctrl.on_viewer_flatten_change(flatten)
    ctrl.start_full_load()
    frames = ctrl._viewer_frames
    assert frames == (env.sizes[0] * env.sizes[1] if flatten else env.sizes[0])
    # frame slider and extra indices
    for f in range(frames):
        ctrl.on_viewer_frame_change(f)
    if not flatten:
        for g in range(env.sizes[1]):
            ctrl.on_viewer_extra_dim_change(0, g)
    ctrl.on_viewer_frame_change(min(1, frames - 1))
    # voxel time course through the controller
    ctrl._request_timecourse((1, 1, 0))
    series = ctrl._timecourse_series
    assert series is not None and len(series[1]) == frames
    # ROI series through the controller
    rid = ctrl.set_roi("rect", (0, 2, 0, 2))
    roi = ctrl._rois[rid]
    assert roi["series"] is not None and len(roi["series"]["values"]) == frames
    # the series of the Python API, label plot data and tSNR
    full, _ = ctrl.get_series(timeout=1.0)
    assert full.shape[3] == frames and full.ndim == 4
    grid = ctrl._display_grid()
    labels = np.zeros(grid.shape, dtype=np.int16)
    labels[0:2, 0:2, :] = 1
    lid = ctrl._add_array_layer(labels, grid.affine, name="lab", kind="label", editable=True)
    ctrl._selected_layer_id = lid
    data, lab, msg = ctrl._label_source()
    assert msg is None and data.shape[3] == frames
    assert ctrl._source_volume("base")[0].ndim == 3  # the threshold brush reads the shown volume
    per_label = label_series_chunked(data, lab)
    assert len(per_label[1]["mean"]) == frames
    stats = series_statistics(per_label[1]["mean"], per_label[1]["sd"], per_label[1]["n"], int(per_label[1]["n_voxels"][0]))
    assert "tsnr" in stats
    # a NIfTI of the scan with its frame groups kept (brkraw convert without -F): info and load, off and on
    nii = tmp_path / "scan5d.nii.gz"
    nib.save(brkapi.BrukerLoader(env.root, disable_hook=True).get_scan(1).convert(1), str(nii))
    info = niftiinfo.read_info(nii)
    assert len(info.shape) == 5
    data5, _aff = niftiinfo.load_volume(nii, flatten=flatten)
    assert data5.ndim == 4 and data5.shape[3] == (env.sizes[0] * env.sizes[1] if flatten else env.sizes[0])
    ctrl.nifti_show(nii)
    assert ctrl.external_mode and ctrl._viewer_frames == data5.shape[3]
    assert np.asarray(ctrl._viewer_volume).ndim == 4


def test_label_series_keeps_its_clear_error_for_5d_arrays():
    from brkraw_viewer.core.labelstats import label_timecourse

    with pytest.raises(ValueError, match=r"data\.ndim: got 5, expected 3 or 4"):
        label_timecourse(np.ones((2, 2, 2, 2, 2)), np.zeros((2, 2, 2), dtype=int))


def test_label_nifti_of_five_dimensions_gives_a_clear_message(tmp_path):
    from brkraw_viewer.core.labelio import load_label_nifti

    path = tmp_path / "labels5d.nii.gz"
    nib.save(nib.Nifti1Image(np.zeros((3, 3, 3, 2, 2), dtype=np.uint8), np.eye(4)), str(path))
    with pytest.raises(ValueError, match=r"got 5-D, expected 3-D or 4-D"):
        load_label_nifti(path)


def test_scaled_series_error_text_for_other_dimensions():
    with pytest.raises(ValueError, match="expected a 4-D array"):
        scan_cache.ScaledSeries(np.zeros((2, 2, 2)), 1.0, 0.0)


def test_scaled_series_flattens_an_nd_view_without_a_copy():
    raw = np.asfortranarray(np.arange(2 * 2 * 2 * 3 * 4, dtype=np.int16).reshape(2, 2, 2, 3, 4))
    slope = np.arange(1, 13, dtype=np.float32).reshape(1, 1, 1, 3, 4)
    series = scan_cache.ScaledSeries(raw, slope, np.zeros_like(slope), flatten="F")
    assert series.shape == (2, 2, 2, 12) and series.ndim == 4
    expect = raw.astype(np.float32) * slope
    assert np.allclose(np.asarray(series), expect.reshape(2, 2, 2, 12, order="F"))
    assert np.allclose(series[1, 0, 1, 5], expect.reshape(2, 2, 2, 12, order="F")[1, 0, 1, 5])
    c = scan_cache.ScaledSeries(raw, slope, np.zeros_like(slope), flatten="C")
    assert np.allclose(c[:, :, 0, 4:7], expect.reshape(2, 2, 2, 12, order="C")[:, :, 0, 4:7])


# ---- the flatten setting and Convert -----------------------------------------------------------------------------


def test_config_default_is_off_and_the_setting_is_read(monkeypatch, tmp_path):
    assert viewer_config.default_viewer_config()["view"]["flatten_frame_groups"] is False
    cfg = viewer_config.default_viewer_config()
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    assert ViewerController().state.viewer.flatten_frame_groups is False
    cfg["view"]["flatten_frame_groups"] = True
    assert ViewerController().state.viewer.flatten_frame_groups is True
    keys = {f.key for f in __import__("brkraw_viewer.ui.tabs.config.settings_form", fromlist=["x"]).builtin_fields()}
    assert "viewer.view.flatten_frame_groups" in keys


def test_the_setting_decides_the_first_view(monkeypatch, tmp_path):
    env = _make(monkeypatch, tmp_path, ("SLICE", "ECHO", "CYCLE"), config_flatten=True)
    assert env.ctrl._flatten_on() and env.ctrl._viewer_frames == 12
    assert env.ctrl._view.groups["flatten"] is True


def test_convert_option_follows_the_toggle_and_can_be_set(monkeypatch, tmp_path, env_flat):
    ctrl = env_flat.ctrl
    sent = []
    ctrl.start_convert = sent.append
    ctrl._plan_output_paths = lambda **k: [str(tmp_path / "out.nii.gz")]
    args = dict(
        output_dir=str(tmp_path), base_name="", space="scanner", subject_type=None, subject_pose=None,
        flip=(False, False, False), hook_enabled=False, hook_name="", hook_args=None, sidecar_enabled=False,
        sidecar_format="json",
    )
    ctrl.on_convert_submit(**args)
    assert sent[-1].flatten_fg is True  # the default follows the toggle
    ctrl.on_convert_submit(flatten_fg=False, **args)
    assert sent[-1].flatten_fg is False
    ctrl.on_viewer_flatten_change(False)
    ctrl.on_convert_submit(**args)
    assert sent[-1].flatten_fg is False
    ctrl.on_convert_submit(flatten_fg=True, **args)
    assert sent[-1].flatten_fg is True
    assert env_flat.ctrl._view.convert_flatten is False


@pytest.mark.parametrize("flatten", [False, True])
def test_convert_worker_passes_flatten_fg_to_brkraw(env, flatten, tmp_path):
    out = tmp_path / ("flat.nii.gz" if flatten else "kept.nii.gz")
    req = ConvertRequest(
        job_id="c", path=str(env.root), scan_id=1, reco_id=1, space="scanner", subject_type=None, subject_pose=None,
        flip=(False, False, False), hook_args=None, output_paths=[str(out)], flatten_fg=flatten,
    )
    q = _Queue()
    convert_worker._process_convert(req, q)
    assert q.items[0].error is None, q.items[0].error
    shape = nib.load(str(out)).shape
    assert shape == ((4, 4, 2, 12) if flatten else (4, 4, 2) + env.sizes)


# ---- limits kept on the old path ---------------------------------------------------------------------------------


def test_truncated_scan_with_several_groups_stays_on_the_old_path(monkeypatch, tmp_path):
    # Why (spec V6 item 1): the complete volumes of a short 2dseq are the first k of the file order, but k is rarely a
    # whole number of rows of the slowest group, so the surviving volumes are not a rectangular (g1, g2, ...) grid;
    # the group grid, the flatten order (brkraw's rule on the full grid) and the scale lists all need that grid.
    env = _make(monkeypatch, tmp_path, ("SLICE", "ECHO", "CYCLE"))
    scan = convert_worker._ensure_hook_state(convert_worker._get_loader(str(env.root)), 1, enable_hook=False)
    raw = brkapi.raw_layout(scan, 1)
    fg = convert_worker._fg_plan(raw["shape"], None, [(0, 2)], ["spatial", "spatial", "slice", "echo", "cycle"])
    assert fg["shape"] == (3, 4) and fg["names"] == ("echo", "cycle")
    short = dict(raw, source_size=raw["source_size"] - 7)
    assert convert_worker._plan_layout_nd(short, raw["shape"], None, [(0, 2)], fg) is None


def test_several_slice_packs_flatten_like_brkraw_convert_per_pack(monkeypatch, tmp_path):
    """Two slice packs of 2 slices each: per pack, the viewer's flattened frames equal ``convert(flatten_fg=True)``."""
    env = _make(monkeypatch, tmp_path, ("SLICE", "ECHO", "CYCLE"), packs=(2, 2))
    scan = convert_worker._ensure_hook_state(convert_worker._get_loader(str(env.root)), 1, enable_hook=False)
    layout = convert_worker._preview_layout(scan, (str(env.root), 1, 1))
    assert layout is not None and len(layout["packs"]) == 2
    converted = brkapi.BrukerLoader(env.root, disable_hook=True).get_scan(1).convert(1, flatten_fg=True)
    images = list(converted) if isinstance(converted, (tuple, list)) else [converted]
    assert len(images) == 2
    n1, n2 = env.sizes
    for pack, img in enumerate(images):
        flat = np.asarray(img.dataobj)
        assert flat.shape[3] == n1 * n2
        z0, z1 = layout["packs"][pack]
        for f in range(flat.shape[3]):
            idx = framegroups.unravel_frame(f, layout["fg_shape"], layout["fg_order"])
            vol = convert_worker._nd_volume(layout, idx, pack)
            assert np.allclose(vol, flat[:, :, :, f], atol=1e-3), (pack, f, layout["fg_order"])
            assert np.allclose(vol, env.truth[:, :, z0:z1, idx[0], idx[1]], atol=1e-3)
    # the same through the controller: frame slider over the flattened axis of the second pack
    ctrl = env.ctrl
    ctrl.start_full_load()
    ctrl.on_viewer_slicepack_change(1)
    ctrl.on_viewer_flatten_change(True)
    flat = np.asarray(images[1].dataobj)
    assert ctrl._viewer_frames == flat.shape[3]
    for f in range(flat.shape[3]):
        ctrl.on_viewer_frame_change(f)
        assert np.allclose(np.asarray(ctrl._viewer_volume)[..., 0], _oriented(env, flat[:, :, :, f]), atol=1e-3), f


# ---- the widgets (Xvfb, BRKRAW_VIEWER_SMOKE=1) ---------------------------------------------------------------------


def test_flatten_toggle_label_and_axis_names_in_the_window(tk_roots):
    from brkraw_viewer.ui.main import MainWindow

    root = tk_roots()
    ctrl = ViewerController()
    win = MainWindow(root, ctrl)
    right = win.tabs.get_tab("Viewer")._tab_instance.right
    calls = []
    ctrl.on_viewer_flatten_change = lambda enabled: calls.append(bool(enabled))
    win.set_viewer_ranges(
        x=4, y=4, z=2, frames=3, slicepacks=1, indices=(0, 0, 0), frame=0, slicepack=0,
        extra_dims=[4], extra_indices=[0],
    )
    win.set_viewer_frame_groups(
        {"visible": True, "flatten": False, "label": "frame 1 = echo 1, cycle 1", "names": ("cycle",), "frame_name": "echo"}
    )
    root.update()
    assert str(right._flatten_check.winfo_manager()) == "pack" and str(right._fg_label.winfo_manager()) == "pack"
    assert right._fg_label_var.get() == "frame 1 = echo 1, cycle 1"
    assert right._frame_name_label.cget("text") == "Frame (echo)"
    slider_label = right._extra_frame.winfo_children()[0].winfo_children()[0]
    assert slider_label.cget("text") == "Cycle"  # brkraw's axis name, not "Dim 5"
    right._flatten_check.invoke()
    assert calls == [True]
    win.set_viewer_frame_groups({"visible": True, "flatten": True, "label": "frame 8 = echo 2, cycle 3", "names": ()})
    win.set_viewer_ranges(
        x=4, y=4, z=2, frames=12, slicepacks=1, indices=(0, 0, 0), frame=7, slicepack=0, extra_dims=[], extra_indices=[],
    )
    root.update()
    assert bool(right._flatten_var.get()) is True and not right._extra_dim_scales
    assert right._frame_name_label.cget("text") == "Frame"
    win.set_viewer_frame_groups({"visible": False, "flatten": False, "label": "", "names": ()})
    root.update()
    assert str(right._flatten_check.winfo_manager()) == ""  # an ordinary scan shows no toggle
    tk_roots.destroy(root)


def test_convert_tab_has_the_flatten_option_following_the_viewer_toggle(tk_roots):
    from brkraw_viewer.ui.main import MainWindow

    root = tk_roots()
    ctrl = ViewerController()
    win = MainWindow(root, ctrl)
    convert = win.tabs.get_tab("Convert")._tab_instance
    sent = []
    ctrl.on_convert_submit = lambda **kw: sent.append(kw)
    convert._on_convert()
    assert sent[-1]["flatten_fg"] is False
    win.set_convert_flatten(True)  # the Viewer toggle is the default
    convert._on_convert()
    assert sent[-1]["flatten_fg"] is True
    convert._flatten_var.set(False)  # and can be changed here
    convert._on_convert()
    assert sent[-1]["flatten_fg"] is False
    tk_roots.destroy(root)
