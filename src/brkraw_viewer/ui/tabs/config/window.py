from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .settings_form import SettingsForm


class ConfigTab:
    """Config tab: a settings form (search, sections, typed fields); raw YAML via the "..." menu."""

    TITLE = "Config"

    def __init__(self, parent: tk.Misc, callbacks) -> None:
        self._cb = callbacks
        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(0, weight=1)
        self.form = SettingsForm(self.frame, callbacks=callbacks)
        self.form.grid(row=0, column=0, sticky="nsew")
        setattr(self.frame, "_tab_instance", self)
