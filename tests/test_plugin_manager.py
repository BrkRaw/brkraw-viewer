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


def test_commands_uv_and_pip(monkeypatch):
    monkeypatch.delenv("BRKRAW_UV", raising=False)
    uv = {"python": "/py", "which": _which_uv, "installer": "uv"}
    pip = {"python": "/py", "which": _which_none, "installer": "pip", "has_pip": lambda _p: True}
    assert p.build_command("install", "a", **uv) == ["/bin/uv", "pip", "install", "--python", "/py", "a"]
    assert p.build_command("install", "a", **pip) == ["/py", "-m", "pip", "install", "a"]
    assert p.build_command("remove", "a", **uv) == ["/bin/uv", "pip", "uninstall", "--python", "/py", "a"]
    assert p.build_command("remove", "a", **pip) == ["/py", "-m", "pip", "uninstall", "-y", "a"]


def test_commands_testpypi_prerelease():
    c = p.build_command("update", "a", index="testpypi", prerelease=True, python="/py", which=_which_uv)
    assert "--upgrade" in c and "--prerelease" in c and "allow" in c
    assert c[c.index("--index-url") + 1] == "https://pypi.org/simple/"
    assert c[c.index("--extra-index-url") + 1] == "https://test.pypi.org/simple/"
    assert p.TESTPYPI_ARGS == (
        "--index-url", "https://pypi.org/simple/", "--extra-index-url", "https://test.pypi.org/simple/")
    assert c[-1] == "a"
    c = p.build_command("install", "a", index="testpypi", prerelease=True, python="/py", installer="pip",
                        has_pip=lambda _p: True)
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


def _env(tmp_path, cfg):
    prefix = tmp_path / "env"
    prefix.mkdir()
    if cfg is not None:
        (prefix / "pyvenv.cfg").write_text(cfg)
    return str(prefix)


@pytest.mark.parametrize("cfg,pip,want", [
    ("home = /x\nuv = 0.11.7\n", True, "uv"),
    ("home = /x\nuv = 0.11.7\n", False, "uv"),
    ("home = /x\ninclude-system-site-packages = false\n", True, "pip"),
    ("home = /x\n", False, "uv"),
    (None, True, "pip"),  # conda or system Python
])
def test_auto_installer(tmp_path, monkeypatch, cfg, pip, want):
    monkeypatch.delenv("BRKRAW_UV", raising=False)
    kw = {"prefix": _env(tmp_path, cfg), "has_pip": lambda _p: pip, "which": _which_uv}
    plan = p.plan_installer("auto", "/py", **kw)
    assert plan.installer == want and plan.problem is None
    assert plan.summary() == f"Installs with {want} into /py"
    cmd = p.build_command("install", "a", python="/py", **kw)
    assert cmd[:2] == (["/bin/uv", "pip"] if want == "uv" else ["/py", "-m"])


@pytest.mark.parametrize("cfg", ["uv = 0.11.7\n", "home = /x\n"])
def test_forced_installer(tmp_path, monkeypatch, cfg):
    monkeypatch.delenv("BRKRAW_UV", raising=False)
    kw = {"prefix": _env(tmp_path, cfg), "has_pip": lambda _p: True, "which": _which_uv}
    for choice in ("pip", "uv"):
        assert p.plan_installer(choice, "/py", **kw).installer == choice
    assert p.build_command("install", "a", python="/py", installer="pip", **kw)[:3] == ["/py", "-m", "pip"]
    assert p.build_command("install", "a", python="/py", installer="uv", **kw)[:2] == ["/bin/uv", "pip"]


def test_unusable_installer(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "find_uv", lambda which=None, **k: None)
    prefix = _env(tmp_path, "uv = 0.11.7\n")
    plan = p.plan_installer("auto", "/py", prefix=prefix, has_pip=lambda _p: True)
    assert plan.installer == "uv" and "no uv was found" in plan.problem
    assert plan.summary() == "Installs with uv into /py (no uv found)"
    plan = p.plan_installer("pip", "/py", prefix=prefix, has_pip=lambda _p: False)
    assert "no pip" in plan.problem
    with pytest.raises(RuntimeError):
        p.build_command("install", "a", python="/py", prefix=prefix, has_pip=lambda _p: True)


def test_installer_config(tmp_path, monkeypatch):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path))
    assert p.configured_installer() == "auto"
    p.save_installer("pip")
    assert p.configured_installer() == "pip"
    (tmp_path / "config.yaml").write_text("viewer:\n  plugins:\n    installer: bogus\n    catalog_url: u\n")
    assert p.configured_installer() == "auto"
    p.save_installer("uv")
    assert p.configured_installer() == "uv" and p.configured_catalog_url() == "u"
    with pytest.raises(ValueError):
        p.save_installer("bogus")


# Layouts made by tools/windows-installer/install.ps1 and tools/macos-installer/{BrkRaw,install.sh}:
# a bundled uv, UV_TOOL_DIR=<support>/tools, `uv tool install <brkraw.whl> --with <viewer.whl>`.
# The tool environment has a pyvenv.cfg with a `uv` key and no pip.
_TOOL_CFG = "home = x\nimplementation = CPython\nuv = 0.9.5\nversion_info = 3.12.0\ninclude-system-site-packages = false\n"


def _touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return str(path)


def _installer_layout(tmp_path, monkeypatch, platform):
    """Return (interpreter, bundled uv) of an installer layout under tmp_path."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("BRKRAW_UV", raising=False)
    if platform == "win32":
        local = home / "AppData" / "Local"
        monkeypatch.setenv("LOCALAPPDATA", str(local))
        support = local / "BrkRaw"
        prefix = support / "tools" / "brkraw"
        python = _touch(prefix / "Scripts" / "pythonw.exe")
        uv = _touch(support / "uv.exe")
    else:
        support = home / "Library" / "Application Support" / "BrkRaw"
        prefix = support / "tools" / "brkraw"
        python = _touch(prefix / "bin" / "python")
        uv = _touch(home / "Applications" / "BrkRaw.app" / "Contents" / "Resources" / "uv")
    _touch(prefix / "pyvenv.cfg", _TOOL_CFG)
    real_isfile = p.os.path.isfile
    # find_uv joins the Windows location with backslashes.
    monkeypatch.setattr(p.os.path, "isfile", lambda q: real_isfile(str(q).replace("\\", "/")))
    monkeypatch.setattr(p.sys, "platform", platform)
    monkeypatch.setattr(p.sys, "executable", python)
    monkeypatch.setattr(p.sys, "prefix", str(prefix))
    return python, uv


@pytest.mark.parametrize("platform", ["win32", "darwin"])
@pytest.mark.parametrize("from_launcher", [True, False])
def test_auto_picks_bundled_uv_in_installer_layout(tmp_path, monkeypatch, platform, from_launcher):
    python, uv = _installer_layout(tmp_path, monkeypatch, platform)
    if from_launcher:  # launch-viewer.pyw / Contents/MacOS/BrkRaw export BRKRAW_UV
        monkeypatch.setenv("BRKRAW_UV", uv)
    plan = p.plan_installer("auto", which=_which_none, has_pip=lambda _py: False)
    assert plan.installer == "uv" and plan.problem is None and plan.python == python
    assert plan.uv.replace("\\", "/") == uv
    cmd = p.build_command("install", "a", which=_which_none, has_pip=lambda _py: False)
    assert cmd[1:] == ["pip", "install", "--python", python, "a"]
