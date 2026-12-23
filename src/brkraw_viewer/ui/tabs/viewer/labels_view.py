"""The "Labels" tab of the Timecourse panel: the mean timecourse of each label of a label layer.

Left: the labels with checkboxes and colours. Middle: Overlay / Stack, the y axis control and the plot.
Right: the table (label, n, mean, SD, tSNR) and Export CSV of the checked labels.

The plot comes first. Where the three do not fit side by side, the list moves above the table; in a still
narrower tab the table goes below the list and the plot if the plot keeps ``PLOT_MIN_HEIGHT``, else the table
stays beside the plot, narrower, with a horizontal scroll bar. The control line wraps; the legend is one line.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Callable, Optional

from brkraw_viewer.ui.components.column_fit import content_widths
from brkraw_viewer.ui.components.plotter import PlotCanvas
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.components.yrange import YRangeControl
from brkraw_viewer.ui.windows.label_plot import LEGEND, LabelPlotBody

LIST_WIDTH_MAX = 170  # px; longer names are cut off rather than squeezing the plot
PLOT_MIN_WIDTH = 220  # px
TABLE_PAD = 10  # px around the widest text of a table column
NARROW_ROWS = 3  # table rows asked for when the table does not have the full height
PLOT_MIN_HEIGHT = 150  # px; the table goes below the plot only if the plot keeps this much
TABLE_MIN_WIDTH = 140  # px; a table narrowed beside the plot is not narrower
SHORT_LEGEND = "Band: mean +/- 1 SEM"  # the full text (``LEGEND``) is its tooltip


def format_statistic(column: str, value: Any) -> str:
    """A table number: tSNR with one decimal, everything else with at most 5 significant digits."""
    if value is None:
        return "-"
    v = float(value)
    if not math.isfinite(v):
        return str(v)
    if column == "tsnr":
        return f"{v:.1f}"
    v = float(f"{v:.5g}")
    if v == 0:
        return "0"
    if not 1e-4 <= abs(v) < 1e7:
        return f"{v:.4E}"
    text = f"{v:.{max(0, 4 - math.floor(math.log10(abs(v))))}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


class LabelsView(ttk.Frame, LabelPlotBody):
    columns = ("label", "n", "mean", "sd", "tsnr")

    def __init__(
        self,
        parent: tk.Misc,
        *,
        is_shown: Callable[[], bool],
        on_export: Optional[Callable[[], None]] = None,
        on_capture: Optional[Callable[[PlotCanvas, str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._is_shown = is_shown
        self._init_state(on_export, on_capture)
        self._arrangement = ""  # "side", "stacked" or "below": where list and table are
        self._bar_height = 0
        self.columnconfigure(1, weight=1, minsize=PLOT_MIN_WIDTH)
        self.rowconfigure(0, weight=1)

        # the label list scrolls when it is taller than the panel
        left = self._left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="ns", padx=(6, 2), pady=2)
        left.rowconfigure(0, weight=1)
        self._list_canvas = tk.Canvas(left, width=120, height=1, highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(left, orient="vertical", command=self._list_canvas.yview)
        self._list_canvas.configure(yscrollcommand=scroll.set)
        self._list_canvas.grid(row=0, column=0, sticky="ns")
        scroll.grid(row=0, column=1, sticky="ns")
        self._list_scroll = scroll
        self.list_frame = ttk.Frame(self._list_canvas)
        self._list_canvas.create_window(0, 0, window=self.list_frame, anchor="nw")
        self.list_frame.bind("<Configure>", self._on_list_configure)

        middle = self._middle = ttk.Frame(self)
        middle.grid(row=0, column=1, sticky="nsew")
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(1, weight=1)
        bar = ttk.Frame(middle)
        bar.grid(row=0, column=0, sticky="ew", pady=2)
        bar.columnconfigure(1, weight=1)
        self._bar = bar
        self._modes = ttk.Frame(bar)
        self._modes.grid(row=0, column=0, sticky="w")
        self._init_mode(self, self._modes)
        self.yrange = YRangeControl(bar, self._render_plots, manual_fields_only=True)
        for entry in (self.yrange.min_entry, self.yrange.max_entry):
            entry.configure(width=7)
        self.yrange.grid(row=1, column=0, columnspan=2, sticky="w")
        bar.bind("<Configure>", lambda e: self._layout_bar(e.width))
        for var in (self.yrange.message_var, self.yrange.mode_var):
            var.trace_add("write", lambda *_a: self._layout_bar(bar.winfo_width()))
        self.plot_area = ttk.Frame(middle)
        self.plot_area.grid(row=1, column=0, sticky="nsew")
        self.legend_var = tk.StringVar(master=self, value=SHORT_LEGEND)
        self.legend = ttk.Label(middle, textvariable=self.legend_var, anchor="w")
        self.legend.grid(row=2, column=0, sticky="ew")
        self.legend_tip = Tooltip(self.legend, LEGEND)

        right = self._right = ttk.Frame(self)
        right.grid(row=0, column=2, sticky="ns", padx=(4, 6), pady=2)
        right.rowconfigure(0, weight=1)
        # the table is placed in a box of a set size, so that it can be narrower than its columns
        box = self._table_box = ttk.Frame(right)
        box.grid(row=0, column=0, sticky="ns")
        self.table = self._make_table(box, {})
        table_scroll = ttk.Scrollbar(right, orient="vertical", command=self.table.yview)
        self.table_xscroll = ttk.Scrollbar(right, orient="horizontal", command=self.table.xview)
        self.table.configure(yscrollcommand=table_scroll.set, xscrollcommand=self.table_xscroll.set, height=1)
        self.table.place(x=0, y=0, relwidth=1, relheight=1)
        table_scroll.grid(row=0, column=1, sticky="ns")
        self.export_button = ttk.Button(right, text="Export CSV", command=self._export)
        self.export_button.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self._table_scroll = table_scroll
        self._table_width = 0
        self._fit_table()
        self.bind("<Configure>", lambda _e: self._arrange())

    @property
    def shown(self) -> bool:
        """True while this is the panel's selected tab and the panel is unfolded."""
        return bool(self._is_shown())

    @property
    def top(self) -> tk.Misc:
        return self.winfo_toplevel()

    def exists(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _on_list_configure(self, _event: tk.Event) -> None:
        width = min(int(self.list_frame.winfo_reqwidth()), LIST_WIDTH_MAX)
        self._list_canvas.configure(
            width=width, scrollregion=(0, 0, width, int(self.list_frame.winfo_reqheight()))
        )
        self._arrange()

    # ----- layout: nothing is cut -----

    def _layout_bar(self, width: int) -> None:
        """Overlay / Stack and the y axis control on one line, else the latter below, wrapped to ``width``."""
        if width <= 1:
            return
        one_line = self.yrange.one_line_width()
        if self._modes.winfo_reqwidth() + 12 + one_line <= width:
            height = max(self.yrange.wrap(one_line), self._modes.winfo_reqheight())
            self.yrange.grid(row=0, column=1, columnspan=1, sticky="w", padx=(12, 0))
        else:
            height = self.yrange.wrap(width) + self._modes.winfo_reqheight()
            self.yrange.grid(row=1, column=0, columnspan=2, sticky="w", padx=0)
        if height != self._bar_height:
            self._bar_height = height
            self._arrange()

    def _rows_below_the_plot(self) -> int:
        """Table rows below the plot that leave it ``PLOT_MIN_HEIGHT`` (less than 1: no room below)."""
        style = ttk.Style(self)
        row = int(style.lookup("Treeview", "rowheight") or 20)
        head = tkfont.Font(root=self, name="TkHeadingFont", exists=True).metrics("linespace") + 4  # no nametofont(root=) in 3.9
        above = self._bar_height + 4 + self.legend.winfo_reqheight()
        spare = int(self.winfo_height()) - above - PLOT_MIN_HEIGHT - head - 8  # 8: borders and padding
        return spare // row

    def _format_cell(self, column: str, value: Any) -> str:
        return format_statistic(column, value)

    def _render_table(self) -> None:
        super()._render_table()
        self._fit_table()
        self._arrange()

    def _fit_table(self) -> None:
        """Every column as wide as its heading and its widest value."""
        widths = content_widths(self.table, pad=TABLE_PAD)
        for col in self.columns:
            self.table.column(col, width=widths[col], minwidth=widths[col], stretch=False)
        self.table.configure(displaycolumns="#all")  # asks for the new total width
        self._table_width = sum(widths[col] for col in self.columns) + 2

    def _arrange(self) -> None:
        """Place list, plot and table by the width and height given; the plot comes first."""
        width = int(self.winfo_width())
        if width <= 1:
            return
        listed = int(self._list_canvas.cget("width")) + self._list_scroll.winfo_reqwidth() + 8
        extra = self._table_scroll.winfo_reqwidth() + 10
        tabled = self._table_width + extra
        entries = min(max(len(self.table.get_children()), 1), NARROW_ROWS)
        table_width = self._table_width
        if width >= listed + PLOT_MIN_WIDTH + tabled:
            arrangement = "side"
        elif width >= PLOT_MIN_WIDTH + max(listed, tabled):
            arrangement = "stacked"
        elif self._rows_below_the_plot() >= 1:
            arrangement = "below"
        else:
            narrowest = max(TABLE_MIN_WIDTH, self.export_button.winfo_reqwidth())
            room = width - PLOT_MIN_WIDTH - extra
            arrangement = "side" if room - listed >= narrowest else "stacked"
            if arrangement == "side":
                room -= listed
            table_width = min(table_width, max(room, narrowest))
        rows = 1 if arrangement == "side" else entries
        if arrangement == "below":
            rows = min(rows, self._rows_below_the_plot())
        self.table.configure(height=rows)
        self._table_box.configure(width=table_width, height=self.table.winfo_reqheight())
        if table_width < self._table_width:
            self.table_xscroll.grid(row=1, column=0, sticky="ew")
        else:
            self.table_xscroll.grid_remove()
            self.table.xview_moveto(0)
        beside = arrangement == "below" and width >= tabled + self.export_button.winfo_reqwidth() + 4
        if beside:
            self.export_button.grid(row=0, column=2, columnspan=1, sticky="sw", padx=(4, 0), pady=0)
        else:
            self.export_button.grid(row=2, column=0, columnspan=2, sticky="ew", padx=0, pady=(4, 0))
        if arrangement == self._arrangement:
            return
        self._arrangement = arrangement
        left, middle, right = self._left, self._middle, self._right
        if arrangement == "side":
            left.grid(row=0, column=0, rowspan=2, columnspan=1, sticky="ns")
            middle.grid(row=0, column=1, rowspan=2, columnspan=1)
            right.grid(row=0, column=2, rowspan=2, columnspan=1, sticky="ns")
        elif arrangement == "stacked":
            middle.grid(row=0, column=1, rowspan=2, columnspan=1)
            left.grid(row=0, column=2, rowspan=1, columnspan=1, sticky="nsw")
            right.grid(row=1, column=2, rowspan=1, columnspan=1, sticky="nw")
        else:
            left.grid(row=0, column=0, rowspan=1, columnspan=1, sticky="ns")
            middle.grid(row=0, column=1, rowspan=1, columnspan=2)
            right.grid(row=1, column=0, rowspan=1, columnspan=3, sticky="w")
