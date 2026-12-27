"""The store of the kept work (WI-0853): place, key, content, crashes, damage, the saver and the lock."""
from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

import brkraw_viewer
from brkraw_viewer.app.services import work_store as ws

POSIX = os.name != "nt"
NOT_ROOT = POSIX and os.geteuid() != 0
KEY = ws.study_key("1.2.3", None)


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "config"
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(home))
    return home


@pytest.fixture
def store():
    got = ws.WorkStore(KEY)
    yield got
    got.unlock()


def child(code: str, *args: str) -> subprocess.Popen:
    env = dict(os.environ, PYTHONPATH=str(Path(brkraw_viewer.__file__).parents[1]))
    return subprocess.Popen([sys.executable, "-c", code, *args], env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, universal_newlines=True)


def arrays_in(folder: Path) -> list:
    return sorted(p.name for p in folder.glob("array-*.npz"))


def temporary_in(folder: Path) -> list:
    return [p.name for p in folder.iterdir() if p.name.startswith(".tmp-work-")]


def label(value: int = 1) -> np.ndarray:
    out = np.zeros((6, 5, 4), np.uint8)
    out[1:4, 1:3, 1:3] = value
    return out


# W1
def test_place_and_rights(config_home, store):
    assert store.folder == config_home / "viewer" / "work" / KEY
    assert ws.work_dir(KEY) == store.folder
    assert store.load() is None
    assert not config_home.exists()
    store.save({"a": 1}, {"label": label()})
    if POSIX:
        for path in [store.folder.parent, store.folder]:
            assert path.stat().st_mode & 0o777 == 0o700
        for path in store.folder.iterdir():
            assert path.stat().st_mode & 0o777 == 0o600, path.name
    with pytest.raises(ValueError):
        ws.work_dir("../x")


# W2
def test_keys(tmp_path):
    study = tmp_path / "subject_name_study"
    by_uid = ws.study_key("1.2.3", study)
    assert by_uid == ws.study_key(" 1.2.3 ", tmp_path / "moved.zip")
    assert by_uid != ws.study_key("1.2.4", study)
    by_path = ws.study_key(None, study)
    assert by_path == ws.study_key("  ", tmp_path / "other" / ".." / "subject_name_study")
    assert by_path != ws.study_key(None, tmp_path / "other")
    assert ws.study_key(str(study.resolve()), None) != by_path
    assert re.fullmatch("[0-9a-f]{32}", by_uid) and re.fullmatch("[0-9a-f]{32}", by_path)
    with pytest.raises(ValueError):
        ws.study_key(None, None)


# W3
def test_content_and_unchanged_arrays(store):
    arrays = {
        "label": label(),
        "mask": label() > 0,
        "float": np.asfortranarray(np.arange(24, dtype=np.float32).reshape(2, 3, 4)),
        "strided": np.arange(40, dtype=">i4").reshape(5, 8)[:, ::2],
        "scalar": np.float64(2.5),
        "empty": np.zeros((0, 3), np.int16),
    }
    saved = store.save({"rois": [1, 2], "name": "x"}, arrays)
    raw = json.loads((store.folder / "work.json").read_text(encoding="utf-8"))
    assert raw["version"] == 1 and raw["time"] == saved
    assert set(raw["arrays"]["label"]) == {"file", "dtype", "shape", "sha256"}
    got = store.load()
    assert got.document == {"rois": [1, 2], "name": "x"} and got.time == saved and not got.newer
    for name, value in arrays.items():
        out = got.array(name)
        assert out.dtype == value.dtype and out.shape == np.shape(value)
        np.testing.assert_array_equal(out, value)
    assert got.problems == {}
    with np.load(store.folder / raw["arrays"]["label"]["file"], allow_pickle=False) as npz:
        np.testing.assert_array_equal(npz["data"], arrays["label"])

    files = {name: entry["file"] for name, entry in raw["arrays"].items()}
    kept = store.folder / files["label"]
    os.utime(kept, (1000, 1000))
    (store.folder / "notes.npz").write_bytes(b"not ours")
    store.save({}, {"label": label(), "mask": label(2) > 1})
    assert kept.stat().st_mtime == 1000
    assert files["float"] not in arrays_in(store.folder) and len(arrays_in(store.folder)) == 2
    assert (store.folder / "notes.npz").exists()


