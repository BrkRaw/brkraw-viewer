"""The "ROI tool" box of the Viewer tab's top row.

One row with the "ROI" toggle (a square ROI), the "+ Add ROI" button and, at the right end, the Delete
button; below it the ROI list. The Segment tool section (segment_tool_box.py) adds brush, eraser,
fill and lasso to the same exclusive group: ``tool_var`` is shared. With no tool pressed ("crosshair")
clicks move the crosshair; the ROI toggle is sticky: a drag redraws the selected ROI (the first drag
draws ROI1, "+ Add ROI" makes the next drag draw the next ROI) until the toggle is pressed again,
another tool is chosen or Esc. ``mode`` reads "drawing" while a paint tool is pressed; Esc returns to
the crosshair. The plot is not started here: the Timecourse panel (its strip) shows the voxel
timecourse or the selected ROI. The view panel reads the mode and registers a listener for mode changes.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components import color_picker
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_row, icon_toggle
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP, compact, empty_hint_style, two_columns
from brkraw_viewer.ui.tabs.viewer.segment_tool_box import LEAVE_HINT, LEAVE_TIP, SegmentToolBox

MODES = ("crosshair", "selection")
SHAPES = ("square",)
ROI_TOOLS = ("square",)
PAINT_TOOLS = ("brush", "eraser", "fill", "lasso")
TOOLS = ("crosshair",) + ROI_TOOLS + PAINT_TOOLS


class RoiToolBox(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, callbacks, segment: Optional[SegmentToolBox] = None) -> None:
        super().__init__(parent, padding=FRAME_PAD)  # the section card carries the title and the border
        dense = compact(self)
        if dense:
            self.configure(padding=(FRAME_PAD[0], 2))
        self._callbacks = callbacks
        self._listener: Optional[Callable[[], None]] = None
        self._roi_entries: list[tuple] = []
        self._active_roi: Optional[str] = None
        self._swatches: dict[str, tk.PhotoImage] = {}
        self._syncing = False
        self._tool = "crosshair"  # the pressed tool of the group
        self._shape = "square"

        if segment is None:  # standalone box: the segment section sits inside it
            segment = SegmentToolBox(self, callbacks=callbacks)
            segment.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.segment = segment
        self.paint = segment.paint
        self.tool_var = segment.tool_var  # one exclusive group of six tools
        two_columns(self)
        tool_row = ttk.Frame(self)
        tool_row.grid(row=0, column=0, columnspan=2, sticky="ew")
        tool_row.columnconfigure(2, weight=1)
        self.tool_buttons: dict[str, ttk.Radiobutton] = {}
        btn = icon_toggle(tool_row, "square", "ROI", variable=self.tool_var, value="square", command=self._on_tool_button)
        btn.configure(compound="left", width=0 if dense else 6, style=_pressed_toggle_style(self))  # the word ROI beside the icon
        btn.grid(row=0, column=0, sticky="ns")
        btn.tooltip.text = f"ROI ({LEAVE_TIP})"  # type: ignore[attr-defined]
        self.tool_buttons["square"] = btn
        self.hint = ttk.Label(tool_row, text="", font="TkSmallCaptionFont")  # how to leave; empty keeps its place
        self.hint.grid(row=1, column=0, columnspan=4, sticky="w")
        # "crosshair" is the state with no tool pressed; its radio is never shown (the ROI toggle ends the tool)
        self.tool_buttons = {
            "crosshair": ttk.Radiobutton(tool_row, variable=self.tool_var, value="crosshair", command=self._on_tool),
            **self.tool_buttons,
        }
        self.add_button = ttk.Button(tool_row, text="+ Add ROI", command=self._on_add)
        if dense:
            self.add_button.configure(width=0)  # only as wide as its text
        self.add_button.grid(row=0, column=1, sticky="ns", padx=(COL_GAP // 2, 0))
        self.delete_button = icon_button(tool_row, "delete", "Delete ROI", self._on_delete, state="disabled")
        self.delete_button.grid(row=0, column=3, sticky="ns", padx=(COL_GAP, 0))

        # in the tool row, right of + Add ROI: a toggle between a one-slice ROI and one that includes the slice before and after
        self.three_var = tk.BooleanVar(master=self, value=False)
        self.three_check = ttk.Checkbutton(tool_row, text="\u00b11 slice", variable=self.three_var, command=self._on_three)
        self.three_check.grid(row=0, column=2, sticky="w", padx=(COL_GAP, 0))
        self.three_check.tooltip = Tooltip(self.three_check, "Include the slice before and after the drawn one")  # type: ignore[attr-defined]

        self.all_tool_buttons: dict[str, ttk.Radiobutton] = {**self.tool_buttons, **segment.tool_buttons}  # all six tools
        segment.set_listener(self._on_paint_toggled)
        segment.set_tool_command(self._on_tool_button)

        # ROI list: one row per ROI (color swatch, id, shape, n voxels); a click makes it active.
        self.roi_frame = ttk.Frame(self)
        self.roi_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(1 if dense else ROW_GAP, 0))
        self.roi_frame.columnconfigure(0, weight=1)
        rows = ttk.Frame(self.roi_frame)
        rows.grid(row=0, column=0, sticky="ew")
        rows.columnconfigure(0, weight=1)
        _roi_tree_style(self)
        self.tree = ttk.Treeview(
            rows,
            style=ROI_TREE_STYLE,
            columns=("id", "shape", "n", "mean"),
            show="tree headings",
            selectmode="browse",
            height=4,
        )  # about 4 rows
        for col, text in (("#0", ""), ("id", "ID"), ("shape", "Shape"), ("n", "Voxels"), ("mean", "Mean")):
            self.tree.heading(col, text=text)
        # the cells hold only the numbers (the headings say Voxels and Mean; the swatch column has no heading text). The columns share the 0.6.0b2
        # budget (260 px) so the panel keeps its default width: tight Color, ID, Shape and Voxels columns,
        # and the rest for Mean (six digits with a sign; an exponent form carries three digits).
        try:
            font = tkfont.Font(root=self, name=str(ttk.Style(self).lookup("Treeview", "font") or "TkDefaultFont"), exists=True)
        except tk.TclError:
            font = tkfont.Font(root=self, name="TkDefaultFont", exists=True)
        pad = 8
        mean_need = max(font.measure("-0.000123"), font.measure("-1.23e+06"), font.measure("-169243"), font.measure("Mean")) + pad
        color_w = SWATCH_W + 2 * SWATCH_MARGIN
        id_w = max(font.measure("ID"), font.measure("R00")) + pad
        shape_w = max(font.measure("ellipse"), font.measure("Shape")) + pad
        n_w = max(font.measure("Voxels"), font.measure("00000")) + pad
        mean_w = max(ROI_TREE_BUDGET - color_w - id_w - shape_w - n_w, mean_need)
        self.tree.column("#0", width=color_w, minwidth=color_w, stretch=False, anchor="center")
        self.tree.column("id", width=id_w, minwidth=id_w, stretch=False)
        self.tree.column("shape", width=shape_w, minwidth=shape_w, stretch=False)
        self.tree.column("n", width=n_w, minwidth=n_w, stretch=False, anchor="e")
        self.tree.column("mean", width=mean_w, minwidth=mean_need, stretch=True, anchor="e")
        self.tree.grid(row=0, column=0, sticky="ew")
        self.empty_label = ttk.Label(rows, text="No ROIs yet", anchor="center", justify="center",
                                     wraplength=ROI_TREE_BUDGET - 16, style=empty_hint_style(self.tree))
        self.empty_label.grid(row=0, column=0, sticky="nsew", pady=(24, 0))  # inside the empty body, under the headings
        scroll = ttk.Scrollbar(rows, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        # ROIs of other images, below a list with rows (an empty list says it in place of its hint)
        self._waiting = ""
        self.waiting_label = ttk.Label(rows, text="", font="TkSmallCaptionFont", wraplength=ROI_TREE_BUDGET)
        self.waiting_label.grid(row=1, column=0, sticky="w")
        self.waiting_label.grid_remove()
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")
        self.tree.bind("<Double-Button-1>", self._on_tree_double_click, add="+")
        self.set_roi_list([], None)
        self.refresh()
        self._sync_three()

    # ----- state -----

    @property
    def mode(self) -> str:
        """The mouse owner: "drawing" while painting is on, else the chosen radio (crosshair / selection)."""
        return "drawing" if self.segment.painting else self.radio_mode

    @property
    def radio_mode(self) -> str:
        """The ROI tool chosen: "selection" when the square ROI tool is on, else "crosshair"."""
        return "selection" if self._tool in SHAPES else "crosshair"

    @property
    def shape(self) -> str:
        return self._shape

    def set_listener(self, listener: Optional[Callable[[], None]]) -> None:
        """``listener()`` runs after every mode or shape change (the view panel's hook)."""
        self._listener = listener

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode: got {mode!r}, expected one of {list(MODES)}")
        self.set_tool("crosshair" if mode == "crosshair" else self._shape)

    def set_tool(self, tool: str) -> None:
        """Choose one of the six tools, like pressing its button."""
        if tool not in TOOLS:
            raise ValueError(f"tool: got {tool!r}, expected one of {list(TOOLS)}")
        self.tool_var.set(tool)
        self._on_tool()

    def refresh(self) -> None:
        """Re-read the controller's state; painting needs an editable label layer."""
        self.segment.refresh()

    # ----- user actions -----

    def _on_tool(self) -> None:
        tool = str(self.tool_var.get()) or self._tool
        before = self._tool
        if tool in PAINT_TOOLS and not self.segment.ensure_target():
            self.tool_var.set(self._tool)  # nothing to paint on (no scan): keep the old tool
            return
        self._tool = tool
        if tool in SHAPES:
            self._shape = tool
        self.segment.apply_tool()  # one mouse owner: a paint tool turns drawing on, any other off
        self._notify()
        if before in PAINT_TOOLS and tool not in PAINT_TOOLS:
            self.segment.leave(select_scan=True)

    def _on_tool_button(self) -> None:
        """A tool button: pressing the pressed one again ends its tool, back to the crosshair."""
        if self._tool != "crosshair" and str(self.tool_var.get()) == self._tool:
            self.tool_var.set("crosshair")
        self._on_tool()

    def _on_three(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_roi_thickness", None)
        if callable(handler):
            handler(bool(self.three_var.get()))

    def _sync_three(self) -> None:
        """Show the controller's thickness choice (the selected ROI's, else the saved one); no callback runs."""
        getter = getattr(self._callbacks, "roi_three_slices", None)
        if not callable(getter):
            return
        try:
            self.three_var.set(bool(getter()))
        except Exception:
            pass

    def _on_add(self) -> None:
        """+ Add ROI: the next drag draws the next ROI (the ROI tool turns on)."""
        handler = getattr(self._callbacks, "on_viewer_roi_add", None)
        if callable(handler):
            handler()
        if self._tool != "square":
            self.set_tool("square")

    def _on_delete(self) -> None:
        if self._active_roi is None:
            return
        handler = getattr(self._callbacks, "on_viewer_roi_delete", None)
        if callable(handler):
            handler(self._active_roi)

    def _on_pick(self, roi_id: Optional[str]) -> None:
        handler = getattr(self._callbacks, "on_viewer_roi_select", None)
        if callable(handler):
            handler(roi_id)
        else:
            self.set_roi_list(self._roi_entries, roi_id)

    def clear_selection(self) -> bool:
        """Deselect the ROI in the list (the voxel plot is reachable again); False if none was selected."""
        if self._active_roi is None:
            return False
        self._on_pick(None)
        return True

    # ----- read-out and ROI list (the controller pushes these) -----

    def set_voxel_plot(self, plot_enabled: bool) -> None:
        """Kept for callers of the value read-out; the box has no Plot button, so nothing changes."""

    def set_roi_list(self, entries, active: Optional[str]) -> None:
        """``entries``: ``(id, color, shape, n_voxels[, mean])`` each (mean of the shown frame, or None);
        ``active``: the chosen id or None. The list is updated in place (rows keep their scroll position)."""
        self._roi_entries = [tuple(e) if len(e) >= 5 else (*tuple(e), None) for e in entries]
        ids = [e[0] for e in self._roi_entries]
        self._active_roi = active if active in ids else None
        self._syncing = True
        try:
            for iid in self.tree.get_children():
                if iid not in ids:
                    self.tree.delete(iid)
            for pos, (roi_id, color, shape, n, mean) in enumerate(self._roi_entries):
                values = (roi_id, shape, str(n), _fmt_mean(mean))
                image = self._swatch(color)
                if self.tree.exists(roi_id):
                    self.tree.item(roi_id, values=values, image=image)
                else:
                    self.tree.insert("", "end", iid=roi_id, values=values, image=image)
                self.tree.move(roi_id, "", pos)
            if self._active_roi is not None:
                if tuple(self.tree.selection()) != (self._active_roi,):
                    self.tree.selection_set(self._active_roi)
                    self.tree.see(self._active_roi)
            elif self.tree.selection():
                self.tree.selection_remove(*self.tree.selection())
        finally:
            self._syncing = False
        if self._roi_entries:
            self.empty_label.grid_remove()
        else:
            self.empty_label.grid()
            self.empty_label.lift()
        self._show_waiting()
        self.delete_button.configure(state="normal" if self._active_roi is not None else "disabled")
        self._sync_three()

    def set_roi_waiting(self, text: str) -> None:
        """The line about ROIs that wait on other images; "" for none."""
        self._waiting = str(text)
        self._show_waiting()

    def _show_waiting(self) -> None:
        self.empty_label.configure(text=self._waiting or "No ROIs yet")
        below = bool(self._waiting and self._roi_entries)
        self.waiting_label.configure(text=self._waiting)
        self.tree.configure(height=3 if below else 4)  # the line takes a row's room: the box does not grow
        if below:
            self.waiting_label.grid()
        else:
            self.waiting_label.grid_remove()

    def _swatch(self, color: str) -> tk.PhotoImage:
        img = self._swatches.get(color)
        if img is None:
            img = tk.PhotoImage(master=self, width=SWATCH_W, height=10)
            img.put(color, to=(0, 0, SWATCH_W, 10))
            self._swatches[color] = img
        return img

    def _on_tree_select(self, _event=None) -> None:
        if self._syncing:
            return
        sel = self.tree.selection()
        if sel and sel[0] != self._active_roi:
            self._on_pick(sel[0])

    def _on_tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) not in ("tree", "cell"):
            return None
        roi_id = self.tree.identify_row(event.y)
        if not roi_id:
            return None
        if self.tree.identify_column(event.x) == "#0":
            self.choose_color(roi_id)
        elif roi_id == self._active_roi:
            self.clear_selection()  # a click on the selected row deselects it
            return "break"
        return None

    def _on_tree_double_click(self, event):
        """A double click on a row selects the ROI (the first click did) and unfolds the Timecourse panel."""
        if self.tree.identify_region(event.x, event.y) not in ("tree", "cell"):
            return None
        roi_id = self.tree.identify_row(event.y)
        if not roi_id or self.tree.identify_column(event.x) == "#0":
            return None
        if roi_id != self._active_roi:
            self._on_pick(roi_id)  # the first click of the pair may have deselected it: make it the selected row
        handler = getattr(self._callbacks, "on_viewer_timecourse_open", None)
        if callable(handler):
            handler()
        return "break"

    def choose_color(self, roi_id: str) -> None:
        """Open the color chooser for a ROI; a chosen color goes to the controller, Cancel changes nothing."""
        handler = getattr(self._callbacks, "on_viewer_roi_color", None)
        current = next((e[1] for e in self._roi_entries if e[0] == roi_id), None)
        if not callable(handler) or current is None:
            return
        rgb = color_picker.ask_color(self, current, f"{roi_id} color")
        if rgb is None:
            return
        handler(roi_id, color_picker.to_hex(rgb))

    def roi_rows(self) -> list[dict]:
        """The ROI list as shown: id, color, shape, n voxels, mean, active flag (for tests and scripts)."""
        return [
            {"id": i, "color": c, "shape": sh, "n": n, "mean": m, "active": i == self._active_roi}
            for i, c, sh, n, m in self._roi_entries
        ]

    def select_roi(self, roi_id: str) -> None:
        self._on_pick(roi_id)

    def delete_active_roi(self) -> None:
        self._on_delete()

    def _on_paint_toggled(self) -> None:
        """The Segment tool section ended painting itself (no editable label layer selected, or another scan)."""
        before = self._tool
        self._tool = str(self.tool_var.get()) or "crosshair"
        self._notify()
        if before in PAINT_TOOLS and self._tool not in PAINT_TOOLS:
            # later: we are inside a redraw; a row the user chose stays chosen
            other_scan = self.segment.ended_by_scan
            self.after_idle(lambda: self.segment.leave(select_scan=other_scan))

    def _notify(self) -> None:
        self.hint.configure(text=LEAVE_HINT if self._tool in SHAPES else "")
        self.segment.show_hint(self._tool in PAINT_TOOLS)
        if self._listener is not None:
            self._listener()


def _pressed_toggle_style(widget: tk.Misc) -> str:
    """A toolbutton style that is visibly pressed (sunken, tinted) while selected."""
    name = "RoiPressed.Toolbutton"
    style = ttk.Style(widget)
    style.configure(name, relief="raised", padding=(4, 1))
    style.map(name, relief=[("selected", "sunken"), ("pressed", "sunken")], background=[("selected", "#c4d4ea")])
    return name


ROI_TREE_STYLE = "RoiList.Treeview"
SWATCH_W = 16
SWATCH_MARGIN = 4


def _roi_tree_style(widget: tk.Misc) -> None:
    """Own table style: cell #0 holds only the swatch (no indicator indent), centered with a small margin."""
    style = ttk.Style(widget)
    style.configure(ROI_TREE_STYLE, indent=0)
    style.layout(
        ROI_TREE_STYLE + ".Item",
        [("Treeitem.padding", {"sticky": "nswe", "children": [("Treeitem.image", {"side": "left", "sticky": ""})]})],
    )
    style.configure(ROI_TREE_STYLE + ".Item", padding=(SWATCH_MARGIN, 0, SWATCH_MARGIN, 0))


ROI_TREE_BUDGET = 260  # px of tree columns; the 0.6.0b2 width, so the side panel needs no more room


MEAN_MAX_CHARS = 9  # the widest text the Mean column is sized for
MEAN_MAX_DIGITS = 6


def _fmt_mean(mean) -> str:
    """The most significant digits (at most six) whose text has at most nine characters."""
    if mean is None:
        return "-"
    value = float(mean)
    if value != value or value in (float("inf"), float("-inf")):
        return str(value)
    text = ""
    for digits in range(MEAN_MAX_DIGITS, 0, -1):
        text = f"{value:.{digits}g}"
        if len(text) <= MEAN_MAX_CHARS:
            break
    return text
