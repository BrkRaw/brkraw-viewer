"""One registry file: a list of studies as JSON lines (no Tk).

What may be done with a file is decided in one place, :func:`look`: it is THERE, AWAY, NEW or REFUSED, and only a
NEW one may be made. A line that cannot be read stays in the file when the list changes. Every change reads the file
again, applies itself and replaces the file in one step, while it holds the system's lock of a file beside it, so a
kill or a full disk leaves the old list and two viewers do not undo each other's changes.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple, Mapping, Union
import copy
import errno
import itertools
import json
import logging
import os
import queue
import re
import stat
import threading
import time
import unicodedata
import zipfile
import datetime as dt

from brkraw.apps.loader import info as study_info
from brkraw.core.config import resolve_root
from brkraw.core.fs import DatasetFS
from brkraw.dataclasses.study import Study

from .viewer_config import (
    REGISTRY_PATH_ENV, default_registry_path, find_registries_record, launch_registry_path, lost_registries_record,
    new_record, registries_record_path, registry_columns, registry_path)
from .work_store import _TAKEN, _lock_fd, _unlock_fd  # the lock that kept work uses

logger = logging.getLogger("brkraw.viewer")

LOCK_WAIT = 20.0  # seconds a change waits for another viewer
LOOK_LIMIT = 10.0  # seconds a registry file or the record has to answer
RECORD_WAIT = 3.0  # seconds a change of the record waits for another viewer
ATTEMPTS = 20  # how often a change is made anew, on a disk without locks
BACKUP_SUFFIX = ".backup"
PENDING = "pending"  # field of an entry whose study is not read yet


@dataclass(frozen=True)
class RegistryEntry:
    path: str
    basename: str
    study: Dict[str, Any]
    num_scans: int
    kind: str
    added_at: str
    last_seen: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "basename": self.basename,
            "study": _json_safe(self.study),
            "num_scans": self.num_scans,
            "kind": self.kind,
            "added_at": self.added_at,
            "last_seen": self.last_seen,
        }


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def normalize_path(path: Path) -> str:
    path = path.expanduser()
    try:
        return str(path.resolve())
    except FileNotFoundError:
        return str(path)


# ----- the content of a file -----

@dataclass
class RegistryContent:
    """What a registry file holds: its studies, and the lines that cannot be read, as they are."""

    entries: List[Dict[str, Any]] = field(default_factory=list)
    unreadable: List[bytes] = field(default_factory=list)


def parse_registry(data: bytes) -> RegistryContent:
    content = RegistryContent()
    if data.startswith(b"\xef\xbb\xbf"):  # a byte order mark, as some Windows editors write
        data = data[3:]
    for line in data.splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            payload = None
        if isinstance(payload, dict):
            content.entries.append(payload)
        else:
            content.unreadable.append(line)
    return content


def format_registry(content: RegistryContent) -> bytes:
    lines = [json.dumps(_json_safe(entry), ensure_ascii=True).encode("ascii") for entry in content.entries]
    lines += content.unreadable
    return b"".join(line + b"\n" for line in lines)


# ----- the rule: what may be done with a registry file -----

THERE = "there"  # it can be read
AWAY = "away"  # named before, and it cannot be read now, for whatever reason
NEW = "new"  # never named, no file there, its folder exists
REFUSED = "refused"  # never named and unusable: no folder, no right, no registry

# Escape the line boundaries recognized by str.splitlines() in the message only.
_LINE_BREAKS = str.maketrans({c: repr(c)[1:-1] for c in "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"})


@dataclass(frozen=True)
class Look:
    """The answer of :func:`look`."""

    state: str
    path: str
    reason: str = ""
    content: RegistryContent = field(default_factory=RegistryContent)
    data: bytes = field(default=b"", repr=False)  # THERE: the bytes that ``content`` was read from
    can_init: bool = False  # AWAY, but an empty list can be made there when the user asks for it
    taken: bool = False  # the place is not free: the record names it, or something is there

    @property
    def usable(self) -> bool:
        return self.state in (THERE, NEW)

    @property
    def line(self) -> str:
        if self.state == AWAY:
            message = f"The registry cannot be reached: {self.path} ({self.reason})"
        elif self.state == REFUSED:
            message = f"Not usable as a registry: {self.path} ({self.reason})"
        else:
            message = f"No such file: {self.path}" if self.state == NEW else self.path
        return message.translate(_LINE_BREAKS)


class RegistryUnusable(OSError):
    """The file is AWAY or REFUSED (or, where one has to exist, NEW); nothing was written."""

    def __init__(self, found: Look) -> None:
        super().__init__(found.line)
        self.look = found


class NoAnswer(TimeoutError):
    """The disk did not answer in time."""


_silent: Dict[str, threading.Thread] = {}  # path -> a thread that got no answer from it


def _in_time(path: str, work: Callable[[], Any], limit: Optional[float] = None) -> Any:
    """``work()``, which asks the disk for ``path``, in a thread; NoAnswer after ``limit`` (LOOK_LIMIT) seconds."""
    limit = LOOK_LIMIT if limit is None else limit
    answer: "queue.SimpleQueue[Tuple[Any, Optional[Exception]]]" = queue.SimpleQueue()

    def run() -> None:
        try:
            answer.put((work(), None))
        except Exception as exc:
            answer.put((None, exc))

    thread = threading.Thread(target=run, name="registry-look", daemon=True)
    before = _silent.get(path)
    if before is not None:  # still waiting for the same file: not one more thread at every look
        before.join(limit)
        if before.is_alive():
            raise NoAnswer("it does not answer")
        _silent.pop(path, None)
    thread.start()
    try:
        result, error = answer.get(timeout=limit)
    except queue.Empty:
        _silent[path] = thread
        raise NoAnswer("it does not answer") from None
    if error is not None:
        raise error
    return result


def look(path: Union[str, Path], root: Optional[Path] = None) -> Look:
    """The state of a registry file, and what it holds. Every way to a registry asks this and nothing else.

    No answer within LOOK_LIMIT seconds counts as "cannot be read". A caller on the main thread of the window would
    still wait for that long.
    """
    path = str(path)
    record = read_record(root)
    found = _inspect(path, record, root)
    if found.state == THERE:
        _note_seen(record, path, root)
    return found


def _inspect(path: str, record: Record, root: Optional[Path] = None) -> Look:
    """Check the file as in look(), without starting a record change to note the visit."""
    named = _named_in(record, path, root)
    lost = "" if named else record.lost
    try:
        return _in_time(path, lambda: _look_now(path, named, lost, root))
    except Exception as exc:
        return Look(AWAY if named else REFUSED, path, _reason(exc), taken=named)


def _reason(exc: BaseException) -> str:
    text = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
    return text or type(exc).__name__


def is_there(path: str) -> bool:
    """Whether a study is at its place; NoAnswer when its disk is silent."""
    return _in_time(path, lambda: os.path.exists(path))


def _look_now(path: str, named: bool, lost: str, root: Optional[Path]) -> Look:
    """``lost``: the record that cannot be read. A missing file may have been named in it, so it is not NEW."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError("not a file")
        data = _read_file(path)
    except (FileNotFoundError, NotADirectoryError):
        folder = _folder_of(path, named, root)
        free = bool(folder) and not os.path.lexists(path)
        can_make = free and os.access(folder, os.W_OK | os.X_OK)
        if can_make and not named and not lost:
            return Look(NEW, path)
        reason = "no such file" if free else "a link to nothing" if folder else "its folder is missing"
        if free and not can_make:
            reason += ", and no right to write in its folder"
        if lost:
            reason += f"; the viewer's record cannot be read: {lost}"
        return Look(AWAY if named or lost else REFUSED, path, reason, can_init=can_make,
                    taken=named or os.path.lexists(path))
    except OSError as exc:
        return Look(AWAY if named else REFUSED, path, _reason(exc), taken=named or os.path.lexists(path))
    content = parse_registry(data)
    lines = len(content.entries) + len(content.unreadable)
    if lines and not any(isinstance(e.get("path"), str) for e in content.entries):
        return Look(AWAY if named else REFUSED, path, "not a registry file", taken=True)
    return Look(THERE, path, content=content, data=data, taken=True)