def test_old_arrays_stay_until_the_new_document(store, monkeypatch):
    store.save({}, {"label": label(1)})
    old = arrays_in(store.folder)
    real = os.replace

    def fail_document(source, target):
        if str(target).endswith("work.json"):
            raise OSError(errno.ENOSPC, "full")
        real(source, target)

    monkeypatch.setattr(ws.os, "replace", fail_document)
    with pytest.raises(OSError):
        store.save({}, {"label": label(2)})
    assert set(old) <= set(arrays_in(store.folder))
    np.testing.assert_array_equal(store.load().array("label"), label(1))
    assert temporary_in(store.folder) == []


def test_states_that_cannot_be_stored(store):
    with pytest.raises(TypeError):
        store.save({}, {"a": np.array(["x"], dtype=object)})
    with pytest.raises(ValueError):
        store.save({"time": 1})
    with pytest.raises(TypeError):
        store.save({"a": object()})
    assert not store.folder.exists()


# W4
KILLED = """
import os, sys
import numpy as np
from brkraw_viewer.app.services import work_store as ws

step, after = int(sys.argv[1]), sys.argv[2] == "after"
real, count = os.replace, [0]

def replace(source, target):
    here = count[0] == step
    count[0] += 1
    if here and not after:
        os._exit(7)
    real(source, target)
    if here:
        os._exit(7)

os.replace = replace
ws.WorkStore(sys.argv[3]).save({"state": "new"}, {"a": np.full((8, 8), 3), "b": np.full((9,), 4)})
"""


@pytest.mark.parametrize("after", ["before", "after"])
def test_killed_at_each_move(after):
    old = {"a": np.full((8, 8), 1), "b": np.full((9,), 2)}
    new = {"a": np.full((8, 8), 3), "b": np.full((9,), 4)}
    seen = []
    for step in range(10):
        key = ws.study_key(f"{after}.{step}", None)
        first = ws.WorkStore(key)
        first.save({"state": "old"}, old)
        first.unlock()
        process = child(KILLED, str(step), after, key)
        process.communicate(timeout=120)
        assert process.returncode in (0, 7)
        second = ws.WorkStore(key)
        got = second.load()
        state = got.document["state"]
        for name, value in (old if state == "old" else new).items():
            np.testing.assert_array_equal(got.array(name), value)
        assert got.problems == {}
        second.save({"state": "later"}, new)
        assert temporary_in(second.folder) == [] and len(arrays_in(second.folder)) == 2
        second.unlock()
        if process.returncode == 0:
            break
        seen.append(state)
    # two arrays and the document: three moves
    assert seen == (["old", "old", "old"] if after == "before" else ["old", "old", "new"])


# W5
def test_unknown_fields_come_back(store):
    store.save({"a": 1})
    path = store.folder / "work.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["later"] = {"x": [1]}
    path.write_text(json.dumps(raw), encoding="utf-8")
    got = store.load()
    assert got.document == {"a": 1, "later": {"x": [1]}}
    store.save(got.document)
    assert store.load().document["later"] == {"x": [1]}


def test_newer_version_is_left_alone(store):
    store.save({}, {"label": label()})
    path = store.folder / "work.json"
    text = json.dumps({"version": 2, "something": "else"})
    path.write_text(text, encoding="utf-8")
    files = arrays_in(store.folder)
    got = store.load()
    assert got.newer and got.version == 2 and got.document == {} and got.names == ()
    with pytest.raises(ws.WorkRefused):
        store.save({"a": 1})
    assert path.read_text(encoding="utf-8") == text and arrays_in(store.folder) == files


@pytest.mark.parametrize("content", [b"", b"{", b"\xff\xfe", b"[1]", b'{"version": "1"}', b'{"version": 1}',
                                     b"[" * 100000],
                         ids=["empty", "cut", "not-utf8", "list", "text-version", "no-time", "too-deep"])
