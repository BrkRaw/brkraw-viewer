"""Handing over registries without a display or access to the studies."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from brkraw_viewer.app.services import registry, registry_files
from brkraw_viewer.app.services.registries import Registries
from brkraw_viewer.app.services.registry_files import copy_studies, export, import_file, save_as
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV, registries_record_path


ONE = {"path": "/gone/one", "study": {"Subject": "Mouse", "date": "2026-01-02"}, "num_scans": 4,
       "added_at": "then", "other": [1, 2]}
TWO = {"path": r"D:\studies\two.zip", "kind": "archive", "pending": True, "study": {}}


def lines(*entries):
    return b"".join(json.dumps(e).encode() + b"\n" for e in entries)


@pytest.fixture
def lists(tmp_path, monkeypatch):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv(REGISTRY_PATH_ENV, raising=False)
    return Registries()


@pytest.fixture
def source(lists):
    made = lists.create("Original")
    Path(made.path).write_bytes(lines(ONE) + b"{broken\n" + lines(TWO))
    return made


def test_save_as_records_the_copy_without_opening_it(lists, source):
    old = Path(source.path).read_bytes()
    saved = save_as(lists, source, "  Lab  ")
    assert saved.name == "Lab" and saved.own and not saved.last_used
    assert Path(saved.path).parent == lists.folder and Path(saved.path).suffix == ".jsonl"
    assert Path(saved.path).read_bytes() == lines(ONE, TWO)
    assert Path(source.path).read_bytes() == old
    assert lists.current() == Registries().current() == source
    assert Registries().find(saved.path) == saved
    with pytest.raises(ValueError, match="already"):
        save_as(lists, source, "LAB")
    assert set(lists.folder.iterdir()) == {Path(source.path), Path(saved.path)}


def test_second_opener_waits_for_the_new_list_to_be_recorded(lists, source, monkeypatch):
    write, lock = registry_files._write, registry.file_lock
    record = registries_record_path()
    written, waiting, finish = threading.Event(), threading.Event(), threading.Event()
    held = threading.Event()

    @contextmanager
    def observe(path, **kwargs):
        assert path == record
        if written.is_set():
            waiting.set()
        with lock(path, **kwargs) as locked:
            held.set()
            try:
                yield locked
            finally:
                held.clear()

    def pause(path, data):
        write(path, data)
        written.set()
        assert finish.wait(10)

    monkeypatch.setattr(registry, "file_lock", observe)
    monkeypatch.setattr(registry_files, "_write", pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        saving = pool.submit(save_as, lists, source, "Lab")
        try:
            assert written.wait(5) and held.is_set()
            [file] = lists.folder.glob("Lab-*.jsonl")
            opening = pool.submit(Registries().open_file, file)
            assert waiting.wait(5) and not opening.done()
        finally:
            finish.set()
        saved, opened = saving.result(), opening.result()

    assert opened.path == saved.path and opened.name == saved.name == "Lab" and opened.own
    assert file.read_bytes() == lines(ONE, TWO)
    recorded = [r["path"] for r in registry.read_record().doc["registries"]]
    assert recorded.count(registry.stored_path(file)) == 1


def test_copy_adds_each_selected_study_once_and_keeps_the_target_entry(lists, source):
    target = lists.create("Target")
    kept = {"path": ONE["path"], "study": {"Subject": "Keep me"}}
    file = Path(target.path)
    file.write_bytes(lines(kept) + b"bad line\n")
    original = Path(source.path).read_bytes()
    paths = [TWO["path"], ONE["path"], TWO["path"], "/missing"]
    assert copy_studies(lists, source, paths, target) == (1, 1)
    assert file.read_bytes() == lines(kept, TWO) + b"bad line\n"
    assert copy_studies(lists, source.path, paths, file) == (0, 2)
    assert file.read_bytes() == lines(kept, TWO) + b"bad line\n"
    assert Path(source.path).read_bytes() == original


def test_copy_matches_windows_paths_and_keeps_the_stored_spelling(lists, source):
    first = {"path": r"D:\new\two", "study": {"Subject": "Original"}}
    alias = {"path": "d:/new/TWO"}
    Path(source.path).write_bytes(lines(first, alias))
    target = Path(lists.create("Target").path)

    assert copy_studies(lists, source, [alias["path"]], target) == (1, 0)
    assert target.read_bytes() == lines(first)

    kept = {**alias, "study": {"Subject": "Keep me"}}
    target.write_bytes(lines(kept))
    assert copy_studies(lists, source, [first["path"], alias["path"]], target) == (0, 1)
    assert target.read_bytes() == lines(kept)


def test_copy_to_a_new_name_only_takes_the_selection(lists, source):
    assert copy_studies(lists, source, [TWO["path"]], "Subset") == (1, 0)
    [target] = [r for r in Registries().all() if r.name == "Subset"]
    assert target.own and Path(target.path).read_bytes() == lines(TWO)
    assert lists.current() == source


def test_copy_to_a_new_name_that_matches_a_listed_file(lists, source, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    file = Path("Lab")
    file.write_bytes(lines(ONE))
    lists.rename(lists.open_file(file).path, "Existing")

    assert copy_studies(lists, source, [TWO["path"]], "Lab") == (1, 0)
    assert file.read_bytes() == lines(ONE)
    [target] = [r for r in Registries().all() if r.name == "Lab"]
    assert target.own and Path(target.path).read_bytes() == lines(TWO)


@pytest.mark.parametrize("state", [registry.NEW, registry.AWAY])
def test_copy_to_an_existing_registry_requires_there(lists, source, state):
    target = next(r for r in lists.all() if r.first)
    if state == registry.AWAY:
        target = lists.create("Away")
        Path(target.path).unlink()
    with pytest.raises(registry.RegistryUnusable) as error:
        copy_studies(lists, source, [ONE["path"]], target)
    assert error.value.look.state == state and not Path(target.path).exists()


@pytest.mark.parametrize("side", ["source", "destination"])
@pytest.mark.parametrize("state", [registry.AWAY, registry.REFUSED])
def test_copy_keeps_the_path_and_shows_one_line(lists, source, tmp_path, monkeypatch, side, state):
    broken = tmp_path / "bro\u2028ken.jsonl"
    broken.write_bytes(lines(TWO))
    if state == registry.AWAY:
        lists.open_file(broken)
    read = registry._read_file

    def fail(path):
        if path == str(broken):
            raise OSError("disk\r\nerror")
        return read(path)

    monkeypatch.setattr(registry, "_read_file", fail)
    src, dst = (broken, Path(source.path)) if side == "source" else (source, broken)
    before = dst.read_bytes()
    with pytest.raises(registry.RegistryUnusable) as error:
        copy_studies(lists, src, [TWO["path"] if side == "source" else ONE["path"]], dst)

    found = error.value.look
    assert found.state == state and found.path == str(broken) and found.reason == "disk\r\nerror"
    assert str(error.value) == found.line and len(found.line.splitlines()) == 1
    assert r"bro\u2028ken.jsonl" in found.line and r"disk\r\nerror" in found.line
    assert dst.read_bytes() == before


@pytest.mark.parametrize("hard_links", [True, False])
def test_export_is_one_file_of_study_entries(source, tmp_path, monkeypatch, hard_links):
    def unsupported(part, destination):
        raise OSError("No hard links")

    if not hard_links:
        monkeypatch.setattr(os, "link", unsupported)
    folder = tmp_path / "share"
    folder.mkdir()
    file = folder / "handover.jsonl"
    export(source, file)
    assert list(folder.iterdir()) == [file]
    assert file.read_bytes() == lines(ONE, TWO)


def test_failed_export_leaves_no_partial_file(source, tmp_path, monkeypatch):
    def full(fd):
        raise OSError("full disk")

    folder = tmp_path / "share"
    folder.mkdir()
    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match="full disk"):
        export(source, folder / "handover.jsonl")
    assert not list(folder.iterdir())


@pytest.mark.parametrize("kind", [
    "file", "folder",
    pytest.param("symlink", marks=pytest.mark.skipif(os.name == "nt", reason="Unix links")),
    pytest.param("dangling", marks=pytest.mark.skipif(os.name == "nt", reason="Unix links")),
])
def test_export_refuses_an_existing_name(source, tmp_path, kind):
    file = tmp_path / "handover.jsonl"
    target = tmp_path / "target.jsonl"
    if kind == "file":
        file.write_bytes(lines(TWO))
    elif kind == "folder":
        file.mkdir()
    else:
        if kind == "symlink":
            target.write_bytes(lines(TWO))
        file.symlink_to(target)

    before = set(tmp_path.iterdir())
    with pytest.raises(ValueError) as error:
        export(source, file)
    assert str(error.value) == "Not saved: handover.jsonl exists. Choose a new name."
    assert set(tmp_path.iterdir()) == before
    if kind == "file":
        assert file.read_bytes() == lines(TWO)
    elif kind == "folder":
        assert file.is_dir() and not list(file.iterdir())
    else:
        assert file.is_symlink() and file.readlink() == target
        if kind == "symlink":
            assert target.read_bytes() == lines(TWO)
        else:
            assert not target.exists()


@pytest.mark.parametrize("reserved_by", ["listed", "configured", "seen"])
def test_export_refuses_a_missing_registry_path(source, tmp_path, monkeypatch, reserved_by):
    file = Path(source.path).with_name("hand\u2028over.jsonl")
    if reserved_by == "configured":
        settings = tmp_path / "config" / "config.yaml"
        settings.write_text(f"viewer:\n  registry:\n    path: {json.dumps(str(file))}\n", encoding="utf-8")
        assert registry.read_record().first == str(file)
    else:
        file.write_bytes(lines(TWO))
        if reserved_by == "listed":
            Registries().open_file(file)
            Registries().switch(source.path)
        else:
            monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
            assert registry.look(file).state == registry.THERE
            monkeypatch.delenv(REGISTRY_PATH_ENV)
            monkeypatch.setattr(registry, "_seen_here", set())
        file.unlink()

    before = registries_record_path().read_bytes()
    monkeypatch.setattr(registry, "_write_exclusive", lambda path, data: pytest.fail(f"Wrote {path}"))
    with pytest.raises(ValueError, match="reserved") as error:
        export(source, file.parent / ".." / file.parent.name / file.name)
    assert len(str(error.value).splitlines()) == 1
    assert not file.exists() and registries_record_path().read_bytes() == before


def test_export_checks_the_record_after_waiting_for_the_lock(source, tmp_path, monkeypatch):
    file = tmp_path / "handover.jsonl"
    lock = registry.file_lock

    @contextmanager
    def other_viewer_first(path, **kwargs):
        assert path == registries_record_path()
        monkeypatch.setattr(registry, "file_lock", lock)
        file.write_bytes(lines(TWO))
        Registries().open_file(file)
        file.unlink()
        with lock(path, **kwargs) as locked:
            yield locked

    monkeypatch.setattr(registry, "file_lock", other_viewer_first)
    with pytest.raises(ValueError, match="reserved"):
        export(source, file)
    assert not file.exists() and Registries().find(str(file)).path == str(file)


@pytest.mark.parametrize("hard_links", [True, False])
def test_export_leaves_a_name_claimed_by_another_viewer(source, tmp_path, monkeypatch, hard_links):
    file = tmp_path / "handover.jsonl"
    link, lock = os.link, registry.file_lock
    held, waiting = threading.Event(), threading.Event()

    @contextmanager
    def observe(path, **kwargs):
        assert path == registries_record_path()
        if file.exists():
            waiting.set()
        with lock(path, **kwargs) as locked:
            held.set()
            try:
                yield locked
            finally:
                held.clear()

    def meanwhile(part, destination):
        nonlocal opening
        assert held.is_set()
        file.write_bytes(lines(TWO))
        opening = pool.submit(Registries().open_file, file)
        assert waiting.wait(5) and not opening.done()
        if not hard_links:
            raise OSError("No hard links")
        link(part, destination)

    monkeypatch.setattr(os, "link", meanwhile)
    monkeypatch.setattr(registry, "file_lock", observe)
    opening = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(ValueError) as error:
            export(source, file)
        assert opening.result().path == str(file)
    assert str(error.value) == "Not saved: handover.jsonl exists. Choose a new name."
    assert file.read_bytes() == lines(TWO)
    assert Registries().find(str(file)).path == str(file)


def test_import_counts_bad_lines_and_finds_a_free_name_without_asking_a_study(lists, tmp_path, monkeypatch):
    current = lists.create("Lab")
    file = tmp_path / "lab.jsonl"
    data = b"\xef\xbb\xbf" + lines(ONE) + b"\n\xff\nbroken\n" + lines([], {}, {"path": ""}, TWO)
    file.write_bytes(data)
    stat = os.stat

    def no_study(path, *args, **kwargs):
        assert str(path) not in (ONE["path"], TWO["path"])
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", no_study)
    monkeypatch.setattr(registry, "read_fields", lambda path: pytest.fail(f"Read {path}"))
    made, count = import_file(lists, file)
    assert count == 5 and made.name == "lab 2"
    assert Path(made.path).parent == lists.folder and made.own
    assert Path(made.path).read_bytes() == lines(ONE, TWO) and file.read_bytes() == data
    assert Registries().find(made.path) == made and lists.current() == current
    named, _ = import_file(lists, file, "Project")
    assert named.name == "Project"


@pytest.mark.parametrize("data", [b"", b"\n \n", b"broken\n[]\n{}\n", lines({"path": " "})])
def test_import_with_no_readable_study_makes_nothing(lists, tmp_path, data):
    file = tmp_path / "empty.jsonl"
    file.write_bytes(data)
    with pytest.raises((ValueError, registry.RegistryUnusable)) as error:
        import_file(lists, file)
    assert len(str(error.value).splitlines()) == 1
    assert list(tmp_path.iterdir()) == [file] and file.read_bytes() == data


@pytest.mark.skipif(os.name == "nt", reason="Newline in a Unix filename")
def test_refused_import_escapes_the_filename_and_makes_nothing(lists, tmp_path):
    file = tmp_path / "bro\nken.jsonl"
    file.write_bytes(b"not a registry\n")

    with pytest.raises(registry.RegistryUnusable) as error:
        import_file(lists, file)

    assert error.value.look.state == registry.REFUSED and error.value.look.path == str(file)
    assert len(str(error.value).splitlines()) == 1
    assert str(file).replace("\n", r"\n") in str(error.value)
    assert set(tmp_path.rglob("*")) == {file} and file.read_bytes() == b"not a registry\n"


def test_refused_import_of_empty_configured_file_leaves_no_record_or_lock(lists, tmp_path):
    file = tmp_path / "empty.jsonl"
    file.write_bytes(b"")
    settings = tmp_path / "config" / "config.yaml"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(f"viewer:\n  registry:\n    path: {json.dumps(str(file))}\n", encoding="utf-8")
    before = registry.read_record()
    assert before.first == str(file) and not registries_record_path().exists()
    contents = set(tmp_path.rglob("*"))

    with pytest.raises(ValueError) as error:
        import_file(lists, file)

    assert len(str(error.value).splitlines()) == 1
    assert file.read_bytes() == b"" and not registry.seen_here(file)
    assert set(tmp_path.rglob("*")) == contents
    assert registry.read_record() == before


@pytest.mark.parametrize("operation", ["save", "copy", "export", "import"])
@pytest.mark.parametrize("filename", [
    "original.jsonl",
    pytest.param("orig\ninal.jsonl", marks=pytest.mark.skipif(os.name == "nt", reason="Newline in a Unix filename")),
])
def test_an_away_source_gives_one_line_and_no_file(lists, tmp_path, operation, filename):
    file = tmp_path / filename
    file.write_bytes(lines(ONE))
    source = lists.open_file(file)
    file.unlink()
    before = set(tmp_path.rglob("*"))
    with pytest.raises(registry.RegistryUnusable) as error:
        if operation == "save":
            save_as(lists, source, "Save")
        elif operation == "copy":
            copy_studies(lists, source, [ONE["path"]], "Copy")
        elif operation == "export":
            export(source, tmp_path / "out.jsonl")
        else:
            import_file(lists, source.path)
    assert error.value.look.state == registry.AWAY and error.value.look.path == str(file)
    assert len(str(error.value).splitlines()) == 1
    assert str(file).replace("\n", r"\n") in str(error.value)
    assert set(tmp_path.rglob("*")) == before and lists.current() == source


def test_new_list_does_not_take_a_file_that_appeared_after_look(lists, source, monkeypatch):
    look, appeared = registry.look, []

    def race(path, *args):
        found = look(path, *args)
        if found.state == registry.NEW and not appeared:
            appeared.append(Path(path))
            Path(path).write_bytes(b"someone else's file")
        return found

    monkeypatch.setattr(registry, "look", race)
    made = save_as(lists, source, "New")
    assert appeared[0].read_bytes() == b"someone else's file"
    assert Path(made.path).read_bytes() == lines(ONE, TWO)


@pytest.mark.parametrize("failure", ["list", "record"])
def test_unfinished_copy_is_not_recorded_or_left_behind(lists, source, monkeypatch, failure):
    replace, lock = registry._replace, registry.file_lock
    before = registries_record_path().read_bytes()
    at_unlock = []

    @contextmanager
    def observe(path, **kwargs):
        with lock(path, **kwargs) as locked:
            try:
                yield locked
            finally:
                at_unlock.append(list(lists.folder.iterdir()))

    def full(part, target):
        if (target.suffix == ".jsonl") == (failure == "list"):
            raise OSError("full disk")
        replace(part, target)

    monkeypatch.setattr(registry, "_replace", full)
    monkeypatch.setattr(registry, "file_lock", observe)
    with pytest.raises(OSError, match="full disk"):
        save_as(lists, source, "New")
    assert at_unlock == [[Path(source.path)]]
    assert list(lists.folder.iterdir()) == [Path(source.path)]
    assert registries_record_path().read_bytes() == before


KILLED = """
import os, sys
from brkraw_viewer.app.services import registry
from brkraw_viewer.app.services.registries import Registries
from brkraw_viewer.app.services.registry_files import copy_studies
lists = Registries()
source, target = sys.argv[1:]
registry._replace = lambda part, path: os._exit(9)
copy_studies(lists, source, ["/gone/one"], lists.find(target))
"""


def test_kill_between_write_and_replace_leaves_the_old_file(lists, source):
    target = Path(lists.create("Target").path)
    target.write_bytes(lines(TWO))
    src = str(Path(registry_files.__file__).resolve().parents[3])
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [src, os.environ.get("PYTHONPATH")])))
    result = subprocess.run([sys.executable, "-c", KILLED, source.path, str(target)], env=env)
    assert result.returncode == 9
    assert target.read_bytes() == lines(TWO)