def _read_file(path: str) -> bytes:
    with open(path, "rb") as stream:
        return stream.read()


def _folder_of(path: str, named: bool, root: Optional[Path]) -> str:
    """The folder of the file; empty when it is missing.

    For a list never named, a missing one in the config folder counts as there, because the viewer makes it itself:
    then it is the folder above, in which it is made.
    """
    folder = os.path.dirname(os.path.abspath(path))
    if os.path.isdir(folder):
        return folder
    if named or os.path.isabs(stored_path(path, root)):
        return ""
    while not os.path.isdir(folder):
        if os.path.lexists(folder):  # a link to a place that is away
            return ""
        folder = os.path.dirname(folder)
    return folder


def usable(path: Union[str, Path], root: Optional[Path] = None) -> Look:
    """:func:`look`, but RegistryUnusable for a file that is AWAY or REFUSED."""
    found = look(path, root)
    if not found.usable:
        raise RegistryUnusable(found)
    return found


def make_file(path: Union[str, Path]) -> None:
    """An empty list where no file is; one that is there at this moment stays as it is."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    except FileExistsError:
        pass


# ----- the file -----

class _Changed(Exception):
    """Another viewer wrote the file since it was read."""


def _bytes_now(path: Union[str, Path]) -> Optional[bytes]:
    """What the file holds now; None when there is none."""
    try:
        return _in_time(str(path), lambda: _read_file(str(path)))
    except FileNotFoundError:
        return None


def _still(path: Union[str, Path], old: Optional[bytes]) -> Callable[[], None]:
    """For a disk without locks: _Changed when the file does not hold ``old`` any more."""
    def check() -> None:
        if _bytes_now(path) != old:
            raise _Changed

    return check


def _write_exclusive(path: Path, data: bytes) -> None:
    """Write only to a file created here. Leave an existing name alone even on failure."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def write_atomic(path: Union[str, Path], data: bytes, check: Optional[Callable[[], None]] = None) -> None:
    """Put ``data`` in a new file beside ``path`` and move it there: ``path`` holds the old or the new content.

    A link is followed, and an existing file keeps its mode and group: others may use the list too. ``check`` is
    called just before the move; when it raises, the file stays as it is.
    """
    target = Path(os.path.realpath(path))
    part = target.with_name(f".{target.name}.{os.getpid()}-{time.time_ns()}.tmp")
    _write_exclusive(part, data)
    try:
        try:
            old = os.stat(target)
        except OSError:
            pass
        else:
            if hasattr(os, "chown") and os.stat(part).st_gid != old.st_gid:
                try:
                    os.chown(part, -1, old.st_gid)
                except OSError as exc:
                    logger.debug("Registry %s: group not kept: %s", target, exc)
            try:
                os.chmod(part, stat.S_IMODE(old.st_mode))
            except OSError as exc:
                logger.debug("Registry %s: mode not kept: %s", target, exc)
        if check is not None:
            check()
        _replace(part, target)
    except BaseException:
        try:
            os.unlink(part)
        except OSError:
            pass
        raise


