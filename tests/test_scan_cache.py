from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest

from brkraw_viewer.app.services import scan_cache as sc
from brkraw_viewer.app.services.viewer_config import default_viewer_config

SHAPE = (4, 3, 2, 5)


def _make(tmp_path, dtype="<i2", shape=SHAPE, name="2dseq", slope=1.0, off=0.0, offset=0):
    dt = np.dtype(dtype)
    rng = np.random.default_rng(0)
    if dt.kind == "f":
        data = rng.normal(size=shape).astype(dt)
    else:
        info = np.iinfo(dt)
        data = rng.integers(max(info.min, -1000), min(info.max, 1000), size=shape).astype(dt)
    path = tmp_path / name
    with open(path, "wb") as fh:
        fh.write(b"\0" * offset)
        fh.write(np.asfortranarray(data).tobytes(order="F"))
    st = path.stat()
    n = int(np.prod(shape))
    layout = dict(
        dtype=dt.str, shape=shape, order="F", offset=offset, frame_axis=len(shape) - 1,
        num_frames=shape[-1], bytes_per_frame=n // shape[-1] * dt.itemsize,
        slope=slope, offset_value=off, source_path=str(path), source_member=None,
        source_size=st.st_size, source_mtime_ns=st.st_mtime_ns, source_crc=None,
    )
    return data, layout, path


def _kw(tmp_path, **extra):
    return dict(study=tmp_path, scan_id=1, reco_id=1, cache_dir=tmp_path / "cache",
                max_gb=0, **extra)


def _opener(path, offset=0):
    return lambda: io.BytesIO(Path(path).read_bytes())


def test_in_place_memmap_matches_fromfile(tmp_path):
    data, layout, path = _make(tmp_path)
    scan = sc.open_full(layout, network=False, **_kw(tmp_path))
    assert isinstance(scan.raw, np.memmap)
    ref = np.fromfile(path, dtype="<i2").reshape(SHAPE, order="F")
    assert np.array_equal(scan.raw, ref)
    assert not (tmp_path / "cache").exists() or not list((tmp_path / "cache").glob("*.dat"))


def test_layout_size_mismatch_raises(tmp_path):
    _, layout, _ = _make(tmp_path)
    layout["shape"] = (4, 3, 2, 50)
    layout["num_frames"] = 50
    with pytest.raises(ValueError, match="source holds"):
        sc.open_full(layout, **_kw(tmp_path))


def test_archive_copy_via_opener_and_reuse(tmp_path):
    data, layout, path = _make(tmp_path, offset=16)
    layout = dict(layout, source_path=None, source_member="a.zip/2dseq")
    calls = []

    def opener():
        calls.append(1)
        return io.BytesIO(path.read_bytes())

    scan = sc.open_full(layout, opener=opener, **_kw(tmp_path))
    assert np.array_equal(scan.raw, data)
    assert (tmp_path / "cache" / f"{scan.key}.dat").exists()
    meta = json.loads((tmp_path / "cache" / f"{scan.key}.json").read_text())
    first = meta["last_used"]
    time.sleep(0.02)
    again = sc.open_full(layout, opener=opener, **_kw(tmp_path))
    assert len(calls) == 1
    assert np.array_equal(again.raw, data)
    meta = json.loads((tmp_path / "cache" / f"{scan.key}.json").read_text())
    assert meta["last_used"] > first


def test_invalidation_on_source_change(tmp_path):
    data, layout, path = _make(tmp_path)
    layout = dict(layout, source_path=None, source_member="m")
    a = sc.open_full(layout, opener=_opener(path), **_kw(tmp_path))
    ka = a.key
    del a
    import gc
    gc.collect()
    layout2 = dict(layout, source_mtime_ns=layout["source_mtime_ns"] + 1)
    b = sc.open_full(layout2, opener=_opener(path), **_kw(tmp_path))
    assert b.key != ka
    names = {p.name for p in (tmp_path / "cache").iterdir()}
    assert f"{ka}.dat" not in names and f"{b.key}.dat" in names
    assert sc.cache_key(study=tmp_path, scan_id=1, reco_id=1, source_member="m",
                        source_size=1, source_mtime_ns=1, dtype="<i2", shape=SHAPE) != \
        sc.cache_key(study=tmp_path, scan_id=1, reco_id=1, source_member="m",
                     source_size=2, source_mtime_ns=1, dtype="<i2", shape=SHAPE)


