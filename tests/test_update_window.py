"""Newest versions, and Update all and restart, in the plugin window. No network: a fake index and a fake installer."""
from __future__ import annotations

import gzip
import io
import itertools
import json
import os
import re
import sys
import threading
import time
import tkinter as tk
import urllib.error
from importlib.metadata import EntryPoint
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

from brkraw_viewer.app.services import plugins as svc
from brkraw_viewer.app.services import updates as upd
from brkraw_viewer.ui.windows.plugin_manager import open_plugin_manager

PYTHON = "3.11.4"


# -- the fake index ------------------------------------------------------------------------------------------------


def _wheel(name, version, *, tag="py3-none-any", yanked=False, python=">=3.9", sha="a", host="files"):
    filename = f"{name.replace('-', '_')}-{version}-{tag}.whl"
    return {"filename": filename, "url": f"https://{host}.pythonhosted.org/packages/{filename}", "yanked": yanked,
            "packagetype": "bdist_wheel", "requires_python": python, "digests": {"sha256": sha * 64}}


def _page(name, versions, requires=(), host="files"):
    return {"info": {"version": versions[-1], "requires_dist": list(requires)},
            "releases": {v: [_wheel(name, v, host=host)] for v in versions}}


def test_page_leaves_out_yanked_and_versions_for_another_python():
    ranks = {tag: i for i, tag in enumerate(upd.parse_wheel_filename("x-1-cp311-cp311-linux_x86_64.whl")[3])}
    ranks.update({tag: 9 for tag in upd.parse_wheel_filename("x-1-py3-none-any.whl")[3]})
    page = upd.parse_page({"info": {}, "releases": {
        "1.0": [_wheel("x", "1.0")],
        "1.10": [_wheel("x", "1.10", sha="b"), _wheel("x", "1.10", tag="cp311-cp311-linux_x86_64", sha="c")],
        "1.9": [_wheel("x", "1.9")],
        "2.0": [_wheel("x", "2.0", yanked=True)],
        "2.1": [_wheel("x", "2.1", python=">=3.13")],
        "2.2": [_wheel("x", "2.2", tag="cp311-cp311-win_amd64")],
        "2.3": [],
        "not a version": [_wheel("x", "9")],
        "3.0rc1": [_wheel("x", "3.0rc1")],
    }}, PYTHON, ranks)
    assert page.usable == ["1.0", "1.9", "1.10", "3.0rc1"]
    assert page.files["1.10"].endswith("linux_x86_64.whl#sha256=" + "c" * 64)  # the best file for this Python
    assert "2.0" in page.files  # an installed yanked version can still be named
    assert upd.newest_version(page, "1.0") == "1.10"
    assert upd.newest_version(page, "1.0", prerelease=True) == "3.0rc1"
    assert upd.newest_version(page, "1.0rc1") == "3.0rc1"  # a pre-release is installed


@pytest.mark.parametrize("change", [
    {"url": "http://files.pythonhosted.org/x-1.0-py3-none-any.whl"}, {"digests": {"sha256": "short"}}, {"digests": {}},
    {"url": "https://files.pythonhosted.org/x 1.0.whl"}])
def test_an_address_needs_https_and_a_checksum(change):
    page = upd.parse_page({"releases": {"1.0": [dict(_wheel("x", "1.0"), **change)]}}, PYTHON)
    assert page.files == {}


def test_only_the_name_is_sent_and_the_client_name_is_generic(monkeypatch):
    seen = []

    class Answer(io.BytesIO):
        headers = {"Content-Encoding": "gzip"}

    def urlopen(request, timeout):
        seen.append((request.full_url, dict(request.header_items()), request.data, timeout))
        return Answer(gzip.compress(json.dumps(_page("my-plugin", ["1.0"])).encode()))

    monkeypatch.setattr(upd.urllib.request, "urlopen", urlopen)
    row = upd.look_up(upd.Package("My_Plugin", "0.9"))
    assert row.newest == "1.0" and row.checked
    (url, headers, data, timeout), = seen
    assert url == "https://pypi.org/pypi/my-plugin/json" and data is None and timeout <= 10
    assert set(headers) == {"User-agent", "Accept", "Accept-encoding"}
    assert "brkraw" not in headers["User-agent"].lower() and "viewer" not in headers["User-agent"].lower()


def test_status_of_a_row():
    def status(answer, version="1.0", **kw):
        def ask(_url):
            if isinstance(answer, Exception):
                raise answer
            return answer

        return upd.look_up(upd.Package("x", version, **kw), ask).status()

    assert upd.Package("x", "1.0").status() == "looking up..."
    assert status(_page("x", ["1.0"])) == "up to date"
    assert status(_page("x", ["1.0", "1.1"])) == "update available"
    assert status(_page("x", ["1.0"]), version="1.1.dev0") == "up to date"
    assert status(OSError("offline")) == "not checked"
    assert status(b"<html>a login page</html>") == "not checked"
    assert status(upd.NotOnIndex("x")) == "not on PyPI"
    assert status({"releases": {}}) == "no version for this Python"
    assert "source checkout" in status(_page("x", ["1.0", "1.1"]), fixed=upd.SOURCE_CHECKOUT)


@pytest.mark.parametrize("installed,index,newest", [("0.1b1", "testpypi", "0.1b2"), ("0.1.0", "pypi", "0.2.0"),
                                                    ("0.0.9", "testpypi", "0.1b2")])
def test_a_plugin_that_came_from_pypi_stays_with_pypi(installed, index, newest):
    """The catalog may still say TestPyPI after the first release on PyPI."""
    def ask(url):
        if "test.pypi.org" in url:
            return _page("x", ["0.1b1", "0.1b2"], host="test-files")
        return _page("x", ["0.1.0", "0.2.0"])

    row = upd.look_up(upd.Package("x", installed, index="testpypi", prerelease=True), ask)
    assert (row.index, row.newest) == (index, newest)


def test_a_404_is_told_from_no_network(monkeypatch):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "gone", {}, None)

    monkeypatch.setattr(upd.urllib.request, "urlopen", urlopen)
    assert upd.look_up(upd.Package("x", "1")).missing


# -- what is installed ---------------------------------------------------------------------------------------------


def _dist(version, requires=(), eps=(), direct=None, extras=(), place="/env/lib/site-packages"):
    return SimpleNamespace(
        version=version, requires=list(requires), files=[],
        entry_points=[EntryPoint(name, value, group) for group, name, value in eps],
        metadata=SimpleNamespace(get_all=lambda _key: list(extras)),
        read_text=lambda _name: json.dumps(direct) if direct is not None else None,
        locate_file=lambda _path: Path(place))


@pytest.mark.parametrize("direct,want", [
    (None, ""),
    ({"url": "file:///w/x-1.whl", "archive_info": {}}, ""),  # a wheel of our installers
    ({"url": "file:///src/x", "dir_info": {"editable": True}}, upd.SOURCE_CHECKOUT),
    ({"url": "https://example.org/x", "vcs_info": {"vcs": "git"}}, upd.FROM_REPOSITORY),
])
def test_why_a_package_is_not_updated(monkeypatch, direct, want):
    monkeypatch.setattr(upd, "_distribution", lambda _name: _dist("1.0", direct=direct))
    assert upd.why_fixed("x") == want


