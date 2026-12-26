"""Y-axis control for plot windows: Auto (fit data and band) or manual min/max entries."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Tuple


def parse_range(lo: str, hi: str) -> Optional[Tuple[float, float]]:
    """(min, max) from two entry texts, or None when either is not a finite number or min >= max."""
    try:
        a, b = float(str(lo).strip()), float(str(hi).strip())
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(a) and math.isfinite(b)) or a >= b:
        return None
    return a, b


class YRangeControl(ttk.Frame):
    """Auto / Manual radio plus min and max entries; Apply or Enter commits, bad input is refused.

    With ``manual_fields_only`` a host that lays the controls out with ``wrap`` shows the two entries, "to" and
    Apply only while Manual is chosen.
    """

    def __init__(self, parent: tk.Misc, on_change: Callable[[], None], *, manual_fields_only: bool = False) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self._manual_fields_only = manual_fields_only
        self._ylim: Optional[Tuple[float, float]] = None
        self.mode_var = tk.StringVar(master=self, value="auto")
        self.min_var = tk.StringVar(master=self, value="")
        self.max_var = tk.StringVar(master=self, value="")
        self.message_var = tk.StringVar(master=self, value="")
        ttk.Label(self, text="Y axis:").pack(side=tk.LEFT, padx=(0, 4))
        self.auto_radio = ttk.Radiobutton(self, text="Auto", value="auto", variable=self.mode_var, command=self._auto)
        self.auto_radio.pack(side=tk.LEFT)
        self.manual_radio = ttk.Radiobutton(self, text="Manual", value="manual", variable=self.mode_var, command=self.apply)
        self.manual_radio.pack(side=tk.LEFT, padx=(0, 4))
        self.min_entry = ttk.Entry(self, textvariable=self.min_var, width=9)
        self.min_entry.pack(side=tk.LEFT)
        ttk.Label(self, text="to").pack(side=tk.LEFT, padx=2)
        self.max_entry = ttk.Entry(self, textvariable=self.max_var, width=9)
        self.max_entry.pack(side=tk.LEFT)
        self.apply_button = ttk.Button(self, text="Apply", command=self.apply, width=6)
        self.apply_button.pack(side=tk.LEFT, padx=4)
        ttk.Label(self, textvariable=self.message_var, foreground="#b00020").pack(side=tk.LEFT)
        for entry in (self.min_entry, self.max_entry):
            entry.bind("<Return>", lambda _e: self.apply())
        # (widget, gap left, gap right) in order, for wrap()
        gaps = ((0, 4), (0, 0), (0, 4), (0, 0), (2, 2), (0, 0), (4, 4), (0, 0))
        self._flow = [(w, left, right) for w, (left, right) in zip(self.winfo_children(), gaps)]

    def _shown_groups(self) -> list:
        """The shown parts of "Y axis: Auto Manual", "min to max", Apply and the message."""
        groups = [self._flow[0:3], self._flow[3:6], self._flow[6:7], self._flow[7:]]
        if self._manual_fields_only and self.mode_var.get() != "manual":
            groups[1:3] = [[], []]
        if not self.message_var.get():
            groups[3] = []
        return groups

    def _shown_flow(self) -> list:
        return [item for group in self._shown_groups() for item in group]

    def one_line_width(self) -> int:
        return sum(w.winfo_reqwidth() + left + right for w, left, right in self._shown_flow())

    def wrap(self, width: int) -> int:
        """Lay the controls out in as many lines as ``width`` px needs (replaces the one-line packing).

        "Y axis: Auto Manual" and "min to max" stay together where a line holds them. Returns the height."""
        rows: list = [[]]
        x = 0
        for group in self._shown_groups():
            need = sum(left + w.winfo_reqwidth() + right for w, left, right in group)
            for part in [group] if need <= width else [[item] for item in group]:
                need = sum(left + w.winfo_reqwidth() + right for w, left, right in part)
                if rows[-1] and x + need > width:
                    rows.append([])
                    x = 0
                for widget, left, right in part:
                    rows[-1].append((widget, x + left))
                    x += left + widget.winfo_reqwidth() + right
        for widget, _left, _right in self._flow:
            widget.pack_forget()
            widget.place_forget()
        y = widest = 0
        for row in rows:
            height = max(widget.winfo_reqheight() for widget, _x in row) + 2
            for widget, left in row:
                widget.place(x=left, y=y + height // 2, anchor="w")
                widest = max(widest, left + widget.winfo_reqwidth())
            y += height
        self.configure(width=widest, height=y)
        return y

    @property
    def ylim(self) -> Optional[Tuple[float, float]]:
        """None for Auto, else the applied (min, max)."""
        return self._ylim

    def _auto(self) -> None:
        self._ylim = None
        self.message_var.set("")
        self._on_change()

    def set_auto(self) -> None:
        self.mode_var.set("auto")
        self._auto()

    def set_manual(self, lo, hi) -> bool:
        """Fill the entries and apply (what typing then pressing Apply does)."""
        self.min_var.set(str(lo))
        self.max_var.set(str(hi))
        return self.apply()

    def apply(self) -> bool:
        parsed = parse_range(self.min_var.get(), self.max_var.get())
        if parsed is None:
            self.message_var.set("Invalid range")
            return False
        self.message_var.set("")
        self.mode_var.set("manual")
        self._ylim = parsed
        self._on_change()
        return True


def _fmt_limit(v: float) -> str:
    return f"{v:.6g}"


class YRangeColumn(ttk.Frame):
    """Compact Y-axis control for a side column: an Auto / Manual combobox over min and max fields.

    Same page API as ``YRangeControl`` (``ylim``, ``set_auto``, ``set_manual``, ``apply``, ``mode_var``,
    ``min_var``, ``max_var``, ``message_var``) but no Apply button. Auto: the fields are disabled and show the
    range in use (``set_in_use``). Manual: the fields are enabled and start with that range; Return and focus out
    apply; a wrong range is marked and not applied.
    """

    def __init__(self, parent: tk.Misc, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self._ylim: Optional[Tuple[float, float]] = None
        self._in_use: Optional[Tuple[float, float]] = None
        self.mode_var = tk.StringVar(master=self, value="auto")
        self.min_var = tk.StringVar(master=self, value="")
        self.max_var = tk.StringVar(master=self, value="")
        self.message_var = tk.StringVar(master=self, value="")
        self._choice = tk.StringVar(master=self, value="Auto")
        try:
            ttk.Style(self).configure("YBad.TEntry", foreground="#b00020", fieldbackground="#fde8ea")
        except tk.TclError:
            pass
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text="Y axis").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.combo = ttk.Combobox(
            self, textvariable=self._choice, values=("Auto", "Manual"), state="readonly", width=7
        )
        self.combo.grid(row=0, column=1, columnspan=2, sticky="ew")
        self.combo.bind("<<ComboboxSelected>>", self._chosen)
        fields = ttk.Frame(self)
        fields.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(3, 0))
        fields.columnconfigure(0, weight=1)
        fields.columnconfigure(2, weight=1)
        self.min_entry = ttk.Entry(fields, textvariable=self.min_var, width=6, justify="right")
        self.min_entry.grid(row=0, column=0, sticky="ew")
        ttk.Label(fields, text="-").grid(row=0, column=1, padx=3)
        self.max_entry = ttk.Entry(fields, textvariable=self.max_var, width=6, justify="right")
        self.max_entry.grid(row=0, column=2, sticky="ew")
        for entry in (self.min_entry, self.max_entry):
            entry.bind("<Return>", lambda _e: self._commit())
            entry.bind("<FocusOut>", lambda _e: self._commit())
        self._sync()

    @property
    def ylim(self) -> Optional[Tuple[float, float]]:
        """None for Auto, else the applied (min, max)."""
        return self._ylim

    # ----- state -----

    def _manual(self) -> bool:
        return self.mode_var.get() == "manual"

    def _sync(self) -> None:
        state = "normal" if self._manual() else "disabled"
        self.min_entry.configure(state=state)
        self.max_entry.configure(state=state)
        self._choice.set("Manual" if self._manual() else "Auto")
        if not self._manual():
            self._show_in_use()

    def _show_in_use(self) -> None:
        if self._in_use is None:
            self.min_var.set("")
            self.max_var.set("")
        else:
            self.min_var.set(_fmt_limit(self._in_use[0]))
            self.max_var.set(_fmt_limit(self._in_use[1]))

    def _mark(self, bad: bool) -> None:
        style = "YBad.TEntry" if bad else "TEntry"
        for entry in (self.min_entry, self.max_entry):
            entry.configure(style=style)

    def set_in_use(self, lim: Optional[Tuple[float, float]]) -> None:
        """The range the plot uses now (shown while Auto; the start of Manual)."""
        self._in_use = None if lim is None else (float(lim[0]), float(lim[1]))
        if not self._manual():
            self._show_in_use()

    # ----- actions -----

    def _chosen(self, _e=None) -> None:
        if self._choice.get() == "Manual":
            self.mode_var.set("manual")
            self._sync()
            if self._in_use is not None:
                self._show_in_use()
                self.apply()
        else:
            self._auto()

    def _auto(self) -> None:
        self.mode_var.set("auto")
        self._ylim = None
        self.message_var.set("")
        self._mark(False)
        self._sync()
        self._on_change()

    def set_auto(self) -> None:
        self._auto()

    def set_manual(self, lo, hi) -> bool:
        """Switch to Manual with these limits (what typing them and pressing Return does)."""
        self.mode_var.set("manual")
        self._sync()
        self.min_var.set(str(lo))
        self.max_var.set(str(hi))
        return self.apply()

    def _commit(self) -> None:
        if not self._manual():
            return
        parsed = parse_range(self.min_var.get(), self.max_var.get())
        if parsed is not None and parsed == self._ylim:
            return  # focus out without a change
        self.apply()

    def apply(self) -> bool:
        parsed = parse_range(self.min_var.get(), self.max_var.get())
        if parsed is None:
            if self._manual():
                self.message_var.set("Invalid range")
                self._mark(True)
            return False
        self.message_var.set("")
        self._mark(False)
        if not self._manual():
            self.mode_var.set("manual")
            self._sync()
        self._ylim = parsed
        self._on_change()
        return True
