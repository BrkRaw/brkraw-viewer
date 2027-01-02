from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import logging

from brkraw.core import config as config_core
from brkraw.core.config import resolve_root

logger = logging.getLogger("brkraw.viewer")
REGISTRY_PATH_ENV = "BRKRAW_VIEWER_REGISTRY_PATH"
RECORD_FORMAT = "brkraw-viewer record of registries"  # the field "format" of the record: a file without it is not ours
RECORD_VERSION = 1
_RECORD_NAME = re.compile(r"datasets(?:-([2-9]|[1-9][0-9]+))?\.json")


def _default_registry_columns() -> List[Dict[str, Any]]:
    return [
        {"key": "basename", "title": "Name", "width": 180},
        {"key": "Study.ID", "title": "Study ID", "width": 120},
        {"key": "Study.Date", "title": "Study Date", "width": 120},
        {"key": "Study.Number", "title": "Study Number", "width": 120},
        {"key": "Study.Operator", "title": "Study Operator", "width": 140},
        {"key": "num_scans", "title": "Scans", "width": 70},
        {"key": "path", "title": "Path", "width": 360},
    ]


def default_viewer_config() -> Dict[str, Any]:
    return {
        "cache": {
            # Ask (a warning with continue / cancel) before a load that would make the data held
            # for all layers larger than this. "auto" (also when the key is missing) = 16 % of
            # the installed memory, at least 512 MB; a number is in MB
            # and wins, also when an older config still holds the old 1536; 0 = never ask.
            "memory_limit_mb": "auto",
            # With a converter hook on: ask when the hook's reconstruction peak (plus what the
            # viewer holds for other data) would pass this percent of the installed memory
            # 0 = do not ask for the peak.
            "hook_memory_percent": 25,
            # Upper bound in GB for the scan cache (viewer/scans: copies of archive or network
            # 2dseq files and hook results). The least recently used entries go first; 0 = no bound.
            "max_gb": 20,
        },
        "hook": {
            # True = Apply is on when a scan with a converter hook is opened; False = the user turns it on.
            "auto_apply": False,
        },
        "view": {
            # A scan with more than one frame axis (5 or more dimensions): False = the frame slider runs over the
            # first frame group and each other group has its own slider; True = one slider over all frames,
            # flattened in the order `brkraw convert -F` writes them. The Viewer panel has a toggle too.
            "flatten_frame_groups": False,
        },
        "work": {
            # Keep ROIs, labels and layers of each study and put them back when it is opened again.
            "keep": True,
        },
        "registry": {
            "path": "viewer/registry.jsonl",
            "columns": _default_registry_columns(),
        },
        "worker": {
            "popup": True,
        },
    }


