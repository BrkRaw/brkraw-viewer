"""One plot window per ROI: a timecourse line (4D) or a statistics read-out (3D).

The window is a Toplevel transient to the main window (it stays above it). The controller talks to it
through the small plot-like API (``set_message``, ``set_lines``, ``set_vline``) plus ``set_stats``.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components.plotter import LineStyle, PlotCanvas, PlotMeta
from brkraw_viewer.ui.components.yrange import YRangeControl


class RoiPlotWindow:
    def __init__(
        self,
        parent: tk.Misc,
        *,
        title: str,
        colour: str,
        on_close: Callable[[], None],
        on_click: Optional[Callable[[float], None]] = None,
        on_export: Optional[Callable[[], None]] = None,
        on_capture: Optional[Callable[[PlotCanvas], None]] = None,
    ) -> None:
        self._on_export = on_export
        self.colour = colour
        self._on_close = on_close
        self.top = tk.Toplevel(parent)
        from brkraw_viewer.ui.assets import apply_window_icon
        apply_window_icon(self.top)
        self.top.title(title)
        self.top.geometry("520x380")
        try:
            self.top.transient(parent)  # stays above the main window
        except Exception:
            pass
        self._last: Optional[tuple] = None
        self.yrange = YRangeControl(self.top, self._y_changed)
        self.yrange.pack(side=tk.TOP, fill="x", padx=6, pady=2)
        self.legend_var = tk.StringVar(master=self.top, value="Shaded band: mean +/- 1 SEM (SD / sqrt(n finite voxels))")
        self.legend_label = ttk.Label(self.top, textvariable=self.legend_var, anchor="w")
        self.legend_label.pack(side=tk.TOP, fill="x", padx=8)
        self.plot = PlotCanvas(self.top)
        if on_capture is not None:
            self.plot.enable_capture(lambda: on_capture(self.plot))
        self.stats_var = tk.StringVar(master=self.top, value="")
        self.stats_label = ttk.Label(self.top, textvariable=self.stats_var, justify="left", anchor="w")
        # Statistics panel under the plot (timecourse data): text on the left, Export CSV on the right.
        self.panel = ttk.Frame(self.top)
        self.panel_var = tk.StringVar(master=self.top, value="")
        self.panel_label = ttk.Label(self.panel, textvariable=self.panel_var, justify="left", anchor="w")
        self.panel_label.pack(side=tk.LEFT, fill="x", expand=True, padx=8, pady=4)
        self.export_button = ttk.Button(self.panel, text="Export CSV", command=self._export)
        self.export_button.pack(side=tk.RIGHT, padx=8, pady=4)
        self.panel.pack(side=tk.BOTTOM, fill="x")
        self.plot.pack(fill="both", expand=True)
        if on_click is not None:
            self.plot.set_on_click(on_click)
        self.plot.set_message("No data")
        self.top.protocol("WM_DELETE_WINDOW", on_close)

    # ----- plot-like API used by the controller -----

    def set_title(self, title: str) -> None:
        self.top.title(title)

    def set_message(self, text: str) -> None:
        self._show_plot()
        self.plot.set_message(text)

    def set_lines(self, x, ys, meta=None, y_fmt=None, band=None, xlim=None, lost=None) -> None:
        """Mean line(s); ``band`` = (low, high) series drawn as a translucent band in the line colour."""
        self._show_plot()
        self._last = (x, ys, meta, y_fmt, band, xlim, lost)
        if meta is not None and not isinstance(meta, PlotMeta):
            meta = PlotMeta(
                title=str(getattr(meta, "title", "")),
                x_label=str(getattr(meta, "x_label", "")),
                y_label=str(getattr(meta, "y_label", "")),
            )
        styles = [LineStyle(color=self.colour, width=2)]
        bands = None if band is None else [(band[0], band[1], self.colour)]
        self.plot.set_lines(
            x=x, ys=ys, styles=styles, meta=meta, y_fmt=y_fmt, bands=bands, ylim=self.yrange.ylim, xlim=xlim, lost=lost
        )

    def _y_changed(self) -> None:
        if self._last is not None:
            x, ys, meta, y_fmt, band, xlim, lost = self._last
            self.set_lines(x, ys, meta, y_fmt, band, xlim, lost)

    def set_vline(self, value: Optional[float]) -> None:
        self.plot.set_vline(value)

    def set_panel(self, text: str) -> None:
        """Statistics text under the plot (timecourse data)."""
        self.panel_var.set(text)

    def _export(self) -> None:
        if self._on_export is not None:
            self._on_export()

    def set_stats(self, text: str) -> None:
        """Show statistics text instead of a plot (single-frame data)."""
        self.plot.pack_forget()
        if self.panel.winfo_manager():
            self.panel.pack_forget()
        self.stats_var.set(text)
        self.stats_label.pack(fill="both", expand=True, padx=10, pady=10)

    # ----- window -----

    def _show_plot(self) -> None:
        if self.stats_label.winfo_manager():
            self.stats_label.pack_forget()
        if not self.panel.winfo_manager():
            self.panel.pack(side=tk.BOTTOM, fill="x")
        if not self.plot.winfo_manager():
            self.plot.pack(fill="both", expand=True)

    def close_by_user(self) -> None:
        """What the window manager's close button does (also callable from scripts and tests)."""
        self._on_close()

    def exists(self) -> bool:
        try:
            return bool(self.top.winfo_exists())
        except Exception:
            return False

    def raise_and_focus(self) -> None:
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass

    def destroy(self) -> None:
        try:
            self.top.destroy()
        except Exception:
            pass