def test_a_checkout_on_the_path_is_a_source_checkout(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.setattr(upd, "_distribution", lambda _name: _dist("1.0", place=str(tmp_path / "src")))
    assert upd.why_fixed("x") == upd.SOURCE_CHECKOUT


def test_app_folder_is_only_the_environment_of_our_installers(tmp_path):
    mac = tmp_path / "Library" / "Application Support" / "BrkRaw"
    win = tmp_path / "Local \u00e9" / "BrkRaw"
    for app, platform, environ in ((mac, "darwin", {"HOME": str(tmp_path)}),
                                   (win, "win32", {"LOCALAPPDATA": str(win.parent)})):
        own = app / "tools" / "brkraw"
        assert upd.app_folder(str(own), platform, environ) is None  # not there
        own.mkdir(parents=True)
        assert upd.app_folder(str(own), platform, environ) == str(app)
        assert upd.app_folder(str(tmp_path), platform, environ) is None
        assert upd.app_folder(str(own), "linux", environ) is None
    if os.name != "nt":
        own = win / "tools" / "brkraw"
        own.rename(tmp_path / "elsewhere")
        own.symlink_to(tmp_path / "elsewhere")
        assert upd.app_folder(str(own), "win32", {"LOCALAPPDATA": str(win.parent)}) is None  # a link leads out


def test_an_environment_that_is_not_changed_says_why(monkeypatch):
    monkeypatch.setattr(upd, "is_managed", lambda: True)
    env = upd.environment()
    assert env.managed and "managed by the system" in env.problem
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core"), upd.Package("uv", "1", "installer")]
    text = upd.blocked_text(rows, env, svc.InstallerPlan("pip", "/usr/bin/python3"))
    assert text.endswith("\npython3 -m pip install --upgrade brkraw") and "/usr/bin" not in text
    monkeypatch.setattr(upd, "is_managed", lambda: False)
    monkeypatch.setattr(upd, "_can_write", lambda _folder: False)
    env = upd.environment()
    assert "may not write" in env.problem
    text = upd.blocked_text(rows, env, svc.InstallerPlan("uv", env.python, "/uv"))
    assert text.endswith(f"/uv pip install --python {svc.format_command([env.python])} --upgrade brkraw")


# -- what fits together --------------------------------------------------------------------------------------------


class FakeUv:
    """Solves ``world`` (name -> version -> requirements) as uv does, and answers in its words."""

    def __init__(self, world, installed):
        self.world, self.installed, self.calls = world, dict(installed), []

    def __call__(self, cmd, text):
        self.calls.append((list(cmd), text))
        compiled = "compile" in cmd
        assert cmd[-1] == "-" and (compiled or cmd[-2] == "-r")  # the requirements go in a file, with their checksums
        upgrade = {b for a, b in zip(cmd, cmd[1:]) if a == "--upgrade-package"}
        asked = [Requirement(line) for line in text.split("\n") if line]
        if "--upgrade" in cmd:  # pip: everything that is named
            upgrade = {r.name for r in asked}
        names, found = sorted(self.world), None
        orders = []
        for name in names:
            order = sorted(self.world[name], key=Version, reverse=True)
            have = self.installed.get(name)
            if not compiled and have and name not in upgrade:
                order = [have] + [v for v in order if v != have]
            if not compiled and have and have not in self.world[name]:
                order = order if name in upgrade else [have]
            orders.append(order)
        for pick in itertools.product(*orders):
            chosen = dict(zip(names, pick))
            rules = [(r, set(r.extras)) for r in asked]
            # as uv does: what is installed but not named counts for nothing
            rules += [(Requirement(t), {x for a in asked if a.name == n for x in a.extras})
                      for n, v in chosen.items() if compiled or n in {a.name for a in asked}
                      for t in self.world[n].get(v, ())]
            if all(self._holds(r, extras, chosen) for r, extras in rules):
                found = chosen
                break
        if found is None:
            return 1, "", "  x No solution found when resolving dependencies:\n  because of the fake world."
        if compiled:
            return 0, "".join(f"{n}=={v}\n" for n, v in found.items()), "Resolved some packages"
        files = {r.name: r.url for r in asked if r.url}  # a file is installed again, and shown by its address
        changed = [n for n in names if found[n] != self.installed.get(n) or n in files]
        if "--report" in cmd:
            return 0, json.dumps({"install": [{"metadata": {"name": n, "version": found[n]}} for n in changed]}), ""
        return 0, "", "Would install\n" + "".join(
            (f" - {n}=={self.installed[n]}\n" if n in self.installed else "")
            + (f" + {n} @ {files[n]}\n" if n in files else f" + {n}=={found[n]}\n") for n in changed)

    @staticmethod
    def _holds(rule, extras, chosen):
        if rule.marker is not None and not any(rule.marker.evaluate({"extra": e}) for e in extras or {""}):
            return True
        if rule.url:
            return f"-{chosen[rule.name]}-" in rule.url
        return rule.specifier.contains(chosen[rule.name], prereleases=True)


def _row(name, version, versions, *, index="pypi", role="plugin", requires=(), **kw):
    host = "test-files" if index == "testpypi" else "files"
    return upd.look_up(upd.Package(name, version, role, index=index, **kw),
                       lambda _url: _page(name, versions, requires, host))


OWN = upd.Environment("/env/bin/python", "/env", "/usr/bin/python3")
APP = upd.Environment("/app/tools/brkraw/bin/python", "/app/tools/brkraw", "/app/python/bin/python3", "/app")
UV = svc.InstallerPlan("uv", "/env/bin/python", "/uv")


PIP = svc.InstallerPlan("pip", "/env/bin/python")


def _resolve(monkeypatch, rows, world, env=OWN, only=None, tool=("0.11.0", ["0.11.0", "0.14.0"]), more=None,
             installer=UV):
    """Resolve ``rows`` in a fake world in which they are installed as they say."""
    installed = {r.name: r.version for r in rows}
    installed.update(more or {})
    monkeypatch.setattr(upd, "_distribution", lambda name: _dist(
        installed[name], world.get(name, {}).get(installed[name], ())) if name in installed else None)
    uv = FakeUv(world, installed)
    kw = {} if env.app else {"fixed": upd.INSTALLER_STAYS}
    rows = [*rows, _row("uv", tool[0], tool[1], role="installer", **kw)]
    out = upd.Resolver(rows, env, installer, run=uv, installed=lambda: dict(installed)).resolve(only)
    return out, uv, rows


def _changes(out):
    return {c.name: (c.old, c.new) for c in out.changes}


def test_everything_goes_to_the_newest(monkeypatch):
    world = {"brkraw": {"0.6.2": [], "0.7.0": ["numpy>=2"]}, "numpy": {"1.0": [], "2.0": []},
             "brkraw-viewer": {"0.6.1": ["brkraw<0.7"], "0.7.0": ["brkraw>=0.7"]}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.7.0"], role="core"),
            _row("brkraw-viewer", "0.6.1", ["0.6.1", "0.7.0"], role="core")]
    out, uv, rows = _resolve(monkeypatch, rows, world, more={"numpy": "1.0"})
    assert _changes(out) == {"brkraw": ("0.6.2", "0.7.0"), "brkraw-viewer": ("0.6.1", "0.7.0")}
    assert [(c.name, c.old, c.new) for c in out.others] == [("numpy", "1.0", "2.0")]
    assert out.stays == [("uv", "0.11.0", upd.INSTALLER_STAYS)] and out.installer_new == ""
    assert [p["spec"] for p in out.packages] == ["brkraw==0.7.0", "brkraw-viewer==0.7.0"]
    text = upd.question_text(out, OWN)
    for part in ("brkraw 0.6.2 -> 0.7.0", "brkraw-viewer 0.6.1 -> 0.7.0", "numpy 1.0 -> 2.0", "uv 0.11.0",
                 "command to run after closing BrkRaw follows"):
        assert part in text
    assert len(uv.calls) == 1


def test_a_plugin_that_does_not_allow_the_new_viewer_is_named(monkeypatch):
    world = {"brkraw": {"0.6.2": [], "0.6.3": []},
             "brkraw-viewer": {"0.6.1": ["brkraw"], "0.6.5": ["brkraw"], "0.7.0": ["brkraw"]},
             "brkraw-bids": {"0.1": ["brkraw-viewer<0.7"]}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core"),
            _row("brkraw-viewer", "0.6.1", ["0.6.1", "0.6.5", "0.7.0"], role="core"),
            _row("brkraw-bids", "0.1", ["0.1"])]
    out, _uv, rows = _resolve(monkeypatch, rows, world)
    assert _changes(out) == {"brkraw": ("0.6.2", "0.6.3"), "brkraw-viewer": ("0.6.1", "0.6.5")}  # as far as it goes
    assert ("brkraw-viewer", "0.6.5", "brkraw-bids 0.1 does not allow brkraw-viewer 0.7.0") in out.stays
    assert "brkraw-bids 0.1 does not allow brkraw-viewer 0.7.0" in upd.question_text(out, OWN)


def test_a_limit_stated_in_an_extra_counts(monkeypatch):
    needs = ['brkraw-viewer<0.7,>=0.5; extra == "viewer"', 'pytest; extra == "test"']
    installed = {"brkraw-viewer": _dist("0.6.1"),
                 "brkraw-fmri": _dist("0.1", needs, extras=["viewer", "test"])}
    monkeypatch.setattr(upd, "_distribution", installed.get)
    assert upd.extras_in_use("brkraw-fmri") == ["viewer"]
    installed["brkraw-viewer"] = _dist("0.7.0")
    assert upd.extras_in_use("brkraw-fmri") == []  # already not met: it cannot hold anything back
    world = {"brkraw-viewer": {"0.6.1": [], "0.7.0": []}, "brkraw-fmri": {"0.1": needs[:1]}}
    rows = [_row("brkraw-viewer", "0.6.1", ["0.6.1", "0.7.0"], role="core"),
            _row("brkraw-fmri", "0.1", ["0.1"], extras=["viewer"])]
    out, _uv, _rows = _resolve(monkeypatch, rows, world)
    assert out.changes == []
    text = upd.nothing_text(out, rows)
    assert text.startswith("Nothing to update.") and "brkraw-fmri 0.1 does not allow brkraw-viewer 0.7.0" in text


def test_a_newest_file_that_does_not_fit_stays_and_the_rest_goes(monkeypatch):
    world = {"brkraw": {"0.6.2": [], "0.6.3": []}, "brkraw-viewer": {"0.6.1": []},
             "brkraw-fmri": {"0.1": [], "0.2": ["brkraw>=0.9"]}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core"),
            _row("brkraw-viewer", "0.6.1", ["0.6.1"], role="core"),
            _row("brkraw-fmri", "0.1", ["0.1", "0.2"], index="testpypi", requires=["brkraw>=0.9"])]
    out, uv, _rows = _resolve(monkeypatch, rows, world)
    assert _changes(out) == {"brkraw": ("0.6.2", "0.6.3")}
    assert ("brkraw-fmri", "0.1", "brkraw-fmri 0.2 needs brkraw >=0.9") in out.stays
    spec = {p["name"]: p["spec"] for p in out.packages}["brkraw-fmri"]
    assert f"brkraw-fmri @ {spec}" == _file_line("0.1")  # it stays, and is still named by its file


@pytest.mark.parametrize("env", [OWN, APP])
def test_testpypi_is_a_file_with_its_checksum_and_never_an_index(monkeypatch, env):
    world = {"brkraw": {"0.6.2": []}, "brkraw-viewer": {"0.6.1": []}, "brkraw-fmri": {"0.1b1": [], "0.1b2": []}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2"], role="core"), _row("brkraw-viewer", "0.6.1", ["0.6.1"], role="core"),
            _row("brkraw-fmri", "0.1b1", ["0.1b1", "0.1b2"], index="testpypi")]
    out, uv, _rows = _resolve(monkeypatch, rows, world, env, tool=("1", ["1"]))
    spec = {p["name"]: p["spec"] for p in out.packages}["brkraw-fmri"]
    assert re.fullmatch(r"https://test-files\.pythonhosted\.org/\S+0\.1b2\S+\.whl#sha256=[0-9a-f]{64}", spec)
    for cmd, text in uv.calls:
        words = [*cmd, *text.split()]
        assert words.count("--index-url") == 1 and cmd[cmd.index("--index-url") + 1] == "https://pypi.org/simple/"
        assert not any("test.pypi.org" in w or "extra-index" in w or w in ("--index", "--find-links") for w in words)
        assert any(w.endswith(spec) for w in words) and "--no-config" in cmd


def _refuse_bare(name, lines):
    """How many of ``lines`` name the TestPyPI package ``name``; each has to give its file with the checksum."""
    named = [line for line in lines if re.match(rf"{name}(?![A-Za-z0-9._-])", line, re.IGNORECASE)]
    for line in named:
        assert re.fullmatch(rf"{name}(\[\S+\])? @ https://test-files\.\S+\.whl#sha256=[0-9a-f]{{64}}", line), line
    return len(named)


@pytest.mark.parametrize("case,files,fixed", [
    ("update", ("0.1b1", "0.1b2"), ""), ("held", ("0.1b1",), ""), ("no file", ("0.0.9",), ""),
    ("checkout", ("0.1b1", "0.1b2"), upd.SOURCE_CHECKOUT)])
@pytest.mark.parametrize("env,installer", [(OWN, UV), (OWN, PIP), (APP, UV)])
@pytest.mark.parametrize("only", [None, "brkraw"])
def test_no_command_and_no_plan_names_a_testpypi_package_without_its_file(
        monkeypatch, desk, case, files, fixed, env, installer, only):
    """Every place that names a package to an installer: dry runs, plans, the buttons, and the text for others."""
    world = {"brkraw": {"0.6.2": [], "0.6.3": [], "0.7.0": []},
             "brkraw-fmri": {"0.1b1": ["brkraw<0.7"], "0.1b2": ["brkraw<0.7"]}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3", "0.7.0"], role="core"),
            _row("brkraw-fmri", "0.1b1", files, index="testpypi", fixed=fixed)]
    if env.app and case in ("no file", "checkout"):  # it cannot be carried over: refused, not looked for on PyPI
        with pytest.raises(upd.UpdateProblem, match="brkraw-fmri"):
            _resolve(monkeypatch, rows, world, env, only, installer=installer)
    else:
        out, uv, rows = _resolve(monkeypatch, rows, world, env, only, installer=installer)
        assert _changes(out)["brkraw"] == ("0.6.2", "0.6.3")  # the limit of the plugin holds, named or not
        plan = upd.make_plan(out, rows, env, installer)
        specs = [p["spec"] if "==" in p["spec"] else f"{p['name']} @ {p['spec']}" for p in plan["packages"]]
        there = case in ("update", "held")
        assert _refuse_bare("brkraw-fmri", specs) == there == ("brkraw-fmri" in {p["name"] for p in plan["packages"]})
        assert uv.calls
        for cmd, text in uv.calls:
            assert _refuse_bare("brkraw-fmri", [*cmd, *text.splitlines()]) == there
    text = upd.blocked_text(rows, upd.Environment("/p", "/", "/p", problem="No."), installer)
    assert _refuse_bare("brkraw-fmri", [*text.splitlines(), *text.splitlines()[-1].split()]) == (case == "update")

    # the buttons, for a plugin that is not installed
    monkeypatch.setattr("tkinter.simpledialog.askstring", lambda *a, **k: "BrkRaw_fMRI")
    monkeypatch.setattr(upd, "pick_installer", lambda choice, env: installer)
    _without_fmri(desk)
    panel = desk.open()
    for button in ("Install", "Update", "Install by name..."):
        panel._avail.selection_set("brkraw-fmri")
        ran = len(desk.ran)
        panel.buttons[button].invoke()
        assert desk.pump(lambda: len(desk.ran) > ran and not panel._running)
        assert len(desk.files) == len(desk.ran)
        assert _refuse_bare("brkraw-fmri", [*desk.ran[-1], *desk.files[-1].splitlines()]) == 1


def test_what_an_unnamed_plugin_does_not_allow_is_not_done(monkeypatch):
    """A checkout of a TestPyPI plugin is not named to the installer; its limit on any other package still counts."""
    world = {"brkraw": {"0.6.2": [], "0.6.3": ["numpy>=2"]}, "numpy": {"1.0": [], "2.0": []},
             "brkraw-fmri": {"0.1b1": ["numpy<2"]}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core"),
            _row("brkraw-fmri", "0.1b1", ["0.1b1"], index="testpypi", fixed=upd.SOURCE_CHECKOUT)]
    out, _uv, _rows = _resolve(monkeypatch, rows, world, more={"numpy": "1.0"})
    assert out.changes == [] and out.others == []
    assert "brkraw" in {name for name, _version, _why in out.stays}


@pytest.mark.parametrize("env,installer,words", [
    (OWN, UV, ["--only-binary", ":all:"]), (APP, UV, ["--only-binary", ":all:"]), (OWN, PIP, ["--only-binary=:all:"])])
def test_the_dry_run_takes_only_wheels(env, installer, words):
    cmd, _text = upd.resolve_command(env, installer, ["a>=1,<=2"], ["a"])
    assert cmd[cmd.index(words[0]):][:len(words)] == words


def test_a_newest_version_without_a_wheel_is_named(monkeypatch):
    def source(name, index):
        page = _page(name, ["1", "2"], host="test-files" if index == "testpypi" else "files")
        page["releases"]["2"][0].update(packagetype="sdist", filename="x.tar.gz", url="https://f.org/x.tar.gz")
        return upd.look_up(upd.Package(name, "1", index=index), lambda _url: page)

    rows = [source("brkraw-bids", "pypi"), source("brkraw-fmri", "testpypi")]
    out, _uv, _rows = _resolve(monkeypatch, rows, {"brkraw-bids": {"1": []}, "brkraw-fmri": {"1": []}})
    assert out.changes == []
    why = {name: text for name, _version, text in out.stays}
    assert "2 has no wheel" in why["brkraw-bids"] and "2 has no wheel" in why["brkraw-fmri"]


def test_no_setting_adds_an_index():
    given = {"PATH": "/bin", "UV_EXTRA_INDEX_URL": "x", "UV_INDEX": "x", "PIP_EXTRA_INDEX_URL": "x",
             "PIP_CONFIG_FILE": "x", "UV_CACHE_DIR": "/c", "HTTPS_PROXY": "p"}
    assert upd.installer_environ(given) == {
        "PATH": "/bin", "UV_CACHE_DIR": "/c", "HTTPS_PROXY": "p", "PIP_CONFIG_FILE": os.devnull}


def test_pip_answers_with_a_report():
    cmd, text = upd.resolve_command(OWN, svc.InstallerPlan("pip", OWN.python), ["a>=1,<=2"], ["a"])
    assert cmd[:4] == [OWN.python, "-m", "pip", "install"] and "--dry-run" in cmd and "--report" in cmd
    assert cmd[-2:] == ["-r", "-"] and text == "a>=1,<=2\n"
    report = json.dumps({"install": [{"metadata": {"name": "Py_YAML", "version": "6.0"}}]})
    assert upd.read_result(OWN, svc.InstallerPlan("pip", "/p"), report, "", {}) == {"py-yaml": "6.0"}


def test_the_new_environment_is_resolved_whole_with_the_new_uv(monkeypatch):
    world = {"brkraw": {"0.6.2": [], "0.6.3": []}, "brkraw-viewer": {"0.6.1rc2": [], "0.6.1": []}, "numpy": {"2": []}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core"),
            _row("brkraw-viewer", "0.6.1rc2", ["0.6.1"], role="core")]  # a wheel of the installer, on no index
    out, uv, rows = _resolve(monkeypatch, rows, world, APP, more={"numpy": "1", "left-over": "3"})
    assert _changes(out) == {"brkraw": ("0.6.2", "0.6.3"), "brkraw-viewer": ("0.6.1rc2", "0.6.1"),
                             "uv": ("0.11.0", "0.14.0")}
    assert [(c.name, c.old, c.new) for c in out.others] == [("numpy", "1", "2"), ("left-over", "3", "")]
    text = upd.question_text(out, APP)
    assert "uv 0.11.0 -> 0.14.0" in text and "left-over 3" in text and "beside this one" in text
    plan = upd.make_plan(out, rows, APP, UV)
    assert plan["mode"] == "app" and plan["app"] == "/app"
    assert plan["installer"] == {"kind": "uv", "path": "/uv", "version": "0.11.0", "new_version": "0.14.0"}


@pytest.mark.parametrize("fixed,word", [
    (upd.SOURCE_CHECKOUT, "is a source checkout"), (upd.FROM_REPOSITORY, "was installed from a repository")])
def test_what_cannot_be_carried_into_a_new_environment_is_named(monkeypatch, fixed, word):
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core"), _row("brkraw-bids", "1", ["1"], fixed=fixed)]
    with pytest.raises(upd.UpdateProblem, match=f"brkraw-bids {word}.*Nothing was changed"):
        _resolve(monkeypatch, rows, {"brkraw": {"0.6.2": [], "0.6.3": []}, "brkraw-bids": {"1": []}}, APP)


def test_a_source_checkout_holds_and_is_not_in_the_plan(monkeypatch):
    world = {"brkraw": {"0.6.2": [], "0.7.0": []}, "brkraw-viewer": {"0.6.1": [], "0.7.0": ["brkraw>=0.7"]}}
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.7.0"], role="core", fixed=upd.SOURCE_CHECKOUT),
            _row("brkraw-viewer", "0.6.1", ["0.6.1", "0.7.0"], role="core", requires=["brkraw>=0.7"])]
    out, _uv, _rows = _resolve(monkeypatch, rows, world)
    assert out.changes == []
    stays = {name: why for name, _version, why in out.stays}
    assert stays["brkraw"] == upd.SOURCE_CHECKOUT and stays["brkraw-viewer"] == "brkraw-viewer 0.7.0 needs brkraw >=0.7"