def yes_or_no(value: Any) -> Optional[bool]:
    """A yes-or-no setting as config.yaml may hold it; None when ``value`` is neither."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return {"yes": True, "true": True, "on": True,
                "no": False, "false": False, "off": False}.get(value.strip().lower())
    return None


def keep_work_setting(root: Optional[Path] = None) -> bool:
    """``viewer.work.keep``, read now; yes when it cannot be told (with one line in the log)."""
    try:
        work = load_viewer_config(root).get("work")
        value = work.get("keep") if isinstance(work, dict) else work
        answer = yes_or_no(value)
    except Exception as exc:
        logger.warning("Could not read viewer.work.keep, taken as yes: %s", exc)
        return True
    if answer is None:
        logger.warning("viewer.work.keep: got %r, expected yes or no; taken as yes", value)
        return True
    return answer


def resolve_cache_dir() -> Path:
    """Folder named by ``viewer.cache.path``; ``cache`` in the config folder when empty.

    Relative paths are taken from the BrkRaw config folder. The exit prompt uses this
    folder; the Timecourse no longer writes files here.
    """
    root = resolve_root(None)
    try:
        data = config_core.load_config(root=None) or {}
        value = (data.get("viewer") or {}).get("cache", {}).get("path")
    except Exception as exc:
        logger.warning("Could not read viewer.cache.path: %s", exc)
        value = None
    if isinstance(value, str) and value.strip():
        path = Path(value.strip()).expanduser()
        return path if path.is_absolute() else root / path
    return root / "cache"


def _deep_merge(base: Dict[str, Any], updates: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _load_config(root: Optional[Path]) -> Dict[str, Any]:
    data = config_core.load_config(root=root)
    if data is None:
        data = config_core.default_config()
    if not isinstance(data, dict):
        raise ValueError("config.yaml must contain a YAML mapping at the top level.")
    return data


def load_viewer_config(root: Optional[Path] = None) -> Dict[str, Any]:
    config = _load_config(root)
    viewer = config.get("viewer", {})
    if not isinstance(viewer, dict):
        viewer = {}
    return _deep_merge(default_viewer_config(), viewer)


def ensure_viewer_config(root: Optional[Path] = None) -> Dict[str, Any]:
    config = _load_config(root)
    viewer = config.get("viewer", {})
    if not isinstance(viewer, dict):
        viewer = {}
    merged = _deep_merge(default_viewer_config(), viewer)
    config["viewer"] = merged
    config_core.write_config(config, root=root)
    return merged


def save_viewer_config(viewer: Dict[str, Any], root: Optional[Path] = None) -> None:
    config = _load_config(root)
    config["viewer"] = viewer
    config_core.write_config(config, root=root)


def launch_registry_path(path_like: str | Path) -> str:
    """The absolute path of a registry named at launch or by ``-t``, as it was given.

    The file system is not asked: the file may be on a network folder that does not answer. Links are followed
    where the file is read or written.
    """
    return os.path.join(os.getcwd(), os.path.expanduser(str(path_like).strip()))


def new_record() -> Dict[str, Any]:
    return {"format": RECORD_FORMAT, "version": RECORD_VERSION, "open": "", "first": {}, "registries": [],
            "folders": {}, "seen": {}}


def is_record(doc: Any) -> bool:
    """The only check of the record's form: every part is there and has the type the viewer writes.

    With one that is not, the record is damaged as a whole: what is left of it may name less than it did.
    """
    def texts(item: Any, needed: Tuple[str, ...], free: Tuple[str, ...]) -> bool:
        return (isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in needed)
                and all(isinstance(item.get(k, ""), str) for k in free))

    if not isinstance(doc, dict):
        return False
    registries, folders, seen = doc.get("registries"), doc.get("folders"), doc.get("seen")
    return (
        doc.get("format") == RECORD_FORMAT and type(doc.get("version")) is int and isinstance(doc.get("open"), str)
        and texts(doc.get("first"), (), ("name", "last_used"))
        and isinstance(registries, list) and all(
            texts(item, ("name", "path"), ("last_used",)) and isinstance(item.get("own", False), bool)
            for item in registries)
        and isinstance(folders, dict) and all(
            isinstance(found, list) and all(isinstance(folder, str) for folder in found) for found in folders.values())
        and isinstance(seen, dict) and all(texts(note, (), ("at", "backup")) for note in seen.values()))


def _read_record(path: Path) -> Optional[Dict[str, Any]]:
    """The record at ``path``; None when the file there is something else, damaged or not for this user."""
    if not path.is_file():
        return None
    for attempt in range(10):
        try:
            doc = json.loads(path.read_bytes().decode("utf-8"))
            break
        except PermissionError:
            if os.name != "nt" or attempt == 9:
                return None
            time.sleep(0.05)  # Windows: another viewer replaces it at this moment
        except FileNotFoundError:
            return None
        except (ValueError, RecursionError):
            return None
    return doc if is_record(doc) else None


def find_registries_record(root: Optional[Path] = None) -> Tuple[Path, Optional[Dict[str, Any]]]:
    """Place and content of the viewer's record of the saved registries (see ``services/registries.py``).

    It is ``viewer/datasets.json``. A file there that is not the record is the user's: then it is
    ``datasets-2.json``, and so on. Without a record: the first free place, and None.
    """
    folder = resolve_root(root) / "viewer"
    try:
        found = [_RECORD_NAME.fullmatch(name) for name in os.listdir(folder)]
    except (FileNotFoundError, NotADirectoryError):
        found = []
    for number in sorted(int(match.group(1) or 1) for match in found if match):
        path = folder / _record_name(number)
        doc = _read_record(path)
        if doc is not None:
            return path, doc
    # the name of a list that is not written yet stays free for it
    lists = [os.environ.get(REGISTRY_PATH_ENV, "").strip()]
    try:
        lists.append(str(default_registry_path(root)))
    except Exception as exc:
        logger.debug("Could not read viewer.registry.path: %s", exc)
    names = {os.path.basename(path).casefold() for path in lists}
    number = 1
    while _record_name(number) in names or os.path.lexists(folder / _record_name(number)):
        number += 1
    return folder / _record_name(number), None


def lost_registries_record(root: Optional[Path] = None) -> str:
    """A file at a place of the record that is not the record, or cannot be read; empty when there is none.

    What the record named is not known then. The file is never written to: it may be the user's, or be mended.
    """
    folder = resolve_root(root) / "viewer"
    try:
        for name in sorted(os.listdir(folder)):
            path = folder / name
            if _RECORD_NAME.fullmatch(name) and _read_record(path) is None and os.path.lexists(path):
                if os.path.normcase(path) != os.path.normcase(default_registry_path(root)):
                    return str(path)
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError as exc:
        return str(exc.filename or folder)
    return ""


def _record_name(number: int) -> str:
    return "datasets.json" if number == 1 else f"datasets-{number}.json"


def registries_record_path(root: Optional[Path] = None) -> Path:
    return find_registries_record(root)[0]


def registry_path(root: Optional[Path] = None, registry_file: Optional[str | Path] = None) -> Path:
    override = registry_file if registry_file is not None else os.environ.get(REGISTRY_PATH_ENV)
    if isinstance(override, str):
        override = override.strip()
        if not override:
            override = None
    if override is not None:
        return Path(launch_registry_path(override))
    return default_registry_path(root)


def default_registry_path(root: Optional[Path] = None) -> Path:
    """The file named by ``viewer.registry.path``, whatever was given at launch."""
    viewer = load_viewer_config(root)
    registry = viewer.get("registry", {})
    rel = registry.get("path", "viewer/registry.jsonl")
    if isinstance(rel, str):
        rel_path = Path(rel)
    else:
        rel_path = Path("viewer/registry.jsonl")
    if rel_path.is_absolute():
        return rel_path
    return resolve_root(root) / rel_path


def registry_columns(root: Optional[Path] = None) -> List[Dict[str, Any]]:
    viewer = load_viewer_config(root)
    registry = viewer.get("registry", {})
    columns = registry.get("columns", [])
    if isinstance(columns, list):
        return [col for col in columns if isinstance(col, dict)]
    return _default_registry_columns()