def _replace(part: Path, target: Path) -> None:
    for attempt in range(10):
        try:
            os.replace(part, target)
            return
        except PermissionError:  # Windows: another program reads the file at this moment
            if os.name != "nt" or attempt == 9:
                raise
            time.sleep(0.05)


_NO_LOCKS = {getattr(errno, name) for name in ("ENOLCK", "ENOTSUP", "EOPNOTSUPP", "EINVAL", "ENOSYS")
             if hasattr(errno, name)}

# place of a lock file -> the lock among the threads of this process, which the system's lock does not tell apart
_threads: Dict[Tuple[int, int, str], threading.Lock] = {}
_threads_guard = threading.Lock()
_unlocked: Set[Tuple[int, int, str]] = set()  # places without locks, for one line in the log each


def _share(fd: int, folder: os.stat_result) -> None:
    """Whoever may write in the folder may change the list, and so must be able to lock it."""
    if not hasattr(os, "fchown"):
        return
    made = os.fstat(fd)
    mode = stat.S_IMODE(made.st_mode) | (folder.st_mode & 0o666)
    if made.st_uid != os.geteuid():
        return
    try:
        if made.st_gid != folder.st_gid:
            os.fchown(fd, -1, folder.st_gid)
        if mode != stat.S_IMODE(made.st_mode):
            os.fchmod(fd, mode)
    except OSError as exc:
        logger.debug("The lock file is for this user only: %s", exc)


def _open_lock_file(file: Path, place: Tuple[int, int, str], folder: os.stat_result) -> int:
    """The open lock file; NoAnswer, and it does not stay open, when the disk opens it too late.

    The caller holds the lock among the threads for ``place``. The next opening there waits for one that is late:
    closing the file frees the system's lock for the whole program.
    """
    guard = threading.Lock()
    opened: List[int] = []
    given_up = False

    def work() -> None:
        fd = os.open(file, os.O_RDWR | os.O_CREAT, 0o666)
        try:
            _share(fd, folder)
        except BaseException:
            os.close(fd)
            raise
        with guard:
            if not given_up:
                opened.append(fd)
                return
        os.close(fd)

    try:
        _in_time(f"{place}\0lock", work)
    except BaseException:
        with guard:
            given_up = True
        for fd in opened:  # it came at this very moment
            os.close(fd)
        raise
    return opened[0]


@contextmanager
def file_lock(path: Union[str, Path], *, wait: Optional[float] = None) -> Iterator[bool]:
    """Hold the system's lock of ``.<name>.lock`` beside ``path`` while the list is read, changed and replaced.

    The lock file is never deleted; the system frees the lock when the program that holds it ends, however it
    ends. TimeoutError after ``wait`` seconds, NoAnswer when the disk is silent before the lock is held. False on a
    disk without locks: the change is made without one, and the caller looks again just before it replaces the file.
    """
    def find() -> Tuple[Path, os.stat_result]:
        real = Path(os.path.realpath(path))
        return real, os.stat(real.parent)

    target, folder = _in_time(str(path), find)
    name = f".{target.name}.lock"
    # by the folder's number and without upper case: one file may have several spellings
    place = (folder.st_dev, folder.st_ino, unicodedata.normalize("NFC", name).casefold())
    with _threads_guard:
        threads = _threads.setdefault(place, threading.Lock())
    end = time.monotonic() + (LOCK_WAIT if wait is None else wait)

    def waiting() -> None:
        if time.monotonic() > end:
            raise TimeoutError(f"{target.name} was not saved: in use by another viewer")

    # the threads first: closing the file in one thread would free the system's lock of another
    while not threads.acquire(timeout=0.05):
        waiting()
    try:
        fd = _open_lock_file(target.with_name(name), place, folder)
        locked = False
        try:
            while not locked:
                try:
                    _lock_fd(fd)
                    locked = True
                except OSError as exc:
                    if exc.errno in _TAKEN:
                        waiting()
                        time.sleep(0.05)
                        continue
                    if exc.errno not in _NO_LOCKS:
                        raise
                    if place not in _unlocked:
                        _unlocked.add(place)
                        logger.warning(
                            "%s: this disk has no locks (%s); do not change the list in two viewers at once",
                            target, exc.strerror)
                    break
            yield locked
        finally:
            try:
                if locked:
                    _unlock_fd(fd)
            except OSError as exc:
                logger.debug("Lock of %s: %s", target, exc)  # closing frees it
            finally:
                os.close(fd)
    finally:
        threads.release()


