"""office#379 F3: study open reads metadata only, scan open the first volume only, no exit cache walk."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom, N frames)
from brkraw_viewer.app.controller import dataset as dataset_module
from brkraw_viewer.app.controller.dataset import DatasetController
from brkraw_viewer.app.services import cache_check
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest


class _Boom(Exception):
    pass


class _FakeScan:
    acqp = {"ACQ_time": "<2026-01-01>"}

    def get_dataobj(self, *a, **k):  # any image read during open is a failure
        raise AssertionError("get_dataobj called")

    def get_fid(self, *a, **k):
        raise AssertionError("get_fid called")


class _FakeLoader:
    def __init__(self, path, disable_hook=True):
        self.subject = {"Study": {"ID": "s"}}
        self.avail = {1: {}, 2: {}, 3: {}}
        self.scans_read = []

    def info(self, scope="scan", as_dict=True):
        return {
            sid: {"Protocol": f"p{sid}", "Method": "<PV:EPI>", "Reco(s)": {1: {"Type": "Magnitude"}}}
            for sid in self.avail
        }

    def get_scan(self, sid):
        self.scans_read.append(sid)
        return _FakeScan()


def test_open_dataset_reads_no_image_data(monkeypatch, tmp_path):
    monkeypatch.setattr(dataset_module.brkapi, "BrukerLoader", _FakeLoader)
    ctrl = DatasetController()
    summary = ctrl.open_dataset(tmp_path)
    assert summary.scan_ids == [1, 2, 3]
    assert [e[0] for e in ctrl.scan_entries()] == [1, 2, 3]
    rows = ctrl.scan_rows()  # the scan tree build: AssertionError if any scan reads image data
    assert [r["id"] for r in rows] == [1, 2, 3]


def test_first_display_requests_first_volume_only_then_the_chosen_frame(env):
    first = [r for r in env.submitted if isinstance(r, LoadVolumeRequest)][0]
    assert (first.frame_start, first.frame_count) == (0, 1)
    env.state.viewer.frame_index = 3
    env._frame_cache.clear()
    env._request_viewer_volume()
    later = [r for r in env.submitted if isinstance(r, LoadVolumeRequest)][-1]
    assert (later.frame_start, later.frame_count) == (3, 1)


def _settings(monkeypatch, interval, budget):
    monkeypatch.setattr(cache_check, "check_settings", lambda: (interval, budget))


def test_close_inside_interval_does_not_walk(monkeypatch, tmp_path):
    _settings(monkeypatch, 24.0, 2.0)
    stamp = tmp_path / "stamp.json"
    cache_check.write_stamp(1000.0, stamp)

    def _fail(*a, **k):
        raise AssertionError("walked")

    monkeypatch.setattr(cache_check, "walk_with_budget", _fail)
    assert cache_check.check_on_exit(tmp_path, wall=lambda: 1000.0 + 3600, stamp=stamp) is None


def test_close_after_interval_walks_once_and_stamps(monkeypatch, tmp_path):
    _settings(monkeypatch, 24.0, 2.0)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "a.bin").write_bytes(b"x" * 10)
    stamp = tmp_path / "stamp.json"
    now = 1000.0 + 25 * 3600
    cache_check.write_stamp(1000.0, stamp)
    assert cache_check.check_on_exit(cache, wall=lambda: now, stamp=stamp) == (10, 1)
    assert cache_check.read_stamp(stamp) == now
    assert cache_check.check_on_exit(cache, wall=lambda: now + 1, stamp=stamp) is None


def test_interval_zero_checks_every_close(monkeypatch, tmp_path):
    _settings(monkeypatch, 0.0, 2.0)
    stamp = tmp_path / "stamp.json"
    cache_check.write_stamp(1000.0, stamp)
    assert cache_check.check_on_exit(tmp_path, wall=lambda: 1001.0, stamp=stamp) is not None


def test_budget_exhausted_gives_no_prompt(monkeypatch, tmp_path):
    _settings(monkeypatch, 24.0, 2.0)
    cache = tmp_path / "cache"
    (cache / "d").mkdir(parents=True)
    (cache / "d" / "a.bin").write_bytes(b"x")
    ticks = iter(range(0, 1000, 5))  # every clock read is 5 s later: the 2 s budget is gone at once
    assert cache_check.check_on_exit(cache, clock=lambda: float(next(ticks)), stamp=tmp_path / "s.json") is None


def test_defaults_when_brkraw_does_not_know_the_keys(monkeypatch):
    monkeypatch.setattr(cache_check.config_core, "load_config", lambda root=None: {"viewer": {}})
    assert cache_check.check_settings() == (24.0, 2.0)
    monkeypatch.setattr(
        cache_check.config_core, "load_config", lambda root=None: {"cache": {"check_interval_hours": 0, "check_budget_s": 0.5}}
    )
    assert cache_check.check_settings() == (0.0, 0.5)


def test_first_scan_failure_does_not_block_open(env, monkeypatch, tmp_path):
    summary = SimpleNamespace(path=tmp_path / "study")
    monkeypatch.setattr(env.dataset, "open_dataset", lambda path: summary)
    monkeypatch.setattr(env.dataset, "scan_entries", lambda: [(1, "E001")])

    def _fail(sid):
        raise _Boom("no reco")

    monkeypatch.setattr(env, "action_select_scan", _fail)
    env.action_open_dataset(tmp_path / "study")
    assert env.state.dataset.is_open is True


# ---- the real brkraw loader on a synthetic study on disk (no fake loader) ----

_IMAGE_FILES = {"2dseq", "fid", "ser", "rawdata.job0"}


def _guard_image_reads(monkeypatch, loader_scan_class):
    """Record every open of a 2dseq/fid file and every get_dataobj/get_fid call."""
    import builtins
    import io
    import os
    from pathlib import Path

    import numpy as np

    seen: list[str] = []
    real_open = io.open
    real_os_open = os.open
    real_fromfile = np.fromfile
    real_memmap = np.memmap

    def _note(path):
        if os.path.basename(str(path)) in _IMAGE_FILES:
            seen.append(str(path))

    def _open(file, *a, **k):
        _note(file)
        return real_open(file, *a, **k)

    def _os_open(path, *a, **k):
        _note(path)
        return real_os_open(path, *a, **k)

    def _fromfile(file, *a, **k):
        _note(getattr(file, "name", file))
        return real_fromfile(file, *a, **k)

    class _Memmap(real_memmap):
        def __new__(cls, filename, *a, **k):
            _note(filename)
            return super().__new__(cls, filename, *a, **k)

    monkeypatch.setattr(builtins, "open", _open)
    monkeypatch.setattr(io, "open", _open)
    monkeypatch.setattr(os, "open", _os_open)
    monkeypatch.setattr(np, "fromfile", _fromfile)
    monkeypatch.setattr(np, "memmap", _Memmap)
    for name in ("get_dataobj", "get_fid"):
        if hasattr(loader_scan_class, name):
            def _boom(self, *a, _n=name, **k):
                seen.append(f"{_n}() called")
                return None
            monkeypatch.setattr(loader_scan_class, name, _boom)
    return seen


def test_open_dataset_with_real_loader_reads_no_2dseq_or_fid(monkeypatch, tmp_path):
    from brkraw import api as brkapi
    from synth_study import make_study

    study = make_study(tmp_path / "study", {1: ("FLASH", 1), 2: ("EPI", 6), 3: ("RARE", 1), 4: ("EPI", 4)})
    scan_cls = type(brkapi.BrukerLoader(study, disable_hook=True).get_scan(2))  # the class only
    seen = _guard_image_reads(monkeypatch, scan_cls)
    ctrl = DatasetController()
    summary = ctrl.open_dataset(study)
    assert sorted(summary.scan_ids) == [1, 2, 3, 4]
    entries = ctrl.scan_entries()
    rows = ctrl.scan_rows()  # the scan tree build
    assert [r["id"] for r in rows] == [1, 2, 3, 4]
    assert len(entries) == 4
    assert seen == []  # a read of any 2dseq/fid, or a get_dataobj call, would be named here
