"""The collapsible "Timecourse" panel under the viewports of the Viewer tab.

One shared plot area (Y range control, legend, plot, statistics read-out, Export CSV) and a header with
the tabs: "Voxel" (the crosshair voxel timecourse), one tab per ROI (colour swatch, label, delete button)
and a "+" button. A click on the header's fold button folds and unfolds the body.

Each tab owns a *page*: an object with the plot-like API the controller already uses for the old ROI plot
windows (``set_message``, ``set_lines``, ``set_vline``, ``set_stats``, ``set_panel``, ``set_title``,
``colour``). A page remembers its last drawing; only the selected page draws on the shared plot, and
selecting a tab replays the page's last drawing. The panel never talks to the data: the controller
registers pages and reacts to ``on_select`` / ``on_delete`` / ``on_add`` / ``on_click`` / ``on_export`` /
``on_capture``.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

from brkraw_viewer.ui.components.plotter import LineStyle, PlotCanvas, PlotMeta
from brkraw_viewer.ui.components.yrange import YRangeControl

VOXEL = "voxel"
VOXEL_COLOUR = "#3b6ea5"
LEGEND = "Shaded band: mean +/- 1 SEM (SD / sqrt(n finite voxels))"


class TimecoursePage:
    """One tab's plot-like object (see the module docstring)."""

    def __init__(
        self,
        panel: "TimecoursePanel",
        key: str,
        *,
        label: str,
        colour: str,
        on_export: Optional[Callable[[], None]] = None,
        on_capture: Optional[Callable[[PlotCanvas], None]] = None,
    ) -> None:
        self.panel = panel
        self.key = key
        self.label = label
        self._colour = colour
        self.on_export = on_export
        self.on_capture = on_capture
        self.title = label
        self._draw: tuple = ("message", ("No data",), {})
        self._vline: Optional[float] = None
        self._panel_text = ""
        self._alive = True

    # ----- colour -----

    @property
    def colour(self) -> str:
        return self._colour

    @colour.setter
    def colour(self, value: str) -> None:
        self._colour = str(value)
        self.panel._recolour(self)

    # ----- plot-like API used by the controller -----

    def _shown(self) -> bool:
        return self._alive and self.panel.current == self.key

    def set_title(self, title: str) -> None:
        self.title = str(title)
        if self._shown():
            self.panel.set_caption(self.title)

    def set_message(self, text: str) -> None:
        self._draw = ("message", (text,), {})
        if self._shown():
            self.panel._render(self)

    def set_lines(self, x, ys, meta=None, y_fmt=None, band=None, xlim=None, lost=None) -> None:
        """Mean line; ``band`` = (low, high) series drawn as a translucent band in the page colour."""
        self._draw = ("lines", (x, ys, meta, y_fmt, band, xlim, lost), {})
        if self._shown():
            self.panel._render(self)

    def set_stats(self, text: str) -> None:
        """Statistics text instead of a plot (single-frame data)."""
        self._draw = ("stats", (text,), {})
        if self._shown():
            self.panel._render(self)

    def set_vline(self, value: Optional[float]) -> None:
        self._vline = None if value is None else float(value)
        if self._shown():
            self.panel.plot.set_vline(self._vline)

    def set_panel(self, text: str) -> None:
        """Statistics text under the plot (timecourse data)."""
        self._panel_text = str(text)
        if self._shown():
            self.panel.panel_var.set(self._panel_text)

    def capture_to_file(self, path: str) -> bool:
        return bool(self.panel.plot.capture_to_file(path))

    # ----- the shared widgets, under the names the old ROI plot window used -----

    @property
    def plot(self) -> PlotCanvas:
        return self.panel.plot

    @property
    def yrange(self) -> YRangeControl:
        return self.panel.yrange

    @property
    def panel_var(self) -> tk.StringVar:
        return self.panel.panel_var

    @property
    def legend_var(self) -> tk.StringVar:
        return self.panel.legend_var

    @property
    def export_button(self) -> ttk.Button:
        return self.panel.export_button

    @property
    def stats_label(self) -> ttk.Label:
        return self.panel.stats_label

    @property
    def stats_var(self) -> tk.StringVar:
        return self.panel.stats_var

    # ----- window-like API kept from the old ROI plot window -----

    @property
    def top(self) -> tk.Misc:
        return self.panel.winfo_toplevel()

    def exists(self) -> bool:
        return self._alive and bool(self.panel.winfo_exists())

    def raise_and_focus(self) -> None:
        self.panel.unfold()
        self.panel.select(self.key)

    def close_by_user(self) -> None:
        """What the tab's delete button does (also callable from scripts and tests)."""
        self.panel._delete_clicked(self.key)

    def destroy(self) -> None:
        self.panel.remove_page(self.key)


