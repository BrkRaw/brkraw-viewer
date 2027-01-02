"""The registries without a display: the table of the rule (start, switch, open, add, commands), the record, writing."""
from __future__ import annotations

import argparse
import errno
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from brkraw_viewer import cli_viewer_config
from brkraw_viewer.app import bootstrap
from brkraw_viewer.app.controller.registries import RegistriesMixin
from brkraw_viewer.app.services import registries as registries_module
from brkraw_viewer.app.services import registry
from brkraw_viewer.app.services.registries import FIRST_NAME, Registries, check_name
from brkraw_viewer.app.services.registry import AWAY, NEW, REFUSED, THERE, RegistryUnusable, look
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV
from brkraw_viewer.app.workers.convert_worker import _process_registry
from brkraw_viewer.app.workers.protocol import RegistryProgress, RegistryRequest, RegistryResult

from silent_disk import SilentDisk
from synth_study import make_study

unix_only = pytest.mark.skipif(os.name == "nt", reason="file modes and links of Unix")


def entry(path, **study):
    path = str(path)
    return {"path": path, "basename": path.replace("\\", "/").rsplit("/", 1)[-1], "study": study, "num_scans": 2,
            "kind": "study", "added_at": "2026-11-30T10:00:00+00:00", "last_seen": "2026-11-30T10:00:00+00:00"}


def lines(*entries):
    return "".join(json.dumps(e) + "\n" for e in entries).encode()


def paths_in(file):
    return [e["path"] for e in registry.parse_registry(Path(file).read_bytes()).entries]


def names(registries):
    return [r.name for r in registries.all()]


def files_of(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def config(tmp_path, monkeypatch):
    root = tmp_path / "config"
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(root))
    monkeypatch.setenv(REGISTRY_PATH_ENV, "")  # so that one set in a test is taken back
    monkeypatch.delenv(REGISTRY_PATH_ENV)
    return root


@pytest.fixture
def first(config):
    """The registry file of an earlier version, with a line nobody can read."""
    file = config / "viewer" / "registry.jsonl"
    file.parent.mkdir(parents=True)
    file.write_bytes(lines(entry("/d/one", ID="a")) + b"{broken\n" + lines(entry("/d/two", ID="b")))
    return file


@pytest.fixture
def command(config, capsys):
    """``command("add", path, code=2)``: ``brkraw viewer-registry add path``; what it printed."""
    def run(*args, code=0):
        parser = argparse.ArgumentParser()
        cli_viewer_config.register(parser.add_subparsers())
        parsed = parser.parse_args(["viewer-registry", *map(str, args)])
        capsys.readouterr()
        assert parsed.func(parsed) == code
        return capsys.readouterr().out

    return run


@pytest.fixture
def study(tmp_path):
    return make_study(tmp_path / "study", {1: ("FLASH", 1), 3: ("FLASH", 1)})


def next_program(monkeypatch):
    """What the running program remembers is gone; only the record is left."""
    monkeypatch.setattr(registry, "_seen_here", set())
    monkeypatch.setattr(registry, "_backed_up", {})
    monkeypatch.setattr(registry, "_known", {})


def no_record(monkeypatch):
    """The record cannot be written."""
    def refused(*_args, **_kwargs):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(registry, "change_record", refused)


def no_locks(monkeypatch):
    def none(_fd):
        raise OSError(errno.ENOLCK, "no locks")

    monkeypatch.setattr(registry, "_lock_fd", none)
    monkeypatch.setattr(registry, "_unlocked", set())


def set_first(config, path):
    """``viewer.registry.path`` in the user's config."""
    config.mkdir(exist_ok=True)
    (config / "config.yaml").write_text(f"viewer:\n  registry:\n    path: {json.dumps(str(path))}\n", encoding="utf-8")


# ----- E1: the table. A registry of each kind, then its file goes away in each way -----

KINDS = ("first", "launched", "opened", "made")
GONE = ("missing file", "missing folder", pytest.param("no right to read", marks=unix_only), "another content", "no answer")


@pytest.fixture
def named(config, tmp_path, monkeypatch):
    """``named(kind)``: the file of a registry that was read or written before; it holds /d/one."""
    def make(kind):
        file = tmp_path / "share" / "list.jsonl"
        file.parent.mkdir()
        if kind == "made":
            file = Path(Registries().create("Made").path)
        file.write_bytes(lines(entry("/d/one")))
        if kind == "first":
            set_first(config, file)
        elif kind == "launched":
            monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
        elif kind == "opened":
            Registries().open_file(file)
        assert look(file).state == THERE
        next_program(monkeypatch)
        return file

    return make


@pytest.fixture
def away(monkeypatch):
    """``away(file, how)`` takes the file away; what is returned brings it back."""
    undo = []

    def take(file, how):
        folder, aside = file.parent, file.parent.with_name(file.parent.name + "-aside")
        old = file.read_bytes()
        if how == "missing file":
            file.unlink()
            back = lambda: file.write_bytes(old)  # noqa: E731
        elif how == "missing folder":
            folder.rename(aside)
            back = lambda: aside.rename(folder)  # noqa: E731
        elif how == "no right to read":
            file.chmod(0)
            if os.access(file, os.R_OK):
                pytest.skip("this user may read everything")
            back = lambda: file.chmod(0o644)  # noqa: E731
        elif how == "another content":
            file.write_bytes(b"not a list\n")
            back = lambda: file.write_bytes(old)  # noqa: E731
        else:
            read, release = registry._read_file, threading.Event()
            monkeypatch.setattr(registry, "_read_file", lambda p: release.wait(60) and b"" if str(p) == str(file) else read(p))
            monkeypatch.setattr(registry, "LOOK_LIMIT", 0.3)
            undo.append(release.set)

            def back():
                release.set()
                monkeypatch.setattr(registry, "_read_file", read)
                monkeypatch.setattr(registry, "LOOK_LIMIT", 10.0)
        undo.append(lambda: file.chmod(0o644) if file.exists() else None)
        return back

    yield take
    for work in undo:
        work()


def disk(file):
    """What is on the disk at the place of ``file``, but the lock files."""
    if not file.parent.is_dir():
        return None
    return {p.name: (p.lstat().st_mode, p.lstat().st_size if p.is_file() else None)
            for p in file.parent.iterdir() if not p.name.endswith(".lock")}


def work_on(file, action, study):
    """The worker's answer to a change of the list at ``file``."""
    out = queue.Queue()
    paths = {"add": [str(study)], "remove": ["/d/one"]}.get(action, [])
    studies = [{"path": str(study)}] if action == "choose" else []
    _process_registry(RegistryRequest("j", action, paths, registry_file=str(file), studies=studies), out)
    results = [out.get(timeout=30) for _ in range(out.qsize())]
    assert isinstance(results[-1], RegistryResult)
    return results[-1]


@pytest.mark.parametrize("how", GONE)
@pytest.mark.parametrize("kind", KINDS)
def test_a_named_file_that_cannot_be_read_is_away_and_never_written(named, away, study, command, kind, how):
    file = named(kind)
    back = away(file, how)
    before = disk(file)
    found = look(file)
    assert found.state == AWAY and found.content.entries == [] and "cannot be reached" in found.line
    listed = next(r for r in Registries().all() if r.path == str(file))
    with pytest.raises(RegistryUnusable, match="cannot be reached"):  # Switch
        Registries().switch(listed.path)
    with pytest.raises(RegistryUnusable, match="cannot be reached"):  # Open a registry file
        Registries().open_file(file)
    for action in ("add", "remove", "choose", "fill"):
        assert "cannot be reached" in work_on(file, action, study).error
    for args in (["list"], ["add", study], ["rm", "/d/one"], ["scan", study], ["clear"]):
        said = command(*args, "-t", file, code=2)
        assert "cannot be reached" in said
        assert ("init" in said) == (how == "missing file")  # only when it would work
        if kind in ("first", "launched"):
            assert "cannot be reached" in command(*args, code=2)
    assert disk(file) == before
    back()
    assert [e["path"] for e in look(file).content.entries] == ["/d/one"]
    assert work_on(file, "add", study).added == 1


@pytest.mark.parametrize("how", GONE)
def test_init_makes_a_new_list_only_where_the_folder_is_there(named, away, command, how):
    file = named("first")
    away(file, how)
    before = disk(file)
    if how == "missing file":
        command("init")
        assert file.read_bytes() == b"" and look(file).state == THERE
    else:
        assert "cannot be reached" in command("init", code=2)
        assert disk(file) == before


