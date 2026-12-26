"""The choice among several datasets open in ParaVision."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Sequence

from brkraw_viewer.ui.components.column_fit import attach_xscroll, content_widths, cut_text_at, fit_columns
from brkraw_viewer.ui.components.tooltip import CellTip

COLUMNS = ("study", "scan", "reco")


class PvSessionWindow:
    """Study, scan and reco per row; double click, Return or Open loads, Esc or Cancel closes."""

    def __init__(self, parent: tk.Misc, datasets: Sequence[Any], on_open: Callable[[Any], None]) -> None:
        self._datasets = list(datasets)
        self._on_open = on_open
        self.window = tk.Toplevel(parent)
        from brkraw_viewer.ui.assets import apply_window_icon

        apply_window_icon(self.window)
        self.window.title("ParaVision session")
        self.window.transient(parent)  # type: ignore[call-overload]

        buttons = ttk.Frame(self.window, padding=(10, 0, 10, 10))
        buttons.pack(side="bottom", fill="x")  # packed first: a small window shrinks the list, not these
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.destroy)
        self.cancel_button.pack(side="right")
        self.open_button = ttk.Button(buttons, text="Open", command=self.open_selected)
        self.open_button.pack(side="right", padx=(0, 6))

        frame = ttk.Frame(self.window, padding=(10, 10, 10, 8))
        frame.pack(side="top", fill="both", expand=True)
        self.tree = ttk.Treeview(
            frame, columns=COLUMNS, show="headings", selectmode="browse",
            height=min(max(len(self._datasets), 4), 12),
        )
        for column, title in zip(COLUMNS, ("Study", "Scan", "Reco")):
            self.tree.heading(column, text=title, anchor="w")
        for index, dataset in enumerate(self._datasets):
            self.tree.insert("", "end", iid=str(index), values=(dataset.path, dataset.scan_id, dataset.reco_id))
        widths = content_widths(self.tree)
        for column in COLUMNS:
            self.tree.column(column, width=min(widths[column], 420), stretch=column == "study")
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        attach_xscroll(self.tree)
        self.tip = CellTip(self.tree, lambda x, y: cut_text_at(self.tree, x, y), wraplength=600)
        self.tree.bind("<Configure>", lambda _e: fit_columns(self.tree, "study", keep_content=True), add="+")

        self.tree.bind("<Double-1>", self._double_click)
        for sequence in ("<Return>", "<KP_Enter>"):
            self.window.bind(sequence, lambda _e: self.open_selected())
        self.window.bind("<Escape>", lambda _e: self.destroy())
        if self._datasets:
            self.tree.selection_set("0")
            self.tree.focus("0")
        self.tree.focus_set()

    def _double_click(self, event: Any) -> None:
        row = self.tree.identify_row(event.y)  # empty on the heading and below the last row
        if row:
            self.tree.selection_set(row)
            self.open_selected()

    def open_selected(self) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        dataset = self._datasets[int(selected[0])]
        self.destroy()
        self._on_open(dataset)

    def winfo_exists(self) -> bool:
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def destroy(self) -> None:
        if self.winfo_exists():
            self.window.destroy()
