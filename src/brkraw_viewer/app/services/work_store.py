"""Store of the kept work of a study: write, read and lock (no Tk, no window).

The folder of one study is ``<BrkRaw config folder>/viewer/work/<key>/`` (``BRKRAW_CONFIG_HOME`` or
``~/.brkraw``), for the user only. It holds:

- ``work.json``: the caller's document (a dict of plain values) plus ``version``, ``time`` and ``arrays``
  (per array its file, dtype, shape and sha256);
- ``array-<sha256>.npz``: one compressed array per file (member ``data``, no pickle), never overwritten;
- ``work-<time>.json``: a state that was set aside (the same document); its arrays stay;
- ``lock``: held by one process at a time.

Every file is written under a temporary name, flushed to disk and moved into place, ``work.json`` last, so
a crash leaves the last whole state. ``WorkStore`` does the work in the calling thread; ``Saver`` does the
writing in a thread of its own.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, Mapping, Optional, Tuple, Union

import numpy as np
from brkraw.core.config import resolve_root

logger = logging.getLogger("brkraw.viewer")

VERSION = 1
DOCUMENT = "work.json"
LOCK = "lock"

# the results of WorkStore.lock()
LOCKED = "locked"
IN_USE = "in use"
UNSUPPORTED = "locking not supported"
FAILED = "lock failed"

_RESERVED = ("version", "time", "arrays")  # the fields of work.json that are the store's own
_KEY = re.compile(r"[0-9a-f]{32}")
_ARRAY_FILE = re.compile(r"array-[0-9a-f]{64}(-[0-9]+)?\.npz")
_TMP_PREFIX = ".tmp-work-"
_UNREADABLE = DOCUMENT + ".unreadable-"
_MEMBER = "data.npy"
_SHELVED = re.compile(r"work-([0-9]{8}T[0-9]{6})(?:-([0-9]+))?\.json")
_STAMP = "%Y%m%dT%H%M%S"
_CHUNK = 1 << 20  # hashing and compressing release the GIL once per chunk

# folder -> process id, for the locks of this process (a system lock does not stop its own process)
_held: Dict[str, int] = {}
_held_guard = threading.Lock()


class WorkRefused(Exception):
    """The work is not saved over: it is in use elsewhere, or a newer version of the program wrote it."""


# ----- place and key -----

def work_root() -> Path:
    """The folder of all kept work. Nothing is created."""
    return resolve_root(None) / "viewer" / "work"


def study_key(study_uid: Optional[str], path: Union[str, "os.PathLike[str]", None]) -> str:
    """32 hex digits that name the work of a study: from the UID alone, else from the resolved path."""
    uid = str(study_uid).strip() if study_uid is not None else ""
    if uid:
        data = b"brkraw-viewer/work/uid\0" + uid.encode("utf-8", "surrogatepass")
    else:
        if path is None or not str(path).strip():
            raise ValueError(f"path: got {path!r}, expected the path of a study that has no UID")
        data = b"brkraw-viewer/work/path\0" + os.fsencode(os.path.normcase(str(Path(path).resolve())))
    return hashlib.sha256(data).hexdigest()[:32]


def work_dir(key: str) -> Path:
    """The folder of the study with this key. Nothing is created."""
    if not _KEY.fullmatch(key):
        raise ValueError(f"key: got {key!r}, expected 32 hex digits (see study_key)")
    return work_root() / key


# ----- files -----

def _restrict(path: Path, mode: int) -> None:
    """Take the rights of others away, where the system has such rights; the user's own stay as they are."""
    try:
        now = os.stat(path).st_mode & 0o777
        if now & ~mode:
            os.chmod(path, now & mode)
    except OSError as exc:
        logger.debug("Kept work: rights of %s not changed: %s", path, exc)


def _make_private(folder: Path) -> None:
    """Create the folder of a study, and ``work`` above it, for the user only."""
    folder.parent.parent.mkdir(parents=True, exist_ok=True)
    for part in (folder.parent, folder):
        try:
            os.mkdir(part, 0o700)
        except FileExistsError:
            _restrict(part, 0o700)
        else:
            os.chmod(part, 0o700)  # whatever the umask is