# ----- the record of the registries -----

def _place(path: Union[str, Path]) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def same_file(a: Union[str, Path], b: Union[str, Path]) -> bool:
    """The same place by its text; the file system is not asked."""
    return _place(a) == _place(b)


def stored_path(path: Union[str, Path], root: Optional[Path] = None) -> str:
    """How the record writes a file: one in the config folder by its place there, so that folder can move."""
    full = os.path.abspath(os.path.expanduser(str(path)))
    folder = os.path.join(os.path.abspath(resolve_root(root)), "")
    inside = os.path.normcase(full).startswith(os.path.normcase(folder))
    return full[len(folder):].replace(os.sep, "/") if inside else full


def full_path(stored: str, root: Optional[Path] = None) -> str:
    return stored if os.path.isabs(stored) else os.path.join(os.path.abspath(resolve_root(root)), *stored.split("/"))


@dataclass(frozen=True)
class Record:
    """What :func:`read_record` found."""

    doc: Dict[str, Any]  # when it cannot be read: as this program read it last; an empty one when there is none
    lost: str = ""  # a file at the place of the record that cannot be read: what it named is not known
    silent: bool = False  # no answer in time
    first: str = ""  # the file of viewer.registry.path; empty when the settings cannot be read
    trouble: str = ""  # why they cannot


_known: Dict[str, Dict[str, Any]] = {}  # config folder -> the record as it was read last


def read_record(root: Optional[Path] = None) -> Record:
    """The record and the place of the first registry; every look at them is made here, within the limit."""
    folder = resolve_root(root)
    known = copy.deepcopy(_known.get(str(folder))) or new_record()
    first = trouble = ""
    try:
        first = str(_in_time(f"{folder}\0settings", lambda: default_registry_path(root)))
    except NoAnswer as exc:
        lost = f"{folder} does not answer"
        return Record(known, lost, silent=True, trouble=str(exc))
    except Exception as exc:
        trouble = _reason(exc)

    def read() -> Tuple[Optional[Dict[str, Any]], str]:
        return find_registries_record(root)[1], lost_registries_record(root)

    try:
        doc, lost = _in_time(f"{folder}\0record", read)
    except Exception as exc:
        logger.debug("The record of the registries cannot be read: %s", exc)
        return Record(known, f"{folder / 'viewer'} ({_reason(exc)})", isinstance(exc, NoAnswer), first, trouble)
    if doc is None and lost:
        return Record(known, lost, first=first, trouble=trouble)
    doc = doc or new_record()
    _known[str(folder)] = copy.deepcopy(doc)
    return Record(doc, lost, first=first, trouble=trouble)


def read_settings(read: Callable[[], Any], root: Optional[Path] = None) -> Any:
    """``read()``, which asks the viewer's settings, within the limit."""
    folder = resolve_root(root)
    try:
        return _in_time(f"{folder}\0settings", read)
    except NoAnswer:
        raise NoAnswer(f"the viewer's settings cannot be read: {folder} does not answer") from None


