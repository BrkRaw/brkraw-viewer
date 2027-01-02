"""The installers of tools/ and an update from inside the viewer.

The macOS scripts (BrkRaw, install.sh, uninstall.sh) are run as they are, in a temporary HOME with a space and a
non-ASCII letter, with a fake uv and a fake python. The repair is the real updater.py.
install.ps1 and uninstall.ps1 are NOT run here: only what can be read from their text is checked.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from brkraw_viewer.app.services import updater

posix = pytest.mark.skipif(sys.platform == "win32", reason="the macOS scripts need a POSIX shell")

TOOLS = Path(__file__).resolve().parents[1]
MAC = TOOLS / "macos-installer"
WIN = TOOLS / "windows-installer"
VERSION = "0.6.1"
BUNDLED_UV = "0.9.5"

# The names as updater.py makes them, relative to <app>.
_APP = os.path.abspath(os.sep + "app")
_PLAN = updater.Plan("app", "", "", os.path.join(_APP, "tools", "brkraw"), _APP, {}, [], [], [], "", 1)


def _relative(path: str) -> str:
    return Path(os.path.relpath(path, _APP)).as_posix()


NOTE = _relative(updater._note_of(_APP))
OLD = _relative(_PLAN.old)
NEXT = _relative(_PLAN.next)
UV = _relative(updater._uv_of(_APP))
KEPT_UVS = ("uv.old", "uv.exe.old")

# "tool install --force" installs into a folder that is there and leaves its other files, as uv 0.9.5 does over an
# environment without its receipt.
FAKE_UV = """#!/bin/bash
echo "uv|$0|$*" >> "$CALLS"
case "$1" in
  --version) echo "uv @VERSION@ (fake)" ;;
  tool)
    [ -e "$FAILFLAG" ] && exit 2
    p="$UV_TOOL_DIR/brkraw"
    mkdir -p "$p/bin"
    cp "$ENVPY" "$p/bin/python"
    echo installed > "$p/tag"
    echo command > "$p/bin/brkraw"
    : > "$p/uv-receipt.toml" ;;