def test_one_package_takes_only_what_it_needs(monkeypatch):
    world = {"brkraw": {"0.6.2": [], "0.7.0": []}, "brkraw-viewer": {"0.6.1": [], "0.7.0": ["brkraw>=0.7"]},
             "brkraw-bids": {"1": [], "2": []}}

    def rows():
        return [_row("brkraw", "0.6.2", ["0.6.2", "0.7.0"], role="core"),
                _row("brkraw-viewer", "0.6.1", ["0.6.1", "0.7.0"], role="core"), _row("brkraw-bids", "1", ["1", "2"])]

    out, _uv, _rows = _resolve(monkeypatch, rows(), world, only="brkraw")
    assert _changes(out) == {"brkraw": ("0.6.2", "0.7.0")}
    out, _uv, _rows = _resolve(monkeypatch, rows(), world, only="brkraw-viewer")
    assert _changes(out) == {"brkraw": ("0.6.2", "0.7.0"), "brkraw-viewer": ("0.6.1", "0.7.0")}


def test_a_failing_installer_is_reported_in_its_words(monkeypatch):
    rows = [_row("brkraw", "0.6.2", ["0.6.2", "0.6.3"], role="core")]
    with pytest.raises(upd.UpdateProblem, match="nothing was changed.*disk is full"):
        upd.Resolver(rows, OWN, UV, run=lambda _cmd, _text: (2, "", "error: disk is full")).resolve()