def read_columns(root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """The columns of the settings, read within the limit."""
    return read_settings(lambda: registry_columns(root), root)


def change_record(
    change: Callable[[Dict[str, Any]], Any], root: Optional[Path] = None, *,
    rollback: Optional[Callable[[Any], None]] = None,
) -> Any:
    """Read the record, let ``change`` alter it, and replace it; what ``change`` returned.

    If saving fails, call ``rollback`` with that result before releasing the lock or retrying.
    NoAnswer when the disk takes too long; what it still does then is not put in the place of the record.
    """
    given_up = threading.Event()
    try:
        return _in_time(f"{resolve_root(root)}\0record", lambda: _change_record(change, root, given_up, rollback),
                        LOOK_LIMIT + RECORD_WAIT)
    except NoAnswer:
        given_up.set()
        raise NoAnswer("the viewer's record does not answer") from None


def _record_path(root: Optional[Path] = None) -> Path:
    """Prepare the folder for the record lock even before the first record is written."""
    path = registries_record_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def _locked_record() -> Iterator[Record]:
    """Hold the record steady for a reader without writing it back."""
    key = f"{resolve_root(None)}\0record"
    path = _in_time(key, _record_path)
    for _attempt in range(ATTEMPTS):
        with file_lock(path, wait=RECORD_WAIT):
            place = _in_time(key, registries_record_path)
            if place == path:
                yield read_record()
                return
        path = place  # As in _change_record, the first free place may have changed.
    raise TimeoutError(f"{path.name} is in use by another viewer")


def _change_record(
    change: Callable[[Dict[str, Any]], Any], root: Optional[Path], given_up: threading.Event,
    rollback: Optional[Callable[[Any], None]],
) -> Any:
    path = _record_path(root)
    for _attempt in range(ATTEMPTS):
        with file_lock(path, wait=RECORD_WAIT) as locked:
            still = None if locked else _still(path, _bytes_now(path))

            def check() -> None:
                if still is not None:
                    still()
                if given_up.is_set():
                    raise NoAnswer("given up")

            place, found = find_registries_record(root)
            if place == path:
                doc = found or new_record()
                result = change(doc)
                try:
                    write_atomic(path, json.dumps(doc, indent=2).encode("utf-8"), check)
                except BaseException as exc:
                    if rollback is not None:
                        rollback(result)
                    if isinstance(exc, _Changed):
                        continue
                    raise
                return result
        path = place  # a file took the place meanwhile
    raise TimeoutError(f"{path.name} was not saved: in use by another viewer")


def _seen(doc: Dict[str, Any], path: Union[str, Path], root: Optional[Path] = None) -> Dict[str, Any]:
    """What the record notes of a file that is no item of it: ``at``, first read or written; ``backup``, its copy."""
    for stored, note in doc["seen"].items():
        if isinstance(note, dict) and same_file(full_path(stored, root), path):
            return note
    note = doc["seen"][stored_path(path, root)] = {}
    return note


_seen_here: Set[str] = set()  # lists this program has read: it knows them also when the record cannot be written


def remember_seen(path: Union[str, Path]) -> None:
    """Until this program ends the file counts as named."""
    _seen_here.add(_place(path))


def seen_here(path: Union[str, Path]) -> bool:
    """:func:`remember_seen` was told of the file; no disk is asked."""
    return _place(path) in _seen_here


def _named_in(record: Record, path: Union[str, Path], root: Optional[Path]) -> bool:
    """In the record: as a registry of the list, or as the first or launched one that was read or written."""
    return seen_here(path) or any(
        same_file(full_path(item["path"], root), path) for item in record.doc["registries"]) or bool(
        _seen(record.doc, path, root).get("at"))


def _note_seen(record: Record, path: Union[str, Path], root: Optional[Path]) -> None:
    """The file at ``path`` was read or written; noted once, for ``viewer.registry.path`` and the launched one."""
    given = os.environ.get(REGISTRY_PATH_ENV, "").strip()
    if not (record.first and same_file(path, record.first)) and not (
            given and same_file(path, launch_registry_path(given))):
        return
    remember_seen(path)
    if record.silent or _seen(record.doc, path, root).get("at"):
        return
    try:
        change_record(lambda doc: _seen(doc, path, root).setdefault("at", _now_iso()), root)
    except OSError as exc:  # the list can be used all the same
        logger.info("Not noted that %s was read: %s", path, exc)


def _backup_places(path: Path) -> Iterator[Path]:
    yield path.with_name(path.name + BACKUP_SUFFIX)
    for number in itertools.count(2):
        yield path.with_name(f"{path.name}{BACKUP_SUFFIX}-{number}")


def _new_backup(path: Path, data: bytes, mode: int) -> Path:
    """``data`` under the first free name; a file that is there is never opened for writing."""
    for place in _backup_places(path):
        if os.path.lexists(place):
            continue
        try:
            fd = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), mode)
        except FileExistsError:  # made at this moment
            continue
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            os.unlink(place)
            raise
        return place
    raise AssertionError("there is always a free name")


# lists this program has a backup of, and its name: it holds also when the record cannot be written
_backed_up: Dict[str, str] = {}


def remember_backup(path: Union[str, Path], name: str = "") -> None:
    """Until this program ends no other backup of the file is made."""
    _backed_up.setdefault(_place(path), name)


def has_backup(path: Union[str, Path]) -> bool:
    """:func:`remember_backup` was told of the file; no disk is asked."""
    return _place(path) in _backed_up


def _keep_backup(path: Path, data: bytes, root: Optional[Path]) -> None:
    """Before the first change of the first registry, which holds ``data``: a copy beside it, under a free name.

    The record notes the name, so it is made once; when the record cannot be written, once in this program. The
    list is not changed when the disk does not answer or the settings, which say what the first one is, cannot
    be read.
    """
    if has_backup(path) or not data.strip():
        return
    record = read_record(root)
    if not record.first:
        raise OSError(f"{path.name} was not saved: the viewer's settings cannot be read ({record.trouble})")
    if not same_file(path, record.first) or _seen(record.doc, path, root).get("backup"):
        return

    def make() -> str:
        if not has_backup(path):  # an earlier one may have been made too late for its change
            real = Path(os.path.realpath(path))
            remember_backup(path, _new_backup(real, data, stat.S_IMODE(os.stat(real).st_mode)).name)
        return _backed_up[_place(path)]

    try:
        name = _in_time(f"{path}{BACKUP_SUFFIX}", make)
    except NoAnswer:
        raise NoAnswer(f"{path.name} was not saved: its backup does not answer") from None
    try:
        change_record(lambda doc: _seen(doc, path, root).setdefault("backup", name), root)
    except OSError as exc:
        logger.info("The backup of %s is not noted: %s", path, exc)


