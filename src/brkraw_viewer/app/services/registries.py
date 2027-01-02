"""The registries of the Datasets window (no Tk).

The record of them is ``viewer/datasets.json`` of the BrkRaw config folder: name, place and last use of each, and
which one was open last. New registries are files in ``viewer/registries/``; a file opened from another place stays
there and is used there. The file of ``viewer.registry.path`` is the first registry: it is what ``brkraw
viewer-registry`` changes without ``-t``. It can be renamed here, not removed. A registry given at launch
(``--registry``, ``BRKRAW_VIEWER_REGISTRY_PATH``) that is not in the record is shown by its path; it stays out of
the record until the user opens it by hand or switches to it.

What may be done with a file is asked of ``registry.look`` only. Every method of ``Registries`` asks the disk, at
least for the record, so the window calls them outside the main thread; a disk that is silent ends them after the
limit of ``registry``. ``free_name`` asks no disk.
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Dict, List, Optional, Sequence, Tuple, Union
from uuid import uuid4

from brkraw.core.config import resolve_root

from .registry import (
    NEW, THERE, RegistryUnusable, _in_time, _inspect, change_record, file_lock, full_path, look, read_record, same_file,
    stored_path, usable)
from .viewer_config import REGISTRY_PATH_ENV, launch_registry_path

FIRST_NAME = "My datasets"
SUFFIX = ".jsonl"
MAX_NAME = 80
MAX_FOLDERS = 10  # folders of studies remembered for "Read again", per registry


@dataclass(frozen=True)
class Registry:
    name: str
    path: str
    last_used: str = ""  # ISO, UTC; empty: never opened here
    first: bool = False  # the file of viewer.registry.path
    given: bool = False  # named at launch, and not in the record
    own: bool = False  # the window made the file
    folders: Tuple[str, ...] = ()  # the folders of studies that were read into it here, the last one first


def check_name(name: str) -> str:
    """The name without outer blanks; ValueError (one line) for one that cannot be shown."""
    text = unicodedata.normalize("NFC", str(name)).strip()
    if not text:
        raise ValueError("Type a name.")
    if not text.isprintable():
        raise ValueError("A name cannot hold control characters.")
    if len(text) > MAX_NAME:
        raise ValueError(f"The name is too long (at most {MAX_NAME} characters).")
    return text


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _free_name(name: str, taken: Collection[str]) -> str:
    """``name``, or ``name 2``, ``name 3``... (``taken``: keys of the names in use)."""
    out, count = name, 1
    while _key(out) in taken:
        count += 1
        out = f"{name} {count}"
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def free_name(name: str, listed: Sequence[Registry], but: str = "") -> str:
    """``name`` as it is stored; ValueError when it cannot be used (``but``: the registry that has it now)."""
    name = check_name(name)
    if any(_key(r.name) == _key(name) for r in listed if not r.given and not (but and same_file(r.path, but))):
        raise ValueError(f"There is a registry named {name} already.")
    return name


def remember_folder(path: str, folder: str) -> None:
    """Studies in ``folder`` were added to the registry at ``path``."""
    def change(doc: Dict[str, Any]) -> None:
        before = doc["folders"].get(stored_path(path), [])
        doc["folders"][stored_path(path)] = [folder, *(f for f in before if f != folder)][:MAX_FOLDERS]

    change_record(change)


class Registries:
    """The record, read from disk at every call: another viewer may have changed it. ``current`` is this viewer's."""

    def __init__(self) -> None:
        given = os.environ.get(REGISTRY_PATH_ENV, "").strip()
        self._given: Optional[str] = launch_registry_path(given) if given else None
        self._current: Optional[str] = self._given
        self._first = ""  # the file of viewer.registry.path
        self._chosen: Optional[str] = None  # the launched one, chosen by hand while it had no file yet
        self._lock = threading.RLock()  # the window calls from several threads; no registry file is read inside

    @property
    def folder(self) -> Path:
        return resolve_root(None) / "viewer" / "registries"

    # ----- reading the record -----

    def _read(self) -> Dict[str, Any]:
        """The record; OSError when the settings, which name the first registry, cannot be read."""
        record = read_record()
        if not record.first:
            raise OSError(f"the viewer's settings cannot be read ({record.trouble})")
        self._first = record.first
        return record.doc

    def _listed(self, doc: Dict[str, Any]) -> List[Registry]:
        """The first registry, then those of the record."""
        def folders(path: str) -> Tuple[str, ...]:
            return tuple(doc["folders"].get(stored_path(path), ()))

        first = doc["first"]
        out = [Registry(first.get("name") or FIRST_NAME, self._first, first.get("last_used", ""), first=True,
                        folders=folders(self._first))]
        for item in doc["registries"]:
            path = full_path(item["path"])
            if not any(same_file(r.path, path) for r in out):
                out.append(Registry(item["name"], path, item.get("last_used", ""), own=item.get("own", False),
                                    folders=folders(path)))
        return out

    def all(self) -> List[Registry]:
        """The open one, then the others, the last used first."""
        self.record_chosen()
        with self._lock:
            doc = self._read()
            out = self._listed(doc)
            if self._given is not None and not any(same_file(r.path, self._given) for r in out):
                out.append(Registry(self._given, self._given, given=True,
                                    folders=tuple(doc["folders"].get(stored_path(self._given), ()))))
            if self._current is None:
                self._current = full_path(doc["open"]) if doc["open"] else out[0].path
            if not any(same_file(r.path, self._current) for r in out):  # removed by another viewer
                self._current = self._given or out[0].path
            current = self._current
        out.sort(key=lambda r: (r.last_used, r.first), reverse=True)
        out.sort(key=lambda r: not same_file(r.path, current))
        return out

    def current(self) -> Registry:
        return self.all()[0]

    def find(self, path: str) -> Registry:
        for registry in self.all():
            if same_file(registry.path, path):
                return registry
        raise ValueError("The registry is not in the list any more.")

    # ----- changing the record -----

    def _item(self, doc: Dict[str, Any], registry: Registry) -> Dict[str, Any]:
        if registry.first:
            return doc["first"]
        for item in doc["registries"]:
            if same_file(full_path(item["path"]), registry.path):
                return item
        raise ValueError("The registry is not in the list any more.")

    def _touch(self, doc: Dict[str, Any], registry: Registry) -> None:
        """``registry`` was opened now."""
        self._item(doc, registry)["last_used"] = _now()
        doc["open"] = stored_path(registry.path)

    def _adopt(self, doc: Dict[str, Any], path: str, opened: bool = True) -> None:
        """``path`` was opened by hand: it is in the record from now on, and (``opened``) the one opened last."""
        if not any(same_file(r.path, path) for r in self._listed(doc)):
            shown = "".join(c for c in Path(path).stem if c.isprintable()).strip()[:60] or "Registry"
            name = _free_name(shown, {_key(r.name) for r in self._listed(doc)})
            doc["registries"].append({"name": name, "path": stored_path(path)})
        if opened:
            self._touch(doc, next(r for r in self._listed(doc) if same_file(r.path, path)))

    @property
    def waits_for_file(self) -> bool:
        """A registry was chosen that had no file yet; no disk is asked."""
        return self._chosen is not None

    def record_chosen(self) -> None:
        """A chosen registry that had no file is recorded once its file is made: before, it would count as AWAY.

        When another one was opened meanwhile, that one stays the open one and the one opened last.
        """
        path = self._chosen
        if path is None:
            return

        def adopt(doc: Dict[str, Any]) -> None:
            found = _inspect(path, read_record())
            if found.state != THERE:
                raise RegistryUnusable(found)
            self._adopt(doc, path, opened)

        try:
            if not _in_time(path, lambda: os.path.isfile(path)):
                return
            with self._lock:
                if self._chosen == path:  # not recorded by another thread at this moment
                    opened = same_file(self._current or "", path)
                    change_record(adopt)
                    self._chosen = None
        except OSError:
            pass  # tried again at the next call

    def _open(self, path: str, change: Optional[Callable[[Dict[str, Any]], None]]) -> None:
        """``change`` the record, and make the registry at ``path`` the open one."""
        with self._lock:
            if change is not None:
                change_record(change)
            self._current = path

    def switch(self, path: str) -> Registry:
        """Open a registry of the list; RegistryUnusable, and the open one stays, when it cannot be reached."""
        registry = self.find(path)
        found = usable(registry.path)
        if not registry.given:
            self._open(registry.path, lambda doc: self._touch(doc, registry))
        elif found.state == NEW:
            self._open(registry.path, None)
            self._chosen = registry.path
        else:
            self._open(registry.path, lambda doc: self._adopt(doc, registry.path))
        return self.current()

    def create(self, name: str) -> Registry:
        """A new, empty registry, opened. Its file name ends in random digits and is never one that is named."""
        listed = self.all()
        free_name(name, listed)
        start = re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:40].strip("_") or "registry"

        def make() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))

        while True:
            path = self.folder / f"{start}-{uuid4().hex[:8]}{SUFFIX}"
            if any(same_file(r.path, path) for r in listed):  # also the first one, while it has no file yet
                continue
            found = look(path)
            if found.state == NEW:
                try:
                    _in_time(str(self.folder), make)
                    break
                except FileExistsError:  # it appeared since
                    continue
            if not found.taken:  # no other name would help
                raise RegistryUnusable(found)

        def change(doc: Dict[str, Any]) -> None:
            free = free_name(name, self._listed(doc))
            doc["registries"].append({"name": free, "path": stored_path(path), "own": True})
            self._touch(doc, Registry(free, str(path)))

        try:
            self._open(str(path), change)
        except BaseException:
            _in_time(str(self.folder), path.unlink)  # made here a moment ago, and in no list
            raise
        return self.current()

    def open_file(self, file: Union[str, Path]) -> Registry:
        """Use a registry file at its own place; it is not copied. One that is listed already is opened."""
        path = launch_registry_path(file)
        found = usable(path)
        if found.state == NEW:
            raise RegistryUnusable(found)
        listed = next((r for r in self.all() if same_file(r.path, path)), None)
        if listed is not None:
            path = listed.path

        def adopt(doc: Dict[str, Any]) -> None:
            # A creator may have removed its file while we waited for the record lock.
            again = _inspect(path, read_record())
            if again.state != THERE:
                raise RegistryUnusable(again)
            if listed is None or listed.given:
                self._adopt(doc, path)
            else:
                self._touch(doc, listed)

        self._open(path, adopt)
        return self.current()

    def rename(self, path: str, name: str) -> Registry:
        """Another name in the record; the file keeps its place, where another viewer may be using it."""
        registry = self.find(path)
        if registry.given:
            raise ValueError("A registry given at launch is shown by its path.")
        change_record(lambda doc: self._item(doc, registry).update(
            name=free_name(name, self._listed(doc), but=registry.path)))
        return self.find(path)

    def remove(self, path: str) -> str:
        """Take a registry off the record. No study is touched.

        Its file is deleted only when the window made it and it still is a registry. One line when such a file stays.
        """
        registry = self.find(path)
        if registry.first or registry.given:
            raise ValueError("The first registry and one given at launch cannot be removed.")

        def change(doc: Dict[str, Any]) -> None:
            doc["registries"] = [i for i in doc["registries"] if not same_file(full_path(i["path"]), registry.path)]
            doc["folders"].pop(stored_path(registry.path), None)
            if doc["open"] == stored_path(registry.path):
                doc["open"] = ""

        with self._lock:
            change_record(change)
            if same_file(self._current or "", registry.path):
                self._current = self._given if self._given and not same_file(self._given, registry.path) else None
        return self._delete_file(registry.path) if registry.own else ""

    @staticmethod
    def _delete_file(path: str) -> str:
        """Delete a file the window made, unless something else is at its place now; then one line that it stays.

        Nothing is deleted while another viewer holds the file. On a disk without locks it is read again just
        before, and stays when it is not what it was a moment ago.
        """
        def kind() -> Tuple[bool, bool]:
            return os.path.lexists(path), os.path.islink(path)

        try:
            there, link = _in_time(path, kind)
            if not there:
                return ""
            reason = "it is a link now"
            if not link:
                with file_lock(path) as locked:
                    found = look(path)
                    again = found if locked else look(path)
                    if again.state != THERE:
                        reason = again.reason
                    elif again.data != found.data or _in_time(path, kind) != (True, False):
                        reason = "another viewer changed it at this moment"
                    else:
                        os.unlink(path)
                        return ""
        except FileNotFoundError:
            return ""
        except OSError as exc:
            reason = exc.strerror or str(exc)
        return f"The file stays: {path} ({reason})."
