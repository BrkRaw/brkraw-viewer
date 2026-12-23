"""Open a clicked row after the list has shown it.

A row's open (a scan, a reco, a NIfTI file) runs on the Tk thread and takes a while. Started inside the
selection event it would keep the highlight from being drawn, so it runs once the events are handled.
Only the last request is run; the mouse cursor shows busy until then.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

BUSY_CURSOR = "watch"
RETRY_MS = 20


class DeferredOpen:
    """At most one pending open for the list ``widget``."""

    def __init__(self, widget: tk.Widget) -> None:
        self.widget = widget
        self.tag: Optional[str] = None  # what is pending ("scan", "reco", "file")
        self._open: Optional[Callable[[], None]] = None
        self._after: Optional[str] = None
        self._running = False
        self._cursor: Optional[str] = None  # the window's own cursor while busy
        widget.bind("<Destroy>", lambda _e: self.cancel(), add="+")

    @property
    def pending(self) -> bool:
        return self._open is not None

    def request(self, open_fn: Callable[[], None], tag: str) -> None:
        """Draw the list now and run ``open_fn`` when idle; an older pending open is dropped."""
        self._drop()
        self._busy()
        self.widget.update_idletasks()  # highlight, focus row and cursor first
        self._open, self.tag = open_fn, tag
        self._after = self.widget.after_idle(self._run)

    def flush(self) -> None:
        """Run the pending open now (an action that needs its result)."""
        if self.pending and not self._running:
            self._cancel_after()
            self._run()

    def cancel(self) -> None:
        """Drop the pending open (the selection was set by other means)."""
        self._drop()
        if not self._running:
            self._idle_cursor()

    def _drop(self) -> None:
        self._cancel_after()
        self._open = self.tag = None

    def _cancel_after(self) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    def _run(self) -> None:
        self._after = None
        if self._running:  # an open that handles events (a dialog) is not entered twice
            self._after = self.widget.after(RETRY_MS, self._run)
            return
        open_fn, self._open, self.tag = self._open, None, None
        if open_fn is None:
            return
        self._running = True
        try:
            open_fn()
        finally:
            self._running = False
            if not self.pending:
                self._idle_cursor()

    def _busy(self) -> None:
        if self._cursor is not None:
            return
        try:
            top = self.widget.winfo_toplevel()
            self._cursor = str(top.cget("cursor"))
            top.configure(cursor=BUSY_CURSOR)
        except tk.TclError:
            self._cursor = None

    def _idle_cursor(self) -> None:
        cursor, self._cursor = self._cursor, None
        if cursor is None:
            return
        try:
            self.widget.winfo_toplevel().configure(cursor=cursor)
        except tk.TclError:
            pass
