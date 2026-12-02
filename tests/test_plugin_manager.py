from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from brkraw_viewer.app.services import plugins as p

CAT = {
    "schema_version": 1,
    "plugins": [
        {"name": "x", "pypi": "x-pkg", "kinds": ["cli"], "index": "testpypi", "prerelease": True},
        {"name": "y"},
        {"nope": 1},
    ],
}


def test_parse_catalog():
    e = p.parse_catalog(json.dumps(CAT))
    assert [x.name for x in e] == ["x", "y"]
    assert e[0].index == "testpypi" and e[0].prerelease and e[0].pypi == "x-pkg"
    assert e[1].pypi == "y" and e[1].index == "pypi"
    with pytest.raises(ValueError):
        p.parse_catalog({"schema_version": 2, "plugins": []})


def test_catalog_fallback_on_error():
    def boom(_u):
        raise OSError("offline")

    _entries, src = p.load_catalog("http://x", fetch=boom)
    assert src in ("bundled", "none")
    entries, src = p.load_catalog("http://x", fetch=lambda u: json.dumps(CAT))
    assert src == "http://x" and len(entries) == 2
    _entries, src = p.load_catalog("http://x", fetch=lambda u: "not json")
    assert src in ("bundled", "none")


def test_bundled_catalog_names():
    try:
        names = {e.name for e in p.load_bundled_catalog()}
    except (FileNotFoundError, ModuleNotFoundError):
        pytest.skip("package data not installed")
    assert {"brkraw-fmri", "brkraw-backup", "brkraw-dti", "brkraw-mrs", "brkraw-bids"} <= names


def _dist(name, version, eps):
    return SimpleNamespace(
        metadata={"Name": name},
        version=version,
        entry_points=[SimpleNamespace(group=g, name=n) for g, n in eps],
    )


def test_discover_installed_and_status():
    dists = [
        _dist("brkraw-fmri", "0.1", [("brkraw.viewer.hook", "fmri"), ("brkraw.cli", "fmri")]),
        _dist("other", "1", [("console_scripts", "o")]),
        _dist("brkraw-viewer", "0.3", [("brkraw.cli", "viewer")]),
    ]
    inst = p.discover_installed(dists)
    assert len(inst) == 1
    assert inst[0].kinds == ["viewer-extension", "cli"] and inst[0].entry_points == ["fmri", "fmri"]
    entry = p.CatalogEntry(name="brkraw-fmri", pypi="brkraw_fmri")
    assert p.entry_status(entry, inst) == "installed 0.1"
    assert p.entry_status(entry, inst, latest="0.2") == "update available"
    assert p.entry_status(p.CatalogEntry(name="z", pypi="z"), inst) == ""


def _which_uv(_n):
    return "/bin/uv"


def _which_none(_n):
    return None


def test_commands_uv_and_pip():
    assert p.build_command("install", "a", python="/py", which=_which_uv) == [
        "/bin/uv", "pip", "install", "--python", "/py", "a"]
    assert p.build_command("install", "a", python="/py", which=_which_none) == [
        "/py", "-m", "pip", "install", "a"]
    assert p.build_command("remove", "a", python="/py", which=_which_uv) == [
        "/bin/uv", "pip", "uninstall", "--python", "/py", "a"]
    assert p.build_command("remove", "a", python="/py", which=_which_none) == [
        "/py", "-m", "pip", "uninstall", "-y", "a"]


def test_commands_testpypi_prerelease():
    c = p.build_command("update", "a", index="testpypi", prerelease=True, python="/py", which=_which_uv)
    assert "--upgrade" in c and "--prerelease" in c and "allow" in c
    assert c[c.index("--index-url") + 1] == "https://pypi.org/simple/"
    assert c[c.index("--extra-index-url") + 1] == "https://test.pypi.org/simple/"
    assert p.TESTPYPI_ARGS == (
        "--index-url", "https://pypi.org/simple/", "--extra-index-url", "https://test.pypi.org/simple/")
    assert c[-1] == "a"
    c = p.build_command("install", "a", index="testpypi", prerelease=True, python="/py", which=_which_none)
    assert "--pre" in c and "--prerelease" not in c
    with pytest.raises(ValueError):
        p.build_command("bogus", "a")


def _wait(thread):
    thread.join(5)
    assert not thread.is_alive()


def test_confirmation_and_runner():
    calls = []

    def runner(cmd, emit):
        calls.append(list(cmd))
        emit("hello")
        return 0

    shown = []
    done = []

    def deny(text):
        shown.append(text)
        return False

    assert p.run_action(["a", "b c"], deny, print, lambda *a: done.append(a), runner) is None
    assert shown == ["a 'b c'"] and not calls
    t = p.run_action(["a"], lambda t: True, lambda line: None, lambda c, ls: done.append((c, ls)), runner)
    _wait(t)
    assert calls == [["a"]] and done == [(0, ["hello"])]


def test_runner_exception_reported():
    def runner(cmd, emit):
        raise RuntimeError("bad")

    done = []
    _wait(p.run_in_thread(["a"], lambda line: None, lambda c, ls: done.append((c, ls)), runner))
    assert done == [(1, ["bad"])]


def test_status_messages():
    assert p.status_message("install", "x", 0, [], viewer_extension=True) == "Installed x."
    assert p.status_message("remove", "x", 0, [], viewer_extension=True) == "Removed x."
    assert p.status_message("update", "x", 0, []) == "Updated x."
    msg = p.status_message("install", "x", 2, [f"l{i}" for i in range(20)])
    assert "failed (exit 2)" in msg and "l19" in msg and "l5" not in msg


