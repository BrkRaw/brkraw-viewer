"""The updater: builds the new version beside the present one, and switches after the viewer has closed.

Standard library only, and nothing of brkraw or the viewer is imported: a copy of this file runs with the
base Python while the environment of the viewer is replaced. The plan is one JSON file (``load_plan``).

``prepare(plan_path, emit)``
    mode ``app``, while the viewer runs: a new uv and a new environment ``<app>/tools/brkraw.next``, both
    tried. The present environment is not touched. Mode ``own``: nothing.
``start_switch(plan_path)``
    starts the detached process (``run_switch``) and returns at once. Mode ``own`` is refused: that
    environment is updated by hand.
``repair(app)``
    mode ``app``: puts the version before back after a switch that was stopped before the new viewer was seen
    to run. For whatever starts BrkRaw and finds no environment; also
    ``python <app>/update/run/updater.py repair <app>``.

Only ready-made packages (wheels) are installed: nothing is ever compiled on the computer of the user.

A switch renames whole environments. ``<app>/update/switch.json`` is written before its first rename and
removed after the new viewer started well; while it is there the new version is not proven, and
``brkraw.old`` and ``uv.old`` are what runs again.

Folders: ``<app>/update`` holds the copy of this file, the log and what is needed for a moment. Nothing
outside ``<app>`` is written, renamed or removed.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

SCHEMA = 1
READY = "brkraw-update.json"  # inside brkraw.next once it was tried; without it the switch refuses

WINDOWS = sys.platform == "win32"
CLOSE_SECONDS = 60.0  # the viewer that asked for the update has this long to end
SETTLE_SECONDS = 15.0  # its helper processes end a moment later
WATCH_SECONDS = 10.0  # a new viewer that ends with an error within this time counts as not started
INSTALL_SECONDS = 1800.0
TRY_SECONDS = 180.0
WINDOW_MS = 1500  # how long the window of the trial stays
RENAME_TRIES = 40 if WINDOWS else 1  # a virus scanner may hold a file for a moment

Emit = Callable[[str], None]


class UpdateFailed(Exception):
    """The update did not take place; the message is for the user."""


class _Busy(UpdateFailed):
    """Another process holds the lock of the updater."""


class _Canceled(Exception):
    """The user chose Cancel in the window of the updater."""


# ---- the plan ----
@dataclass
class Plan:
    mode: str
    python: str
    base_python: str
    prefix: str
    app: str
    installer: Dict[str, Any]
    packages: List[Dict[str, Any]]
    imports: List[str]
    argv: List[str]
    cwd: str
    viewer_pid: int
    log: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def root(self) -> str:
        """The folder everything written lies in."""
        return self.app if self.mode == "app" else self.prefix

    @property
    def work(self) -> str:
        return os.path.join(self.root, "update" if self.mode == "app" else "brkraw-update")

    @property
    def next(self) -> str:
        return self.prefix + ".next"

    @property
    def old(self) -> str:
        return self.prefix + ".old"

    @property
    def uv(self) -> str:
        return _uv_of(self.app)

    @property
    def new_uv_version(self) -> str:
        """The version of uv to fetch; "" when uv stays."""
        new = str(self.installer.get("new_version") or "")
        return "" if new == str(self.installer.get("version") or "") else new


def _uv_of(app: str) -> str:
    return os.path.join(app, "uv.exe" if WINDOWS else "uv")


_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*")
_ADDRESS = re.compile(r"(?:https|file)://[^\s\\]+#sha256=[0-9a-fA-F]{64}")
_MODULE = re.compile(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*")


def load_plan(plan_path: str | os.PathLike) -> Plan:
    """Read and check the plan; ``UpdateFailed`` when it is not one of schema 1."""
    try:
        with open(plan_path, encoding="utf-8") as stream:
            raw = json.load(stream)
    except (OSError, ValueError) as exc:
        raise UpdateFailed(f"The plan of the update cannot be read: {exc}") from exc

    def need(good: Any, what: str) -> None:
        if not good:
            raise UpdateFailed(f"The plan of the update is not usable ({what}). Nothing was changed.")

    need(isinstance(raw, dict), "not an object")
    if raw.get("schema") != SCHEMA:
        raise UpdateFailed(
            f"The plan of the update has the unknown schema {raw.get('schema')!r}. Nothing was changed.")
    mode = raw.get("mode")
    need(mode in ("app", "own"), "mode")
    for key in ("python", "base_python", "prefix") + (("app",) if mode == "app" else ()):
        need(isinstance(raw.get(key), str) and os.path.isabs(raw[key]), key)
    installer = raw.get("installer")
    need(isinstance(installer, dict) and installer.get("kind") in ("uv", "pip"), "installer")
    need(mode == "own" or installer["kind"] == "uv", "installer")
    if installer["kind"] == "uv":
        need(isinstance(installer.get("path"), str) and os.path.isabs(installer["path"]), "installer path")
        for key in ("version", "new_version"):
            need(not installer.get(key) or _VERSION.fullmatch(str(installer[key])), "installer version")
    packages = raw.get("packages")
    need(isinstance(packages, list) and packages, "packages")
    for item in packages:
        need(isinstance(item, dict), "packages")
        name, new, spec = (str(item.get(key) or "") for key in ("name", "new", "spec"))
        need(_NAME.fullmatch(name) and _VERSION.fullmatch(new), f"package {name!r}")
        need(spec == f"{name}=={new}" or _ADDRESS.fullmatch(spec), f"source of {name}")
    imports = raw.get("imports") or []
    need(isinstance(imports, list) and all(isinstance(m, str) and _MODULE.fullmatch(m) for m in imports), "imports")
    restart = raw.get("restart")
    need(isinstance(restart, dict), "restart")
    argv = restart.get("argv")
    need(isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv), "restart")
    pid = raw.get("viewer_pid")
    need(isinstance(pid, int) and not isinstance(pid, bool) and pid > 0, "viewer_pid")

    app = os.path.abspath(raw["app"]) if mode == "app" else ""
    prefix = os.path.abspath(raw["prefix"])
    if mode == "app":
        need(os.path.normcase(prefix) == os.path.normcase(os.path.join(app, "tools", "brkraw")), "prefix")
    plan = Plan(mode, raw["python"], raw["base_python"], prefix, app, installer, packages, imports, argv,
                str(restart.get("cwd") or ""), pid, raw=raw)
    if not os.path.isdir(plan.root):
        raise UpdateFailed(f"The folder {plan.root} is not there. Nothing was changed.")
    # A folder that points elsewhere would take the update out of the folder it belongs to.
    for folder in (plan.work,) + ((prefix, plan.next, plan.old) if mode == "app" else ()):
        link = _link_on_the_way(folder, plan.root)
        if link and link not in (plan.next, plan.old):  # those two are removed as links, never followed
            raise UpdateFailed(f"{link} is a link to another place, BrkRaw does not update through it. "
                               "Nothing was changed.")
    log = str(raw.get("log") or "")
    if not (os.path.isabs(log) and _within(log, plan.root) and not _link_on_the_way(log, plan.root)
            and os.path.isdir(os.path.dirname(log))):
        log = os.path.join(plan.work, "update.log")
    plan.log = os.path.abspath(log)
    return plan


# ---- files ----
def _is_link(path: str) -> bool:
    """A symbolic link, or a junction of Windows."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == 0xA0000003


