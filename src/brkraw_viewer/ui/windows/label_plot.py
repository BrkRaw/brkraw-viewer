"""Curves with a checkbox list, Overlay / Stack and a statistics table.

``LabelPlotBody`` holds the state and drawing shared by two hosts: ``LabelPlotWindow`` (a Toplevel,
used by ``viewer_api.plots`` for extension curves) and ``ui.tabs.viewer.labels_view.LabelsView`` (the
"Labels" tab of the Timecourse panel). Hiding a trace only affects the host; labels on the image are never
touched. Single-frame data show the table only. The controller pushes data with ``set_data`` and reads the
visible labels back for the CSV export.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional, Sequence

from brkraw_viewer.ui.components.plotter import LineStyle, PlotCanvas, PlotMeta
from brkraw_viewer.ui.components.yrange import YRangeControl

MODES = ("overlay", "stack")
COLUMNS = ("label", "n", "mean", "sd", "min", "max", "tsnr")
HEADINGS = {"label": "Label", "n": "n voxels", "mean": "Mean", "sd": "SD", "min": "Min", "max": "Max", "tsnr": "tSNR"}


LEGEND = "Shaded band: mean +/- 1 SEM (SD / sqrt(n finite voxels))"


def _fmt(v: Any) -> str:
    return "-" if v is None else f"{float(v):.6g}"


class LabelPlotBody:
    """State and drawing. A host creates ``table``, ``list_frame``, ``plot_area`` and ``yrange``; it calls
    ``_init_state`` first and ``_init_mode`` once it has a widget for the mode variable."""

    columns: tuple = COLUMNS

    def _init_state(self, on_export, on_capture) -> None:
        self._on_capture = on_capture
        self._on_export = on_export
        self._entries: list[dict] = []
        self._x: Sequence[float] = []
        self._single = False
        self._message: Optional[str] = None
        self._title = "Label means"
        self._x_label = "Frame"
        self._y_label = ""
        self._hidden: set[int] = set()
        self._markers: list = []
        self._check_vars: dict[int, tk.BooleanVar] = {}
        self._row_widgets: list[tuple] = []  # (check box, color box, name label, full text) per listed label
        self._plots: list[PlotCanvas] = []
        self._plot_rows = 0

    def _init_mode(self, master: tk.Misc, bar: tk.Misc) -> None:
        self.mode_var = tk.StringVar(master=master, value="overlay")
        self._mode_radios: dict[str, ttk.Radiobutton] = {}
        for mode in MODES:
            radio = ttk.Radiobutton(bar, text=mode.capitalize(), value=mode, variable=self.mode_var, command=self._render)
            radio.pack(side=tk.LEFT, padx=(0, 6))
            self._mode_radios[mode] = radio

    def _make_table(self, master: tk.Misc, widths: dict) -> ttk.Treeview:
        table = ttk.Treeview(master, columns=self.columns, show="headings", height=6)
        for col in self.columns:
            table.heading(col, text=HEADINGS[col])
            table.column(col, width=widths.get(col, 70), anchor="w" if col == "label" else "e")
        return table

    # ----- state -----

    @property
    def mode(self) -> str:
        return str(self.mode_var.get())

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode: got {mode!r}, expected one of {list(MODES)}")
        self.mode_var.set(mode)
        self._render()

    def visible_values(self) -> list[int]:
        return [int(e["value"]) for e in self._entries if int(e["value"]) not in self._hidden]

    def set_visible(self, value: int, on: bool) -> None:
        """Show or hide one label's trace (what its checkbox does)."""
        if value not in self._check_vars:
            raise ValueError(f"value: got {value!r}, expected one of {sorted(self._check_vars)}")
        self._check_vars[value].set(bool(on))
        self._toggled(int(value))

    def list_rows(self) -> list[dict]:
        """The checkbox list as shown (for tests and scripts)."""
        return [
            {
                "value": int(e["value"]),
                "color": e["color"],
                "n": int(e["n_voxels"]) if e.get("n_voxels") is not None else None,
                "on": int(e["value"]) not in self._hidden,
            }
            for e in self._entries
        ]

    def table_rows(self) -> list[tuple]:
        return [tuple(self.table.item(i, "values")) for i in self.table.get_children()]

    def plots(self) -> list[PlotCanvas]:
        """The plot canvases now shown: one in Overlay, one per visible label in Stack, none for 3D data."""
        return list(self._plots)

    # ----- data from the controller -----

    def set_axes(self, title: str, x_label: str, y_label: str) -> None:
        """Plot title and axis labels (defaults: the label plot's)."""
        self._title, self._x_label, self._y_label = str(title), str(x_label), str(y_label)

    def set_markers(self, markers: Sequence[tuple]) -> None:
        """Event markers (start, end|None, "#rrggbb", label|None); display only, drawn at the next render."""
        self._markers = list(markers)

    def set_message(self, text: str) -> None:
        self._entries, self._message = [], text
        self._render()

    def set_data(self, entries: Sequence[dict], x: Sequence[float], *, single_frame: bool) -> None:
        """``entries``: dicts with value, color (hex), n_voxels, mean, sd, sem, stats; ``x``: frame axis."""
        self._entries = [dict(e) for e in entries]
        self._x = list(x)
        self._single = bool(single_frame)
        self._message = None
        present = {int(e["value"]) for e in self._entries}
        self._hidden &= present  # labels that vanished leave the list; the others keep their state
        self._render()

    # ----- drawing -----

    def _toggled(self, value: int) -> None:
        if self._check_vars[value].get():
            self._hidden.discard(value)
        else:
            self._hidden.add(value)
        self._render()

    def _render(self) -> None:
        self._render_list()
        self._render_table()
        self._render_plots()

    def _render_list(self) -> None:
        for child in list(self.list_frame.winfo_children()):
            child.destroy()
        self._check_vars = {}
        self._row_widgets = []
        for e in self._entries:
            value = int(e["value"])
            row = ttk.Frame(self.list_frame)
            row.pack(fill="x", anchor="w")
            var = tk.BooleanVar(master=self.list_frame, value=value not in self._hidden)
            self._check_vars[value] = var
            check = ttk.Checkbutton(row, variable=var, command=lambda v=value: self._toggled(v))
            check.pack(side=tk.LEFT)
            swatch = tk.Label(row, text="  ", background=e["color"], width=2)
            swatch.pack(side=tk.LEFT, padx=(0, 4))
            text = f"{value}{' ' + str(e['name']) if e.get('name') else ''}{'  n=' + str(int(e['n_voxels'])) if e.get('n_voxels') is not None else ''}"
            name = ttk.Label(row, text=text)
            name.pack(side=tk.LEFT)
            self._row_widgets.append((check, swatch, name, text))

    def _render_table(self) -> None:
        for item in self.table.get_children():
            self.table.delete(item)
        for e in self._entries:
            value = int(e["value"])
            if value in self._hidden:
                continue
            st = e.get("stats", {})
            cells = {"label": value, "n": "-" if e.get("n_voxels") is None else int(e["n_voxels"])}
            self.table.insert(
                "", "end",
                values=tuple(cells[c] if c in cells else self._format_cell(c, st.get(c)) for c in self.columns),
            )

    def _format_cell(self, column: str, value: Any) -> str:
        return _fmt(value)

    @staticmethod
    def _band(e: dict) -> tuple:
        """(low, high, color) = mean -/+ 1 SEM; SEM from the entry's ``sem`` or SD/sqrt(n)."""
        import numpy as np

        mean = np.asarray(e["mean"], dtype=float)
        if "sem" in e:
            sem = np.asarray(e["sem"], dtype=float)
        else:
            sem = np.full(mean.shape, np.nan)
        return mean - sem, mean + sem, e["color"]

    def _clear_plots(self) -> None:
        for child in list(self.plot_area.winfo_children()):
            child.destroy()
        for row in range(self._plot_rows):
            self.plot_area.rowconfigure(row, weight=0, uniform="")
        self._plot_rows = 0
        self._plots = []

    def _place_row(self, widget: tk.Misc) -> None:
        """Rows of equal height, so that many stacked plots all stay visible in a low panel."""
        row, self._plot_rows = self._plot_rows, self._plot_rows + 1
        self.plot_area.columnconfigure(0, weight=1)
        self.plot_area.rowconfigure(row, weight=1, uniform="plots")
        widget.grid(row=row, column=0, sticky="nsew")

    def _new_canvas(self, tag: str) -> PlotCanvas:
        canvas = PlotCanvas(self.plot_area)
        self._place_row(canvas)
        cb = self._on_capture
        if cb is not None:
            canvas.enable_capture(lambda: cb(canvas, tag))
        return canvas

    def _render_plots(self) -> None:
        self._clear_plots()
        visible = [e for e in self._entries if int(e["value"]) not in self._hidden]
        if self._single and self._entries:
            self._place_row(ttk.Label(self.plot_area, text="Single-frame data: statistics only", anchor="center"))
            return
        if not visible:
            canvas = self._new_canvas("labels")
            canvas.set_message(self._message or ("No labels" if not self._entries else "All labels hidden"))
            self._plots = [canvas]
            return
        if self.mode == "overlay":
            canvas = self._new_canvas("labels")
            canvas.set_lines(
                x=self._x,
                ys=[e["mean"] for e in visible],
                styles=[LineStyle(color=e["color"], width=2) for e in visible],
                meta=PlotMeta(title=self._title, x_label=self._x_label, y_label=self._y_label),
                y_fmt=lambda v: f"{v:.1E}",
                ylim=self.yrange.ylim,
                bands=[self._band(e) for e in visible],
                markers=self._markers,
            )
            self._plots = [canvas]
            return
        for i, e in enumerate(visible):
            canvas = self._new_canvas(f"label-{int(e['value'])}")
            last = i == len(visible) - 1
            canvas.set_lines(
                x=self._x,
                ys=[e["mean"]],
                styles=[LineStyle(color=e["color"], width=2)],
                meta=PlotMeta(title=f"Label {int(e['value'])}{' ' + str(e['name']) if e.get('name') else ''}", x_label=self._x_label if last else "", y_label=self._y_label),
                y_fmt=lambda v: f"{v:.1E}",
                ylim=self.yrange.ylim,
                bands=[self._band(e)],
                markers=self._markers,
            )
            self._plots.append(canvas)

    def _export(self) -> None:
        if self._on_export is not None:
            self._on_export()


