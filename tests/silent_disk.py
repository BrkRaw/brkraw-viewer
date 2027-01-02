"""A stand-in for a disk that does not answer, which also notes what the window asks of a disk on the main thread."""
from __future__ import annotations

import builtins
import io
import os
import pathlib
import sys
import threading

ASKS = ("stat", "lstat", "readlink", "listdir", "scandir", "access", "open", "mkdir", "replace", "rename", "unlink",
        "chmod", "utime")
WINDOW = (os.path.join("windows", "registry_window.py"), os.path.join("controller", "registries.py"))


class SilentDisk:
    """The disk that holds ``folder``. While ``silent`` names a part of a path, a file function that is asked for
    such a path waits until ``answer``. On the main thread nothing waits, or a wrong window would hold the test:
    what the window asks there is kept in ``on_main``."""

    def __init__(self, folder, monkeypatch):
        self.folder = os.path.join(str(folder), "")
        self.silent = ""
        self.on_main = []
        self.asked = []  # what was asked while the disk was silent
        self._go = threading.Event()
        for name in ASKS:
            monkeypatch.setattr(os, name, self._slow(name, getattr(os, name)))
        kept = getattr(pathlib, "_normal_accessor", None)  # Python 3.9 and 3.10 keep the functions of os there
        for name in ASKS:
            if hasattr(kept, name):
                monkeypatch.setattr(kept, name, self._slow(name, getattr(kept, name)))
        monkeypatch.setattr(builtins, "open", self._slow("open", builtins.open))
        monkeypatch.setattr(io, "open", self._slow("open", io.open))

    def _slow(self, name, real):
        def asked(*args, **kwargs):
            self._ask(name, args[0] if args else None)
            return real(*args, **kwargs)

        return asked

    def _ask(self, name, path):
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        path = os.fsdecode(path)
        if not path.startswith(self.folder):
            return
        if threading.current_thread() is threading.main_thread():
            frame = sys._getframe(2)
            while frame is not None:
                if frame.f_code.co_filename.endswith(WINDOW):
                    self.on_main.append((name, path, frame.f_code.co_name))
                    return
                frame = frame.f_back
        elif self.silent and self.silent in path:
            self.asked.append((name, path))
            self._go.wait(60)

    def stop(self, part=os.sep):
        self._go.clear()
        self.silent = part

    def answer(self):
        self.silent = ""
        self._go.set()
