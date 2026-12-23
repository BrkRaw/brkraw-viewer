from __future__ import annotations


from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

import tkinter as tk
from tkinter import ttk


# ----------------------------
# Small, fast plotter component
# ----------------------------
#
# Philosophy:
# - This is a UI component only (rendering). Do not do heavy processing here.
# - Controllers/workers should compute y, x, hist bins, FFT, ROI time-series, etc.
# - PlotCanvas takes ready-to-draw arrays and renders them quickly on a Tk Canvas.
#
# Performance notes:
# - Redraws are coalesced via after() (throttle) so frequent updates do not freeze UI.
# - Line data is downsampled to approximately the canvas width.


@dataclass(frozen=True)
class LineStyle:
    color: str = "#6aa6ff"
    width: int = 2
    alpha: float = 1.0  # reserved for future use


@dataclass(frozen=True)
class PlotTheme:
    background: str = "#111111"
    grid: str = "#2a2a2a"
    axis: str = "#888888"
    text: str = "#dddddd"
    tick: str = "#bbbbbb"
    border: str = "#333333"


@dataclass
class PlotMeta:
    title: str = ""
    x_label: str = ""
    y_label: str = ""


class PlotCanvas(ttk.Frame):
    """Canvas-based plot widget.

    Modes:
    - lines: multi-trace line plot
    - hist: histogram
    - bars: bar chart
    - message: text only

    This widget is intended to be embedded in tabs/panels and updated by a controller.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        theme: PlotTheme | None = None,
        throttle_ms: int = 16,
        max_points_factor: float = 2.0,
    ) -> None:
        super().__init__(master)
        self.theme = theme or PlotTheme()
        self.throttle_ms = int(throttle_ms)
        self.max_points_factor = float(max_points_factor)

        self._canvas = tk.Canvas(
            self,
            highlightthickness=0,
            background=self.theme.background,
            bd=0,
        )
        self._canvas.pack(fill="both", expand=True)

        # State
        self._mode: str = "message"
        self._meta = PlotMeta()

        self._message: str = ""

        # Lines
        self._x: Optional[Sequence[float]] = None
        self._ys: list[Sequence[float]] = []
        self._line_styles: list[LineStyle] = []
        self._invert_x: bool = False
        self._xlim: Optional[Tuple[float, float]] = None
        self._ylim: Optional[Tuple[float, float]] = None
        self._bands: list[Tuple[Sequence[float], Sequence[float], str]] = []  # (low, high, colour)
        # frames never acquired: (first lost x, last lost x), shaded grey and labelled "data lost"
        self._lost: Optional[Tuple[float, float]] = None
        self._markers: list = []  # (start, end|None, "#rrggbb", label|None)
        self._lost_tip_text = ""
        self._lost_tip = None

        # Hist
        self._hist_bins: Optional[Sequence[float]] = None  # bin edges
        self._hist_counts: Optional[Sequence[float]] = None

        # Bars
        self._bar_labels: list[str] = []
        self._bar_heights: Optional[Sequence[float]] = None
        self._vline_x: Optional[float] = None
        self._x_fmt: Optional[Callable[[float], str]] = None
        self._y_fmt: Optional[Callable[[float], str]] = None
        self._on_click: Optional[Callable[[float], None]] = None
        self._last_plot_bounds: Optional[Tuple[int, int, int, int]] = None
        self._last_x_bounds: Optional[Tuple[float, float]] = None
        self._x_gap: int = X_TICK_GAP_PX
        # texts a very low canvas has room for: title, x title, x ticks, y ticks
        self._show_title = self._show_x_title = self._show_x_ticks = self._show_y_ticks = True
        self._capture_btn: Optional[tk.Widget] = None
        self._capture_icon: Optional[tk.PhotoImage] = None

        # Redraw coalescing
        self._redraw_job: Optional[str] = None
        self._dirty: bool = False

        # Bind resize
        self._canvas.bind("<Configure>", self._on_configure)
        self._canvas.bind("<Button-1>", self._on_click_event)

        # Initial
        self.set_message("No data")

    # -----------------
    # Public small API
    # -----------------

    def set_message(self, text: str) -> None:
        self._mode = "message"
        self._message = text
        self._last_plot_bounds = None
        self._last_x_bounds = None
        self._schedule_redraw()

    def set_vline(self, x: Optional[float]) -> None:
        self._vline_x = x
        self._schedule_redraw()

    def set_on_click(self, handler: Optional[Callable[[float], None]]) -> None:
        self._on_click = handler

    def enable_capture(self, command: Optional[Callable[[], None]]) -> None:
        if self._capture_btn is not None:
            try:
                self._capture_btn.destroy()
            except Exception:
                pass
            self._capture_btn = None
        if command is None:
            return
        try:
            from ..assets import load_icon
            from ..components.icon_button import IconButton

            self._capture_icon = load_icon("viewport-capture.png", size=(12, 12), invert=True, master=self)
            if self._capture_icon is not None:
                self._capture_btn = IconButton(
                    self._canvas,
                    image=self._capture_icon,
                    command=command,
                    bg=self.theme.background,
                )
        except Exception:
            self._capture_icon = None
            self._capture_btn = None
        if self._capture_btn is None:
            self._capture_btn = tk.Button(
                self._canvas,
                text="Save",
                width=4,
                height=1,
                font=("TkDefaultFont", 9),
                bg=self.theme.background,
                fg="#f6f6f6",
                activebackground="#3a3a3a",
                activeforeground="#ffff00",
                highlightthickness=0,
                borderwidth=0,
                command=command,
            )
        self._capture_btn.place(relx=1.0, rely=1.0, x=-4, y=-4, anchor="se")
        self._schedule_redraw()

    def capture_to_file(self, path: str) -> bool:
        try:
            self._canvas.update_idletasks()
            x = self._canvas.winfo_rootx()
            y = self._canvas.winfo_rooty()
            w = self._canvas.winfo_width()
            h = self._canvas.winfo_height()
            from PIL import ImageGrab

            img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
            img.save(path)
            return True
        except Exception:
            pass
        try:
            import io
            from PIL import Image

            ps = self._canvas.postscript(colormode="color")
            img = Image.open(io.BytesIO(ps.encode("utf-8")))
            img.save(path)
            return True
        except Exception:
            return False
    def clear(self) -> None:
        self._mode = "message"
        self._message = ""
        self._x = None
        self._ys = []
        self._hist_bins = None
        self._hist_counts = None
        self._bar_labels = []
        self._bar_heights = None
        self._xlim = None
        self._ylim = None
        self._schedule_redraw()

    def _show_lost_tip(self, event) -> None:
        self._hide_lost_tip()
        try:
            tip = tk.Toplevel(self._canvas)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 12}")
            tk.Label(tip, text=self._lost_tip_text, background="#ffffe0", foreground="#000000",
                     relief="solid", borderwidth=1).pack()
            self._lost_tip = tip
        except tk.TclError:
            self._lost_tip = None

    def _hide_lost_tip(self, _event=None) -> None:
        tip = getattr(self, "_lost_tip", None)
        self._lost_tip = None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    def set_lines(
        self,
        x: Sequence[float],
        ys: Sequence[Sequence[float]],
        *,
        styles: Optional[Sequence[LineStyle]] = None,
        meta: Optional[PlotMeta] = None,
        invert_x: bool = False,
        xlim: Optional[Tuple[float, float]] = None,
        ylim: Optional[Tuple[float, float]] = None,
        x_fmt: Callable[[float], str] | None = None,
        y_fmt: Callable[[float], str] | None = None,
        bands: Optional[Sequence[Tuple[Sequence[float], Sequence[float], str]]] = None,
        lost: Optional[Tuple[float, float]] = None,
        markers: Optional[Sequence[Tuple[float, Optional[float], str, Optional[str]]]] = None,
    ) -> None:
        self._mode = "lines"
        self._markers = list(markers or [])
        self._lost = None if lost is None else (float(lost[0]), float(lost[1]))
        self._bands = [(lo, hi, col) for lo, hi, col in (bands or [])]
        self._x = x
        self._ys = [y for y in ys]
        self._invert_x = bool(invert_x)
        self._xlim = xlim
        self._ylim = ylim
        self._x_fmt = x_fmt
        self._y_fmt = y_fmt

        self._meta = meta or PlotMeta()

        self._line_styles = []
        if styles is None:
            # Simple default palette (distinct-ish)
            palette = [
                "#6aa6ff",
                "#ffcc66",
                "#7ee081",
                "#ff6a6a",
                "#c792ea",
                "#4dd0e1",
            ]
            for i in range(len(self._ys)):
                self._line_styles.append(LineStyle(color=palette[i % len(palette)], width=2))
        else:
            self._line_styles = [s for s in styles]
            # Extend if fewer styles than traces
            if len(self._line_styles) < len(self._ys):
                last = self._line_styles[-1] if self._line_styles else LineStyle()
                self._line_styles.extend([last] * (len(self._ys) - len(self._line_styles)))

        if not self._ys or not self._x:
            self.set_message("No data")
            return

        self._schedule_redraw()

    def set_hist(
        self,
        bin_edges: Sequence[float],
        counts: Sequence[float],
        *,
        meta: Optional[PlotMeta] = None,
    ) -> None:
        self._mode = "hist"
        self._hist_bins = bin_edges
        self._hist_counts = counts
        self._meta = meta or PlotMeta()
        if not bin_edges or not counts:
            self.set_message("No data")
            return
        self._schedule_redraw()

    def set_bars(
        self,
        labels: Sequence[str],
        heights: Sequence[float],
        *,
        meta: Optional[PlotMeta] = None,
    ) -> None:
        self._mode = "bars"
        self._bar_labels = [str(s) for s in labels]
        self._bar_heights = heights
        self._meta = meta or PlotMeta()
        if not labels or not heights:
            self.set_message("No data")
            return
        self._schedule_redraw()

    def set_viewport(
        self,
        *,
        xlim: Optional[Tuple[float, float]] = None,
        ylim: Optional[Tuple[float, float]] = None,
    ) -> None:
        self._xlim = xlim
        self._ylim = ylim
        self._schedule_redraw()

    # -----------------
    # Event + redraw
    # -----------------

    def _on_configure(self, _e: tk.Event) -> None:
        self._schedule_redraw()

    def _schedule_redraw(self) -> None:
        self._dirty = True
        if self._redraw_job is not None:
            return
        # Coalesce redraws; run at idle so a data/marker change or a size event
        # is drawn on the next event-loop pass (no timer that update() skips).
        self._redraw_job = self.after_idle(self._do_redraw)

    def _do_redraw(self) -> None:
        self._redraw_job = None
        if not self._dirty:
            return
        self._dirty = False

        c = self._canvas
        c.delete("all")

        w = int(c.winfo_width())
        h = int(c.winfo_height())
        if w <= 4 or h <= 4:
            return

        # Layout: the margins follow the measured text, never below the margins of a small font.
        line_h = self._text_size("0g")[1]
        # ticks under the plot start below the lowest y label (centred on the bottom edge)
        self._x_gap = max(X_TICK_GAP_PX, line_h // 2 + 2)
        pad_t = max(28, 6 + line_h + 2) if self._meta.title else max(16, line_h // 2 + 2)
        # under the plot: the tick row, then one row shared by the x title and the widgets placed on the canvas
        overlay_h, overlay_left = self._overlay_box(w)
        last_row = max(line_h + 4 if self._meta.x_label else 0, overlay_h)
        pad_b = max(36, self._x_gap + line_h + 4 + last_row)

        # A canvas too low for all of it leaves texts out, one after the other, instead of cutting them
        # or drawing them over each other: the title, the x title, the x ticks, at last the y ticks.
        self._show_title = self._show_x_title = self._show_x_ticks = self._show_y_ticks = True
        edge = line_h // 2 + 2  # half a y tick label above and below the plot

        def too_low() -> bool:
            return h - pad_t - pad_b < PLOT_MIN_PX

        if too_low() and self._meta.title:
            self._show_title, pad_t = False, edge
        if too_low() and self._meta.x_label:
            self._show_x_title, pad_b = False, self._x_gap + line_h + 4 + overlay_h
        if too_low():
            self._show_x_title, self._show_x_ticks, pad_b = False, False, edge
        if too_low():
            self._show_title, self._show_y_ticks, pad_t, pad_b = False, False, 2, 2

        # The side margins depend on the tick texts, which are known only once drawn: draw, measure,
        # and draw again when a label does not fit.
        pad_l, pad_r = 64, 16
        self._render(w, h, (pad_l, pad_r, pad_t, pad_b), overlay_left)
        need_l, need_r = self._needed_side_pads(w, pad_r)
        if need_l > pad_l or need_r > pad_r:
            c.delete("all")
            self._render(w, h, (max(pad_l, need_l), max(pad_r, need_r), pad_t, pad_b), overlay_left)

    def _text_size(self, text: str) -> Tuple[int, int]:
        """Width and height (px) of ``text`` in the canvas's text font."""
        c = self._canvas
        item = c.create_text(0, 0, text=text, anchor="nw")
        x0, y0, x1, y1 = c.bbox(item)
        c.delete(item)
        return x1 - x0, y1 - y0

    def _fit_text(self, text: str, length: int) -> str:
        """``text``, cut with an ellipsis to ``length`` px; empty when not even three characters fit."""
        if self._text_size(text)[0] <= length:
            return text
        for keep in range(len(text) - 1, 2, -1):
            short = text[:keep] + "\u2026"
            if self._text_size(short)[0] <= length:
                return short
        return ""

    def _overlay_box(self, w: int) -> Tuple[int, int]:
        """Height taken at the bottom and leftmost x of the widgets placed at the lower right of the canvas."""
        height, left = 0, w
        for child in self._canvas.place_slaves():
            info = child.place_info()
            if str(info.get("anchor")) != "se":
                continue
            height = max(height, child.winfo_reqheight() - int(info.get("y") or 0))
            left = min(left, w + int(info.get("x") or 0) - child.winfo_reqwidth())
        return height, left

    def _needed_side_pads(self, w: int, pad_r: int) -> Tuple[int, int]:
        """Left and right margins that keep the drawn tick texts inside the canvas and apart."""
        c = self._canvas
        need_l = need_r = 0
        widths = [box[2] - box[0] for box in map(c.bbox, c.find_withtag("ytick")) if box]
        if widths:
            need_l = max(widths) + Y_TICK_GAP_PX + 2
            if self._meta.y_label:
                need_l += self._text_size(self._meta.y_label)[1] + 8  # the rotated title's column
        rights = [box[2] for box in map(c.bbox, c.find_withtag("xtick")) if box]
        if rights and max(rights) > w - 1:
            need_r = pad_r + max(rights) - (w - 1)
        return need_l, need_r

    def _render(self, w: int, h: int, pads: Tuple[int, int, int, int], overlay_left: int) -> None:
        c = self._canvas
        pad_l, pad_r, pad_t, pad_b = pads
        plot_l = pad_l
        plot_t = pad_t
        plot_r = max(plot_l + 10, w - pad_r)
        plot_b = max(plot_t + 10, h - pad_b)

        # Border
        c.create_rectangle(
            plot_l,
            plot_t,
            plot_r,
            plot_b,
            outline=self.theme.border,
            width=1,
        )

        # Title and labels
        if self._meta.title and self._show_title:
            c.create_text(
                (plot_l + plot_r) // 2,
                6,
                text=self._meta.title,
                fill=self.theme.text,
                anchor="n",
            )

        if self._meta.x_label and self._show_x_title:
            half = (self._text_size(self._meta.x_label)[0] + 1) // 2
            c.create_text(
                max(half, min((plot_l + plot_r) // 2, overlay_left - 4 - half)),
                h - 4,
                text=self._meta.x_label,
                fill=self.theme.tick,
                anchor="s",
            )

        y_title = self._fit_text(self._meta.y_label, plot_b - plot_t) if self._meta.y_label else ""
        if y_title:
            c.create_text(
                4 + (self._text_size(y_title)[1] + 1) // 2,
                (plot_t + plot_b) // 2,
                text=y_title,
                fill=self.theme.tick,
                anchor="center",
                angle=90,
            )

        if self._mode == "message":
            self._draw_message(plot_l, plot_t, plot_r, plot_b)
        elif self._mode == "lines":
            self._draw_lines(plot_l, plot_t, plot_r, plot_b)
        elif self._mode == "hist":
            self._draw_hist(plot_l, plot_t, plot_r, plot_b)
        elif self._mode == "bars":
            self._draw_bars(plot_l, plot_t, plot_r, plot_b)
        else:
            self._draw_message(plot_l, plot_t, plot_r, plot_b)

    # -----------------
    # Drawing helpers
    # -----------------

    def _draw_message(self, l: int, t: int, r: int, b: int) -> None:
        msg = self._message or ""
        self._canvas.create_text(
            (l + r) // 2,
            (t + b) // 2,
            text=msg,
            fill=self.theme.text,
            anchor="center",
        )

    def _draw_grid(
        self,
        l: int,
        t: int,
        r: int,
        b: int,
        *,
        nx: int = 4,
        ny: int = 4,
    ) -> None:
        c = self._canvas
        # Vertical
        for i in range(1, nx):
            x = l + int((r - l) * i / nx)
            c.create_line(x, t, x, b, fill=self.theme.grid, width=1)
        # Horizontal
        for j in range(1, ny):
            y = t + int((b - t) * j / ny)
            c.create_line(l, y, r, y, fill=self.theme.grid, width=1)

    def _draw_ticks(
        self,
        l: int,
        t: int,
        r: int,
        b: int,
        *,
        x_min: float,
        x_max: float,
        y_min: float,
        y_max: float,
        nx: int = 4,
        ny: int = 4,
        x_fmt: Callable[[float], str] | None = None,
        y_fmt: Callable[[float], str] | None = None,
        frame_axis: bool = False,
    ) -> None:
        c = self._canvas
        x_fmt = x_fmt or (lambda v: f"{v:g}")
        span_x = x_max - x_min

        # x labels: a frame axis shows whole frames only (each at its own position);
        # fewer ticks when the plot is too narrow for their texts
        if frame_axis:
            x_fmt = lambda v: str(int(round(v)))  # noqa: E731

        def x_pos(v: float) -> int:
            return l + int(round((r - l) * (v - x_min) / span_x)) if span_x else l

        for count in range(nx, 0, -1):
            if frame_axis:
                x_values = whole_frame_ticks(x_min, x_max, count)
            else:
                x_values = [x_min + span_x * i / count for i in range(count + 1)]
            boxes = [(x_pos(v), self._text_size(x_fmt(v))[0]) for v in x_values]
            if all(abs(p2 - p1) >= (w1 + w2) / 2 + 2 for (p1, w1), (p2, w2) in zip(boxes, boxes[1:])):
                break
        else:
            x_values = x_values[:1]  # not even two ticks fit side by side
        for v in x_values if self._show_x_ticks else []:
            c.create_text(x_pos(v), b + self._x_gap, text=x_fmt(v), fill=self.theme.tick, anchor="n", tags="xtick")

        # y labels: fewer ticks when the plot is low, and distinct labels
        step = max(Y_TICK_MIN_PX, self._text_size("0g")[1] + 4)
        ny = max(1, min(ny, int((b - t) // step)))
        y_values = [y_min + (y_max - y_min) * j / ny for j in range(ny + 1)]
        labels = tick_labels(y_values, y_fmt)
        if b - t < self._text_size("0g")[1] + 2:
            labels = labels[:1]  # not even two labels fit above each other
        for j, text in enumerate(labels if self._show_y_ticks else []):
            y = b - int((b - t) * j / ny)
            c.create_text(l - Y_TICK_GAP_PX, y, text=text, fill=self.theme.tick, anchor="e", tags="ytick")

    def _draw_lines(self, l: int, t: int, r: int, b: int) -> None:
        if self._x is None or not self._ys:
            self._draw_message(l, t, r, b)
            return

        self._draw_grid(l, t, r, b)

        x = self._x
        ys = self._ys

        n = min(len(x), *(len(y) for y in ys))
        if n <= 1:
            self._draw_message(l, t, r, b)
            return

        # Determine limits
        if self._xlim is not None:
            x_min, x_max = float(self._xlim[0]), float(self._xlim[1])
        else:
            x_min, x_max = float(min(x[:n])), float(max(x[:n]))

        if self._ylim is not None:
            y_min, y_max = float(self._ylim[0]), float(self._ylim[1])
        else:
            y_min = float(min(min(y[:n]) for y in ys))
            y_max = float(max(max(y[:n]) for y in ys))
            for lo, hi, _col in self._bands:
                lo_f = [float(v) for v in lo[:n] if math.isfinite(float(v))]
                hi_f = [float(v) for v in hi[:n] if math.isfinite(float(v))]
                if lo_f:
                    y_min = min(y_min, min(lo_f))
                if hi_f:
                    y_max = max(y_max, max(hi_f))

        if x_max == x_min:
            x_max = x_min + 1.0
        if y_max == y_min:
            y_max = y_min + 1.0

        if self._invert_x:
            x_min, x_max = x_max, x_min
        self._last_plot_bounds = (l, t, r, b)
        self._last_x_bounds = (x_min, x_max)

        self._draw_ticks(
            l,
            t,
            r,
            b,
            x_min=x_min,
            x_max=x_max,
            y_min=y_min,
            y_max=y_max,
            x_fmt=self._x_fmt,
            y_fmt=self._y_fmt,
            frame_axis=self._x_fmt is None and str(self._meta.x_label).strip().lower() == "frame",
        )

        # Downsample
        plot_w = max(1, r - l)
        max_points = int(plot_w * self.max_points_factor)
        idx = _downsample_indices(n, max_points)

        # Precompute x pixel positions
        def x_to_px(v: float) -> int:
            return l + int((v - x_min) * (r - l) / (x_max - x_min))

        def y_to_py(v: float) -> int:
            return b - int((v - y_min) * (b - t) / (y_max - y_min))

        # Clip helper
        def in_xrange(v: float) -> bool:
            if not self._invert_x:
                return x_min <= v <= x_max
            return x_max <= v <= x_min

        c = self._canvas
        lo_x, hi_x = min(x_min, x_max), max(x_min, x_max)
        legend: dict = {}
        for m_start, m_end, m_col, m_label in self._markers:
            if m_end is None:
                if lo_x <= m_start <= hi_x:
                    px = x_to_px(m_start)
                    c.create_line(px, t, px, b, fill=m_col, dash=(4, 3), width=1, tags="marker")
                else:
                    continue
            else:
                a, z = max(m_start, lo_x), min(m_end, hi_x)
                if z < a or m_end < lo_x or m_start > hi_x:
                    continue
                pa, pz = sorted((x_to_px(a), x_to_px(z)))
                c.create_rectangle(pa, t, max(pz, pa + 1), b, fill=m_col, outline="", stipple="gray12", tags="marker")
            if m_label:
                legend.setdefault(m_label, m_col)
        for row, (name, col) in enumerate(legend.items()):
            ly = t + 10 + row * 14
            c.create_rectangle(r - 90, ly - 4, r - 82, ly + 4, fill=col, outline="", tags="marker_legend")
            c.create_text(r - 78, ly, text=name, fill=self.theme.text, anchor="w", tags="marker_legend")
        if self._lost is not None:
            first, last = self._lost
            left = max(l, x_to_px(max(first - 0.5, min(x_min, x_max))))
            right = min(r, x_to_px(min(last, max(x_min, x_max))))
            if right > left:
                c.create_rectangle(left, t, right, b, fill="#6a6a6a", outline="", stipple="gray50", tags="lost")
                mark = c.create_text((left + right) // 2, t + 12, text="!", fill=self.theme.text,
                                     font=("TkDefaultFont", 11, "bold"), tags=("lost", "lost_marker"))
                self._lost_tip_text = f"data lost (frames {int(round(first))}..{int(round(last))})"
                c.tag_bind(mark, "<Enter>", self._show_lost_tip)
                c.tag_bind(mark, "<Leave>", self._hide_lost_tip)
        for lo, hi, col in self._bands:
            up: list[int] = []
            down: list[int] = []
            for k in idx:
                xv = float(x[k])
                if not in_xrange(xv) or k >= len(lo) or k >= len(hi):
                    continue
                lv, hv = float(lo[k]), float(hi[k])
                if not (math.isfinite(lv) and math.isfinite(hv)):
                    continue
                px = x_to_px(xv)
                up.extend([px, y_to_py(hv)])
                down = [px, y_to_py(lv)] + down
            if len(up) >= 4:
                c.create_polygon(*up, *down, fill=col, outline="", stipple="gray25")
        for trace_i, y in enumerate(ys):
            style = self._line_styles[trace_i] if trace_i < len(self._line_styles) else LineStyle()

            pts: list[int] = []
            for k in idx:
                xv = float(x[k])
                if not in_xrange(xv):
                    continue
                yv = float(y[k])
                pts.extend([x_to_px(xv), y_to_py(yv)])

            if len(pts) >= 4:
                c.create_line(*pts, fill=style.color, width=style.width, smooth=False)

        if self._vline_x is not None:
            xv = float(self._vline_x)
            if in_xrange(xv):
                px = x_to_px(xv)
                c.create_line(px, t, px, b, fill=self.theme.tick, dash=(2, 3), width=1)
        self._last_plot_bounds = (l, t, r, b)
        self._last_x_bounds = (x_min, x_max)

    def _draw_hist(self, l: int, t: int, r: int, b: int) -> None:
        self._last_plot_bounds = (l, t, r, b)
        self._last_x_bounds = None
        if self._hist_bins is None or self._hist_counts is None:
            self._draw_message(l, t, r, b)
            return

        edges = self._hist_bins
        counts = self._hist_counts
        nb = min(len(edges) - 1, len(counts))
        if nb <= 0:
            self._draw_message(l, t, r, b)
            return

        self._draw_grid(l, t, r, b)

        x_min = float(edges[0])
        x_max = float(edges[nb])
        y_min = 0.0
        y_max = float(max(counts[:nb])) if nb > 0 else 1.0
        if x_max == x_min:
            x_max = x_min + 1.0
        if y_max == y_min:
            y_max = y_min + 1.0

        self._draw_ticks(l, t, r, b, x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)

        def x_to_px(v: float) -> int:
            return l + int((v - x_min) * (r - l) / (x_max - x_min))

        def y_to_py(v: float) -> int:
            return b - int((v - y_min) * (b - t) / (y_max - y_min))

        c = self._canvas
        for i in range(nb):
            x0 = float(edges[i])
            x1 = float(edges[i + 1])
            yv = float(counts[i])
            px0 = x_to_px(x0)
            px1 = x_to_px(x1)
            py1 = y_to_py(yv)
            c.create_rectangle(px0, py1, px1, b, outline="", fill="#6aa6ff")

    def _draw_bars(self, l: int, t: int, r: int, b: int) -> None:
        self._last_plot_bounds = (l, t, r, b)
        self._last_x_bounds = None
        if self._bar_heights is None or not self._bar_labels:
            self._draw_message(l, t, r, b)
            return
        heights = self._bar_heights
        n = min(len(self._bar_labels), len(heights))
        if n <= 0:
            self._draw_message(l, t, r, b)
            return

        self._draw_grid(l, t, r, b)

        y_min = 0.0
        y_max = float(max(float(v) for v in heights[:n]))
        if y_max == y_min:
            y_max = y_min + 1.0

        self._draw_ticks(l, t, r, b, x_min=0.0, x_max=float(n), y_min=y_min, y_max=y_max, x_fmt=lambda v: "")

        c = self._canvas
        bw = (r - l) / max(1, n)
        for i in range(n):
            v = float(heights[i])
            x0 = l + int(i * bw + 2)
            x1 = l + int((i + 1) * bw - 2)
            y1 = b - int((v - y_min) * (b - t) / (y_max - y_min))
            c.create_rectangle(x0, y1, x1, b, outline="", fill="#6aa6ff")

            # label (skip if too crowded)
            if bw >= 40 and self._show_x_ticks:
                c.create_text((x0 + x1) // 2, b + self._x_gap, text=self._bar_labels[i], fill=self.theme.tick, anchor="n")

    def _on_click_event(self, event: tk.Event) -> None:
        if self._on_click is None or self._mode != "lines":
            return
        if self._last_plot_bounds is None or self._last_x_bounds is None:
            return
        l, t, r, b = self._last_plot_bounds
        if event.x < l or event.x > r or event.y < t or event.y > b:
            return
        x_min, x_max = self._last_x_bounds
        if x_max == x_min:
            return
        tnorm = (event.x - l) / max((r - l), 1)
        x_val = x_min + (x_max - x_min) * tnorm
        try:
            self._on_click(float(x_val))
        except Exception:
            return


Y_TICK_MIN_PX = 28  # the least height (px) one y tick label may take
PLOT_MIN_PX = 10  # the least height of the plot area
Y_TICK_GAP_PX = 6  # between a y tick label and the axis
X_TICK_GAP_PX = 6  # the least gap between the axis and an x tick label


def whole_frame_ticks(x_min: float, x_max: float, n: int = 4) -> list[float]:
    """Tick values for a frame axis: whole frames, at most ``n + 1`` of them, ends included, no repeats."""
    out: list[float] = []
    for i in range(n + 1):
        v = float(round(x_min + (x_max - x_min) * i / max(n, 1)))
        if v not in out:
            out.append(v)
    return out


def distinct_labels(values: Sequence[float], fmt: Callable[[float], str] | None = None) -> list[str]:
    """Label texts of ``values`` with ``fmt``; when two different values read the same, show more digits."""
    fmt = fmt or (lambda v: f"{v:g}")
    labels = [fmt(v) for v in values]
    if len(set(labels)) == len(set(values)):
        return labels
    for digits in range(2, 10):
        labels = [f"{v:.{digits}g}" for v in values]
        if len(set(labels)) == len(set(values)):
            break
    return labels


def tick_labels(values: Sequence[float], fmt: Callable[[float], str] | None = None) -> list[str]:
    """Texts of the equally spaced ticks ``values``: none is off by more than 5 % of the tick distance, and
    all have the same number of decimals. ``fmt`` is kept when it does that; else its notation (fixed or
    exponent) gets as many decimals as needed."""
    labels = distinct_labels(values, fmt)
    if len(values) < 2 or not all(math.isfinite(v) for v in values):
        return labels
    step = abs(values[-1] - values[0]) / (len(values) - 1)
    if not step:
        return labels
    values = [0.0 if abs(v) < step * 1e-6 else v for v in values]  # no "-0.0" from rounding errors

    def exact(texts: list[str]) -> bool:
        try:
            return all(abs(float(t) - v) <= step * 0.05 for t, v in zip(texts, values))
        except ValueError:
            return False

    def decimals(text: str) -> int:
        return len(text.lower().partition("e")[0].partition(".")[2])

    if exact(labels) and len({decimals(t) for t in labels}) == 1:
        return labels
    top = max(abs(v) for v in values)
    exponent = any("e" in t.lower() for t in labels) or top >= 1e7 or top < 1e-4
    for digits in range(18):
        labels = [f"{v:.{digits}{'E' if exponent else 'f'}}" for v in values]
        if exact(labels):
            break
    return labels


def _downsample_indices(n: int, max_points: int) -> list[int]:
    """Return indices for downsampling to at most max_points.

    Uses simple stride sampling. For large signals, a min-max envelope sampler is better,
    but this is sufficient for MVP and matches the simplicity of existing fast plots.
    """

    if max_points <= 0:
        return list(range(n))
    if n <= max_points:
        return list(range(n))

    stride = max(1, int(n / max_points))
    idx = list(range(0, n, stride))
    if idx[-1] != n - 1:
        idx.append(n - 1)
    return idx
