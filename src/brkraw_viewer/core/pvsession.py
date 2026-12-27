"""The datasets open in ParaVision, asked with ``pvcmd`` (no Tk).

The terminal ParaVision opens has ``pvcmd`` on PATH and the variables it needs; an app started by
its icon has neither. On Linux the environment of a running ParaVision process of this account is
taken first, whole (``/proc/<pid>/environ``): made-up variables are not enough on every console.
Then the installation is looked for (``XWINNMRHOME``, else ``/opt/PV*``) and made-up variables are
used. Either way they go to the ``pvcmd`` child process only; ``os.environ`` is never changed, and
no value of an environment is logged or shown. ``brkraw.cli.pvcmd`` supplies the parser of the
listing.
"""
from __future__ import annotations

import getpass
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Dict, List, Mapping, Optional, Tuple

from brkraw.cli.pvcmd import parse_ps_entries

logger = logging.getLogger(__name__)

NO_PARAVISION = "no_paravision"
UNREACHABLE = "unreachable"
NO_DATASET = "no_dataset"
DATASETS = "datasets"

OPT_DIR = Path("/opt")
PROC_DIR = Path("/proc")
TIMEOUT = 10.0  # of one pvcmd call
LIMIT = 30.0  # of the whole query
MAX_RUNNING = 6  # different environments of running processes that are asked
LINE_LENGTH = 200

RUNNING = "running ParaVision"
INSTALLED = "installed"

# programs ParaVision opens for the user: their environment is asked after that of the others
_SHELLS = frozenset((
    "sh", "bash", "dash", "csh", "tcsh", "zsh", "ksh", "fish",
    "xterm", "uxterm", "rxvt", "urxvt", "konsole", "gnome-terminal", "gnome-terminal-server", "xfce4-terminal",
    "mate-terminal", "lxterminal", "terminator", "tilix", "kgx",
))
# a process without all of these is not taken for ParaVision (pvcmd does not start without libraries)
_REQUIRED = ("XWINNMRHOME", "OMNIORB_CONFIG", "CORBA_CLIENT", "LD_LIBRARY_PATH")


@dataclass(frozen=True)
class PvDataset:
    path: str
    scan_id: int
    reco_id: int


@dataclass(frozen=True)
class PvSession:
    status: str  # NO_PARAVISION, UNREACHABLE, NO_DATASET or DATASETS
    datasets: Tuple[PvDataset, ...] = ()
    user: str = ""  # the account asked for: only its own ParaVision can be found
    details: str = ""  # one line per try
    running: Optional[bool] = None  # a ParaVision process of this account was seen; None: not looked
    others: Tuple[str, ...] = ()  # accounts of ParaVision processes of other accounts, when unreachable


@dataclass(frozen=True)
class _Candidate:
    folder: str
    command: str
    env: Mapping[str, str]
    source: str  # RUNNING or INSTALLED


@dataclass(frozen=True)
class _Call:
    outcome: str
    output: Optional[str] = None  # stdout, only when the call ended with code 0
    line: str = ""  # the last line written by a call that failed


def _account(environ: Mapping[str, str]) -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError, ImportError):
        return environ.get("USER") or environ.get("USERNAME") or ""


def _natural_key(path: Path) -> list:
    return [(1, int(part)) if part.isdigit() else (0, part) for part in re.split(r"(\d+)", path.name) if part]


def _pvcmd_in(home: Path) -> Optional[str]:
    return shutil.which("pvcmd", path=str(home / "prog" / "bin"))


def find_installations(environ: Mapping[str, str], opt_dir: Path) -> List[Tuple[Path, str]]:
    """``(PV folder, its pvcmd)``: the one of ``XWINNMRHOME``, else those under ``opt_dir``, newest first."""
    home = environ.get("XWINNMRHOME")
    if home:
        command = _pvcmd_in(Path(home))
        if command:
            return [(Path(home), command)]
    found = []
    for folder in sorted(opt_dir.glob("PV*"), key=_natural_key, reverse=True):
        command = _pvcmd_in(folder)
        if command:
            found.append((folder, command))
    return found