@pytest.mark.parametrize("target", [False, True], ids=["plain", "target"])
def test_init_there_new_and_refused(config, first, tmp_path, command, target):
    old = first.read_bytes()
    command("init", *(["-t", first] if target else []))
    assert first.read_bytes() == old
    new = tmp_path / "new.jsonl"
    command("init", "-t", new)
    assert new.read_bytes() == b""
    assert "folder is missing" in command("init", "-t", tmp_path / "no" / "new.jsonl", code=2)
    assert not (tmp_path / "no").exists()


def refused_file(tmp_path, why):
    file = tmp_path / "x.jsonl"
    if why == "no folder":
        return tmp_path / "no" / "x.jsonl"
    if why == "no right":
        file.write_bytes(lines(entry("/d/x")))
        file.chmod(0)
        if os.access(file, os.R_OK):
            pytest.skip("this user may read everything")
    elif why == "no registry":
        file.write_bytes(b"some text\n{}\n")
    elif why == "a folder":
        file.mkdir()
    elif why == "a link to nothing":
        file.symlink_to(tmp_path / "no" / "y.jsonl")
    return file


@pytest.mark.parametrize("why", [
    "no folder", pytest.param("no right", marks=unix_only), "no registry", "a folder",
    pytest.param("a link to nothing", marks=unix_only)])
def test_a_file_that_was_never_named_and_is_unusable_is_refused(config, first, tmp_path, study, command, caplog, monkeypatch, why):
    file = refused_file(tmp_path, why)
    before = disk(file)
    found = look(file)
    assert found.state == REFUSED and "\n" not in found.line
    registries = Registries()
    with pytest.raises(RegistryUnusable, match="Not usable"):
        registries.open_file(file)
    assert registries.current().first and names(Registries()) == [FIRST_NAME]
    for action in ("add", "remove", "choose"):
        assert "Not usable" in work_on(file, action, study).error
    for args in (["list"], ["add", study], ["rm", "/d/one"], ["scan", study], ["init"]):
        said = command(*args, "-t", file, code=2)
        assert "Not usable" in said and "init" not in said
    monkeypatch.setenv(REGISTRY_PATH_ENV, "")
    bootstrap.name_registry(file)
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        bootstrap.say_refused_registry().join(30)
    assert [r.getMessage() for r in caplog.records] == [found.line]  # one line, and the start goes on
    assert disk(file) == before


@pytest.mark.parametrize("way", ["add", "remove", "choose", "command add", "command rm", "command scan"])
@pytest.mark.parametrize("kind", ["first", "launched", "target"])
def test_a_new_list_is_empty_and_its_file_is_made_at_the_first_change(config, tmp_path, study, command, monkeypatch, kind, way):
    file = config / "viewer" / "registry.jsonl" if kind == "first" else tmp_path / "new.jsonl"
    if kind == "launched":
        monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
        assert Registries().current().path == str(file) and Registries().current().given
    assert look(file).state == NEW and registry.load_registry(registry_file=file) == []
    command("list", *(["-t", file] if kind == "target" else []))
    assert not file.exists()
    if way.startswith("command"):
        what = "/d/one" if way.endswith("rm") else study
        command(way.split()[1], what, *(["-t", file] if kind == "target" else []))
    else:
        assert work_on(file, way, study).error is None
    assert file.is_file() and len(paths_in(file)) == (0 if way in ("remove", "command rm") else 1)
    file.unlink()
    assert look(file).state == (NEW if kind == "target" else AWAY)  # one that was written is named now


@unix_only
@pytest.mark.parametrize("kind", ["first", "target"])
def test_a_missing_file_in_a_folder_without_the_right_to_write_is_refused(config, tmp_path, study, command, kind):
    folder = tmp_path / "closed"
    folder.mkdir()
    file = folder / "x.jsonl"
    if kind == "first":
        set_first(config, file)
    folder.chmod(0o555)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("this user may write everywhere")
        assert look(file).state == REFUSED and "no right to write" in look(file).line
        assert "Not usable" in work_on(file, "add", study).error
        for args in (["list"], ["add", study], ["init"]):
            said = command(*args, *(["-t", file] if kind == "target" else []), code=2)
            assert "Not usable" in said and "init" not in said
        assert list(folder.iterdir()) == []
    finally:
        folder.chmod(0o755)


@pytest.mark.parametrize("way", ["window", "init"])
def test_a_missing_folder_in_the_config_folder_counts_as_there(config, study, command, way):
    set_first(config, "lists/lab/x.jsonl")
    file = config / "lists" / "lab" / "x.jsonl"
    assert look(file).state == NEW and not (config / "lists").exists()
    if way == "init":
        command("init")
        assert file.read_bytes() == b""
    else:
        assert work_on(file, "add", study).added == 1 and len(paths_in(file)) == 1


@pytest.mark.parametrize("kind", ["first", "launched"])
def test_a_list_that_was_read_is_known_also_when_the_record_cannot_be_written(
        config, tmp_path, study, monkeypatch, kind):
    file = tmp_path / "list.jsonl"
    file.write_bytes(lines(entry("/d/one")))
    if kind == "first":
        set_first(config, file)
    else:
        monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    no_record(monkeypatch)
    assert look(file).state == THERE
    file.unlink()
    assert look(file).state == AWAY
    assert "cannot be reached" in work_on(file, "add", study).error and not file.exists()


def test_the_worker_is_told_that_the_window_knows_the_file(config, tmp_path, study):
    file = tmp_path / "list.jsonl"  # read by the window, never by the worker
    out = queue.Queue()
    _process_registry(RegistryRequest("j", "add", [str(study)], registry_file=str(file), named=True), out)
    assert "cannot be reached" in out.get(timeout=30).error and not file.exists()


@pytest.mark.parametrize("damage", ["empty", "half", pytest.param("no right to read", marks=unix_only)])
@pytest.mark.parametrize("kind", ["first", "launched"])
def test_with_a_damaged_record_a_missing_list_is_away_and_init_is_the_way_out(
        named, config, study, command, monkeypatch, kind, damage):
    file = named(kind)
    record = config / "viewer" / "datasets.json"
    if damage == "no right to read":
        record.chmod(0)
        if os.access(record, os.R_OK):
            pytest.skip("this user may read everything")
    else:
        record.write_bytes(b"" if damage == "empty" else record.read_bytes()[:40])
    before = record.lstat()
    file.unlink()
    found = look(file)
    assert found.state == AWAY and "the viewer's record cannot be read" in found.line and found.content.entries == []
    assert "cannot be reached" in work_on(file, "add", study).error
    assert "init" in command("list", code=2) and not file.exists()
    command("init")
    assert look(file).state == THERE and file.read_bytes() == b""
    file.unlink()
    next_program(monkeypatch)
    assert look(file).state == AWAY  # noted in another record
    after = record.lstat()
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == (before.st_ino, before.st_size, before.st_mtime_ns)


def whole_record():
    """As the viewer writes it, with every part it may have."""
    stamp = "2026-12-01T00:00:00+00:00"
    return {
        "format": "brkraw-viewer record of registries", "version": 1, "open": "/n/a.jsonl",
        "first": {"name": "Mine", "last_used": stamp},
        "registries": [{"name": "a", "path": "/n/a.jsonl", "own": True, "last_used": stamp}],
        "folders": {"/n/a.jsonl": ["/n"]}, "seen": {"viewer/registry.jsonl": {"at": stamp, "backup": "b"}}}


MISSING = object()
# part of the record -> values that the viewer never writes there
PARTS = {
    ("format",): (MISSING, None, 1, "another"), ("version",): (MISSING, None, "1", True, 1.0),
    ("open",): (MISSING, None, 1, []), ("first",): (MISSING, None, [], "x"), ("registries",): (MISSING, None, {}, "x"),
    ("folders",): (MISSING, None, [], "x"), ("seen",): (MISSING, None, [], "x"),
    ("first", "name"): (None, 1), ("first", "last_used"): (None, 1),
    ("registries", 0): (None, "x", []), ("registries", 0, "name"): (MISSING, None, 1, ""),
    ("registries", 0, "path"): (MISSING, None, 1, ""), ("registries", 0, "own"): (None, "yes", 1),
    ("registries", 0, "last_used"): (None, 1),
    ("folders", "/n/a.jsonl"): (None, "x", {}), ("folders", "/n/a.jsonl", 0): (None, 1),
    ("seen", "viewer/registry.jsonl"): (None, "x", []), ("seen", "viewer/registry.jsonl", "at"): (None, 1),
    ("seen", "viewer/registry.jsonl", "backup"): (None, 1),
}