def _within(path: str, root: str) -> bool:
    path, root = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))
    return path.startswith(root.rstrip(os.sep) + os.sep)


def _link_on_the_way(path: str, root: str) -> str:
    """The first link below ``root`` on the way to ``path`` (itself too), or ""."""
    here = root
    for part in os.path.relpath(path, root).split(os.sep):
        here = os.path.join(here, part)
        if _is_link(here):
            return here
    return ""


def _discard(path: str) -> None:
    """Remove a file, a folder or a link; never what a link points to. OSError when something stays."""
    if not os.path.lexists(path):
        return
    if _is_link(path):
        if WINDOWS and os.path.isdir(path):
            os.rmdir(path)
        else:
            os.unlink(path)
        return
    if not os.path.isdir(path):
        os.unlink(path)
        return
    with contextlib.suppress(FileNotFoundError):  # first: a folder that is half removed is not ready
        os.unlink(os.path.join(path, READY))

    def again(function: Callable[[str], Any], name: str, _info: Any) -> None:
        parent = os.path.dirname(name)
        for item in (parent, name):
            if (item == path or _within(item, path)) and not _is_link(item):  # read-only files
                with contextlib.suppress(OSError):
                    os.chmod(item, os.lstat(item).st_mode | stat.S_IRWXU)
        if function in (os.unlink, os.remove, os.rmdir):
            function(name)
        else:
            shutil.rmtree(name)

    shutil.rmtree(path, onerror=again)


def _quietly_discard(path: str, log: Emit) -> None:
    try:
        _discard(path)
    except OSError as exc:
        log(f"could not remove {path}: {exc}")


def _fresh(path: str) -> str:
    _discard(path)
    os.mkdir(path)
    return path


def _rename(source: str, target: str) -> None:
    for left in reversed(range(RENAME_TRIES)):
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.25)


def _write_json(path: str, value: Any) -> None:
    """Whole or not at all, also when the power fails."""
    part = path + ".part"
    _discard(part)
    with open(part, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=1)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(part, path)


def _logger(plan: Plan) -> Emit:
    def log(text: str) -> None:
        with contextlib.suppress(OSError):
            if _is_link(plan.log):
                _discard(plan.log)
            with open(plan.log, "a", encoding="utf-8", errors="replace") as stream:
                stream.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")

    return log


@contextlib.contextmanager
def _lock(work: str, wait: float = 0.0) -> Iterator[None]:
    """One update at a time. The system releases the lock when the process ends, however it ends."""
    os.makedirs(work, exist_ok=True)
    name = os.path.join(work, "lock")
    if _is_link(name):
        _discard(name)
    end = time.monotonic() + wait
    with open(name, "a+b") as stream:
        while True:
            try:
                if WINDOWS:
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
                else:
                    import fcntl

                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError) as exc:
                if time.monotonic() >= end:
                    raise _Busy("Another update of BrkRaw is running. Wait until it has ended.") from exc
                time.sleep(0.2)
            except OSError:
                break  # a file system without locks
        yield


def _note_of(app: str) -> str:
    """There from before the first rename of a switch until its new viewer started well."""
    return os.path.join(app, "update", "switch.json")


def _is_kept(path: str) -> bool:
    return os.path.isdir(path) and not _is_link(path)


def _to_put_right(app: str) -> bool:
    prefix = os.path.join(app, "tools", "brkraw")
    return os.path.lexists(_note_of(app)) or (not os.path.lexists(prefix) and _is_kept(prefix + ".old"))