# ----- reading and changing a list -----

def change_registry(
    change: Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]],
    path: Union[str, Path],
    *,
    root: Optional[Path] = None,
    whole: bool = False,
) -> None:
    """Replace the studies of the file by ``change(studies)``; nothing is written when they stay the same.

    A NEW file is made, also when nothing is added. ``whole``: lines that cannot be read go too. ``change`` is
    called again on the new content when another viewer wrote the file meanwhile, on a disk without locks.
    """
    path = Path(path)
    before = usable(path, root)
    held = False
    try:
        if before.state == NEW and not _in_time(str(path), path.parent.is_dir):
            path.parent.mkdir(parents=True, exist_ok=True)  # only in the config folder it may be missing
        with file_lock(path) as locked:
            held = True
            for _attempt in range(ATTEMPTS):
                found = usable(path, root)  # again: another viewer may have changed it
                if found.state == NEW:
                    if before.state == THERE:  # it was read a moment ago: no new one in its place
                        raise RegistryUnusable(Look(AWAY, str(path), "it went away at this moment"))
                    make_file(path)
                    found = usable(path, root)
                before = found
                entries = change([dict(entry) for entry in found.content.entries])
                unreadable = [] if whole else found.content.unreadable
                if entries == found.content.entries and unreadable == found.content.unreadable:
                    return
                _keep_backup(path, found.data, root)
                check = () if locked else (_still(path, found.data),)
                try:
                    write_atomic(path, format_registry(RegistryContent(entries, unreadable)), *check)
                    return
                except _Changed:
                    continue
    except NoAnswer as exc:
        if held:
            raise
        raise RegistryUnusable(Look(AWAY if before.state == THERE else REFUSED, str(path), str(exc))) from None
    raise TimeoutError(f"{path.name} was not saved: in use by another viewer")


def load_registry(root: Optional[Path] = None, registry_file: Optional[str | Path] = None) -> List[Dict[str, Any]]:
    return usable(registry_path(root=root, registry_file=registry_file), root).content.entries


def write_registry(
    entries: Iterable[Dict[str, Any]],
    root: Optional[Path] = None,
    registry_file: Optional[str | Path] = None,
) -> None:
    """Make ``entries`` the whole content of the file."""
    new = list(entries)
    change_registry(lambda _old: new, registry_path(root=root, registry_file=registry_file), root=root, whole=True)


# ----- the studies -----

def _ask_study(path: str, work: Callable[[], Any]) -> Any:
    """``work()`` on the path of a study while the list is held: a silent disk must not hold the list too."""
    try:
        return _in_time(path, work)
    except NoAnswer:
        raise NoAnswer(f"{path} does not answer") from None


def _discover_study_paths(path: Path) -> List[Path]:
    fs = DatasetFS.from_path(path)
    studies = Study.discover(fs)
    if not studies:
        return []
    if len(studies) == 1:
        study = studies[0]
        return [fs.root / study.relroot if study.relroot else fs.root]
    if fs._mode == "dir":
        return [fs.root / study.relroot if study.relroot else fs.root for study in studies]
    raise ValueError("Multiple studies found in archive; extract or point to a single study.")


def _discover_dataset_paths(path: Path) -> List[Path]:
    logger.info("Scanning for datasets under %s", path)
    if _is_archive(path):
        logger.debug("Found an archive dataset")
        return [path]
    if path.is_dir():
        direct = _discover_study_paths(path)
        if direct:
            logger.info("Found study dataset: %s", path)
            return direct
        discovered: List[Path] = []
        stack = [path]
        while stack:
            current = stack.pop()
            try:
                children = sorted(current.iterdir())
            except Exception:
                continue
            for child in children:
                if child.name.startswith("."):
                    continue
                if _is_archive(child):
                    logger.debug("Found an archive dataset")
                    discovered.append(child)
                    continue
                if child.is_dir():
                    try:
                        studies = _discover_study_paths(child)
                    except ValueError as exc:
                        logger.warning("Skipping %s: %s", child, exc)
                        continue
                    if studies:
                        for study in studies:
                            logger.info("Found study dataset: %s", study)
                        discovered.extend(studies)
                        # Don't descend further once a study is detected here.
                        continue
                    stack.append(child)
        logger.info("Discovery complete: %d dataset(s) under %s", len(discovered), path)
        return discovered
    return []