@pytest.mark.parametrize("part, value", [(part, value) for part, values in PARTS.items() for value in values])
def test_a_record_with_a_part_of_another_type_is_damaged_and_stays_as_it_is(config, first, study, part, value):
    doc = inner = whole_record()
    for key in part[:-1]:
        inner = inner[key]
    if value is MISSING:
        del inner[part[-1]]
    else:
        inner[part[-1]] = value
    record = first.parent / "datasets.json"
    old = json.dumps(doc).encode()
    record.write_bytes(old)
    first.unlink()
    found = look(first)
    assert found.state == AWAY and "the viewer's record cannot be read" in found.line
    assert "cannot be reached" in work_on(first, "add", study).error and not first.exists()
    other = first.with_name("b.jsonl")
    other.write_bytes(lines(entry("/d/x")))
    Registries().open_file(other)
    assert record.read_bytes() == old and names(Registries()) == ["b", FIRST_NAME]


@pytest.mark.parametrize("damage", [b"", b"[1]", b'{"seen": null}'])
def test_new_makes_no_file_while_the_record_cannot_be_read(config, first, damage):
    made = Path(Registries().create("a").path)
    record = first.parent / "datasets.json"
    whole = record.read_bytes()
    record.write_bytes(damage)
    before = files_of(config)
    with pytest.raises(OSError, match="the viewer's record cannot be read") as caught:
        Registries().create("b")
    assert "\n" not in str(caught.value) and files_of(config) == before
    assert [p.name for p in made.parent.iterdir()] == [made.name]
    record.write_bytes(whole)
    assert Registries().create("b").name == "b"


@pytest.mark.parametrize("part", [
    (), ("first", "name"), ("first", "last_used"), ("registries", 0, "own"), ("registries", 0, "last_used"),
    ("registries", 0), ("folders", "/n/a.jsonl"), ("seen", "viewer/registry.jsonl"),
    ("seen", "viewer/registry.jsonl", "at"), ("seen", "viewer/registry.jsonl", "backup")])
def test_a_record_without_a_part_the_viewer_may_leave_out_is_whole(config, first, part):
    doc = inner = whole_record()
    for key in part[:-1]:
        inner = inner[key]
    if part:
        del inner[part[-1]]
    (first.parent / "datasets.json").write_text(json.dumps(doc), encoding="utf-8")
    found = registry.read_record()
    assert not found.lost and found.doc == doc


@pytest.fixture
def silent(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "LOOK_LIMIT", 0.3)
    monkeypatch.setattr(registry, "RECORD_WAIT", 0.1)
    disk = SilentDisk(tmp_path, monkeypatch)
    yield disk
    disk.answer()


def aside(work, *args, **kwargs):
    """``work`` in another thread, as the window calls it; its result or its exception."""
    thread, out = in_thread(work, *args, **kwargs)
    thread.join(30)
    assert out, "it waits for the disk"
    return out[0]


def test_a_record_that_does_not_answer_cannot_be_read_and_is_not_written(config, first, study, silent, monkeypatch):
    registries = Registries()
    made = registries.create("a")
    assert look(first).state == THERE
    record = first.parent / "datasets.json"
    before = files_of(config)
    silent.stop("datasets")
    assert aside(look, first).state == THERE  # a list that is there can be used
    assert [r.name for r in aside(registries.all)] == ["a", FIRST_NAME]  # as they were read last
    refused = aside(registries.create, "b")
    assert isinstance(refused, RegistryUnusable) and "does not answer" in str(refused)
    for work in (lambda: registries.rename(made.path, "b"), lambda: registries.remove(made.path), lambda: registries.switch(str(first))):
        assert isinstance(aside(work), registry.NoAnswer)
    first.unlink()
    next_program(monkeypatch)
    found = aside(look, first)
    assert found.state == AWAY and "does not answer" in found.line
    assert [r.name for r in aside(Registries().all)] == [FIRST_NAME]
    silent.answer()
    for thread in threading.enumerate():
        if thread.name == "registry-look":
            thread.join(30)
    assert record.read_bytes() == before[str(record.relative_to(config))]  # nothing is written late
    assert not (first.parent / "datasets-2.json").exists() and names(Registries()) == ["a", FIRST_NAME]


def lock_files_open(file):
    """How often this program has the lock file of ``file`` open; 0 where the system does not tell."""
    count = 0
    for fd in Path("/proc/self/fd").glob("*"):
        try:
            count += os.readlink(fd) == str(lock_of(file).resolve())
        except OSError:
            pass
    return count


def late_answers():
    """Wait for the threads that got no answer in time."""
    for thread in threading.enumerate():
        if thread.name == "registry-look":
            thread.join(30)


@pytest.mark.parametrize("part", ["the folder", "the lock file"])
@pytest.mark.parametrize("action", ["add", "add to a new list", "choose", "remove", "remove the registry"])
def test_a_disk_that_goes_silent_after_the_look_and_before_the_lock(
        config, first, tmp_path, study, silent, monkeypatch, action, part):
    registries = Registries()
    file = tmp_path / "lab" / "list.jsonl"
    file.parent.mkdir()
    if action == "remove the registry":
        file = Path(registries.create("a").path)
    elif action != "add to a new list":
        file.write_bytes(first.read_bytes())
    before, reached, file_lock = disk(file), [], registry.file_lock
    content = file.read_bytes() if file.exists() else None

    def lock(path, **kwargs):
        if registry.same_file(path, file):
            reached.append(path)
            silent.stop(str(file.parent) if part == "the folder" else lock_of(file).name)
        return file_lock(path, **kwargs)

    monkeypatch.setattr(registry, "file_lock", lock)
    monkeypatch.setattr(registries_module, "file_lock", lock)
    if action == "remove the registry":
        line = aside(registries.remove, str(file))
        assert line == f"The file stays: {file} (it does not answer)."
    else:
        line = aside(work_on, file, action.split()[0], study).error
        what = "Not usable as a registry" if content is None else "The registry cannot be reached"
        assert line == f"{what}: {file} (it does not answer)"
    assert reached and silent.asked
    silent.answer()
    late_answers()
    assert disk(file) == before and lock_files_open(file) == 0  # nothing comes later, and nothing stays open
    assert content is None or file.read_bytes() == content
    monkeypatch.setattr(registry, "file_lock", file_lock)
    registry.change_registry(lambda entries: [*entries, entry("/n/a")], file)
    assert "/n/a" in paths_in(file)


def test_the_folder_of_a_new_list_that_does_not_answer(config, tmp_path, silent, monkeypatch):
    """The folder is asked once more after the look, before one is made in the config folder."""
    file = tmp_path / "lab" / "list.jsonl"
    file.parent.mkdir()
    usable = registry.usable

    def then_silent(*args):
        found = usable(*args)
        silent.stop(str(file.parent))
        return found

    monkeypatch.setattr(registry, "usable", then_silent)
    refused = aside(registry.change_registry, lambda entries: entries, file)
    assert isinstance(refused, RegistryUnusable) and "does not answer" in str(refused)
    silent.answer()
    late_answers()
    assert disk(file) == {}


@pytest.mark.parametrize("action", ["choose", "remove"])
def test_a_study_that_does_not_answer_does_not_hold_the_list(config, first, tmp_path, silent, action):
    old, path = first.read_bytes(), str(tmp_path / "far" / "s1")
    silent.stop("far")
    work = (lambda: registry.add_found([{"path": path}], first)) if action == "choose" else (
        lambda: registry.unregister_paths([path], registry_file=first))
    assert str(aside(work)) == f"{path} does not answer" and first.read_bytes() == old
    registry.change_registry(lambda entries: [*entries, entry("/n/a")], first)
    assert paths_in(first) == ["/d/one", "/d/two", "/n/a"]


def test_a_config_folder_that_does_not_answer(config, first, silent, monkeypatch):
    made = Registries().create("a")
    for state in (AWAY, REFUSED):  # this program knows that the record named it; the next one does not
        silent.stop(str(config))
        assert isinstance(aside(Registries().all), OSError)
        assert aside(look, made.path).state == state
        silent.answer()
        next_program(monkeypatch)
    assert look(made.path).state == THERE
    silent.answer()
    assert names(Registries()) == ["a", FIRST_NAME]


