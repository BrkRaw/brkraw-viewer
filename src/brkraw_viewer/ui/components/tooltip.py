"""A small hover tooltip for any Tk widget."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional


class Tooltip:
    """Shows ``text`` in a borderless window below the widget after a short hover delay."""

    def __init__(self, widget: tk.Misc, text: str, *, delay_ms: int = 500) -> None:
        self.widget = widget
        self.text = text
        self._delay = delay_ms
        self._after: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event: object = None) -> None:
        self._cancel()
        self._after = self.widget.after(self._delay, self._show)

    def _cancel(self) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    def _show(self) -> None:
        self._after = None
        if self._tip is not None or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 4
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tk.Label(tip, text=self.text, background="#ffffe0", relief="solid", borderwidth=1, padx=3, pady=1).pack()
            self._tip = tip
        except tk.TclError:
            self._tip = None

    def _hide(self, _event: object = None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


class CellTip:
    """Hover tooltip for one tree cell; ``text_at(x, y)`` gives its text or an empty string."""

    def __init__(
        self, tree: ttk.Treeview, text_at: Callable[[int, int], str], delay_ms: int = 500, wraplength: int = 0
    ) -> None:
        self.tree = tree
        self.text_at = text_at
        self.delay = delay_ms
        self.wraplength = wraplength
        self._after: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        self._key: Any = None
        tree.bind("<Motion>", self._motion, add="+")
        tree.bind("<Leave>", self._hide, add="+")
        tree.bind("<ButtonPress>", self._hide, add="+")

    def _motion(self, event: Any) -> None:
        text = self.text_at(event.x, event.y)
        key = (self.tree.identify_row(event.y), text)
        if key == self._key:
            return
        self._hide()
        self._key = key
        if text:
            self._after = self.tree.after(self.delay, lambda: self._show(text, event.x_root, event.y_root))

    def _show(self, text: str, x: int, y: int) -> None:
        self._after = None
        try:
            tip = tk.Toplevel(self.tree)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x + 12}+{y + 14}")
            tk.Label(tip, text=text, background="#ffffe0", relief="solid", borderwidth=1, padx=4,
                     justify="left", wraplength=self.wraplength).pack()
            self._tip = tip
        except tk.TclError:
            self._tip = None

    def _hide(self, _event: object = None) -> None:
        if self._after is not None:
            try:
                self.tree.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None
        self._key = None
