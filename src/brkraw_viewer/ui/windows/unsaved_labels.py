"""The question asked before a step that would drop label layers with unsaved edits."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Optional, Sequence


def build_dialog(parent: Any, names: Sequence[str]) -> tuple:
    """``(window, answer)``: a button sets ``answer[0]`` ("save", "discard" or "cancel") and closes the window."""
    top = tk.Toplevel(parent) if parent is not None else tk.Toplevel()
    top.title("Unsaved labels")
    top.resizable(False, False)
    answer = ["cancel"]

    def done(value: str) -> None:
        answer[0] = value
        top.destroy()

    listed = "\n".join(f"  {name}" for name in names)
    ttk.Label(top, text=f"Unsaved edits in:\n{listed}\n\nSave them before going on?", justify="left",
              padding=12).pack(fill="x")
    row = ttk.Frame(top, padding=(12, 0, 12, 12))
    row.pack(fill="x")
    for text, value in (("Cancel", "cancel"), ("Discard", "discard"), ("Save...", "save")):
        ttk.Button(row, text=text, command=lambda v=value: done(v)).pack(side="right", padx=(6, 0))
    top.protocol("WM_DELETE_WINDOW", lambda: done("cancel"))
    top.bind("<Escape>", lambda _e: done("cancel"))
    return top, answer


def ask_unsaved_labels(parent: Any, names: Sequence[str]) -> Optional[str]:
    """Modal; returns "save", "discard" or "cancel"."""
    top, answer = build_dialog(parent, names)
    if parent is not None:
        top.transient(parent)
    try:
        top.wait_visibility()
        top.grab_set()
    except tk.TclError:
        pass
    top.focus_set()
    top.wait_window()
    return answer[0]
