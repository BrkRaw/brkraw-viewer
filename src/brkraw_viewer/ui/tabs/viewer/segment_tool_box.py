"""The "Segment tool" section of the Viewer tab's side panel.

Holds the paint widgets (paint on/off, brush size, label colour, Undo, Save label...) and the label
Plot button. Painting is one of the mouse owners the ROI tool box arbitrates: turning it on leaves
Selection (the ROI tool shows Crosshair), choosing Selection in the ROI tool turns it off.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button
from brkraw_viewer.ui.tabs.viewer.layout import FRAME_PAD, ROW_GAP, two_columns
from brkraw_viewer.ui.tabs.viewer.paint_tool import PaintTool


class SegmentToolBox(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, callbacks) -> None:
        super().__init__(parent, padding=FRAME_PAD)
        self._callbacks = callbacks
        self._listener: Optional[Callable[[], None]] = None
        two_columns(self)
        self.paint_var = tk.BooleanVar(master=self, value=False)
        self.paint_check = ttk.Checkbutton(
            self, text="Paint (right button erases)", variable=self.paint_var, command=self._on_toggle
        )
        self.paint_check.grid(row=0, column=0, columnspan=2, sticky="w")
        self.paint = PaintTool(self, callbacks=callbacks, master=self, on_activate=self._paint_ended)
        self.paint.frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        # Plot sits in the section's one button row (Add Remove Rename, Plot, Save label...)
        self.plot_button = icon_button(self.paint.bar, "plot", "Plot", self._on_plot)
        self.paint.layout_buttons(self.plot_button)
        self.refresh()

    def set_listener(self, listener: Optional[Callable[[], None]]) -> None:
        """``listener()`` runs after painting is turned on or off."""
        self._listener = listener

    @property
    def painting(self) -> bool:
        return bool(self.paint_var.get())

    def set_painting(self, on: bool) -> None:
        """Set painting without notifying (the ROI tool box calls this when it takes the mouse)."""
        on = bool(on) and str(self.paint_check.cget("state")) != "disabled"
        self.paint_var.set(on)
        self.paint.set_drawing(on)

    def refresh(self) -> None:
        self.paint.refresh()
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        enabled = bool(state.get("enabled"))
        self.paint_check.configure(state="normal" if enabled else "disabled")
        self.plot_button.configure(state="normal" if enabled else "disabled")

    def _on_toggle(self) -> None:
        self.paint.set_drawing(self.painting)
        self._notify()

    def _paint_ended(self) -> None:
        """The paint widgets turned painting off (no editable label layer any more)."""
        self.paint_var.set(False)
        self._notify()

    def _on_plot(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_label_plot", None)
        if callable(handler):
            handler()

    def _notify(self) -> None:
        if self._listener is not None:
            self._listener()
