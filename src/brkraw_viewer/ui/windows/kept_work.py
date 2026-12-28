"""The window "Work of this study": the states set aside, going back to one, and starting fresh."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Sequence

from brkraw_viewer.ui.assets import apply_window_icon
from brkraw_viewer.ui.components.popup import place_popup
from brkraw_viewer.ui.components.tooltip import Tooltip

_COLUMNS = (("when", "Date and time", 160), ("rois", "ROIs", 60), ("layers", "Layers", 60),
            ("size", "Size on disk", 100), ("note", "Note", 220))


def _size_text(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            break
        value /= 1024
    return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"


class KeptWorkWindow:
    """``states``: ``work_store.Shelved`` entries, newest first. ``blocked``: why nothing can be done now.
    ``on_go_back(name)`` and ``on_start_fresh()`` return True when done; the window then closes."""

    def __init__(self, parent: tk.Misc, *, folder: str, states: Sequence[Any], blocked: str,
                 can_start_fresh: bool, on_go_back: Callable[[str], bool],
                 on_start_fresh: Callable[[], bool]) -> None:
        self._states = {state.name: state for state in states}
        self._blocked = blocked
        self._on_go_back = on_go_back
        self._on_start_fresh = on_start_fresh
        self.window = top = tk.Toplevel(parent)
        apply_window_icon(top)
        top.title("Work of this study")
        frame = ttk.Frame(top, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        head = "Earlier states, newest first" if states else "No earlier state is kept"
        ttk.Label(frame, text=head).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.tree = ttk.Treeview(frame, columns=[c[0] for c in _COLUMNS], show="headings", height=8,
                                 selectmode="browse")
        for name, title, width in _COLUMNS:
            self.tree.heading(name, text=title, anchor="w")
            self.tree.column(name, width=width, anchor="w", stretch=name == "note")
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        for state in states:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(state.time))
            counts = ("", "") if state.reason else (state.rois, state.layers)
            self.tree.insert("", "end", iid=state.name,
                             values=(when, *counts, _size_text(state.size), state.reason))
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update())
        ttk.Label(frame, text="Folder of this study's work:").grid(row=2, column=0, columnspan=2, sticky="w",
                                                                  pady=(8, 2))
        self.folder_entry = ttk.Entry(frame)
        self.folder_entry.insert(0, folder)
        self.folder_entry.configure(state="readonly")
        self.folder_entry.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.reason_label = ttk.Label(frame, text=blocked, wraplength=580, justify="left")
        if blocked:
            self.reason_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))
        row = ttk.Frame(frame)
        row.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.back_button = ttk.Button(row, text="Go back to this", command=self.go_back)
        self.back_button.pack(side="left")
        self.back_tip = Tooltip(self.back_button, "")
        self.fresh_button = ttk.Button(row, text="Start fresh", command=self.start_fresh)
        self.fresh_button.pack(side="left", padx=(6, 0))
        self.close_button = ttk.Button(row, text="Close", command=self.destroy)
        self.close_button.pack(side="right")
        self.fresh_button.state(["!disabled"] if can_start_fresh and not blocked else ["disabled"])
        newest = next((state.name for state in states if not state.reason), None)
        if newest is not None:
            self.tree.selection_set(newest)
            self.tree.focus(newest)
        self._update()
        top.bind("<Escape>", lambda _e: self.destroy())
        top.update_idletasks()
        top.minsize(top.winfo_reqwidth(), top.winfo_reqheight())
        place_popup(top, parent)
        if newest is not None:
            top.update_idletasks()
            self.tree.see(newest)

    def _selected(self) -> str:
        chosen = self.tree.selection()
        return chosen[0] if chosen else ""

    def _update(self) -> None:
        state = self._states.get(self._selected())
        usable = state is not None and not state.reason and not self._blocked
        self.back_button.state(["!disabled"] if usable else ["disabled"])
        self.back_tip.text = self._blocked or ("" if state is None else state.reason)

    def go_back(self) -> None:
        name = self._selected()
        if name and self._on_go_back(name):
            self.destroy()

    def start_fresh(self) -> None:
        if self._on_start_fresh():
            self.destroy()

    def winfo_exists(self) -> bool:
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def destroy(self) -> None:
        if self.winfo_exists():
            self.window.destroy()
