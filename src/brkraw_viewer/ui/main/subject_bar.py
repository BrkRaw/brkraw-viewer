from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Optional

from ..sharedtypes import Command
from brkraw_viewer.ui.components.column_fit import style_font
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_check
from brkraw_viewer.ui.windows.hook_options import refresh_open_dialog, show_hook_options

NO_HOOK_NAME = "none"
HOOK_GAP_PX = 24
HOOK_SLOT_CHARS = 24
MIN_CHARS = 8  # the Hook name slot and the three entries give way down to this many characters
_END_GAP_PX = 6  # kept before Study Info when the bar is full
_GRAY = "#8a8a8a"


class SubjectBar(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        study_id_var: tk.StringVar,
        subject_id_var: tk.StringVar,
        study_date_var: tk.StringVar,
        on_open_study_info: Command,
        callbacks: Any = None,
    ) -> None:
        super().__init__(master, padding=(10, 0, 10, 8))
        self._callbacks = callbacks
        self._hook_name_var = tk.StringVar(master=self, value=NO_HOOK_NAME)
        self._hook_enabled_var = tk.BooleanVar(master=self, value=False)
        self._hook_args: Optional[dict] = None

        ttk.Label(
            self, 
            text="Study ID"
        ).pack(side="left")
        study_id_entry = ttk.Entry(
            self, 
            textvariable=study_id_var, 
            width=14, 
            state="readonly"
        )
        study_id_entry.pack(side="left", padx=(6, 12))

        ttk.Label(
            self, 
            text="Subject ID"
        ).pack(side="left")
        subject_id_entry = ttk.Entry(
            self, 
            textvariable=subject_id_var, 
            width=14, 
            state="readonly"
        )
        subject_id_entry.pack(side="left", padx=(6, 12))

        ttk.Label(
            self, 
            text="Study Date"
        ).pack(side="left")
        study_date_entry = ttk.Entry(
            self, 
            textvariable=study_date_var, 
            width=18, 
            state="readonly"
        )
        study_date_entry.pack(side="left", padx=(6, 12))

        # One hook state for the scan, shared with the Convert tab: Hook [name] [play] [gear]
        self.hook_separator = ttk.Separator(self, orient="vertical")
        self.hook_separator.pack(side="left", fill="y", padx=(HOOK_GAP_PX, HOOK_GAP_PX))
        self.hook_frame = ttk.Frame(self)
        self.hook_frame.pack(side="left")
        ttk.Label(self.hook_frame, text="Hook").pack(side="left")
        self._hook_display_var = tk.StringVar(master=self, value=NO_HOOK_NAME)
        # Fixed-width slot, sized like the future hook dropdown (ttk.Combobox, 24 chars).
        self._hook_slot = ttk.Frame(self.hook_frame)
        self._hook_slot.pack(side="left", padx=(6, 6))
        self._hook_name_label = tk.Label(
            self._hook_slot, textvariable=self._hook_display_var, fg=_GRAY, anchor="w", padx=0
        )
        sizer = ttk.Combobox(self._hook_slot, width=HOOK_SLOT_CHARS)
        self._hook_slot_width = max(int(sizer.winfo_reqwidth()), 1)
        sizer.destroy()
        self._hook_slot.configure(width=self._hook_slot_width, height=max(self._hook_name_label.winfo_reqheight(), 1))
        self._hook_slot.pack_propagate(False)
        self._hook_name_label.pack(side="left", fill="both", expand=True)
        self._hook_tip: Optional[tk.Toplevel] = None
        self._hook_name_label.bind("<Enter>", self._show_hook_tip, add="+")
        self._hook_name_label.bind("<Leave>", self._hide_hook_tip, add="+")
        self._hook_name_fg = str(self._hook_name_label.cget("fg"))
        self._hook_name_label.configure(fg=_GRAY)
        self._hook_check = icon_check(
            self.hook_frame,
            "play",
            "Apply hook",
            variable=self._hook_enabled_var,
            command=lambda: self._on_hook_toggle(self._callbacks),
            state="disabled",
        )
        self._hook_check.pack(side="left")
        self._hook_options_button = icon_button(
            self.hook_frame, "gear", "Hook Options", self._show_gear_menu
        )
        self._hook_options_button.pack(side="left", padx=(4, 0))

        # Extensions menu: right of the Hook controls; each pick opens the extension in its own window.
        self._extensions: Any = None
        self.extensions_button = ttk.Menubutton(self, text="Extensions", direction="below")
        self.extensions_button.pack(side="left", padx=(HOOK_GAP_PX, 0))
        self.extensions_menu = tk.Menu(self.extensions_button, tearoff=False, postcommand=self.refresh_extensions_menu)
        self.extensions_button.configure(menu=self.extensions_menu)

        self.study_info_button = ttk.Button(
            self,
            text="Study Info",
            command=on_open_study_info
        )
        self.study_info_button.pack(side="right", padx=(_END_GAP_PX, 0))  # moves nothing while there is room

        # What gives way in a narrow window: (entry, its variable, its full width in characters, its tooltip)
        self._entries = [
            (entry, var, int(str(entry.cget("width"))), Tooltip(entry, ""))
            for entry, var in (
                (study_id_entry, study_id_var),
                (subject_id_entry, subject_id_var),
                (study_date_entry, study_date_var),
            )
        ]
        self._hook_slot_full = self._hook_slot_width
        self._arranged_for = (0, 0)  # (width of the bar, width its parts ask for)
        for _entry, var, _chars, _tip in self._entries:
            var.trace_add("write", lambda *_args: self._update_entry_tips())
        self.bind("<Configure>", self._on_configure, add="+")

    # ---- room in the bar ------------------------------------------------------------------

    def _pad_x(self, widget: tk.Misc) -> int:
        value = widget.pack_info().get("padx", 0)  # type: ignore[attr-defined]
        parts = value if isinstance(value, tuple) else self.tk.splitlist(str(value))
        pixels = [self.winfo_pixels(str(part)) for part in parts]
        return sum(pixels) * (2 if len(pixels) == 1 else 1)

    def _char_px(self, entry: ttk.Entry) -> int:
        return max(style_font(entry, "TEntry", "TkTextFont").measure("0"), 1)

    def _slot_floor(self) -> int:
        font = tkfont.Font(root=self, font=self._hook_name_label.cget("font"))
        return min(font.measure("0" * MIN_CHARS) + 2, self._hook_slot_full)

    def _needed_width(self, slot: int, chars: list) -> int:
        """Width of the bar with a Hook name slot of ``slot`` px and entries of ``chars`` characters."""
        entries = {str(e[0]): (e[0], n) for e, n in zip(self._entries, chars)}
        total = 2 * 10  # the frame's own padding
        for widget in self.pack_slaves():
            total += self._pad_x(widget)
            if widget is self.hook_frame:
                for child in self.hook_frame.pack_slaves():
                    total += self._pad_x(child)
                    total += slot if child is self._hook_slot else child.winfo_reqwidth()
                continue
            total += widget.winfo_reqwidth()
            if str(widget) in entries:
                entry, wanted = entries[str(widget)]
                total += (wanted - int(str(entry.cget("width")))) * self._char_px(entry)
        return total

    def min_width(self) -> int:
        """Narrowest width at which every button of the bar is whole."""
        return self._needed_width(self._slot_floor(), [min(MIN_CHARS, e[2]) for e in self._entries])

    def _on_configure(self, event: Any) -> None:
        width = int(event.width)
        asked = self._needed_width(self._hook_slot_full, [e[2] for e in self._entries])  # changes with the fonts
        if (width, asked) != self._arranged_for:  # one change of width, at most one new layout
            self._arranged_for = (width, asked)
            self._arrange(width)

    def _arrange(self, width: int) -> None:
        """Give way for ``width`` px: the empty room, then the Hook name slot, then the entries."""
        chars = [e[2] for e in self._entries]
        over = self._needed_width(self._hook_slot_full, chars) - width
        slot = max(self._hook_slot_full - max(over, 0), self._slot_floor())
        over -= self._hook_slot_full - slot
        while over > 0:
            widest = max(range(len(chars)), key=lambda i: chars[i])
            if chars[widest] <= MIN_CHARS:
                break
            chars[widest] -= 1
            over -= self._char_px(self._entries[widest][0])
        for (entry, _var, _full, _tip), wanted in zip(self._entries, chars):
            if int(str(entry.cget("width"))) != wanted:
                entry.configure(width=wanted)
                entry.xview_moveto(0)
        if slot != self._hook_slot_width:
            self._hook_slot_width = slot
            self._hook_slot.configure(width=slot)
            self._hook_display_var.set(self._fit_hook_name(self._hook_name_var.get()))
            self._hide_hook_tip()
        self._update_entry_tips()

    def _update_entry_tips(self) -> None:
        """An entry that cuts its text has the whole text as its tooltip."""
        try:
            for entry, var, _full, tip in self._entries:
                text = str(var.get())
                room = int(str(entry.cget("width"))) * self._char_px(entry)
                tip.text = text if style_font(entry, "TEntry", "TkTextFont").measure(text) > room else ""
        except tk.TclError:
            pass  # the bar is being closed

    # ---- extensions menu ------------------------------------------------------------------

    def bind_extensions(self, manager: Any) -> None:
        """Attach the ExtensionWindows manager that the menu lists and opens."""
        self._extensions = manager
        self.refresh_extensions_menu()

    def refresh_extensions_menu(self) -> None:
        menu = self.extensions_menu
        menu.delete(0, "end")
        manager = self._extensions
        names = manager.names() if manager is not None else []
        disabled = set(manager.disabled_entries()) if manager is not None else set()
        if not names:
            menu.add_command(label="No extensions installed", state="disabled")
        for name in names:
            label = name + (" (open)" if name in manager.open_names() else "")
            menu.add_command(
                label=label,
                state="disabled" if name in disabled else "normal",
                command=lambda n=name: manager.open(n),
            )
        menu.add_separator()
        if manager is not None:
            menu.add_command(label="Install extensions...", command=manager.open_manager)
            menu.add_command(label="Reload", command=manager.reload)

    # ---- hook controls (one state shared with the Convert tab) ----------------------------

    def _fit_hook_name(self, name: str) -> str:
        """Cut name with an ellipsis so it fits the fixed slot."""
        try:
            font = tkfont.Font(font=self._hook_name_label.cget("font"))
            avail = self._hook_slot_width - 2
            if font.measure(name) <= avail:
                return name
            text = name
            while text and font.measure(text + "\u2026") > avail:
                text = text[:-1]
            return text + "\u2026"
        except Exception:
            return name

    def _show_hook_tip(self, _event: Any = None) -> None:
        self._hide_hook_tip()
        name = (self._hook_name_var.get() or "").strip()
        if not name or self._hook_display_var.get() == name:
            return
        try:
            tip = tk.Toplevel(self)
            tip.wm_overrideredirect(True)
            lbl = self._hook_name_label
            tip.wm_geometry(f"+{lbl.winfo_rootx()}+{lbl.winfo_rooty() + lbl.winfo_height() + 2}")
            tk.Label(tip, text=name, background="#ffffe0", relief="solid", borderwidth=1, padx=4).pack()
            self._hook_tip = tip
        except Exception:
            self._hook_tip = None

    def _hide_hook_tip(self, _event: Any = None) -> None:
        tip = self._hook_tip
        self._hook_tip = None
        if tip is not None:
            try:
                tip.destroy()
            except Exception:
                pass

    def _on_hook_toggle(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_hook_toggle", None)
        if callable(handler):
            handler(self._hook_enabled_var.get(), self._current_hook_name())

    def _current_hook_name(self) -> str:
        name = (self._hook_name_var.get() or "").strip()
        return "" if name == NO_HOOK_NAME else name

    def _show_gear_menu(self) -> None:
        has_hook = bool(self._current_hook_name())
        menu = tk.Menu(self, tearoff=0)
        self._gear_menu = menu
        menu.add_command(
            label="Hook options...",
            command=lambda: self._open_hook_options(self._callbacks),
            state="normal" if has_hook else "disabled",
        )
        menu.add_command(label="Install hooks...", command=self._install_hooks)
        btn = self._hook_options_button
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())
        finally:
            menu.grab_release()

    def _install_hooks(self) -> None:
        from brkraw_viewer.ui.windows.plugin_manager import open_plugin_manager

        open_plugin_manager(self, on_changed=lambda _a, _m: None, kinds=["hook"])

    def _open_hook_options(self, callbacks) -> None:
        hook_name = (self._hook_name_var.get() or "").strip()

        def _apply(values: dict) -> None:
            handler = getattr(callbacks, "on_hook_options_apply", None)
            if callable(handler):
                handler(hook_name, values)
                return
            fallback = getattr(callbacks, "on_viewer_hook_args_change", None)
            if callable(fallback):
                fallback(values)

        show_hook_options(self, self, hook_name=hook_name, hook_args=self._hook_args, on_apply=_apply)

    def set_hook_state(self, hook_name: str, enabled: bool, *, allow_toggle: bool = True) -> None:
        has_hook = bool(hook_name and hook_name != "None" and hook_name != NO_HOOK_NAME)
        shown = hook_name if has_hook else NO_HOOK_NAME
        self._hook_name_var.set(shown)
        self._hook_display_var.set(self._fit_hook_name(shown))
        self._hide_hook_tip()
        self._hook_enabled_var.set(bool(enabled) if has_hook else False)
        state = "normal" if allow_toggle and has_hook else "disabled"
        try:
            self._hook_name_label.configure(fg=self._hook_name_fg if has_hook else _GRAY)
        except Exception:
            pass
        for widget in (self._hook_check,):
            try:
                widget.configure(state=state)
            except Exception:
                pass

    def set_hook_args(self, hook_args: Optional[dict]) -> None:
        self._hook_args = dict(hook_args) if isinstance(hook_args, dict) else None
        # an open Hook Options window shows what was applied, also when it was applied elsewhere
        refresh_open_dialog(self, (self._hook_name_var.get() or "").strip(), self._hook_args)
