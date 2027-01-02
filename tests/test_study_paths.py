"""Checking and repairing study paths without a display."""
from __future__ import annotations

import builtins
import io
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from brkraw_viewer.app.services import registry, study_paths
from brkraw_viewer.app.services.registries import Registries
from brkraw_viewer.app.services.study_paths import look, proposal, repoint
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV


def test_look_checks_the_parent_and_never_opens_studies(tmp_path, monkeypatch):
    folder, archive = tmp_path / "study", tmp_path / "study.zip"
    folder.mkdir()
    archive.touch()
    missing, offline, denied = tmp_path / "gone", tmp_path / "away" / "study", tmp_path / "denied"
    opened = []
    real_stat = os.stat

    def ask(path, *args, **kwargs):
        if str(path) == str(denied):
            raise PermissionError
        if str(path) == str(offline.parent):
            raise OSError("disk error")
        return real_stat(path, *args, **kwargs)

    def record(real):
        def opening(path, *args, **kwargs):
            if str(path).startswith(str(tmp_path)):
                opened.append(path)
            return real(path, *args, **kwargs)
        return opening

    monkeypatch.setattr(os, "stat", ask)
    monkeypatch.setattr(builtins, "open", record(builtins.open))
    monkeypatch.setattr(io, "open", record(io.open))
    paths = [folder, archive, missing, offline, denied]
    assert dict(look(paths, threading.Event())) == {
        str(folder): "here", str(archive): "here", str(missing): "gone",
        str(offline): "no answer", str(denied): "no answer"}
    assert not opened


@pytest.mark.parametrize("relative", ["study", "batch/study"], ids=["parent", "grandparent"])
def test_look_reports_gone_after_a_folder_moves(tmp_path, relative):
    folder = tmp_path / "original"
    study = folder / relative
    study.mkdir(parents=True)
    folder.rename(tmp_path / "moved")
    assert list(look([study], threading.Event())) == [(str(study), "gone")]


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="requires Unix permissions without root")
def test_look_cannot_answer_for_an_inaccessible_folder(tmp_path):
    folder = tmp_path / "private"
    study = folder / "study"
    study.mkdir(parents=True)
    folder.chmod(0)
    try:
        assert list(look([study], threading.Event())) == [(str(study), "no answer")]
    finally:
        folder.chmod(0o700)


def test_mounts_are_matched_by_whole_components():
    mounts = {"/", "/lab", "/lab/share"}
    assert study_paths._disk("/lab/share/group/a", mounts) == "/lab/share"
    assert study_paths._disk("/lab/shared/b", mounts) == "/lab"
    assert study_paths._disk("Z:/a/b", mounts) == study_paths._disk(r"z:\c\d", mounts)


def test_a_silent_disk_gets_one_thread_even_on_recheck(tmp_path, monkeypatch):
    slow = [r"Q:\lab\one", r"q:\other\two"]
    here = str(tmp_path / "here")
    Path(here).mkdir()
    _check_silent_disk(monkeypatch, slow, here, study_paths._probe)


@pytest.mark.parametrize("encoded, decoded", [
    (r"\040", " "), (r"\011", "\t"), (r"\012", "\n"), (r"\134040", r"\040"),
], ids=["space", "tab", "newline", "literal-backslash"])
def test_linux_silent_mount_does_not_delay_local_studies(monkeypatch, encoded, decoded):
    def mount_table(path, **kwargs):
        assert path == "/proc/self/mounts"
        return io.StringIO("/dev/root / ext4 rw 0 0\n"
                           f"server:/data /lab/my{encoded}share nfs rw 0 0\n")

    monkeypatch.setattr(study_paths.sys, "platform", "linux")
    monkeypatch.setattr(study_paths, "open", mount_table, raising=False)
    share = f"/lab/my{decoded}share"
    slow = [share + "/one", share + "/batch/two"]
    _check_silent_disk(monkeypatch, slow, "/lab/local", lambda path: "here")


@pytest.mark.parametrize("share", ["/Users/lab/my share", "/Users/lab/my share on campus (east)"])
def test_macos_silent_mount_does_not_delay_local_studies(monkeypatch, share):
    calls = []

    def mount(command, *, timeout, **kwargs):
        calls.append((command, timeout))
        return ("/dev/disk1 on / (apfs, local)\n"
                "/dev/disk2 on /Users/lab (apfs, local)\n"
                f"server:/data on {share} (nfs, nodev, nosuid)\n")

    monkeypatch.setattr(study_paths.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "check_output", mount)
    slow = [share + "/one", share + "/batch/two"]
    _check_silent_disk(monkeypatch, slow, "/Users/lab/local", lambda path: "here")
    assert calls == [(["/sbin/mount"], 2)] * 2


@pytest.mark.parametrize("error", [OSError(), subprocess.CalledProcessError(1, "/sbin/mount"),
                                   subprocess.TimeoutExpired("/sbin/mount", 2)])
