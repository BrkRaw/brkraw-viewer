"""Close-time disk cache check: rate limited and time budgeted (no full cache walk on every close)."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

from brkraw.core import config as config_core
from brkraw.core.config import resolve_root

logger = logging.getLogger("brkraw.viewer")

DEFAULT_INTERVAL_HOURS = 24.0
DEFAULT_BUDGET_S = 2.0
STAMP_NAME = "cache_check.json"


def _number(value: Any, default: float) -> float:
    try:
        if isinstance(value, bool):
            return default
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if out >= 0 else default


def check_settings() -> Tuple[float, float]:
    """``(cache.check_interval_hours, cache.check_budget_s)`` of the brkraw config, with defaults
    when the keys (or the config) are missing."""
    try:
        data = config_core.load_config(root=None) or {}
        cache = data.get("cache") if isinstance(data, dict) else None
    except Exception as exc:
        logger.debug("Could not read cache check settings: %s", exc)
        cache = None
    if not isinstance(cache, dict):
        cache = {}
    return (
        _number(cache.get("check_interval_hours"), DEFAULT_INTERVAL_HOURS),
        _number(cache.get("check_budget_s"), DEFAULT_BUDGET_S),
    )


def stamp_path() -> Path:
    """The viewer's own settings area (not the cache folder)."""
    return resolve_root(None) / "viewer" / STAMP_NAME


def read_stamp(path: Optional[Path] = None) -> Optional[float]:
    path = path or stamp_path()
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("last_check")
        return float(value)
    except Exception:
        return None


def write_stamp(now: float, path: Optional[Path] = None) -> None:
    path = path or stamp_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"last_check": now}), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not write the cache check stamp: %s", exc)


def is_due(interval_hours: float, *, now: float, last: Optional[float]) -> bool:
    if interval_hours <= 0 or last is None:
        return True
    return (now - last) >= interval_hours * 3600.0


def walk_with_budget(
    root: Path, budget_s: float, clock: Callable[[], float] = time.monotonic
) -> Optional[Tuple[int, int]]:
    """``(size in bytes, file count)`` of ``root``, or None when the budget ran out first."""
    deadline = clock() + budget_s
    size = 0
    count = 0
    stack = [str(root)]
    while stack:
        if clock() > deadline:
            return None
        try:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    if clock() > deadline:
                        return None
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            size += entry.stat(follow_symlinks=False).st_size
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return size, count


def check_on_exit(
    cache_path: Path,
    *,
    clock: Callable[[], float] = time.monotonic,
    wall: Callable[[], float] = time.time,
    stamp: Optional[Path] = None,
) -> Optional[Tuple[int, int]]:
    """Size and count of the cache when the prompt is due and the walk finished in budget, else None."""
    interval_h, budget_s = check_settings()
    now = wall()
    if not is_due(interval_h, now=now, last=read_stamp(stamp)):
        return None
    result = walk_with_budget(cache_path, budget_s, clock)
    write_stamp(now, stamp)
    if result is None:
        logger.debug("Cache check over budget (%.1f s): no prompt", budget_s)
        return None
    return result
