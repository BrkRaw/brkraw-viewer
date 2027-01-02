"""Save, copy and hand over registry entries without opening any study (no Tk).

Known limits: (1) a program killed in the instant a new registry is created can
leave an empty file, shown as an empty list; the source is untouched.
(2) On a disk without file locking, two viewers that make or open the same
new registry at once can give it another name or remove the new list again.
The studies are untouched.
(3) On a disk without hard links, another program can read an empty or
incomplete export while it is being written. Killing the viewer during
that write can leave the export incomplete.
(4) A registry path set to the viewer's own lock file is not supported.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePath
from typing import Any, Dict, Iterable, List, Tuple, Union
from uuid import uuid4

from . import registry
from .registries import MAX_NAME, SUFFIX, Registries, Registry, _key, check_name, free_name
from .study_paths import _pure

File = Union[str, Path]
Source = Union[Registry, str, Path]
Entries = List[Dict[str, Any]]


def _studies(found: registry.Look) -> Tuple[Entries, int]:
    """Only a JSON object with a study path can be handed on as a study."""
    if not found.usable:
        raise registry.RegistryUnusable(found)
    content = found.content
    entries = [e for e in content.entries if isinstance(e.get("path"), str) and e["path"].strip()]
    return entries, len(content.unreadable) + len(content.entries) - len(entries)


def _read(source: Source) -> Tuple[Entries, int]:
    return _studies(registry.look(source.path if isinstance(source, Registry) else source))


def _write(path: Path, data: bytes) -> None:
    """Reserve a new registry name exclusively just before the complete file takes its place."""
    reserved = False

    def before_replace() -> None:
        nonlocal reserved
        path.touch(exist_ok=False)
        reserved = True

    try:
        registry.write_atomic(path, data, before_replace)
    except BaseException:
        if reserved:
            path.unlink(missing_ok=True)
        raise


# Creation and Registries._adopt share the record lock in the registry service.
# kb/map.yaml: unit:brkraw-viewer:brkraw_viewer.app, mod:brkraw-viewer:brkraw_viewer.app.services.registry
def _new(registries: Registries, name: str, entries: Entries, *, imported: bool = False) -> Registry:
    """Like Registries.create, but record the finished list without changing either open selection."""
    # Initialize the first registry and keep the launch path that may be outside the record.
    given = [r for r in registries.all() if r.given]
    name = check_name(name)
    data = registry.format_registry(registry.RegistryContent(entries))
    folder = registries.folder

    def record(doc: Dict[str, Any]) -> Registry:
        current = registries._listed(doc)
        shown = name
        if imported:
            taken = {_key(r.name) for r in current}
            number = 1
            while _key(shown) in taken:
                number += 1
                suffix = f" {number}"
                shown = name[:MAX_NAME - len(suffix)].rstrip() + suffix
        shown = free_name(shown, current)
        start = re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:40].strip("_") or "registry"
        while True:
            path = folder / f"{start}-{uuid4().hex[:8]}{SUFFIX}"
            if any(registry.same_file(r.path, path) for r in current + given):
                continue
            found = registry.look(path)
            if found.taken:
                continue
            if found.state != registry.NEW:
                raise registry.RegistryUnusable(found)
            registry._in_time(str(folder), lambda: folder.mkdir(parents=True, exist_ok=True))
            made = Registry(shown, str(path), own=True)
            item = {"name": shown, "path": registry.stored_path(path), "own": True}
            try:
                _write(path, data)
            except FileExistsError:
                continue
            doc["registries"].append(item)
            return made

    def undo(made: Registry) -> None:
        Path(made.path).unlink(missing_ok=True)

    return registry.change_record(record, rollback=undo)


def save_as(registries: Registries, source: Source, name: str) -> Registry:
    """Record the studies under a new name and leave the current registry open."""
    entries, _ = _read(source)
    return _new(registries, name, entries)


def copy_studies(
    registries: Registries, source: Source, paths: Iterable[File], target: Union[Registry, str, Path],
) -> Tuple[int, int]:
    """Copy to an existing Registry or Path, or a new name (str). Return counts added and already listed."""
    entries, _ = _read(source)
    wanted = {_pure(str(path)) for path in paths}
    selected: Dict[PurePath, Dict[str, Any]] = {}
    for entry in entries:
        key = _pure(entry["path"])
        if key in wanted:
            selected.setdefault(key, entry)

    if isinstance(target, str):
        _new(registries, target, list(selected.values()))
        return len(selected), 0

    destination = target.path if isinstance(target, Registry) else target
    found = registry.usable(destination)
    if found.state != registry.THERE:
        raise registry.RegistryUnusable(found)
    added = 0

    def append(existing: Entries) -> Entries:
        nonlocal added
        present = {_pure(e["path"]) for e in existing if isinstance(e.get("path"), str)}
        extra = [e for path, e in selected.items() if path not in present]
        added = len(extra)
        return existing + extra

    registry.change_registry(append, destination)
    return added, len(selected) - added


def export(source: Source, file: File) -> None:
    """Write the study entries to a new JSON lines file outside the registered paths."""
    entries, _ = _read(source)
    path = Path(file)
    name = path.name.translate(registry._LINE_BREAKS)
    refusal = f"Not saved: {name} exists. Choose a new name."
    if registry._in_time(str(path), lambda: os.path.lexists(path)):
        raise ValueError(refusal)

    data = registry.format_registry(registry.RegistryContent(entries))
    with registry._locked_record() as record:
        if record.lost or not record.first:
            raise ValueError("Not saved: the registry paths cannot be checked.")
        doc = record.doc
        stored = [item["path"] for item in doc["registries"]]
        stored.extend(doc["seen"])
        stored.extend(doc["folders"])
        if doc["open"]:
            stored.append(doc["open"])
        if registry.same_file(record.first, path) or any(
                registry.same_file(registry.full_path(item), path) for item in stored):
            raise ValueError(f"Not saved: {name} is reserved for a registry. Choose a new name.")
        _publish(path, data, refusal)


def _publish(path: Path, data: bytes, refusal: str) -> None:
    part = path.with_name(f".{uuid4().hex}.tmp")
    registry._write_exclusive(part, data)
    try:
        # Publish the complete file only if the name is still free.
        os.link(part, path)
        return
    except FileExistsError:
        raise ValueError(refusal) from None
    except OSError:
        pass  # On disks without hard links, create the destination exclusively below.
    finally:
        part.unlink()

    try:
        registry._write_exclusive(path, data)
    except FileExistsError:
        raise ValueError(refusal) from None


def import_file(registries: Registries, file: File, name: str = "") -> Tuple[Registry, int]:
    """Return the new registry and the number of unreadable lines left out."""
    # Use the same file check as look(), but defer its visit until the import succeeds.
    path = str(file)
    record = registry.read_record()
    entries, unreadable = _studies(registry._inspect(path, record))
    if not entries:
        raise ValueError("The file has no readable studies.")
    if not name:
        name = "".join(c for c in Path(file).stem if c.isprintable()).strip()[:MAX_NAME] or "Registry"
    made = _new(registries, name, entries, imported=True)
    registry._note_seen(record, path, None)
    return made, unreadable