def _is_archive(path: Path) -> bool:
    return path.is_file() and zipfile.is_zipfile(path)


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    return str(value)


def read_fields(path: Path) -> Dict[str, Any]:
    """``study`` (the study fields of the subject file, and the subject as ``Subject``) and ``num_scans``.

    Only the folder tree or the directory of the archive and the subject file are read. ``BrukerLoader.avail``
    opens the parameter files of every scan, which reads most of a large archive.
    """
    study = Study.from_path(path)
    opened = study.fs._zip
    try:
        info: Dict[str, Any] = {}
        # without a subject file the parameters of a scan are asked, but not in an archive
        if study.has_subject or opened is None:
            try:
                subject = study_info.study(SimpleNamespace(_study=study))  # type: ignore[arg-type]
            except Exception as exc:
                logger.debug("No study fields in %s: %s", path, exc)
                subject = {}
            if isinstance(subject.get("Study"), dict):
                info = dict(subject["Study"])
            who = subject.get("Subject")
            name = (who.get("ID") or who.get("Name")) if isinstance(who, dict) else None
            if name:
                info.setdefault("Subject", name)
        return {"study": _json_safe(info), "num_scans": len(study.scans)}
    finally:
        if opened is not None:
            opened.close()


def _new_entry(path: Path, fields: Mapping[str, Any]) -> RegistryEntry:
    now = _now_iso()
    return RegistryEntry(
        path=normalize_path(path), basename=path.name, study=dict(fields["study"]), num_scans=fields["num_scans"],
        kind="archive" if path.is_file() else "study", added_at=now, last_seen=now)


def build_entry(path: Path) -> RegistryEntry:
    return _new_entry(path, read_fields(path))


def _merge_entries(
    existing: Dict[str, Dict[str, Any]],
    new_entries: Iterable[RegistryEntry],
) -> Tuple[Dict[str, Dict[str, Any]], int]:
    added = 0
    for entry in new_entries:
        current = existing.get(entry.path)
        if current is None:
            existing[entry.path] = entry.as_dict()
            added += 1
        else:
            updated = dict(current)
            updated.update(entry.as_dict())
            updated["added_at"] = current.get("added_at", entry.added_at)
            existing[entry.path] = updated
    return existing, added