def child_environment(home: Path, environ: Mapping[str, str], user: str) -> Dict[str, str]:
    """A copy of ``environ`` with the variables ``pvcmd`` needs, all from the PV folder ``home``."""
    env = dict(environ)
    libraries = [str(home / "prog" / "pvshlib"), str(home / "prog" / "shlib")]
    if env.get("LD_LIBRARY_PATH"):  # an empty entry would mean the current folder
        libraries.append(env["LD_LIBRARY_PATH"])
    user_home = env.get("HOME") or os.path.expanduser("~")
    env.update(
        XWINNMRHOME=str(home),
        CORBA_CLIENT="y",
        OMNIORB_CONFIG=str(home / "prog" / "server" / "omniorb.conf"),
        USE_VARPATH="1",
        JAVA_LOGDIR=str(home / "prog" / "curdir" / user),
        USERHOME_DOT_TOPSPIN=os.path.join(user_home, ".topspin1"),
        LD_LIBRARY_PATH=os.pathsep.join(libraries),
    )
    return env


def _owner_uid(folder: Path) -> int:
    return folder.stat().st_uid


def _processes(proc_dir: Path) -> List[Path]:
    try:
        folders = [folder for folder in proc_dir.iterdir() if folder.name.isdigit()]
    except OSError:
        return []
    return sorted(folders, key=lambda folder: int(folder.name))


def _read_environment(folder: Path) -> Optional[Dict[str, str]]:
    """The environment of the process in ``folder``; None when it cannot be read or decoded."""
    try:
        text = (folder / "environ").read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    env = {}
    for item in text.split("\0"):
        name, equals, value = item.partition("=")
        if name and equals:
            env[name] = value
    return env


def _command(folder: Path) -> str:
    """The program of the process in ``folder`` (the first word of its command line), "" when unknown."""
    try:
        return os.fsdecode((folder / "cmdline").read_bytes().split(b"\0", 1)[0])
    except OSError:
        return ""


def _rank(command: str, home: str) -> int:
    """0: a program of ParaVision, 1: any other, 2: a terminal or shell."""
    name = os.path.basename(command).lstrip("-").lower()  # "-bash" is a login shell
    if name in _SHELLS:
        return 2
    programs = os.path.join(os.path.realpath(home), "prog", "bin", "")
    if name == "parxserver" or (os.path.isabs(command) and os.path.realpath(command).startswith(programs)):
        return 0
    return 1


def _running_candidates(proc_dir: Path) -> List[_Candidate]:
    """The different environments of running ParaVision processes of this account, in the order to ask them.

    The variable ``pvcmd`` needs is not known, so only equal whole environments count as one.
    """
    found: List[Tuple[int, _Candidate]] = []  # (rank, candidate), lowest pid first
    uid = os.getuid()
    for folder in _processes(proc_dir):
        if int(folder.name) == os.getpid():  # the viewer is no ParaVision, wherever it was started
            continue
        try:
            if _owner_uid(folder) != uid:
                continue
        except OSError:
            continue
        env = _read_environment(folder)
        if env is None or not all(env.get(name) for name in _REQUIRED):
            continue
        command = _pvcmd_in(Path(env["XWINNMRHOME"]))
        if command is None:
            continue
        home = env["XWINNMRHOME"]
        found.append((_rank(_command(folder), home), _Candidate(home, command, env, RUNNING)))
    different: Dict[Tuple[Tuple[str, str], ...], _Candidate] = {}
    for _, candidate in sorted(found, key=lambda item: item[0]):  # stable: the pid order stays
        different.setdefault(tuple(sorted(candidate.env.items())), candidate)
    return list(different.values())


def _account_name(uid: int) -> str:
    try:
        import pwd

        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError, OSError):
        return str(uid)


def _other_accounts(proc_dir: Path, homes: List[Path]) -> Tuple[str, ...]:
    """Accounts, not this one, that run a program from one of the PV folders ``homes``."""
    prefixes = tuple({os.path.join(path, "") for home in homes for path in (str(home), os.path.realpath(home))})
    if not prefixes:
        return ()
    uid = os.getuid()
    names = set()
    for folder in _processes(proc_dir):
        try:
            owner = _owner_uid(folder)
            if owner == uid:
                continue
        except OSError:
            continue
        if _command(folder).startswith(prefixes):
            names.add(_account_name(owner))
    return tuple(sorted(names))


def _last_line(stream: BinaryIO) -> str:
    size = stream.seek(0, os.SEEK_END)
    stream.seek(max(0, size - 4096))
    lines = stream.read().decode("utf-8", errors="replace").splitlines()
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


def _without_values(line: str, env: Mapping[str, str], folder: str) -> str:
    """``line`` with the values of ``env`` replaced by their names (short values and the PV folder stay)."""
    for name, value in sorted(env.items(), key=lambda item: len(item[1]), reverse=True):
        if len(value) >= 8 and value != folder:
            line = line.replace(value, "$" + name)
    return line[:LINE_LENGTH]


