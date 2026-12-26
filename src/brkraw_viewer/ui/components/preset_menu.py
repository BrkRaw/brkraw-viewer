"""The "Presets" menu of the top bar: save, apply, delete and reset the view settings."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any


class PresetMenu(ttk.Menubutton):
    def __init__(self, parent: tk.Misc, *, callbacks: Any) -> None:
        super().__init__(parent, text="Presets")
        self._callbacks = callbacks
        self.menu = tk.Menu(self, tearoff=False, postcommand=self.refresh)
        self.delete_menu = tk.Menu(self.menu, tearoff=False)
        self.configure(menu=self.menu)

    def refresh(self) -> None:
        names = list(self._callbacks.viewer_preset_names())
        self.menu.delete(0, "end")
        self.delete_menu.delete(0, "end")
        self.menu.add_command(label="Save current as...", command=self.save)
        self.menu.add_separator()
        if not names:
            self.menu.add_command(label="No presets saved", state="disabled")
        for name in names:
            self.menu.add_command(label=name, command=lambda n=name: self.apply(n))
            self.delete_menu.add_command(label=name, command=lambda n=name: self.delete(n))
        self.menu.add_separator()
        self.menu.add_cascade(label="Delete", menu=self.delete_menu, state="normal" if names else "disabled")
        self.menu.add_command(label="Reset to defaults", command=self._callbacks.reset_viewer_look)

    def save(self) -> None:
        top = self.winfo_toplevel()
        name = simpledialog.askstring("Save preset", "Preset name:", parent=top)
        if name is None:
            return
        name = name.strip()
        if name in self._callbacks.viewer_preset_names() and not messagebox.askyesno(
            "Save preset", f"Replace the preset '{name}'?", parent=top
        ):
            return
        try:
            self._callbacks.save_viewer_preset(name)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Save preset", str(exc), parent=top)

    def apply(self, name: str) -> None:
        self._callbacks.apply_viewer_preset(name)

    def delete(self, name: str) -> None:
        top = self.winfo_toplevel()
        if not messagebox.askyesno("Delete preset", f"Delete the preset '{name}'?", parent=top):
            return
        try:
            self._callbacks.delete_viewer_preset(name)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Delete preset", str(exc), parent=top)