esac
"""
FAKE_ENV_PYTHON = """#!/bin/bash
echo "start|$(cat "$(dirname "$0")/../tag")|$0|$BRKRAW_UV" >> "$CALLS"
"""


def _script(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


class Mac:
    """BrkRaw.app and the folders of one user."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home of J\u00fcrgen"
        self.app = self.home / "Library" / "Application Support" / "BrkRaw"
        self.logs = self.home / "Library" / "Logs" / "BrkRaw"
        self.prefix = self.app / "tools" / "brkraw"
        contents = tmp / "Apps of J\u00fcrgen" / "BrkRaw.app" / "Contents"
        self.res = contents / "Resources"
        self.start_script = contents / "MacOS" / "BrkRaw"
        self.calls = tmp / "calls.txt"
        self.fail = tmp / "fail"
        for folder in (self.start_script.parent, self.res / "wheels", self.app):
            folder.mkdir(parents=True)
        shutil.copy(MAC / "BrkRaw", self.start_script)
        for source in [*MAC.glob("*.sh"), MAC / "launch-viewer.py"]:
            shutil.copy(source, self.res / source.name)
        _script(self.res / "uv", FAKE_UV.replace("@VERSION@", BUNDLED_UV))
        (self.res / "VERSION").write_text(VERSION)
        (self.res / "VIEWER_VERSION").write_text(VERSION)
        for name in ("brkraw-0.6.2-py3-none-any.whl", f"brkraw_viewer-{VERSION}-cp310-abi3-macosx_11_0_arm64.whl"):
            (self.res / "wheels" / name).write_text("wheel")
        self.env_python = _script(tmp / "env_python", FAKE_ENV_PYTHON)
        fakes = tmp / "bin"
        _script(fakes / "osascript", '#!/bin/bash\necho "message|$*" >> "$CALLS"\n')
        self.env = {"HOME": str(self.home), "PATH": f"{fakes}:/usr/bin:/bin", "CALLS": str(self.calls),
                    "ENVPY": str(self.env_python), "FAILFLAG": str(self.fail)}

    # -- what is there
    def installed(self) -> None:
        (self.app / f"installed-{VERSION}").write_text("")

    def environment(self, tag: str, where: str = "tools/brkraw", receipt: bool = False) -> Path:
        folder = self.app / where
        _script(folder / "bin" / "python", FAKE_ENV_PYTHON)
        (folder / "bin" / "brkraw").write_text("command")
        (folder / "tag").write_text(tag + "\n")
        (folder / f"file-of-{tag}").write_text("")
        if receipt:
            (folder / "uv-receipt.toml").write_text("")
        return folder

    def updater(self) -> None:
        """What a switch leaves for the repair: the copy of updater.py and a base Python below <app>/python."""
        plan = updater.Plan("app", "", "", str(self.prefix), str(self.app), {}, [], [], [], "", 1)
        os.makedirs(plan.work, exist_ok=True)
        updater._copy_of_this(plan)
        _script(self.app / "python" / "cpython-3.12.0-macos" / "bin" / "python3",
                f'#!/bin/sh\necho "base|$*" >> "$CALLS"\nexec "{sys.executable}" "$@"\n')

    def note(self, uv_added: bool = False) -> None:
        path = self.app / NOTE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": 1, "uv_added": uv_added}))

    def own_uv(self, version: str, name: str = UV) -> Path:
        return _script(self.app / name, FAKE_UV.replace("@VERSION@", version))

    def leftovers(self) -> list:
        """What an update keeps, all of it but the note."""
        self.environment("before", OLD)
        self.environment("half", NEXT)
        for name in KEPT_UVS:
            (self.app / name).write_text("kept")
        return [OLD, NEXT, *KEPT_UVS]

    # -- running
    def run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["/bin/bash", str(self.start_script), *args], env=self.env, capture_output=True,
                              text=True, timeout=120)

    def install_sh(self) -> subprocess.CompletedProcess:
        env = dict(self.env, BRKRAW_RES=str(self.res), BRKRAW_SUPPORT=str(self.app), BRKRAW_LOGS=str(self.logs),
                   BRKRAW_UV=str(self.res / "uv"), BRKRAW_VERSION=VERSION, UV_TOOL_DIR=str(self.app / "tools"))
        return subprocess.run(["/bin/bash", str(self.res / "install.sh")], env=env, capture_output=True,
                              text=True, timeout=120)

    def said(self, kind: str) -> list:
        if not self.calls.exists():
            return []
        return [line for line in self.calls.read_text().splitlines() if line.startswith(kind + "|")]

    def started(self) -> list:
        """(tag of the environment, python, BRKRAW_UV) of every start."""
        return [tuple(line.split("|")[1:]) for line in self.said("start")]

    def tool_installs(self) -> list:
        return [line for line in self.said("uv") if "|tool install " in line]

    def tag(self, where: str = "tools/brkraw") -> str:
        return (self.app / where / "tag").read_text().strip()


@pytest.fixture
def mac(tmp_path):
    return Mac(tmp_path)


