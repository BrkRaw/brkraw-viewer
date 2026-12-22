"""The "ROI tool" box of the Viewer tab's top row.

One row with the "ROI" toggle (a square ROI), the "+ Add ROI" button and, at the right end, the Plot and
Delete buttons; below it the ROI list. The Segment tool section (segment_tool_box.py) adds brush, eraser,
fill and lasso to the same exclusive group: ``tool_var`` is shared. With no tool pressed ("crosshair")
clicks move the crosshair; the ROI toggle is sticky: a drag redraws the selected ROI (the first drag
draws ROI1, "+ Add ROI" makes the next drag draw the next ROI) until the toggle is pressed again,
another tool is chosen or Esc. ``mode`` reads "drawing" while a paint tool is pressed; Esc returns to
the crosshair. Plot follows the ROI list: a selected ROI plots that ROI, else the crosshair voxel
timecourse. The view panel reads the mode and registers a listener for mode changes.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components import colour_picker
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_row, icon_toggle
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP, empty_hint_style, two_columns
from brkraw_viewer.ui.tabs.viewer.segment_tool_box import SegmentToolBox

MODES = ("crosshair", "selection")
SHAPES = ("square",)
ROI_TOOLS = ("square",)
PAINT_TOOLS = ("brush", "eraser", "fill", "lasso")
TOOLS = ("crosshair",) + ROI_TOOLS + PAINT_TOOLS


class RoiToolBox(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, callbacks, segment: Optional[SegmentToolBox] = None) -> None:
        super().__init__(parent, padding=FRAME_PAD)  # the section card carries the title and the border
        self._callbacks = callbacks
        self._listener: Optional[Callable[[], None]] = None
        self._voxel_plot_ok = False  # the crosshair voxel has a timecourse (4D data)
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
        btn = icon_toggle(tool_row, "square", "ROI", variable=self.tool_var, value="square", command=self._on_roi_button)
        btn.grid(row=0, column=0, sticky="ns")
        self.tool_buttons["square"] = btn
        # "crosshair" is the state with no tool pressed; its radio is never shown (the ROI toggle ends the tool)
        self.tool_buttons = {
            "crosshair": ttk.Radiobutton(tool_row, variable=self.tool_var, value="crosshair", command=self._on_tool),
            **self.tool_buttons,
        }
        self.add_button = ttk.Button(tool_row, text="+ Add ROI", command=self._on_add)
        self.add_button.grid(row=0, column=1, sticky="ns", padx=(COL_GAP // 2, 0))
        self.plot_button = icon_button(tool_row, "plot", "Plot", self._on_plot, state="disabled")
        self.delete_button = icon_button(tool_row, "delete", "Delete ROI", self._on_delete, state="disabled")
        self.plot_button.grid(row=0, column=3, sticky="ns", padx=(COL_GAP, 0))
        self.delete_button.grid(row=0, column=4, sticky="ns", padx=(COL_GAP // 2, 0))

        self.all_tool_buttons: dict[str, ttk.Radiobutton] = {**self.tool_buttons, **segment.tool_buttons}  # all six tools
        segment.set_listener(self._on_paint_toggled)
        segment.set_tool_command(self._on_tool)

        # ROI list: one row per ROI (colour swatch, id, shape, n voxels); a click makes it active.
        self.roi_frame = ttk.Frame(self)
        self.roi_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.roi_frame.columnconfigure(0, weight=1)
        rows = ttk.Frame(self.roi_frame)
        rows.grid(row=0, column=0, sticky="ew")
        rows.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            rows,
            columns=("id", "shape", "n", "mean"),
            show="tree headings",
            selectmode="browse",
            height=4,
        )  # about 4 rows
        for col, text in (("#0", "Colour"), ("id", "ID"), ("shape", "Shape"), ("n", "Voxels"), ("mean", "Mean")):
            self.tree.heading(col, text=text)
        self.tree.column("#0", width=48, minwidth=30, stretch=False, anchor="center")
        self.tree.column("id", width=34, minwidth=30, stretch=True)
        self.tree.column("shape", width=52, minwidth=40, stretch=True)
        self.tree.column("n", width=56, minwidth=40, stretch=True)
        self.tree.column("mean", width=70, minwidth=40, stretch=True)
        self.tree.grid(row=0, column=0, sticky="ew")
        self.empty_label = ttk.Label(rows, text="No ROIs yet", anchor="center", style=empty_hint_style(self.tree))
        self.empty_label.grid(row=0, column=0, sticky="nsew", pady=(24, 0))  # inside the empty body, under the headings
        scroll = ttk.Scrollbar(rows, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")
        self.set_roi_list([], None)
        self.refresh()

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
        self._sync_plot_button()

    # ----- user actions -----

    def _on_tool(self) -> None:
        tool = str(self.tool_var.get()) or self._tool
        if tool in PAINT_TOOLS and not self.segment.ensure_target():
            self.tool_var.set(self._tool)  # nothing to paint on (no scan): keep the old tool
            return
        self._tool = tool
        if tool in SHAPES:
            self._shape = tool
        self.segment.apply_tool()  # one mouse owner: a paint tool turns drawing on, any other off
        self._sync_plot_button()
        self._notify()

    def _on_roi_button(self) -> None:
        """The ROI toggle: pressing it again (it was on) ends the ROI tool, back to the crosshair."""
        if self._tool == "square" and str(self.tool_var.get()) == "square":
            self.tool_var.set("crosshair")
        self._on_tool()

    def _on_add(self) -> None:
        """+ Add ROI: the next drag draws the next ROI (the ROI tool turns on)."""
        handler = getattr(self._callbacks, "on_viewer_roi_add", None)
        if callable(handler):
            handler()
        if self._tool != "square":
            self.set_tool("square")

    def _on_plot(self) -> None:
        """Plot: the selected ROI's plot, else the crosshair voxel timecourse."""
        if self._active_roi is not None:
            handler = getattr(self._callbacks, "on_viewer_roi_plot", None)
        else:
            handler = getattr(self._callbacks, "on_viewer_timecourse_toggle", None)
        if callable(handler):
            handler()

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
        """``plot_enabled`` says the crosshair voxel has a timecourse (4D data)."""
        self._voxel_plot_ok = bool(plot_enabled)
        self._sync_plot_button()

    def set_roi_list(self, entries, active: Optional[str]) -> None:
        """``entries``: ``(id, colour, shape, n_voxels[, mean])`` each (mean of the shown frame, or None);
        ``active``: the chosen id or None. The list is updated in place (rows keep their scroll position)."""
        self._roi_entries = [tuple(e) if len(e) >= 5 else (*tuple(e), None) for e in entries]
        ids = [e[0] for e in self._roi_entries]
        self._active_roi = active if active in ids else None
        self._syncing = True
        try:
            for iid in self.tree.get_children():
                if iid not in ids:
                    self.tree.delete(iid)
            for pos, (roi_id, colour, shape, n, mean) in enumerate(self._roi_entries):
                values = (roi_id, shape, f"n={n}", f"mean={_fmt_mean(mean)}")
                image = self._swatch(colour)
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
        self.delete_button.configure(state="normal" if self._active_roi is not None else "disabled")
        self._sync_plot_button()

    def _swatch(self, colour: str) -> tk.PhotoImage:
        img = self._swatches.get(colour)
        if img is None:
            img = tk.PhotoImage(master=self, width=16, height=10)
            img.put(colour, to=(0, 0, 16, 10))
            self._swatches[colour] = img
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
            self.choose_colour(roi_id)
        elif roi_id == self._active_roi:
            self.clear_selection()  # a click on the selected row deselects it
            return "break"
        return None

    def choose_colour(self, roi_id: str) -> None:
        """Open the colour chooser for a ROI; a chosen colour goes to the controller, Cancel changes nothing."""
        handler = getattr(self._callbacks, "on_viewer_roi_colour", None)
        current = next((e[1] for e in self._roi_entries if e[0] == roi_id), None)
        if not callable(handler) or current is None:
            return
        rgb = colour_picker.ask_colour(self, current, f"{roi_id} colour")
        if rgb is None:
            return
        handler(roi_id, colour_picker.to_hex(rgb))

    def roi_rows(self) -> list[dict]:
        """The ROI list as shown: id, colour, shape, n voxels, mean, active flag (for tests and scripts)."""
        return [
            {"id": i, "colour": c, "shape": sh, "n": n, "mean": m, "active": i == self._active_roi}
            for i, c, sh, n, m in self._roi_entries
        ]

    def select_roi(self, roi_id: str) -> None:
        self._on_pick(roi_id)

    def delete_active_roi(self) -> None:
        self._on_delete()

    def plot_enabled(self) -> bool:
        return str(self.plot_button.cget("state")) != "disabled"

    def _sync_plot_button(self) -> None:
        if self._active_roi is not None:
            ok, tip = True, f"Plot {self._active_roi}"
        else:
            ok, tip = self._voxel_plot_ok, "Plot voxel timecourse"
        self.plot_button.configure(state="normal" if ok else "disabled")
        tooltip = getattr(self.plot_button, "tooltip", None)
        if tooltip is not None:
            tooltip.text = tip

    def _on_paint_toggled(self) -> None:
        """The Segment tool section ended painting itself (no editable label layer any more)."""
        self._tool = str(self.tool_var.get()) or "crosshair"
        self._sync_plot_button()
        self._notify()

    def _notify(self) -> None:
        if self._listener is not None:
            self._listener()


def _fmt_mean(mean) -> str:
    return "-" if mean is None else f"{float(mean):.6g}"
