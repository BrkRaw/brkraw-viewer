"""Check and repair study paths in a registry without reading the studies."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Deque, Dict, Iterable, Iterator, List, Optional, Set, Tuple, Union

from . import registry as files
from .registries import Registries, Registry

HERE = "here"
GONE = "gone"
NO_ANSWER = "no answer"


def _pure(path: str) -> PurePath:
    windows = PureWindowsPath(path)
    return windows if windows.drive else PurePosixPath(path)


def _mount_points() -> Set[str]:
    if sys.platform == "linux":
        mounts = set()
        try:
            with open("/proc/self/mounts", encoding=sys.getfilesystemencoding(), errors="surrogateescape") as table:
                for line in table:
                    fields = line.split(" ", 2)
                    if len(fields) == 3:
                        # Decode once so a literal backslash followed by octal digits stays literal.
                        mounts.add(re.sub(r"\\(040|011|012|134)", lambda m: chr(int(m[1], 8)), fields[1]))
        except OSError:
            return set()
        return mounts
    if sys.platform != "darwin":
        return set()
    try:
        output = subprocess.check_output(["/sbin/mount"], text=True, timeout=2, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return set()

    mounts = set()
    for line in output.splitlines():
        # A mount point can itself contain " on " or parentheses.
        _, _, target = line.partition(" on ")
        place, _, options = target.rpartition(" (")
        if place.startswith("/") and options.endswith(")"):
            mounts.add(place)
    return mounts


def _disk(path: str, mounts: Set[str]) -> str:
    """Group by drive, share or innermost mount without asking the disk (even realpath can hang)."""
    place = _pure(path)
    if place.drive:
        return place.drive.casefold()
    while place.name and str(place) not in mounts:
        if not mounts and str(place.parent) in ("/Volumes", "/mnt", "/media"):
            return str(place)
        place = place.parent
    return str(place)


def _probe(path: str) -> str:
    place = _pure(path)
    if not path or (os.name != "nt" and place.drive):
        return NO_ANSWER
    try:
        try:
            os.stat(path)
        except FileNotFoundError:
            # A whole folder of studies may have moved together.
            for parent in place.parents:
                try:
                    mode = os.stat(parent).st_mode
                except FileNotFoundError:
                    continue
                return GONE if stat.S_ISDIR(mode) else NO_ANSWER
            return NO_ANSWER
        return HERE
    except (OSError, ValueError):
        return NO_ANSWER


# A timed-out stat may still be waiting when another check starts.
_busy: Set[str] = set()
_guard = threading.Condition()


def look(paths: Iterable[str], stop: Union[threading.Event, Callable[[], bool]]) -> Iterator[Tuple[str, str]]:
    """Yield (path, state) as disks answer. Stop on a set event or a true stop predicate.

    Each answer renews only that disk's time limit. A silent disk keeps its worker until the system call returns.
    """
    stopped = stop.is_set if isinstance(stop, threading.Event) else stop
    mounts = _mount_points()
    pending: Dict[str, Deque[str]] = {}
    for path in paths:
        if stopped():
            return
        path = str(path)
        pending.setdefault(_disk(path, mounts), deque()).append(path)

    answers: Deque[Tuple[str, str]] = deque()
    waiting = set(pending)
    deadlines = dict.fromkeys(pending, time.monotonic() + files.LOOK_LIMIT)

    def check(disk: str) -> None:
        try:
            while True:
                with _guard:
                    if disk not in pending:
                        return
                    path = pending[disk][0]
                state = _probe(path)  # never hold the condition while asking a disk
                with _guard:
                    if disk not in pending:  # stopped or timed out
                        return
                    answers.append((pending[disk].popleft(), state))
                    _guard.notify_all()
                    if not pending[disk]:
                        del pending[disk]
                        return
                    deadlines[disk] = time.monotonic() + files.LOOK_LIMIT
        finally:
            with _guard:
                _busy.remove(disk)
                _guard.notify_all()

    try:
        while not stopped():
            with _guard:
                now = time.monotonic()
                for disk in list(pending):
                    if now >= deadlines[disk]:
                        answers.extend((path, NO_ANSWER) for path in pending.pop(disk))
                    elif disk in waiting and disk not in _busy:
                        threading.Thread(target=check, args=(disk,), name="study-paths", daemon=True).start()
                        _busy.add(disk)
                        waiting.remove(disk)
                if not answers:
                    if not pending:
                        return
                    _guard.wait(0.05)
                    continue
                answer = answers.popleft()
            yield answer
    finally:
        with _guard:
            pending.clear()


def _moved(path: str, old: PurePath, new: PurePath) -> Optional[str]:
    try:
        tail = _pure(path).relative_to(old)
    except ValueError:
        return None
    if ".." in tail.parts:
        return None
    return str(new.joinpath(*tail.parts))


def proposal(gone_paths: Iterable[str], one_old: str, one_new: str) -> Tuple[str, str, List[str]]:
    """Return the two starts and the other original paths found under the new start, in list order."""
    shown = old = _pure(one_old)
    new = _pure(one_new)
    windows = bool(old.drive and new.drive)
    while old.name and (old.name == new.name or (windows and old.name.lower() == new.name.lower())):
        old, new = old.parent, new.parent

    candidates = []
    for path in gone_paths:
        path = str(path)
        if _pure(path) != shown:
            target = _moved(path, old, new)
            if target is not None:
                candidates.append((path, target))
    found = {p for p, state in look((target for _, target in candidates), threading.Event()) if state == HERE}
    return str(old), str(new), [path for path, target in candidates if target in found]


def repoint(registries: Registries, registry: Union[Registry, str], old_start: str, new_start: str,
            paths: Iterable[str]) -> Tuple[int, int]:
    """Change selected paths only. Return the numbers changed and left because the destination was listed."""
    listed = registries.find(registry.path if isinstance(registry, Registry) else registry)
    found = files.look(listed.path)
    if found.state != files.THERE:
        raise files.RegistryUnusable(found)
    old, new = _pure(old_start), _pure(new_start)
    selected = set(map(str, paths))
    changed = collisions = 0

    def change(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        nonlocal changed, collisions
        changed = collisions = 0  # a change may be retried on a disk without locks
        taken = {_pure(e["path"]) for e in entries if isinstance(e.get("path"), str)}
        for entry in entries:
            path = entry.get("path")
            if not isinstance(path, str) or path not in selected:
                continue
            target = _moved(path, old, new)
            if target is None or target == path:
                continue
            destination = _pure(target)
            if destination in taken:
                collisions += 1
                continue
            entry["path"] = target
            taken.add(destination)
            changed += 1
        return entries

    files.change_registry(change, listed.path)
    return changed, collisions