def test_only_our_installers_are_promised_a_restart():
    out = upd.Outcome(changes=[upd.Change("brkraw", "1", "2")])
    own = upd.question_text(out, OWN)
    assert "starts again" not in own and "closes" not in own and "brkraw 1 -> 2" in own
    assert own.endswith("the command to run after closing BrkRaw follows. Continue?")
    app = upd.question_text(out, APP)
    assert app.startswith("These are updated:\n  brkraw 1 -> 2\n")
    assert app.endswith("The viewer then closes and starts again. Continue?") and "command" not in app


# -- the plan ------------------------------------------------------------------------------------------------------


def test_the_plan_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "orig_argv", ["python", "/env/bin/brkraw", "viewer", "/data/a study"], raising=False)
    eps = {"brkraw-bids": _dist("1", eps=[("brkraw.cli", "bids", "brkraw_bids.cli:register"),
                                          ("console_scripts", "x", "other:main")])}
    monkeypatch.setattr(upd, "_distribution", eps.get)
    out = upd.Outcome(packages=[{"name": "brkraw", "old": "1", "new": "2", "spec": "brkraw==2"}])
    rows = [upd.Package("brkraw", "1", "core"), upd.Package("brkraw-bids", "1"), upd.Package("uv", "0.11", "installer")]
    folder = tmp_path / "caf\u00e9 folder" / "update"
    path = upd.write_plan(upd.make_plan(out, rows, OWN, UV), folder)
    plan = json.loads(path.read_text(encoding="utf-8"))
    assert set(plan) == {"schema", "mode", "python", "base_python", "prefix", "app", "installer", "packages",
                         "imports", "restart", "viewer_pid", "log"}
    assert plan["schema"] == 1 and plan["mode"] == "own" and plan["app"] is None
    assert plan["packages"] == out.packages and plan["viewer_pid"] == os.getpid()
    assert plan["imports"] == ["brkraw", "brkraw_viewer", "brkraw_bids.cli"]
    assert plan["restart"] == {"argv": [sys.executable, "/env/bin/brkraw", "viewer", "/data/a study"],
                               "cwd": os.getcwd()}
    assert plan["installer"]["new_version"] == plan["installer"]["version"] == "0.11"
    assert Path(plan["log"]).parent == upd.work_folder(OWN)
    assert [p.name for p in folder.iterdir()] == ["plan.json"]


