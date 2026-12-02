from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from brkraw_viewer.app.services import plugins as svc
from brkraw_viewer.ui.windows.plugin_manager import PluginManagerPanel


class PluginsTab:
    TITLE = "Plugins"

    def __init__(self, parent: tk.Misc, callbacks: Any, runner: svc.Runner = svc.subprocess_runner) -> None:
        self._cb = callbacks
        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(0, weight=1)
        setattr(self.frame, "_tab_instance", self)
        self.panel = PluginManagerPanel(self.frame, runner=runner, on_changed=self._changed, lazy=True)
        self.panel.grid(row=0, column=0, sticky="nsew")

    def _changed(self, action: str, msg: str) -> None:
        cb = getattr(self._cb, "on_extensions_changed", None)
        if callable(cb):
            cb()
