"""File navigator of the NIfTI mode (spec section I): a tree of a folder's NIfTI files in place of the scan tree.

Columns Name (tree column), Dims, Frames come from the headers only. The tree, scroll bars, column width
saving and the Status panel are the parts of the scan tree (``sidebar.py``, ``status_panel.py``).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Mapping, Optional, Sequence

from brkraw_viewer.core.niftiinfo import TreeNode

from .deferred_open import DeferredOpen
from .sidebar import Sidebar
from .status_panel import StatusPanel

COLUMNS: dict[str, tuple[str, int, str]] = {
    "dims": ("Dims", 100, "w"),
    "frames": ("Frames", 56, "e"),
    "voxel": ("Voxel", 110, "w"),
    "tr": ("TR", 56, "e"),
}
DEFAULT_COLUMNS = ("dims",)
OPTIONAL_COLUMNS = ("frames", "voxel", "tr")
DEFAULT_OPTIONAL = ("frames",)
NAME_WIDTH = 190

MENU_LABELS = ("Open", "Add as image layer", "Add as label layer", "Use as underlay")


class NiftiNavigator(ttk.Frame):
    """Folder tree of NIfTI files; selecting a file calls ``on_select(path)``."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_select: Callable[[str], None],
        on_open: Optional[Callable[[str], None]] = None,
        on_add_image: Optional[Callable[[str], None]] = None,
        on_add_label: Optional[Callable[[str], None]] = None,
        on_use_underlay: Optional[Callable[[str], None]] = None,
        get_prefs: Optional[Callable[[], Mapping[str, Any]]] = None,
        on_prefs_change: Optional[Callable[[dict], None]] = None,
    ) -> None:
        super().__init__(master, padding=(0, 0, 8, 0))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._on_select = on_select
        self._on_prefs_change = on_prefs_change
        self._handlers = (on_open or on_select, on_add_image, on_add_label, on_use_underlay)
        self._files: dict[str, str] = {}  # iid -> path of a file row
        self._known_sel: tuple[str, ...] = ()
        self.root_path = ""
        prefs: Mapping[str, Any] = {}
        if callable(get_prefs):
            try:
                prefs = dict(get_prefs() or {})
            except Exception:
                prefs = {}
        widths = prefs.get("widths", {}) if isinstance(prefs.get("widths"), dict) else {}
        self._widths = {str(k): int(v) for k, v in widths.items()
                        if (k in COLUMNS or k == "name") and isinstance(v, (int, float)) and int(v) > 10}

        box = ttk.Frame(self)
        box.grid(row=0, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        cols = prefs.get("columns")
        if isinstance(cols, list):
            self._shown_optional = [c for c in OPTIONAL_COLUMNS if c in cols]
        else:
            self._shown_optional = list(DEFAULT_OPTIONAL)
        self.tree = ttk.Treeview(box, columns=tuple(COLUMNS), show="tree headings", selectmode="browse", height=14)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb_y = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        sb_y.grid(row=0, column=1, sticky="ns")
        sb_x = ttk.Scrollbar(box, orient="horizontal", command=self.tree.xview)
        sb_x.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=Sidebar._auto(sb_y), xscrollcommand=Sidebar._auto(sb_x))
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.column("#0", width=self._widths.get("name", NAME_WIDTH), minwidth=60, anchor="w", stretch=True)
        for key, (title, width, anchor) in COLUMNS.items():
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=self._widths.get(key, width), minwidth=30, anchor=anchor, stretch=False)
        self._apply_columns()
        self._opener = DeferredOpen(self.tree)
        self.tree.bind("<<TreeviewSelect>>", self._handle_select)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<ButtonRelease-1>", self._on_release, add="+")

        self.menu = tk.Menu(self, tearoff=False)
        for i, label in enumerate(MENU_LABELS):
            self.menu.add_command(label=label, command=lambda k=i: self._invoke(k))
        self._target: Optional[str] = None
        self._col_vars: dict[str, tk.BooleanVar] = {}
        self._col_menu = tk.Menu(self, tearoff=False)
        for key in OPTIONAL_COLUMNS:
            var = tk.BooleanVar(master=self, value=key in self._shown_optional)
            self._col_vars[key] = var
            self._col_menu.add_checkbutton(
                label=COLUMNS[key][0], variable=var, command=lambda k=key: self.set_column_shown(k, self._col_vars[k].get()))

        self.status_panel = StatusPanel(self)
        self.status_panel.grid(row=1, column=0, sticky="ew")

    # -- content
    def set_tree(self, root: TreeNode, select: Optional[str] = None) -> None:
        """Replace the rows with the tree of ``root``; ``select`` (a file path) is selected without a callback."""
        self._opener.cancel()
        self.tree.delete(*self.tree.get_children(""))
        self._files = {}
        self._known_sel = ()
        self.root_path = str(root.path)
        counter = [0]

        def add(parent: str, node: TreeNode) -> None:
            for ch in node.children:
                counter[0] += 1
                iid = f"n{counter[0]}"
                if ch.info is None and not ch.error:
                    self.tree.insert(parent, "end", iid=iid, text=ch.name, values=("",) * len(COLUMNS), open=True)
                    add(iid, ch)
                else:
                    dims = ch.info.dims_text if ch.info is not None else "-"
                    frames = str(ch.info.frames) if ch.info is not None else "-"
                    voxel = ch.info.voxel_text if ch.info is not None else "-"
                    tr = "-"
                    if ch.info is not None and ch.info.tr is not None:
                        tr = f"{ch.info.tr:.4g}"
                    self.tree.insert(parent, "end", iid=iid, text=ch.name, values=(dims, frames, voxel, tr))
                    self._files[iid] = ch.path

        add("", root)
        if select:
            self.select_path(select, notify=False)

    def file_paths(self) -> list[str]:
        return list(self._files.values())

    def iid_of(self, path: str) -> Optional[str]:
        for iid, p in self._files.items():
            if p == str(path):
                return iid
        return None

    def select_path(self, path: str, *, notify: bool = True) -> None:
        iid = self.iid_of(path)
        if iid is None:
            return
        if not notify:
            self._opener.cancel()
            self._known_sel = (iid,)
        self.tree.selection_set(iid)
        self.tree.see(iid)

    def selected_path(self) -> Optional[str]:
        sel = self.tree.selection()
        return self._files.get(sel[0]) if sel else None

    def set_status_rows(self, rows: Sequence[Any]) -> None:
        self.status_panel.set_rows(rows)

    def column_widths(self) -> dict[str, int]:
        out = {"name": int(self.tree.column("#0", "width"))}
        for key in COLUMNS:
            out[key] = int(self.tree.column(key, "width"))
        return out

    def _apply_columns(self) -> None:
        self.tree.configure(displaycolumns=list(DEFAULT_COLUMNS) + list(self._shown_optional))

    def shown_columns(self) -> list[str]:
        return list(DEFAULT_COLUMNS) + list(self._shown_optional)

    def set_column_shown(self, key: str, shown: bool) -> None:
        """Show or hide an optional column and save the choice."""
        if key not in OPTIONAL_COLUMNS:
            return
        if shown and key not in self._shown_optional:
            self._shown_optional.append(key)
        elif not shown and key in self._shown_optional:
            self._shown_optional.remove(key)
        self._shown_optional = [c for c in OPTIONAL_COLUMNS if c in self._shown_optional]
        self._col_vars[key].set(key in self._shown_optional)
        self._apply_columns()
        if callable(self._on_prefs_change):
            try:
                self._on_prefs_change(self.prefs())
            except Exception:
                pass

    def prefs(self) -> dict:
        return {"columns": list(self._shown_optional), "widths": self.column_widths()}

    # -- events
    def _handle_select(self, _evt: object) -> None:
        sel = tuple(self.tree.selection())
        if not sel or sel == self._known_sel:
            return
        self._known_sel = sel
        path = self._files.get(sel[0])
        if not path:  # a folder row: nothing to open, and no older file either
            self._opener.cancel()
            return
        self.tree.focus(sel[0])
        self._opener.request(lambda: self._on_select(path), "file")

    def _on_release(self, event: Any) -> None:
        if self.tree.identify_region(event.x, event.y) == "separator" and callable(self._on_prefs_change):
            try:
                self._on_prefs_change(self.prefs())
            except Exception:
                pass

    def _invoke(self, k: int) -> None:
        handler = self._handlers[k]
        self._opener.flush()
        if self._target and callable(handler):
            handler(self._target)

    def _on_right_click(self, event: Any) -> Optional[str]:
        if self.tree.identify_region(event.x, event.y) == "heading":
            try:
                self._col_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self._col_menu.grab_release()
            return "break"
        iid = self.tree.identify_row(event.y)
        path = self._files.get(iid) if iid else None
        if not path:
            return None
        self._target = path
        for i, h in enumerate(self._handlers):
            self.menu.entryconfigure(i, state="normal" if callable(h) else "disabled")
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()
        return "break"