def test_the_plan_is_not_written_through_a_link(tmp_path):
    (tmp_path / "there").mkdir()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "there")
    except OSError:
        pytest.skip("no links here")
    with pytest.raises(upd.UpdateProblem):
        upd.write_plan({}, tmp_path / "link")
    assert not list((tmp_path / "there").iterdir())


# -- the window ----------------------------------------------------------------------------------------------------


class Desk:
    """The plugin window on a fake index, a fake installer and a fake updater."""

    def __init__(self, monkeypatch, tmp_path, tk_roots):
        self.monkeypatch, self.tk_roots = monkeypatch, tk_roots
        monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
        self.versions = {"brkraw": ["0.6.2", "0.6.3"], "brkraw-viewer": ["0.6.1", "0.7.0"],
                         "brkraw-fmri": ["0.1b1", "0.1b2"], "brkraw-bids": ["1.0", "2.0"], "uv": ["0.11.0", "0.14.0"]}
        self.installed = {"brkraw": "0.6.2", "brkraw-viewer": "0.6.1", "brkraw-fmri": "0.1b1", "brkraw-bids": "1.0"}
        self.world = {n: {v: [] for v in self.versions[n]} for n in self.installed}
        self.dists = {n: _dist(v) for n, v in self.installed.items()}
        self.offline = False
        self.env = upd.Environment(sys.executable, str(tmp_path / "env"), sys.executable)
        self.asked, self.steps, self.ran, self.errors = [], [], [], []
        self.answer, self.files = True, []
        entries = [svc.CatalogEntry("brkraw-fmri", "brkraw-fmri", ["viewer-extension"], index="testpypi",
                                    prerelease=True, description="fMRI tools for BrkRaw."),
                   svc.CatalogEntry("brkraw-bids", "brkraw-bids", ["cli", "hook"], description="BIDS export.")]
        self.plugins = [svc.InstalledPlugin("brkraw-bids", "1.0", ["cli", "hook"], ["bids"]),
                        svc.InstalledPlugin("brkraw-fmri", "0.1b1", ["viewer-extension"], ["fmri"])]
        self.uv = FakeUv(self.world, self.installed)
        self.updater = SimpleNamespace(
            prepare=lambda path, emit: self.steps.append(("prepare", json.loads(Path(path).read_text("utf-8")))),
            start_switch=lambda path: self.steps.append(("switch", path)))
        for owner, name, value in (
            (svc, "load_catalog", lambda *a, **k: (list(entries), "x")),
            (svc, "discover_installed", lambda *a, **k: list(self.plugins)),
            (svc, "is_extension_loaded", lambda name, dists=None: name == "brkraw-fmri"),
            (svc, "pip_missing_message", lambda **k: None),
            (svc, "build_command", lambda action, spec, **k: [action, spec]),
            (upd, "_distribution", lambda name: self.dists.get(name)),
            (upd, "installed_versions", lambda: dict(self.installed)),
            (upd, "environment", lambda: self.env),
            (upd, "pick_installer", lambda choice, env: UV),
            (upd, "installer_version", lambda plan: "0.11.0"),
            (upd, "fetch", self._fetch), (upd, "run_installer", self.uv),
            (upd, "load_updater", lambda: self.updater),
            (messagebox, "askokcancel", self._ask),
            (messagebox, "showerror", lambda _title, text, **k: self.errors.append(text)),
        ):
            monkeypatch.setattr(owner, name, value)

    def _fetch(self, url):
        if self.offline:
            raise OSError("no network")
        host, name = re.fullmatch(r"https://(test\.)?pypi\.org/pypi/([^/]+)/json", url).groups()
        assert bool(host) == (name == "brkraw-fmri"), url  # each package from its own index
        return _page(name, self.versions[name], host="test-files" if host else "files")

    def _ask(self, title, text, **_kw):
        self.asked.append((title, text))
        return self.answer

    def open(self, viewer=None):
        self.root = self.tk_roots()
        self.closed = []

        def close(before_end=None):
            self.closed.append(True)
            before_end()
            return True

        if viewer is not None:
            viewer(self.root)
        else:
            self.root.close_viewer = close
        self.win = open_plugin_manager(self.root, kinds=["viewer-extension"], runner=self._runner)
        self.panel = self.win.panel
        assert self.pump(lambda: "Looking" not in str(self.panel._newest_line.cget("text")))
        return self.panel

    def _runner(self, cmd, emit):
        self.ran.append(cmd)
        if "-r" in cmd:
            self.files.append(Path(cmd[cmd.index("-r") + 1]).read_text("utf-8"))
        return 0

    def pump(self, cond, timeout=10.0):
        end = time.monotonic() + timeout
        while not cond() and time.monotonic() < end:
            try:
                self.root.update()
            except tk.TclError:
                break  # the viewer is closed
            time.sleep(0.005)
        return cond()

    def press(self, text):
        """Press a button and wait until the update flow is over."""
        self.panel.buttons[text].invoke()
        assert self.pump(lambda: not self.panel._busy or bool(self.steps and self.steps[-1][0] == "switch"))

    def said(self):
        return str(self.panel._status.cget("text"))

    def cell(self, name, column):
        return str(self.panel._inst.set(name, column))