def test_bundled_catalog_has_niseg():
    try:
        entries = {e.name: e for e in p.load_bundled_catalog()}
    except (FileNotFoundError, ModuleNotFoundError):
        pytest.skip("package data not installed")
    e = entries["niseg"]
    assert e.pypi == "niseg" and e.kinds == ["companion"] and e.brkraw == ">=0.6"
    assert e.index == "pypi" and e.prerelease is False
    assert list(entries).index("niseg") == list(entries).index("brkraw-fmri") + 1


def test_discover_installed_catalog_package_without_entry_points():
    cat = [p.CatalogEntry(name="niseg", pypi="niseg", kinds=["companion"])]
    dists = [
        _dist("niseg", "0.1", []),
        _dist("unrelated", "1", []),
        _dist("brkraw-fmri", "0.1", [("brkraw.cli", "fmri")]),
    ]
    inst = {x.name: x for x in p.discover_installed(dists, catalog=cat)}
    assert set(inst) == {"niseg", "brkraw-fmri"}
    assert inst["niseg"].kinds == ["companion"] and inst["niseg"].entry_points == []
    assert inst["brkraw-fmri"].kinds == ["cli"]
    assert p.entry_status(cat[0], list(inst.values())) == "installed 0.1"
    assert [x.name for x in p.discover_installed([_dist("unrelated", "1", [])], catalog=cat)] == []


def test_find_uv_env_used_in_command(monkeypatch):
    monkeypatch.setenv("BRKRAW_UV", "/opt/x/uv")
    monkeypatch.setattr(p.os.path, "isfile", lambda q: q == "/opt/x/uv")
    assert p.build_command("install", "a", python="/py", which=_which_uv)[:2] == ["/opt/x/uv", "pip"]


def test_find_uv_path_fallback(monkeypatch):
    monkeypatch.delenv("BRKRAW_UV", raising=False)
    assert p.find_uv(which=_which_uv, env={}, exists=lambda q: False) == "/bin/uv"


def test_find_uv_windows_and_macos():
    env = {"LOCALAPPDATA": "C:\\Users\\u\\AppData\\Local"}
    want = "C:\\Users\\u\\AppData\\Local\\BrkRaw\\uv.exe"
    assert p.find_uv(which=_which_none, env=env, platform="win32", exists=lambda q: q == want,
                     executable="C:\\x\\python.exe") == want
    mac = "/Users/u/Library/Application Support/BrkRaw/uv"
    assert p.find_uv(which=_which_none, env={}, platform="darwin", exists=lambda q: q == mac,
                     executable="/usr/bin/python3", home="/Users/u") == mac
    bundle = "/Applications/BrkRaw.app/Contents/Resources/uv"
    assert p.find_uv(which=_which_none, env={}, platform="darwin", exists=lambda q: q == bundle,
                     executable="/Applications/BrkRaw.app/Contents/MacOS/python", home="/Users/u") == bundle
    assert p.find_uv(which=_which_none, env={}, platform="linux", exists=lambda q: False,
                     executable="/usr/bin/python3") is None


def test_no_uv_no_pip_message(monkeypatch):
    monkeypatch.delenv("BRKRAW_UV", raising=False)
    monkeypatch.setattr(p, "find_uv", lambda which=None, **k: None)
    msg = p.pip_missing_message("/py", which=_which_none, probe=lambda c: 1)
    assert "/py" in msg and "no pip" in msg and "uv pip install --python /py" in msg
    assert p.pip_missing_message("/py", which=_which_none, probe=lambda c: 0) is None
    assert p.pip_missing_message("/py", which=_which_none, probe=lambda c: 1, uv="/u") is None


def test_extra_merge_replace_and_append():
    base = p.parse_catalog(CAT)
    extra = p.parse_extra_entries([
        {"name": "X", "pypi": "x-other", "kinds": ["cli"]},
        {"name": "new", "pypi": "git+https://github.com/org/pkg"},
    ])
    merged = p.merge_extra(base, extra)
    assert [e.name for e in merged] == ["X", "y", "new"]
    assert merged[0].user and merged[0].pypi == "x-other" and merged[0].index == "pypi"
    assert merged[2].user and not merged[1].user


def test_extra_invalid_skipped():
    out = p.parse_extra_entries([{"nope": 1}, "str", {"name": "ok", "kinds": 5}, {"name": "good"}])
    assert [e.name for e in out] == ["good"]
    assert p.parse_extra_entries("bad") == []


def test_load_catalog_with_extra():
    entries, src = p.load_catalog(
        "http://x", fetch=lambda u: json.dumps(CAT), extra=[{"name": "y", "pypi": "y2"}, {"name": "z"}]
    )
    assert src == "http://x"
    assert [(e.name, e.pypi) for e in entries] == [("x", "x-pkg"), ("y", "y2"), ("z", "z")]


def test_vcs_requirement_passthrough():
    spec = "git+https://github.com/org/pkg"
    cmd = p.build_command("install", spec, python="/py", which=_which_uv)
    assert cmd[-1] == spec


def test_local_file_catalog_url(tmp_path):
    f = tmp_path / "cat.json"
    f.write_text(json.dumps(CAT))
    for url in (str(f), f.as_uri()):
        entries, src = p.load_catalog(url)
        assert src == url and [e.name for e in entries] == ["x", "y"]
