"""The updater: a failure or a stop at every step leaves an installation that starts.

No network: a fake uv installs small packages from a fake index into real virtual environments, in folders
with spaces and non-ASCII names.
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

import pytest

from brkraw_viewer.app.services import updater
from brkraw_viewer.app.services import updates as upd

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fake uv is a shell script")

FAKE_UV = r'''
import json, os, re, shutil, sys, venv
WORLD, VERSION = sys.argv[1], sys.argv[2]
args = sys.argv[3:]
with open(os.path.join(WORLD, "calls.jsonl"), "a", encoding="utf-8") as out:
    out.write(json.dumps({"args": args, "env": dict(os.environ)}) + "\n")
fail = open(os.path.join(WORLD, "fail.txt"), encoding="utf-8").read()
norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()
if "UV_NO_CONFIG" in os.environ:  # called by the updater: write into its folders, as the real ones do
    for key in ("TMPDIR", "UV_CACHE_DIR"):
        if os.path.isdir(os.environ[key]):
            open(os.path.join(os.environ[key], "used"), "w").close()

def site(python):
    base = os.path.join(os.path.dirname(os.path.dirname(python)), "lib")
    return os.path.join(base, "python%d.%d" % sys.version_info[:2], "site-packages")

def remove(folder, name):
    for item in os.listdir(folder):
        if item.endswith(".dist-info") and norm(item[:-10].rsplit("-", 1)[0]) == norm(name):
            for line in open(os.path.join(folder, item, "RECORD"), encoding="utf-8").read().splitlines():
                path = os.path.join(folder, line.split(",")[0])
                if os.path.lexists(path):
                    os.unlink(path)
            shutil.rmtree(os.path.join(folder, item), ignore_errors=True)

def install(folder, name, version):
    source = os.path.join(WORLD, "index", "%s==%s.json" % (norm(name), version))
    if not os.path.isfile(source):
        print("  x No solution found: there is no %s==%s" % (name, version))
        sys.exit(1)
    entry = json.load(open(source, encoding="utf-8"))
    if entry["source"] and binary != ":all:":
        print("compiling %s" % name)
    elif entry["source"]:  # the words of uv 0.11
        print("  x No solution found when resolving dependencies:\n      Because %s==%s has no\n"
              "      usable wheels and you require it, your requirements are unsatisfiable." % (name, version))
        sys.exit(1)
    for other in entry["requires"]:
        install(folder, *other.split("=="))
    remove(folder, name)
    info = "%s-%s.dist-info" % (name.replace("-", "_"), entry["really"] or version)
    files = dict(entry["files"])
    files[info + "/METADATA"] = "Metadata-Version: 2.1\nName: %s\nVersion: %s\n%s" % (
        name, entry["really"] or version, "".join("Requires-Dist: %s\n" % r for r in entry["requires"]))
    files[info + "/RECORD"] = "".join(f + ",,\n" for f in [*files, info + "/RECORD"])
    for path, text in files.items():
        path = os.path.join(folder, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.lexists(path):
            os.unlink(path)
        with open(path, "w", encoding="utf-8") as out:
            out.write(text)
        if path.endswith("bin/uv"):
            os.chmod(path, 0o755)

def option(name):
    if name in args:
        at = args.index(name)
        value = args[at + 1]
        del args[at:at + 2]
        return value

if args == ["--version"]:
    print("uv %s (fake)" % VERSION)
elif args[0] == "venv":
    if fail == "venv":
        print("error: disk full"); sys.exit(2)
    venv.create(args[-1], symlinks=True)
elif args[0] == "pip":
    folder = option("--target")
    python = option("--python") or sys.executable
    binary = option("--only-binary")
    folder = folder or site(python)
    os.makedirs(folder, exist_ok=True)
    wanted = option("-r")
    specs = [a for a in args[2:] if not a.startswith("-")]
    if wanted:
        specs += open(wanted, encoding="utf-8").read().splitlines()
    for number, spec in enumerate(specs if args[1] == "install" else []):
        if "://" in spec:
            name = spec.split(" @ ")[0]
            version = spec.split("#")[0].rsplit("/", 1)[1].split("-")[1]
        else:
            name, version = spec.split("==")
        if fail == "half" and number == 1:
            print("error: connection reset"); sys.exit(2)
        install(folder, name, version)
'''

FAKE_TK = '''
class TclError(Exception): pass
class _Interp:
    def __init__(self, root): self.root = root
    def call(self, *args): return "handler" if self.root.handler else ""
    def eval(self, name): self.root.handler()
class Misc:
    def mainloop(self, n=0):
        while self.timers and self.open: self.timers.pop(0)()
class Tk(Misc):
    _w = "."
    def __init__(self): self.timers, self.open, self.handler, self.tk = [], True, None, _Interp(self)
    def after(self, ms, call): self.timers.append(call)
    def withdraw(self): pass
    def deiconify(self): raise RuntimeError("the window of the trial was shown")
    def protocol(self, name, call): self.handler = call
    def winfo_exists(self): return self.open
    def destroy(self): self.open = False
'''

FAKE_CLI = '''
import os
BROKEN = {broken!r}
def main(argv):
    if argv == ["viewer", "--help"]:
        if BROKEN == "help": raise ImportError("no module named gone")
        raise SystemExit(0)
    assert argv == ["viewer"] and "BRKRAW_PATH" not in os.environ
    assert os.path.join("update", "trial") in os.environ["BRKRAW_CONFIG_HOME"].replace("brkraw-update", "update")
    import tkinter
    if BROKEN == "nowindow": return 0
    root = tkinter.Tk()
    if BROKEN == "window": raise RuntimeError("no picture engine")
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.deiconify()
    root.mainloop()
    return 0
'''

# Stands for the launcher of the installers: notes which version it started, and with which uv.
STARTER = '''
import os, sys, time
from importlib import metadata
from brkraw import cli
with open(sys.argv[1], "a", encoding="utf-8") as out:
    out.write(metadata.version("brkraw") + " " + os.environ.get("BRKRAW_UV", "-") + "\\n")
if cli.BROKEN == "start": sys.exit(3)
time.sleep(float(sys.argv[2]))
'''


class Stopped(BaseException):
    """Stands for a kill or a power failure: nothing of the updater runs after it."""


class Ui:
    def __init__(self, *answers):
        self.answers, self.said, self.asked, self.failed = list(answers), [], [], []

    def say(self, text):
        self.said.append(text)

    def ask(self, text, yes, no):
        self.asked.append(text)
        answer = self.answers.pop(0)
        return answer() if callable(answer) else answer

    def fail(self, text):
        self.failed.append(text)


class World:
    """An installation with version 1.0 of everything, and an index with what a test puts into it."""

    def __init__(self, tmp: Path, mode: str = "app", app: Path | None = None):
        self.tmp, self.mode = tmp, mode
        self.app = app or tmp / "Application Support \u00fc\ud55c" / "BrkRaw"
        self.prefix = self.app / "tools" / "brkraw"
        self.started = tmp / "started.txt"
        self.plan_path = tmp / "plan.json"
        (tmp / "index").mkdir()
        (tmp / "fail.txt").write_text("")
        (tmp / "starter.py").write_text(STARTER)
        (tmp / "fake_uv.py").write_text(FAKE_UV)
        self.prefix.parent.mkdir(parents=True)
        self.uv = self.app / "uv"
        self.uv.write_text(self.uv_script("0.9"))
        self.uv.chmod(0o755)
        self.release("uv", "0.14", files={"bin/uv": self.uv_script("0.14")})
        self.release("helper", "1.0", files={"helper.py": "V = 1\n"})
        self.release("brkraw", "1.0", requires=["helper==1.0"])
        self.release("brkraw-viewer", "1.0")
        self.release("brkraw-plug", "1.0", files={"brkraw_plug/panel.py": "ONE = 1\n"})
        self.call("venv", str(self.prefix))
        self.python = self.prefix / "bin" / "python"
        self.call("pip", "install", "--python", str(self.python), "brkraw==1.0", "brkraw-viewer==1.0",
                  "brkraw-plug==1.0")
        (tmp / "calls.jsonl").write_text("")

    def uv_script(self, version: str) -> str:
        base = getattr(sys, "_base_executable", None) or sys.executable
        return f'#!/bin/sh\nexec "{base}" "{self.tmp}/fake_uv.py" "{self.tmp}" {version} "$@"\n'

    def link_uv(self) -> Path:
        """``<app>/uv`` as a link a user put there; returns what it points to."""
        target = self.tmp / "uv of the user"
        self.uv.rename(target)
        self.uv.symlink_to(target)
        return target

    def call(self, *args: str) -> None:
        subprocess.run([str(self.uv), *args], check=True)

    def site(self, prefix: Path | None = None) -> Path:
        return (prefix or self.prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "site-packages"

    def release(self, name: str, version: str, broken: str = "", files=None, requires=(), really: str = "",
                source: bool = False) -> None:
        if files is None:
            files = {name.replace("-", "_") + "/__init__.py": f"VERSION = {version!r}\n"}
        if name == "brkraw":
            files["brkraw/cli.py"] = FAKE_CLI.format(broken=broken)
            files["first.pth"] = "import os, sys; sys.path.insert(0, os.path.join(sitedir, 'fake'))\n"
            files["fake/tkinter/__init__.py"] = FAKE_TK
        (self.tmp / "index" / f"{name}=={version}.json").write_text(
            json.dumps({"files": files, "requires": list(requires), "really": really, "source": source}))

    def newer(self, broken: str = "") -> None:
        """Version 2.0 of everything; ``broken`` says what does not work in it."""
        plug = "raise ImportError('needs brkraw 1')\n" if broken == "import" else "TWO = 2\n"
        self.release("helper", "2.0", files={"helper.py": "V = 2\n"})
        self.release("extra", "1.0", files={"extra.py": ""})
        self.release("brkraw", "2.0", broken=broken, requires=["helper==2.0", "extra==1.0"])
        self.release("brkraw-viewer", "2.0", really="1.9" if broken == "version" else "")
        self.release("brkraw-plug", "2.0", files={"brkraw_plug/panel.py": plug}, source=broken == "nowheel")

    def plan(self, **change) -> Path:
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        names = ("brkraw", "brkraw-viewer", "brkraw-plug")
        plan = {
            "schema": 1, "mode": self.mode, "python": str(self.python),
            "base_python": getattr(sys, "_base_executable", None) or sys.executable,
            "prefix": str(self.prefix), "app": str(self.app),
            "installer": {"kind": "uv", "path": str(self.uv), "version": "0.9",
                          "new_version": "0.14" if self.mode == "app" else None},
            "packages": [{"name": n, "old": "1.0", "new": "2.0", "spec": f"{n}==2.0"} for n in names],
            "imports": ["brkraw_plug.panel"],
            "restart": {"argv": [str(self.python), str(self.tmp / "starter.py"), str(self.started), "0"],
                        "cwd": str(self.app)},
            "viewer_pid": ended.pid, "log": str(self.root / "update.log"),
        }
        plan.update(change)
        self.plan_path.write_text(json.dumps(plan))
        return self.plan_path

    @property
    def root(self) -> Path:
        return self.app if self.mode == "app" else self.prefix

    def versions(self) -> dict:
        """What is installed, as files (not what a program says about it)."""
        found = {}
        for item in self.site().glob("*.dist-info"):
            name, _, version = item.name[: -len(".dist-info")].rpartition("-")
            found[name] = version
        return found

    def files(self) -> dict:
        """Every file of the environment with its text, without compiled files, our own folder and the log."""
        found = {}
        for path in sorted(self.prefix.rglob("*")):
            name = path.relative_to(self.prefix).as_posix()
            if "__pycache__" in name or name.startswith("brkraw-update") or name == "update.log" or path.is_dir():
                continue
            found[name] = os.readlink(path) if path.is_symlink() else path.read_bytes()
        return found

    def starts(self) -> list:
        return [line.split()[0] for line in self.started.read_text().splitlines()] if self.started.exists() else []

    def log(self) -> str:
        """What the updater wrote, for the message of a failed check."""
        path = self.root / "update.log"
        return path.read_text(encoding="utf-8") if path.exists() else "no log"

    def calls(self) -> list:
        return [json.loads(line) for line in (self.tmp / "calls.jsonl").read_text().splitlines()]


OLD = {"brkraw": "1.0", "brkraw_viewer": "1.0", "brkraw_plug": "1.0", "helper": "1.0"}
NEW = {"brkraw": "2.0", "brkraw_viewer": "2.0", "brkraw_plug": "2.0", "helper": "2.0", "extra": "1.0"}


@pytest.fixture(autouse=True)
def _short_waits(monkeypatch):
    monkeypatch.setattr(updater, "CLOSE_SECONDS", 0.5)
    monkeypatch.setattr(updater, "SETTLE_SECONDS", 0.5)
    monkeypatch.setattr(updater, "WATCH_SECONDS", 20.0)  # the starter ends by itself; only an error counts
    for name in ("BRKRAW_UV", "PYTHONPATH", "PYTHONHOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BRKRAW_PATH", "/a/study")


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    made.newer()
    return made


def _next(world: World) -> Path:
    return world.prefix.with_name("brkraw.next")


def _old(world: World) -> Path:
    return world.prefix.with_name("brkraw.old")


# ---- the module and the plan ----
def test_only_the_standard_library_is_imported():
    tree = ast.parse(Path(updater.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add("." if node.level else node.module.split(".")[0])
    # brkraw.cli is imported in the environment that is tried, never by the updater itself.
    assert names - {"brkraw"} <= (set(getattr(sys, "stdlib_module_names", names)) | {"__future__"})
    top = {node.module for node in tree.body if isinstance(node, ast.ImportFrom)}
    assert not any(module.startswith("brkraw") for module in top)


def _package(**change):
    return [{"name": "brkraw", "old": "1.0", "new": "2.0", "spec": "brkraw==2.0", **change}]


@pytest.mark.parametrize("change, said", [
    ({"schema": 2}, "unknown schema 2"),
    ({"schema": None}, "unknown schema"),
    ({"mode": "both"}, "mode"),
    ({"prefix": "/usr"}, "prefix"),
    ({"python": "python"}, "python"),
    ({"installer": {"kind": "pip"}}, "installer"),
    ({"packages": []}, "packages"),
    ({"packages": _package(spec="brkraw")}, "source of brkraw"),
    ({"packages": _package(spec="brkraw==3.0")}, "source of brkraw"),
    ({"packages": _package(spec="https://example.org/brkraw-2.0.whl")}, "source of brkraw"),
    ({"packages": _package(spec="http://example.org/brkraw-2.0.whl#sha256=" + "0" * 64)}, "source of brkraw"),
    ({"packages": _package(name="--index-url", spec="--index-url==2.0")}, "package"),
    ({"imports": ["os; print()"]}, "imports"),
    ({"restart": {"argv": []}}, "restart"),
    ({"viewer_pid": 0}, "viewer_pid"),
])
def test_a_plan_that_is_not_understood_is_refused(world, change, said):
    path = world.plan(**change)
    for start in (lambda: updater.prepare(path, print), lambda: updater.start_switch(path)):
        with pytest.raises(updater.UpdateFailed, match=said):
            start()
    assert world.versions() == OLD and not world.calls()


def test_a_plan_that_is_no_json_is_refused(tmp_path):
    (tmp_path / "p.json").write_text("{")
    with pytest.raises(updater.UpdateFailed, match="cannot be read"):
        updater.prepare(tmp_path / "p.json", print)


def test_a_log_outside_the_folder_is_kept_inside(world, tmp_path):
    plan = updater.load_plan(world.plan(log=str(tmp_path / "elsewhere.log")))
    assert plan.log == str(world.app / "update" / "update.log")


# ---- B1 ----
def test_prepare_builds_and_tries_beside_the_present_one(world, monkeypatch):
    for name in ("UV_EXTRA_INDEX_URL", "UV_INDEX", "UV_FIND_LINKS", "PIP_EXTRA_INDEX_URL", "UV_PYTHON"):
        monkeypatch.setenv(name, "https://test.example.org/simple")
    before, lines = world.files(), []
    updater.prepare(world.plan(), lines.append)
    assert world.files() == before and world.uv.read_text() == world.uv_script("0.9")
    assert (_next(world) / updater.READY).is_file()
    assert (world.site(_next(world)) / "brkraw_viewer-2.0.dist-info").is_dir()
    assert lines[-1] == "The new version is ready" and all("\n" not in line for line in lines)
    calls = world.calls()
    assert [call["args"][0] for call in calls] == ["pip", "--version", "venv", "pip"]
    assert "--relocatable" in calls[2]["args"]
    _nothing_is_compiled(world, 2)
    for call in calls:
        assert not any(key in call["env"] for key in
                       ("UV_EXTRA_INDEX_URL", "UV_INDEX", "UV_FIND_LINKS", "PIP_EXTRA_INDEX_URL", "UV_PYTHON"))
        assert call["env"]["UV_CACHE_DIR"] == str(world.app / "cache") and call["env"]["UV_NO_CONFIG"] == "1"
        assert not any("index" in arg and arg.startswith("--") for arg in call["args"])


def _nothing_is_compiled(world: World, installs: int) -> None:
    """Every installation allows wheels only, in the way its installer reads it."""
    found = [call["args"] for call in world.calls() if call["args"][:2] == ["pip", "install"]]
    assert len(found) == installs
    for args in found:
        assert args[args.index("--only-binary") + 1] == ":all:"


def test_an_address_goes_to_the_installer_with_its_sha256(world, monkeypatch):
    seen = {}
    run = updater._run

    def spy(cmd, *args):
        if "-r" in cmd:
            seen["text"] = Path(cmd[cmd.index("-r") + 1]).read_text(encoding="utf-8")
        return run(cmd, *args)

    monkeypatch.setattr(updater, "_run", spy)
    address = "https://files.example.org/x/brkraw_plug-2.0-py3-none-any.whl#sha256=" + "a" * 64
    packages = json.loads(world.plan().read_text())["packages"]
    packages[2]["spec"] = address
    updater.prepare(world.plan(packages=packages), lambda line: None)
    # A requirements file: given as an argument, uv takes an address without looking at its sha256.
    assert seen["text"].splitlines() == ["brkraw==2.0", "brkraw-viewer==2.0", f"brkraw-plug @ {address}"]


@pytest.mark.parametrize("step, said", [
    ("nouv", "installer uv 0.14 could not be fetched"),
    ("baduv", "uv 0.14 does not run"),
    ("venv", "disk full"),
    ("half", "connection reset"),
    ("nopackage", "there is no brkraw-plug==2.0"),
    ("nowheel", "no ready-made package (wheel) of brkraw-plug==2.0 for this computer"),
    ("version", "brkraw-viewer is 1.9, not 2.0"),
    ("help", "does not start: ImportError: no module named gone"),
    ("window", "cannot open its window: RuntimeError: no picture engine"),
    ("nowindow", "no window was opened"),
    ("import", "plugin does not work with the new version: brkraw_plug.panel: ImportError: needs brkraw 1"),
])
def test_a_failure_while_preparing_touches_nothing(world, step, said):
    world.newer(step)
    index = world.tmp / "index"
    if step == "nouv":
        (index / "uv==0.14.json").unlink()
    elif step == "baduv":
        world.release("uv", "0.14", files={"bin/uv": world.uv_script("0.13")})
    elif step == "nopackage":
        (index / "brkraw-plug==2.0.json").unlink()
    elif step in ("venv", "half"):
        (world.tmp / "fail.txt").write_text(step)
    before = world.files()
    with pytest.raises(updater.UpdateFailed) as failure:
        updater.prepare(world.plan(), lambda line: None)
    assert said in str(failure.value) and "Nothing was changed" in str(failure.value)
    assert str(world.app / "update.log") in str(failure.value)
    assert world.files() == before and world.uv.read_text() == world.uv_script("0.9")
    assert not _next(world).exists() and not _old(world).exists()
    with pytest.raises(updater.UpdateFailed, match="not complete"):
        updater.start_switch(world.plan())


def test_a_step_that_never_ends_is_ended(world, monkeypatch):
    monkeypatch.setattr(updater, "TRY_SECONDS", 5.0)
    files = {"brkraw_plug/panel.py": "import time\ntime.sleep(600)\n"}
    world.release("brkraw-plug", "2.0", files=files)
    began = time.monotonic()
    with pytest.raises(updater.UpdateFailed, match="no answer within 5 seconds"):
        updater.prepare(world.plan(), lambda line: None)
    assert time.monotonic() - began < 60


def test_two_updates_at_once(world):
    path = world.plan()
    with updater._lock(updater.load_plan(path).work):
        with pytest.raises(updater.UpdateFailed, match="Another update"):
            updater.prepare(path, lambda line: None)


# ---- B2, B3 ----
def test_switch_puts_the_new_version_in_place(world):
    path = world.plan()
    updater.prepare(path, lambda line: None)
    ui = Ui()
    assert updater.run_switch(path, ui) == "updated"
    assert world.versions() == NEW and not ui.failed and not ui.asked
    assert world.uv.read_text() == world.uv_script("0.14")
    assert world.started.read_text() == f"2.0 {world.uv}\n"
    assert sorted(p.name for p in world.prefix.parent.iterdir()) == ["brkraw"]
    assert sorted(p.name for p in world.app.iterdir()) == ["tools", "update", "update.log", "uv"]


def test_a_viewer_that_keeps_running_is_a_good_start(world, monkeypatch):
    monkeypatch.setattr(updater, "WATCH_SECONDS", 1.0)
    restart = {"argv": [str(world.python), str(world.tmp / "starter.py"), str(world.started), "4"], "cwd": "/not/there"}
    path = world.plan(restart=restart)
    updater.prepare(path, lambda line: None)
    assert updater.run_switch(path, Ui()) == "updated"


@pytest.mark.parametrize("linked", [False, True], ids=["uv is a file", "uv is a link"])
@pytest.mark.parametrize("failing", ["to old", "to brkraw", "uv", "start"])
def test_a_failure_in_the_switch_brings_the_old_version_back(world, monkeypatch, failing, linked):
    target = world.link_uv() if linked else None
    if failing == "start":
        world.newer("start")
    before = world.files()
    path = world.plan()
    updater.prepare(path, lambda line: None)
    rename, replace = os.rename, os.replace

    def bad_rename(source, target):
        if (failing, os.path.basename(source)) in (("to old", "brkraw"), ("to brkraw", "brkraw.next")):
            raise PermissionError("in use")
        rename(source, target)

    def bad_replace(source, target):
        if failing == "uv" and "uv-new" in str(source):
            raise PermissionError("in use")
        replace(source, target)

    monkeypatch.setattr(os, "rename", bad_rename)
    monkeypatch.setattr(os, "replace", bad_replace)
    ui = Ui()
    assert updater.run_switch(path, ui) == "restored"
    assert world.files() == before and world.uv.read_text() == world.uv_script("0.9")
    assert world.uv.is_symlink() == linked and not os.path.lexists(_uv_old(world))
    if target:
        assert os.readlink(world.uv) == str(target) and target.read_text() == world.uv_script("0.9")
    assert not _old(world).exists() and not _next(world).exists()
    assert "The version before is running again" in ui.failed[0] and str(world.app / "update.log") in ui.failed[0]
    assert ("ended with error 3" if failing == "start" else "in use") in ui.failed[0]
    updater._until(lambda: world.starts()[-1:] == ["1.0"], 20)
    assert world.starts() == (["2.0", "1.0"] if failing == "start" else ["1.0"])


def test_without_a_uv_of_its_own_before_none_is_left_after_a_failure(world, tmp_path):
    """macOS: the first uv is the one in BrkRaw.app, which stays as it is."""
    world.newer("start")
    bundled = tmp_path / "uv in the app"
    world.uv.rename(bundled)
    path = world.plan(installer={"kind": "uv", "path": str(bundled), "version": "0.9", "new_version": "0.14"})
    updater.prepare(path, lambda line: None)
    assert updater.run_switch(path, Ui()) == "restored"
    assert not world.uv.exists() and bundled.exists()


def test_a_stopped_switch_is_repaired_by_the_next_switch(world, monkeypatch):
    path = world.plan()
    updater.prepare(path, lambda line: None)
    os.rename(world.prefix, _old(world))
    assert updater.run_switch(path, Ui()) == "updated"
    assert world.versions() == NEW


def test_another_starter_can_repair_a_stopped_switch(world):
    """The copy in <app>/update/run is there while the environment is not."""
    path = world.plan()
    updater.prepare(path, lambda line: None)
    assert updater.repair(world.app) is False and world.versions() == OLD
    os.rename(world.prefix, _old(world))
    with updater._lock(updater.load_plan(path).work):  # an update between its two renames, not a stopped one
        assert updater.repair(world.app) is False
        assert not world.prefix.exists()
    assert updater.repair(world.app) is True and world.versions() == OLD
    os.rename(world.prefix, _old(world))
    base = getattr(sys, "_base_executable", None) or sys.executable
    subprocess.run([base, "-I", str(world.app / "update" / "run" / "updater.py"), "repair", str(world.app)], check=True)
    assert world.versions() == OLD and not _old(world).exists()


def test_repair_writes_nothing_where_nothing_is_to_repair(tmp_path):
    assert updater.repair(tmp_path / "BrkRaw") is False and not (tmp_path / "BrkRaw").exists()


def _uv_old(world: World) -> Path:
    return world.app / "uv.old"


def _note(world: World) -> Path:
    return world.app / "update" / "switch.json"


def _pair(world: World) -> str:
    """Which environment and uv are in use, after they were seen to run; "mix" when they do not belong."""
    subprocess.run([str(world.python), "-c", "import brkraw.cli, brkraw_plug.panel"], check=True)
    assert os.access(world.uv, os.X_OK)
    found = (world.versions(), world.uv.read_text())
    if found == (OLD, world.uv_script("0.9")):
        return "old"
    return "new" if found == (NEW, world.uv_script("0.14")) else "mix"


def _lay_out(world: World, row: str) -> None:
    """The state of one row of the table of B5."""
    updater.prepare(world.plan(), lambda line: None)
    if row == "leftovers":
        _old(world).mkdir()
        _uv_old(world).write_text("an earlier uv")
    elif row in ("missing", "both"):
        updater._swap(updater.load_plan(world.plan()))
        if row == "missing":
            os.rename(world.prefix, _next(world))
    elif row == "note only":
        updater._write_json(str(_note(world)), {"schema": 1, "uv_added": False})


# row, what repair returns, what runs after repair, the caller runs from brkraw, what runs after prepare
@pytest.mark.parametrize("row, put_back, repaired, running, prepared", [
    ("nothing", False, "old", True, "old"),
    ("leftovers", False, "old", True, "old"),
    ("missing", True, "old", False, "old"),
    ("both", True, "old", False, "old"),
    ("both", True, "old", True, "new"),
    ("note only", False, "old", True, "old"),
])
@pytest.mark.parametrize("call", ["repair", "recover", "prepare"])
def test_every_row_of_the_table(world, monkeypatch, row, put_back, repaired, running, prepared, call):
    _lay_out(world, row)
    # The number of the plan is one of a living process in every row: it says nothing about what runs.
    path = world.plan(viewer_pid=os.getpid())
    if running:
        monkeypatch.setattr(sys, "prefix", str(world.prefix))
    if call == "prepare":
        updater.prepare(path, lambda line: None)
        assert _pair(world) == prepared
        assert not _note(world).exists() and not _old(world).exists() and not _uv_old(world).exists()
        return
    if call == "repair":
        assert updater.repair(world.app) is put_back
    else:
        updater.recover(updater.load_plan(path), lambda line: None)
    assert _pair(world) == repaired and not _note(world).exists()
    # Without a note what is left over is not touched: the present one is good.
    assert _old(world).exists() == _uv_old(world).exists() == (row == "leftovers")
    assert _next(world).exists() == (row != "both")  # only what the repair itself put aside is removed


def test_a_running_switch_is_left_alone(world):
    _lay_out(world, "both")
    path = world.plan()
    with updater._lock(updater.load_plan(path).work):
        began = time.monotonic()
        assert updater.repair(world.app) is False and time.monotonic() - began < 5
        with pytest.raises(updater.UpdateFailed, match="Another update"):
            updater.prepare(path, lambda line: None)
    assert _pair(world) == "new" and _note(world).exists() and _old(world).exists()


class _Steps:
    """The updater is stopped after ``stop`` steps that change files; nothing of it runs after that."""

    def __init__(self, patch, stop: int, counting=lambda: True):
        self.done, self.stopped, self.removed = 0, False, []
        for owner, name in ((os, "rename"), (os, "replace"), (updater, "_discard")):
            patch.setattr(owner, name, self._step(getattr(owner, name), name, stop, counting))

    def _step(self, real, name, stop, counting):
        def call(*args):
            if not counting():
                return real(*args)
            if self.done == stop:
                self.stopped = True
                raise Stopped
            self.done += 1
            real(*args)
            if name == "_discard":
                self.removed.append(os.path.basename(args[0]))

        return call


@pytest.mark.parametrize("linked", [False, True], ids=["uv is a file", "uv is a link"])
@pytest.mark.parametrize("starts", [True, False], ids=["the new one starts", "the new one does not start"])
def test_a_stop_after_every_step_of_the_switch_and_of_the_repair(tmp_path, monkeypatch, starts, linked):
    stop, finished, snapshot = 0, False, tmp_path / "snapshot"
    while not finished:
        (tmp_path / str(stop)).mkdir()
        world = World(tmp_path / str(stop))
        world.newer("" if starts else "start")
        target = world.link_uv() if linked else None
        path = world.plan()
        updater.prepare(path, lambda line: None)
        ui = Ui()
        with monkeypatch.context() as patch:
            steps = _Steps(patch, stop, lambda: "Putting the new version in place" in ui.said)
            try:
                assert updater.run_switch(path, ui) == ("updated" if starts else "restored")
            except Stopped:
                pass
        finished = not steps.stopped
        # Proven: the note was removed after a viewer that started well.
        proven = starts and "switch.json" in steps.removed
        shutil.copytree(world.app, snapshot, symlinks=True)
        again, repaired = 0, False
        while not repaired:
            shutil.rmtree(world.app)
            shutil.copytree(snapshot, world.app, symlinks=True)
            with monkeypatch.context() as patch:
                second = _Steps(patch, again)
                try:
                    updater.repair(world.app)
                except Stopped:
                    pass
            repaired = not second.stopped
            updater.repair(world.app)
            assert _pair(world) == ("new" if proven else "old"), (stop, again, world.log())
            assert not _note(world).exists()
            # The link of the user is there with the old pair and gone with the new one.
            assert world.uv.is_symlink() == (linked and not proven), (stop, again, world.log())
            if target:
                assert target.read_text() == world.uv_script("0.9")
                assert proven or os.readlink(world.uv) == str(target)
            again += 1
        shutil.rmtree(snapshot)
        # The next update goes on from there.
        world.newer()
        updater.prepare(path, lambda line: None)
        assert updater.run_switch(path, Ui()) == "updated", (stop, world.log())
        assert _pair(world) == "new" and sorted(p.name for p in world.prefix.parent.iterdir()) == ["brkraw"]
        stop += 1
    assert stop > 8  # the note, two renames, two files of uv and what is removed afterward


@pytest.mark.parametrize("linked", ["note", "folder"])
def test_a_note_that_is_a_link_or_lies_in_one_is_not_opened(world, tmp_path, monkeypatch, linked):
    updater.prepare(world.plan(), lambda line: None)
    plan = updater.load_plan(world.plan())
    assert updater._is_ready(plan)
    outside = tmp_path / "outside"
    outside.mkdir()
    ready, switch = _next(world) / updater.READY, _note(world)
    updater._write_json(str(switch), {"schema": 1, "uv_added": True})
    assert updater._added_uv(str(switch))
    for note in (ready, switch):
        if linked == "note":
            moved = outside / note.name
            note.rename(moved)
            note.symlink_to(moved)
        else:
            folder = note.parent
            folder.rename(outside / folder.name)
            folder.symlink_to(outside / folder.name)
    opened = []
    monkeypatch.setattr(updater.json, "load", lambda stream: opened.append(stream.name))
    assert not updater._is_ready(plan) and not updater._added_uv(str(switch))
    assert opened == []


def test_a_half_built_environment_is_never_put_in_place(world):
    path = world.plan()
    updater.prepare(path, lambda line: None)
    (_next(world) / updater.READY).unlink()
    ui = Ui()
    assert updater.run_switch(path, ui) == "restored"
    assert world.versions() == OLD and "not complete" in ui.failed[0]


def test_an_environment_of_another_plan_is_never_put_in_place(world):
    updater.prepare(world.plan(), lambda line: None)
    with pytest.raises(updater.UpdateFailed, match="not complete"):
        updater.start_switch(world.plan(packages=_package()))


# ---- leftovers and links ----
def test_leftovers_are_removed_and_links_are_not_followed(world, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "data.txt").write_text("keep")
    (_old(world) / "sub").mkdir(parents=True)
    (_old(world) / "sub" / "to outside").symlink_to(outside)
    (_old(world) / "sub").chmod(0o500)  # cannot be emptied as it is
    _next(world).symlink_to(outside)
    (world.app / "cache").symlink_to(outside)
    (world.app / "update").mkdir()
    (world.app / "update" / "uv-new").symlink_to(outside)
    (world.app / "update" / "run").symlink_to(outside)
    path = world.plan()
    updater.prepare(path, lambda line: None)
    assert updater.run_switch(path, Ui()) == "updated"
    assert [p.name for p in outside.iterdir()] == ["data.txt"] and (outside / "data.txt").read_text() == "keep"
    assert all(call["env"]["UV_CACHE_DIR"] == str(world.app / "update" / "cache") for call in world.calls())


@pytest.mark.parametrize("name", ["update.log", "tmp", "cache"])
def test_a_link_in_the_folder_of_the_updater_is_replaced(tmp_path, name):
    world = World(tmp_path)
    world.newer()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "data.txt").write_text("keep")
    work = world.root / "update"
    work.mkdir()
    (work / name).symlink_to(outside / "data.txt" if name == "update.log" else outside)
    if name == "cache":
        (world.app / "cache").symlink_to(outside)  # so that the one in the folder of the updater is used
    path = world.plan(log="")
    updater.prepare(path, lambda line: None)
    assert updater.run_switch(path, Ui()) == "updated"
    assert [p.name for p in outside.iterdir()] == ["data.txt"] and (outside / "data.txt").read_text() == "keep"
    assert not (work / name).is_symlink()
    assert (work / "update.log").read_text(encoding="utf-8").rstrip().endswith("updated")


@pytest.mark.parametrize("name", ["tools", "tools/brkraw", "update"])
def test_a_folder_that_is_a_link_is_refused(world, tmp_path, name):
    outside = tmp_path / "outside"
    if (world.app / name).exists():
        (world.app / name).rename(outside)
    else:
        outside.mkdir()
    (world.app / name).symlink_to(outside)
    before = sorted(outside.rglob("*"))
    with pytest.raises(updater.UpdateFailed, match="link to another place"):
        updater.prepare(world.plan(), lambda line: None)
    assert sorted(outside.rglob("*")) == before and not world.calls()


# Every path below <app> that the updater opens, renames or removes, with its folders; True: a folder.
BELOW_APP = [
    ("tools", True),
    ("tools/brkraw", True),
    ("tools/brkraw.next", True),
    ("tools/brkraw.next/brkraw-update.json", False),
    ("tools/brkraw.next/brkraw-update.json.part", False),
    ("tools/brkraw.old", True),
    ("uv", False),
    ("uv.old", False),
    ("uv.old.part", False),
    ("cache", True),
    ("update.log", False),
    ("update", True),
    ("update/lock", False),
    ("update/update.log", False),
    ("update/switch.json", False),
    ("update/switch.json.part", False),
    ("update/requirements.txt", False),
    ("update/tmp", True),
    ("update/cache", True),
    ("update/trial", True),
    ("update/run", True),
    ("update/run/updater.py", False),
    ("update/run/plan.json", False),
    ("update/run/plan.json.part", False),
    ("update/uv-new", True),
    ("update/uv-new/bin", True),
    ("update/uv-new/bin/uv", False),
    ("update/uv-new/Scripts", True),
]


def _link_outside(world: World, outside: Path, name: str, folder: bool) -> None:
    """``<app>/name`` as a link to outside; what is there already goes where the link points."""
    path, target = world.app / name, outside / name.replace("/", "_")
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):
        path.rename(target)
    elif folder:
        (target / "bin").mkdir(parents=True)
        for file in ("data.txt", "uv", "bin/uv"):
            (target / file).write_text("keep")
    else:
        target.write_text("keep")
    path.symlink_to(target)


def _bytes_of(folder: Path) -> dict:
    found = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_symlink():
            found[name] = os.readlink(path)
        else:
            found[name] = None if path.is_dir() else path.read_bytes()
    return found


@pytest.mark.parametrize("when", ["before prepare", "before the switch"])
@pytest.mark.parametrize("name, folder", BELOW_APP)
def test_no_link_below_the_app_folder_is_followed_out(world, tmp_path, monkeypatch, name, folder, when):
    outside = tmp_path / "outside"
    outside.mkdir()
    change = {"log": ""} if name == "update/update.log" else {}  # then the log in the folder of the updater
    detached, popen = [], subprocess.Popen

    def here(cmd, *args, **kwargs):  # the detached switch is run by the test, in this process
        if "switch" in cmd:
            detached.append(cmd[-1])
            return None
        return popen(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", here)

    def link() -> dict:
        _link_outside(world, outside, name, folder)
        if name == "update/cache":
            _link_outside(world, outside, "cache", True)  # so that the one in the folder of the updater is used
        return _bytes_of(outside)

    if when == "before prepare":
        kept = link()
    try:
        updater.prepare(world.plan(**change), lambda line: None)
        if when == "before the switch":
            kept = link()
        updater.start_switch(world.plan(**change))
        updater.run_switch(detached[0], Ui())
    except updater.UpdateFailed:
        pass  # refused is as good as done: what counts is the outside
    assert _bytes_of(outside) == kept, world.log()


# ---- other windows ----
def _runs_from(world: World, *args: str) -> subprocess.Popen:
    process = subprocess.Popen([str(world.python), "-c", "import time; time.sleep(120)", *args])
    assert updater._until(lambda: any(pid == process.pid and str(world.python) in command
                                      for pid, command in updater._processes()), 20)
    return process


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_another_window_is_named_and_cancel_changes_nothing(world):
    path = world.plan()
    updater.prepare(path, lambda line: None)
    other = _runs_from(world, "launch-viewer.py")
    try:
        ui = Ui(False)
        assert updater.run_switch(path, ui) == "canceled"
        assert f"a BrkRaw window (process {other.pid})" in ui.asked[0]
        assert world.versions() == OLD and not ui.failed
        assert updater._until(lambda: world.starts() == ["1.0"], 20)

        def close() -> bool:
            other.kill()
            other.wait()
            return True

        ui = Ui(close)
        assert updater.run_switch(path, ui) == "updated"
        assert len(ui.asked) == 1 and world.versions() == NEW
    finally:
        other.kill()
        other.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_program_started_by_a_bare_name_is_found_by_what_it_has_loaded(world):
    specs = (importlib.util.find_spec(name) for name in ("_json", "_csv", "_heapq", "_struct", "_ctypes", "math"))
    spec = next(s for s in specs if s and str(s.origin).endswith(tuple(EXTENSION_SUFFIXES)))
    compiled = world.site() / os.path.basename(spec.origin)
    shutil.copyfile(spec.origin, compiled)
    ready = world.tmp / "loaded"
    code = ("import importlib.util as u, pathlib, sys, time\n"
            "s = u.spec_from_file_location(sys.argv[1], sys.argv[2])\n"
            "s.loader.exec_module(u.module_from_spec(s))\n"
            "pathlib.Path(sys.argv[3]).touch()\n"
            "time.sleep(120)\n")
    env = {**os.environ, "PATH": str(world.python.parent) + os.pathsep + os.environ.get("PATH", "")}
    other = subprocess.Popen(["python", "-c", code, spec.name, str(compiled), str(ready)], env=env)
    try:
        assert updater._until(ready.exists, 30)
        command = dict(updater._processes())[other.pid]
        assert command.startswith("python ")  # nothing in its command tells the environment
        plan = updater.load_plan(world.plan())
        assert any(f"(process {other.pid})" in name for name in updater._others(plan))
        viewer = updater.load_plan(world.plan(viewer_pid=other.pid))  # the viewer of the plan stays excepted
        assert not any(f"(process {other.pid})" in name for name in updater._others(viewer))
    finally:
        other.kill()
        other.wait()


def test_the_viewer_that_asked_is_waited_for(world):
    viewer = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        path = world.plan(viewer_pid=viewer.pid)
        updater.prepare(path, lambda line: None)
        ui = Ui(False)
        assert updater.run_switch(path, ui) == "canceled"
        assert "still open" in ui.asked[0]
        assert world.versions() == OLD and world.starts() == []  # it still runs: no second one
    finally:
        viewer.kill()
        viewer.wait()
    assert updater._alive(os.getpid()) and not updater._alive(viewer.pid)


def test_a_process_nobody_collected_has_ended():
    process = subprocess.Popen([sys.executable, "-c", ""])
    try:
        assert updater._until(lambda: not updater._alive(process.pid), 20)
    finally:
        process.wait()


def test_without_a_network_pip_is_not_taken_for_a_missing_wheel():
    said = updater._why_not_installed([
        "WARNING: Retrying (Retry(total=0)) after connection broken by 'NewConnectionError'",
        "ERROR: No matching distribution found for brkraw==2.0"])
    assert "Is there a network connection?" in said


@pytest.mark.parametrize("line", [
    "Because other==1.0 has no usable wheels and you require other==1.0, your requirements are unsatisfiable.",
    "Because there is no version of other==1.0 and you require other==1.0, your requirements are unsatisfiable.",
    "Because other was not found in the package registry and you require other==1.0",
    "ERROR: No matching distribution found for other==1.0",
])
def test_the_words_for_a_package_nobody_offers(line):
    assert updater._no_wheel([line]).startswith("other")
    assert not updater._no_wheel(["error: Failed to fetch: `https://pypi.org/simple/other/`"])


# ---- an environment of the user ----
@pytest.fixture
def own(tmp_path):
    made = World(tmp_path, mode="own")
    made.newer()
    return made


def test_own_prepare_does_nothing(own):
    before = own.files()
    updater.prepare(own.plan(), pytest.fail)
    assert own.files() == before and not own.calls() and not (own.prefix / "brkraw-update").exists()


@pytest.mark.parametrize("kind", ["uv", "pip"])
def test_own_is_refused_before_any_change(own, kind):
    address = "https://files.example.org/x/brkraw_plug-2.0-py3-none-any.whl#sha256=" + "a" * 64
    packages = json.loads(own.plan().read_text())["packages"]
    packages[2]["spec"] = address
    change = {"packages": packages}
    if kind == "pip":
        change["installer"] = {"kind": "pip"}
    path, before = own.plan(**change), own.files()
    for start in (lambda: updater.start_switch(path), lambda: updater.run_switch(path, Ui())):
        with pytest.raises(updater.UpdateFailed) as refused:
            start()
        said = str(refused.value)
        assert "\n" not in said and said.startswith("This environment is updated by hand")
        command = shlex.split(said.split("this command: ", 1)[1])
        program = [str(own.uv), "pip", "install"] if kind == "uv" else [str(own.python), "-m", "pip", "install"]
        assert command[:len(program)] == program and str(own.python) in command
        assert command[-3:] == ["brkraw==2.0", "brkraw-viewer==2.0", f"brkraw-plug @ {address}"]
    assert own.files() == before and not own.calls() and not own.starts()
    assert not (own.prefix / "brkraw-update").exists() and not (own.prefix / "update.log").exists()


# ---- the detached process ----
def _switch_in_its_own_process(world: World) -> None:
    viewer = subprocess.Popen([str(world.python), "-c", "import time; time.sleep(120)"])
    try:
        path = world.plan(viewer_pid=viewer.pid)
        updater.prepare(path, lambda line: None)
        began = time.monotonic()
        updater.start_switch(path)
        assert time.monotonic() - began < 30
        path.unlink()  # it has a copy
        time.sleep(1.0)
        assert world.versions() == OLD and viewer.poll() is None
    finally:
        viewer.kill()
        viewer.wait()
    log = world.app / "update.log"
    assert updater._until(lambda: log.read_text(encoding="utf-8").rstrip().endswith("updated"), 90), \
        log.read_text(encoding="utf-8")
    assert world.versions() == NEW and world.starts() == ["2.0"] and not _old(world).exists()


def test_the_detached_process_waits_and_switches(world, monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    _switch_in_its_own_process(world)


def test_the_detached_process_with_its_window(world, gui_gate):
    _switch_in_its_own_process(world)


def test_a_base_python_that_does_not_run_is_found_while_the_viewer_is_open(world):
    updater.prepare(world.plan(), lambda line: None)
    with pytest.raises(updater.UpdateFailed, match="does not start"):
        updater.start_switch(world.plan(base_python="/not/there/python"))
    assert world.versions() == OLD


# ---- the installation of the Linux installer ----
MACHINE_SH = Path(__file__).resolve().parents[1] / "tools" / "linux-installer" / "machine.sh"
_PRINT_APP = 'stop() { echo "$@" >&2; exit 1; }; . "$1"; find_app; printf "%s" "$app"'


@pytest.mark.parametrize("environ", [
    {"HOME": "/home/a b"},
    {"HOME": "/home/a/"},
    {"HOME": "/"},
    {"HOME": "/home/a", "XDG_DATA_HOME": "/data/\u00fc share"},
    {"HOME": "/home/a", "XDG_DATA_HOME": "/data/share/"},
    {"HOME": "/home/a", "XDG_DATA_HOME": "/"},
    {"HOME": "/home/a", "XDG_DATA_HOME": "relative/share"},
    {"HOME": "/home/a", "XDG_DATA_HOME": ""},
    {"XDG_DATA_HOME": "/data/share"},
    {"HOME": "relative"},
    {},
])
def test_the_linux_folder_is_the_one_of_the_installer(environ):
    done = subprocess.run(["sh", "-c", _PRINT_APP, "sh", str(MACHINE_SH)], env={"PATH": os.environ["PATH"], **environ},
                          capture_output=True, text=True, encoding="utf-8")
    want = done.stdout if done.returncode == 0 else None
    assert upd._linux_app_folder(environ) == want, done.stderr


def test_only_tools_brkraw_of_the_linux_installer_is_ours(tmp_path):
    for environ, data in (({"HOME": str(tmp_path)}, tmp_path / ".local" / "share"),
                          ({"HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "xdg")}, tmp_path / "xdg")):
        app = data / "BrkRaw"
        own = app / "tools" / "brkraw"
        assert upd.app_folder(str(own), "linux", environ) is None  # not there
        others = [app, app / "tools", app / "tools" / "brkraw.next", app / "tools" / "other",
                  app / "python" / "3.12-1", tmp_path / "venv"]
        for folder in (own, *others):
            folder.mkdir(parents=True, exist_ok=True)
        assert upd.app_folder(str(own), "linux", environ) == str(app)
        for folder in others:
            assert upd.app_folder(str(folder), "linux", environ) is None, folder
        assert upd.app_folder(str(own), "freebsd14", environ) is None
    for linked in (own, own.parent):  # a link leads out: not ours to replace
        aside = tmp_path / f"aside {linked.name}"
        linked.rename(aside)
        linked.symlink_to(aside)
        assert upd.app_folder(str(own), "linux", environ) is None
        linked.unlink()
        aside.rename(linked)
    assert upd.app_folder(str(own), "linux", environ) == str(app)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the installation on Linux")
def test_an_installation_on_linux_updates_itself_and_starts_as_before(tmp_path, monkeypatch):
    """The home folder is reached through a link, and the starter has resolved it: sys.prefix has the other name."""
    home = tmp_path / "home"
    (tmp_path / "disk").mkdir()
    home.symlink_to(tmp_path / "disk")
    world = World(tmp_path, app=(tmp_path / "disk").resolve() / ".local" / "share" / "BrkRaw")
    world.newer()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    given = [str(world.python), str(world.tmp / "starter.py"), str(world.started), "0"]
    with monkeypatch.context() as inside:  # as the viewer of the installation sees itself
        inside.setattr(sys, "prefix", str(world.prefix))
        inside.setattr(sys, "executable", str(world.python))
        inside.setattr(sys, "orig_argv", given, raising=False)
        env = upd.environment()
        app = home / ".local" / "share" / "BrkRaw"
        assert env.mode == "app" and env.app == str(app)
        installer = upd.pick_installer("auto", env)
        assert installer.installer == "uv" and installer.uv == str(app / "uv")
        names = ("brkraw", "brkraw-viewer", "brkraw-plug")
        out = upd.Outcome(packages=[{"name": n, "old": "1.0", "new": "2.0", "spec": f"{n}==2.0"} for n in names],
                          installer_new="0.14")
        rows = [upd.Package(n, "1.0", "core") for n in names] + [upd.Package("uv", "0.9", "installer")]
        plan = upd.make_plan(out, rows, env, installer)
    assert plan["restart"]["argv"] == given
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    plan.update(viewer_pid=ended.pid, imports=["brkraw_plug.panel"])
    path = upd.write_plan(plan, upd.work_folder(env))
    updater.prepare(path, lambda line: None)
    assert updater.run_switch(path, Ui()) == "updated", world.log()
    assert world.versions() == NEW and world.starts() == ["2.0"] and not _old(world).exists()
    said = subprocess.run([str(world.uv), "--version"], capture_output=True, text=True, check=True).stdout
    assert said.split()[:2] == ["uv", "0.14"]


# ---- the start after the update, when what started the viewer is gone ----
INSTALLER = MACHINE_SH.parent
# In the command of the installation: version 1.0 asks for the update through the real updater and closes, as the
# viewer does; the version after it answers until it is ended, and writes a message each time, as programs do.
STAND_IN = """
import json, os, sys, time
_without_it = main
def main(argv):
    if not (os.environ.get("STAND_IN") and argv == ["viewer"]
            and "update" + os.sep + "trial" not in os.environ.get("BRKRAW_CONFIG_HOME", "")):
        return _without_it(argv)
    import importlib.util
    from importlib import metadata
    from typing import List
    with open(os.environ["STAND_IN"], encoding="utf-8") as stream:
        told = json.load(stream)
    version = metadata.version("brkraw")

    def note(name, value):
        with open(name + ".part", "w", encoding="utf-8") as out:
            json.dump(value, out)
        os.replace(name + ".part", name)

    if version == "1.0":
        spec = importlib.util.spec_from_file_location("updater", told["updater"])
        updater = sys.modules["updater"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(updater)
        with open(told["plan"], encoding="utf-8") as stream:
            plan = json.load(stream)
        names = {"os": os, "sys": sys, "List": List}
        exec(told["restart_command"], names)
        plan.update(viewer_pid=os.getpid(), restart={"argv": names["restart_command"](), "cwd": os.getcwd()})
        note(told["plan"], plan)
        updater.start_switch(told["plan"])
        if told["stay"]:  # still open when the terminal is closed, which ends it
            note(told["started"], True)
            time.sleep(120)
    else:
        note(told["up"], {"pid": os.getpid(), "version": version, "uv": os.environ.get("BRKRAW_UV")})
        end = time.monotonic() + 120
        while time.monotonic() < end:
            if os.path.exists(told["ask"]):
                print("asked for the version", flush=True)
                print("asked for the version", file=sys.stderr, flush=True)
                os.unlink(told["ask"])
                note(told["answer"], version)
            time.sleep(0.1)
    return 0
"""


def _restart_command_source() -> str:
    """``restart_command`` of the viewer itself; the stand-in has no viewer package to import it from."""
    text = Path(upd.__file__).read_text(encoding="utf-8")
    node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == "restart_command")
    return ast.get_source_segment(text, node)


def _wait_for(good, what: str, world: World, seconds: float = 90.0) -> None:
    end = time.monotonic() + seconds
    while not good():
        logs = [world.log()] + [p.read_text(errors="replace") for p in [world.app / "viewer.log"] if p.exists()]
        assert time.monotonic() < end, "\n".join([what, *logs])
        time.sleep(0.1)


def _linux_world(tmp_path: Path) -> World:
    """An installation under a home folder with non-ASCII letters, where the Linux installer puts it."""
    return World(tmp_path, app=tmp_path / "h\u00f6me \ud55c" / ".local" / "share" / "BrkRaw")


def _with_a_stand_in(world: World) -> None:
    """The command of the Linux installer, and in it 1.0 and 2.0 of a viewer that asks and answers."""
    for version in ("1.0", "2.0"):
        if version == "2.0":
            world.newer()
        release = world.tmp / "index" / f"brkraw=={version}.json"
        entry = json.loads(release.read_text())
        entry["files"]["brkraw/cli.py"] += STAND_IN
        release.write_text(json.dumps(entry))
        if version == "1.0":
            world.call("pip", "install", "--python", str(world.python), "brkraw==1.0")
    (world.app / "bin").mkdir()
    shutil.copy(INSTALLER / "brkraw-viewer.sh", world.app / "bin" / "brkraw-viewer")
    (world.app / "bin" / "brkraw-viewer").chmod(0o755)
    shutil.copy(INSTALLER / "launch-viewer.py", world.app / "launch-viewer.py")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the installation on Linux")
@pytest.mark.parametrize("way", ["menu", "terminal", "terminal closed during the update"])
def test_the_new_viewer_outlives_what_started_the_old_one(tmp_path, way):
    world = _linux_world(tmp_path)
    _with_a_stand_in(world)
    path = world.plan()
    updater.prepare(path, lambda line: None)
    told = {name: str(tmp_path / f"{name}.json") for name in ("up", "ask", "answer", "started")}
    early = way == "terminal closed during the update"
    told.update(updater=updater.__file__, plan=str(path), restart_command=_restart_command_source(), stay=early)
    (tmp_path / "told.json").write_text(json.dumps(told))
    env = {key: value for key, value in os.environ.items() if key not in ("XDG_DATA_HOME", "BRKRAW_UV")}
    env.update(HOME=str(world.app.parents[2]), STAND_IN=str(tmp_path / "told.json"))
    starter = str(world.app / "bin" / "brkraw-viewer")
    # The shell of the menu entry, or of a terminal: it runs the command and is still there afterward.
    command = '"$1" --from-menu; exec sleep 600' if way == "menu" else '"$1"; exec sleep 600'
    options = {"env": env, "cwd": str(world.app), "start_new_session": True}
    master = None
    if way != "menu":
        import fcntl
        import termios

        master, slave = os.openpty()
        options.update(stdin=slave, stdout=slave, stderr=slave,
                       preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
    else:
        options.update(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    shell = subprocess.Popen(["sh", "-c", command, "sh", starter], **options)
    try:
        if master is not None:
            os.close(slave)
        if early:
            _wait_for(lambda: os.path.exists(told["started"]), "no update was asked for", world)
            os.close(master)
            master = None
            assert shell.wait(30) == -signal.SIGHUP and not os.path.exists(told["up"])
        _wait_for(lambda: os.path.exists(told["up"]), "no new viewer", world)
        new = json.loads(Path(told["up"]).read_text())
        assert new["version"] == "2.0" and new["uv"] == str(world.uv)
        assert os.getpgid(new["pid"]) != shell.pid and os.getsid(new["pid"]) != shell.pid
        # The whole old group is ended now, while the new viewer is being watched.
        assert early or shell.poll() is None
        if early:
            pass  # ended above, before the new version was started
        elif way == "menu":
            os.killpg(shell.pid, signal.SIGHUP)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(shell.pid, signal.SIGTERM)
            shell.wait(30)
            shell.stdout.close()
            shell.stderr.close()
        else:
            os.close(master)  # the terminal window is closed: the system hangs it up
            master = None
            assert shell.wait(30) == -signal.SIGHUP
        note = world.app / "update" / "switch.json"
        _wait_for(lambda: not note.exists() and not _old(world).exists(), "the update was not accepted", world)
        time.sleep(2.0)
        Path(told["ask"]).write_text("")
        _wait_for(lambda: os.path.exists(told["answer"]), "the new viewer does not answer", world, 20.0)
        assert json.loads(Path(told["answer"]).read_text()) == "2.0" and updater._alive(new["pid"])
        assert world.versions() == NEW
        said = world.app / "viewer.log"  # the menu entry writes there; so does a start that came from a terminal
        assert said.read_text().count("asked for the version") == 2
    finally:
        if master is not None:
            os.close(master)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(shell.pid, signal.SIGKILL)
        for pid, line in updater._processes():  # the updater and the new viewer
            if str(tmp_path) in line and pid != os.getpid():
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)


# Runs the window of the updater as ``updater.py switch`` does, and notes what was on the screen.
WATCHED_WINDOW = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("updater", sys.argv[1])
updater = sys.modules["updater"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)
seen = {"said": [], "mapped": False, "windows": 0}

class Watched(updater.Window):
    def __init__(self):
        super().__init__()
        seen["windows"] += 1

    def _poll(self):
        super()._poll()
        if not self._done:
            self.root.update_idletasks()
            seen["mapped"] = seen["mapped"] or bool(self.root.winfo_ismapped())
            text = str(self.label.cget("text"))
            if text not in seen["said"]:
                seen["said"].append(text)

updater.Window = Watched
code = updater.main(["switch", sys.argv[2]])
with open(sys.argv[3], "w", encoding="utf-8") as out:
    json.dump(seen, out)
sys.exit(code)
"""


@pytest.mark.skipif(sys.platform != "darwin" and not os.environ.get("DISPLAY"), reason="no display")
def test_the_update_window_under_a_home_with_non_ascii_letters(tmp_path):
    """The base Python of the installation, a real window, and nothing of the test process."""
    world = _linux_world(tmp_path)
    world.newer()
    path = world.plan()
    updater.prepare(path, lambda line: None)
    copy = world.app / "update" / "run" / "updater.py"
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(updater.__file__, copy)
    (tmp_path / "watched.py").write_text(WATCHED_WINDOW)
    env = {key: value for key, value in os.environ.items() if key in ("PATH", "DISPLAY", "XAUTHORITY")}
    env["HOME"] = str(world.app.parents[2])
    base = getattr(sys, "_base_executable", None) or sys.executable
    done = subprocess.run([base, "-I", str(tmp_path / "watched.py"), str(copy), str(path), str(tmp_path / "seen.json")],
                          env=env, cwd=str(world.app / "update"), capture_output=True, text=True, errors="replace",
                          timeout=120)
    assert done.returncode == 0, (done.stdout, done.stderr, world.log())
    seen = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert seen["windows"] == 1 and seen["mapped"], seen
    assert "Starting BrkRaw" in seen["said"], seen
    assert world.versions() == NEW and world.starts() == ["2.0"], world.log()


def test_the_plan_of_macos_and_windows_names_the_environment_as_before(tmp_path, monkeypatch):
    """``sys.prefix`` in another spelling than ``<app>/tools/brkraw``: only on Linux the plan takes the latter."""
    monkeypatch.setattr(upd, "_distribution", lambda _name: None)
    monkeypatch.setattr(upd, "restart_command", lambda: ["python", "viewer"])
    monkeypatch.setattr(upd, "_folder_now", lambda: str(tmp_path))
    app = str(tmp_path / "BrkRaw")
    spelled = str(tmp_path / "other name" / "tools" / "brkraw")
    env = upd.Environment(prefix=spelled, python="/p/python", base_python="/b/python", app=app)
    out = upd.Outcome(packages=[{"name": "brkraw", "old": "1", "new": "2", "spec": "brkraw==2"}])
    rows = [upd.Package("brkraw", "1", "core"), upd.Package("uv", "0.11", "installer")]
    installer = upd.svc.InstallerPlan("uv", env.python, "/u/uv")
    # What make_plan of the base commit (8f97797) wrote for these.
    before = {
        "schema": 1, "mode": "app", "python": "/p/python", "base_python": "/b/python", "prefix": spelled, "app": app,
        "installer": {"kind": "uv", "path": "/u/uv", "version": "0.11", "new_version": "0.11"},
        "packages": out.packages, "imports": ["brkraw", "brkraw_viewer"],
        "restart": {"argv": ["python", "viewer"], "cwd": str(tmp_path)},
        "viewer_pid": os.getpid(), "log": str(Path(app, "update", "update.log")),
    }
    for platform in ("darwin", "win32"):
        with monkeypatch.context() as inside:
            inside.setattr(sys, "platform", platform)
            assert upd.make_plan(out, rows, env, installer) == before, platform
    with monkeypatch.context() as inside:
        inside.setattr(sys, "platform", "linux")
        assert upd.make_plan(out, rows, env, installer) == {**before, "prefix": os.path.join(app, "tools", "brkraw")}


# ---- windows ----
def test_the_trial_opens_a_real_window_hidden(world, gui_gate):
    """The same trial with the Tk of this computer."""
    (world.tmp / "index" / "brkraw==2.0.json").write_text(json.dumps({
        "files": {"brkraw/__init__.py": "", "brkraw/cli.py": FAKE_CLI.format(broken="").replace(
            "root.deiconify()", "root.deiconify(); root.update(); assert not root.winfo_ismapped()")},
        "requires": [], "really": "", "source": False}))
    updater.prepare(world.plan(), lambda line: None)


def test_the_trial_starts_and_closes_the_real_viewer(gui_gate, tmp_path):
    """The viewer of this checkout passes, so an update to a good version is not refused."""
    copy = tmp_path / "updater.py"
    copy.write_bytes(Path(updater.__file__).read_bytes())
    env = {**os.environ, "BRKRAW_CONFIG_HOME": str(tmp_path / "config")}
    env.pop("BRKRAW_PATH", None)
    for step in (["try-help"], ["try-window"], ["try-imports", "brkraw_viewer.app.controller"]):
        code, lines = updater._run([sys.executable, str(copy), *step], lambda line: None, env, str(tmp_path), 90)
        assert code == 0, (step, lines)


def test_the_small_window(gui_gate):
    try:
        window = updater.Window()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Tk not available: {exc}")
    seen = []

    def press(name):
        def look():
            for button in window.buttons.winfo_children():
                if str(button.cget("text")) == name:
                    seen.append(str(window.label.cget("text")))
                    button.invoke()
                    return
            window.root.after(20, look)
        return lambda: window._todo.append(look)

    def work():
        window.say("Trying the new version")
        press("Try again")()
        seen.append(window.ask("Still open", "Try again", "Cancel"))
        window._todo.append(lambda: window.root.after(200, window._close))  # the close button means Cancel
        seen.append(window.ask("Still open 2", "Try again", "Cancel"))
        press("Close")()
        window.fail("BrkRaw was not updated.")

    window.run(work)
    assert seen == ["Still open", True, False, "BrkRaw was not updated."]