def test_macos_mount_failure_keeps_directory_fallback(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(study_paths.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "check_output", fail)
    mounts = study_paths._mount_points()
    for base in ("/Volumes", "/mnt", "/media"):
        assert study_paths._disk(base + "/share/study", mounts) == base + "/share"


def _check_silent_disk(monkeypatch, slow, here, probe):
    release = threading.Event()
    asked = []

    def stalled(path):
        if path in slow:
            asked.append(threading.current_thread())
            release.wait(5)
            return "here"
        return probe(path)

    monkeypatch.setattr(study_paths, "_probe", stalled)
    monkeypatch.setattr(registry, "LOOK_LIMIT", 0.2)
    start = time.monotonic()
    try:
        for _ in range(2):
            answers = look([*slow, here], threading.Event())
            assert next(answers) == (here, "here")
            assert dict(answers) == dict.fromkeys(slow, "no answer")
        assert time.monotonic() - start < 2
        assert len(asked) == 1 and asked[0].daemon
    finally:
        release.set()
        for thread in asked:
            thread.join(2)


def test_stop_does_not_wait_for_a_silent_disk(monkeypatch):
    stop, release = threading.Event(), threading.Event()

    def stalled(path):
        stop.set()
        release.wait(5)
        return "here"

    monkeypatch.setattr(study_paths, "_probe", stalled)
    start = time.monotonic()
    try:
        assert list(look(["X:/a"], stop.is_set)) == []
        assert time.monotonic() - start < 1
    finally:
        release.set()


def test_thousand_paths_on_an_answering_disk(tmp_path):
    paths = [str(tmp_path / str(n)) for n in range(1000)]
    for path in paths:
        Path(path).touch()
    start = time.monotonic()
    answers = list(look(paths, threading.Event()))
    assert time.monotonic() - start < 1
    assert answers == [(path, "here") for path in paths]


def test_proposal_finds_all_other_studies_after_their_folder_is_renamed(tmp_path):
    old, new = tmp_path / "original", tmp_path / "renamed"
    studies = [old / name for name in ("one", "two", "three")]
    for study in studies:
        study.mkdir(parents=True)
    old.rename(new)

    gone = [path for path, state in look(studies, threading.Event()) if state == "gone"]
    assert proposal(gone, studies[0], new / "one") == (str(old), str(new), [str(p) for p in studies[1:]])


def test_proposal_uses_the_longest_common_end_and_only_other_found_studies(tmp_path):
    old, new = tmp_path / "a" / "b", tmp_path / "new"
    shown = old / "batch" / "one"
    other = old / "different" / "two.zip"
    (new / "batch" / "one").mkdir(parents=True)
    (new / "different").mkdir()
    (new / "different" / "two.zip").touch()
    (tmp_path / "newc" / "one").mkdir(parents=True)
    gone = [shown, other, old / "missing", old / "away" / "three", old.parent / "bc" / "one"]
    assert proposal(gone, shown, new / "batch" / "one") == (str(old), str(new), [str(other)])


def test_proposal_for_windows_drives_on_any_system(monkeypatch):
    def answers(paths, stop):
        assert list(paths) == [r"D:\group\two", r"D:\group\three"]
        return [(r"D:\group\three", "no answer"), (r"D:\group\two", "here")]

    monkeypatch.setattr(study_paths, "look", answers)
    one, two = r"C:\group\one", "c:/group/two"
    assert proposal([one, two, r"C:\group\three", r"E:\group\four"], one, r"D:\Group\one") == (
        "C:\\", "D:\\", [two])


def test_renamed_study_has_no_common_end():
    assert proposal(["/a/b", "/a/bc"], "/a/b", "/other/name") == ("/a/b", "/other/name", [])


@pytest.fixture
def listed(tmp_path, monkeypatch):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv(REGISTRY_PATH_ENV, raising=False)
    registries = Registries()
    return registries, registries.create("Studies")


def test_repoint_keeps_order_fields_unselected_entries_and_collisions(listed):
    registries, source = listed
    file = Path(source.path)
    entries = [
        {"path": "/a/b/one", "basename": "original", "study": {"ID": 5}, "pending": True, "extra": [1, 2]},
        {"path": "/a/b/two"}, {"path": "/a/b/three"}, {"path": "/a/bc/four"},
        {"path": "/target/two", "study": {"ID": 6}}, {"other": "keep"}, {"path": "/a/b/one"}]
    file.write_bytes(registry.format_registry(registry.RegistryContent(entries, [b"{broken"])))
    selected = ["/a/b/one", "/a/b/two", "/a/bc/four"]
    assert repoint(registries, source, "/a/b", "/target", selected) == (1, 2)
    result = registry.parse_registry(file.read_bytes())
    assert result.entries == [{**entries[0], "path": "/target/one"}, *entries[1:]]
    assert result.unreadable == [b"{broken"]


def test_windows_repoint_recognizes_a_listed_target_with_another_spelling(listed):
    registries, source = listed
    entries = [{"path": p} for p in [r"C:\old\one", r"C:\old\two", "d:/new/TWO"]]
    registry.write_registry(entries, registry_file=source.path)
    assert repoint(registries, source.path, "c:/old", "D:/new", [e["path"] for e in entries]) == (1, 1)
    assert registry.load_registry(registry_file=source.path) == [{"path": r"D:\new\one"}, *entries[1:]]


def test_repoint_failure_before_replace_leaves_the_old_list(listed, monkeypatch):
    registries, source = listed
    file = Path(source.path)
    original = b'{"path": "/old/a"}\n'
    file.write_bytes(original)

    def interrupt(part, target):
        assert target == file.resolve()
        assert registry.parse_registry(part.read_bytes()).entries == [{"path": "/new/a"}]
        raise OSError("interrupted")

    monkeypatch.setattr(registry, "_replace", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        repoint(registries, source, "/old", "/new", ["/old/a"])
    assert file.read_bytes() == original


def test_repoint_does_not_recreate_an_away_registry(listed):
    registries, source = listed
    Path(source.path).unlink()
    with pytest.raises(registry.RegistryUnusable, match="cannot be reached"):
        repoint(registries, source, "/old", "/new", ["/old/a"])
    assert not Path(source.path).exists()