def test_cancel_leaves_nothing(tmp_path, monkeypatch):
    data, layout, path = _make(tmp_path)
    layout = dict(layout, source_path=None, source_member="m")
    monkeypatch.setattr(sc, "BLOCK_TARGET_BYTES", layout["bytes_per_frame"])
    seen = []

    def progress(done, total):
        seen.append(done)

    def cancel():
        return len(seen) >= 2

    with pytest.raises(sc.LoadCancelled):
        sc.open_full(layout, opener=_opener(path), progress=progress, cancel=cancel,
                     **_kw(tmp_path))
    left = list((tmp_path / "cache").iterdir())
    assert not [p for p in left if p.name.endswith((".partial", ".dat"))]


def test_progress_monotonic_ends_at_total(tmp_path, monkeypatch):
    data, layout, path = _make(tmp_path)
    layout = dict(layout, source_path=None, source_member="m")
    monkeypatch.setattr(sc, "BLOCK_TARGET_BYTES", layout["bytes_per_frame"])
    seen = []
    sc.open_full(layout, opener=_opener(path), progress=lambda d, t: seen.append((d, t)),
                 **_kw(tmp_path))
    done = [d for d, _ in seen]
    assert len(done) == SHAPE[-1]
    assert done == sorted(done) and len(set(done)) == len(done)
    assert done[-1] == seen[-1][1] == data.nbytes


def test_lru_removal_and_open_entry_kept(tmp_path):
    base = tmp_path / "cache"
    scans = []
    for i in range(3):
        data, layout, path = _make(tmp_path, name=f"f{i}", shape=(64, 64, 8, 4))
        layout = dict(layout, source_path=None, source_member=f"m{i}")
        scans.append(sc.open_full(layout, opener=_opener(path), study=tmp_path, scan_id=i,
                                  reco_id=1, cache_dir=base, max_gb=0))
        time.sleep(0.02)
    size = scans[0].raw.nbytes
    keys = [s.key for s in scans]
    held = scans[0]  # oldest, still open in this process
    del scans[1:]
    import gc
    gc.collect()
    data, layout, path = _make(tmp_path, name="f9", shape=(64, 64, 8, 4))
    layout = dict(layout, source_path=None, source_member="m9")
    limit_gb = (size * 2.5) / 1024 ** 3
    new = sc.open_full(layout, opener=_opener(path), study=tmp_path, scan_id=9, reco_id=1,
                       cache_dir=base, max_gb=limit_gb)
    names = {p.name for p in base.iterdir()}
    assert f"{held.key}.dat" in names
    assert f"{keys[1]}.dat" not in names
    assert f"{new.key}.dat" in names


def test_stale_partials_removed_at_start(tmp_path):
    base = tmp_path / "c2"
    base.mkdir()
    old = base / "x.dat.partial"
    new = base / "y.dat.partial"
    old.write_bytes(b"1")
    new.write_bytes(b"1")
    past = time.time() - 7200
    os.utime(old, (past, past))
    sc.remove_stale_partials(base)
    assert not old.exists() and new.exists()


def test_frame_and_voxel_series_per_frame_slope(tmp_path):
    data, layout, _ = _make(tmp_path)
    slope = [0.5, 1.0, 2.0, 3.0, 4.0]
    off = [0.0, 1.0, 0.0, -1.0, 2.0]
    layout = dict(layout, slope=slope, offset_value=off)
    scan = sc.open_full(layout, network=False, **_kw(tmp_path))
    for i in range(5):
        exp = data[..., i].astype(np.float32) * np.float32(slope[i]) + np.float32(off[i])
        got = scan.frame(i)
        assert got.dtype == np.float32
        assert np.allclose(got, exp)
    vs = scan.voxel_series((1, 2, 1))
    exp = data[1, 2, 1, :].astype(np.float32) * np.float32(slope) + np.float32(off)
    assert vs.dtype == np.float32 and np.allclose(vs, exp)