@pytest.fixture
def desk(monkeypatch, tmp_path, tk_roots):
    return Desk(monkeypatch, tmp_path, tk_roots)


def test_the_list_has_everything_with_its_newest_version(desk):
    panel = desk.open()  # opened for viewer extensions: the list still has all that an update touches
    assert list(panel._inst.get_children()) == ["brkraw", "brkraw-viewer", "brkraw-bids", "brkraw-fmri", "uv"]
    assert list(panel._avail.get_children()) == ["brkraw-fmri"]
    assert [desk.cell("brkraw", c) for c in ("version", "newest", "status")] == ["0.6.2", "0.6.3", "update available"]
    assert desk.cell("brkraw-fmri", "newest") == "0.1b2"  # its catalog entry is a pre-release on TestPyPI
    assert desk.cell("uv", "version") == "0.11.0" and desk.cell("uv", "newest") == "0.14.0"
    assert "not updated here" in desk.cell("uv", "status")
    assert panel._avail.set("brkraw-fmri", "status") == "update available"
    desk.versions["brkraw"] = ["0.6.2"]
    panel.buttons["Refresh"].invoke()
    assert desk.pump(lambda: desk.cell("brkraw", "status") == "up to date")


def test_without_a_network_the_window_works_as_before(desk):
    desk.offline = True
    panel = desk.open()
    assert {desk.cell(n, "status") for n in desk.installed} == {"not checked"}
    assert "not checked" in str(panel._newest_line.cget("text"))
    desk.press("Update all and restart")
    assert "could not be looked up" in desk.said() and not desk.asked and not desk.steps
    panel._inst.selection_set("brkraw-bids")
    panel.buttons["Update"].invoke()
    assert desk.pump(lambda: desk.ran == [["update", "brkraw-bids"]])


def test_the_window_can_close_while_it_looks_up(desk, monkeypatch):
    panel = desk.open()
    errors = []
    desk.root.tk.createcommand("bgerror", lambda message: errors.append(message))
    monkeypatch.setattr(upd, "fetch", lambda url: time.sleep(0.2) or desk._fetch(url))
    panel.buttons["Refresh"].invoke()
    desk.root.update()
    desk.win.destroy()
    end = time.monotonic() + 0.5
    desk.pump(lambda: time.monotonic() > end)
    assert errors == []


def test_update_with_nothing_chosen_says_what_to_choose(desk):
    panel = desk.open()
    panel.buttons["Update"].invoke()
    assert "Choose a package" in desk.said()
    panel.buttons["Remove"].invoke()
    assert "Choose a plugin" in desk.said()
    panel.buttons["Install"].invoke()
    assert "Choose a plugin" in desk.said()
    assert not desk.asked and not desk.ran


def test_one_choice_in_both_lists(desk):
    panel = desk.open()
    panel._inst.selection_set("brkraw")
    desk.root.update()
    panel._avail.selection_set("brkraw-fmri")
    desk.root.update()
    assert not panel._inst.selection() and panel._avail.selection() == ("brkraw-fmri",)
    panel._inst.selection_set("brkraw-bids")
    desk.root.update()
    assert not panel._avail.selection() and panel._inst.selection() == ("brkraw-bids",)


@pytest.mark.parametrize("name", ["brkraw", "brkraw-viewer", "uv"])
def test_remove_never_takes_the_viewer_or_the_installer(desk, name):
    panel = desk.open()
    panel._inst.selection_set(name)
    panel.buttons["Remove"].invoke()
    assert f"{name} is not removed here" in desk.said() and not desk.ran and not desk.asked


def test_a_source_checkout_and_the_installer_say_why_they_stay(desk):
    desk.dists["brkraw"] = _dist("0.6.2", direct={"dir_info": {"editable": True}})
    panel = desk.open()
    assert "source checkout" in desk.cell("brkraw", "status") and desk.cell("brkraw", "newest") == "0.6.3"
    for name, word in (("brkraw", "source checkout"), ("uv", "shared tool")):
        panel._inst.selection_set(name)
        panel.buttons["Update"].invoke()
        assert word in desk.said()
    assert not desk.asked and not desk.ran and not desk.uv.calls


def test_update_all_asks_once_then_prepares_closes_and_switches(desk):
    desk.open()
    desk.press("Update all and restart")
    (title, text), = desk.asked
    assert title == "Update" and "starts again" not in text  # not an environment of our installers
    for line in ("brkraw 0.6.2 -> 0.6.3", "brkraw-viewer 0.6.1 -> 0.7.0", "brkraw-fmri 0.1b1 -> 0.1b2",
                 "brkraw-bids 1.0 -> 2.0", "uv 0.11.0: not updated here",
                 "command to run after closing BrkRaw follows"):
        assert line in text
    assert [name for name, _ in desk.steps] == ["prepare", "switch"] and desk.closed == [True]
    plan, path = desk.steps[0][1], desk.steps[1][1]
    assert json.loads(Path(path).read_text("utf-8")) == plan
    assert {p["name"]: p["new"] for p in plan["packages"]} == {
        "brkraw": "0.6.3", "brkraw-viewer": "0.7.0", "brkraw-fmri": "0.1b2", "brkraw-bids": "2.0"}


def test_no_at_the_question_changes_nothing(desk):
    desk.open()
    desk.answer = False
    desk.press("Update all and restart")
    assert len(desk.asked) == 1 and not desk.steps and not desk.closed and desk.said() == "Nothing was updated."
    assert not Path(desk.env.prefix).exists()
    assert all(not b.instate(["disabled"]) for b in desk.panel.buttons.values())


def test_nothing_to_update_says_so(desk):
    for name, version in desk.installed.items():
        desk.versions[name] = [version]
    desk.versions["uv"] = ["0.11.0"]
    desk.open()
    desk.press("Update all and restart")
    assert "Nothing to update. Everything is up to date." in desk.said() and not desk.asked and not desk.uv.calls


@pytest.mark.parametrize("name,restarts", [("brkraw", True), ("brkraw-viewer", True), ("brkraw-fmri", True),
                                           ("brkraw-bids", False)])
def test_one_package_in_use_goes_with_a_restart(desk, name, restarts):
    panel = desk.open()
    panel._inst.selection_set(name)
    panel.buttons["Update"].invoke()
    if restarts:
        assert desk.pump(lambda: len(desk.steps) == 2)
        changed = [p["name"] for p in desk.steps[0][1]["packages"] if p["old"] != p["new"]]
        assert changed == [name] and not desk.ran
    else:
        assert desk.pump(lambda: desk.ran == [["update", name]])
        assert not desk.steps


def test_an_environment_that_cannot_be_written_is_left_alone(desk):
    desk.env.problem = "BrkRaw may not write to /env, so nothing is updated here."
    panel = desk.open()
    for name in ("brkraw", "brkraw-bids"):
        panel._inst.selection_set(name)
        panel.buttons["Update"].invoke()
        assert "may not write" in desk.said() and desk.said().endswith(f"--upgrade {name}")
    panel.buttons["Update all and restart"].invoke()
    assert "pip install" in desk.said()
    assert not desk.asked and not desk.ran and not desk.uv.calls


def _without_fmri(desk):
    desk.plugins = [p for p in desk.plugins if p.name != "brkraw-fmri"]


def _file_line(version):
    return f"brkraw-fmri @ {_wheel('brkraw-fmri', version, host='test-files')['url']}#sha256={'a' * 64}"


