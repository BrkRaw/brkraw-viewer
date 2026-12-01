"""Headless tests for app/services/registry.py (the study registry file and its helpers)."""

from __future__ import annotations

import datetime as dt
import json
import zipfile
from pathlib import Path


from brkraw_viewer.app.services import registry


def _entry(path: str, **extra):
    base = {"path": path, "basename": Path(path).name, "study": {}, "num_scans": 1, "kind": "study",
            "added_at": "t0", "last_seen": "t0"}
    base.update(extra)
    return base


def _reg(tmp_path):
    return tmp_path / "reg" / "registry.jsonl"


def test_load_registry_missing_file_is_empty(tmp_path):
    assert registry.load_registry(registry_file=_reg(tmp_path)) == []


def test_write_then_load_round_trip_creates_the_parent_folder(tmp_path):
    reg = _reg(tmp_path)
    entries = [_entry("/a"), _entry("/b")]
    registry.write_registry(entries, registry_file=reg)
    assert reg.is_file()
    assert registry.load_registry(registry_file=reg) == entries


def test_write_empty_registry_leaves_an_empty_file(tmp_path):
    reg = _reg(tmp_path)
    registry.write_registry([], registry_file=reg)
    assert reg.read_text() == ""
    assert registry.registry_status(registry_file=reg) == {"count": 0, "entries": []}


def test_load_registry_skips_blank_invalid_and_non_dict_lines(tmp_path):
    reg = _reg(tmp_path)
    reg.parent.mkdir(parents=True)
    reg.write_text("\n".join([json.dumps(_entry("/a")), "", "{not json", json.dumps([1, 2]), json.dumps(_entry("/b"))]))
    assert [e["path"] for e in registry.load_registry(registry_file=reg)] == ["/a", "/b"]


def test_json_safe_converts_dates_and_unknown_types():
    out = registry._json_safe({"d": dt.date(2026, 1, 2), "t": dt.datetime(2026, 1, 2, 3, 4), "p": Path("x"),
                               "n": None, "l": (1, "a"), 5: True})
    assert out == {"d": "2026-01-02", "t": "2026-01-02", "p": "x", "n": None, "l": [1, "a"], "5": True}
    json.dumps(out)


def test_as_dict_is_json_safe():
    e = registry.RegistryEntry("/p", "p", {"when": dt.date(2026, 3, 4)}, 2, "study", "a", "b")
    assert e.as_dict()["study"] == {"when": "2026-03-04"}


def test_normalize_path_resolves_and_keeps_missing_paths(tmp_path):
    real = tmp_path / "s"
    real.mkdir()
    assert registry.normalize_path(tmp_path / "s" / ".." / "s") == str(real.resolve())
    assert registry.normalize_path(tmp_path / "missing") == str((tmp_path / "missing").resolve())


def test_is_archive_needs_a_real_zip_file(tmp_path):
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("x", "1")
    plain = tmp_path / "b.zip"
    plain.write_text("not a zip")
    assert registry._is_archive(z)
    assert not registry._is_archive(plain)
    assert not registry._is_archive(tmp_path)
    assert not registry._is_archive(tmp_path / "none")


def test_merge_entries_adds_new_and_keeps_the_first_added_at():
    old = registry.RegistryEntry("/a", "a", {"k": 1}, 1, "study", "first", "first")
    new = registry.RegistryEntry("/a", "a", {"k": 2}, 5, "study", "second", "second")
    other = registry.RegistryEntry("/b", "b", {}, 1, "study", "second", "second")
    existing = {"/a": old.as_dict()}
    merged, added = registry._merge_entries(existing, [new, other])
    assert added == 1
    assert merged["/a"]["added_at"] == "first"
    assert merged["/a"]["last_seen"] == "second" and merged["/a"]["num_scans"] == 5
    assert merged["/b"]["added_at"] == "second"


def test_register_paths_counts_added_and_skipped(tmp_path, monkeypatch):
    reg = _reg(tmp_path)

    def fake_build(path):
        if path.name == "bad":
            raise RuntimeError("no study")
        return registry.RegistryEntry(str(path), path.name, {}, 1, "study", "t", "t")

    monkeypatch.setattr(registry, "build_entry", fake_build)
    added, skipped = registry.register_paths([Path("/x/one"), Path("/x/bad"), Path("/x/two")], registry_file=reg)
    assert (added, skipped) == (2, 1)
    assert sorted(e["basename"] for e in registry.load_registry(registry_file=reg)) == ["one", "two"]
    # registering the same study again adds nothing
    assert registry.register_paths([Path("/x/one")], registry_file=reg) == (0, 0)
    assert len(registry.load_registry(registry_file=reg)) == 2


def test_unregister_paths_removes_only_known_entries(tmp_path):
    reg = _reg(tmp_path)
    keep, drop = tmp_path / "keep", tmp_path / "drop"
    registry.write_registry([_entry(registry.normalize_path(keep)), _entry(registry.normalize_path(drop))],
                            registry_file=reg)
    assert registry.unregister_paths([drop, tmp_path / "never"], registry_file=reg) == 1
    left = registry.load_registry(registry_file=reg)
    assert [e["path"] for e in left] == [registry.normalize_path(keep)]


def test_resolve_entry_value_direct_study_and_missing():
    entry = {"path": "/a", "study": {"Subject": "s1"}}
    assert registry.resolve_entry_value(entry, "path") == "/a"
    assert registry.resolve_entry_value(entry, "Study.Subject") == "s1"
    assert registry.resolve_entry_value(entry, "Study.Missing") is None
    assert registry.resolve_entry_value(entry, "nothing") is None
    assert registry.resolve_entry_value({"study": "not a dict"}, "Study.Subject") is None


def test_discover_dataset_paths_finds_archives_and_skips_hidden(tmp_path, monkeypatch):
    z = tmp_path / "sub" / "a.zip"
    z.parent.mkdir()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("x", "1")
    hidden = tmp_path / ".hid" / "b.zip"
    hidden.parent.mkdir()
    with zipfile.ZipFile(hidden, "w") as f:
        f.writestr("x", "1")
    monkeypatch.setattr(registry, "_discover_study_paths", lambda p: [])
    assert registry._discover_dataset_paths(z) == [z]
    assert registry._discover_dataset_paths(tmp_path) == [z]
    assert registry._discover_dataset_paths(tmp_path / "missing") == []


def test_scan_registry_counts_a_failing_path_as_skipped(tmp_path, monkeypatch):
    reg = _reg(tmp_path)

    def fake_discover(path):
        if path.name == "boom":
            raise OSError("unreadable")
        return [path / "study"]

    monkeypatch.setattr(registry, "_discover_dataset_paths", fake_discover)
    monkeypatch.setattr(registry, "build_entry",
                        lambda p: registry.RegistryEntry(str(p), p.name, {}, 1, "study", "t", "t"))
    assert registry.scan_registry([Path("/r/ok"), Path("/r/boom")], registry_file=reg) == (1, 1)