@pytest.mark.parametrize("target", ["the settings name it", "-t", "-t, missing"])
def test_the_command_list_with_silent_settings_is_one_line(config, first, tmp_path, command, silent, target):
    set_first(config, first)
    file = tmp_path / "Lab.jsonl"
    if target == "-t":
        file.write_bytes(lines(entry("/d/x")))
    given = ["-t", file] if target.startswith("-t") else []
    before = files_of(tmp_path)
    silent.stop("config.yaml")
    out = aside(command, "list", *given, code=2)
    assert isinstance(out, str) and silent.asked
    assert out.splitlines() == [f"Error: the viewer's settings cannot be read: {config} does not answer"]
    silent.answer()
    assert files_of(tmp_path) == before


def test_open_a_registry_file_there_and_new(config, first, tmp_path):
    file = tmp_path / "Lab archive.jsonl"
    registries = Registries()
    with pytest.raises(RegistryUnusable, match="No such file"):
        registries.open_file(file)
    assert not file.exists() and registries.current().first
    file.write_bytes(lines(entry("/d/x")))
    opened = registries.open_file(file)
    assert (opened.name, opened.path, opened.own) == ("Lab archive", str(file), False)
    assert file.read_bytes() == lines(entry("/d/x")) and Registries().current() == opened  # not copied; opens again
    assert registries.open_file(first).first  # one that is listed is opened, not listed twice
    assert names(registries) == [FIRST_NAME, "Lab archive"]


def test_a_launched_registry_of_the_record_keeps_its_name(config, first, tmp_path, monkeypatch):
    file = tmp_path / "Lab.jsonl"
    file.write_bytes(lines(entry("/d/x")))
    Registries().open_file(file)
    Registries().switch(str(first))
    monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    assert names(Registries()) == ["Lab", FIRST_NAME] and not Registries().current().given


def test_a_command_in_place_of_the_record_is_refused(config, first, command):
    Registries().create("a")
    record = config / "viewer" / "datasets.json"
    before = record.read_bytes()
    for args in (["clear"], ["rm", "/d/one"], ["list"], ["init"]):
        command(*args, "-t", record.with_suffix(".jsonl"))  # another file
        assert registry.look(record).state == REFUSED
    with pytest.raises(RegistryUnusable):
        registry.write_registry([], registry_file=record)
    assert {r["name"] for r in json.loads(record.read_bytes())["registries"]} == {"a"} and before


def test_a_file_that_does_not_answer_takes_one_thread(named, away):
    file = named("first")
    back = away(file, "no answer")

    def waiting():
        return sum(t.name == "registry-look" for t in threading.enumerate())

    assert look(file).state == AWAY
    count = waiting()
    assert [look(file).state for _ in range(3)] == [AWAY] * 3 and waiting() == count
    back()
    assert look(file).state == THERE


# ----- S2, S3, S4: a launched registry that is chosen, and New beside what is named -----

def recorded(config):
    """Name and path of the registries of the record, and the one opened last."""
    file = config / "viewer" / "datasets.json"
    doc = json.loads(file.read_bytes()) if file.exists() else {"registries": [], "open": ""}
    return [(r["name"], r["path"]) for r in doc["registries"]], doc["open"]


def next_start(monkeypatch):
    """An ordinary start: nothing given, nothing remembered."""
    monkeypatch.delenv(REGISTRY_PATH_ENV, raising=False)
    next_program(monkeypatch)
    return Registries().current()


ORIGINS = ("given at launch", "recorded and there", "recorded and away", "unrecorded file")


@pytest.mark.parametrize("action", ["open", "switch", "new with the same name"])
@pytest.mark.parametrize("origin", ORIGINS)
def test_what_the_record_and_the_next_start_hold(config, first, tmp_path, monkeypatch, origin, action):
    file = tmp_path / "Lab.jsonl"
    file.write_bytes(lines(entry("/d/x")))
    if origin.startswith("recorded"):
        Registries().open_file(file)
        Registries().switch(str(first))
        if origin == "recorded and away":
            file.unlink()
    if origin == "given at launch":
        monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    next_program(monkeypatch)
    registries = Registries()
    registries.all()
    before = recorded(config)

    def act():
        if action == "open":
            return registries.open_file(file)
        return registries.switch(str(file)) if action == "switch" else registries.create("Lab")

    taken = action == "new with the same name" and origin.startswith("recorded")
    unlisted = action == "switch" and origin == "unrecorded file"
    unreachable = action != "new with the same name" and origin == "recorded and away"
    if taken or unlisted or unreachable:
        with pytest.raises(RegistryUnusable if unreachable else ValueError):
            act()
        assert recorded(config) == before
        assert next_start(monkeypatch).first
        return
    opened = act()
    items, last = recorded(config)
    if action == "new with the same name":
        assert opened.own and opened.path != str(file) and [n for n, _p in items] == ["Lab"]
        assert file.read_bytes() == lines(entry("/d/x"))
    else:
        assert (opened.name, opened.path, opened.given) == ("Lab", str(file), False)
        assert items == [("Lab", str(file))]
    assert last == registry.stored_path(opened.path)
    assert next_start(monkeypatch) == opened


def test_a_launched_registry_stays_unrecorded_until_it_is_chosen(config, first, tmp_path, monkeypatch):
    file = tmp_path / "Lab.jsonl"
    file.write_bytes(lines(entry("/d/x")))
    monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    registries = Registries()
    assert registries.current().given and recorded(config) == ([], "")
    registries.switch(str(first))
    assert recorded(config)[0] == []
    registries.switch(str(file))  # from the menu
    assert recorded(config) == ([("Lab", str(file))], str(file))


def test_a_chosen_launched_registry_without_a_file_is_recorded_when_the_file_is_made(
        config, first, tmp_path, study, monkeypatch):
    file = tmp_path / "Lab.jsonl"
    monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    registries = Registries()
    registries.switch(str(file))
    assert not file.exists() and recorded(config) == ([], "")  # recorded now, it would be AWAY
    registry.register_paths([study], registry_file=file)
    assert registries.current().name == "Lab"
    assert recorded(config) == ([("Lab", str(file))], str(file))
    assert next_start(monkeypatch).path == str(file)


@pytest.mark.parametrize("answer", ["progress", "result"])
@pytest.mark.parametrize("meanwhile", ["window closed", "no view", "another one opened"])
def test_the_answer_of_an_add_records_the_chosen_launched_registry(
        config, first, tmp_path, study, monkeypatch, answer, meanwhile):
    file = tmp_path / "Lab.jsonl"
    monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    sent, threads = [], []

    class View:  # the main window; its Datasets window is closed, so nothing looks at the list
        registry_set_status = registry_refresh = staticmethod(lambda *_text: None)

    class Ctl(RegistriesMixin):
        _view, _registry_jobs = None if meanwhile == "no view" else View, {}
        _worker = type("Worker", (), {"submit": staticmethod(sent.append)})

    ctl = Ctl()
    chosen = ctl.registries.switch(str(file))
    if answer == "progress":  # Add selected: the file is made before the fields are read
        ctl._submit_registry("choose", [], chosen, [{"path": str(study)}])
    else:
        ctl.registry_add_paths([study], chosen)
    if meanwhile == "another one opened":
        ctl.registries.switch(str(first))
    out = queue.Queue()
    _process_registry(sent[0], out)
    assert file.is_file() and str(file) not in [path for _name, path in recorded(config)[0]]

    change = registries_module.change_record

    def noted(work):
        threads.append(threading.current_thread())
        return change(work)

    monkeypatch.setattr(registries_module, "change_record", noted)
    message = out.get(timeout=30)
    assert isinstance(message, RegistryProgress if answer == "progress" else RegistryResult)
    (ctl._on_registry_progress if answer == "progress" else ctl._on_registry_result)(message)
    for thread in threading.enumerate():
        if thread.name == "registry-record":
            thread.join(30)
    last = str(first) if meanwhile == "another one opened" else str(file)
    assert recorded(config) == ([("Lab", str(file))], registry.stored_path(last))
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert next_start(monkeypatch).path == last


