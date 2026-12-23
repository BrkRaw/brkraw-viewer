"""The collapsible "Timecourse" panel under the viewports of the Viewer tab.

One shared plot area (the plot over the whole body height, and to its right one column with the statistics
table, the Y axis control and Export CSV) under a real tab strip (a ttk.Notebook, styled like the tabs of the main window): "Voxel" (the crosshair voxel timecourse),
a "Labels" tab while there is a label layer, one tab per ROI (colour swatch, label and a close mark inside the tab) and a last "+" tab that adds the next ROI. A
slim handle over the whole width at the top edge folds and unfolds the panel (like the right side panel's handle).

Each tab owns a *page*: an object with the plot-like API the controller already uses for the old ROI plot
windows (``set_message``, ``set_lines``, ``set_vline``, ``set_stats``, ``set_panel``, ``set_title``,
``colour``). A page remembers its last drawing; only the selected page draws on the shared plot, and
selecting a tab replays the page's last drawing. The panel never talks to the data: the controller
registers pages and reacts to ``on_select`` / ``on_delete`` / ``on_add`` / ``on_click`` / ``on_export`` /
``on_capture``.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Callable, Optional

from brkraw_viewer.ui.components.plotter import LineStyle, PlotCanvas, PlotMeta
from brkraw_viewer.ui.components.yrange import YRangeColumn

VOXEL = "voxel"
LABELS = "labels"  # the label plot tab: its own widgets instead of the shared plot
VOXEL_COLOUR = "#3b6ea5"
STATS_WRAP = 190  # px; wrap of a free text line in the statistics column
MORE_WIDTH = 5  # characters of the "hidden tabs" button
MORE_GAP = 2  # pixels between that button and the statistics column under it
CLOSE_MARK = "\u00d7"
CLOSE_MARK_HOT = "\u2716"
TAB_PAD_X = 8
STRIP_Y = 8  # px below the top edge of the notebook: inside the tab strip
FOLD_OPEN = "\u25be"
FOLD_FOLDED = "\u25b4"
TIP_OPEN = "Hide timecourse"
TIP_FOLDED = "Show timecourse"
LEGEND = "mean \u00b1 SEM"
LEGEND_TIP = "Shaded band: mean +/- 1 SEM (SD / sqrt(n finite voxels))"

# short names of the statistics lines (``core.roi.format_series_statistics``) and what each one computes
STAT_NAMES = {
    "n voxels": "Voxels",
    "temporal mean": "Mean",
    "temporal sd": "SD",
    "min (of mean)": "Min",
    "max (of mean)": "Max",
    "min": "Min",
    "max": "Max",
    "mean": "Mean",
    "sd": "SD",
    "tsnr": "tSNR",
    "n finite per frame": "Finite",
}
STAT_TIPS = {
    "Voxels": "Number of voxels in the ROI mask.",
    "Mean": "Temporal mean: the mean over the frames of the ROI mean curve (frames whose mean is not finite are left out).",
    "SD": "Temporal SD: the sample standard deviation (n - 1) over the frames of the ROI mean curve; 0 for a single frame.",
    "Min": "Lowest value of the ROI mean curve over the frames.",
    "Max": "Highest value of the ROI mean curve over the frames.",
    "tSNR": "Temporal mean divided by temporal SD of the ROI mean curve; - when the SD is 0 or undefined.",
    "Finite": "Least to most finite (non-NaN) voxels the ROI has in a frame.",
}


def format_stat_value(text: str) -> str:
    """Thousands separators and at most 6 significant digits; whole numbers in full; other text unchanged."""
    raw = str(text).strip()
    try:
        v = float(raw.replace(",", ""))
    except ValueError:
        return raw
    if not math.isfinite(v):
        return raw
    if v.is_integer() and abs(v) < 1e15:
        return f"{int(v):,}"
    if abs(v) >= 1e6:
        return f"{v:,.0f}"
    return f"{v:,.6g}"


def parse_stat_line(line: str) -> Optional[tuple[str, str]]:
    """(short name, formatted value) of a "name: value" line, None for any other line (free text)."""
    name, sep, value = str(line).partition(":")
    name, value = name.strip(), value.strip()
    if not sep or not name or not value or len(name) > 24 or len(value) > 24:
        return None
    short = STAT_NAMES.get(name.lower(), name)
    return short, format_stat_value(value)


def _auto_range(args: tuple) -> Optional[tuple[float, float]]:
    """The y range an Auto plot of these ``set_lines`` arguments uses (data and band), None without data."""
    try:
        _x, ys, _meta, _fmt, band, _xlim, _lost = args
        vals = [float(v) for y in ys for v in y if math.isfinite(float(v))]
        if band is not None:
            vals += [float(v) for seq in band for v in seq if math.isfinite(float(v))]
    except (TypeError, ValueError):
        return None
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    return (lo, hi + 1.0) if hi == lo else (lo, hi)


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
    def yrange(self) -> YRangeColumn:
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

        # fold handle over the whole width at the top edge, then the tab strip (the body hangs inside the notebook)
        self.fold_handle = ttk.Button(self, text=FOLD_FOLDED, command=self.toggle)
        self.fold_handle.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        self.fold_button = self.fold_handle  # old name
        self.fold_tip = TIP_FOLDED
        self._tip = _Tip(self.fold_handle, lambda: self.fold_tip)
        style = ttk.Style(self)
        try:
            style.configure("Timecourse.BrkRaw.TNotebook", padding=0)
            style.configure("Timecourse.BrkRaw.TNotebook.Tab", padding=(TAB_PAD_X, 2))
        except tk.TclError:
            pass
        self.tabs = ttk.Notebook(self, style="Timecourse.BrkRaw.TNotebook", width=1, height=1, padding=0)
        self.caption_var = tk.StringVar(master=self, value="")  # the plot title carries the caption; not shown twice
        self._busy = False
        self._fit_job: Optional[str] = None
        self._hot: Optional[str] = None
        self._mark_w = int(tkfont.nametofont("TkDefaultFont").measure(CLOSE_MARK_HOT)) + TAB_PAD_X + 4
        self._plus_frame = ttk.Frame(self.tabs, width=1, height=1)
        self.tabs.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.tabs.bind("<ButtonPress-1>", self._on_tab_press, add="+")
        self.tabs.bind("<Motion>", self._on_tab_motion, add="+")
        self.tabs.bind("<Leave>", lambda _e: self._set_hot(None), add="+")
        self.tabs.bind("<MouseWheel>", self._on_tab_wheel, add="+")
        self.tabs.bind("<Button-4>", lambda e: self._step_tab(-1), add="+")
        self.tabs.bind("<Button-5>", lambda e: self._step_tab(1), add="+")
        self.tabs.bind("<Configure>", lambda _e: self._fit_later(), add="+")

        # body: the plot over the whole height, and one column to its right
        self.body = ttk.Frame(self.tabs)
        self.legend_var = tk.StringVar(master=self, value=LEGEND)
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        self.plot = PlotCanvas(self.body)
        self.stats_var = tk.StringVar(master=self, value="")
        self.stats_label = ttk.Label(self.body, textvariable=self.stats_var, justify="left", anchor="nw")
        self.legend_label = tk.Label(
            self.plot._canvas,
            textvariable=self.legend_var,
            font=("TkDefaultFont", 8),
            bg=self.plot.theme.background,
            fg=self.plot.theme.text,
            bd=0,
            padx=2,
            pady=0,
        )
        self._legend_tip = _Tip(self.legend_label, lambda: LEGEND_TIP)
        self.bar = ttk.Frame(self.body)
        self.panel_var = tk.StringVar(master=self, value="")
        self.export_button = ttk.Button(self.bar, text="Export CSV", command=self._export)
        self.export_button.pack(side=tk.BOTTOM, fill="x", padx=8, pady=(2, 4))
        self.yrange = YRangeColumn(self.bar, self._y_changed)
        self.yrange.pack(side=tk.BOTTOM, fill="x", padx=8, pady=2)
        self._stats_sep = ttk.Separator(self.bar, orient="horizontal")
        self._stats_sep.pack(side=tk.BOTTOM, fill="x", padx=8, pady=3)
        self.stats_grid = ttk.Frame(self.bar)
        self.stats_grid.pack(side=tk.TOP, fill="x", padx=8, pady=(4, 2))
        self._stats_tip_text = ""
        self._stats_tip = _Tip(self.stats_grid, lambda: self._stats_tip_text)
        self._stats_key: Optional[tuple] = None
        self._visible_rows: Optional[int] = None
        self._stats_all: list[tuple[Optional[str], str]] = []
        self._compact = False
        self._stat_cells: list[tuple[ttk.Label, ttk.Label]] = []
        self._free_labels: list[ttk.Label] = []
        self._relayout_job: Optional[str] = None
        self.panel_var.trace_add("write", lambda *_a: self._rebuild_stats())
        self.bar.grid(row=0, column=1, sticky="ns")
        self.plot.grid(row=0, column=0, sticky="nsew")
        self.body.bind("<Configure>", self._on_body_configure, add="+")
        if on_click is not None:
            self.plot.set_on_click(on_click)
        self.plot.enable_capture(self._capture)
        self.plot.set_message("No data")

        # the button at the right end of the strip that lists every tab when some are hidden
        self.more_button = ttk.Button(self, text="", width=MORE_WIDTH, command=self._post_more)
        self.more_menu = tk.Menu(self, tearoff=0)
        self._more_choice = tk.StringVar(master=self, value=VOXEL)
        self._hidden = 0

        self.voxel = self._make_page(VOXEL, label="Voxel", colour=VOXEL_COLOUR)
        self.tabs.add(self._plus_frame, text="+")
        self._place_body(self._tabs[VOXEL]["frame"])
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
        """Height of the panel while folded: the handle only."""
        self.update_idletasks()
        return int(self.fold_handle.winfo_reqheight() + 2)

    def _sync_fold(self) -> None:
        if self.folded:
            self.tabs.grid_remove()
        else:
            self.tabs.grid(row=1, column=0, sticky="nsew")
            self._fit_later()
        self.fold_handle.configure(text=(FOLD_FOLDED if self.folded else FOLD_OPEN))
        self.fold_tip = TIP_FOLDED if self.folded else TIP_OPEN
        if self.on_fold is not None:
            self.on_fold(self.folded)

    # ----- pages and tabs -----

    def _tab_text(self, key: str, hot: bool = False) -> str:
        page = self.pages[key]
        if key in (VOXEL, LABELS):
            return page.label
        return f"{page.label}  {CLOSE_MARK_HOT if hot else CLOSE_MARK}"

    def _make_page(self, key: str, *, label: str, colour: str, on_export=None, on_capture=None) -> TimecoursePage:
        page = TimecoursePage(self, key, label=label, colour=colour, on_export=on_export, on_capture=on_capture)
        self.pages[key] = page
        frame = ttk.Frame(self.tabs, width=1, height=1)
        entry: dict[str, Any] = {"frame": frame}
        self._tabs[key] = entry
        kw: dict[str, Any] = {"text": self._tab_text(key)}
        if key not in (VOXEL, LABELS):
            kw.update(image=self._swatch(colour), compound="left")
        if key == VOXEL or not self.tabs.tabs():
            self.tabs.add(frame, **kw)
        elif key == LABELS:
            self.tabs.insert(1, frame, **kw)  # right after Voxel, before the ROI tabs
        else:
            self.tabs.insert(str(self._plus_frame), frame, **kw)
        return page

    def _swatch(self, colour: str) -> tk.PhotoImage:
        img = self._swatches.get(colour)
        if img is None:
            img = tk.PhotoImage(master=self, width=12, height=10)
            img.put(colour, to=(0, 0, 12, 10))
            self._swatches[colour] = img
        return img

    def _place_body(self, frame: tk.Misc) -> None:
        self.body.place(in_=frame, x=0, y=0, relwidth=1, relheight=1)
        self.body.lift()

    def _key_of(self, path: str) -> Optional[str]:
        for key, entry in self._tabs.items():
            if str(entry["frame"]) == str(path):
                return key
        return None

    def _on_tab_changed(self, _event: Optional[tk.Event] = None) -> None:
        if self._busy:
            return
        sel = str(self.tabs.select())
        if sel == str(self._plus_frame):
            self._busy = True
            try:
                self.tabs.select(self._tabs[self.current]["frame"])  # "+" never stays selected
            finally:
                self._busy = False
            self._add_clicked()
            return
        key = self._key_of(sel)
        if key is not None and key != self.current:
            self.select(key)

    # ----- tab strip hit tests (the notebook knows only which tab is under a point) -----

    def _index_at(self, x: int, y: int) -> Optional[int]:
        try:
            return int(self.tabs.index(f"@{int(x)},{int(y)}"))
        except (tk.TclError, ValueError):
            return None

    def _span(self, key: str) -> Optional[tuple[int, int]]:
        """Left and right pixel of a tab in the strip (a scan; None while hidden or unmapped)."""
        target = int(self.tabs.index(self._tabs[key]["frame"]))
        x0 = x1 = None
        for x in range(0, int(self.tabs.winfo_width())):
            if self._index_at(x, STRIP_Y) == target:
                if x0 is None:
                    x0 = x
                x1 = x
            elif x0 is not None:
                break
        if x0 is None or x1 is None:
            return None
        return x0, x1

    def tab_box(self, key: str) -> Optional[tuple[int, int, int]]:
        """(left, right, y) in the notebook's coordinates, for scripts and tests that click the real widget."""
        span = self._span(key)
        return None if span is None else (span[0], span[1], STRIP_Y)

    def close_mark_point(self, key: str) -> Optional[tuple[int, int]]:
        span = self._span(key)
        if span is None or key == VOXEL:
            return None
        return span[1] - self._mark_w // 2 - 2, STRIP_Y

    def _over_mark(self, x: int, y: int) -> Optional[str]:
        idx = self._index_at(x, y)
        if idx is None:
            return None
        for key in self.roi_keys():
            if int(self.tabs.index(self._tabs[key]["frame"])) == idx:
                right = x
                limit = int(self.tabs.winfo_width())
                while right + 1 < limit and self._index_at(right + 1, y) == idx:
                    right += 1
                return key if x >= right - self._mark_w else None
        return None

    def _on_tab_press(self, event: tk.Event) -> Optional[str]:
        key = self._over_mark(event.x, event.y)
        if key is None:
            return None  # the default binding selects the tab
        self._set_hot(None)
        self._delete_clicked(key)
        return "break"

    def _on_tab_motion(self, event: tk.Event) -> None:
        self._set_hot(self._over_mark(event.x, event.y))

    def _set_hot(self, key: Optional[str]) -> None:
        if key == self._hot:
            return
        old, self._hot = self._hot, key
        if old in self._tabs and old in self.pages:
            self.tabs.tab(self._tabs[old]["frame"], text=self._tab_text(old))
        if key is not None and key in self._tabs:
            self.tabs.tab(self._tabs[key]["frame"], text=self._tab_text(key, hot=True))
        try:
            self.tabs.configure(cursor="hand2" if key is not None else "")
        except tk.TclError:
            pass

    def _on_tab_wheel(self, event: tk.Event) -> None:
        self._step_tab(-1 if int(getattr(event, "delta", 0)) > 0 else 1)

    def _step_tab(self, step: int) -> None:
        keys = self.tab_keys()
        if self.current not in keys:
            return
        i = max(0, min(len(keys) - 1, keys.index(self.current) + step))
        self.select(keys[i])

    def _fit_later(self) -> None:
        if self._fit_job is None:
            try:
                self._fit_job = self.after_idle(self._fit_tabs)
            except tk.TclError:
                self._fit_job = None

    def _fit_tabs(self) -> None:
        """Many tabs: hide the ROI tabs far from the selected tab until the strip fits; a button lists them all.

        The Voxel and Labels tabs are never hidden."""
        self._fit_job = None
        try:
            if self.folded or not self.winfo_exists() or int(self.tabs.winfo_width()) <= 40:
                self.more_button.place_forget()
                return
            keys = self.tab_keys()
            for k in keys:
                self.tabs.tab(self._tabs[k]["frame"], state="normal")
            self.update_idletasks()
            width = int(self.tabs.winfo_width())

            def over(edge: int) -> bool:
                return self._index_at(edge, STRIP_Y) is not None

            self._hidden = 0
            if over(width - 3):
                edge = width - 3 - int(self.more_button.winfo_reqwidth()) - 4
                cur = keys.index(self.current) if self.current in keys else 0
                first = 2 if LABELS in self.pages else 1  # Voxel and Labels stay
                i = first
                while over(edge) and i < cur:
                    self.tabs.tab(self._tabs[keys[i]]["frame"], state="hidden")
                    i += 1
                    self.update_idletasks()
                j = len(keys) - 1
                while over(edge) and j > max(cur, first - 1):
                    self.tabs.tab(self._tabs[keys[j]]["frame"], state="hidden")
                    j -= 1
                    self.update_idletasks()
                self._hidden = (i - first) + (len(keys) - 1 - j)
            self._rebuild_more()
            if self._hidden:
                self.more_button.configure(text=f"{FOLD_OPEN} {self._hidden}")
                self.more_button.place(in_=self.tabs, relx=1.0, x=-2, y=0, anchor="ne", height=self._more_height())
                self.more_button.lift()
            else:
                self.more_button.place_forget()
        except tk.TclError:
            return

    def _more_height(self) -> int:
        """Height of the hidden-tabs button: it ends ``MORE_GAP`` above the body (plot and statistics)."""
        strip = int(self.body.winfo_rooty()) - int(self.tabs.winfo_rooty())
        height = int(self.more_button.winfo_reqheight())
        return min(height, strip - MORE_GAP) if strip > MORE_GAP else height

    def hidden_tabs(self) -> int:
        """How many tabs the strip hides (the number on the button)."""
        return self._hidden

    def _rebuild_more(self) -> None:
        """The menu of every tab (Voxel and the ROIs in order, with their colour); the present one is marked."""
        menu = self.more_menu
        menu.delete(0, "end")
        self._more_choice.set(self.current)
        try:
            line = int(tkfont.nametofont("TkMenuFont").metrics("linespace")) + 8
        except tk.TclError:
            line = 24
        per_column = max(8, (int(self.winfo_screenheight()) - 120) // max(line, 1))
        for n, key in enumerate(self.tab_keys()):
            page = self.pages[key]
            kw: dict[str, Any] = {}
            if key not in (VOXEL, LABELS):
                kw.update(image=self._swatch(page.colour), compound="left")
            if n and n % per_column == 0:
                kw["columnbreak"] = 1
            menu.add_radiobutton(
                label=page.label, variable=self._more_choice, value=key, command=lambda k=key: self.select(k), **kw
            )

    def _post_more(self) -> None:
        self._rebuild_more()
        b = self.more_button
        try:
            self.more_menu.tk_popup(int(b.winfo_rootx()), int(b.winfo_rooty()) + int(b.winfo_height()))
        finally:
            self.more_menu.grab_release()

    def _recolour(self, page: TimecoursePage) -> None:
        entry = self._tabs.get(page.key)
        if entry is not None and page.key not in (VOXEL, LABELS):
            self.tabs.tab(entry["frame"], image=self._swatch(page.colour))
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
        first = not self.roi_keys()
        page = self._make_page(key, label=label, colour=colour, on_export=on_export, on_capture=on_capture)
        if first:
            self.unfold()  # the first ROI unfolds the panel; a panel the user folded stays folded
        self._fit_later()
        return page

    def add_labels(self, make_view: Callable[[tk.Misc, Callable[[], bool]], tk.Widget]) -> tk.Widget:
        """The "Labels" tab; ``make_view(parent, is_shown)`` builds its content once. Returns the content."""
        if LABELS not in self.pages:
            self._make_page(LABELS, label="Labels", colour=VOXEL_COLOUR)
            entry = self._tabs[LABELS]
            view = make_view(entry["frame"], lambda: not self.folded and self.current == LABELS)
            view.place(x=0, y=0, relwidth=1, relheight=1)
            entry["view"] = view
            self._fit_later()
        return self._tabs[LABELS]["view"]

    def remove_labels(self) -> None:
        if LABELS in self.pages:
            self.remove_page(LABELS)  # destroys the tab's frame and the content with it

    def remove_page(self, key: str) -> None:
        if key == self.current and key in self.pages:
            self.select(VOXEL, notify=False)  # the controller decides what is shown next
        page = self.pages.pop(key, None)
        entry = self._tabs.pop(key, None)
        if page is not None:
            page._alive = False
        if self._hot == key:
            self._hot = None
        if entry is not None:
            try:
                self.tabs.forget(entry["frame"])
                entry["frame"].destroy()
            except tk.TclError:
                pass
        self._fit_later()

    def select(self, key: str, notify: bool = True) -> None:
        """Show the tab ``key`` (idempotent); the controller hears about a change through ``on_select``."""
        if key not in self.pages:
            key = VOXEL
        changed = key != self.current
        self.current = key
        frame = self._tabs[key]["frame"]
        self._busy = True
        try:
            self.tabs.tab(frame, state="normal")  # a tab the strip hid is shown when it is chosen
            self.tabs.select(frame)
        finally:
            self._busy = False
        if key == LABELS:
            self.body.place_forget()  # the tab has its own content
        else:
            self._place_body(frame)
        page = self.pages[key]
        self.set_caption(page.title if key not in (VOXEL, LABELS) else "")
        self._render(page)
        self._fit_later()
        if changed and notify and self._on_select is not None:
            self._on_select(key)

    def set_caption(self, text: str) -> None:
        self.caption_var.set(text)

    def roi_keys(self) -> list[str]:
        return [k for k in self.pages if k not in (VOXEL, LABELS)]

    def tab_keys(self) -> list[str]:
        """Every tab in strip order: Voxel, Labels (when present), the ROIs."""
        return [VOXEL] + ([LABELS] if LABELS in self.pages else []) + self.roi_keys()

    # ----- drawing -----

    def _render(self, page: TimecoursePage) -> None:
        if page.key == LABELS:
            return
        kind, args, _kw = page._draw
        self.export_button.configure(state="normal" if page.on_export is not None else "disabled")
        if kind == "stats":
            self.plot.grid_remove()
            self.bar.grid_remove()
            self.stats_var.set(args[0])
            self.stats_label.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=10, pady=6)
            self._show_band_label(False)
            return
        if self.stats_label.winfo_manager():
            self.stats_label.grid_remove()
        if not self.bar.winfo_manager():
            self.bar.grid()
        if not self.plot.winfo_manager():
            self.plot.grid()
        self.panel_var.set(page._panel_text)
        if kind == "message":
            self._last_lines = None
            self.plot.set_message(args[0])
            self.panel_var.set("")
            self.yrange.set_in_use(None)
            self._show_band_label(False)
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
        self.yrange.set_in_use(self.yrange.ylim or _auto_range(args))
        self._show_band_label(band is not None)

    def _show_band_label(self, on: bool) -> None:
        """"mean +/- SEM" at the lower right of the plot, left of the screenshot icon, only while a band is drawn."""
        if on:
            self.legend_label.place(relx=1.0, rely=1.0, x=-24, y=-4, anchor="se")
            self.legend_label.lift()
        else:
            self.legend_label.place_forget()

    def _y_changed(self) -> None:
        page = self.pages.get(self.current)
        if page is not None:
            self._render(page)

    def _on_body_configure(self, event: tk.Event) -> None:
        self._relayout_later()

    def _rebuild_stats(self) -> None:
        """The statistics table from ``panel_var``: "name: value" lines in two columns, other lines over both.

        Nothing is done when the text is the same; when only the numbers changed the label texts are set in place.
        """
        parsed_lines: list[tuple[Optional[tuple[str, str]], str]] = []
        for line in self.panel_var.get().splitlines():
            if not line.strip():
                continue
            parsed_lines.append((parse_stat_line(line), line.strip()))
        kinds = tuple(p is None for p, _l in parsed_lines)
        names = tuple(p[0] if p is not None else "" for p, _l in parsed_lines)
        values = tuple(p[1] if p is not None else l for p, l in parsed_lines)
        key = (kinds, names, values)
        if key == self._stats_key:
            return
        old = self._stats_key
        self._stats_key = key
        self._stats_all = [(None, v) if free else (nm, v) for free, nm, v in zip(kinds, names, values)]
        if old is not None and old[0] == kinds and old[1] == names:
            si = fi = 0
            for free, v in zip(kinds, values):
                if free:
                    self._free_labels[fi].configure(text=v)
                    fi += 1
                else:
                    self._stat_cells[si][1].configure(text=v)
                    si += 1
            self._update_stats_tip()
            return
        for w in self.stats_grid.winfo_children():
            w.destroy()
        self._stat_cells = []
        self._free_labels = []
        for (parsed, text) in parsed_lines:
            if parsed is None:
                lab = ttk.Label(self.stats_grid, text=text, justify="left", anchor="w", wraplength=STATS_WRAP)
                self._free_labels.append(lab)
                continue
            name, value = parsed
            n_lab = ttk.Label(self.stats_grid, text=name, anchor="w")
            v_lab = ttk.Label(self.stats_grid, text=value, anchor="e")
            tip = STAT_TIPS.get(name)
            if tip:
                _Tip(n_lab, lambda t=tip: t)
            self._stat_cells.append((n_lab, v_lab))
        self._visible_rows = None
        self._layout_stats()
        self._update_stats_tip()
        self._relayout_later()

    def _update_stats_tip(self) -> None:
        """The tooltip of the table lists every row while some are not shown."""
        shown = self._visible_rows
        if shown is None or shown >= len(self._stat_cells) + len(self._free_labels):
            self._stats_tip_text = ""
            return
        rows = [f"{nm}: {v}" if nm is not None else v for nm, v in self._stats_all]
        self._stats_tip_text = "\n".join(rows)

    def _layout_stats(self) -> None:
        """Grid the table: one pair per row, or (compact) two pairs side by side; rows past ``_visible_rows`` are hidden."""
        g = self.stats_grid
        for n_lab, v_lab in self._stat_cells:
            n_lab.grid_forget()
            v_lab.grid_forget()
        for lab in self._free_labels:
            lab.grid_forget()
        n = len(self._stat_cells)
        per_col = (n + 1) // 2 if self._compact else n
        limit = self._visible_rows
        for i, (n_lab, v_lab) in enumerate(self._stat_cells):
            if limit is not None and i >= limit:
                continue
            row, pair = (i % per_col, i // per_col) if per_col else (i, 0)
            base = pair * 3
            n_lab.grid(row=row, column=base, sticky="w", padx=(0, 10) if pair == 0 else (0, 6))
            v_lab.grid(row=row, column=base + 1, sticky="e", padx=(0, 0))
            if pair == 1:
                n_lab.grid_configure(padx=(14, 6))
        span = 5 if self._compact else 2
        for k, lab in enumerate(self._free_labels):
            if limit is not None and n + k >= limit:
                continue
            lab.grid(row=per_col + k, column=0, columnspan=span, sticky="w", pady=(2, 0))
        g.columnconfigure(1, weight=1)
        g.columnconfigure(4, weight=1)

    def _relayout_later(self) -> None:
        if self._relayout_job is None:
            try:
                self._relayout_job = self.after_idle(self._relayout)
            except tk.TclError:
                self._relayout_job = None

    def stats_compact(self) -> bool:
        """True while the statistics sit in two pairs of columns (a low body)."""
        return self._compact

    def stats_rows_shown(self) -> int:
        """How many statistic rows (names and free lines) are shown."""
        total = len(self._stat_cells) + len(self._free_labels)
        return total if self._visible_rows is None else min(total, self._visible_rows)

    def _relayout(self) -> None:
        """Choose the table layout from the room: one column; two pairs; or the rows that fit whole (T6)."""
        self._relayout_job = None
        try:
            if self.folded or not self.winfo_exists() or not self.bar.winfo_ismapped():
                return
            body_h, body_w = int(self.body.winfo_height()), int(self.body.winfo_width())
            if body_h <= 1 or body_w <= 1:
                return
            self.bar.update_idletasks()
            n = len(self._stat_cells)
            total = n + len(self._free_labels)
            row_h = max([n_lab.winfo_reqheight() for n_lab, _v in self._stat_cells] or [0])
            free_h = [int(lab.winfo_reqheight()) + 2 for lab in self._free_labels]
            fixed_h = (
                int(self.export_button.winfo_reqheight()) + 6
                + int(self.yrange.winfo_reqheight()) + 4
                + int(self._stats_sep.winfo_reqheight()) + 6
                + 6
            )
            avail = body_h - fixed_h

            def rows_h(k: int, per_col: int) -> int:
                h = min(min(k, n), per_col) * row_h
                return h + sum(free_h[: max(0, k - n)])

            def fitting() -> int:
                best = 0
                for k in range(1, total + 1):
                    if rows_h(k, n) <= avail:
                        best = k
                    else:
                        break
                return best

            compact, visible = False, None
            if rows_h(total, n) > avail:
                cells_w = max([a.winfo_reqwidth() + b.winfo_reqwidth() for a, b in self._stat_cells] or [0])
                compact_w = max(2 * cells_w + 40, int(self.yrange.winfo_reqwidth()) + 16) + 16
                need_plot = max(body_w // 2, 240)
                if n >= 2 and body_w - compact_w >= need_plot and rows_h(total, (n + 1) // 2) <= avail:
                    compact = True
                else:
                    visible = fitting()
            if compact != self._compact or visible != self._visible_rows:
                self._compact = compact
                self._visible_rows = visible
                self._layout_stats()
                self._update_stats_tip()
        except tk.TclError:
            return

    # ----- user actions -----

    def _add_clicked(self) -> None:
        if self._on_add is not None:
            self._on_add()

    def _delete_clicked(self, key: str) -> None:
        if key in (VOXEL, LABELS):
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


class _Tip:
    """A small hover tooltip (text from a callable, shown after a short delay)."""

    def __init__(self, widget: tk.Misc, text: Callable[[], str], delay: int = 600) -> None:
        self.widget = widget
        self.text = text
        self.delay = delay
        self._job: Optional[str] = None
        self._win: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, _e: Optional[tk.Event] = None) -> None:
        self._leave()
        self._job = self.widget.after(self.delay, self._show)

    def _show(self) -> None:
        self._job = None
        try:
            win = tk.Toplevel(self.widget)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{self.widget.winfo_rootx() + 12}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 2}")
            tk.Label(win, text=self.text(), background="#ffffe0", relief="solid", borderwidth=1).pack()
            self._win = win
        except tk.TclError:
            self._win = None

    def _leave(self, _e: Optional[tk.Event] = None) -> None:
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
