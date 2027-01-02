"""The foldable "Orientation" section (Space, Type, Pose, Flip, Reorient...) at the top of the left panel."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from brkraw import api as brkapi
from brkraw_viewer.ui.components.collapsible import CollapsibleSection
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.layout import BUTTON_WIDTH, COL_GAP, FRAME_PAD, ROW_GAP, compact, label_minsize, two_columns

REORIENT_TIP = "Correct the orientation of the shown NIfTI file"
REORIENT_OFF_TIP = "For a NIfTI file that is shown as the image"


class OrientationSection(ttk.Frame):
    """Thin widgets over the controller's orientation callbacks.

    The section never asks for width (it takes the left panel's, and its rows wrap when that is narrow);
    this frame only follows its height. Folded, the header shows the space and any flip.
    """

    def __init__(self, parent: tk.Misc, *, callbacks) -> None:
        super().__init__(parent, width=1, height=1)
        self.grid_propagate(False)
        dense = compact(self)
        self.section = CollapsibleSection(self, "Orientation", expanded=False, dense=dense,
                                          on_toggle=lambda _o: self.after_idle(self._follow_height))
        self.section.body.columnconfigure(0, weight=1)
        self.section.header.configure(width=1)
        self.section.header.bind("<Configure>", lambda e: self.section.header.configure(
            wraplength=max(int(e.width) - 4, 1)), add="+")
        self.section.place(x=0, y=0, relwidth=1.0)
        self.section.bind("<Configure>", lambda _e: self._follow_height(), add="+")

        self.frame = ttk.Frame(self.section.body, padding=FRAME_PAD)
        self.frame.grid(row=0, column=0, sticky="nsew")
        two_columns(self.frame)

        ttk.Label(self.frame, text="Space").grid(row=0, column=0, sticky="w", padx=(0, COL_GAP))
        space_radio_frame = ttk.Frame(self.frame)
        space_radio_frame.grid(row=0, column=1, sticky="ew")
        self._space_var = tk.StringVar(master=self, value="scanner")
        self._space_radios: dict = {}
        for idx, (label, value) in enumerate((("raw", "raw"), ("scanner", "scanner"), ("subject_ras", "subject_ras"))):
            radio = ttk.Radiobutton(
                space_radio_frame,
                text=label,
                value=value,
                command=lambda v=value: self._on_space(callbacks, v),
                variable=self._space_var,
            )
            # Two rows keep the section within the default width with wide fonts.
            if idx < 2:
                radio.grid(row=0, column=idx, sticky="w", padx=(0, 4))
            else:
                radio.grid(row=1, column=0, columnspan=2, sticky="w")
            self._space_radios[value] = radio
        self._by_hand = ""  # the pose chosen by hand, for the title of the folded section
        self.space_lock_tip = ""
        self._space_locked = False
        self._controls_enabled = True
        self.orient_lock_tip = ""
        self._position_locked = False  # a NIfTI file is the image: its header gives the orientation
        self._reorient_usable = False
        self._subject_enabled = True

        ttk.Label(self.frame, text="Type").grid(row=1, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        self._subject_type_var = tk.StringVar(master=self, value=brkapi.DEFAULT_SUBJECT_TYPE)
        self._subject_type_combo = ttk.Combobox(
            self.frame,
            textvariable=self._subject_type_var,
            state="readonly",
            values=("Biped", "Quadruped", "Phantom", "Other", "OtherAnimal"),
            width=7,
        )
        self._subject_type_combo.grid(row=1, column=1, sticky="ew", pady=(ROW_GAP, 0))
        self._subject_type_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_subject_change(callbacks))

        ttk.Label(self.frame, text="Pose").grid(row=2, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        pose_row = ttk.Frame(self.frame)
        pose_row.grid(row=2, column=1, sticky="ew", pady=(ROW_GAP, 0))
        pose_row.columnconfigure(0, weight=1)
        self._pose_primary_var = tk.StringVar(master=self, value="Head")
        self._pose_secondary_var = tk.StringVar(master=self, value="Supine")
        self._pose_primary_combo = ttk.Combobox(
            pose_row,
            textvariable=self._pose_primary_var,
            state="readonly",
            values=("Head", "Foot"),
            width=7,
        )
        self._pose_primary_combo.grid(row=0, column=0, sticky="ew", padx=(0, COL_GAP))
        self._pose_primary_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_subject_change(callbacks))
        self._pose_secondary_combo = ttk.Combobox(
            pose_row,
            textvariable=self._pose_secondary_var,
            state="readonly",
            values=("Supine", "Prone", "Left", "Right"),
            width=7,
        )
        self._pose_secondary_combo.grid(row=0, column=1, sticky="ew", padx=(COL_GAP, 0))
        pose_row.columnconfigure(1, weight=1)
        self._pose_secondary_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_subject_change(callbacks))

        ttk.Label(self.frame, text="Flip").grid(row=3, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        flip_row = ttk.Frame(self.frame)
        flip_row.grid(row=3, column=1, sticky="ew", pady=(ROW_GAP, 0))
        self._flip_x_var = tk.BooleanVar(master=self, value=False)
        self._flip_y_var = tk.BooleanVar(master=self, value=False)
        self._flip_z_var = tk.BooleanVar(master=self, value=False)
        self._flip_checks = []
        for col, axis in enumerate("xyz"):
            check = ttk.Checkbutton(
                flip_row,
                text=axis.upper(),
                variable=getattr(self, f"_flip_{axis}_var"),
                command=lambda a=axis: self._on_flip(callbacks, a),
            )
            check.grid(row=0, column=col, sticky="w", padx=(0, 2))
            self._flip_checks.append(check)

        self._reset_button = ttk.Button(
            flip_row,
            text="RESET",
            width=BUTTON_WIDTH,
            command=lambda: self._on_subject_reset(callbacks),
        )
        flip_row.columnconfigure(3, weight=1)
        self._reset_button.grid(row=0, column=4, sticky="e", padx=(2, 0))

        names = sorted(self.frame.grid_slaves(column=0), key=lambda w: int(w.grid_info()["row"]))
        controls = (space_radio_frame, self._subject_type_combo, pose_row, flip_row)
        self.reorient_button = ttk.Button(self.frame, text="Reorient...", width=-1, state="disabled",
                                          command=lambda: self._on_reorient(callbacks))
        self.reorient_button.grid(row=8, column=0, columnspan=2, sticky="e", pady=(ROW_GAP, 0))  # below all rows
        self._reorient_tip = Tooltip(self.reorient_button, REORIENT_OFF_TIP)
        self._position_tips = [Tooltip(w, "") for w in (
            self._subject_type_combo, self._pose_primary_combo, self._pose_secondary_combo,
            *self._flip_checks, self._reset_button)]
        self._rows_of = list(zip(names, controls))
        self._pose_row = pose_row
        self._narrow = (False, False, False, False, False)
        self.frame.bind("<Configure>", lambda _e: self._wrap_rows(), add="+")
        for var in (self._space_var, self._flip_x_var, self._flip_y_var, self._flip_z_var):
            var.trace_add("write", lambda *_a: self._update_summary())
        self._update_summary()
        self.after_idle(self._follow_height)

    @property
    def expanded(self) -> bool:
        return self.section.expanded

    def set_expanded(self, expanded: bool) -> None:
        self.section.set_expanded(expanded)

    # ----- layout -----

    def _follow_height(self) -> None:
        try:
            height = int(self.section.winfo_reqheight())
            if int(self.cget("height")) != height:
                self.configure(height=height)
        except tk.TclError:
            pass

    def _wrap_rows(self) -> None:
        """Fit the rows into the width the panel gives; the choice depends on widths only.

        A row whose controls do not fit side by side goes to more lines. When one control alone does not fit
        beside the row names, every name stands on a line of its own above its controls.
        """
        try:
            content = int(self.frame.winfo_width()) - 2 * int(FRAME_PAD[0])
            if content <= 20:
                return
            raw, scanner, subject = self._space_radios.values()
            checks = sum(c.winfo_reqwidth() + 2 for c in self._flip_checks)
            widest = max(checks, *(w.winfo_reqwidth() for w in (
                raw, scanner, subject, self._subject_type_combo, self._pose_primary_combo,
                self._pose_secondary_combo, self._reset_button)))
            name_width = max(label_minsize(self.frame), *(n.winfo_reqwidth() for n, _c in self._rows_of))
            beside = content - name_width - COL_GAP
            stacked = widest > beside
            room = content if stacked else beside
            space = raw.winfo_reqwidth() + scanner.winfo_reqwidth() + 8 > room or subject.winfo_reqwidth() > room
            pose = (self._pose_primary_combo.winfo_reqwidth() + self._pose_secondary_combo.winfo_reqwidth()
                    + 2 * COL_GAP > room)
            flip = checks + self._reset_button.winfo_reqwidth() + 2 > room
            tall = checks > room
            narrow = (stacked, space, pose, flip, tall)
            if narrow == self._narrow:
                return
            self._narrow = narrow
            for index, (name, control) in enumerate(self._rows_of):
                gap = ROW_GAP if index else 0
                name.grid_configure(row=2 * index if stacked else index, columnspan=2 if stacked else 1,
                                    pady=(gap, 0))
                control.grid_configure(row=2 * index + 1 if stacked else index, column=0 if stacked else 1,
                                       columnspan=2 if stacked else 1, pady=(0 if stacked else gap, 0))
            scanner.grid_configure(row=1 if space else 0, column=0 if space else 1)
            subject.grid_configure(row=2 if space else 1)
            self._pose_row.columnconfigure(1, weight=0 if pose else 1)
            self._pose_secondary_combo.grid_configure(row=1 if pose else 0, column=0 if pose else 1,
                                                      padx=(0, COL_GAP) if pose else (COL_GAP, 0))
            for index, check in enumerate(self._flip_checks):
                check.grid_configure(row=index if tall else 0, column=0 if tall else index)
            self._reset_button.grid_configure(row=(3 if tall else 1) if flip else 0, column=0 if flip else 4,
                                              columnspan=4 if flip else 1, sticky="w" if flip else "e")
            self.after_idle(self._follow_height)
        except tk.TclError:
            pass

    def _update_summary(self) -> None:
        flips = "".join(a.upper() for a in "xyz" if getattr(self, f"_flip_{a}_var").get())
        mark = f", {self._by_hand} by hand" if self._by_hand else ""
        mark += f", flip {flips}" if flips else ""
        self.section.set_summary(f"{self._space_var.get()}{mark}")

    # ----- user actions -----

    def _on_flip(self, callbacks, axis: str) -> None:
        var = getattr(self, f"_flip_{axis}_var", None)
        if var is None:
            return
        handler = getattr(callbacks, "on_viewer_flip_change", None)
        if callable(handler):
            handler(axis, var.get())

    def _on_space(self, callbacks, value: str) -> None:
        handler = getattr(callbacks, "on_viewer_space_change", None)
        if callable(handler):
            handler(value)

    def _on_subject_reset(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_subject_reset", None)
        if callable(handler):
            handler()

    def _on_subject_change(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_subject_change", None)
        if callable(handler):
            handler(
                self._subject_type_var.get(),
                self._pose_primary_var.get(),
                self._pose_secondary_var.get(),
            )

    def _on_reorient(self, callbacks) -> None:
        handler = getattr(callbacks, "on_nifti_reorient", None)
        if callable(handler):
            handler()

    # ----- controller to widgets -----

    def set_by_hand(self, pose: str) -> None:
        """The pose chosen by hand ("" when none is)."""
        self._by_hand = str(pose)
        self._update_summary()

    def set_flip_values(self, x: bool, y: bool, z: bool) -> None:
        self._flip_x_var.set(bool(x))
        self._flip_y_var.set(bool(y))
        self._flip_z_var.set(bool(z))

    def set_space(self, space: str) -> None:
        """Show the space in use on the buttons; the variable is set only, no change handler runs."""
        if space in self._space_radios and str(self._space_var.get()) != space:
            self._space_var.set(space)

    def set_space_locked(self, locked: bool, tooltip: str = "") -> None:
        """Fix the Space choice to subject_ras (raw and scanner disabled) while a NIfTI is part of the view."""
        self._space_locked = bool(locked)
        self._apply_space_radios()
        self.space_lock_tip = tooltip if locked else ""
        if locked:
            self._space_var.set("subject_ras")
        self._bind_space_tip(locked, tooltip)

    def set_position_locked(self, locked: bool, tooltip: str = "", reorient_off: str = "") -> None:
        """A NIfTI file is the image: Space, Type, Pose, Flip and RESET are off with ``tooltip`` and Reorient...
        is on, unless ``reorient_off`` says why it cannot be used. Else the other way round."""
        self._reorient_usable = bool(locked) and not reorient_off
        self._position_locked = bool(locked)
        self.orient_lock_tip = tooltip if locked else ""
        for tip in self._position_tips:
            tip.text = self.orient_lock_tip
        self._reorient_tip.text = reorient_off or (REORIENT_TIP if locked else REORIENT_OFF_TIP)
        self._apply_locks()

    def _apply_locks(self) -> None:
        self._apply_space_radios()
        free = self._controls_enabled and not self._position_locked
        for widget in (*self._flip_checks, self._reset_button):
            widget.configure(state="normal" if free else "disabled")
        self.set_subject_enabled(self._subject_enabled)
        self.reorient_button.configure(
            state="normal" if self._controls_enabled and self._reorient_usable else "disabled")

    def _apply_space_radios(self) -> None:
        """raw and scanner can be chosen only while the controls are on and the Space is not locked; no Space
        can while a NIfTI file is the image."""
        free = self._controls_enabled and not self._position_locked
        for value, radio in self._space_radios.items():
            usable = free and (value == "subject_ras" or not self._space_locked)
            radio.configure(state="normal" if usable else "disabled")

    def _bind_space_tip(self, locked: bool, text: str) -> None:
        tip = getattr(self, "_space_tip", None)
        if tip is None:
            self._space_tip = {"win": None, "after": None}
            for radio in self._space_radios.values():
                radio.bind("<Enter>", lambda e: self._show_space_tip(e), add="+")
                radio.bind("<Leave>", lambda e: self._hide_space_tip(), add="+")
        if not locked:
            self._hide_space_tip()

    def _show_space_tip(self, event) -> None:
        text = self.orient_lock_tip or self.space_lock_tip
        self._hide_space_tip()
        if not text:
            return
        try:
            win = tk.Toplevel(self)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 14}")
            tk.Label(win, text=text, background="#ffffe0", relief="solid", borderwidth=1, padx=4).pack()
            self._space_tip["win"] = win
        except tk.TclError:
            self._space_tip["win"] = None

    def _hide_space_tip(self) -> None:
        tip = getattr(self, "_space_tip", None)
        if tip and tip.get("win") is not None:
            try:
                tip["win"].destroy()
            except tk.TclError:
                pass
            tip["win"] = None

    def set_subject_enabled(self, enabled: bool) -> None:
        self._subject_enabled = bool(enabled)
        state = "readonly" if enabled and not self._position_locked else "disabled"
        self._subject_type_combo.configure(state=state)
        self._pose_primary_combo.configure(state=state)
        self._pose_secondary_combo.configure(state=state)

    def set_subject_values(self, subject_type: str, pose_primary: str, pose_secondary: str) -> None:
        if subject_type:
            self._subject_type_var.set(subject_type)
        if pose_primary:
            self._pose_primary_var.set(pose_primary)
        if pose_secondary:
            self._pose_secondary_var.set(pose_secondary)

    def set_controls_enabled(self, enabled: bool) -> None:
        self._controls_enabled = self._subject_enabled = bool(enabled)
        self._apply_locks()  # switching the controls on does not undo a lock