@pytest.mark.parametrize("named_as", ["a registry", "the first registry"])
def test_new_never_takes_a_path_that_the_record_names(config, tmp_path, monkeypatch, named_as):
    if named_as == "a registry":
        gone = Path(Registries().create("a").path)
        gone.unlink()
    else:
        gone = config / "viewer" / "registries" / "a-12345678.jsonl"
        set_first(config, gone)
    next_program(monkeypatch)
    digits = iter([type("U", (), {"hex": gone.stem[-8:]}), type("U", (), {"hex": "0" * 8})])
    monkeypatch.setattr(registries_module, "uuid4", lambda: next(digits))
    made = Registries().create("a!")
    assert made.path.endswith("-00000000.jsonl") and not gone.exists()


@pytest.mark.parametrize("before", ["no registry made yet", "one made before"])
def test_new_makes_no_file_when_the_record_is_damaged_after_it_began(config, first, monkeypatch, before):
    registries = Registries()
    made = registries.create("a")
    if before == "no registry made yet":
        registries.remove(made.path)
    record = first.parent / "datasets.json"
    files = files_of(config)
    looks = []

    def damaged(path, *args):
        if not looks:
            record.write_bytes(b"[1]")
        looks.append(path)
        return look(path, *args)

    monkeypatch.setattr(registries_module, "look", damaged)
    with pytest.raises(RegistryUnusable, match="the viewer's record cannot be read") as caught:
        registries.create("b")
    assert len(looks) == 1 and "\n" not in str(caught.value)
    assert sorted(files_of(config)) == sorted(files) and record.read_bytes() == b"[1]"


@pytest.mark.parametrize("there", ["text", "folder", pytest.param("link to nothing", marks=unix_only)])
def test_new_goes_on_to_the_next_name_when_anything_is_at_the_place(config, first, monkeypatch, there):
    place = config / "viewer" / "registries" / "a-12345678.jsonl"
    place.parent.mkdir()
    if there == "text":
        place.write_bytes(b"a letter\n")
    elif there == "folder":
        place.mkdir()
    else:
        place.symlink_to(config / "gone")
    digits = iter([type("U", (), {"hex": place.stem[-8:]}), type("U", (), {"hex": "0" * 8})])
    monkeypatch.setattr(registries_module, "uuid4", lambda: next(digits))
    assert Registries().create("a").path.endswith("-00000000.jsonl")
    assert os.path.lexists(place) and not (config / "gone").exists()
    assert there != "text" or place.read_bytes() == b"a letter\n"


@unix_only
def test_new_without_the_right_to_write_makes_no_file(config, first):
    folder = config / "viewer" / "registries"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("this user may write everywhere")
        with pytest.raises(RegistryUnusable, match="no right to write") as caught:
            Registries().create("a")
        assert "\n" not in str(caught.value) and list(folder.iterdir()) == []
    finally:
        folder.chmod(0o700)


# ----- E3, E4, E6: the record -----

def test_the_first_start_writes_nothing(config, first):
    before = files_of(config)
    [only] = Registries().all()
    assert (only.name, only.path, only.first) == (FIRST_NAME, str(first), True)
    assert files_of(config) == before


def test_the_list_of_rc2_is_read_and_stays_as_it_is(config, first):
    old = first.read_bytes()
    found = look(first)
    assert [e["path"] for e in found.content.entries] == ["/d/one", "/d/two"]
    assert first.read_bytes() == old and backups(first) == {}


def test_a_start_without_any_file_writes_nothing(config):
    assert names(Registries()) == [FIRST_NAME]
    assert not config.exists()


def test_a_new_registry_is_a_file_with_random_digits(config, first, monkeypatch):
    registries = Registries()
    made = registries.create("CON: Visual/EPI?")
    file = Path(made.path)
    assert file.parent == config / "viewer" / "registries" and made.own and file.read_bytes() == b""
    assert registry.re.fullmatch(r"CON_Visual_EPI-[0-9a-f]{8}\.jsonl", file.name)
    assert names(Registries()) == ["CON: Visual/EPI?", FIRST_NAME]  # the next start opens it
    file.write_bytes(lines(entry("/d/x")))
    digits = iter([type("U", (), {"hex": file.stem[-8:]}), type("U", (), {"hex": "0" * 8})])
    monkeypatch.setattr(registries_module, "uuid4", lambda: next(digits))
    registries.rename(made.path, "b")
    again = registries.create("CON: Visual/EPI?")  # the same digits: the file that is there is not taken
    assert again.path.endswith("-00000000.jsonl") and paths_in(file) == ["/d/x"]


def test_a_registry_that_cannot_be_recorded_is_not_made(config, first, monkeypatch):
    def refused(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(registries_module, "change_record", refused)
    with pytest.raises(OSError):
        Registries().create("a")
    assert list((config / "viewer" / "registries").iterdir()) == []


@pytest.mark.parametrize("name", ["", "  ", "a\nb", "y" * 81])
def test_a_name_that_cannot_be_shown_is_refused_in_one_line(name):
    with pytest.raises(ValueError) as caught:
        check_name(name)
    assert "\n" not in str(caught.value)


def test_rename_and_remove(config, first, tmp_path):
    registries = Registries()
    made = registries.create("a")
    with pytest.raises(ValueError, match="already"):
        registries.create(FIRST_NAME.upper())
    assert registries.rename(made.path, "b").path == made.path and Path(made.path).is_file()
    assert registries.rename(str(first), "Mine").first
    other = tmp_path / "other.jsonl"
    other.write_bytes(lines(entry("/d/x")))
    opened = registries.open_file(other)
    registries.remove(opened.path)
    assert other.is_file()  # not made by the window
    registries.switch(made.path)
    assert registries.remove(made.path) == "" and registries.current().first and not Path(made.path).exists()
    with pytest.raises(ValueError, match="cannot be removed"):
        registries.remove(str(first))
    assert names(Registries()) == ["Mine"] and first.is_file()


@pytest.mark.parametrize("instead", [
    "a text", "a folder", pytest.param("a link", marks=unix_only), "in use", "nothing"])
def test_remove_deletes_the_file_only_while_it_is_a_registry(config, first, tmp_path, monkeypatch, instead):
    registries = Registries()
    file = Path(registries.create("a").path)
    old = lines(entry("/d/x"))
    file.write_bytes(old)
    if instead == "in use":
        monkeypatch.setattr(registry, "LOCK_WAIT", 0.3)
        with registry.file_lock(file):
            kept = registries.remove(str(file))
        assert file.read_bytes() == old
    else:
        file.unlink()
        if instead == "a text":
            file.write_bytes(b"my notes\n")
        elif instead == "a folder":
            file.mkdir()
        elif instead == "a link":
            (tmp_path / "mine.jsonl").write_bytes(old)
            file.symlink_to(tmp_path / "mine.jsonl")
        kept = registries.remove(str(file))
        assert os.path.lexists(file) == (instead != "nothing")
        if instead == "a text":
            assert file.read_bytes() == b"my notes\n"
    assert ("The file stays" in kept) == (instead != "nothing") and "\n" not in kept
    assert names(Registries()) == [FIRST_NAME]


@pytest.mark.parametrize("meanwhile", ["nothing", "another list", "a text", "in use"])
def test_remove_on_a_disk_without_locks_reads_the_file_again(config, first, monkeypatch, caplog, meanwhile):
    registries = Registries()
    file = Path(registries.create("a").path)
    old, new = lines(entry("/d/x")), {"another list": lines(entry("/d/x"), entry("/d/y")), "a text": b"my notes\n"}
    file.write_bytes(old)
    if meanwhile == "in use":  # another viewer holds the lock: this disk has them
        def taken(_fd):
            raise OSError(sorted(registry._TAKEN)[0], "in use")

        monkeypatch.setattr(registry, "_lock_fd", taken)
        monkeypatch.setattr(registry, "LOCK_WAIT", 0.2)
        monkeypatch.setattr(registries_module, "change_record", lambda change: None)  # its own lock is no matter here
    else:
        no_locks(monkeypatch)
    real, calls = registries_module.look, []

    def looked(path):
        found = real(path)
        calls.append(found.state)
        if len(calls) == 1 and meanwhile in new:
            file.write_bytes(new[meanwhile])
        return found

    monkeypatch.setattr(registries_module, "look", looked)
    with caplog.at_level("WARNING", logger="brkraw.viewer"):
        kept = registries.remove(str(file))
    said = [r for r in caplog.records if f"{file.name}: this disk has no locks" in r.getMessage()]
    assert (len(calls), len(said)) == ((0, 0) if meanwhile == "in use" else (2, 1))
    if meanwhile == "nothing":
        assert kept == "" and not file.exists()
    else:
        assert "The file stays" in kept and "\n" not in kept and file.read_bytes() == new.get(meanwhile, old)


def test_a_file_that_is_not_the_record_is_never_written_to(config, first):
    (first.parent / "datasets.json").write_bytes(b"[1]")
    other = first.with_name("a.jsonl")
    other.write_bytes(lines(entry("/d/x")))
    Registries().open_file(other)
    assert (first.parent / "datasets.json").read_bytes() == b"[1]"
    assert names(Registries()) == ["a", FIRST_NAME] and (first.parent / "datasets-2.json").is_file()


def test_the_config_folder_may_move(config, first, tmp_path, monkeypatch):
    look(first)
    made = Path(Registries().create("a").path)
    moved = tmp_path / "moved"
    config.rename(moved)
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(moved))
    assert names(Registries()) == ["a", FIRST_NAME]
    assert Registries().current().path == str(moved / made.relative_to(config))
    (moved / "viewer" / "registry.jsonl").unlink()
    assert look(moved / "viewer" / "registry.jsonl").state == AWAY