@pytest.mark.parametrize("button,column", [("Install", "avail"), ("Update", "avail"), ("Update", "inst")])
def test_one_plugin_of_testpypi_is_a_file_with_its_checksum(desk, monkeypatch, button, column):
    monkeypatch.setattr(svc, "is_extension_loaded", lambda name, dists=None: False)
    if column == "avail":
        _without_fmri(desk)
    panel = desk.open()
    getattr(panel, f"_{column}").selection_set("brkraw-fmri")
    panel.buttons[button].invoke()
    assert desk.pump(lambda: bool(desk.files) and not panel._running)
    line = _file_line("0.1b2")
    assert desk.files == [line + "\n"] and line in desk.asked[0][1]  # the question shows what the file says
    (cmd,), path = desk.ran, desk.ran[0][-1]
    upgrade = ["--upgrade"] if button == "Update" else []
    assert cmd == ["/uv", "--no-config", "pip", "install", "--python", UV.python, *upgrade,
                   "--index-url", "https://pypi.org/simple/", "-r", path]
    assert not os.path.exists(path) and not desk.steps


@pytest.mark.parametrize("typed", ["brkraw-fmri==0.1b1", "brkraw_fmri[viewer]", "brkraw-fmri @ https://x.org/y.whl"])
def test_install_by_name_takes_only_the_name_of_a_testpypi_package(desk, monkeypatch, typed):
    monkeypatch.setattr("tkinter.simpledialog.askstring", lambda *a, **k: typed)
    _without_fmri(desk)
    panel = desk.open()
    panel.buttons["Install by name..."].invoke()
    assert "comes from TestPyPI" in desk.said() and desk.said().endswith("Type just brkraw-fmri.")
    assert not desk.ran and not desk.asked


def test_install_by_name_takes_any_other_package_as_typed(desk, monkeypatch):
    monkeypatch.setattr("tkinter.simpledialog.askstring", lambda *a, **k: " some-tool==1.2 ")
    panel = desk.open()
    panel.buttons["Install by name..."].invoke()
    assert desk.pump(lambda: desk.ran == [["install", "some-tool==1.2"]])


def test_the_command_for_a_file_runs_without_settings_that_add_an_index(desk, monkeypatch):
    seen = []

    def popen(cmd, **kw):
        seen.append((cmd, kw["env"]))
        return SimpleNamespace(stdout=[], wait=lambda: 0)

    monkeypatch.setenv("UV_EXTRA_INDEX_URL", "https://test.pypi.org/simple/")
    monkeypatch.setattr(svc.subprocess, "Popen", popen)
    _without_fmri(desk)
    panel = desk.open()
    panel._runner = svc.subprocess_runner
    panel._avail.selection_set("brkraw-fmri")
    panel.buttons["Install"].invoke()
    assert desk.pump(lambda: bool(seen) and not panel._running)
    assert seen[0][0][0] == "/uv" and "UV_EXTRA_INDEX_URL" not in seen[0][1] and "PATH" in seen[0][1]


def test_a_plugin_of_testpypi_without_an_address_is_not_installed(desk, monkeypatch):
    monkeypatch.setattr(svc, "is_extension_loaded", lambda name, dists=None: False)
    panel = desk.open()
    panel._avail.selection_set("brkraw-fmri")
    panel.buttons["Install"].invoke()
    assert "already installed" in desk.said()
    for version, offline, word in (("0.1b1", False, "up to date"), ("0.1b2", True, "could not be looked up")):
        desk.versions["brkraw-fmri"], desk.offline = [version], offline
        panel._inst.selection_set("brkraw-fmri")
        desk.press("Update")
        assert word in desk.said()
    assert not desk.ran and not desk.asked


def test_a_file_of_testpypi_is_never_an_older_version():
    row = upd.look_up(upd.Package("x", "0.2", index="testpypi"), lambda _url: _page("x", ["0.1"]))
    with pytest.raises(upd.UpdateProblem, match="up to date"):
        upd.file_line(row)


def test_no_at_the_command_leaves_no_file(desk, monkeypatch):
    made, write = [], upd.write_requirements
    monkeypatch.setattr(upd, "write_requirements", lambda text: made.append(write(text)) or made[-1])
    _without_fmri(desk)
    desk.answer = False
    panel = desk.open()
    panel._avail.selection_set("brkraw-fmri")
    desk.press("Install")
    assert len(desk.asked) == 1 and not desk.ran and made and not os.path.exists(made[0])


def test_the_dry_run_reads_a_requirements_file(monkeypatch):
    seen = []

    def run(cmd, **kw):
        seen.append((cmd, Path(cmd[-1]).read_text("utf-8"), kw["input"]))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(upd.subprocess, "run", run)
    line = _file_line("0.1b2")
    for tool in (UV, svc.InstallerPlan("pip", OWN.python)):
        upd.run_installer(*upd.resolve_command(OWN, tool, [line], ["brkraw-fmri"]))
    assert len(seen) == 2
    for cmd, text, given in seen:
        assert cmd[-2] == "-r" and text == line + "\n" and given == "" and line not in cmd
        assert not os.path.exists(cmd[-1])


@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("button,name", [("Install", "brkraw-fmri"), ("Update", "brkraw-fmri"),
                                         ("Install by name...", "typed"), ("Remove", "brkraw-bids")])
def test_no_command_runs_in_an_environment_that_is_not_changed(desk, monkeypatch, managed, button, name):
    desk.env.problem, desk.env.managed = "This place is not changed.", managed
    monkeypatch.setattr("tkinter.simpledialog.askstring", lambda *a, **k: name)
    _without_fmri(desk)
    panel = desk.open()
    if name == "brkraw-fmri":  # listed under Available and not installed
        panel._avail.selection_set(name)
    elif button == "Remove":
        panel._inst.selection_set(name)
    desk.press(button)
    said = desk.said()
    assert said.startswith("This place is not changed.") and not desk.ran and not desk.asked and not desk.errors
    command = said.splitlines()[-1]
    assert command.startswith("python3 -m pip " if managed else "/uv pip ")
    assert ("uninstall" in command) == (button == "Remove") and ("--upgrade" in command) == (button == "Update")
    if name == "brkraw-fmri":
        assert _file_line("0.1b2") in said.splitlines() and command.endswith(" -r requirements.txt")
    else:
        assert command.endswith(f" {name}")


def test_without_an_address_no_command_names_a_package_of_testpypi(desk):
    desk.env.problem = "This place is not changed."
    _without_fmri(desk)
    desk.offline = True
    panel = desk.open()
    panel._avail.selection_set("brkraw-fmri")
    desk.press("Install")
    assert desk.said() == ("This place is not changed. TestPyPI gave no file for brkraw-fmri, "
                           "so there is no command for it.")
    assert not desk.ran and not desk.asked


def test_a_failed_preparation_keeps_the_viewer_open(desk):
    class UpdateFailed(Exception):
        pass

    def prepare(_path, emit):
        emit("Building the new version...")
        raise UpdateFailed("The new version did not start. Nothing was changed.")

    desk.updater.prepare = prepare
    panel = desk.open()
    desk.press("Update all and restart")
    assert desk.said() == "The new version did not start. Nothing was changed." and desk.errors == [desk.said()]
    assert not desk.closed and not desk.steps
    assert "Building the new version..." in panel._log.get("1.0", "end")
    assert all(not b.instate(["disabled"]) for b in panel.buttons.values())