def _read_note(path: str) -> Any:
    """The JSON of a note; None when it cannot be read, or it or its folder is a link (then it is not opened)."""
    if _is_link(os.path.dirname(path)) or _is_link(path):
        return None
    try:
        with open(path, encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return None


def _added_uv(note: str) -> bool:
    """Whether the switch of ``note`` put a uv where there was none; False in doubt, so no uv is lost."""
    value = _read_note(note)
    return isinstance(value, dict) and value.get("uv_added") is True


def _go_back(app: str, log: Emit) -> bool:
    """Put ``brkraw.old`` and its uv back; True when done. The caller holds the lock.

    May be stopped after any step and called again: the new environment goes aside first, and the old one
    comes back last, so while the uv is changed there is no environment and the next call goes on.
    """
    prefix, uv, note = os.path.join(app, "tools", "brkraw"), _uv_of(app), _note_of(app)
    old, kept, aside = prefix + ".old", uv + ".old", prefix + ".next"
    noted, there = os.path.lexists(note), os.path.lexists(prefix)
    if there and not noted:
        return False
    back = _is_kept(old)
    if back:
        log(f"an update was not finished; the version before is put back into {prefix}")
        if there:
            _discard(aside)
            _rename(prefix, aside)
        if _is_link(kept) or os.path.isfile(kept):
            os.replace(kept, uv)  # a link of the user goes back as the link it is
        elif noted and _added_uv(note):
            _discard(uv)
        _rename(old, prefix)
    if noted:
        _discard(note)
    if back and there:  # only what was moved there here; else it is the environment that is ready
        _quietly_discard(aside, log)
    return back


def repair(app: str | os.PathLike) -> bool:
    """Mode app: put back the version before an unfinished switch; True when it was put back.

    Does nothing while an update holds the lock. ``OSError`` when a file is in use: call it again.
    """
    app = os.path.abspath(app)
    work = os.path.join(app, "update")
    if _is_link(os.path.join(app, "tools")) or _is_link(work) or not _to_put_right(app):
        return False
    try:
        with _lock(work):
            return _go_back(app, lambda text: None)
    except _Busy:
        return False


def recover(plan: Plan, log: Emit) -> None:
    """``repair`` for the updater itself, which holds the lock."""
    _go_back(plan.app, log)


# ---- running programs ----
def _child_env() -> Dict[str, str]:
    """The environment of the viewer, for the viewer and what is tried with it."""
    env = dict(os.environ)
    env.pop("__PYVENV_LAUNCHER__", None)  # it would make the base Python of macOS and Windows another one
    return env


_KEPT_SETTINGS = {
    "UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_NATIVE_TLS", "UV_SYSTEM_CERTS", "UV_HTTP_TIMEOUT", "UV_INSECURE_HOST",
    "PIP_INDEX_URL", "PIP_CERT", "PIP_CLIENT_CERT", "PIP_PROXY", "PIP_DEFAULT_TIMEOUT", "PIP_TRUSTED_HOST",
}


def _installer_env(plan: Plan) -> Dict[str, str]:
    """No settings that add a second index or another target; cache and temporary files inside our folder."""
    env = {key: value for key, value in _child_env().items()
           if key in _KEPT_SETTINGS or not key.startswith(("UV_", "PIP_", "PYTHON", "VIRTUAL_ENV", "CONDA_PREFIX"))}
    cache = os.path.join(plan.app, "cache")
    if _is_link(cache):
        cache = os.path.join(plan.work, "cache")
    tmp = os.path.join(plan.work, "tmp")
    for folder in (cache, tmp):
        if _is_link(folder):
            _discard(folder)
    os.makedirs(tmp, exist_ok=True)
    env.update(UV_NO_CONFIG="1", UV_PYTHON_DOWNLOADS="never", UV_NO_PROGRESS="1", UV_CACHE_DIR=cache,
               PIP_CONFIG_FILE=os.devnull, PIP_CACHE_DIR=cache, PIP_NO_INPUT="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
               PYTHONUTF8="1", TMPDIR=tmp, TEMP=tmp, TMP=tmp)
    return env


def _apart() -> Dict[str, Any]:
    """Popen options: a process group of its own, no console window."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {"start_new_session": True}


def _kill_tree(process: subprocess.Popen) -> None:
    """End a program started here, with what it started."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)  # type: ignore[attr-defined]
        else:
            os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        process.kill()


def _run(cmd: Sequence[str], log: Emit, env: Dict[str, str], cwd: str, seconds: float) -> Tuple[Optional[int], List[str]]:
    """Exit code (None: it took too long, or it does not start) and the lines written."""
    log("run: " + " ".join(cmd))
    lines: List[str] = []
    try:
        process = subprocess.Popen(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=env, cwd=cwd, text=True, encoding="utf-8",
                                   errors="replace", **_apart())
    except OSError as exc:
        log(f"  {exc}")
        return None, [str(exc)]

    def read() -> None:
        with contextlib.suppress(OSError, ValueError):
            for line in process.stdout or ():
                lines.append(line.rstrip())
                log("  " + line.rstrip())

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    code: Optional[int] = None
    try:
        code = process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        lines.append(f"no answer within {seconds:.0f} seconds")
        log("  " + lines[-1])
        _kill_tree(process)
        process.wait()
    reader.join(5)
    log(f"  ended with {code}")
    return code, lines


def _tail(lines: Sequence[str], count: int = 4) -> str:
    return "\n".join([line for line in lines if line.strip()][-count:])


def _console(python: str) -> str:
    """python.exe for pythonw.exe, whose output would be lost."""
    folder, name = os.path.split(python)
    if name.lower() == "pythonw.exe":
        other = os.path.join(folder, "python.exe")
        return other if os.path.isfile(other) else python
    return python


def _windowed(python: str) -> str:
    folder, name = os.path.split(python)
    other = os.path.join(folder, "pythonw.exe")
    return other if WINDOWS and name.lower() == "python.exe" and os.path.isfile(other) else python


def _python_in(prefix: str) -> str:
    return os.path.join(prefix, "Scripts", "python.exe") if WINDOWS else os.path.join(prefix, "bin", "python")


def _copy_of_this(plan: Plan) -> str:
    """This file, copied to where the update does not replace it."""
    here = os.path.abspath(__file__)
    copy = os.path.join(plan.work, "run", "updater.py")
    if os.path.normcase(here) != os.path.normcase(copy):
        _fresh(os.path.dirname(copy))
        shutil.copyfile(here, copy)
    return copy


# ---- the trial ----
def _try(plan: Plan, python: str, log: Emit) -> None:
    """Versions, ``viewer --help``, a hidden window, every plugin; ``UpdateFailed`` names what does not work."""
    env = _child_env()
    # A folder of its own: the running viewer keeps its settings, and no study is opened.
    config = _fresh(os.path.join(plan.work, "trial"))
    for name in ("BRKRAW_PATH", "BRKRAW_SCAN_ID", "BRKRAW_RECO_ID", "BRKRAW_VIEWER_REGISTRY_PATH",
                 "BRKRAW_VIEWER_DEBUG"):
        env.pop(name, None)
    env.update(BRKRAW_CONFIG_HOME=os.path.join(config, "brkraw"), PYTHONIOENCODING="utf-8")
    base = [_console(python), _copy_of_this(plan)]
    versions = [f"{item['name']}=={item['new']}" for item in plan.packages]
    steps = (
        ("The packages are not the ones asked for", ["try-versions", *versions]),
        ("The new viewer does not start", ["try-help"]),
        ("The new viewer cannot open its window", ["try-window"]),
        ("A plugin does not work with the new version", ["try-imports", *plan.imports]),
    )
    try:
        for problem, args in steps:
            code, lines = _run([*base, *args], log, env, config, TRY_SECONDS)
            if code != 0:
                said = [line[9:] for line in lines if line.startswith("PROBLEM: ")]
                raise UpdateFailed(f"{problem}: {said[-1] if said else _tail(lines, 1) or 'no reason given'}")
    finally:
        _quietly_discard(config, log)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _plain_version(version: str) -> str:
    """1.0-RC.1 and 1.0rc1 are one version, so are 1.0 and 1.0.0."""
    text = version.strip().lower()
    for long, short in (("alpha", "a"), ("beta", "b"), ("preview", "rc"), ("pre", "rc")):
        text = text.replace(long, short)
    text = re.sub(r"[-_.]?(rc|a|b)[-_.]?(?=\d)", r"\1", text)
    return re.sub(r"(\.0)+(?=$|[a-z+])", "", text)


def _child_versions(wanted: Sequence[str]) -> str:
    from importlib import metadata

    for item in wanted:
        name, _, version = item.partition("==")
        try:
            found = metadata.version(name)
        except metadata.PackageNotFoundError:
            return f"{name} is missing"
        if _plain_version(found) != _plain_version(version):
            return f"{name} is {found}, not {version}"
    return ""


def _child_main(args: List[str]) -> str:
    """``brkraw <args>`` in this process, as the launchers of the installers do; "" when it ended well."""
    sys.argv = ["brkraw", *args]
    code: Any = None
    try:
        from brkraw.cli import main

        code = main(list(args))
    except SystemExit as exc:
        code = exc.code
    return "" if code in (0, None) else f"it ended with {code}"


def _child_window() -> str:
    """Start the viewer as usual, but hidden, and close it as its close button does."""
    import tkinter as tk

    made: List[Any] = []
    first = tk.Tk.__init__

    def close(root: Any) -> None:
        with contextlib.suppress(tk.TclError):
            handler = root.tk.call("wm", "protocol", root._w, "WM_DELETE_WINDOW")
            if handler:
                root.tk.eval(str(handler))
        with contextlib.suppress(tk.TclError):
            if root.winfo_exists():
                root.destroy()

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        first(self, *args, **kwargs)
        self.withdraw()
        if not made:
            self.after(WINDOW_MS, lambda: close(self))
        made.append(self)

    tk.Tk.__init__ = init  # type: ignore[method-assign]
    for name in ("deiconify", "lift", "tkraise", "focus_force"):  # the viewer brings its window to the front
        setattr(tk.Tk, name, lambda self, *args, **kwargs: None)
    return _child_main(["viewer"]) or ("" if made else "no window was opened")


def _child_imports(modules: Sequence[str]) -> str:
    import importlib

    for module in modules:
        try:
            importlib.import_module(module)
        except BaseException as exc:  # noqa: BLE001 - a plugin may even call sys.exit
            return f"{module}: {type(exc).__name__}: {exc}"
    return ""


def _child(args: List[str]) -> int:
    """The part that runs inside the environment that is tried."""
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.path and os.path.abspath(sys.path[0]) == here:
        del sys.path[0]
    what, rest = args[0], args[1:]
    try:
        problem = {
            "try-versions": lambda: _child_versions(rest),
            "try-help": lambda: _child_main(["viewer", "--help"]),
            "try-window": _child_window,
            "try-imports": lambda: _child_imports(rest),
        }[what]()
    except BaseException as exc:  # noqa: BLE001 - every way to fail is a reason to name
        import traceback

        traceback.print_exc()
        problem = f"{type(exc).__name__}: {exc}"
    if problem:
        print("\nPROBLEM: " + " ".join(problem.split()), flush=True)
        return 1
    return 0


# ---- B1: before the viewer closes ----
def _requirements(plan: Plan) -> str:
    """The exact versions as a requirements file: only there does uv check the sha256 of an address."""
    path = os.path.join(plan.work, "requirements.txt")
    _discard(path)
    with open(path, "w", encoding="utf-8") as stream:
        for item in plan.packages:
            spec = item["spec"]
            stream.write((f"{item['name']} @ {spec}" if "://" in spec else spec) + "\n")
    return path


_NO_WHEEL = re.compile(r"([\w.-]+==[\w.!+-]+) has no (?:usable )?wheels"  # uv
                       r"|there is no version of ([\w.-]+==[\w.!+-]+)"
                       r"|([\w.-]+) was not found in the package registry"
                       r"|No matching distribution found for ([^\s;,]+)")  # pip


def _no_wheel(lines: Sequence[str]) -> str:
    """The package the installer found no wheel of; "" when it failed for another reason, or did not fail."""
    text = " ".join(" ".join(lines).split())  # uv breaks its lines anywhere
    missing = _NO_WHEEL.search(text)
    if not missing or "Retrying (" in text:  # pip says the same without a network, after its retries
        return ""
    return next(name for name in missing.groups() if name)


def _why_not_installed(lines: Sequence[str]) -> str:
    missing = _no_wheel(lines)
    if missing:
        return (f"There is no ready-made package (wheel) of {missing} "
                "for this computer, and BrkRaw does not compile one.")
    return "The new packages could not be installed. Is there a network connection?\n" + _tail(lines)


def _new_uv(plan: Plan) -> str:
    """The new uv of this update; "" when it is not there. A link on the way to it could lead outside: no uv."""
    name = "uv.exe" if WINDOWS else "uv"
    for folder in ("bin", "Scripts"):
        path = os.path.join(plan.work, "uv-new", folder, name)
        if not _link_on_the_way(path, plan.work) and os.path.isfile(path):
            return path
    return ""


def _ready_note(plan: Plan) -> Dict[str, Any]:
    return {"schema": SCHEMA, "uv": plan.new_uv_version,
            "packages": sorted([_norm(item["name"]), str(item["new"]), item["spec"]] for item in plan.packages)}


def _is_ready(plan: Plan) -> bool:
    note = _read_note(os.path.join(plan.next, READY))
    return note == _ready_note(plan) and bool(_new_uv(plan) or not plan.new_uv_version)


def prepare(plan_path: str | os.PathLike, emit: Emit) -> None:
    """Mode app: build the new uv and the new environment beside the present ones and try them.

    ``emit`` gets one line of text per step. ``UpdateFailed``: the reason; nothing in use was changed.
    """
    plan = load_plan(plan_path)
    if plan.mode != "app":
        return
    try:
        with _lock(plan.work):
            log = _logger(plan)
            log(f"=== prepare: {', '.join(item['spec'] for item in plan.packages)}")
            try:
                _prepare(plan, emit, log)
            except (UpdateFailed, OSError) as exc:
                log(f"failed: {exc}")
                for path in (plan.next, os.path.join(plan.work, "uv-new")):
                    _quietly_discard(path, log)
                raise
            finally:
                _quietly_discard(os.path.join(plan.work, "tmp"), log)
    except UpdateFailed as exc:
        raise UpdateFailed(f"{exc}\nNothing was changed. Details: {plan.log}") from exc
    except OSError as exc:
        raise UpdateFailed(f"The update could not be prepared: {exc}\nNothing was changed. Details: {plan.log}") from exc


def _prepare(plan: Plan, emit: Emit, log: Emit) -> None:
    def say(text: str) -> None:
        log(text)
        emit(text)

    note = _note_of(plan.app)
    # The viewer that asks, this very process, runs from the environment a switch put in place: that proves it.
    # No process number of the plan tells that: it can belong to another program by now.
    if os.path.lexists(note) and _is_kept(plan.old) and os.path.isdir(plan.prefix) and _runs_from(plan.prefix):
        _discard(note)
    recover(plan, log)
    if not os.path.isdir(plan.prefix):
        raise UpdateFailed(f"The environment {plan.prefix} is not there.")
    for left in (plan.next, plan.old, plan.uv + ".old", plan.uv + ".old.part", os.path.join(plan.work, "uv-new")):
        _discard(left)  # of an earlier update; the viewer that runs now is in none of them
    env = _installer_env(plan)
    uv, version = plan.installer["path"], plan.new_uv_version
    if version:
        say(f"Getting the installer uv {version}")
        target = os.path.join(plan.work, "uv-new")
        code, lines = _run([uv, "pip", "install", "--python", _console(plan.base_python), "--target", target,
                            "--no-deps", "--only-binary", ":all:", f"uv=={version}"],
                           log, env, plan.work, INSTALL_SECONDS)
        if code != 0:
            raise UpdateFailed(f"The installer uv {version} could not be fetched:\n{_tail(lines)}")
        uv = _new_uv(plan)
        code, lines = _run([uv, "--version"], log, env, plan.work, TRY_SECONDS) if uv else (1, [])
        words = " ".join(lines).split()
        if code != 0 or words[:1] != ["uv"] or words[1:2] != [version]:
            raise UpdateFailed(f"The new installer uv {version} does not run on this computer.")
    say("Building the new version beside the present one")
    code, lines = _run([uv, "venv", "--relocatable", "--python", _console(plan.base_python), plan.next],
                       log, env, plan.work, INSTALL_SECONDS)
    if code != 0:
        raise UpdateFailed(f"The new environment could not be made:\n{_tail(lines)}")
    say("Getting the packages, this can take a few minutes")
    python = _python_in(plan.next)
    code, lines = _run([uv, "pip", "install", "--python", python, "--only-binary", ":all:", "-r", _requirements(plan)],
                       log, env, plan.work, INSTALL_SECONDS)
    if code != 0:
        raise UpdateFailed(_why_not_installed(lines))
    say("Trying the new version")
    _try(plan, python, log)
    _write_json(os.path.join(plan.next, READY), _ready_note(plan))
    say("The new version is ready")


# ---- processes ----
def _runs_from(prefix: str) -> bool:
    """Whether this process runs from the environment ``prefix``."""
    return os.path.normcase(os.path.realpath(sys.prefix)) == os.path.normcase(os.path.realpath(prefix))


def _alive(pid: int) -> bool:
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 5  # type: ignore[attr-defined]  # access denied: it is there
        try:
            return kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # One that has ended but was not yet collected by its parent does not count.
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as stream:
            return stream.read().rpartition(")")[2].split()[0] not in ("Z", "X")
    except (OSError, IndexError):
        pass
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        done = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        return bool(done.stdout.strip()) and not done.stdout.strip().startswith("Z")
    return True


def _processes() -> List[Tuple[int, str]]:
    """(pid, command) of the running programs; on Windows the command is the path of the program."""
    if WINDOWS:
        return _windows_processes()
    found = []
    if os.path.isdir("/proc/self"):
        for name in os.listdir("/proc"):
            if name.isdigit():
                with contextlib.suppress(OSError):
                    with open(f"/proc/{name}/cmdline", "rb") as stream:
                        found.append((int(name), os.fsdecode(stream.read()).replace("\0", " ").strip()))
        return found
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        done = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
        for line in done.stdout.splitlines():
            pid, _, command = line.strip().partition(" ")
            if pid.isdigit():
                found.append((int(pid), command.strip()))
    return found


def _windows_processes() -> List[Tuple[int, str]]:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    pids = (wintypes.DWORD * 16384)()
    used = wintypes.DWORD()
    if not kernel.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used)):
        return []
    found = []
    for pid in pids[: used.value // ctypes.sizeof(wintypes.DWORD)]:
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            name, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
                found.append((int(pid), name.value))
        finally:
            kernel.CloseHandle(handle)
    return found


def _has_mapped(pid: int, folders: Tuple[str, ...]) -> bool:
    """Linux: whether the process has loaded a file from one of ``folders``; False when it cannot be read.

    A program started by a bare name has no folder in its command, and its Python is a link to the base one.
    """
    if not sys.platform.startswith("linux"):
        return False
    try:
        with open(f"/proc/{pid}/maps", "rb") as stream:
            lines = stream.read().split(b"\n")
    except OSError:
        return False
    fields = (line.split(None, 5) for line in lines)
    return any(len(parts) == 6 and os.fsdecode(parts[5]).startswith(folders) for parts in fields)


def _others(plan: Plan) -> List[str]:
    """The BrkRaw programs that run from the environment, in words."""
    folders = {os.path.normcase(p).rstrip(os.sep) + os.sep for p in (plan.prefix, os.path.realpath(plan.prefix))}
    inside = tuple(folders)
    found = []
    for pid, command in _processes():
        text = os.path.normcase(command)
        if pid in (os.getpid(), plan.viewer_pid) or not (text.startswith(inside) or _has_mapped(pid, inside)):
            continue
        for folder in folders:
            text = text.replace(folder, "")
        what = "a BrkRaw window" if "viewer" in text.lower() or "pythonw" in text.lower() else "a BrkRaw program"
        found.append(f"{what} (process {pid})")
    return found


def _until(good: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not good():
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)
    return True


def _wait_until_closed(plan: Plan, ui: Any) -> None:
    """The viewer has ended and nothing runs from the environment; ``_Canceled`` when the user gives up."""
    ui.say("Waiting for BrkRaw to close")
    while not _until(lambda: not _alive(plan.viewer_pid), CLOSE_SECONDS):
        if not ui.ask("BrkRaw is still open. Close it, then choose Try again.", "Try again", "Cancel"):
            raise _Canceled
    while not _until(lambda: not _others(plan), SETTLE_SECONDS):
        names = _others(plan)
        if names and not ui.ask("Still open: " + ", ".join(names[:5]) + ".\nClose it, then choose Try again.",
                                "Try again", "Cancel"):
            raise _Canceled


# ---- the viewer again ----
def _is_terminal(number: int) -> bool:
    """Also one that was already hung up, which ``os.isatty`` no longer calls a terminal."""
    try:
        info = os.fstat(number)
        return stat.S_ISCHR(info.st_mode) and info.st_rdev != os.stat(os.devnull).st_rdev
    except OSError:
        return False


@contextlib.contextmanager
def _off_the_terminal(plan: Plan) -> Iterator[Dict[str, Any]]:
    """Linux: Popen options that send what would go to a terminal to ``<app>/viewer.log``, as the menu entry does.

    The new viewer is in a session of its own. Closing the terminal therefore does not end it, but hangs up the
    terminal under it, and its next message would fail.
    """
    numbers = {"stdout": 1, "stderr": 2}
    names = [name for name, number in numbers.items() if _is_terminal(number)]
    if not sys.platform.startswith("linux") or not names:
        yield {}
        return
    path = os.path.join(plan.app, "viewer.log")
    try:
        stream = open(os.devnull if _is_link(path) else path, "ab")
    except OSError:
        stream = open(os.devnull, "ab")
    with stream:
        yield {name: stream for name in names}


def _start_viewer(plan: Plan, log: Emit, uv: str = "") -> subprocess.Popen:
    env = _child_env()
    if uv:
        env["BRKRAW_UV"] = uv
    options: Dict[str, Any] = {"start_new_session": True}
    if WINDOWS:
        options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
    log("start: " + " ".join(plan.argv))
    with _off_the_terminal(plan) as output:
        return subprocess.Popen(plan.argv, cwd=plan.cwd if os.path.isdir(plan.cwd) else plan.root, env=env,
                                stdin=subprocess.DEVNULL, **options, **output)


def _starts_well(plan: Plan, log: Emit, uv: str = "") -> str:
    """Start the new viewer and watch its first seconds; "" or what went wrong."""
    try:
        process = _start_viewer(plan, log, uv)
    except OSError as exc:
        return f"it could not be started: {exc}"
    try:
        code = process.wait(timeout=WATCH_SECONDS)
    except subprocess.TimeoutExpired:
        return ""
    log(f"  ended with {code}")
    return f"it ended with error {code}" if code else ""


# ---- B2, B3 ----
def _swap(plan: Plan) -> None:
    """The new environment and the new uv into place; ``_go_back`` is the way back from every step."""
    kept = plan.uv + ".old"
    for left in (plan.old, kept, kept + ".part"):  # no note: they are of no use any more
        _discard(left)
    changes = bool(plan.new_uv_version)
    added = changes and not os.path.lexists(plan.uv)
    _write_json(_note_of(plan.app), {"schema": SCHEMA, "uv_added": added})
    _rename(plan.prefix, plan.old)
    if changes:
        if _is_link(plan.uv):
            _rename(plan.uv, kept)  # the link itself, never what it points to
        elif not added:
            shutil.copy2(plan.uv, kept + ".part", follow_symlinks=False)
            os.replace(kept + ".part", kept)
        os.replace(_new_uv(plan), plan.uv)  # one step: there is a uv at every moment
    _rename(plan.next, plan.prefix)  # last: an environment that is there has its own uv


def _accept(plan: Plan, log: Emit) -> None:
    """The new viewer started well: the note goes, then what was kept."""
    try:
        _discard(_note_of(plan.app))
    except OSError as exc:  # the version before stays until a viewer of the new one asks for an update
        log(f"could not remove {_note_of(plan.app)}: {exc}")
        return
    for left in (plan.old, plan.uv + ".old", os.path.join(plan.work, "uv-new")):
        _quietly_discard(left, log)


def _switch_app(plan: Plan, ui: Any, log: Emit) -> str:
    """"" when the new version runs, else the reason; then the version before is back."""
    recover(plan, log)
    if not _is_ready(plan):
        return "The new version is not complete. Start the update again."
    ui.say("Putting the new version in place")
    try:
        _swap(plan)
    except OSError as exc:
        reason = f"The new version could not be put in place: {exc}"
    else:
        ui.say("Starting BrkRaw")
        problem = _starts_well(plan, log, plan.uv if plan.new_uv_version else "")
        if not problem:
            _accept(plan, log)
            return ""
        reason = f"The new version did not start: {problem}."
        log(reason)
        _until(lambda: not _others(plan), SETTLE_SECONDS)
    ui.say("Putting the version before back")
    try:
        recover(plan, log)
    except OSError as exc:
        log(f"could not put back: {exc}")
        reason += "\nNot everything could be put back, a file is still in use. Restart the computer and start BrkRaw."
    _quietly_discard(plan.next, log)
    return reason


# ---- the switch ----
def _refuse_own(plan: Plan) -> None:
    """``UpdateFailed`` with the command for the user when BrkRaw does not own the environment."""
    if plan.mode == "app":
        return
    if plan.installer["kind"] == "uv":
        command = [plan.installer["path"], "pip", "install", "--python", _console(plan.python),
                   "--only-binary", ":all:"]
    else:
        command = [_console(plan.python), "-m", "pip", "install", "--only-binary=:all:"]
    command += [f"{item['name']} @ {item['spec']}" if "://" in item["spec"] else item["spec"] for item in plan.packages]
    text = subprocess.list2cmdline(command) if WINDOWS else " ".join(map(shlex.quote, command))
    raise UpdateFailed(f"This environment is updated by hand, so close BrkRaw and run this command: {text}")


def run_switch(plan_path: str | os.PathLike, ui: Any) -> str:
    """What the detached process does: "updated", "canceled" or "restored" (the version before runs)."""
    plan = load_plan(plan_path)
    _refuse_own(plan)
    log = _logger(plan)

    def start_again() -> str:
        try:
            _start_viewer(plan, log)
            return "The version before is running again."
        except OSError as exc:
            log(f"could not start: {exc}")
            return "Start BrkRaw again by hand."

    reason = ""
    try:
        with _lock(plan.work, wait=10.0):
            log(f"=== switch: {', '.join(item['spec'] for item in plan.packages)}")
            try:
                _wait_until_closed(plan, ui)
                reason = _switch_app(plan, ui, log)
            except Exception as exc:  # put right while the lock is held
                if not isinstance(exc, _Canceled):
                    with contextlib.suppress(OSError):
                        recover(plan, log)
                raise
            finally:
                for name in ("tmp", "requirements.txt"):
                    _quietly_discard(os.path.join(plan.work, name), log)
    except _Canceled:
        log("canceled")
        if not _alive(plan.viewer_pid):
            start_again()
        return "canceled"
    except Exception as exc:  # noqa: BLE001 - whatever it was, the viewer comes back and the user is told
        log(f"{type(exc).__name__}: {exc}")
        reason = str(exc) if isinstance(exc, UpdateFailed) else f"The update stopped: {exc}"
    if not reason:
        log("updated")
        return "updated"
    log(f"not updated: {reason}")
    running = start_again() if not _alive(plan.viewer_pid) else ""
    ui.fail(f"BrkRaw was not updated.\n\n{reason}\n\n{running}\n\nDetails: {plan.log}")
    return "restored"


def start_switch(plan_path: str | os.PathLike) -> None:
    """Start the detached process that waits for the viewer to end and then switches; returns at once.

    ``UpdateFailed`` when it cannot start: then nothing was changed and the viewer should stay open.
    """
    plan = load_plan(plan_path)
    _refuse_own(plan)
    try:
        with _lock(plan.work):
            if not _is_ready(plan):
                raise UpdateFailed("The new version is not complete. Start the update again.")
            copy = _copy_of_this(plan)
            own_plan = os.path.join(plan.work, "run", "plan.json")
            _write_json(own_plan, {**plan.raw, "log": plan.log})
        python = _console(plan.base_python)
        # Asked while the viewer is still open: a Python that does not run would leave the user with nothing.
        code, lines = _run([python, "-I", copy, "hello"], _logger(plan), _child_env(), plan.work, TRY_SECONDS)
        if code != 0:
            raise UpdateFailed(f"The updater does not start: {_tail(lines, 1)}")
        options: Dict[str, Any] = {"start_new_session": True}
        if WINDOWS:
            options = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
        subprocess.Popen([_windowed(python), "-I", copy, "switch", own_plan], cwd=plan.work, env=_child_env(),
                         stdin=subprocess.DEVNULL, **options)
    except OSError as exc:
        raise UpdateFailed(f"The updater does not start: {exc}\nNothing was changed.") from exc


# ---- the small window ----
class NoWindow:
    """Where no window can be opened: the log has it all, and a question is answered with Cancel."""

    def say(self, text: str) -> None:
        pass

    def ask(self, text: str, yes: str, no: str) -> bool:
        return False

    def fail(self, text: str) -> None:
        pass

    def run(self, work: Callable[[], Any]) -> None:
        work()


# A second copy of bootstrap._new_root, meant: this file runs by itself and imports nothing of the viewer.
def _new_root() -> Any:
    """``tk.Tk()``, with TCL_LIBRARY set for that call only where macOS needs it."""
    import tkinter as tk

    # macOS, a virtual environment, standard input not a terminal: Tk does not find init.tcl.
    before = os.environ.get("TCL_LIBRARY")
    if sys.platform != "darwin" or before:
        return tk.Tk()
    library = os.path.join(sys.base_prefix, "lib", f"tcl{tk.TclVersion}")
    if not os.path.isfile(os.path.join(library, "init.tcl")):
        return tk.Tk()
    os.environ["TCL_LIBRARY"] = library
    try:
        return tk.Tk()
    finally:
        if before is None:
            os.environ.pop("TCL_LIBRARY", None)
        else:
            os.environ["TCL_LIBRARY"] = before


class Window:
    """Shows the step. The work runs in a thread; ``say``, ``ask`` and ``fail`` are called from there."""

    def __init__(self) -> None:
        from tkinter import ttk

        if WINDOWS:
            with contextlib.suppress(Exception):
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        self.root = root = _new_root()
        root.title("BrkRaw update")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self._close)
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        self.label = ttk.Label(frame, text="BrkRaw is being updated", justify="left",
                               width=60, wraplength=root.winfo_fpixels("4.5i"))
        self.label.pack(fill="x")
        self.bar = ttk.Progressbar(frame, mode="indeterminate")
        self.bar.pack(fill="x", pady=(12, 0))
        self.bar.start(15)
        self.buttons = ttk.Frame(frame)
        self.buttons.pack(anchor="e", pady=(12, 0))
        self._ttk = ttk
        self._todo: List[Callable[[], None]] = []  # appended by the thread, taken in the loop of Tk
        self._answer: Optional[bool] = None
        self._answered = threading.Event()
        self._asking = False
        self._done = False
        root.update_idletasks()
        x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
        y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
        root.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def say(self, text: str) -> None:
        self._todo.append(lambda: self.label.configure(text=text))

    def ask(self, text: str, yes: str, no: str) -> bool:
        return self._question(text, [(yes, True), (no, False)])

    def fail(self, text: str) -> None:
        self._question(text, [("Close", False)])

    def run(self, work: Callable[[], Any]) -> None:
        errors: List[BaseException] = []

        def go() -> None:
            try:
                work()
            except BaseException as exc:  # noqa: BLE001 - raised again below
                errors.append(exc)
            finally:
                self._done = True

        threading.Thread(target=go, daemon=True).start()
        self._poll()
        self.root.mainloop()
        if errors:
            raise errors[0]

    def _question(self, text: str, choices: List[Tuple[str, bool]]) -> bool:
        self._answered.clear()
        self._todo.append(lambda: self._show(text, choices))
        self._answered.wait()
        return bool(self._answer)

    def _show(self, text: str, choices: List[Tuple[str, bool]]) -> None:
        self.label.configure(text=text)
        self.bar.stop()
        self.bar.pack_forget()
        for name, value in choices:
            self._ttk.Button(self.buttons, text=name, command=lambda v=value: self._choose(v)).pack(
                side="left", padx=(8, 0))
        self._asking = True
        self.root.deiconify()
        self.root.lift()

    def _choose(self, value: bool) -> None:
        if not self._asking:
            return
        self._asking = False
        for button in self.buttons.winfo_children():
            button.destroy()
        self.buttons.configure(height=1)
        self.bar.pack(fill="x", pady=(12, 0), before=self.buttons)
        self.bar.start(15)
        self._answer = value
        self._answered.set()

    def _close(self) -> None:
        """The close button answers a question with Cancel; it never stops a step half-way."""
        self._choose(False)

    def _poll(self) -> None:
        while self._todo:
            self._todo.pop(0)()
        if self._done:
            self.root.destroy()
        else:
            self.root.after(50, self._poll)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["hello"]:
        return 0
    if len(args) == 2 and args[0] == "switch":
        window: Any
        try:
            window = Window()
        except Exception:  # noqa: BLE001 - no display or no Tk: the update goes on, the log says what happened
            window = NoWindow()
        window.run(lambda: run_switch(args[1], window))
        return 0
    if len(args) == 2 and args[0] == "repair":
        try:
            repair(args[1])
        except (UpdateFailed, OSError) as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    if args and args[0] in ("try-versions", "try-help", "try-window", "try-imports"):
        return _child(args)
    print("usage: updater.py switch PLAN | repair APP", file=sys.stderr)
    return 2


if __name__ == "__main__":
    code = main()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
    sys.exit(code)
