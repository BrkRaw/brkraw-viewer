"""Reorient dialog of a shown NIfTI file: describe the correction, preview it live, apply it.

Two tabs: Pose correction (made-with and actual subject type and pose, brkraw's own transform) and Axes (flips
and an orientation code). The controller shows the preview; Cancel restores the view; the NIfTI file is never
modified (Save as... writes a new one).
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any, Optional

import numpy as np

from brkraw_viewer.core import niftiinfo, reorient as _ro
from brkraw_viewer.ui.assets import apply_window_icon
from brkraw_viewer.ui.components.popup import place_popup
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.layout import scaled

TITLE = "Reorient"
_NAME_LIMIT = 48  # characters of the file name in the first line; the tooltip has the whole path


def _short(name: str) -> str:
    if len(name) <= _NAME_LIMIT:
        return name
    half = (_NAME_LIMIT - 3) // 2
    return f"{name[:half]}...{name[-half:]}"


class ReorientDialog:
    def __init__(self, parent: tk.Misc, controller: Any, *, anchor: Optional[tk.Misc] = None) -> None:
        """``anchor``: the widget it opens beside. ValueError when no NIfTI file is the image."""
        self._ctl = controller
        self._info, choice = controller.nifti_reorient_begin()
        self.path = str(self._info.path)
        self.matrix: Optional[np.ndarray] = None
        self.details: dict = {}
        self.top = top = tk.Toplevel(parent)
        apply_window_icon(top)
        top.title(TITLE)
        wrap = scaled(top, 380)
        self.file_label = ttk.Label(top, text=f"File: {_short(self._info.name)}")
        self.file_label.pack(anchor="w", padx=8, pady=(8, 6))
        self._file_tip = Tooltip(self.file_label, self.path)
        lines = controller.nifti_reorient_notes()
        if lines:
            self.notes_label = ttk.Label(top, text="\n".join(lines), wraplength=wrap, justify="left")
            self.notes_label.pack(anchor="w", padx=8, pady=(0, 6))
        self.tabs = ttk.Notebook(top)
        self.tabs.pack(fill="both", expand=True, padx=8)
        self._build_pose(choice)
        self._build_axes(choice)
        if "OrientationCode" in choice:
            self.tabs.select(1)
        self.tabs.bind("<<NotebookTabChanged>>", lambda *_: self.update())

        self.message = tk.StringVar(master=top, value="")
        self.message_label = ttk.Label(top, textvariable=self.message, wraplength=wrap, justify="left")
        self.message_label.pack(anchor="w", padx=8, pady=6)
        bar = ttk.Frame(top)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        self.save_button = ttk.Button(bar, text="Save as...", command=self.on_save)
        self.save_button.pack(side="left")
        self._save_tip = Tooltip(self.save_button, "Save a new file and keep the original unchanged")
        self.view_button = ttk.Button(bar, text="Apply to view only", command=self.on_apply_view)
        self.view_button.pack(side="left", padx=4)
        self._view_tip = Tooltip(self.view_button, "Until the program is closed; nothing is written")
        self.cancel_button = ttk.Button(bar, text="Cancel", command=self.on_cancel)
        self.cancel_button.pack(side="right")
        top.protocol("WM_DELETE_WINDOW", self.on_cancel)
        top.bind("<Escape>", lambda _e: self.on_cancel())
        self.update()
        place_popup(top, parent, anchor)

    def _build_pose(self, choice: dict) -> None:
        page = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(page, text="Pose correction")

        def of(prefix: str) -> list:
            kind = choice.get(f"{prefix}SubjectType", _ro.DEFAULT_TYPE)
            pose = str(choice.get(f"{prefix}Pose", "_".join(_ro.DEFAULT_POSE))).split("_")
            return [tk.StringVar(master=self.top, value=value) for value in (kind, *pose)]

        self.made_type, self.made_p1, self.made_p2 = of("MadeWith")
        self.act_type, self.act_p1, self.act_p2 = of("Actual")
        for row, (label, variables) in enumerate((
            ("Made with", (self.made_type, self.made_p1, self.made_p2)),
            ("Actual", (self.act_type, self.act_p1, self.act_p2)),
        )):
            ttk.Label(page, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=2)
            values = (_ro.SUBJECT_TYPES, _ro.POSE_PRIMARY, _ro.POSE_SECONDARY)
            for col, (var, names) in enumerate(zip(variables, values), start=1):
                box = ttk.Combobox(page, textvariable=var, values=names, state="readonly",
                                   width=max(len(n) for n in names) + 1)
                box.grid(row=row, column=col, padx=2, pady=2)
                box.bind("<<ComboboxSelected>>", lambda *_: self.update())

    def _build_axes(self, choice: dict) -> None:
        page = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(page, text="Axes")
        header = _ro.header_code(self._info.affine)
        flips = choice.get("Flips", (False, False, False))
        self.flips = [tk.BooleanVar(master=self.top, value=bool(f)) for f in flips]
        ttk.Label(page, text="Data axes point to").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.code = tk.StringVar(master=self.top, value=choice.get("OrientationCode", header))
        ttk.Entry(page, textvariable=self.code, width=6).grid(row=0, column=1, sticky="w")
        ttk.Label(page, text=f"in the file: {header}").grid(row=0, column=2, columnspan=2, sticky="w", padx=(6, 0))
        ttk.Label(page, text="Then flip").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0))
        for i, text in enumerate(("R-L", "A-P", "S-I")):
            ttk.Checkbutton(page, text=text, variable=self.flips[i], command=self.update).grid(
                row=1, column=1 + i, sticky="w", pady=(6, 0))
        self.code.trace_add("write", lambda *_: self.update())

    def current_matrix(self) -> np.ndarray:
        if self.tabs.index(self.tabs.select()) == 0:
            self.details = {
                "MadeWithSubjectType": self.made_type.get(),
                "MadeWithPose": f"{self.made_p1.get()}_{self.made_p2.get()}",
                "ActualSubjectType": self.act_type.get(),
                "ActualPose": f"{self.act_p1.get()}_{self.act_p2.get()}",
            }
            return _ro.pose_matrix(self.made_type.get(), (self.made_p1.get(), self.made_p2.get()),
                                   self.act_type.get(), (self.act_p1.get(), self.act_p2.get()))
        flips = [bool(v.get()) for v in self.flips]
        self.details = {"OrientationCode": self.code.get().strip().upper(), "Flips": flips}
        return _ro.axes_matrix(self._info.affine, self.code.get(), flips)

    def update(self) -> None:
        """Recompute M from the controls and show the live preview."""
        try:
            self.matrix = self.current_matrix()
        except ValueError as exc:
            self.matrix = None
            self.message.set(str(exc))
            self._buttons(False)
            return
        self._buttons(True)
        self.message.set(_ro.describe(self.matrix))
        try:
            self._ctl.nifti_reorient_preview(self.matrix)
        except Exception as exc:
            self.message.set(f"preview failed: {exc}")

    def _buttons(self, ok: bool) -> None:
        for b in (self.save_button, self.view_button):
            b.configure(state="normal" if ok else "disabled")

    def winfo_exists(self) -> bool:
        try:
            return bool(self.top.winfo_exists())
        except tk.TclError:
            return False

    def lift(self) -> None:
        self.top.lift()
        self.top.focus_set()

    def close(self) -> None:
        """Close the window; the view stays as it is."""
        if self.winfo_exists():
            self.top.destroy()

    def on_cancel(self) -> None:
        try:
            self._ctl.nifti_reorient_cancel()
        finally:
            self.close()

    def on_apply_view(self) -> None:
        if self.matrix is None:
            return
        self._ctl.nifti_reorient_apply_view(self.matrix, self.details)
        self.close()

    def _progress(self, done: int) -> None:
        self.message.set(f"Saving... {done / 1e6:.0f} MB")
        self.top.update_idletasks()

    def on_save(self) -> None:
        if self.matrix is None:
            return
        src = Path(self._info.path)
        default = _ro.default_output(src)
        chosen = filedialog.asksaveasfilename(
            parent=self.top, title="Save reoriented NIfTI", initialdir=str(default.parent), initialfile=default.name,
            defaultextension=".nii.gz", filetypes=[("NIfTI", "*.nii *.nii.gz")],
            confirmoverwrite=False,  # nothing is replaced: a taken name is refused below
        )
        if not chosen or self.matrix is None or not self.winfo_exists():
            return
        out = Path(str(chosen) if niftiinfo.is_nifti_name(str(chosen)) else f"{chosen}.nii.gz")
        try:
            _ro.check_output(src, out)
            self._buttons(False)
            self._progress(0)
            self._ctl.nifti_reorient_save(self.matrix, out, self.details, self._progress)
        except Exception as exc:
            if self.winfo_exists():
                self.message.set(str(exc))
                self._buttons(True)
            return
        self.close()
