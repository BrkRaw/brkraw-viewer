"""Refresh reloads the dataset in the worker too (headless, no data)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, ReloadDatasetRequest

DISK = {"scans": {1}}  # the "dataset on disk": its scan list grows


class _FakeLoader:
    def __init__(self, path, **kwargs):
        self.scans = set(DISK["scans"])  # read once at open, like the real loader


class _Q:
    def __init__(self, items=()):
        self.items = list(items)

    def get(self):
        return self.items.pop(0)

    def put(self, item):
        self.items.append(item)


def _clear():
    for name in ("_loader_cache", "_meta_cache", "_held_recos", "_held_scans",
                 "_held_hook_keys", "_held_hook_data", "_held_partial"):
        getattr(convert_worker, name).clear()


@pytest.fixture
def fake_worker(monkeypatch):
    DISK["scans"] = {1}
    monkeypatch.setattr(convert_worker.brkapi, "BrukerLoader", _FakeLoader)

    def ensure(loader, scan_id, enable_hook):
        if scan_id not in loader.scans:
            raise KeyError(f"unknown scan {scan_id}")
        raise RuntimeError("scan found")

    monkeypatch.setattr(convert_worker, "_ensure_hook_state", ensure)
    _clear()
    yield
    _clear()


def _load(scan_id):
    out = _Q()
    convert_worker._process_load_volume(
        LoadVolumeRequest(job_id="j", path="/d", scan_id=scan_id, reco_id=1), out
    )
    return out.items[0].error


def test_new_scan_fails_before_and_loads_after_reload_request(fake_worker):
    assert "unknown scan" not in _load(1)
    DISK["scans"] = {1, 2}
    assert "unknown scan 2" in _load(2)  # stale cached loader
    convert_worker.run_worker(_Q([ReloadDatasetRequest(path="/d"), None]), _Q())
    assert "unknown scan" not in _load(2)  # reached the scan: loader was rebuilt


def test_reload_drops_every_cache_entry_of_the_path_only(fake_worker):
    convert_worker._get_loader("/d")
    convert_worker._get_loader("/other")
    convert_worker._meta_cache[("truncated", "/d", 1, 1)] = 5
    convert_worker._meta_cache[("truncated", "/other", 1, 1)] = 6
    for key in (("/d", 1, 1), ("/other", 1, 1)):
        convert_worker._held_recos[key] = 10
        convert_worker._held_scans[key] = SimpleNamespace()
        convert_worker._held_hook_keys[key] = {("", "{}")}
        convert_worker._held_hook_data[key] = (("", "{}"), None)
        convert_worker._held_partial[key] = None
    out = _Q()
    convert_worker.run_worker(_Q([ReloadDatasetRequest(path="/d"), None]), out)
    assert out.items == []  # no output
    assert "/d" not in convert_worker._loader_cache and "/other" in convert_worker._loader_cache
    assert list(convert_worker._meta_cache) == [("truncated", "/other", 1, 1)]
    for name in ("_held_recos", "_held_scans", "_held_hook_keys", "_held_hook_data", "_held_partial"):
        assert list(getattr(convert_worker, name)) == [("/other", 1, 1)], name


def test_on_refresh_submits_reload_before_reselecting(monkeypatch):
    events = []
    ctrl = ViewerController.__new__(ViewerController)
    ctrl._worker = SimpleNamespace(submit=lambda req: events.append(req))
    ctrl._view = None
    ctrl._convert_layout_cache_key = None
    ctrl.state = SimpleNamespace(
        dataset=SimpleNamespace(path="/d", selected_scan_id=2, selected_reco_id=None, is_open=True),
        settings=SimpleNamespace(worker_popup=True),
    )
    ctrl.dataset = SimpleNamespace(
        open_dataset=lambda p: events.append("open") or SimpleNamespace(path=p)
    )
    ctrl._apply_memory_config = lambda cfg: None
    ctrl._sync_view = lambda: None
    ctrl.action_select_scan = lambda sid: events.append(("select", sid))
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda *a, **k: {})
    ctrl.on_refresh()
    assert events[0] == ReloadDatasetRequest(path="/d")
    assert events.index("open") < events.index(("select", 2))