def test_no_whole_array_astype(tmp_path):
    data, layout, _ = _make(tmp_path)
    scan = sc.open_full(layout, network=False, **_kw(tmp_path))

    class Sentinel(np.ndarray):
        def astype(self, *a, **k):
            if self.size == data.size:
                raise AssertionError("whole-array astype")
            return super().astype(*a, **k)

    scan.raw = scan.raw.view(Sentinel)
    scan.frame(2)
    scan.voxel_series((0, 0, 0))
    scan.view({"transpose": (1, 0, 2, 3)})


def test_views_share_memory(tmp_path):
    _, layout, _ = _make(tmp_path)
    scan = sc.open_full(layout, network=False, **_kw(tmp_path))
    v = scan.view({"transpose": (1, 0, 2, 3), "flip": [0]})
    assert np.shares_memory(v, scan.raw) and v.shape == (3, 4, 2, 5)


@pytest.mark.parametrize("dtype", ["<i1", "<u1", "<i2", ">i2", "<u2", ">u2", "<i4", ">i4",
                                   "<f4", ">f4"])
def test_each_dtype(tmp_path, dtype):
    data, layout, path = _make(tmp_path, dtype=dtype)
    a = sc.open_full(layout, network=False, **_kw(tmp_path))
    assert np.array_equal(a.raw, data)
    layout = dict(layout, source_path=None, source_member="m")
    b = sc.open_full(layout, opener=_opener(path), **_kw(tmp_path))
    assert np.array_equal(b.raw, data) and b.raw.dtype == np.dtype(dtype)


def test_complex_not_implemented(tmp_path):
    _, layout, _ = _make(tmp_path)
    layout = dict(layout, dtype="<c8")
    with pytest.raises(NotImplementedError):
        sc.open_full(layout, **_kw(tmp_path))


def test_float32_hook_result_round_trip(tmp_path):
    arr = np.random.default_rng(1).normal(size=(5, 4, 3, 2)).astype(np.float32)
    seen = []
    ki = dict(study=str(tmp_path), scan_id=3, reco_id=1, hook_name="h", hook_version="1",
              hook_options={"b": 1, "a": 2}, frame_axis=3)
    res = sc.store_result(arr, key_inputs=ki, progress=lambda d, t: seen.append(d),
                          cache_dir=tmp_path / "cache", max_gb=0)
    assert res.raw.dtype == np.float32 and np.array_equal(res.raw, arr)
    assert seen[-1] == arr.nbytes
    assert (tmp_path / "cache" / f"{res.key}.npy").exists()
    assert not list((tmp_path / "cache").glob("*.partial"))
    assert np.allclose(res.frame(1), arr[..., 1])
    ki2 = dict(ki, hook_options={"a": 3})
    res2 = sc.store_result(arr, key_inputs=ki2, cache_dir=tmp_path / "cache", max_gb=0)
    assert res2.key != res.key


def test_max_gb_is_in_default_config_and_is_the_default_constant():
    assert default_viewer_config()["cache"]["max_gb"] == 20
    assert sc.DEFAULT_MAX_GB == 20


def test_size_check_is_exact_for_longer_and_shorter_source(tmp_path):
    _, layout, _ = _make(tmp_path)
    sc.validate_layout(layout)
    with pytest.raises(ValueError, match="holds"):
        sc.validate_layout(dict(layout, source_size=layout["source_size"] + 8))
    with pytest.raises(ValueError, match="holds"):
        sc.validate_layout(dict(layout, source_size=layout["source_size"] - 2))


def test_member_size_is_the_data_size(tmp_path):
    _, layout, _ = _make(tmp_path)
    member = dict(layout, source_path=None, source_member="a/2dseq",
                  source_size=10 ** 6, source_member_size=layout["source_size"])
    sc.validate_layout(member)
    with pytest.raises(ValueError, match="holds"):
        sc.validate_layout(dict(member, source_member_size=layout["source_size"] + 1))