def test_buttons_rest_while_an_update_is_prepared(desk):
    release = threading.Event()
    desk.updater.prepare = lambda _path, _emit: release.wait(10)
    panel = desk.open()
    panel.buttons["Update all and restart"].invoke()
    assert desk.pump(lambda: bool(desk.asked))
    assert all(b.instate(["disabled"]) for b in panel.buttons.values())
    other = open_plugin_manager(desk.root).panel  # a second window does not start another one
    other.buttons["Update all and restart"].invoke()
    assert "still runs" in str(other._status.cget("text"))
    release.set()
    assert desk.pump(lambda: bool(desk.steps)) and len(desk.asked) == 1


def test_an_environment_updated_by_hand_gets_the_command_and_no_word_of_a_restart(desk):
    class UpdateFailed(Exception):
        pass

    def start_switch(_path):
        raise UpdateFailed("close BrkRaw and run this command: /uv pip install x")

    desk.updater.start_switch = start_switch
    panel = desk.open()
    desk.press("Update all and restart")
    assert desk.said().endswith("run this command: /uv pip install x") and desk.errors == [desk.said()]
    assert "starts again" not in panel._log.get("1.0", "end")


# -- closing the plugin window -------------------------------------------------------------------------------------


def _close_by(desk, way):
    if way == "button":
        desk.panel.close_button.invoke()
    elif way == "esc":
        desk.win.focus_force()
        desk.root.update()
        desk.panel._inst.focus_force()
        desk.root.update()
        desk.panel._inst.event_generate("<Escape>")
    else:
        desk.win.tk.call(desk.win.protocol("WM_DELETE_WINDOW"))


def _slow_prepare(desk):
    """A preparation that waits in its first step; ``ended`` gets how it went on."""
    release, ended = threading.Event(), []

    def prepare(_path, emit):
        emit("Building the new version...")
        release.wait(10)
        try:
            emit("Trying the new version")
        except OSError:  # as updater.prepare: what was built is removed
            ended.append("stopped")
            raise
        ended.append("ready")

    desk.updater.prepare = prepare
    return release, ended


def _start_preparing(desk):
    desk.panel.buttons["Update all and restart"].invoke()
    assert desk.pump(lambda: "Building" in desk.said())


@pytest.mark.parametrize("way", ["button", "esc", "frame"])
@pytest.mark.parametrize("stop", [False, True])
def test_closing_while_an_update_is_prepared_asks_once(desk, monkeypatch, way, stop):
    asked = []
    monkeypatch.setattr(messagebox, "askyesno", lambda title, text, **_kw: asked.append(text) or stop)
    release, ended = _slow_prepare(desk)
    desk.open()
    _start_preparing(desk)
    _close_by(desk, way)
    assert desk.pump(lambda: bool(asked)) and len(asked) == 1 and "Stop the update" in asked[0]
    assert bool(desk.win.winfo_exists()) != stop
    release.set()
    assert desk.pump(lambda: bool(ended) and (stop or bool(desk.steps)))
    assert ended == ["stopped" if stop else "ready"]
    assert [name for name, _ in desk.steps] == ([] if stop else ["switch"])
    assert bool(desk.closed) != stop and desk.pump(lambda: not getattr(desk.root, "_brkraw_update_runs"))


def test_an_update_that_gets_ready_while_the_question_is_open_waits_for_the_answer(desk, monkeypatch):
    release, ended = _slow_prepare(desk)

    def ask(_title, _text, **_kw):
        release.set()
        until = time.monotonic() + 0.5
        desk.pump(lambda: bool(ended) and time.monotonic() > until)
        assert ended == ["ready"] and not desk.steps and not desk.closed
        return True

    monkeypatch.setattr(messagebox, "askyesno", ask)
    desk.open()
    _start_preparing(desk)
    _close_by(desk, "button")
    until = time.monotonic() + 0.3
    desk.pump(lambda: time.monotonic() > until)
    assert not desk.win.winfo_exists() and not desk.steps and not desk.closed


@pytest.mark.parametrize("way", ["button", "esc", "frame"])
def test_closing_with_no_update_under_way_does_not_ask(desk, monkeypatch, way):
    asked = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(a) or False)
    desk.open()
    desk.answer = False
    desk.press("Update all and restart")  # declined: nothing is prepared any more
    _close_by(desk, way)
    assert desk.pump(lambda: not desk.win.winfo_exists()) and not asked


# -- closing the viewer --------------------------------------------------------------------------------------------


def _viewer(desk, answer, order):
    """A real main window on the root; its unsaved-labels question gives ``answer``."""
    from brkraw_viewer.app.controller import ViewerController
    from brkraw_viewer.ui.main import MainWindow

    def build(root):
        ctrl = ViewerController()
        ctrl.on_confirm_close = lambda: order.append("question") or answer
        ctrl.on_save_session = lambda: order.append("save")
        ctrl.on_close = lambda: order.append("end")
        desk.main = MainWindow(root, ctrl)

    return build


def _is_open(root):
    try:
        return bool(root.winfo_exists())
    except tk.TclError:
        return False


def test_cancel_at_the_unsaved_labels_updates_nothing(desk):
    order = []
    desk.open(_viewer(desk, False, order))
    desk.press("Update all and restart")
    assert order == ["question"] and [name for name, _ in desk.steps] == ["prepare"]
    assert _is_open(desk.root) and "nothing was updated" in desk.said()


def test_the_viewer_closes_the_ordinary_way_before_the_switch(desk):
    order = []
    desk.updater.start_switch = lambda path: (order.append("switch"), desk.steps.append(("switch", path)))
    desk.open(_viewer(desk, True, order))
    desk.press("Update all and restart")
    assert order == ["question", "switch", "save", "end"] and not _is_open(desk.root)


def test_a_switch_that_does_not_start_keeps_the_viewer(desk):
    order = []

    def start_switch(_path):
        raise OSError("no process")

    desk.updater.start_switch = start_switch
    desk.open(_viewer(desk, True, order))
    desk.press("Update all and restart")
    assert order == ["question"] and _is_open(desk.root) and "before anything was changed" in desk.said()


# -- size ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("scale", [1, 2])
def test_both_lists_and_all_buttons_fit(desk, monkeypatch, scale):
    monkeypatch.setattr(tk.Misc, "winfo_screenwidth", lambda self: 1920)
    monkeypatch.setattr(tk.Misc, "winfo_screenheight", lambda self: 1080)

    def larger(root):
        root.close_viewer = lambda before_end=None: True
        for name in ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkFixedFont"):
            font = tkfont.Font(root=root, name=name, exists=True)
            font.configure(size=int(font.actual("size")) * scale)

    panel = desk.open(larger)
    for _ in range(5):
        desk.root.update()
    win = desk.win
    assert win.winfo_width() <= 1920 and win.winfo_height() <= 1080
    right, bottom = win.winfo_rootx() + win.winfo_width(), win.winfo_rooty() + win.winfo_height()
    for text, button in panel.buttons.items():
        assert button.winfo_ismapped() and button.winfo_width() >= button.winfo_reqwidth(), text
        assert button.winfo_height() >= button.winfo_reqheight(), text
        assert button.winfo_rootx() + button.winfo_width() <= right, text
        assert button.winfo_rooty() + button.winfo_height() <= bottom, text
    linespace = tkfont.Font(root=desk.root, name="TkDefaultFont", exists=True).metrics("linespace")
    for tree in (panel._inst, panel._avail):
        assert sum(int(tree.column(c, "width")) for c in ("#0", *tree.cget("columns"))) <= tree.winfo_width() + 2
        assert tree.winfo_rootx() + tree.winfo_width() <= right
        rows = [tree.bbox(item) for item in tree.get_children()[:3]]
        assert all(rows) and all(box[3] >= linespace for box in rows)  # shown, and no text cut
    assert panel._status.winfo_rooty() + panel._status.winfo_height() <= bottom
