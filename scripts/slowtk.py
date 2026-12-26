"""pytest plugin that imitates a slow computer, to find GUI tests that depend on timing.

Every Tk callback (events, timers, idle jobs) starts SLOWTK_MS milliseconds later (default 50).
Load it with ``-p slowtk`` and this directory on PYTHONPATH; the ``gui-slow`` CI job does so.

Not delayed: the render poll of a view whose canvas is smaller than 8 px. It repeats every 16 ms until the
view is shown, so with a delay update() would never return (a defect of the viewer); remove this exception
when that is fixed.
"""
import os
import time
import tkinter

_ms = float(os.environ.get("SLOWTK_MS", "50")) / 1000
_call = tkinter.CallWrapper.__call__


def _hidden_poll(f):
    for cell in getattr(f, "__closure__", None) or ():
        g = cell.cell_contents
        if getattr(g, "__qualname__", "") == "ViewportCanvas._render":
            try:
                c = g.__self__._canvas
                return c.winfo_width() < 8 or c.winfo_height() < 8
            except Exception:
                return True
    return False


def _slow(self, *args):
    if not _hidden_poll(self.func):
        time.sleep(_ms)
    return _call(self, *args)


tkinter.CallWrapper.__call__ = _slow