def _by_path(entries: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The entries by path; one without a path, or with the path of another, keeps its place under its own key."""
    out: Dict[str, Dict[str, Any]] = {}
    for index, entry in enumerate(entries):
        key = str(entry.get("path") or "")
        out[key if key and key not in out else f"\0{index}"] = entry
    return out


def register_paths(
    paths: Iterable[Path],
    root: Optional[Path] = None,
    registry_file: Optional[str | Path] = None,
) -> Tuple[int, int]:
    target = registry_path(root=root, registry_file=registry_file)
    usable(target, root)  # before the studies are read
    new_entries: List[RegistryEntry] = []
    skipped = added = 0
    for path in paths:
        try:
            new_entries.append(build_entry(path))
        except Exception as exc:
            logger.warning("Failed to register %s: %s", path, exc)
            skipped += 1

    def change(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        nonlocal added
        merged, added = _merge_entries(_by_path(entries), new_entries)
        for entry in new_entries:
            merged[entry.path].pop(PENDING, None)
        return list(merged.values())

    # the studies are read first: the list is held only while it changes
    change_registry(change, target, root=root)
    return added, skipped


def unregister_paths(
    paths: Iterable[str | Path],
    root: Optional[Path] = None,
    registry_file: Optional[str | Path] = None,
) -> int:
    wanted = [str(path) for path in paths]
    removed = 0

    def change(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        nonlocal removed
        listed = {str(entry.get("path") or "") for entry in entries}
        # as listed, when it is: the study may be gone, of another system, or on a disk that does not answer
        gone = {given if given in listed else _ask_study(given, partial(normalize_path, Path(given)))
                for given in wanted}
        left = [entry for entry in entries if not entry.get("path") or str(entry["path"]) not in gone]
        removed = len(entries) - len(left)
        return left

    change_registry(change, registry_path(root=root, registry_file=registry_file), root=root)
    return removed


def registry_status(root: Optional[Path] = None, registry_file: Optional[str | Path] = None) -> Dict[str, Any]:
    entries = load_registry(root=root, registry_file=registry_file)
    return {
        "count": len(entries),
        "entries": entries,
    }


def resolve_entry_value(entry: Mapping[str, Any], key: str) -> Optional[Any]:
    if key in entry:
        return entry.get(key)
    if key.startswith("Study."):
        study = entry.get("study", {})
        if isinstance(study, dict):
            return study.get(key.split(".", 1)[1])
    return None


def scan_registry(
    paths: Iterable[Path],
    root: Optional[Path] = None,
    registry_file: Optional[str | Path] = None,
) -> Tuple[int, int]:
    usable(registry_path(root=root, registry_file=registry_file), root)  # before a long search
    discovered: List[Path] = []
    skipped = 0
    for path in paths:
        try:
            discovered.extend(_discover_dataset_paths(path))
        except Exception as exc:
            logger.warning("Failed to scan %s: %s", path, exc)
            skipped += 1
    added, _ = register_paths(discovered, root=root, registry_file=registry_file)
    return added, skipped


# ----- a folder of studies, of which some are chosen -----

def _looks_like_study(path: Path) -> bool:
    """A numbered folder with the files of a scan in it."""
    with os.scandir(path) as children:
        scans = [child.path for child in children if child.name.isdigit() and child.is_dir()]
    return any(os.path.exists(os.path.join(scan, name)) for scan in scans for name in ("acqp", "method", "pdata"))


def _holds_scans(archive: Path) -> bool:
    """Not any other zip file. The archive is closed again: a folder may hold more of them than may be open."""
    with zipfile.ZipFile(archive) as opened:
        return any(re.search(r"(^|/)\d+/(acqp|method)$", name) for name in opened.namelist())


def find_studies(folder: Path) -> Iterator[Optional[Path]]:
    """The studies in ``folder``, each as it is found, and None after every folder looked at (to cancel between)."""
    seen: Set[Tuple[int, int]] = set()  # a link to a folder above must not go round for ever
    stack = [folder]
    while stack:
        current = stack.pop()
        yield None
        try:
            if _is_archive(current):
                if _holds_scans(current):
                    yield current
                continue
            info = os.stat(current)
            if info.st_ino and (info.st_dev, info.st_ino) in seen:
                continue
            seen.add((info.st_dev, info.st_ino))
            if _looks_like_study(current):
                studies = _discover_study_paths(current)
                if studies:
                    yield from studies
                    continue
            children = sorted(current.iterdir(), reverse=True)
            stack += [c for c in children if not c.name.startswith(".") and (c.is_dir() or _is_archive(c))]
        except Exception as exc:
            logger.warning("Skipping %s: %s", current, exc)


def found_study(path: Path) -> Dict[str, Any]:
    """A study as it is listed at once: ``path``, ``basename`` and ``size`` (None: a folder, summed up later)."""
    return {"path": normalize_path(path), "basename": path.name,
            "size": path.stat().st_size if path.is_file() else None}


def study_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for folder, _folders, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def add_found(studies: Sequence[Mapping[str, Any]], registry_file: Union[str, Path]) -> int:
    """Add chosen studies (``path``, and ``study`` and ``num_scans`` when they are read); no study is opened.

    One that is not read yet is marked PENDING until :func:`fill_pending` has read it. One that is listed already
    stays as it is.
    """
    added = 0

    def change(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        nonlocal added
        added = 0
        listed = {str(entry.get("path") or "") for entry in entries}
        for study in studies:
            if study["path"] in listed:
                continue
            listed.add(study["path"])
            read = "num_scans" in study
            fields = study if read else {"study": {}, "num_scans": 0}
            entry = _ask_study(study["path"], partial(_new_entry, Path(study["path"]), fields)).as_dict()
            entries.append(entry if read else {**entry, PENDING: True})
            added += 1
        return entries

    change_registry(change, registry_file)
    return added


def fill_pending(registry_file: Union[str, Path], every: float = 5.0) -> int:
    """Read the studies marked PENDING and write their fields, nothing else; how many got them.

    One that cannot be read stays marked, for another time. What is read is written every ``every`` seconds.
    """
    waiting = [str(e["path"]) for e in usable(registry_file).content.entries if e.get(PENDING) and e.get("path")]
    fields: Dict[str, Dict[str, Any]] = {}
    filled = now = 0

    def change(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        nonlocal now
        now = 0
        for entry in entries:
            got = fields.get(str(entry.get("path") or ""))
            if got is not None and entry.pop(PENDING, None):
                entry.update(got)
                now += 1
        return entries

    last = time.monotonic()
    for path in waiting:
        try:
            fields[path] = read_fields(Path(path))
        except Exception as exc:
            logger.warning("The study %s cannot be read: %s", path, exc)
        if fields and time.monotonic() - last > every:
            change_registry(change, registry_file)
            filled += now
            fields.clear()
            last = time.monotonic()
    if fields:
        change_registry(change, registry_file)
        filled += now
    return filled


# ----- searching -----

def subject_of(entry: Mapping[str, Any]) -> str:
    value = resolve_entry_value(entry, "Study.Subject")
    return "" if value is None else str(value)


def _folded(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def search_text(entry: Mapping[str, Any]) -> str:
    """Name, every study field (with the subject) and path of an entry, as :func:`matches` compares them."""
    study = entry.get("study")
    fields = study.values() if isinstance(study, dict) else ()
    return _folded("\n".join(str(v) for v in (entry.get("basename"), *fields, entry.get("path")) if v is not None))


def search_words(query: str) -> List[str]:
    return _folded(query).split()


def matches(text: str, words: Sequence[str]) -> bool:
    """Every word (as :func:`search_words` gives them) is somewhere in the text of an entry."""
    return all(word in text for word in words)
