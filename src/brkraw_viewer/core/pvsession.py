"""The datasets open in ParaVision, asked with ``pvcmd`` (no Tk).

The terminal ParaVision opens has ``pvcmd`` on PATH and the variables it needs; an app started by
its icon has neither. So the installation is looked for (``XWINNMRHOME``, else ``/opt/PV*``) and
the variables are given to the ``pvcmd`` child process only. ``os.environ`` is never changed.
``brkraw.cli.pvcmd`` supplies the parser of the listing.
"""
from __future__ import annotations

import getpass
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple

from brkraw.cli.pvcmd import parse_ps_entries

logger = logging.getLogger(__name__)

NO_PARAVISION = "no_paravision"
UNREACHABLE = "unreachable"
NO_DATASET = "no_dataset"
DATASETS = "datasets"

OPT_DIR = Path("/opt")
TIMEOUT = 10.0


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


def _run(command: List[str], env: Dict[str, str], timeout: float) -> Optional[str]:
    """Output of ``command``, or None when it fails or does not end within ``timeout`` seconds.

    The output goes to a file, not a pipe: ``pvcmd`` is a wrapper, and a program it started
    would keep a pipe open after the wrapper was killed.
    """
    try:
        with tempfile.TemporaryFile() as out:
            process = subprocess.Popen(
                command, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                logger.debug("pvcmd did not answer within %s s", timeout)
                _kill(process)
                return None
            if code != 0:
                logger.debug("pvcmd ended with code %s", code)
                return None
            out.seek(0)
            return out.read().decode("utf-8", errors="replace")
    except OSError as exc:
        logger.debug("pvcmd could not be run: %s", exc)
        return None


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
    timeout: float = TIMEOUT,
) -> PvSession:
    """Ask ParaVision for its open datasets. Blocks (each ``pvcmd`` call up to ``timeout``)."""
    environ = dict(os.environ if environ is None else environ)
    user = _account(environ)
    candidates = [
        (command, child_environment(home, environ, user))
        for home, command in find_installations(environ, OPT_DIR if opt_dir is None else Path(opt_dir))
    ]
    if not candidates:
        found = shutil.which("pvcmd", path=environ.get("PATH", os.defpath))
        if found is None:
            return PvSession(NO_PARAVISION, user=user)
        candidates = [(found, environ)]
    for command, env in candidates:
        if _run([command, "-e", "ParxServer"], env, timeout) is None:
            continue
        text = _run([command, "-a", "ParxServer", "-r", "ListPs", "-csv"], env, timeout)
        if text is None:
            break
        datasets = tuple(
            PvDataset(entry["path"], int(entry["scan_id"]), int(entry["reco_id"]))
            for entry in parse_ps_entries(text)
        )
        return PvSession(DATASETS if datasets else NO_DATASET, datasets, user)
    return PvSession(UNREACHABLE, user=user)