def _sync_folder(folder: Path) -> None:
    """Make the moves in ``folder`` durable (not possible on every system)."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_file(target: Path, write: Callable[[BinaryIO], None]) -> None:
    fd, name = tempfile.mkstemp(prefix=_TMP_PREFIX, dir=target.parent)  # mode 0600
    try:
        with os.fdopen(fd, "wb") as stream:
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, target)
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass  # already moved, or left for the next save of the holder of the lock
        raise


# ----- arrays -----

def _as_array(name: str, value: Any) -> np.ndarray:
    array = np.asarray(value)  # no copy of an array
    if array.dtype.kind not in "biuf":
        raise TypeError(f"arrays[{name!r}]: got dtype {array.dtype}, expected bool, integer or float")
    return array


def _bytes_of(array: np.ndarray, fortran: bool) -> memoryview:
    """The bytes of a contiguous array in the order of its memory, without a copy."""
    ordered = array.T if fortran else array
    return memoryview(ordered.reshape(-1).view(np.uint8))


def _digest(dtype: np.dtype, shape: Tuple[int, ...], fortran: bool, data: memoryview) -> str:
    sha = hashlib.sha256(f"{dtype.str}|{','.join(map(str, shape))}|{'F' if fortran else 'C'}|".encode("ascii"))
    for start in range(0, len(data), _CHUNK):
        sha.update(data[start:start + _CHUNK])
    return sha.hexdigest()


def _write_npz(stream: BinaryIO, dtype: np.dtype, shape: Tuple[int, ...], fortran: bool, data: memoryview) -> None:
    header = {"descr": np.lib.format.dtype_to_descr(dtype), "fortran_order": fortran, "shape": shape}
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        with archive.open(_MEMBER, "w", force_zip64=True) as member:
            np.lib.format.write_array_header_1_0(member, header)
            for start in range(0, len(data), _CHUNK):
                member.write(data[start:start + _CHUNK])


class _Misfit(ValueError):
    """An array file holds something else than work.json says."""


def _read_array(path: Path, entry: Mapping[str, Any]) -> np.ndarray:
    """The array of ``entry`` from ``path``; raises when it cannot be read or does not fit."""
    dtype = np.dtype(entry["dtype"])
    shape = tuple(entry["shape"])
    with zipfile.ZipFile(path) as archive, archive.open(_MEMBER) as member:
        version = np.lib.format.read_magic(member)
        if version != (1, 0):
            raise _Misfit(f"npy format {version}")
        got_shape, fortran, got_dtype = np.lib.format.read_array_header_1_0(member)
        if got_shape != shape or got_dtype != dtype or dtype.kind not in "biuf":
            raise _Misfit(f"got {got_dtype} {got_shape}, expected {dtype} {shape}")
        out = np.empty(shape, dtype, order="F" if fortran else "C")
        data = _bytes_of(out, fortran)
        done = 0
        while done < len(data):
            chunk = member.read(min(_CHUNK, len(data) - done))
            if not chunk:
                raise _Misfit("the data ends early")
            data[done:done + len(chunk)] = chunk
            done += len(chunk)
        if member.read(1):
            raise _Misfit("more data than the shape holds")
    if _digest(dtype, shape, fortran, data) != entry["sha256"]:
        raise _Misfit("other content")
    return out


def _check_entry(entry: Any) -> Optional[str]:
    """Why an entry of ``arrays`` cannot be used; None when it can."""
    ok = (
        isinstance(entry, dict)
        and isinstance(entry.get("file"), str)
        and _ARRAY_FILE.fullmatch(entry["file"]) is not None
        and isinstance(entry.get("dtype"), str)
        and isinstance(entry.get("sha256"), str)
        and isinstance(entry.get("shape"), list)
        and all(type(n) is int and n >= 0 for n in entry["shape"])
    )
    return None if ok else "its entry in work.json is damaged"


def _files_of(document: Optional[Dict[str, Any]]) -> set:
    if document is None:
        return set()
    return {e["file"] for e in document["arrays"].values() if _check_entry(e) is None}


def _parse(data: bytes) -> Dict[str, Any]:
    """work.json as a dict; ValueError when it is damaged. A higher version is returned unchecked."""
    raw = json.loads(data.decode("utf-8"))
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] < 1:
        raise ValueError("not a document of kept work")
    if raw["version"] > VERSION:
        return raw
    if type(raw.get("time")) not in (int, float) or not isinstance(raw.get("arrays"), dict):
        raise ValueError("the time or the list of arrays is missing")
    return raw


# ----- lock -----

def _lock_fd(fd: int) -> None:
    """Lock the open file without waiting; the system frees it when the process ends."""
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    # elsewhere closing the file frees the lock


_TAKEN = {errno.EACCES, errno.EAGAIN, getattr(errno, "EDEADLOCK", errno.EDEADLK)}


# ----- states set aside -----

@dataclass(frozen=True)
class Shelved:
    """A state that was set aside; ``reason`` says why it cannot be chosen ("" when it can)."""

    name: str
    time: float
    rois: int
    layers: int
    size: int  # bytes of its file and its arrays
    reason: str = ""


def _size_of(path: Path) -> int:
    try:
        return os.stat(path).st_size
    except OSError:
        return 0


def _stamp_time(stamp: str) -> float:
    try:
        return time.mktime(time.strptime(stamp, _STAMP))
    except (ValueError, OverflowError):
        return 0.0


# ----- store -----

class Loaded:
    """The kept work of a study.

    ``newer`` says that a later version of the program wrote it: it is not read (no document, no arrays)
    and not saved over. ``error`` says that ``work.json`` is there but the system does not give it.
    ``problems`` names each array that is missing or could not be read, with the reason; ``array`` adds to it.
    """

    def __init__(self, store: "WorkStore", raw: Optional[Dict[str, Any]], error: Optional[str] = None) -> None:
        self._store = store
        self.error = error
        self.version: Optional[int] = None if raw is None else raw["version"]
        self.newer = self.version is not None and self.version > VERSION
        self.document: Dict[str, Any] = {}
        self.time: Optional[float] = None
        self._entries: Dict[str, Any] = {}
        self.problems: Dict[str, str] = {}
        if raw is None or self.newer:
            return
        self.document = {k: v for k, v in raw.items() if k not in _RESERVED}
        self.time = raw["time"]
        self._entries = dict(raw["arrays"])
        for name, entry in self._entries.items():
            reason = _check_entry(entry)
            if reason is None and not os.path.exists(store.folder / entry["file"]):
                reason = "its file is missing"
            if reason is not None:
                self.problems[name] = reason

    @property
    def names(self) -> Tuple[str, ...]:
        """The names of the arrays of this work, the unusable ones included."""
        return tuple(self._entries)

    def array(self, name: str) -> Optional[np.ndarray]:
        """Read one array; None when it cannot be given (the reason is in ``problems``).

        KeyError for a name that is not in ``names``.
        """
        entry = self._entries[name]
        reason = _check_entry(entry)
        if reason is None:
            try:
                return _read_array(self._store.folder / entry["file"], entry)
            except FileNotFoundError:
                reason = "its file is missing"
            except _Misfit as exc:
                reason = f"its file does not fit its hash, dtype or shape ({exc})"
            except Exception as exc:
                reason = f"its file cannot be read ({type(exc).__name__}: {exc})"
            self._store._distrust(entry["file"])
        self.problems[name] = reason
        logger.warning("Kept work %s: array %r: %s", self._store.folder, name, reason)
        return None


class WorkStore:
    """The work of one study (``key`` from ``study_key``). Creating the object creates no file.

    ``save`` takes the lock when the object does not hold it yet. An object that was told "in use" does not
    save until a later ``lock`` call succeeds.
    """

    def __init__(self, key: str) -> None:
        self.folder = work_dir(key)
        self._mutex = threading.RLock()
        self._lock_state: Optional[str] = None
        self._lock_error: Optional[OSError] = None
        self._fd: Optional[int] = None
        self._place = ""
        self._good: set = set()  # array files this object wrote or checked
        self._unreadable: set = set()  # array files that could not be read: not removed
        self._shelf: Dict[str, tuple] = {}  # set-aside file -> (its facts, the array files it names or None)

    # --- lock ---

    def lock(self) -> str:
        """Take the lock of this study (creates the folder).

        Returns ``LOCKED``, ``IN_USE`` (another process or another object holds it), ``UNSUPPORTED``
        (the disk cannot lock; saving works without it) or ``FAILED`` (the folder cannot be used).
        """
        with self._mutex:
            if self._fd is not None:
                return LOCKED
            self._lock_error = None
            try:
                self._lock_state = self._acquire()
            except OSError as exc:
                self._lock_error = exc
                if self._lock_state != FAILED:  # not on every try of the same failure
                    logger.warning("Kept work %s: not locked: %s", self.folder, exc)
                self._lock_state = FAILED
            return self._lock_state

    def _acquire(self) -> str:
        _make_private(self.folder)
        place = os.path.normcase(os.path.realpath(self.folder))
        with _held_guard:
            if _held.get(place) == os.getpid():
                return IN_USE
            fd = os.open(self.folder / LOCK, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                _lock_fd(fd)
            except OSError as exc:
                os.close(fd)
                if exc.errno in _TAKEN:
                    return IN_USE
                if self._lock_state != UNSUPPORTED:  # said once
                    logger.warning("Kept work %s: the disk cannot lock: %s", self.folder, exc)
                return UNSUPPORTED
            _held[place] = os.getpid()
            self._fd, self._place = fd, place
        return LOCKED

    def unlock(self) -> None:
        """Free the lock (also freed by the system when the process ends)."""
        with self._mutex:
            fd, self._fd = self._fd, None
            self._lock_state = None
            if fd is None:
                return
            with _held_guard:
                _held.pop(self._place, None)
                try:
                    _unlock_fd(fd)
                except OSError as exc:
                    logger.debug("Kept work %s: unlock: %s", self.folder, exc)
                finally:
                    os.close(fd)

    # --- read ---

    def load(self) -> Optional[Loaded]:
        """The kept work, or None when there is none. Does not raise for what is in the files.

        A damaged ``work.json`` is renamed to ``work.json.unreadable-<time>`` (not by an object that was
        told "in use": the file is the holder's).
        """
        with self._mutex:
            try:
                raw = self._read_document(set_aside=self._lock_state != IN_USE)
            except FileNotFoundError:
                return None
            except (OSError, MemoryError) as exc:
                logger.warning("Kept work %s: not read: %s", self.folder, exc)
                return Loaded(self, None, error=f"{type(exc).__name__}: {exc}")
            return None if raw is None else Loaded(self, raw)

    def _read_document(self, set_aside: bool) -> Optional[Dict[str, Any]]:
        """work.json; None when it is damaged (and, with ``set_aside``, renamed). OSError passes."""
        path = self.folder / DOCUMENT
        data = path.read_bytes()
        try:
            return _parse(data)
        except (ValueError, RecursionError) as exc:
            logger.warning("Kept work: %s is damaged: %s", path, exc)
            if set_aside:
                self._set_aside(path)
            return None

    def _set_aside(self, path: Path) -> None:
        stamp = time.strftime("%Y%m%dT%H%M%S")
        target = self.folder / (_UNREADABLE + stamp)
        number = 0
        while target.exists():
            number += 1
            target = self.folder / f"{_UNREADABLE}{stamp}-{number}"
        try:
            os.replace(path, target)
            logger.warning("Kept work: kept the damaged file as %s", target)
        except OSError as exc:
            logger.warning("Kept work: %s not renamed: %s", path, exc)
            return
        _restrict(target, 0o600)

    def _distrust(self, name: str) -> None:
        self._good.discard(name)
        self._unreadable.add(name)

    # --- states set aside ---

    def shelved_names(self) -> list:
        """The files of the states set aside (only the folder is listed)."""
        return [name for name in self._names() if _SHELVED.fullmatch(name)]

    def shelved(self) -> list:
        """The states set aside, newest first; reads their JSON files and file sizes, never an array."""
        found = []
        for name in self.shelved_names():
            match = _SHELVED.fullmatch(name)
            path = self.folder / name
            when, rois, layers, reason = _stamp_time(match.group(1)), 0, 0, ""
            size = _size_of(path)
            try:
                raw = _parse(path.read_bytes())
                if raw["version"] > VERSION:
                    reason = "Saved by a newer version"
                else:
                    when = float(raw["time"])
                    listed = [raw.get(field) for field in ("rois", "layers")]
                    rois, layers = (len(v) if isinstance(v, list) else 0 for v in listed)
                    size += sum(_size_of(self.folder / f) for f in _files_of(raw))
            except (ValueError, RecursionError):
                reason = "The file is damaged"
            except (OSError, MemoryError) as exc:
                reason = f"Cannot be read ({type(exc).__name__})"
            state = Shelved(name, when, rois, layers, size, reason)
            found.append(((when, match.group(1), int(match.group(2) or 0)), state))
        return [state for _key, state in sorted(found, key=lambda item: item[0], reverse=True)]

    def _may_move(self) -> None:
        if self._lock_state == IN_USE:
            raise WorkRefused("in use: another viewer holds the work of this study")

    def shelve(self) -> str:
        """Set the current work aside by one rename, under its time and a free name; returns that name."""
        with self._mutex:
            self._may_move()
            raw = self._read_document(set_aside=False)
            if raw is None:
                raise OSError(f"{DOCUMENT} is damaged")
            if raw["version"] > VERSION:
                raise WorkRefused(f"the work was saved by a newer version (schema {raw['version']})")
            stamp = time.strftime(_STAMP, time.localtime(raw["time"]))
            name, number = f"work-{stamp}.json", 0
            while os.path.lexists(self.folder / name):
                number += 1
                name = f"work-{stamp}-{number}.json"
            os.rename(self.folder / DOCUMENT, self.folder / name)
            _sync_folder(self.folder)
            return name

    def unshelve(self, name: str) -> None:
        """Make a set-aside state the current one by one rename. The caller has set aside what had work."""
        if not _SHELVED.fullmatch(name):
            raise ValueError(f"name: got {name!r}, expected a set-aside state")
        with self._mutex:
            self._may_move()
            os.replace(self.folder / name, self.folder / DOCUMENT)
            _sync_folder(self.folder)

    def _shelved_files(self) -> Optional[set]:
        """The array files the set-aside states name; None when one of them cannot be read."""
        out: set = set()
        for name in os.listdir(self.folder):
            if not _SHELVED.fullmatch(name):
                continue
            try:
                facts = os.stat(self.folder / name)
                seen = (facts.st_mtime_ns, facts.st_size, facts.st_ino)
                known = self._shelf.get(name)
                if known is None or known[0] != seen:
                    raw = _parse((self.folder / name).read_bytes())
                    whole = raw["version"] <= VERSION and all(
                        _check_entry(e) is None for e in raw["arrays"].values())
                    known = self._shelf[name] = (seen, _files_of(raw) if whole else None)
            except (OSError, MemoryError, ValueError, RecursionError) as exc:
                logger.warning("Kept work %s: %s not read, all arrays stay: %s", self.folder, name, exc)
                return None
            if known[1] is None:
                return None
            out |= known[1]
        return out

    # --- write ---

    def save(self, document: Mapping[str, Any], arrays: Optional[Mapping[str, Any]] = None) -> float:
        """Write the whole state in this thread; returns its time.

        ValueError or TypeError for a state that cannot be stored, WorkRefused when the work must not be
        saved over, OSError when the disk does not take it (the last whole state stays).
        """
        text, named = _prepare(document, arrays)
        return self._save(text, named)

    def _save(self, text: str, arrays: Mapping[str, np.ndarray]) -> float:
        with self._mutex:
            state = self._lock_state
            if state != IN_USE and self._fd is None:
                state = self.lock()
            if state == IN_USE:
                raise WorkRefused("in use: another viewer holds the work of this study")
            if state == FAILED and self._lock_error is not None:
                raise self._lock_error
            _make_private(self.folder)
            if self._fd is not None:
                self._remove_temporary()
            try:
                previous = self._read_document(set_aside=True)
            except FileNotFoundError:
                previous = None
            if previous is not None and previous["version"] > VERSION:
                raise WorkRefused(f"the work was saved by a newer version (schema {previous['version']})")
            if previous is None and os.path.exists(self.folder / DOCUMENT):
                raise OSError(f"the damaged {DOCUMENT} could not be renamed")
            entries = {name: self._store_array(array) for name, array in arrays.items()}
            if entries:
                _sync_folder(self.folder)
            document = json.loads(text)
            saved = time.time()
            document.update(version=VERSION, time=saved, arrays=entries)
            data = json.dumps(document).encode("ascii")
            _write_file(self.folder / DOCUMENT, lambda stream: stream.write(data))
            _sync_folder(self.folder)
            self._remove_old_arrays({e["file"] for e in entries.values()}, _files_of(previous))
            return saved

    def _store_array(self, array: np.ndarray) -> Dict[str, Any]:
        fortran = bool(array.flags.f_contiguous and not array.flags.c_contiguous)
        if not (fortran or array.flags.c_contiguous):
            array = np.ascontiguousarray(array)
        data = _bytes_of(array, fortran)
        shape = tuple(int(n) for n in array.shape)
        sha = _digest(array.dtype, shape, fortran, data)
        entry = {"file": "", "dtype": array.dtype.str, "shape": list(shape), "sha256": sha}
        number = 0
        while True:
            entry["file"] = f"array-{sha}-{number}.npz" if number else f"array-{sha}.npz"
            path = self.folder / entry["file"]
            if not os.path.exists(path):
                _write_file(path, lambda stream: _write_npz(stream, array.dtype, shape, fortran, data))
                break
            if entry["file"] in self._good:
                break
            try:
                _read_array(path, entry)
                break
            except Exception as exc:  # never overwritten: the next name is used
                logger.warning("Kept work: %s is not usable (%s); writing the array again", path, exc)
                number += 1
        self._good.add(entry["file"])
        return entry

    def _remove_temporary(self) -> None:
        for name in self._names():
            if name.startswith(_TMP_PREFIX):
                self._remove(name)

    def _remove_old_arrays(self, keep: set, previous: set) -> None:
        try:
            aside = self._shelved_files()
        except OSError as exc:
            logger.debug("Kept work %s: not listed: %s", self.folder, exc)
            return
        if aside is None:
            return
        keep = keep | aside
        names = self._names()
        # arrays as old as a damaged work.json may belong to it: they stay with it
        damaged = max((self._mtime(n) for n in names if n.startswith(_UNREADABLE)), default=None)
        for name in names:
            if not _ARRAY_FILE.fullmatch(name) or name in keep or name in self._unreadable:
                continue
            if self._fd is None and name not in previous:
                continue  # without the lock it may be the new file of another viewer
            if damaged is not None and self._mtime(name) <= damaged:
                continue
            self._remove(name)

    def _names(self) -> list:
        try:
            return os.listdir(self.folder)
        except OSError:
            return []

    def _mtime(self, name: str) -> float:
        try:
            return os.stat(self.folder / name).st_mtime
        except OSError:
            return 0.0

    def _remove(self, name: str) -> None:
        try:
            os.unlink(self.folder / name)
            self._good.discard(name)
        except OSError as exc:
            logger.debug("Kept work: %s not removed: %s", name, exc)


def _prepare(document: Mapping[str, Any], arrays: Optional[Mapping[str, Any]]) -> Tuple[str, Dict[str, np.ndarray]]:
    """The document as JSON text (a snapshot) and the arrays, checked; no array is copied."""
    if not isinstance(document, dict):
        raise TypeError(f"document: got {type(document).__name__}, expected a dict")
    taken = [name for name in _RESERVED if name in document]
    if taken:
        raise ValueError(f"document: got the field {taken[0]!r}, expected none of {list(_RESERVED)}")
    named: Dict[str, np.ndarray] = {}
    for name, value in (arrays or {}).items():
        if not isinstance(name, str):
            raise TypeError(f"arrays: got the name {name!r}, expected text")
        named[name] = _as_array(name, value)
    return json.dumps(document), named


# ----- saving in the background -----

@dataclass(frozen=True)
class SaveState:
    """The last result: ``time`` of the last state that was written, ``error`` (one line) of the last try."""

    time: Optional[float] = None
    error: Optional[str] = None
    code: Optional[int] = field(default=None, compare=False)  # errno of an OSError
    reason: Optional[str] = field(default=None, compare=False)  # the text of the system for it

    @property
    def ok(self) -> bool:
        return self.error is None


class Saver:
    """Saves whole states in one thread of its own, at most once per ``interval`` seconds.

    ``on_change(state)`` is called, in that thread, when the result changes from good to bad or back.
    The lock of the store stays the caller's: ``close`` does not free it.
    """

    def __init__(self, store: WorkStore, interval: float = 2.0,
                 on_change: Optional[Callable[[SaveState], None]] = None) -> None:
        self._store = store
        self._interval = interval
        self._on_change = on_change
        self._cond = threading.Condition()
        self._pending: Optional[Tuple[str, Dict[str, np.ndarray]]] = None
        self._state = SaveState()
        self._submitted = 0  # number of the newest state
        self._tried = 0  # number of the newest state that was tried
        self._written = 0  # number of the newest state that was written
        self._hurry = 0  # states up to this number do not wait for the interval
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="brkraw-viewer-work-saver", daemon=True)
        self._thread.start()

    def submit(self, document: Mapping[str, Any], arrays: Optional[Mapping[str, Any]] = None) -> None:
        """Take a whole state; it replaces a waiting one that was not begun.

        The arrays are NOT copied: hand over arrays that are not changed any more. The document is read
        before this returns. ValueError or TypeError for a state that cannot be stored.
        """
        state = _prepare(document, arrays)
        with self._cond:
            if self._closing:
                raise RuntimeError("submit: the saver is closed")
            self._pending = state
            self._submitted += 1
            self._cond.notify_all()

    def flush(self, timeout: Optional[float] = None) -> bool:
        """Write what waits at once; True when the newest state is on the disk."""
        with self._cond:
            target = self._submitted
            self._hurry = max(self._hurry, target)
            self._cond.notify_all()
            self._cond.wait_for(lambda: self._tried >= target or not self._thread.is_alive(), timeout)
            return self._written >= target

    def busy(self) -> bool:
        """True while a state that was handed over is still to be written; a failed try has ended."""
        with self._cond:
            return self._tried < self._submitted and self._thread.is_alive()

    def close(self, timeout: Optional[float] = None) -> bool:
        """Flush and end the thread; True when the newest state is on the disk."""
        with self._cond:
            self._closing = True
            self._cond.notify_all()
        self._thread.join(timeout)
        with self._cond:
            return self._written >= self._submitted

    def state(self) -> SaveState:
        with self._cond:
            return self._state

    def _run(self) -> None:
        next_start = time.monotonic()
        while True:
            with self._cond:
                while True:
                    if self._pending is not None:
                        wait = next_start - time.monotonic()
                        if wait <= 0 or self._closing or self._hurry > self._tried:
                            break
                        self._cond.wait(wait)
                    elif self._closing:
                        return
                    else:
                        self._cond.wait()
                (text, arrays), number = self._pending, self._submitted
                self._pending = None
            next_start = time.monotonic() + self._interval
            self._write(text, arrays, number)
            del text, arrays  # not kept alive while waiting

    def _write(self, text: str, arrays: Dict[str, np.ndarray], number: int) -> None:
        saved: Optional[float] = None
        error: Optional[str] = None
        code: Optional[int] = None
        reason: Optional[str] = None
        try:
            saved = self._store._save(text, arrays)
        except Exception as exc:
            if isinstance(exc, OSError) and exc.errno is not None:
                code, reason = exc.errno, exc.strerror
            error = " ".join(f"{type(exc).__name__}: {exc}".split())
        with self._cond:
            before = self._state
            state = SaveState(before.time if saved is None else saved, error, code, reason)
        changed = state.ok != before.ok
        if changed:
            if error is None:
                logger.info("Kept work %s: saved again", self._store.folder)
            else:
                logger.warning("Kept work %s: not saved: %s", self._store.folder, error)
            if self._on_change is not None:
                with self._cond:
                    self._state = state  # the callback may ask state()
                try:
                    self._on_change(state)
                except Exception:
                    logger.exception("Kept work: the callback of the saver failed")
        with self._cond:
            self._state = state
            self._tried = number
            if error is None:
                self._written = number
            self._cond.notify_all()
