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
        "uv", "pip", "install", "--python", "/py", "a"]
    assert p.build_command("install", "a", python="/py", which=_which_none) == [
        "/py", "-m", "pip", "install", "a"]
    assert p.build_command("remove", "a", python="/py", which=_which_uv) == [
        "uv", "pip", "uninstall", "--python", "/py", "a"]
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