class TimecoursePanel(ttk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_select: Optional[Callable[[str], None]] = None,
        on_delete: Optional[Callable[[str], None]] = None,
        on_add: Optional[Callable[[], None]] = None,
        on_click: Optional[Callable[[float], None]] = None,
        on_fold: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_select = on_select
        self._on_delete = on_delete
        self._on_add = on_add
        self.on_fold = on_fold
        self.pages: dict[str, TimecoursePage] = {}
        self._tabs: dict[str, dict[str, Any]] = {}
        self._swatches: dict[str, tk.PhotoImage] = {}
        self.current: str = VOXEL
        self.folded = True
        self._last_lines: Optional[tuple] = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # header: fold button, tabs, "+"
        self.header = ttk.Frame(self)
        self.header.grid(row=0, column=0, sticky="ew")
        self.fold_button = ttk.Button(self.header, text="Timecourse", width=12, command=self.toggle)
        self.fold_button.pack(side=tk.LEFT, padx=(4, 6), pady=2)
        self.tab_row = ttk.Frame(self.header)
        self.tab_row.pack(side=tk.LEFT, fill="x")
        self.add_button = ttk.Button(self.header, text="+", width=3, command=self._add_clicked)
        self.add_button.pack(side=tk.LEFT, padx=(4, 0), pady=2)
        self.caption_var = tk.StringVar(master=self, value="")
        ttk.Label(self.header, textvariable=self.caption_var, anchor="e").pack(side=tk.RIGHT, padx=8)
        self.header.bind("<Button-1>", lambda _e: self.toggle())

        # body: the shared plot area
        self.body = ttk.Frame(self)
        self.yrange = YRangeControl(self.body, self._y_changed)
        self.yrange.pack(side=tk.TOP, fill="x", padx=6, pady=2)
        self.legend_var = tk.StringVar(master=self, value=LEGEND)
        self.legend_label = ttk.Label(self.body, textvariable=self.legend_var, anchor="w")
        self.legend_label.pack(side=tk.TOP, fill="x", padx=8)
        self.plot = PlotCanvas(self.body)
        self.stats_var = tk.StringVar(master=self, value="")
        self.stats_label = ttk.Label(self.body, textvariable=self.stats_var, justify="left", anchor="nw")
        self.bar = ttk.Frame(self.body)
        self.panel_var = tk.StringVar(master=self, value="")
        ttk.Label(self.bar, textvariable=self.panel_var, justify="left", anchor="w").pack(
            side=tk.LEFT, fill="x", expand=True, padx=8, pady=2
        )
        self.export_button = ttk.Button(self.bar, text="Export CSV", command=self._export)
        self.export_button.pack(side=tk.RIGHT, padx=8, pady=2)
        self.bar.pack(side=tk.BOTTOM, fill="x")
        self.plot.pack(fill="both", expand=True)
        if on_click is not None:
            self.plot.set_on_click(on_click)
        self.plot.enable_capture(self._capture)
        self.plot.set_message("No data")

        self.voxel = self._make_page(VOXEL, label="Voxel", colour=VOXEL_COLOUR)
        self._sync_fold()

    # ----- fold -----

    def toggle(self) -> None:
        if self.folded:
            self.unfold()
        else:
            self.fold()

    def fold(self) -> None:
        if self.folded:
            return
        self.folded = True
        self._sync_fold()

    def unfold(self) -> None:
        if not self.folded:
            return
        self.folded = False
        self._sync_fold()

    def header_height(self) -> int:
        self.update_idletasks()
        return int(self.header.winfo_reqheight())

    def _sync_fold(self) -> None:
        if self.folded:
            self.body.grid_remove()
        else:
            self.body.grid(row=1, column=0, sticky="nsew")
        self.fold_button.configure(text=("> Timecourse" if self.folded else "v Timecourse"))
        if self.on_fold is not None:
            self.on_fold(self.folded)

    # ----- pages and tabs -----

    def _make_page(self, key: str, *, label: str, colour: str, on_export=None, on_capture=None) -> TimecoursePage:
        page = TimecoursePage(self, key, label=label, colour=colour, on_export=on_export, on_capture=on_capture)
        self.pages[key] = page
        cell = ttk.Frame(self.tab_row)
        cell.pack(side=tk.LEFT, padx=(0, 3))
        entry: dict[str, Any] = {"cell": cell}
        if key != VOXEL:
            swatch = ttk.Label(cell, image=self._swatch(colour))
            swatch.pack(side=tk.LEFT, padx=(2, 0))
            entry["swatch"] = swatch
        btn = ttk.Radiobutton(
            cell, text=label, style="Toolbutton", value=key, variable=self._select_var(), command=lambda: self.select(key)
        )
        btn.pack(side=tk.LEFT)
        entry["button"] = btn
        if key != VOXEL:
            close = ttk.Button(cell, text="x", width=2, command=lambda: self._delete_clicked(key))
            close.pack(side=tk.LEFT)
            entry["close"] = close
        self._tabs[key] = entry
        self._select_var().set(self.current)
        return page

    def _select_var(self) -> tk.StringVar:
        var = getattr(self, "_sel_var", None)
        if var is None:
            var = tk.StringVar(master=self, value=VOXEL)
            self._sel_var = var
        return var

    def _swatch(self, colour: str) -> tk.PhotoImage:
        img = self._swatches.get(colour)
        if img is None:
            img = tk.PhotoImage(master=self, width=12, height=10)
            img.put(colour, to=(0, 0, 12, 10))
            self._swatches[colour] = img
        return img

    def _recolour(self, page: TimecoursePage) -> None:
        swatch = self._tabs.get(page.key, {}).get("swatch")
        if swatch is not None:
            swatch.configure(image=self._swatch(page.colour))
        if page.key == self.current:
            self._render(page)

    def add_roi(
        self,
        key: str,
        *,
        label: str,
        colour: str,
        on_export: Optional[Callable[[], None]] = None,
        on_capture: Optional[Callable[[PlotCanvas], None]] = None,
    ) -> TimecoursePage:
        """A tab for one ROI; the first one unfolds the panel. Returns the page (the controller's plot object)."""
        if key in self.pages:
            return self.pages[key]
        page = self._make_page(key, label=label, colour=colour, on_export=on_export, on_capture=on_capture)
        self.add_button.pack_forget()
        self.add_button.pack(side=tk.LEFT, padx=(4, 0), pady=2)  # "+" stays last
        self.unfold()
        return page

    def remove_page(self, key: str) -> None:
        page = self.pages.pop(key, None)
        entry = self._tabs.pop(key, None)
        if page is not None:
            page._alive = False
        if entry is not None:
            try:
                entry["cell"].destroy()
            except Exception:
                pass
        if key == self.current:
            self.select(VOXEL, notify=False)  # the controller decides what is shown next

    def select(self, key: str, notify: bool = True) -> None:
        """Show the tab ``key`` (idempotent); the controller hears about a change through ``on_select``."""
        if key not in self.pages:
            key = VOXEL
        changed = key != self.current
        self.current = key
        self._select_var().set(key)
        page = self.pages[key]
        self.set_caption(page.title if key != VOXEL else "")
        self._render(page)
        if changed and notify and self._on_select is not None:
            self._on_select(key)

    def set_caption(self, text: str) -> None:
        self.caption_var.set(text)

    def roi_keys(self) -> list[str]:
        return [k for k in self.pages if k != VOXEL]

    # ----- drawing -----

    def _render(self, page: TimecoursePage) -> None:
        kind, args, _kw = page._draw
        self.export_button.configure(state="normal" if page.on_export is not None else "disabled")
        if kind == "stats":
            self.plot.pack_forget()
            if self.bar.winfo_manager():
                self.bar.pack_forget()
            self.stats_var.set(args[0])
            self.stats_label.pack(fill="both", expand=True, padx=10, pady=6)
            return
        if self.stats_label.winfo_manager():
            self.stats_label.pack_forget()
        if not self.bar.winfo_manager():
            self.bar.pack(side=tk.BOTTOM, fill="x")
        if not self.plot.winfo_manager():
            self.plot.pack(fill="both", expand=True)
        self.panel_var.set(page._panel_text)
        if kind == "message":
            self._last_lines = None
            self.plot.set_message(args[0])
            self.panel_var.set("")
            return
        x, ys, meta, y_fmt, band, xlim, lost = args
        self._last_lines = (page, args)
        if meta is not None and not isinstance(meta, PlotMeta):
            meta = PlotMeta(
                title=str(getattr(meta, "title", "")),
                x_label=str(getattr(meta, "x_label", "")),
                y_label=str(getattr(meta, "y_label", "")),
            )
        styles = [LineStyle(color=page.colour, width=2)]
        bands = None if band is None else [(band[0], band[1], page.colour)]
        self.plot.set_lines(
            x=x, ys=ys, styles=styles, meta=meta, y_fmt=y_fmt, bands=bands, ylim=self.yrange.ylim, xlim=xlim, lost=lost
        )
        self.plot.set_vline(page._vline)

    def _y_changed(self) -> None:
        page = self.pages.get(self.current)
        if page is not None:
            self._render(page)

    # ----- user actions -----

    def _add_clicked(self) -> None:
        if self._on_add is not None:
            self._on_add()

    def _delete_clicked(self, key: str) -> None:
        if key == VOXEL:
            return
        if self._on_delete is not None:
            self._on_delete(key)
        else:
            self.remove_page(key)

    def _export(self) -> None:
        page = self.pages.get(self.current)
        if page is not None and page.on_export is not None:
            page.on_export()

    def _capture(self) -> None:
        page = self.pages.get(self.current)
        if page is not None and page.on_capture is not None:
            page.on_capture(self.plot)
