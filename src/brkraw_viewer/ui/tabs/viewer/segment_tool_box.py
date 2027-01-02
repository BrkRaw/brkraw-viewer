"""The "Segment tool" section of the Viewer tab's side panel.

Holds the paint tool buttons (brush, eraser, fill; Undo on the same row), the brush shape, size and label
color, the label index table and the label Plot button. The three buttons join the ROI tool's crosshair,
square and circle in ONE exclusive mouse-tool group: ``tool_var`` is shared with the ROI tool box
(roi_tool_box.py), which arbitrates the mouse; exactly one of the six is pressed.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_toggle
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP, two_columns
from brkraw_viewer.ui.tabs.viewer.fit_box import FitBox
from brkraw_viewer.ui.tabs.viewer.paint_tool import PaintTool

PAINT_TOOLS = ("brush", "eraser", "fill", "lasso")
LEAVE_HINT = "Press again or Esc to leave"
LEAVE_TIP = "press again or Esc to leave"


class _SegmentPaintTool(PaintTool):
    def refresh(self) -> None:
        super().refresh()
        # Selecting an index refreshes just the paint table.
        if hasattr(self.frame.master, "fit"):
            self.frame.master.fit.refresh()

    def _refresh_draw_on(self, state: dict) -> None:
        super()._refresh_draw_on(state)
        # Hiding the chosen image can leave an empty tool label on its own grid.
        # Keep the other images selectable, including after a paint widget refresh.
        if state.get("draw_on") is None and len(self._draw_options) > 1:
            self._draw_on.configure(state="readonly")


class SegmentToolBox(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, callbacks) -> None:
        super().__init__(parent, padding=FRAME_PAD)
        self._callbacks = callbacks
        self._listener: Optional[Callable[[], None]] = None
        self._tool_command: Optional[Callable[[], None]] = None
        self._scan_selector: Optional[Callable[[], None]] = None
        self._paint_reason = ""
        self.ended_by_scan = False  # the tool that ended itself last was ended by another scan
        two_columns(self)
        self.tool_var = tk.StringVar(master=self, value="crosshair")  # the pressed tool of the shared group
        self.paint = _SegmentPaintTool(self, callbacks=callbacks, master=self, on_activate=self._paint_ended)
        self.paint._draw_on.bind("<<ComboboxSelected>>", lambda _event: self.refresh(), add="+")
        self.paint.frame.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.fit = FitBox(self, callbacks=callbacks)
        self.fit.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.tool_buttons: dict[str, ttk.Radiobutton] = {}
        names = ("Brush", "Eraser", "Fill", "Lasso / polygon (double-click closes)")
        tips = (f"Brush ({LEAVE_TIP})", f"Eraser ({LEAVE_TIP})", f"Fill ({LEAVE_TIP})",
                f"Lasso / polygon (double-click closes; {LEAVE_TIP})")
        for idx, (tool, name) in enumerate(zip(PAINT_TOOLS, names)):
            btn = icon_toggle(
                self.paint.tool_row, tool, name, variable=self.tool_var, value=tool, command=self._on_button
            )
            btn.tooltip.text = tips[idx]  # type: ignore[attr-defined]
            btn.grid(row=0, column=idx, sticky="ns", padx=(0 if idx == 0 else COL_GAP // 2, 0))
            self.tool_buttons[tool] = btn
        # how to leave a tool; the line is there (empty) without one, so nothing jumps
        self.hint = ttk.Label(self.paint.tool_row, text="", font="TkSmallCaptionFont")
        self.hint.grid(row=1, column=0, columnspan=12, sticky="w")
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

    def set_scan_selector(self, selector: Optional[Callable[[], None]]) -> None:
        """``selector()`` selects the scan's row in Layers (the side panel's Layers box)."""
        self._scan_selector = selector

    def show_hint(self, on: bool) -> None:
        self.hint.configure(text=self._paint_reason or (LEAVE_HINT if on else ""), wraplength=240)

    def leave(self, *, select_scan: bool) -> None:
        """A paint tool was left: drop its own empty layer; ``select_scan`` selects the scan in Layers."""
        if self.painting:
            return  # a tool was started again meanwhile
        handler = getattr(self._callbacks, "on_viewer_paint_leave", None)
        if callable(handler):
            handler()
        if select_scan and self._scan_selector is not None:
            highlight = getattr(self._callbacks, "_highlight_scan_after_paint", None)
            if callable(highlight):
                highlight(self._scan_selector, scan_changed=self.ended_by_scan)
            else:
                self._scan_selector()
        self.refresh()

    @property
    def painting(self) -> bool:
        return str(self.tool_var.get()) in PAINT_TOOLS

    @property
    def tool(self) -> str:
        return str(self.tool_var.get())

    def apply_tool(self) -> None:
        """Make the paint widgets follow ``tool_var`` (drawing on for a paint tool, else off)."""
        tool = self.tool
        self.ended_by_scan = False
        self.paint.set_drawing(tool in PAINT_TOOLS, tool)

    def ensure_target(self) -> bool:
        """Use the selected label, resume the controller's choice or start a new label (index 1).

        False when no scan is shown or the label's image grid is missing.
        """
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        if state.get("paint_reason"):
            return False
        if state.get("target", state.get("enabled")):
            return True
        resume = getattr(self._callbacks, "on_viewer_paint_resume", None)
        if callable(resume) and resume():
            self.refresh()
            return True
        handler = getattr(self._callbacks, "on_viewer_paint_new_layer", None)
        if not state.get("can_new") or not callable(handler):
            return False
        try:
            made = handler()
        except ValueError:
            return False
        mark = getattr(self._callbacks, "on_viewer_paint_auto_layer", None)
        if callable(mark) and made is not None:
            mark(made)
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
        self._paint_reason = state.get("paint_reason", "")
        self.show_hint(self.painting)
        usable = not self._paint_reason and (enabled or bool(state.get("can_new")))
        for btn in self.tool_buttons.values():
            btn.configure(state="normal" if usable else "disabled")
        self.plot_button.configure(state="normal" if enabled else "disabled")

    def _on_button(self) -> None:
        if self._tool_command is not None:
            self._tool_command()
        else:
            self.apply_tool()

    def _paint_ended(self, other_scan: bool = False) -> None:
        """The paint widgets turned painting off (no editable label layer selected, or another scan)."""
        self.ended_by_scan = other_scan
        self.tool_var.set("crosshair")
        self._notify()

    def _on_plot(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_label_plot", None)
        if callable(handler):
            handler()

    def _notify(self) -> None:
        if self._listener is not None:
            self._listener()
