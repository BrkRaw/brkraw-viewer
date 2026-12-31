"""The "Labels..." popup of an atlas layer in 3D: a checklist of labels with All / None and a search box."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable, Optional, Sequence, Set, Tuple

from brkraw_viewer.ui.assets import apply_window_icon


def filter_labels(items: Sequence[Tuple[int, str]], text: str) -> list:
    """Items whose number or name contains ``text`` (case-insensitive); all of them for empty text."""
    t = (text or "").strip().lower()
    if not t:
        return list(items)
    return [(v, n) for v, n in items if t in str(v) or t in n.lower()]


class LabelChecklist(tk.Toplevel):
    """``on_change(selected)``: the checked label values (None when every label is checked)."""

    def __init__(self, parent: tk.Misc, items: Sequence[Tuple[int, str]], selected: Optional[Iterable[int]],
                 on_change: Callable[[Optional[list]], None], title: str = "3D labels") -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.title(title)
        self.transient(parent.winfo_toplevel())
        self._items = [(int(v), str(n)) for v, n in items]
        self._on_change = on_change
        self._checked: Set[int] = {v for v, _ in self._items} if selected is None else {int(v) for v in selected}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 3))
        bar.columnconfigure(2, weight=1)
        self.all_button = ttk.Button(bar, text="All", width=5, command=self.select_all)
        self.all_button.grid(row=0, column=0)
        self.none_button = ttk.Button(bar, text="None", width=5, command=self.select_none)
        self.none_button.grid(row=0, column=1, padx=(3, 6))
        self.search_var = tk.StringVar(master=self, value="")
        self.search = ttk.Entry(bar, textvariable=self.search_var)
        self.search.grid(row=0, column=2, sticky="ew")
        self.search_var.trace_add("write", lambda *_a: self._fill())
        self.tree = ttk.Treeview(self, columns=("label", "name"), show="headings", height=12, selectmode="none")
        self.tree.heading("label", text="Label")
        self.tree.heading("name", text="Name")
        self.tree.column("label", width=60, stretch=False)
        self.tree.column("name", width=180)
        self.tree.grid(row=1, column=0, sticky="nsew", padx=6, pady=3)
        scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=3)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Button-1>", self._click)
        self._fill()

    @property
    def checked(self) -> list:
        return sorted(self._checked)

    def _mark(self, value: int) -> str:
        return "[x]" if value in self._checked else "[ ]"

    def _fill(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for v, n in filter_labels(self._items, self.search_var.get()):
            self.tree.insert("", tk.END, iid=str(v), values=(f"{self._mark(v)} {v}", n))

    def _click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid:
            self.toggle(int(iid))

    def toggle(self, value: int) -> None:
        if value in self._checked:
            self._checked.discard(value)
        else:
            self._checked.add(value)
        self._fill()
        self._emit()

    def select_all(self) -> None:
        self._checked = {v for v, _ in self._items}
        self._fill()
        self._emit()

    def select_none(self) -> None:
        self._checked = set()
        self._fill()
        self._emit()

    def _emit(self) -> None:
        everything = self._checked == {v for v, _ in self._items}
        self._on_change(None if everything else sorted(self._checked))