@pytest.mark.parametrize("first", ["load", "save"])
def test_damaged_document_is_kept(store, content, first, caplog):
    store.save({}, {"label": label()})
    files = arrays_in(store.folder)
    (store.folder / "work.json").write_bytes(content)
    if first == "load":
        assert store.load() is None
    else:
        store.save({})
    kept = list(store.folder.glob("work.json.unreadable-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == content
    assert "damaged" in caplog.text
    store.save({})
    assert arrays_in(store.folder) == files  # they stay with the damaged document
    assert kept[0].exists()


@pytest.mark.parametrize("damage", ["missing", "garbage", "truncated", "other", "entry"])
def test_damaged_array(store, damage):
    store.save({"a": 1}, {"bad": label(1), "good": label(2)})
    path = store.folder / "work.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    target = store.folder / raw["arrays"]["bad"]["file"]
    if damage == "missing":
        target.unlink()
    elif damage == "garbage":
        target.write_bytes(b"nonsense")
    elif damage == "truncated":
        target.write_bytes(target.read_bytes()[:40])
    elif damage == "other":
        target.write_bytes((store.folder / raw["arrays"]["good"]["file"]).read_bytes())
    else:
        raw["arrays"]["bad"] = {"file": "../outside"}
        path.write_text(json.dumps(raw), encoding="utf-8")
    other = ws.WorkStore(KEY)  # knows nothing of what was written
    got = other.load()
    assert got.document == {"a": 1}
    assert got.array("bad") is None and list(got.problems) == ["bad"] and got.problems["bad"]
    np.testing.assert_array_equal(got.array("good"), label(2))
    store.unlock()
    other.save({"a": 1}, {"bad": label(1), "good": label(2)})  # written whole again
    again = other.load()
    np.testing.assert_array_equal(again.array("bad"), label(1))
    assert again.problems == {}
    other.unlock()


# W6
def test_saver_replaces_waiting_states_and_keeps_the_interval(store, monkeypatch):
    starts = []
    real = store._save

    def counted(text, arrays):
        starts.append(json.loads(text)["n"])
        return real(text, arrays)

    monkeypatch.setattr(store, "_save", counted)
    saver = ws.Saver(store, interval=3600)
    saver.submit({"n": 0}, {"label": label()})
    deadline = time.monotonic() + 60
    while saver.state().time is None and time.monotonic() < deadline:
        time.sleep(0.01)
    for n in (1, 2, 3):
        saver.submit({"n": n})
    time.sleep(0.2)
    assert starts == [0]
    assert saver.flush(60) is True
    assert starts == [0, 3] and store.load().document == {"n": 3}
    document = {"n": 4}
    saver.submit(document)
    document["n"] = 99  # read at submit
    assert saver.close(60) is True
    assert store.load().document == {"n": 4}
    assert not saver._thread.is_alive()
    with pytest.raises(RuntimeError):
        saver.submit({"n": 5})


def test_saver_does_not_copy_and_flush_times_out(store, monkeypatch):
    release = threading.Event()
    given = []

    def slow(text, arrays):
        given.append(arrays["label"])
        release.wait(60)
        return time.time()

    monkeypatch.setattr(store, "_save", slow)
    saver = ws.Saver(store)
    array = label()
    saver.submit({}, {"label": array})
    assert saver.flush(0.05) is False
    release.set()
    assert saver.close(60) is True
    assert given[0] is array


# W7
def test_full_disk_is_reported_once_and_tried_again(store, monkeypatch):
    changes = []
    saver = ws.Saver(store, interval=0, on_change=changes.append)
    saver.submit({"n": 0})
    assert saver.flush(60) and saver.state().ok and changes == []
    saved = saver.state().time

    def full(fd):
        raise OSError(errno.ENOSPC, "No space\nleft on device")

    with monkeypatch.context() as patch:
        patch.setattr(ws.os, "fsync", full)
        for n in (1, 2):
            saver.submit({"n": n}, {"label": label(n)})
            assert saver.flush(60) is False
    state = saver.state()
    assert not state.ok and "No space left" in state.error and "\n" not in state.error and state.time == saved
    assert [c.ok for c in changes] == [False]
    assert store.load().document == {"n": 0} and temporary_in(store.folder) == []
    saver.submit({"n": 3})
    assert saver.flush(60) and saver.state().ok and [c.ok for c in changes] == [False, True]
    assert saver.close(60)


@pytest.mark.skipif(not NOT_ROOT, reason="needs folder rights that bind the user")
@pytest.mark.parametrize("locked_first", [False, True])
def test_folder_without_permission(store, locked_first):
    store.save({"n": 0})
    if not locked_first:
        store.unlock()
    os.chmod(store.folder, 0o500 if locked_first else 0o000)
    try:
        saver = ws.Saver(store, interval=0, on_change=lambda state: 1 / 0)  # a failing callback is logged
        saver.submit({"n": 1})
        assert saver.flush(60) is False and "Permission" in saver.state().error
        if not locked_first:
            assert store.load().error
    finally:
        os.chmod(store.folder, 0o700)
    saver.submit({"n": 2})
    assert saver.flush(60) and saver.close(60)


# W8
HOLDER = """
import sys
from brkraw_viewer.app.services import work_store as ws

store = ws.WorkStore(sys.argv[1])
print(store.lock(), flush=True)
store.save({"holder": True})
print("saved", flush=True)
sys.stdin.readline()
"""


def test_lock_between_processes():
    holder = child(HOLDER, KEY)
    try:
        assert holder.stdout.readline().strip() == ws.LOCKED
        assert holder.stdout.readline().strip() == "saved"
        second = ws.WorkStore(KEY)
        assert second.lock() == ws.IN_USE
        assert second.load().document == {"holder": True}
        with pytest.raises(ws.WorkRefused):
            second.save({"holder": False})
        saver = ws.Saver(second, interval=0)
        saver.submit({"holder": False})
        assert saver.flush(60) is False and "in use" in saver.state().error
        saver.close(60)
        third = child(HOLDER, KEY)
        out, _ = third.communicate(timeout=120)
        assert out.splitlines()[0] == ws.IN_USE and third.returncode != 0
    finally:
        holder.kill()
        holder.communicate(timeout=60)
    with pytest.raises(ws.WorkRefused):
        second.save({"holder": False})  # refused until it asks for the lock again
    assert second.lock() == ws.LOCKED
    second.save({"holder": False})
    assert second.load().document == {"holder": False}
    second.unlock()


def test_lock_within_a_process(store):
    assert store.lock() == ws.LOCKED and store.lock() == ws.LOCKED
    second = ws.WorkStore(KEY)
    assert second.lock() == ws.IN_USE
    with pytest.raises(ws.WorkRefused):
        second.save({})
    store.unlock()
    assert second.lock() == ws.LOCKED
    second.unlock()


def test_disk_that_cannot_lock(store, monkeypatch):
    def unsupported(fd):
        raise OSError(errno.ENOLCK, "no locks")

    monkeypatch.setattr(ws, "_lock_fd", unsupported)
    assert store.lock() == ws.UNSUPPORTED
    store.save({}, {"label": label(1)})
    other = store.folder / ".tmp-work-of-another"
    other.write_bytes(b"")
    store.save({"n": 1}, {"label": label(2)})
    assert store.load().document == {"n": 1}
    assert other.exists() and len(arrays_in(store.folder)) == 1


# W6 and W9
def _save_and_load_big(store):
    """Save a 256 cube in the background and load it; returns the time of each step in seconds."""
    big = np.zeros((256, 256, 256), np.int16)
    for region in range(1, 6):
        start = 30 * region
        big[start:start + 40, start:start + 40, 40:200] = region
    saver = ws.Saver(store)
    started = time.perf_counter()
    saver.submit({"n": 1}, {"label": big})
    submitted = time.perf_counter()
    submit = submitted - started
    longest, last = 0.0, submitted
    while saver.state().time is None and saver.state().ok and last - started < 60:
        time.sleep(0.001)
        now = time.perf_counter()
        longest, last = max(longest, now - last), now
    assert saver.state().ok and saver.close(60)
    saved = last - started
    started = time.perf_counter()
    out = store.load().array("label")
    load = time.perf_counter() - started
    np.testing.assert_array_equal(out, big)
    return {"submit": submit, "longest gap": longest, "saved": saved, "load": load}


def test_a_large_array_saved_in_the_background_loads_equal(store):
    _save_and_load_big(store)


# the wall-clock limits
@pytest.mark.speed
def test_speed_of_saving(store):
    took = _save_and_load_big(store)
    assert took["submit"] < 0.005, took
    assert took["longest gap"] < 0.05, took
    assert took["saved"] < 6.0, took
    assert took["load"] < 4.0, took