def test_two_viewers_one_after_the_other(config, first):
    one, two = Registries(), Registries()
    one.create("a")
    two.create("b")
    assert set(names(one)) == set(names(two)) == {FIRST_NAME, "a", "b"}
    assert (names(one)[0], names(two)[0]) == ("a", "b")  # each keeps its open one
    registry.unregister_paths(["/d/one"], registry_file=first)
    registry.change_registry(lambda entries: [*entries, entry("/d/three")], first)
    assert paths_in(first) == ["/d/two", "/d/three"]


# ----- E5: a folder of studies, of which some are chosen -----

@pytest.fixture
def folder(tmp_path):
    """Two study folders, one of them deeper, two archives of studies in folders of their own, and another zip."""
    root = tmp_path / "studies"
    make_study(root / "a", {1: ("FLASH", 1)})
    make_study(root / "group" / "b", {1: ("FLASH", 1), 2: ("FLASH", 1)})
    for name in ("c", "d"):
        source = make_study(tmp_path / "packed" / name, {1: ("FLASH", 1), 4: ("FLASH", 1)})
        (root / "zips" / name).mkdir(parents=True)
        with zipfile.ZipFile(root / "zips" / name / f"{name}.zip", "w") as packed:
            for file in sorted(source.rglob("*")):
                packed.write(file, Path(name) / file.relative_to(source))
    with zipfile.ZipFile(root / "letters.zip", "w") as other:
        other.writestr("x.txt", "1")
    return root


def find(folder, cancel=None):
    out = queue.Queue()
    _process_registry(RegistryRequest("j", "find", [str(folder)]), out, cancel)
    messages = [out.get(timeout=30) for _ in range(out.qsize())]
    return messages[:-1], messages[-1]


def test_studies_are_listed_first_and_read_afterward(config, folder):
    progress, result = find(folder)
    assert result.error is None and not config.exists()  # nothing is added
    found = [study for p in progress for study in p.found]
    assert sorted(s["basename"] for s in found) == ["a", "b", "c.zip", "d.zip"]
    assert all(s["size"] == Path(s["path"]).stat().st_size for s in found if s["basename"].endswith(".zip"))
    end = next(i for i, p in enumerate(progress) if p.listed)
    assert all(p.found for p in progress[:end]) and all(p.read for p in progress[end + 1:])
    read = {Path(f["path"]).name: f for p in progress for f in p.read}
    assert {n: f["num_scans"] for n, f in read.items()} == {"a": 1, "b": 2, "c.zip": 2, "d.zip": 2}
    assert {f["study"]["Subject"] for f in read.values()} == {"synthid"} and read["a"]["size"] > 0


def test_a_study_folder_is_one_study_and_an_archive_in_it_is_not_offered(config, folder):
    archive = (folder / "zips" / "c" / "c.zip").read_bytes()
    for inside in (folder / "a", folder / "a" / "1", folder / ".hidden"):
        inside.mkdir(exist_ok=True)
        (inside / "inner.zip").write_bytes(archive)
    found = [s for s in registry.find_studies(folder) if s is not None]
    assert sorted(s.name for s in found) == ["a", "b", "c.zip", "d.zip"]


def test_a_canceled_search_ends(config, folder):
    cancel = threading.Event()
    cancel.set()
    progress, _result = find(folder, cancel)
    assert progress == []


@unix_only
def test_a_link_to_a_folder_above_ends(config, folder):
    (folder / "group" / "up").symlink_to(folder)
    assert len([s for s in registry.find_studies(folder) if s is not None]) == 4


def test_an_archive_is_read_by_its_directory_and_the_subject_file(folder, monkeypatch):
    opened, real = [], zipfile.ZipFile.open

    def watched(self, name, *args, **kwargs):
        opened.append(getattr(name, "filename", name))
        return real(self, name, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "open", watched)
    fields = registry.read_fields(folder / "zips" / "c" / "c.zip")
    assert fields["num_scans"] == 2 and fields["study"]["Subject"] == "synthid" and fields["study"]["Date"]
    assert opened and set(opened) == {"c/subject"}


def test_the_fast_fields_are_those_of_the_loader(folder):
    from brkraw.apps.loader import BrukerLoader

    loader = BrukerLoader(folder / "group" / "b")
    fields = registry.read_fields(folder / "group" / "b")
    assert fields["num_scans"] == len(loader.avail)
    assert {k: v for k, v in fields["study"].items() if k != "Subject"} == registry._json_safe(loader.subject["Study"])


def test_chosen_studies_get_their_fields_later_and_nothing_else_changes(config, first, folder):
    old = entry(folder / "a", Operator="mine")
    registry.change_registry(lambda entries: [*entries, old], first)
    paths = [str(folder / "a"), str(folder / "group" / "b"), str(folder / "zips" / "c" / "c.zip")]
    known = {"path": paths[2], "study": {"Subject": "read"}, "num_scans": 2}
    assert registry.add_found([{"path": paths[0]}, {"path": paths[1]}, known], first) == 2
    listed = {e["path"]: e for e in look(first).content.entries}
    assert listed[paths[0]] == old and registry.PENDING not in listed[paths[2]]
    bare = listed[paths[1]]
    assert bare[registry.PENDING] is True and bare["basename"] == "b"
    assert registry.fill_pending(first) == 1
    after = {e["path"]: e for e in look(first).content.entries}
    filled = after.pop(paths[1])
    assert filled["num_scans"] == 2 and filled["study"]["Subject"] == "synthid" and registry.PENDING not in filled
    assert {**filled, "study": {}, "num_scans": 0, registry.PENDING: True} == bare
    assert after == {k: v for k, v in listed.items() if k != paths[1]}
    assert b"{broken\n" in first.read_bytes()


def test_a_study_that_cannot_be_read_stays_marked(config, first, tmp_path):
    registry.add_found([{"path": str(tmp_path / "gone")}], first)
    assert registry.fill_pending(first) == 0
    assert look(first).content.entries[-1][registry.PENDING] is True


def test_the_controller_adds_the_chosen_ones_and_cancels_the_search(config, first, folder):
    said, refreshed, sent, canceled = [], [], [], []

    class View:
        registry_set_status = staticmethod(said.append)
        registry_refresh = staticmethod(lambda: refreshed.append(1))
        registry_found = staticmethod(lambda message: said.append(message))

    class Worker:
        submit = staticmethod(sent.append)
        cancel_registry_find = staticmethod(lambda: canceled.append(1))

    class Ctl(RegistriesMixin):
        _view, _worker, _registry_jobs = View, Worker, {}

    ctl = Ctl()
    current = ctl.registries.current()
    ctl.registry_find_studies(folder, current)
    ctl.registry_add_found([{"path": "/n/a"}], current, str(folder))
    assert canceled and [r.action for r in sent] == ["find", "choose"] and sent[1].studies == [{"path": "/n/a"}]
    assert sent[1].paths == [str(folder)] and not sent[1].backed_up
    ctl._on_registry_progress(RegistryProgress(sent[0].job_id, found=[{"path": "/late"}]))  # of the canceled search
    ctl._on_registry_progress(RegistryProgress(sent[1].job_id, added=1))
    assert said == ["Adding...", f"Added 1 to {FIRST_NAME}."] and refreshed
    ctl.registry_fill(current)
    assert len(sent) == 2  # the worker reads them already
    ctl._on_registry_result(RegistryResult(sent[1].job_id, "choose", backed_up=True))
    ctl.registry_fill(current)
    ctl.registry_fill(current)
    assert [r.action for r in sent[2:]] == ["fill"] and sent[2].backed_up
    _process_registry(sent[1], queue.Queue())
    assert ctl.registries.current().folders == (str(folder),)


