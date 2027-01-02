"""Update an installation of our installers from inside, as the button does, and check what is there after it.

Used by the smoke jobs of .github/workflows/{linux,macos,windows}-installer.yml and by
tools/linux-installer/test-updates.sh. Standard library only here; the
update itself is updates.make_plan/write_plan, updater.prepare and updater.start_switch of the installed viewer.

The two wheels handed over are pinned with SHA-256; dependencies and uv come from the package index
without pins, as in the viewer on every system.

    update --app APP [--resources DIR]   update to a wheel of the same source with a higher version
                                         (--newer-uv: with the newest uv of the index too)
    again --app APP [--resources DIR]    after the same installer ran once more

APP is the BrkRaw folder; DIR holds wheels/, uv and the launcher (macOS: Contents/Resources; Windows: APP; Linux:
the content of the installer, unpacked with `sh FILE --unpack DIR`). The check of the window needs a display.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

WINDOWS = sys.platform == "win32"
PREPARE_SECONDS = 1200
SWITCH_SECONDS = 300
CHECK_SECONDS = 300
# What an update keeps while the new version is not proven; after a good update or a new installation: nothing.
LEFTOVERS = ("update/switch.json", "tools/brkraw.old", "tools/brkraw.next", "tools/brkraw.before-install",
             "tools/brkraw.installing",
             "uv.old", "uv.exe.old")


class Failed(Exception):
    pass


def higher(version: str) -> str:
    """A version above ``version``: the last number of its release part plus one."""
    release = re.match(r"\d+(?:\.\d+)*", version).group(0).split(".")
    return ".".join([*release[:-1], str(int(release[-1]) + 1)])


def higher_wheel(wheel: Path, folder: Path) -> tuple:
    """(path, version) of a copy of ``wheel`` that says it is a higher version."""
    name, old, tags = wheel.name.split("-", 2)
    new = higher(old)
    target = folder / f"{name}-{new}-{tags}"
    before, after = (f"{name}-{old}.", f"{name}-{new}.")
    record = f"{after}dist-info/RECORD"
    rows = []
    with zipfile.ZipFile(wheel) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename.startswith(before):
                info.filename = after + info.filename[len(before):]
            if info.filename == record:
                continue
            if info.filename == f"{after}dist-info/METADATA":
                data, found = re.subn(rb"(?m)^Version: [^\r\n]*", b"Version: " + new.encode(), data, count=1)
                if not found:
                    raise Failed(f"no version in the metadata of {wheel.name}")
            out.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
            if not info.filename.endswith("/"):
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
                rows.append((info.filename, f"sha256={digest}", len(data)))
        text = io.StringIO()
        csv.writer(text, lineterminator="\n").writerows([*rows, (record, "", "")])
        out.writestr(record, text.getvalue())
    return target, new


def address(wheel: Path) -> str:
    return f"{wheel.resolve().as_uri()}#sha256={hashlib.sha256(wheel.read_bytes()).hexdigest()}"


def bundled(resources: Path, name: str) -> tuple:
    """(path, version) of the one wheel of ``name`` that the installer brought."""
    found = sorted((resources / "wheels").glob(f"{name}-*.whl"))
    if len(found) != 1:
        raise Failed(f"expected one {name} wheel in {resources / 'wheels'}, found {[p.name for p in found]}")
    return found[0], found[0].name.split("-")[1]


def python_of(app: Path) -> Path:
    return app / "tools" / "brkraw" / ("Scripts/python.exe" if WINDOWS else "bin/python")


def run(command: list, seconds: float, **options) -> subprocess.CompletedProcess:
    print("run:", *command, flush=True)
    try:
        done = subprocess.run([str(part) for part in command], timeout=seconds, **options)
    except subprocess.TimeoutExpired:
        raise Failed(f"not ended after {seconds} seconds: {command}") from None
    if done.returncode != 0:
        for stream in (done.stdout, done.stderr):
            if stream:
                print(stream, flush=True)
        raise Failed(f"exit {done.returncode}: {command}")
    return done


def check_installation(app: Path, resources: Path, version: str) -> None:
    """The viewer of ``version`` is installed and starts, the command answers and nothing of an update is left."""
    python = python_of(app)
    found = run([python, "-c", "from importlib.metadata import version; print(version('brkraw-viewer'))"],
                CHECK_SECONDS, capture_output=True, text=True).stdout.strip()
    if found != version:
        raise Failed(f"brkraw-viewer is {found}, not {version}")
    left = [name for name in LEFTOVERS if os.path.lexists(app / name)]
    if left:
        raise Failed(f"left over in {app}: {left}")
    if sys.platform.startswith("linux"):
        run([app / "bin" / "brkraw-viewer", "--check"], CHECK_SECONDS)
    else:
        run([python, resources / ("launch-viewer.pyw" if WINDOWS else "launch-viewer.py"), "--check"], CHECK_SECONDS)
    run([app / "bin" / ("brkraw.exe" if WINDOWS else "brkraw"), "--version"], CHECK_SECONDS)


def switch_result(log: Path) -> str:
    """The last word of the updater about the switch: "updated", "canceled", "not updated: ..." or ""."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    result, switching = "", False
    for line in text.splitlines():
        said = line.split(" ", 2)[-1]
        if said.startswith("=== switch:"):
            result, switching = "", True
        elif switching and (said in ("updated", "canceled") or said.startswith("not updated:")):
            result = said
    return result