class LabelPlotWindow(LabelPlotBody):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        title: str,
        on_close: Callable[[], None],
        on_export: Optional[Callable[[], None]] = None,
        on_capture: Optional[Callable[[PlotCanvas, str], None]] = None,
    ) -> None:
        self._on_close = on_close
        self._init_state(on_export, on_capture)
        self.top = tk.Toplevel(parent)
        from brkraw_viewer.ui.assets import apply_window_icon
        apply_window_icon(self.top)
        self.top.title(title)
        self.top.geometry("760x520")
        try:
            self.top.transient(parent)
        except Exception:
            pass
        bar = ttk.Frame(self.top)
        bar.pack(side=tk.TOP, fill="x", padx=6, pady=4)
        self._init_mode(self.top, bar)
        self.yrange = YRangeControl(bar, self._render_plots)
        self.yrange.pack(side=tk.LEFT, padx=(12, 0))
        self.export_button = ttk.Button(bar, text="Export CSV", command=self._export)
        self.export_button.pack(side=tk.RIGHT)

        self.table = self._make_table(self.top, {})
        self.table.pack(side=tk.BOTTOM, fill="x", padx=6, pady=4)

        self.legend_var = tk.StringVar(master=self.top, value=LEGEND)
        ttk.Label(self.top, textvariable=self.legend_var, anchor="w").pack(side=tk.TOP, fill="x", padx=8)
        body = ttk.Frame(self.top)
        body.pack(fill="both", expand=True)
        self.list_frame = ttk.Frame(body)
        self.list_frame.pack(side=tk.LEFT, fill="y", padx=(6, 2), pady=2)
        self.plot_area = ttk.Frame(body)
        self.plot_area.pack(side=tk.LEFT, fill="both", expand=True)
        self.top.protocol("WM_DELETE_WINDOW", self._close_clicked)

    # ----- window -----

    def _close_clicked(self) -> None:
        self._on_close()

    def close_by_user(self) -> None:
        self._close_clicked()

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
