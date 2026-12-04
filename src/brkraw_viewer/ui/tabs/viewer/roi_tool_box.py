"""The "ROI tool" box of the Viewer tab's top row.

One Selection toggle (off by default: clicks move the crosshair; on: square or circle ROI drags,
sticky until toggled off or Esc) is chosen here; the ROI list is always shown; painting lives in the separate Segment tool section
(segment_tool_box.py). One owner holds the mouse: ``mode`` reads "drawing" while painting is on (the
radios then show Crosshair), turning painting on leaves Selection and choosing Selection turns
painting off. The box holds the choice, the crosshair value read-out with its Plot button and the
ROI list; the view panel reads the mode and registers a listener for mode changes.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components import colour_picker
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_row
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP, empty_hint_style, two_columns
from brkraw_viewer.ui.tabs.viewer.segment_tool_box import SegmentToolBox

MODES = ("crosshair", "selection")
SHAPES = ("square", "circle")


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
        self.mode_var = tk.StringVar(master=self, value="crosshair")
        self.shape_var = tk.StringVar(master=self, value="square")

        two_columns(self)
        # Value row: label column, the crosshair voxel value (plain label, every mode), Plot at the right.
        ttk.Label(self, text="Value").grid(row=0, column=0, sticky="w", padx=(0, COL_GAP))
        readout_row = ttk.Frame(self)
        readout_row.grid(row=0, column=1, sticky="ew")
        readout_row.columnconfigure(0, weight=1)
        self.value_var = tk.StringVar(master=self, value="-")
        self.value_label = ttk.Label(readout_row, textvariable=self.value_var, anchor="w")
        self.value_label.grid(row=0, column=0, sticky="ew")
        self.plot_button = icon_button(readout_row, "plot", "Plot", self._on_plot, state="disabled")
        self.plot_button.grid(row=0, column=1, sticky="e", padx=(COL_GAP, 0))

        # One row: the Selection check and, in Selection, the shape radios.
        mode_row = ttk.Frame(self)
        mode_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        mode_row.columnconfigure(1, weight=1)
        self.selection_var = tk.BooleanVar(master=self, value=False)
        self.selection_check = ttk.Checkbutton(
            mode_row, text="Selection", variable=self.selection_var, command=self._on_selection_toggle
        )
        self.selection_check.grid(row=0, column=0, sticky="w", padx=(0, 6))

        self.shape_row = ttk.Frame(mode_row)
        self.shape_row.grid(row=0, column=1, sticky="w")
        ttk.Label(self.shape_row, text="Shape").pack(side=tk.LEFT, padx=(0, 2))
        self._shape_radios: dict[str, ttk.Radiobutton] = {}
        for shape in SHAPES:
            radio = ttk.Radiobutton(
                self.shape_row,
                text=shape.capitalize(),
                value=shape,
                variable=self.shape_var,
                command=self._on_shape,
            )
            radio.pack(side=tk.LEFT, padx=(0, 2))
            self._shape_radios[shape] = radio
        self.shape_row.update_idletasks()
        mode_row.rowconfigure(0, minsize=self.shape_row.winfo_reqheight() + 2)  # the row keeps its height in every mode
        self.shape_row.grid_remove()  # shown only in Selection

        if segment is None:  # standalone box: the segment section sits inside it
            segment = SegmentToolBox(self, callbacks=callbacks)
            segment.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.segment = segment
        self.paint = segment.paint
        segment.set_listener(self._on_paint_toggled)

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
            show="tree",
            selectmode="browse",
            height=4,
        )  # about 4 rows
        self.tree.column("#0", width=30, minwidth=30, stretch=False, anchor="center")
        self.tree.column("id", width=34, minwidth=30, stretch=True)
        self.tree.column("shape", width=52, minwidth=40, stretch=True)
        self.tree.column("n", width=56, minwidth=40, stretch=True)
        self.tree.column("mean", width=70, minwidth=40, stretch=True)
        self.tree.grid(row=0, column=0, sticky="ew")
        self.empty_label = ttk.Label(rows, text="No ROIs yet", anchor="center", style=empty_hint_style(self.tree))
        self.empty_label.grid(row=0, column=0, sticky="nsew")  # overlays the list while it is empty
        scroll = ttk.Scrollbar(rows, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")
        delete_row = ttk.Frame(self.roi_frame)
        delete_row.grid(row=1, column=0, sticky="ew", pady=(ROW_GAP, 0))
        self.delete_button = icon_button(delete_row, "delete", "Delete ROI", self._on_delete, state="disabled")
        icon_row(delete_row, [self.delete_button])
        self.set_roi_list([], None)
        self.refresh()

    # ----- state -----

    @property
    def mode(self) -> str:
        """The mouse owner: "drawing" while painting is on, else the chosen radio (crosshair / selection)."""
        return "drawing" if self.segment.painting else self.radio_mode

    @property
    def radio_mode(self) -> str:
        return str(self.mode_var.get())

    @property
    def shape(self) -> str:
        return str(self.shape_var.get())

    def set_listener(self, listener: Optional[Callable[[], None]]) -> None:
        """``listener()`` runs after every mode or shape change (the view panel's hook)."""
        self._listener = listener

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode: got {mode!r}, expected one of {list(MODES)}")
        self.mode_var.set(mode)
        self._on_mode()

    def refresh(self) -> None:
        """Re-read the controller's state; painting needs an editable label layer."""
        self.segment.refresh()
        self._sync_plot_button()

    # ----- user actions -----

    def _on_selection_toggle(self) -> None:
        self.mode_var.set("selection" if self.selection_var.get() else "crosshair")
        self._on_mode()

    def _on_mode(self) -> None:
        self.selection_var.set(self.radio_mode == "selection")
        mode = self.radio_mode
        if mode == "selection":
            self.shape_row.grid()
            self.segment.set_painting(False)  # one mouse owner: Selection turns painting off
        else:
            self.shape_row.grid_remove()
        self._sync_plot_button()
        self._notify()

    def _on_plot(self) -> None:
        """Plot: voxel timecourse (Crosshair) or active ROI plot (Selection)."""
        if self.radio_mode == "selection":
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

    def _on_pick(self, roi_id: str) -> None:
        handler = getattr(self._callbacks, "on_viewer_roi_select", None)
        if callable(handler):
            handler(roi_id)
        else:
            self.set_roi_list(self._roi_entries, roi_id)

    # ----- read-out and ROI list (the controller pushes these) -----

    def set_value_display(self, value_text: str, *, plot_enabled: bool) -> None:
        """Show the crosshair voxel value; ``plot_enabled`` says the voxel has a timecourse."""
        text = value_text.strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1].strip()
        self.value_var.set(text)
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

    def _on_tree_click(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        if self.tree.identify_column(event.x) != "#0":
            return
        roi_id = self.tree.identify_row(event.y)
        if roi_id:
            self.choose_colour(roi_id)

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
        if self.radio_mode == "selection":
            ok = self._active_roi is not None
        else:
            ok = self._voxel_plot_ok
        self.plot_button.configure(state="normal" if ok else "disabled")

    def _on_shape(self) -> None:
        self._notify()

    def _on_paint_toggled(self) -> None:
        """Painting was turned on or off in the Segment tool section."""
        if self.segment.painting and self.radio_mode == "selection":
            self.mode_var.set("crosshair")
            self.selection_var.set(False)  # painting takes the mouse from Selection
            self.shape_row.grid_remove()
        self._sync_plot_button()
        self._notify()

    def _notify(self) -> None:
        if self._listener is not None:
            self._listener()


def _fmt_mean(mean) -> str:
    return "-" if mean is None else f"{float(mean):.6g}"