def wait_until_still(app: Path) -> None:
    """Linux: until the updater and what it started have ended; the installer refuses while anything runs."""
    folder = os.path.realpath(app / "python") + os.sep

    def running() -> list:
        found = []
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    if os.readlink(f"/proc/{name}/exe").startswith(folder):
                        found.append(name)
                except OSError:
                    pass
        return found

    end = time.monotonic() + SWITCH_SECONDS
    while running():
        if time.monotonic() >= end:
            raise Failed(f"still running after {SWITCH_SECONDS} seconds: {running()}")
        time.sleep(1)


def start(app: Path, resources: Path, viewer: Path, new: str, newer_uv: bool = False) -> None:
    """Runs on the Python of the installation, which is the viewer that asks for the update and then closes."""
    from brkraw_viewer.app.services import updater, updates

    env = updates.environment()
    if env.mode != "app" or env.problem:
        raise Failed(f"not taken for an installation of our installers: {env}")
    installer = updates.pick_installer("auto", env)
    rows = [updates.Package(installer.installer, updates.installer_version(installer), "installer")]
    brkraw, brkraw_version = bundled(resources, "brkraw")
    uv_version = ""
    if newer_uv:
        found = updates.look_up(updates.Package(installer.installer, rows[0].version, "installer"))
        if not found.newest or found.newest == rows[0].version or (
                sys.platform.startswith("linux") and not found.update_known):
            raise Failed(f"no newer uv than {rows[0].version} was found on the index")
        uv_version = found.newest
    outcome = updates.Outcome(installer_new=uv_version, packages=[
        {"name": "brkraw", "old": brkraw_version, "new": brkraw_version, "spec": address(brkraw)},
        {"name": "brkraw-viewer", "old": bundled(resources, "brkraw_viewer")[1], "new": new,
         "spec": address(viewer)},
    ])
    plan = updates.make_plan(outcome, rows, env, installer)
    # Restart with the viewer check. On Linux the switch still holds the lock,
    # so try the shell starter only after the switch has finished.
    folder = app if sys.platform.startswith("linux") else resources
    launcher = folder / ("launch-viewer.pyw" if WINDOWS else "launch-viewer.py")
    plan["restart"] = {"argv": [sys.executable, str(launcher), "--check"], "cwd": str(app)}
    path = str(updates.write_plan(plan, updates.work_folder(env)))
    updater.prepare(path, lambda line: print(line, flush=True))
    updater.start_switch(path)


def update(app: Path, resources: Path, newer_uv: bool = False) -> None:
    work = Path(tempfile.mkdtemp(prefix="brkraw-higher-"))
    viewer, new = higher_wheel(bundled(resources, "brkraw_viewer")[0], work)
    env = os.environ.copy()
    if sys.platform.startswith("linux"):
        env.pop("BRKRAW_UV", None)  # Discover the installed uv as the viewer does.
    else:
        env["BRKRAW_UV"] = str(resources / ("uv.exe" if WINDOWS else "uv"))
    # Not captured: the detached updater inherits the streams, and a pipe would be open as long as it runs.
    run([python_of(app), Path(__file__).resolve(), "start", "--app", app, "--resources", resources,
         "--viewer", viewer, "--new", new, *(["--newer-uv"] if newer_uv else [])], PREPARE_SECONDS, env=env)
    log = app / "update" / "update.log"
    end = time.monotonic() + SWITCH_SECONDS
    while not switch_result(log):
        if time.monotonic() >= end:
            raise Failed(f"the switch has not ended after {SWITCH_SECONDS} seconds")
        time.sleep(1)
    if switch_result(log) != "updated":
        raise Failed(f"the switch ended with: {switch_result(log)}")
    if sys.platform.startswith("linux"):
        wait_until_still(app)
    check_installation(app, resources, new)
    print(f"updated to brkraw-viewer {new}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=("update", "start", "again"))
    parser.add_argument("--app", required=True)
    parser.add_argument("--resources")
    parser.add_argument("--viewer")
    parser.add_argument("--new")
    parser.add_argument("--newer-uv", action="store_true")
    args = parser.parse_args(argv)
    app = Path(args.app).resolve()
    resources = Path(args.resources or args.app).resolve()
    try:
        if args.what == "start":
            start(app, resources, Path(args.viewer), args.new, args.newer_uv)
        elif args.what == "update":
            update(app, resources, args.newer_uv)
        else:
            check_installation(app, resources, bundled(resources, "brkraw_viewer")[1])
    except Exception as exc:  # noqa: BLE001 - every failure shows the log of the update
        print(f"::error::{args.what}: {type(exc).__name__}: {exc}", flush=True)
        log = app / "update" / "update.log"
        print(f"---- {log} ----")
        print(log.read_text(encoding="utf-8", errors="replace") if log.is_file() else "(not there)", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    sys.exit(main())