@unix_only
def test_a_worker_that_was_started_anew_makes_no_other_backup(config, first, monkeypatch):
    no_record(monkeypatch)

    def work(paths, **known):
        out = queue.Queue()
        _process_registry(RegistryRequest("j", "remove", paths, registry_file=str(first), named=True, **known), out)
        return out.get(timeout=30)

    assert work(["/d/one"]).backed_up and len(backups(first)) == 1
    next_program(monkeypatch)
    assert work(["/d/two"], backed_up=True).backed_up and len(backups(first)) == 1


# ----- E4, E7: writing -----

def test_the_first_change_keeps_a_backup_and_an_unreadable_line(config, first):
    old = first.read_bytes()
    assert registry.unregister_paths(["/d/one"], registry_file=str(first)) == 1
    backup = first.with_name(first.name + registry.BACKUP_SUFFIX)
    assert backup.read_bytes() == old
    assert b"{broken\n" in first.read_bytes() and paths_in(first) == ["/d/two"]
    registry.unregister_paths(["/d/two"], registry_file=str(first))
    assert backup.read_bytes() == old  # the copy of before the first change stays


def backups(file):
    return {p.name[len(file.name):]: p.read_bytes() for p in file.parent.glob(file.name + ".backup*")}


@pytest.mark.parametrize("record", ["written", "refused", "full disk"])
@pytest.mark.parametrize("there", ["nothing", "another file", "the same content"])
def test_the_backup_never_takes_or_changes_a_file_that_is_there(config, first, monkeypatch, record, there):
    old = first.read_bytes()
    before = {"nothing": {}, "another file": {".backup": b"mine", ".backup-2": b""},
              "the same content": {".backup": old}}[there]
    for suffix, content in before.items():
        first.with_name(first.name + suffix).write_bytes(content)
    if record == "refused":
        def refused(*_args, **_kwargs):
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr(registry, "change_record", refused)
    elif record == "full disk":  # after the copy was made
        write = registry.write_atomic

        def full(path, *args):
            if Path(path).name.startswith("datasets"):
                raise OSError(errno.ENOSPC, "No space left on device")
            write(path, *args)

        monkeypatch.setattr(registry, "write_atomic", full)

    new = {"nothing": ".backup", "another file": ".backup-3", "the same content": ".backup-2"}[there]
    expected = {**before, new: old}
    registry.unregister_paths(["/d/one"], registry_file=first)
    assert paths_in(first) == ["/d/two"] and backups(first) == expected
    for path in ("/d/three", "/d/four"):
        registry.change_registry(lambda entries: [*entries, entry(path)], first)
        assert backups(first) == expected  # one edit after the other, one backup
    next_program(monkeypatch)
    registry.unregister_paths(["/d/two"], registry_file=first)
    assert len(backups(first)) == len(expected) + (record != "written")  # after a restart one more, if not noted


@pytest.mark.parametrize("ask", ["lexists", "realpath"])
def test_a_backup_that_does_not_answer_stops_the_change(config, first, monkeypatch, ask):
    """Looking for a free name, or for the file itself: both within the limit."""
    old, release, real = first.read_bytes(), threading.Event(), getattr(os.path, ask)
    assert look(first).state == THERE

    def silent(path, *args, **kwargs):
        if sys._getframe(1).f_code.co_name in ("_new_backup", "make"):
            release.wait(60)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os.path, ask, silent)
    monkeypatch.setattr(registry, "LOOK_LIMIT", 0.5)
    try:
        with pytest.raises(registry.NoAnswer, match="not saved: its backup does not answer"):
            registry.unregister_paths(["/d/one"], registry_file=first)
        assert first.read_bytes() == old and backups(first) == {}
    finally:
        release.set()
    monkeypatch.setattr(registry, "LOOK_LIMIT", 10.0)
    registry.unregister_paths(["/d/one"], registry_file=first)
    assert backups(first) == {".backup": old}


@pytest.mark.parametrize("record", ["written", "refused"])
@pytest.mark.parametrize("content", [b"", b" \n\t\r\n"])
def test_a_first_list_without_an_entry_needs_no_backup(config, first, monkeypatch, content, record):
    first.write_bytes(content)
    if record == "refused":
        def refused(*_args, **_kwargs):
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr(registry, "change_record", refused)
    registry.change_registry(lambda entries: [*entries, entry("/d/one")], first)
    assert paths_in(first) == ["/d/one"] and backups(first) == {}


@unix_only
def test_a_backup_is_as_private_as_the_list_and_is_not_written_through_a_link(config, first, tmp_path):
    first.chmod(0o600)
    first.with_name(first.name + ".backup").symlink_to(tmp_path / "nothing")
    registry.unregister_paths(["/d/one"], registry_file=first)
    assert not (tmp_path / "nothing").exists()
    assert first.with_name(first.name + ".backup-2").stat().st_mode & 0o777 == 0o600


def test_only_the_first_registry_gets_a_backup(config, tmp_path):
    other = tmp_path / "other" / "list.jsonl"
    other.parent.mkdir()
    other.write_bytes(lines(entry("/d/one"), entry("/d/two")))
    registry.unregister_paths(["/d/one"], registry_file=other)
    assert {p.name for p in other.parent.iterdir()} == {"list.jsonl", ".list.jsonl.lock"}


def test_the_file_is_still_that_of_rc2(config, first, tmp_path):
    study = make_study(tmp_path / "study", {1: ("FLASH", 1)})
    assert registry.register_paths([study], registry_file=first) == (1, 0)
    # read as 0.6.1rc2 does: line by line, a line that is not JSON is passed over
    read = [json.loads(line) for line in first.read_text(encoding="utf-8").splitlines() if line != "{broken"]
    new = next(e for e in read if e["path"] == str(study.resolve()))
    assert [e["path"] for e in read] == ["/d/one", "/d/two", new["path"]]
    assert set(new) == set(entry("/d/one"))  # the fields of the earlier version
    assert new["study"]["Subject"] == "synthid" and new["num_scans"] == 1


def test_the_last_used_one_comes_first(config, first, monkeypatch):
    stamps = iter(f"2026-12-{day:02d}T00:00:00+00:00" for day in range(1, 29))
    monkeypatch.setattr(registries_module, "_now", lambda: next(stamps))
    registries = Registries()
    for name in ("a", "b", "c"):
        registries.create(name)
    registries.switch(next(r.path for r in registries.all() if r.name == "a"))
    registries.switch(str(first))
    assert names(registries) == [FIRST_NAME, "a", "c", "b"]


def program_env():
    """For another program that imports this package."""
    src = str(Path(registry.__file__).resolve().parents[3])
    return dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [src, os.environ.get("PYTHONPATH")])))


KILLED = """
import os, sys
from brkraw_viewer.app.services import registry
registry._replace = lambda *paths: os._exit(9)
registry.unregister_paths(["/d/one"], registry_file=sys.argv[1])
"""


def test_a_kill_between_write_and_replace_leaves_the_old_list(config, tmp_path, monkeypatch):
    file = tmp_path / "list.jsonl"
    file.write_bytes(lines(entry("/d/one"), entry("/d/two")))
    old = file.read_bytes()
    assert subprocess.run([sys.executable, "-c", KILLED, str(file)], env=program_env()).returncode == 9
    assert file.read_bytes() == old
    monkeypatch.setattr(registry, "LOCK_WAIT", 1.0)  # the system freed the lock of the killed one
    assert registry.unregister_paths(["/d/one"], registry_file=file) == 1
    assert paths_in(file) == ["/d/two"]


