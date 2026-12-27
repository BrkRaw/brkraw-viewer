"""The line above the status bar: what an opening says about the kept work of the study."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Optional

from brkraw_viewer.ui.components.icon_button import Command
from brkraw_viewer.ui.components.tooltip import Tooltip

_CUT = "..."


class WorkBar(ttk.Frame):
    """A note that stays until it is closed, with "Start fresh" and "Earlier work...". Packs itself above the
    status bar of its master (``master.status``) while it has something to say, and takes no room otherwise."""

    def __init__(self, master: tk.Misc, *, on_start_fresh: Optional[Command] = None,
                 on_earlier: Optional[Command] = None) -> None:
        super().__init__(master, padding=(0, 2, 10, 2))
        self.text = ""
        self.columnconfigure(0, weight=1)
        # a width of one character: the note never makes the window wider, it is cut to what there is
        self.label = ttk.Label(self, anchor="w", width=1, padding=(8, 2))
        self.label.grid(row=0, column=0, sticky="ew")
        self.label.bind("<Configure>", lambda _e: self._fit(), add="+")
        self.tip = Tooltip(self.label, "")
        self.fresh_button = ttk.Button(self, text="Start fresh", command=on_start_fresh or "")
        self.fresh_button.grid(row=0, column=1, padx=(6, 0))
        self.fresh_tip = Tooltip(self.fresh_button, "")
        self.earlier_button = ttk.Button(self, text="Earlier work...", command=on_earlier or "")
        self.earlier_button.grid(row=0, column=2, padx=(6, 0))
        self.close_button = ttk.Button(self, text="\u00d7", width=2, command=lambda: self.show(""))
        self.close_button.grid(row=0, column=3, padx=(6, 0))

    def show(self, text: str, *, fresh: Optional[str] = None, earlier: bool = False) -> None:
        self.text = text
        if not text:
            self.tip.text = ""
            self.pack_forget()
            return
        if fresh is None:
            self.fresh_button.grid_remove()
        else:
            self.fresh_button.grid()
        self.set_fresh(fresh or "")
        if earlier:
            self.earlier_button.grid()
        else:
            self.earlier_button.grid_remove()
        self.pack(side="bottom", fill="x", after=self.master.status)  # type: ignore[attr-defined]
        self._fit()

    def set_fresh(self, why: str) -> None:
        """Enable "Start fresh", or disable it with ``why`` as its tooltip. The bar is not shown by this."""
        self.fresh_button.state(["disabled"] if why else ["!disabled"])
        self.fresh_tip.text = why

    def _fit(self) -> None:
        """Cut a long note to the width of its label; the whole note is then the tooltip."""
        text = self.text
        room = self.label.winfo_width() - 20  # the padding of the label
        font = tkfont.nametofont("TkDefaultFont")
        if room > 0 and font.measure(text) > room:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                if font.measure(text[:middle] + _CUT) <= room:
                    low = middle
                else:
                    high = middle - 1
            text = text[:low] + _CUT
        self.label.configure(text=text)
        self.tip.text = "" if text == self.text else self.text
