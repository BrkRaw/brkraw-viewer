from __future__ import annotations

import tkinter as tk
from typing import Any, Optional
from tkinter import ttk
from brkraw_viewer.ui import icons
from brkraw_viewer.ui.assets import load_icon
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.components.icon_button import IconButton
from brkraw_viewer.ui.components.preset_menu import PresetMenu
from ..sharedtypes import Command


class TopBar(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        path_var: tk.StringVar,
        on_open_folder: Command,
        on_open_archive: Command,
        on_refresh: Command,
        on_open_registry: Command,
        on_open_nifti_folder: Optional[Command] = None,
        on_open_nifti_file: Optional[Command] = None,
        on_open_pv_session: Optional[Command] = None,
        preset_callbacks: Any = None,
        on_open_kept_work: Optional[Command] = None,
        kept_work_enabled: Optional[Any] = None,
    ) -> None:
        super().__init__(master, padding=(10, 10, 10, 6))

        registry_icon = load_icon("registry.png", size=(18, 18), master=self)
        if registry_icon is not None:
            self.datasets_button: tk.Misc = IconButton(
                self, image=registry_icon, command=on_open_registry, tooltip="Datasets")
        else:
            self.datasets_button = ttk.Button(self, text="Datasets", command=on_open_registry)
        self.datasets_tip = Tooltip(self.datasets_button, "Datasets")
        self.datasets_button.pack(side="right", padx=(6, 6))  # type: ignore[attr-defined]

        self.preset_button: Optional[PresetMenu] = None
        if preset_callbacks is not None:  # packed before the path entry, which takes what is left
            self.preset_button = PresetMenu(self, callbacks=preset_callbacks)
            self.preset_button.pack(side="right", padx=(6, 0))

        load_button = ttk.Menubutton(self, text="Load")
        load_menu = tk.Menu(load_button, tearoff=False)
        load_menu.add_command(label="Folder (Study)...", command=on_open_folder)
        load_menu.add_command(label="Archive File (.zip/.PvDatasets)...", command=on_open_archive)
        if on_open_pv_session is not None:
            load_menu.add_command(label="ParaVision session...", command=on_open_pv_session)
        if on_open_nifti_folder is not None:
            load_menu.add_separator()
            load_menu.add_command(label="Folder (NIfTI)...", command=on_open_nifti_folder)
        if on_open_nifti_file is not None:
            load_menu.add_command(label="File (NIfTI: .nii, .nii.gz)...", command=on_open_nifti_file)
        self.load_menu = load_menu
        self._kept_enabled = kept_work_enabled
        self.kept_work_index: Optional[int] = None
        if on_open_kept_work is not None:
            load_menu.add_separator()
            load_menu.add_command(label="Work of this study...", command=on_open_kept_work, state="disabled")
            self.kept_work_index = load_menu.index("end")
            load_menu.configure(postcommand=self.refresh_load_menu)
        load_button.configure(menu=load_menu)
        load_button.pack(side="left", padx=(0, 6))

        self.reload_button = IconButton(
            self, image=icons.get_icon(self, "reload"), command=on_refresh, tooltip="Reload", padx=3, pady=3
        )
        self.reload_button.tooltip = Tooltip(self.reload_button, "Reload")  # type: ignore[attr-defined]
        self.reload_button.pack(side="left")

        ttk.Label(self, text="Path:").pack(side="left", padx=(12, 6))
        entry = ttk.Entry(self, textvariable=path_var, width=70, state="readonly")
        entry.pack(side="left", fill="x", expand=True)

    def refresh_load_menu(self) -> None:
        """Enable "Work of this study..." while a study is open and work of it is kept."""
        if self.kept_work_index is None:
            return
        enabled = bool(callable(self._kept_enabled) and self._kept_enabled())
        self.load_menu.entryconfigure(self.kept_work_index, state="normal" if enabled else "disabled")