def _run(candidate: _Candidate, arguments: List[str], timeout: float) -> _Call:
    """Run ``pvcmd`` of ``candidate``; it is stopped when it does not end within ``timeout`` seconds.

    The output goes to files, not pipes: ``pvcmd`` is a wrapper, and a program it started
    would keep a pipe open after the wrapper was killed.
    """
    try:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            process = subprocess.Popen(
                [candidate.command, *arguments], env=dict(candidate.env), stdin=subprocess.DEVNULL,
                stdout=out, stderr=err, start_new_session=True,
            )
            try:
                code: Optional[int] = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill(process)
                code = None
            outcome = f"no answer within {round(timeout, 1):g} s" if code is None else f"exit code {code}"
            if code == 0:
                out.seek(0)
                return _Call(outcome, output=out.read().decode("utf-8", errors="replace"))
            logger.debug("pvcmd: %s", outcome)
            line = _last_line(err) or _last_line(out)
            return _Call(outcome, line=_without_values(line, candidate.env, candidate.folder))
    except (OSError, ValueError) as exc:  # the text of the error may hold a value of the environment
        logger.debug("pvcmd could not be run: %s", type(exc).__name__)
        return _Call("could not be run")


def _kill(process: subprocess.Popen) -> None:
    """Stop ``pvcmd`` and what it started (its own process group)."""
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except OSError:
        pass
    process.wait()


def query(
    environ: Optional[Mapping[str, str]] = None,
    *,
    opt_dir: Optional[Path] = None,
    proc_dir: Optional[Path] = None,
    timeout: float = TIMEOUT,
    limit: float = LIMIT,
) -> PvSession:
    """Ask ParaVision for its open datasets.

    Blocks: each ``pvcmd`` call up to ``timeout`` seconds, the whole query up to ``limit``.
    """
    deadline = time.monotonic() + limit
    environ = dict(os.environ if environ is None else environ)
    user = _account(environ)
    if proc_dir is None and sys.platform.startswith("linux"):
        proc_dir = PROC_DIR
    running = [] if proc_dir is None else _running_candidates(Path(proc_dir))
    seen = None if proc_dir is None else bool(running)
    installations = find_installations(environ, OPT_DIR if opt_dir is None else Path(opt_dir))
    installed = [
        _Candidate(str(home), command, child_environment(home, environ, user), INSTALLED)
        for home, command in installations
    ]
    if not installed:
        found = shutil.which("pvcmd", path=environ.get("PATH", os.defpath))
        if found is not None:
            installed = [_Candidate(os.path.dirname(found), found, environ, INSTALLED)]
    candidates = running[:MAX_RUNNING] + installed
    if not candidates:
        return PvSession(NO_PARAVISION, user=user, running=seen)

    tries: List[str] = []

    def ask(candidate: _Candidate, step: str, arguments: List[str]) -> Optional[str]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        call = _run(candidate, arguments, min(timeout, remaining))
        text = f"{candidate.folder} ({candidate.source}), {step}: {call.outcome}"
        tries.append(f"{text}: {call.line}" if call.line else text)
        return call.output

    empty = False  # a ParaVision answered and has no dataset open
    for candidate in candidates:
        if empty and candidate.source != RUNNING:
            break
        if time.monotonic() >= deadline:
            tries.append(f"The time limit of {limit:.3g} s for the whole query was reached.")
            break
        if ask(candidate, "probe", ["-e", "ParxServer"]) is None:
            continue
        listing = ask(candidate, "list", ["-a", "ParxServer", "-r", "ListPs", "-csv"])
        if listing is None:
            continue
        datasets = tuple(
            PvDataset(entry["path"], int(entry["scan_id"]), int(entry["reco_id"]))
            for entry in parse_ps_entries(listing)
        )
        if datasets:
            return PvSession(DATASETS, datasets, user, "\n".join(tries), seen)
        empty = True
    if empty:
        return PvSession(NO_DATASET, user=user, details="\n".join(tries), running=seen)
    others: Tuple[str, ...] = ()
    if proc_dir is not None:
        homes = [home for home, _ in installations] + [Path(candidate.folder) for candidate in running]
        others = _other_accounts(Path(proc_dir), homes)
    return PvSession(UNREACHABLE, user=user, details="\n".join(tries), running=seen, others=others)
