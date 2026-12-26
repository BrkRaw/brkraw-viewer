"""One refit step: events only mark it due; one idle job runs it when Tk has applied the geometry."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from ...utils import debug_log


class Refit:
    def __init__(self, widget: tk.Misc, draw: Callable[[], None], *, layout: Optional[Callable[[], None]] = None,
                 name: str = "refit") -> None:
        self._widget, self._draw, self._layout, self._name = widget, draw, layout, name
        self._job: Optional[str] = None
        self.running = False
        self.due = False  # while True the views do not draw: the step will
        widget.bind("<Destroy>", lambda e: self.cancel() if e.widget is widget else None, add="+")

    def mark(self) -> None:
        self.due = True
        if self._job is None and not self.running and self._alive():
            self._job = self._widget.after_idle(self.run)
            debug_log.event(self._name, "refit armed")

    def run(self) -> None:
        """Run the step now; a mark set while it draws leads to one more run, never to a nested one."""
        if self.running or not self._alive():
            return
        self.cancel()
        self.running = True
        try:
            debug_log.event(self._name, "refit fired")
            self._widget.update_idletasks()
            if self._layout is not None and self._alive():  # idle work may have closed the window
                self._layout()
                self._widget.update_idletasks()
            self.due = False  # the sizes read from here on hold every mark so far
            if self._alive():
                self._draw()
        except tk.TclError:
            self.due = False
            if self._alive():
                raise  # a real fault; with the widget gone there is nothing left to fit
        except BaseException:
            self.due = False  # a failing step is not armed again
            raise
        finally:
            self.running = False
            if self.due:
                self.mark()

    def _alive(self) -> bool:
        try:
            return bool(self._widget.winfo_exists())
        except tk.TclError:  # the application is destroyed
            return False

    def cancel(self) -> None:
        if self._job is not None:
            job, self._job = self._job, None
            try:
                self._widget.after_cancel(job)
            except tk.TclError:
                pass