def test_a_full_disk_leaves_the_old_list(config, first, monkeypatch):
    old = first.read_bytes()

    def full(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(registry.os, "fsync", full)
    with pytest.raises(OSError, match="No space"):
        registry.unregister_paths(["/d/one"], registry_file=first)
    assert first.read_bytes() == old
    assert {p.name for p in first.parent.iterdir()} == {
        first.name, lock_of(first).name, lock_of(first.with_name("datasets.json")).name}


@unix_only
def test_a_shared_file_keeps_its_mode_and_its_link(config, tmp_path):
    real = tmp_path / "real.jsonl"
    real.write_bytes(lines(entry("/d/one"), entry("/d/two")))
    real.chmod(0o664)
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    registry.unregister_paths(["/d/one"], registry_file=link)
    assert link.is_symlink() and paths_in(real) == ["/d/two"] and real.stat().st_mode & 0o777 == 0o664


def test_two_viewers_adding_at_the_same_time(config, first, monkeypatch):
    """Both read their study first; neither takes back what the other added meanwhile."""
    both = threading.Barrier(2, timeout=20)

    def build(path):
        both.wait()
        return registry.RegistryEntry(path.as_posix(), path.name, {}, 1, "study", "t", "t")

    monkeypatch.setattr(registry, "build_entry", build)
    threads = [threading.Thread(target=registry.register_paths, args=([Path(p)],), kwargs={"registry_file": first})
               for p in ("/n/a", "/n/b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert set(paths_in(first)) == {"/d/one", "/d/two", "/n/a", "/n/b"}


def lock_of(file):
    return file.with_name(f".{file.name}.lock")


def in_thread(work, *args, **kwargs):
    """A started thread and the list its result, or its exception, is put in."""
    out = []

    def run():
        try:
            out.append(work(*args, **kwargs))
        except Exception as exc:
            out.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, out


HOLDER = """
import sys, time
from brkraw_viewer.app.services import registry
file, seconds = sys.argv[1], float(sys.argv[2])

def slow(entries):
    print("held", flush=True)
    time.sleep(seconds)
    return [*entries, {"path": "/n/slow"}]

registry.change_registry(slow, registry.Path(file))
"""


@contextmanager
def another_viewer(file, seconds):
    """A program that holds the lock of ``file`` for so long and then adds /n/slow to it."""
    program = subprocess.Popen([sys.executable, "-c", HOLDER, str(file), str(seconds)], env=program_env(),
                               stdout=subprocess.PIPE, text=True)
    try:
        assert program.stdout.readline().strip() == "held"
        yield program
    finally:
        program.kill()
        program.wait(20)
        program.stdout.close()


ADDER = """
import sys
from brkraw_viewer.app.services import registry
file, name = registry.Path(sys.argv[1]), sys.argv[2]
print("ready", flush=True)
sys.stdin.readline()
for i in range(50):
    entry = registry.RegistryEntry(f"/n/{name}{i}", name, {}, 1, "study", "t", "t")
    registry.change_registry(lambda entries: [*entries, entry.as_dict()], file)
"""


def test_two_programs_that_add_fifty_studies_each_lose_none(config, first):
    programs = [subprocess.Popen([sys.executable, "-c", ADDER, str(first), name], env=program_env(), text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE) for name in "ab"]
    try:
        for program in programs:
            assert program.stdout.readline().strip() == "ready"
        for program in programs:
            program.stdin.write("\n")
            program.stdin.flush()
        for program in programs:
            program.communicate(timeout=120)
    finally:
        for program in programs:
            program.kill()
    assert [program.returncode for program in programs] == [0, 0]
    found = paths_in(first)
    assert len(found) == 102 and set(found) == {"/d/one", "/d/two", *(f"/n/{n}{i}" for n in "ab" for i in range(50))}
    assert b"{broken\n" in first.read_bytes()


def test_threads_of_one_viewer_wait_for_each_other(config, first):
    """The system's lock counts for the whole program: it does not stop another thread."""
    def add(name):
        for i in range(20):
            registry.change_registry(lambda entries: [*entries, entry(f"/n/{name}{i}")], first)

    threads = [in_thread(add, name) for name in "abc"]
    for thread, _out in threads:
        thread.join(60)
    assert [out for _thread, out in threads] == [[None]] * 3
    assert len(paths_in(first)) == 62


def test_a_list_in_use_for_too_long_is_not_saved_and_says_so(config, first, monkeypatch):
    old = first.read_bytes()
    monkeypatch.setattr(registry, "LOCK_WAIT", 0.5)
    with another_viewer(first, 60):
        with pytest.raises(TimeoutError, match="not saved: in use by another viewer"):
            registry.unregister_paths(["/d/one"], registry_file=first)
    assert first.read_bytes() == old


def test_a_killed_viewer_frees_its_lock_at_once(config, first, monkeypatch):
    monkeypatch.setattr(registry, "LOCK_WAIT", 1.0)
    with another_viewer(first, 60) as program:
        program.kill()
        program.wait(20)
        assert lock_of(first).exists()
        registry.change_registry(lambda entries: [*entries, entry("/n/quick")], first)
    assert paths_in(first) == ["/d/one", "/d/two", "/n/quick"]


@pytest.mark.parametrize("code", ["ENOLCK", "ENOTSUP", "EINVAL"])
def test_a_folder_without_locks_is_saved_and_said_once(config, first, monkeypatch, caplog, code):
    def none(_fd):
        raise OSError(getattr(errno, code), "no locks")

    monkeypatch.setattr(registry, "_lock_fd", none)
    monkeypatch.setattr(registry, "_unlocked", set())
    with caplog.at_level("WARNING", logger="brkraw.viewer"):
        for path in ("/n/a", "/n/b"):
            registry.change_registry(lambda entries: [*entries, entry(path)], first)
    assert paths_in(first) == ["/d/one", "/d/two", "/n/a", "/n/b"]
    assert len([r for r in caplog.records if f"{first.name}: this disk has no locks" in r.getMessage()]) == 1


def test_without_locks_a_change_is_made_anew_on_what_another_viewer_wrote(config, first, monkeypatch):
    no_locks(monkeypatch)
    new_entry, calls = registry._new_entry, []

    def meanwhile(*args):
        calls.append(1)
        if len(calls) == 1:  # another viewer writes after this one has read the list
            with open(first, "ab") as stream:
                stream.write(lines(entry("/n/other")))
        return new_entry(*args)

    monkeypatch.setattr(registry, "_new_entry", meanwhile)
    assert registry.add_found([{"path": "/n/mine"}], first) == 1 and len(calls) == 2
    assert paths_in(first) == ["/d/one", "/d/two", "/n/other", "/n/mine"] and b"{broken\n" in first.read_bytes()


def test_without_locks_a_list_that_always_changes_is_not_saved(config, first, monkeypatch):
    no_locks(monkeypatch)
    count = iter(range(1000))

    def change(entries):
        with open(first, "ab") as stream:
            stream.write(lines(entry(f"/n/other{next(count)}")))
        return [*entries, entry("/n/mine")]

    with pytest.raises(TimeoutError, match="in use by another viewer"):
        registry.change_registry(change, first)
    assert "/n/mine" not in paths_in(first) and paths_in(first)[:3] == ["/d/one", "/d/two", "/n/other0"]


def test_without_locks_the_record_keeps_what_another_viewer_wrote(config, first, monkeypatch):
    Registries().create("a")
    no_locks(monkeypatch)
    record, calls = config / "viewer" / "datasets.json", []

    def change(doc):
        calls.append(1)
        if len(calls) == 1:
            other = json.loads(record.read_bytes())
            other["registries"][0]["name"] = "b"
            record.write_text(json.dumps(other), encoding="utf-8")
        doc["first"]["name"] = "Mine"

    registry.change_record(change)
    assert set(names(Registries())) == {"b", "Mine"} and len(calls) == 2


@unix_only
def test_who_may_change_a_shared_list_may_lock_it(config, tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o775)
    file = shared / "list.jsonl"
    file.write_bytes(lines(entry("/d/one")))
    before = os.umask(0o077)
    try:
        registry.unregister_paths(["/d/one"], registry_file=file)
    finally:
        os.umask(before)
    assert lock_of(file).stat().st_mode & 0o666 == 0o664


def test_search_needs_every_word_in_any_field():
    text = registry.search_text(entry("/lab/Archive/rat07_rest", Subject="R-Seven", Operator="Kim",
                                      InstanceUID="2.16.840.1234567"))

    def found(query):
        return registry.matches(text, registry.search_words(query))

    assert found("") and found("RAT07 kim") and found("seven archive") and found("2.16.840.1234567")
    assert found("234567") and found("840 kim")  # the UID like every other field, however short the word
    assert not found("rat07 lee") and not found("99")
