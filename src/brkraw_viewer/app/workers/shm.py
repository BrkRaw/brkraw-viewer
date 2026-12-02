from __future__ import annotations

import logging
import multiprocessing.shared_memory
import os
from multiprocessing import resource_tracker
from typing import Dict, Iterable, Optional, Tuple

import numpy as np

logger = logging.getLogger("brkraw.worker")

# On Windows a named mapping dies with its last handle, so the worker keeps every block it
# hands out open until main sends ReleaseSharedRequest. Tests patch this flag.
_IS_WINDOWS = os.name == "nt"
_HELD: Dict[str, multiprocessing.shared_memory.SharedMemory] = {}
_HELD_WARN_LIMIT = 8


def create_shared_array(array: np.ndarray) -> str:
    shm = multiprocessing.shared_memory.SharedMemory(create=True, size=array.nbytes)
    view = np.ndarray(array.shape, dtype=array.dtype, buffer=shm.buf)
    view[:] = array
    name = shm.name
    if _IS_WINDOWS:
        del view
        _HELD[name] = shm
        if len(_HELD) > _HELD_WARN_LIMIT:
            logger.warning("Worker holds %d shared-memory blocks (main has not released them).", len(_HELD))
        return name
    try:
        shm.close()
    except Exception:
        pass
    try:
        resource_tracker.unregister(getattr(shm, "_name", name), "shared_memory")
    except Exception:
        pass
    return name


def release_held_blocks(names: Iterable[str]) -> None:
    """Close and forget the blocks the worker holds for these names (unknown names ignored)."""
    for name in names:
        shm = _HELD.pop(name, None)
        if shm is None:
            continue
        try:
            shm.close()
        except Exception:
            pass


def close_all_held_blocks() -> None:
    release_held_blocks(list(_HELD))


def read_shared_array(name: str, shape: Tuple[int, ...], dtype: str) -> Tuple[np.ndarray, multiprocessing.shared_memory.SharedMemory]:
    shm = multiprocessing.shared_memory.SharedMemory(name=name)
    arr = np.ndarray(shape, dtype=np.dtype(dtype), buffer=shm.buf)
    return arr, shm


def map_shared_array(name: str, shape: Tuple[int, ...], dtype: str) -> np.ndarray:
    """The block as an array that uses the shared memory itself, not a copy.

    The block's name is removed at once, so nothing is left behind if the program stops;
    the memory stays mapped for as long as the returned array (or any view of it) lives
    and is freed with it. Before this, the main process copied the block, so for a moment
    it held the frame twice.

    This hands the mapping from ``SharedMemory`` to the array. If this Python's
    ``SharedMemory`` does not have the expected parts, it falls back to one copy (the old
    behaviour) and still removes the block.
    """
    dt = np.dtype(dtype)
    count = int(np.prod(shape, dtype=np.int64)) if len(shape) else 1
    shm = multiprocessing.shared_memory.SharedMemory(name=name)
    try:
        mm = getattr(shm, "_mmap", None)
        buf = getattr(shm, "_buf", None)
        if mm is None or buf is None or not hasattr(shm, "_fd"):
            raise AttributeError("SharedMemory internals not available")
        arr = np.frombuffer(mm, dtype=dt, count=count).reshape(shape)
        # Let go of SharedMemory's own view and handle without unmapping: the array now
        # holds the mapping, which is unmapped when the last array using it is freed.
        buf.release()
        shm._buf = None  # type: ignore[attr-defined]
        shm._mmap = None  # type: ignore[attr-defined]
        fd = getattr(shm, "_fd", -1)
        if isinstance(fd, int) and fd >= 0:
            import os

            os.close(fd)
            shm._fd = -1  # type: ignore[attr-defined]
    except Exception:
        arr = np.ndarray(shape, dtype=dt, buffer=shm.buf).copy()
        try:
            shm.close()
        except Exception:
            pass
    try:
        shm.unlink()
    except Exception:
        pass
    return arr


def release_shared_array(name: Optional[str]) -> None:
    """Free a shared-memory block nobody will read (a stale or failed result). Never raises."""
    if not name:
        return
    try:
        shm = multiprocessing.shared_memory.SharedMemory(name=name)
    except Exception:
        return
    try:
        shm.close()
    except Exception:
        pass
    try:
        shm.unlink()
    except Exception:
        pass
