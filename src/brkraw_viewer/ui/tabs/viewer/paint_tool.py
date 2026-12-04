"""Tk binding of the label paint tool.

Thin on purpose: the brush, undo and saving live in core/painter.py and core/labelio.py; the
controller maps display pixels to layer voxels. The widgets here are the brush size, the colour
button of the painted label and the Undo / Save label... buttons; they sit in
the ROI tool box (roi_tool_box.py), which decides when drawing is on. Pointer events (given in
view image row/col) are forwarded to the controller callbacks: the left button paints, the right
button erases.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components import colour_picker
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_row
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, ROW_GAP, empty_hint_style, scaled, two_columns

PAINT_MODES = ("off", "paint", "erase")


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


class PaintTool:
    """The paint widgets and stroke forwarding; ``frame`` is placed by the caller."""

    def __init__(self, parent: tk.Misc, *, callbacks, master: tk.Misc, on_activate: Optional[Callable[[], None]] = None) -> None:
        self._callbacks = callbacks
        self._on_activate = on_activate
        self._drawing = False
        self.color: Optional[tuple[int, int, int]] = None
        self.brush_var = tk.IntVar(master=master, value=3)
        self.frame = ttk.Frame(parent)
        two_columns(self.frame)
        ttk.Label(self.frame, text="Brush").grid(row=0, column=0, sticky="w", padx=(0, COL_GAP))
        top = ttk.Frame(self.frame)
        top.grid(row=0, column=1, sticky="ew")
        top.columnconfigure(10, weight=1)
        self._brush = ttk.Spinbox(top, from_=1, to=99, width=3, textvariable=self.brush_var)
        self._brush.grid(row=0, column=0)
        ttk.Label(top, text="Colour").grid(row=0, column=1, padx=(6, 2))
        self.color_button = tk.Button(top, width=2, relief=tk.RAISED, command=self.choose_color, state="disabled")
        self.color_button.grid(row=0, column=2)
        self._undo_btn = icon_button(top, "undo", "Undo", self.undo)
        self._undo_btn.grid(row=0, column=11, sticky="e")
        # the button row of the section (Add Remove Rename, then Plot and Save label...) sits under the table
        self.bar = ttk.Frame(self.frame)
        self._save = icon_button(self.bar, "save", "Save label...", self.save)
        self._import = icon_button(self.bar, "import", "Import labels...", self.import_labels)
        self._build_table()
        self.refresh()

    # ----- state -----

    @property
    def mode(self) -> str:
        """"paint" while drawing is on (the right button erases per press), else "off"."""
        return "paint" if self._drawing else "off"

    @property
    def active(self) -> bool:
        return self._drawing

    def set_drawing(self, on: bool) -> None:
        """Drawing on or off; turning it off ends any stroke."""
        on = bool(on)
        if self._drawing and not on:
            self.cancel()
        self._drawing = on

    def brush_size(self) -> int:
        try:
            return max(1, int(self.brush_var.get()))
        except (tk.TclError, ValueError):
            return 1

    def set_off(self) -> None:
        self.cancel()
        self._drawing = False

    def refresh(self) -> None:
        """Enable the widgets from the controller's state; drawing only for an editable label layer."""
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        enabled = bool(state.get("enabled"))
        if not enabled and self._drawing:
            self.set_off()
            if self._on_activate is not None:
                self._on_activate()
        self._refresh_table(enabled)
        self._brush.configure(state="normal" if enabled else "disabled")
        self._undo_btn.configure(state="normal" if state.get("can_undo") else "disabled")
        self._save.configure(state="normal" if state.get("can_save") else "disabled")
        self._import.configure(state="normal" if enabled else "disabled")
        self._refresh_color()

    def _refresh_color(self) -> None:
        getter = getattr(self._callbacks, "viewer_paint_color", None)
        rgb = getter() if callable(getter) else None
        self.color = tuple(int(c) for c in rgb) if rgb is not None else None
        if self.color is None:
            default = self.frame.winfo_toplevel().cget("background") if self.frame.winfo_exists() else "#d9d9d9"
            self.color_button.configure(state="disabled", bg=default, activebackground=default)
            return
        hex_color = _hex(self.color)
        self.color_button.configure(state="normal", bg=hex_color, activebackground=hex_color)

    # ----- user actions -----

    def choose_color(self) -> None:
        """Open the colour dialog; a chosen colour goes to the controller, Cancel changes nothing."""
        handler = getattr(self._callbacks, "on_viewer_paint_color", None)
        if not callable(handler) or self.color is None:
            return
        rgb = colour_picker.ask_colour(self.frame, _hex(self.color), "Label colour")
        if rgb is None:
            return
        try:
            handler(rgb)
        except ValueError as exc:
            messagebox.showerror("Label colour", str(exc), parent=self.frame)
        self.refresh()

    def press(self, plane: str, row: float, col: float, erase: bool = False) -> bool:
        handler = getattr(self._callbacks, "on_viewer_paint_press", None)
        if not self._drawing or not callable(handler):
            return False
        return bool(handler(plane, row, col, "erase" if erase else "paint", self.brush_size()))

    def move(self, plane: str, row: float, col: float) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_move", None)
        if self._drawing and callable(handler):
            handler(plane, row, col)

    def release(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_release", None)
        if callable(handler):
            handler()
        self._refresh_table(bool(self._rows))  # voxel counts changed

    def cancel(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_cancel", None)
        if callable(handler):
            handler()

    def undo(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_undo", None)
        if callable(handler):
            handler()
        self.refresh()

    def save(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_save", None)
        if not callable(handler):
            return
        path = filedialog.asksaveasfilename(
            parent=self.frame,
            title="Save label layer",
            defaultextension=".nii.gz",
            filetypes=[("NIfTI (gzip)", "*.nii.gz")],
        )
        if not path:
            return
        path = str(path)
        if not path.endswith(".nii.gz"):
            path += ".nii.gz"
        try:
            handler(path)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Save label", str(exc), parent=self.frame)
        self.refresh()

    def import_labels(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_label_import", None)
        if not callable(handler):
            return
        path = filedialog.askopenfilename(
            parent=self.frame,
            title="Import label descriptions",
            filetypes=[("Label descriptions", "*.txt *.json"), ("All files", "*")],
        )
        if not path:
            return
        try:
            handler(str(path))
        except (ValueError, OSError) as exc:
            messagebox.showerror("Import labels", str(exc), parent=self.frame)
        self.refresh()

    # ----- index table (one row per label index of the active label layer) -----

    def _build_table(self) -> None:
        self._rows: list[dict] = []
        self._swatches: list[tk.PhotoImage] = []
        self._quiet = False
        box = ttk.Frame(self.frame)
        box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        box.columnconfigure(0, weight=1)
        cols = ("index", "name", "voxels", "visible")
        self.table = ttk.Treeview(box, columns=cols, show="tree headings", height=5, selectmode="browse")
        self.table.heading("#0", text="Colour")
        self.table.column("#0", width=scaled(self.table, 40), minwidth=scaled(self.table, 30), stretch=False)
        for col, text, width in (
            ("index", "Index", 40), ("name", "Name", 60), ("voxels", "Voxels", 60), ("visible", "Show", 40),
        ):
            self.table.heading(col, text=text)
            self.table.column(
                col, width=scaled(self.table, width), minwidth=scaled(self.table, 30),
                anchor="w" if col == "name" else "e", stretch=(col == "name"),
            )
        self.table.grid(row=0, column=0, sticky="ew")
        self.empty_label = ttk.Label(box, text="No label indices", anchor="center", style=empty_hint_style(self.table))
        self.empty_label.grid(row=0, column=0, sticky="nsew", pady=(24, 0))  # inside the empty list, under the headings
        self.table.bind("<ButtonRelease-1>", self._on_table_click)
        self.table.bind("<Double-Button-1>", self._on_table_double)
        self.table.bind("<<TreeviewSelect>>", self._on_table_select)
        self.bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.add_button = icon_button(self.bar, "plus", "Add", self.add_index)
        self.remove_button = icon_button(self.bar, "minus", "Remove", self.remove_index)
        self.rename_button = icon_button(self.bar, "rename", "Rename", self.rename_index)
        self.layout_buttons()

    def layout_buttons(self, extra: Optional[tk.Misc] = None) -> None:
        """One right-aligned row of equal-width buttons; ``extra`` (the Plot button) goes before Save label..."""
        row = [self.add_button, self.remove_button, self.rename_button]
        if extra is not None:
            row.append(extra)
        row.append(self._import)
        row.append(self._save)
        icon_row(self.bar, row)

    def _refresh_table(self, enabled: bool) -> None:
        getter = getattr(self._callbacks, "viewer_label_rows", None)
        rows = list(getter()) if enabled and callable(getter) else []
        self._rows = rows
        self._quiet = True
        try:
            for item in self.table.get_children():
                self.table.delete(item)
            self._swatches = []
            for row in rows:
                img = tk.PhotoImage(master=self.table, width=24, height=12)
                img.put(_hex(row["rgb"]), to=(0, 0, 24, 12))
                self._swatches.append(img)
                self.table.insert(
                    "", "end", iid=str(row["index"]), image=img,
                    values=(row["index"], row["name"], row["voxels"], "x" if row["visible"] else ""),
                )
                if row["active"]:
                    self.table.selection_set(str(row["index"]))
        finally:
            self._quiet = False
        if rows:
            self.empty_label.grid_remove()
        else:
            self.empty_label.grid()
        state = "normal" if enabled else "disabled"
        self.add_button.configure(state=state)
        for btn in (self.remove_button, self.rename_button):
            btn.configure(state="normal" if rows else "disabled")

    def table_rows(self) -> list[dict]:
        """The rows as shown (index, rgb, name, voxels, visible, active)."""
        return [dict(r) for r in self._rows]

    def _call(self, name: str, *args):
        handler = getattr(self._callbacks, name, None)
        if not callable(handler):
            return None
        try:
            return handler(*args)
        except ValueError as exc:
            messagebox.showerror("Label index", str(exc), parent=self.frame)
            return None
        finally:
            self.refresh()

    def _selected_index(self) -> Optional[int]:
        sel = self.table.selection()
        return int(sel[0]) if sel else None

    def _on_table_select(self, _event=None) -> None:
        if self._quiet:
            return
        idx = self._selected_index()
        if idx is None:
            return
        # <<TreeviewSelect>> is delivered after the refresh that set the selection; selecting the
        # already active index again would rebuild the table and re-fire the event without end.
        if any(r["index"] == idx and r["active"] for r in self._rows):
            return
        self.select_index(idx)

    def _on_table_click(self, event) -> None:
        row = self.table.identify_row(event.y)
        if not row:
            return
        col = self.table.identify_column(event.x)
        if col == "#0":
            self.recolor_index(int(row))
        elif col == "#4":
            self.toggle_visible(int(row))

    def _on_table_double(self, event) -> None:
        row = self.table.identify_row(event.y)
        if row and self.table.identify_column(event.x) == "#2":
            self.rename_index(int(row))

    def select_index(self, index: int) -> None:
        self._call("on_viewer_label_select", int(index))

    def add_index(self) -> None:
        self._call("on_viewer_label_add")

    def remove_index(self, index: Optional[int] = None) -> None:
        index = self._selected_index() if index is None else int(index)
        if index is not None:
            self._call("on_viewer_label_remove", index)  # the controller asks to confirm

    def rename_index(self, index: Optional[int] = None, name: Optional[str] = None) -> None:
        index = self._selected_index() if index is None else int(index)
        if index is None:
            return
        if name is None:
            current = next((r["name"] for r in self._rows if r["index"] == index), "")
            name = simpledialog.askstring("Label name", f"Name of index {index}", initialvalue=current, parent=self.frame)
            if name is None:
                return
        self._call("on_viewer_label_rename", index, name)

    def recolor_index(self, index: int, rgb: Optional[tuple] = None) -> None:
        if rgb is None:
            current = next((r["rgb"] for r in self._rows if r["index"] == int(index)), (255, 0, 0))
            rgb = colour_picker.ask_colour(self.frame, _hex(current), f"Colour of index {index}")
            if rgb is None:
                return
        self._call("on_viewer_label_color", int(index), rgb)

    def toggle_visible(self, index: int) -> None:
        current = next((r["visible"] for r in self._rows if r["index"] == int(index)), True)
        self._call("on_viewer_label_visible", int(index), not current)
