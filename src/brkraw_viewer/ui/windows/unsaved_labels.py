"""The question asked before a step that would drop label layers with unsaved edits."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Optional, Sequence

from brkraw_viewer.ui.assets import apply_window_icon
from brkraw_viewer.ui.components.popup import place_popup

_NAMED = 8  # names listed where "Keep for next time" is offered
_WRAP = 460
_BUTTONS = (("Save...", "save"), ("Discard", "discard"), ("Cancel", "cancel"))
_KEEP_BUTTONS = (("Keep for next time", "keep"), ("Save to file...", "save"), ("Discard", "discard"),
                 ("Cancel", "cancel"))
_KEPT = ("Kept for next time, they are there again when this study is opened again. "
         "Discard removes them for good.")


def _keep_text(names: Sequence[str]) -> str:
    listed = ", ".join(names[:_NAMED])
    if len(names) > _NAMED:
        listed += f" and {len(names) - _NAMED} more"
    return f"Labels not saved to a file: {listed}\n\n{_KEPT}"


def build_dialog(parent: Any, names: Sequence[str], *, keep: bool = False) -> tuple:
    """``(window, answer)``: a button sets ``answer[0]`` ("keep", "save", "discard" or "cancel") and closes the
    window. ``keep``: "Keep for next time" is offered; it is the first button and the default."""
    top = tk.Toplevel(parent) if parent is not None else tk.Toplevel()
    apply_window_icon(top)
    top.title("Unsaved labels")
    top.resizable(False, False)
    answer = ["cancel"]

    def done(value: str) -> None:
        answer[0] = value
        top.destroy()

    if keep:
        ttk.Label(top, text=_keep_text(names), justify="left", wraplength=_WRAP, padding=12).pack(fill="x")
    else:
        listed = "\n".join(f"  {name}" for name in names)
        ttk.Label(top, text=f"Unsaved edits in:\n{listed}\n\nSave them before going on?", justify="left",
                  padding=12).pack(fill="x")
    row = ttk.Frame(top, padding=(12, 0, 12, 12))
    row.pack(fill="x")
    buttons = []
    for text, value in reversed(_KEEP_BUTTONS if keep else _BUTTONS):
        button = ttk.Button(row, text=text, command=lambda v=value: done(v))
        button.pack(side="right", padx=(6, 0))
        buttons.append(button)
    top.protocol("WM_DELETE_WINDOW", lambda: done("cancel"))
    top.bind("<Escape>", lambda _e: done("cancel"))
    if keep:
        first = buttons[-1]
        first.configure(default="active")
        first.focus_set()
        setattr(top, "first_button", first)

        def press(event: Any) -> None:  # Return presses the button that has the focus, else the first
            (event.widget if event.widget in buttons else first).invoke()

        top.bind("<Return>", press)
    return top, answer


def ask_unsaved_labels(parent: Any, names: Sequence[str], *, keep: bool = False) -> Optional[str]:
    """Modal; returns "save", "discard" or "cancel", with ``keep`` also "keep"."""
    top, answer = build_dialog(parent, names, keep=keep)
    if parent is not None:
        place_popup(top, parent)  # centered over its window, transient to it
    try:
        top.wait_visibility()
        top.grab_set()
    except tk.TclError:
        pass
    getattr(top, "first_button", top).focus_set()
    top.wait_window()
    return answer[0]