@contextlib.contextmanager
def _update_running(app: Path):
    """Hold the lock of the updater, as an update does."""
    import fcntl

    (app / "update").mkdir(parents=True, exist_ok=True)
    with open(app / "update" / "lock", "a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


# ---- I1: which uv ----
@posix
@pytest.mark.parametrize("version, used", [
    ("0.14.0", "own"), ("0.10.0", "own"), ("1.0", "own"), ("0.9.10", "own"),
    ("0.9.5", "bundled"), ("0.9.4", "bundled"), ("0.8.20", "bundled"), ("0.9", "bundled"),
])
def test_the_newer_uv_is_used(mac, version, used):
    mac.installed()
    mac.environment("present")
    own = mac.own_uv(version)
    assert mac.run().returncode == 0
    assert mac.started()[0][2] == str(own if used == "own" else mac.res / "uv")
    assert own.exists()


@posix
@pytest.mark.parametrize("kind", ["fails", "other words", "not executable", "link", "dangling link", "folder"])
def test_a_uv_that_is_not_usable_is_ignored_and_stays(mac, kind):
    mac.installed()
    mac.environment("present")
    own = mac.app / UV
    if kind == "fails":
        _script(own, "#!/bin/sh\necho 'uv 9.9.9'\nexit 1\n")
    elif kind == "other words":
        _script(own, "#!/bin/sh\necho 'something 9.9.9'\n")
    elif kind == "not executable":
        mac.own_uv("9.9.9").chmod(0o644)
    elif kind == "link":
        own.symlink_to(mac.own_uv("9.9.9", "uv of the user"))
    elif kind == "dangling link":
        own.symlink_to(mac.tmp / "nothing")
    else:
        own.mkdir()
    assert mac.run().returncode == 0
    assert mac.started()[0][2] == str(mac.res / "uv")
    assert os.path.lexists(own)


@posix
def test_the_installation_uses_the_newer_uv(mac):
    own = mac.own_uv("0.14.0")
    assert mac.run("--install-only").returncode == 0
    assert mac.tool_installs()[0].startswith(f"uv|{own}|")


# ---- I2: the start repairs ----
@posix
def test_a_missing_environment_is_repaired_and_started(mac):
    mac.installed()
    mac.updater()
    mac.environment("before", OLD)
    assert mac.run().returncode == 0
    assert [(s[0], s[1]) for s in mac.started()] == [("before", str(mac.prefix / "bin" / "python"))]
    assert [c for c in mac.said("base") if f"updater.py repair {mac.app}" in c]


@posix
@pytest.mark.parametrize("uv_added", [False, True])
def test_a_note_puts_the_version_before_back(mac, uv_added):
    mac.installed()
    mac.updater()
    mac.environment("new")
    mac.environment("before", OLD)
    mac.note(uv_added)
    mac.own_uv("0.14.0")
    if not uv_added:
        mac.own_uv("0.10.0", "uv.old")
    assert mac.run().returncode == 0
    assert [s[0] for s in mac.started()] == ["before"]
    # the uv is chosen after the repair: the one put back, or the bundled one when the update had added one
    assert mac.started()[0][2] == str(mac.res / "uv" if uv_added else mac.app / UV)
    assert not (mac.app / NOTE).exists() and not (mac.app / OLD).exists()


@posix
def test_nothing_to_repair_runs_no_repair(mac):
    mac.installed()
    mac.updater()
    mac.environment("present")
    assert mac.run().returncode == 0
    assert not mac.said("base") and [s[0] for s in mac.started()] == ["present"]


@posix
@pytest.mark.parametrize("switched", [True, False])
def test_while_an_update_runs_nothing_is_started(mac, switched):
    mac.installed()
    mac.updater()
    mac.environment("before", OLD)
    if switched:  # the new environment is in place and not yet proven
        mac.environment("new")
        mac.note()
    else:  # between the two renames
        mac.environment("half", NEXT)
    with _update_running(mac.app):
        assert mac.run().returncode == 1
    assert not mac.started() and not mac.tool_installs()
    assert len(mac.said("message")) == 1 and "being updated" in mac.said("message")[0]
    assert mac.tag(OLD) == "before" and (mac.app / NOTE).exists() == switched


@posix
def test_the_old_and_the_next_environment_are_never_started(mac):
    mac.installed()  # no updater.py and no base Python: the repair cannot be run
    mac.environment("before", OLD)
    mac.environment("half", NEXT)
    assert mac.run().returncode == 1
    assert not mac.started() and len(mac.said("message")) == 1
    assert not (mac.app / f"installed-{VERSION}").exists()
    assert mac.run().returncode == 0  # the next start installs again
    assert [s[0] for s in mac.started()] == ["installed"]


@posix
def test_the_search_skips_old_and_next(mac):
    mac.installed()
    mac.environment("before", OLD)
    mac.environment("half", NEXT)
    mac.environment("other", "tools/other")
    assert mac.run().returncode == 0
    assert [s[0] for s in mac.started()] == ["other"]


# ---- I3: an installer over an updated installation ----
@posix
@pytest.mark.parametrize("args", [("--install-only",), ()])
def test_an_installer_replaces_an_updated_installation(mac, args):
    if args:
        mac.installed()  # the same installer again; without it: another version
    mac.environment("updated")
    left = mac.leftovers()
    done = mac.run(*args)
    assert done.returncode == 0, done.stderr
    assert mac.tag() == "installed" and (mac.prefix / "uv-receipt.toml").exists()
    assert not (mac.prefix / "file-of-updated").exists()
    assert not [name for name in [*left, NOTE, "tools/brkraw.before-install"] if os.path.lexists(mac.app / name)]


@posix
def test_an_unfinished_update_is_put_right_before_installing(mac):
    mac.updater()
    mac.environment("new")
    mac.environment("before", OLD)
    mac.note()
    assert mac.install_sh().returncode == 0
    lines = mac.calls.read_text().splitlines()
    repaired = next(i for i, line in enumerate(lines) if line.startswith("base|") and " repair " in line)
    assert repaired < next(i for i, line in enumerate(lines) if "|tool install " in line)
    assert mac.tag() == "installed" and not (mac.app / NOTE).exists()


@posix
@pytest.mark.parametrize("missing", ["updater.py", "base Python"])
def test_the_installer_goes_on_when_the_repair_cannot_be_run(mac, missing):
    mac.updater()
    if missing == "updater.py":
        (mac.app / "update" / "run" / "updater.py").unlink()
    else:
        shutil.rmtree(mac.app / "python")
    mac.environment("new")
    mac.note()
    done = mac.install_sh()
    assert done.returncode == 0, done.stderr
    assert not mac.said("base") and mac.tag() == "installed" and not (mac.app / NOTE).exists()
    assert "cannot be run" in (mac.logs / "install.log").read_text()


@posix
@pytest.mark.parametrize("receipt", [False, True])
def test_a_failed_installation_removes_nothing(mac, receipt):
    mac.environment("updated", receipt=receipt)
    left = mac.leftovers()
    mac.fail.write_text("")
    assert mac.run("--install-only").returncode == 1
    assert mac.tag() == "updated" and (mac.prefix / "bin" / "python").exists()
    assert not [name for name in left if not os.path.lexists(mac.app / name)]
    assert not (mac.app / "tools" / "brkraw.before-install").exists()
    assert (mac.app / "install.failed").exists()


MARK = "tools/brkraw.installing"
ASIDE = "tools/brkraw.before-install"


@posix
@pytest.mark.parametrize("fails", [False, True])
def test_an_installation_that_was_stopped_is_done_again(mac, fails):
    mac.environment("saved", ASIDE)
    (mac.app / MARK).write_text("set aside")
    (mac.prefix / "bin").mkdir(parents=True)
    if fails:
        mac.fail.write_text("")
    assert mac.install_sh().returncode == (1 if fails else 0)
    assert mac.tag() == ("saved" if fails else "installed")
    assert not (mac.app / ASIDE).exists() and not (mac.app / MARK).exists()


@posix
def test_a_mark_without_an_environment_set_aside_is_removed(mac):
    mac.environment("updated")
    (mac.app / MARK).write_text("set aside")
    mac.fail.write_text("")
    assert mac.install_sh().returncode == 1
    assert mac.tag() == "updated" and (mac.prefix / "file-of-updated").exists()
    assert not (mac.app / ASIDE).exists() and not (mac.app / MARK).exists()


@posix
def test_rubbish_without_the_mark_is_never_put_back(mac):
    mac.environment("updated")
    mac.environment("rubbish", ASIDE)
    mac.fail.write_text("")
    assert mac.install_sh().returncode == 1
    assert mac.tag() == "updated" and (mac.prefix / "file-of-updated").exists()
    assert not (mac.prefix / "file-of-rubbish").exists()
    assert not (mac.app / ASIDE).exists() and not (mac.app / MARK).exists()


@posix
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root removes what has no write permission")
@pytest.mark.parametrize("receipt", [False, True])
def test_rubbish_that_cannot_be_removed_is_never_put_back(mac, receipt):
    """Without a receipt the environment would have to be set aside: nothing is installed. With one, uv runs."""
    mac.environment("updated", receipt=receipt)
    locked = mac.environment("rubbish", ASIDE) / "in use"
    locked.mkdir()
    (locked / "file").write_text("")
    mac.fail.write_text("")
    locked.chmod(0o555)
    try:
        assert mac.install_sh().returncode == 1
        assert bool(mac.tool_installs()) == receipt
        assert mac.tag() == "updated" and (mac.prefix / "file-of-updated").exists()
        assert not (mac.prefix / "file-of-rubbish").exists()
        assert (locked / "file").exists() and not (mac.app / MARK).exists()
        assert "could not remove" in (mac.logs / "install.log").read_text()
    finally:
        locked.chmod(0o755)


@posix
def test_a_mark_that_cannot_be_removed_at_the_start_moves_nothing(mac):
    mac.environment("updated")
    (mac.app / MARK).mkdir()  # "rm -f" does not remove a folder
    assert mac.install_sh().returncode == 1
    assert not mac.tool_installs() and mac.tag() == "updated" and not (mac.app / ASIDE).exists()
    assert "could not remove the mark" in (mac.logs / "install.log").read_text()


@posix
def test_a_mark_that_cannot_be_removed_after_uv_puts_the_environment_back(mac):
    mac.environment("updated")
    _script(mac.tmp / "bin" / "rm",
            '#!/bin/bash\nfor a; do case "$a" in */brkraw.installing) exit 1 ;; esac; done\nexec /bin/rm "$@"\n')
    assert mac.install_sh().returncode == 1
    assert mac.tool_installs()
    assert mac.tag() == "updated" and (mac.prefix / "file-of-updated").exists()
    assert not (mac.app / ASIDE).exists()
    assert "could not remove the mark" in (mac.logs / "install.log").read_text()


@posix
def test_the_installer_does_nothing_while_an_update_runs(mac):
    mac.updater()
    mac.environment("new")
    left = mac.leftovers()
    mac.note()
    with _update_running(mac.app):
        assert mac.install_sh().returncode == 1
    assert not mac.tool_installs() and mac.tag() == "new"
    assert not [name for name in [*left, NOTE] if not os.path.lexists(mac.app / name)]


@posix
def test_the_installer_removes_links_and_does_not_follow_them(mac):
    outside = mac.tmp / "outside"
    _script(outside / "bin" / "python", FAKE_ENV_PYTHON)
    (outside / "tag").write_text("outside")
    mac.prefix.parent.mkdir(parents=True)
    for name in ("tools/brkraw", OLD, NEXT, *KEPT_UVS):
        (mac.app / name).symlink_to(outside)
    before = sorted(p.name for p in outside.rglob("*"))
    assert mac.install_sh().returncode == 0
    assert mac.tag() == "installed" and not mac.prefix.is_symlink()
    assert not [name for name in (OLD, NEXT, *KEPT_UVS) if os.path.lexists(mac.app / name)]
    assert sorted(p.name for p in outside.rglob("*")) == before and (outside / "tag").read_text() == "outside"


@posix
def test_nothing_is_moved_or_removed_below_a_linked_tools_folder(mac):
    outside = mac.tmp / "another disk"
    _script(outside / "brkraw" / "bin" / "python", FAKE_ENV_PYTHON)
    (outside / "brkraw" / "file-of-before").write_text("")
    (outside / "other").write_text("keep")
    (mac.app / "tools").symlink_to(outside)
    done = mac.install_sh()
    assert done.returncode == 0, done.stderr
    assert (outside / "brkraw" / "file-of-before").exists() and (outside / "other").read_text() == "keep"
    assert (mac.app / "tools").is_symlink() and mac.tag() == "installed"
    assert "was not set aside" in (mac.logs / "install.log").read_text()


@posix
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root removes what has no write permission")
def test_an_earlier_version_that_cannot_be_removed_does_not_fail_the_installation(mac):
    mac.environment("new")
    locked = mac.environment("before", OLD) / "in use"
    locked.mkdir()
    (locked / "file").write_text("")
    mac.note()  # no updater.py: the installer installs over the unfinished update
    locked.chmod(0o555)
    try:
        done = mac.run("--install-only")
        assert done.returncode == 0, done.stderr
        assert (locked / "file").exists()
        assert "could not remove all of an earlier version" in (mac.logs / "install.log").read_text()
        assert not (mac.app / NOTE).exists()
        assert mac.run().returncode == 0
        assert [s[0] for s in mac.started()] == ["installed"]
    finally:
        locked.chmod(0o755)


# ---- I4: uninstalling ----
@posix
def test_uninstalling_leaves_nothing_of_the_updates(mac):
    mac.updater()
    mac.environment("new")
    mac.leftovers()
    mac.note()
    mac.own_uv("0.14.0")
    mac.logs.mkdir(parents=True)
    outside = mac.home / "data"
    outside.mkdir()
    (outside / "study").write_text("keep")
    (mac.app / "tools" / "brkraw.link").symlink_to(outside)
    (mac.app / MARK).write_text("set aside")
    done = subprocess.run(["/bin/bash", str(mac.res / "uninstall.sh")], env=mac.env, capture_output=True, timeout=60)
    assert done.returncode == 0
    assert not os.path.lexists(mac.app) and not os.path.lexists(mac.logs)
    assert (outside / "study").read_text() == "keep" and (mac.res / "uv").exists()


@posix
def test_uninstalling_removes_a_linked_app_folder_as_a_link(mac):
    elsewhere = mac.tmp / "elsewhere"
    elsewhere.mkdir()
    mac.app.rmdir()
    mac.app.symlink_to(elsewhere)
    subprocess.run(["/bin/bash", str(mac.res / "uninstall.sh")], env=mac.env, check=True, capture_output=True,
                   timeout=60)
    assert not os.path.lexists(mac.app) and elsewhere.is_dir()


# ---- the names, the files of the app, the Windows scripts (read only, not run) ----
def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_names_are_those_of_the_updater(tmp_path):
    app = tmp_path / "app"
    plan = updater.Plan("app", "", "", str(app / "tools" / "brkraw"), str(app), {}, [], [], [], "", 1)
    os.makedirs(plan.work)
    copy = Path(updater._copy_of_this(plan)).relative_to(app).as_posix()
    shell = _text(MAC / "repair.sh") + _text(MAC / "install.sh")
    assert f'"$SUPPORT/{NOTE}"' in shell and f'"$SUPPORT/{copy}"' in shell
    for name in (OLD, NEXT):
        assert name.replace("tools/brkraw", "$PREFIX") in shell
    assert f'"$SUPPORT/{UV}.old"' in shell
    windows = _text(WIN / "install.ps1")
    for name in (NOTE, copy):
        assert '"' + name.replace("/", "\\") + '"' in windows
    for name in (OLD, NEXT):
        assert name.replace("tools/brkraw", "$prefix") in windows
    assert f'"{UV}.old"' in windows and '"uv.exe.old"' in windows


def test_the_app_holds_what_its_scripts_read():
    copied = next(line for line in _text(MAC / "build.sh").splitlines() if line.startswith("cp install.sh"))
    assert "repair.sh" in copied.split()


def test_install_ps1_repairs_then_installs_then_removes():
    text = _text(WIN / "install.ps1")
    repair = text.index("\n    Repair-Update\n")
    install = text.index('Run-Step "packages"')
    proven = text.index('throw "brkraw.exe not found')
    removal = text.index("Remove-Tree $note")
    assert repair < install < proven < removal < text.index('Log ("ERROR: "')
    assert text.index("[IO.Directory]::Move($prefix, $aside)") < install
    assert "Remove-Item -Recurse" not in text.replace("# (Remove-Item -Recurse", "")


def test_install_ps1_leaves_what_is_below_a_linked_tools_folder():
    text = _text(WIN / "install.ps1")
    assert '$linked = Test-Link (Join-Path $InstallDir "tools")' in text
    assert "$restore = -not $linked" in text  # the catch block acts only when $restore is true
    assert text.index("if ($linked) {") < text.index("Remove-Tree $prefix  # an installation was stopped")
    assert text.index("if ($linked) {") < text.index("Remove-Tree $mark")
    assert "if (-not $linked) { Remove-Tree $mark }" in text
    assert "if (-not $linked) { $left += " in text


def test_install_ps1_puts_back_only_with_the_mark():
    text = _text(WIN / "install.ps1")
    assert '$mark = "$prefix.installing"' in text
    assert 'MARK="$PREFIX.installing"' in _text(MAC / "install.sh")
    stopped = text.index("elseif ((Test-Path -LiteralPath $mark) -and (Test-Path -LiteralPath $aside)) {")
    rubbish = text.index("try { Remove-Tree $aside }")
    written = text.index("Set-Content -LiteralPath $mark")
    moved = text.index("[IO.Directory]::Move($prefix, $aside)")
    install = text.index('Run-Step "packages"')
    unmarked = text.index("if (-not $linked) { Remove-Tree $mark }")
    assert stopped < rubbish < written < moved < install < unmarked < text.index("Remove-Tree $note")
    assert "if (Test-ToSetAside) { throw" in text
    assert "if ($restore -and (Test-Path -LiteralPath $mark) -and (Test-Path -LiteralPath $aside)) {" in text


def test_uninstall_ps1_removes_what_updates_made():
    text = _text(WIN / "uninstall.ps1")
    for name in ("tools", "update", "cache", "uv.exe", "uv.old", "uv.exe.old"):
        assert f'"{name}"' in text
    assert "Remove-Item -LiteralPath" not in text


# ---- I5: the script of the workflows ----
def _from_inside():
    spec = importlib.util.spec_from_file_location("update_from_inside",
                                                  TOOLS / "installer-tests" / "update_from_inside.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_higher_wheel_says_the_higher_version(tmp_path):
    script = _from_inside()
    wheel = tmp_path / "brkraw_viewer-0.6.1rc2-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as out:
        out.writestr("brkraw_viewer/__init__.py", "")
        out.writestr("brkraw_viewer-0.6.1rc2.dist-info/METADATA", "Name: brkraw-viewer\nVersion: 0.6.1rc2\n")
        out.writestr("brkraw_viewer-0.6.1rc2.dist-info/RECORD", "")
    (tmp_path / "higher").mkdir()
    made, version = script.higher_wheel(wheel, tmp_path / "higher")
    assert version == "0.6.2" and made.name == "brkraw_viewer-0.6.2-py3-none-any.whl"
    with zipfile.ZipFile(made) as out:
        data = out.read("brkraw_viewer-0.6.2.dist-info/METADATA")
        assert b"Version: 0.6.2\n" in data
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record = out.read("brkraw_viewer-0.6.2.dist-info/RECORD").decode()
        assert f"brkraw_viewer-0.6.2.dist-info/METADATA,sha256={digest},{len(data)}" in record
        assert not [name for name in out.namelist() if "0.6.1rc2" in name]
    assert updater._ADDRESS.fullmatch(script.address(made))


def test_the_end_of_a_switch_is_read_from_the_log(tmp_path):
    script, log = _from_inside(), tmp_path / "update.log"
    assert script.switch_result(log) == ""
    log.write_text("2026-01-01 10:00:00 === prepare: x\n2026-01-01 10:00:01 === switch: x\n")
    assert script.switch_result(log) == ""
    log.write_text(log.read_text() + "2026-01-01 10:00:02 not updated: no\n")
    assert script.switch_result(log) == "not updated: no"


@pytest.mark.parametrize("system", ["linux", "macos", "windows"])
def test_the_workflows_update_from_inside_before_they_uninstall(system):
    text = _text(TOOLS.parent / ".github" / "workflows" / f"{system}-installer.yml")
    update = text.index("tools/installer-tests/update_from_inside.py update")
    again = text.index("tools/installer-tests/update_from_inside.py again")
    assert update < again < text.index("- name: Uninstall and check removal")
