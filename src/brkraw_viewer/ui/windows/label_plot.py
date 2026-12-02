"""The label plot window: one trace per label value of the active label layer (Segment tool).

One Toplevel (transient to the main window). A mode toggle switches between Overlay (all traces on
one axis) and Stack (one row per label, shared frame axis, own y range); a checkbox list shows or
hides each label (colour swatch, value, n voxels) and the statistics table follows. Hiding only
affects this window; the labels on the image are never touched. Single-frame data show the table only.
The controller pushes data with ``set_data`` and reads the visible labels back for the CSV export.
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


def _fmt(v: Any) -> str:
    return "-" if v is None else f"{float(v):.6g}"


class LabelPlotWindow:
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
        self.top = tk.Toplevel(parent)
        from brkraw_viewer.ui.assets import apply_window_icon
        apply_window_icon(self.top)
        self.top.title(title)
        self.top.geometry("760x520")
        try:
            self.top.transient(parent)
        except Exception:
            pass
        self.mode_var = tk.StringVar(master=self.top, value="overlay")
        bar = ttk.Frame(self.top)
        bar.pack(side=tk.TOP, fill="x", padx=6, pady=4)
        self._mode_radios: dict[str, ttk.Radiobutton] = {}
        for mode in MODES:
            radio = ttk.Radiobutton(bar, text=mode.capitalize(), value=mode, variable=self.mode_var, command=self._render)
            radio.pack(side=tk.LEFT, padx=(0, 6))
            self._mode_radios[mode] = radio
        self.yrange = YRangeControl(bar, self._render_plots)
        self.yrange.pack(side=tk.LEFT, padx=(12, 0))
        self.export_button = ttk.Button(bar, text="Export CSV", command=self._export)
        self.export_button.pack(side=tk.RIGHT)

        self.table = ttk.Treeview(self.top, columns=COLUMNS, show="headings", height=6)
        for col in COLUMNS:
            self.table.heading(col, text=HEADINGS[col])
            self.table.column(col, width=70, anchor="w" if col == "label" else "e")
        self.table.pack(side=tk.BOTTOM, fill="x", padx=6, pady=4)

        self.legend_var = tk.StringVar(master=self.top, value="Shaded band: mean +/- 1 SEM (SD / sqrt(n finite voxels))")
        ttk.Label(self.top, textvariable=self.legend_var, anchor="w").pack(side=tk.TOP, fill="x", padx=8)
        body = ttk.Frame(self.top)
        body.pack(fill="both", expand=True)
        self.list_frame = ttk.Frame(body)
        self.list_frame.pack(side=tk.LEFT, fill="y", padx=(6, 2), pady=2)
        self.plot_area = ttk.Frame(body)
        self.plot_area.pack(side=tk.LEFT, fill="both", expand=True)
        self._plots: list[PlotCanvas] = []
        self.top.protocol("WM_DELETE_WINDOW", self._close_clicked)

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
                "colour": e["colour"],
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
        """``entries``: dicts with value, colour (hex), n_voxels, mean, sd, sem, stats; ``x``: frame axis."""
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
        for e in self._entries:
            value = int(e["value"])
            row = ttk.Frame(self.list_frame)
            row.pack(fill="x", anchor="w")
            var = tk.BooleanVar(master=self.top, value=value not in self._hidden)
            self._check_vars[value] = var
            ttk.Checkbutton(row, variable=var, command=lambda v=value: self._toggled(v)).pack(side=tk.LEFT)
            tk.Label(row, text="  ", background=e["colour"], width=2).pack(side=tk.LEFT, padx=(0, 4))
            ttk.Label(row, text=f"{value}{' ' + str(e['name']) if e.get('name') else ''}{'  n=' + str(int(e['n_voxels'])) if e.get('n_voxels') is not None else ''}").pack(side=tk.LEFT)

    def _render_table(self) -> None:
        for item in self.table.get_children():
            self.table.delete(item)
        for e in self._entries:
            value = int(e["value"])
            if value in self._hidden:
                continue
            st = e.get("stats", {})
            self.table.insert(
                "",
                "end",
                values=(value, "-" if e.get("n_voxels") is None else int(e["n_voxels"]), _fmt(st.get("mean")), _fmt(st.get("sd")), _fmt(st.get("min")), _fmt(st.get("max")), _fmt(st.get("tsnr"))),
            )

    @staticmethod
    def _band(e: dict) -> tuple:
        """(low, high, colour) = mean -/+ 1 SEM; SEM from the entry's ``sem`` or SD/sqrt(n)."""
        import numpy as np

        mean = np.asarray(e["mean"], dtype=float)
        if "sem" in e:
            sem = np.asarray(e["sem"], dtype=float)
        else:
            sem = np.full(mean.shape, np.nan)
        return mean - sem, mean + sem, e["colour"]

    def _clear_plots(self) -> None:
        for child in list(self.plot_area.winfo_children()):
            child.destroy()
        self._plots = []

    def _new_canvas(self, tag: str) -> PlotCanvas:
        canvas = PlotCanvas(self.plot_area)
        canvas.pack(fill="both", expand=True)
        cb = self._on_capture
        if cb is not None:
            canvas.enable_capture(lambda: cb(canvas, tag))
        return canvas

    def _render_plots(self) -> None:
        self._clear_plots()
        visible = [e for e in self._entries if int(e["value"]) not in self._hidden]
        if self._single and self._entries:
            ttk.Label(self.plot_area, text="Single-frame data: statistics only").pack(expand=True)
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
                styles=[LineStyle(color=e["colour"], width=2) for e in visible],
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
                styles=[LineStyle(color=e["colour"], width=2)],
                meta=PlotMeta(title=f"Label {int(e['value'])}{' ' + str(e['name']) if e.get('name') else ''}", x_label=self._x_label if last else "", y_label=self._y_label),
                y_fmt=lambda v: f"{v:.1E}",
                ylim=self.yrange.ylim,
                bands=[self._band(e)],
                markers=self._markers,
            )
            self._plots.append(canvas)

    # ----- window -----

    def _export(self) -> None:
        if self._on_export is not None:
            self._on_export()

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
