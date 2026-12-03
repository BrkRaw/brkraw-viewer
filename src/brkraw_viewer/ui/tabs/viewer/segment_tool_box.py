"""The "Segment tool" section of the Viewer tab's side panel.

Holds the paint tool buttons (brush, eraser, fill; Undo on the same row), the brush shape, size and label
colour, the label index table and the label Plot button. The three buttons join the ROI tool's crosshair,
square and circle in ONE exclusive mouse-tool group: ``tool_var`` is shared with the ROI tool box
(roi_tool_box.py), which arbitrates the mouse; exactly one of the six is pressed.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_toggle
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP, two_columns
from brkraw_viewer.ui.tabs.viewer.paint_tool import PaintTool

PAINT_TOOLS = ("brush", "eraser", "fill", "lasso")


class SegmentToolBox(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, callbacks) -> None:
        super().__init__(parent, padding=FRAME_PAD)
        self._callbacks = callbacks
        self._listener: Optional[Callable[[], None]] = None
        self._tool_command: Optional[Callable[[], None]] = None
        two_columns(self)
        self.tool_var = tk.StringVar(master=self, value="crosshair")  # the pressed tool of the shared group
        self.paint = PaintTool(self, callbacks=callbacks, master=self, on_activate=self._paint_ended)
        self.paint.frame.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.tool_buttons: dict[str, ttk.Radiobutton] = {}
        for idx, (tool, tip) in enumerate(zip(PAINT_TOOLS, ("Brush", "Eraser", "Fill", "Lasso / polygon (double-click closes)"))):
            btn = icon_toggle(
                self.paint.tool_row, tool, tip, variable=self.tool_var, value=tool, command=self._on_button
            )
            btn.grid(row=0, column=idx, sticky="ns", padx=(0 if idx == 0 else COL_GAP // 2, 0))
            self.tool_buttons[tool] = btn
        # Plot sits in the section's one button row (Add Remove Rename, Plot, Save label...)
        self.plot_button = icon_button(self.paint.bar, "plot", "Plot", self._on_plot)
        self.paint.layout_buttons(self.plot_button)
        self.refresh()

    def set_listener(self, listener: Optional[Callable[[], None]]) -> None:
        """``listener()`` runs after the painting tool was ended by the section itself."""
        self._listener = listener

    def set_tool_command(self, command: Optional[Callable[[], None]]) -> None:
        """``command()`` runs when one of this section's tool buttons was pressed (the ROI tool box)."""
        self._tool_command = command

    @property
    def painting(self) -> bool:
        return str(self.tool_var.get()) in PAINT_TOOLS

    @property
    def tool(self) -> str:
        return str(self.tool_var.get())

    def apply_tool(self) -> None:
        """Make the paint widgets follow ``tool_var`` (drawing on for a paint tool, else off)."""
        tool = self.tool
        self.paint.set_drawing(tool in PAINT_TOOLS, tool)

    def ensure_target(self) -> bool:
        """An editable label layer is the paint target; make a new one (index 1) when there is none.

        False when nothing can be painted on (no scan shown).
        """
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        if state.get("enabled"):
            return True
        handler = getattr(self._callbacks, "on_viewer_paint_new_layer", None)
        if not state.get("can_new") or not callable(handler):
            return False
        try:
            handler()
        except ValueError:
            return False
        self.refresh()
        return bool(self._enabled())

    def _enabled(self) -> bool:
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        return bool(state.get("enabled"))

    def refresh(self) -> None:
        self.paint.refresh()
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        enabled = bool(state.get("enabled"))
        usable = enabled or bool(state.get("can_new"))  # a tool press makes a label layer when needed
        for btn in self.tool_buttons.values():
            btn.configure(state="normal" if usable else "disabled")
        self.plot_button.configure(state="normal" if enabled else "disabled")

    def _on_button(self) -> None:
        if self._tool_command is not None:
            self._tool_command()
        else:
            self.apply_tool()

    def _paint_ended(self) -> None:
        """The paint widgets turned painting off (no editable label layer any more): back to crosshair."""
        self.tool_var.set("crosshair")
        self._notify()

    def _on_plot(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_label_plot", None)
        if callable(handler):
            handler()

    def _notify(self) -> None:
        if self._listener is not None:
            self._listener()
