"""Layer box range scope (Volume or Scan): controller span and histogram, cache, preview, chunked steps."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_preview_fullload import penv  # noqa: E402,F401  (fixture: preview first, then Full load)
from test_underlay import HI, _show, uenv, env  # noqa: E402,F401  (fixtures)
from brkraw_viewer.app.controller import style_panel  # noqa: E402
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID  # noqa: E402
from brkraw_viewer.core.histogram import ScanHistogram  # noqa: E402


class _Polls(list):
    """Collects what the controller schedules; ``run`` plays the Tk loop."""

    def __call__(self, callback, interval_ms):
        self.append(callback)

    def run(self):
        steps = 0
        while self:
            self.pop(0)()
            steps += 1
        return steps


def _polls(ctl):
    polls = _Polls()
    ctl._view.schedule_poll = polls
    return polls


def _layer_4d(ctl):
    grid = ctl._display_grid()
    data = np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape)
    frames = ctl._layers.base.frames  # linked to the frame slider: as many frames as the scan
    assert frames > 2
    data = np.stack([data + 1000.0 * f for f in range(frames)], axis=-1)
    return ctl._add_array_layer(data, grid.affine, name="4d"), data


def test_scan_histogram_exact_span_in_steps():
    vols = [np.full((4, 4, 4), float(i)) for i in range(5)]
    vols[3][1, 1, 1] = 99.0  # a single voxel no subsample has to hit
    vols[0][0, 0, 0] = np.nan
    job = ScanHistogram(5, vols.__getitem__, max_samples=10)
    assert job.step(max_voxels=1) is False
    while not job.step(max_voxels=1):
        pass
    out = job.result()
    assert (out["lo"], out["hi"]) == (0.0, 99.0) and out["counts"].shape == (64,)


def test_volume_span_follows_the_frame_and_scan_span_does_not(uenv):
    lid, data = _layer_4d(uenv)
    polls = _polls(uenv)
    first = uenv.viewer_style_info(lid)
    assert first["scope"] == "volume" and first["scope_available"]
    uenv.state.viewer.frame_index = 2
    assert uenv.viewer_style_info(lid)["range"] != first["range"]

    uenv.on_viewer_style_change(lid, window=(5.0, 50.0))
    uenv.on_viewer_style_scope(lid, "scan")
    pending = uenv.viewer_style_info(lid)
    assert pending["computing"] and pending["range"] is not None
    assert uenv.viewer_style_histogram(lid) is None
    polls.run()
    info = uenv.viewer_style_info(lid)
    assert info["scope"] == "scan" and not info["computing"]
    assert info["range"] == (float(data.min()), float(data.max()))
    assert info["window"] == (5.0, 50.0)  # the user's window stays
    hist = uenv.viewer_style_histogram(lid)
    uenv.state.viewer.frame_index = 0
    assert uenv.viewer_style_info(lid)["range"] == info["range"]
    assert uenv.viewer_style_histogram(lid) is hist and polls == []  # not computed again
    uenv.on_viewer_style_preset(lid, "Full range")
    assert uenv._layers.get(lid).window == info["range"]


def test_scan_histogram_is_computed_once(uenv, monkeypatch):
    made = []

    class Counting(ScanHistogram):
        def __init__(self, *a, **k):
            made.append(1)
            super().__init__(*a, **k)

    monkeypatch.setattr(style_panel, "ScanHistogram", Counting)
    lid, _ = _layer_4d(uenv)
    polls = _polls(uenv)
    uenv.on_viewer_style_scope(lid, "scan")
    uenv.viewer_style_info(lid)
    uenv.viewer_style_info(lid)
    polls.run()
    for frame in (1, 2, 0):
        uenv.state.viewer.frame_index = frame
        uenv.viewer_style_info(lid)
        uenv.viewer_style_histogram(lid)
    assert made == [1]


def test_bad_scope_and_a_removed_layer(uenv):
    lid, _ = _layer_4d(uenv)
    with pytest.raises(ValueError, match="scope"):
        uenv.on_viewer_style_scope(lid, "all")
    polls = _polls(uenv)
    uenv.on_viewer_style_scope(lid, "scan")
    uenv.viewer_style_info(lid)
    assert uenv._remove_layer(lid)
    polls.run()  # the pending step ends quietly
    assert lid not in uenv.__dict__.get("_scan_hist_cache", {})


def test_first_volume_only_underlay_disables_scan(uenv):
    _show(uenv, data=np.stack([HI, HI + 1], axis=-1))
    info = uenv.viewer_style_info(UNDERLAY_ROW_ID)
    assert not info["scope_available"] and info["scope_note"] == style_panel.SCOPE_FIRST_VOLUME


def test_preview_disables_scan_and_full_load_covers_every_frame(penv):
    polls = _polls(penv)
    base = penv._layers.ids()[0]
    info = penv.viewer_style_info(base)
    assert not info["scope_available"] and info["scope_note"] == style_panel.SCOPE_NEEDS_FULL
    penv.on_viewer_style_scope(base, "scan")
    assert penv.viewer_style_info(base)["scope"] == "volume"
    assert penv._full_job_id is None and not penv._is_full()  # no automatic Full load
    assert penv.start_full_load()
    penv.viewer_style_info(base)
    polls.run()
    info = penv.viewer_style_info(base)
    cached = penv._full["cached"]
    frames = [cached.frame(i) for i in range(cached.num_frames)]
    assert info["scope"] == "scan" and not info["computing"]
    assert info["range"][0] == pytest.approx(min(float(f.min()) for f in frames))
    assert info["range"][1] == pytest.approx(max(float(f.max()) for f in frames))
