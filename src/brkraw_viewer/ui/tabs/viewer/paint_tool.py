"""Tk binding of the label paint tool.

Thin on purpose: the brush, undo and saving live in core/painter.py and core/labelio.py; the
controller maps display pixels to layer voxels. The widgets here are the brush size, the color
button of the painted label and the Undo / Save label... buttons; they sit in
the ROI tool box (roi_tool_box.py), which decides when drawing is on. Pointer events (given in
view image row/col) are forwarded to the controller callbacks: the left button paints, the right
button erases.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageTk

from brkraw_viewer.ui.components import color_picker
from brkraw_viewer.ui.components.column_fit import fit_name
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, icon_row
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, ROW_GAP, empty_hint_style, scaled, two_columns

PAINT_MODES = ("off", "paint", "erase")
BRUSH_SHAPES = ("disc", "square")
BRUSH_MAX = 99
LASSO_MIN_DRAG = 2.0  # image pixels the pointer must travel for a press to be a free-hand drag
RANGE_SWITCH = "Only values between"
RANGE_SWITCH_NARROW = "Only values\nbetween"  # where one line does not fit
RANGE_TIP = "Paint only voxels whose value in the chosen image lies between Low and High"
LOW_TIP = "Smallest value that is painted"
HIGH_TIP = "Largest value that is painted"
PICK_TIP = "Set Low and High from the 3 x 3 x 3 voxels around the crosshair in the chosen image"
SOURCE_TIP = "The image whose values are compared with Low and High"
BAD_ENTRY = "PaintBad.TEntry"


def _bound_text(value: float, upper: bool) -> str:
    """The short text of one end of a range; never rounded so that ``value`` falls outside it."""
    for digits in range(6, 18):
        text = f"{value:.{digits}g}"
        if (float(text) >= value) if upper else (float(text) <= value):
            break
    return text


def _number(text: str) -> Optional[float]:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


class PaintTool:
    """The paint widgets and stroke forwarding; ``frame`` is placed by the caller."""

    def __init__(self, parent: tk.Misc, *, callbacks, master: tk.Misc, on_activate: Optional[Callable[[bool], None]] = None) -> None:
        self._callbacks = callbacks
        self._scan: object = None  # the scan the tool was started on
        self._layer_name = ""
        self._on_activate = on_activate
        self._drawing = False
        self.tool = "brush"  # brush, eraser, fill or lasso while drawing is on
        self.color: Optional[tuple[int, int, int]] = None
        self.brush_var = tk.IntVar(master=master, value=3)
        self.shape_var = tk.StringVar(master=master, value="disc")
        self.three_d_var = tk.BooleanVar(master=master, value=False)
        self.thr_var = tk.BooleanVar(master=master, value=False)
        self.low_var = tk.StringVar(master=master, value="0")
        self.high_var = tk.StringVar(master=master, value="1")
        self.source_var = tk.StringVar(master=master, value="scan")
        self._sources: list[tuple[str, str]] = [("base", "scan")]
        self._lasso: dict = {"plane": None, "pts": [], "poly": False, "pressed": False, "dragged": False, "erase": False}
        self._outline_sink: Optional[Callable[[Optional[str], list, bool], None]] = None
        self.frame = ttk.Frame(parent)
        two_columns(self.frame)
        # row 0: the tool buttons (the Segment tool box adds them) and Undo at the right end
        self.tool_row = ttk.Frame(self.frame)
        self.tool_row.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.tool_row.columnconfigure(10, weight=1)
        self._undo_btn = icon_button(self.tool_row, "undo", "Undo", self.undo)
        self._undo_btn.grid(row=0, column=11, sticky="e")
        # Row 1 holds the Segment tool's hint about leaving the tool.
        draw_row = ttk.Frame(self.tool_row)
        draw_row.grid(row=2, column=0, columnspan=12, sticky="ew", pady=(ROW_GAP, 0))
        draw_row.columnconfigure(1, weight=1)
        ttk.Label(draw_row, text="Draw on").grid(row=0, column=0, sticky="w", padx=(0, COL_GAP))
        self._draw_on = ttk.Combobox(draw_row, width=1, state="readonly")
        self._draw_on.grid(row=0, column=1, sticky="ew")
        self._draw_tip = Tooltip(self._draw_on, "")
        self._draw_on.bind("<<ComboboxSelected>>", self._choose_image)
        self._draw_options: list[tuple[Optional[str], str]] = []
        # row 1: brush shape and the label color
        ttk.Label(self.frame, text="Brush").grid(row=1, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        shape_row = ttk.Frame(self.frame)
        shape_row.grid(row=1, column=1, sticky="ew", pady=(ROW_GAP, 0))
        shape_row.columnconfigure(10, weight=1)
        self._shape = ttk.Combobox(
            shape_row, values=BRUSH_SHAPES, textvariable=self.shape_var, width=7, state="readonly"
        )
        self._shape.grid(row=0, column=0)
        ttk.Label(shape_row, text="Color").grid(row=0, column=1, padx=(6, 2))
        self.color_button = tk.Button(shape_row, width=2, relief=tk.RAISED, command=self.choose_color, state="disabled")
        self.color_button.grid(row=0, column=2)
        # row 2: size slider and number entry (1..99)
        ttk.Label(self.frame, text="Size").grid(row=2, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        size_row = ttk.Frame(self.frame)
        size_row.grid(row=2, column=1, sticky="ew", pady=(ROW_GAP, 0))
        size_row.columnconfigure(0, weight=1)
        self._scale = ttk.Scale(size_row, from_=1, to=BRUSH_MAX, orient=tk.HORIZONTAL, command=self._on_scale)
        self._scale.grid(row=0, column=0, sticky="ew", padx=(0, COL_GAP))
        self._brush = ttk.Spinbox(size_row, from_=1, to=BRUSH_MAX, width=3, textvariable=self.brush_var)
        self._brush.grid(row=0, column=1)
        self.brush_var.trace_add("write", self._on_brush_var)
        self._on_brush_var()
        self._load_prefs()
        for var in (self.brush_var, self.shape_var, self.three_d_var, self.thr_var, self.low_var, self.high_var):
            var.trace_add("write", self._save_prefs)
        # row 3: 3-D brush switch, under it the value range switch; row 4: the range, only while it is on
        opt_row = ttk.Frame(self.frame)
        opt_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self._three_d = ttk.Checkbutton(opt_row, text="3D brush", variable=self.three_d_var)
        self._three_d.grid(row=0, column=0, sticky="w")
        self._thr_check = ttk.Checkbutton(opt_row, text=RANGE_SWITCH, variable=self.thr_var)
        self._thr_check.grid(row=1, column=0, sticky="w", pady=(ROW_GAP, 0))
        # Low and High on their own lines: the entries stretch, so a picked value is read whole
        # The box is placed in a holder that asks for the box's own size: its width can follow the visible part of
        # a narrow panel (fit_width) without changing what the panel's contents ask for.
        self._thr_holder = ttk.Frame(self.frame)
        self._thr_holder.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self._thr_box = ttk.Frame(self._thr_holder)
        self._thr_box.place(x=0, y=0, relwidth=1.0)
        self._thr_box.columnconfigure(1, weight=1)
        ttk.Label(self._thr_box, text="Low").grid(row=0, column=0, sticky="w", padx=(0, COL_GAP))
        self._low = ttk.Entry(self._thr_box, width=5, textvariable=self.low_var)
        self._low.grid(row=0, column=1, sticky="ew")
        ttk.Label(self._thr_box, text="High").grid(row=1, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        self._high = ttk.Entry(self._thr_box, width=5, textvariable=self.high_var)
        self._high.grid(row=1, column=1, sticky="ew", pady=(ROW_GAP, 0))
        self._pick = ttk.Button(self._thr_box, text="Pick", width=4, command=self.pick_threshold)
        self._pick.grid(row=0, column=2, rowspan=2, padx=(COL_GAP, 0))
        ttk.Label(self._thr_box, text="Source").grid(row=2, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        self._source = ttk.Combobox(
            self._thr_box, textvariable=self.source_var, width=10, state="readonly", values=("scan",)
        )
        self._source.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        for widget, tip in ((self._thr_check, RANGE_TIP), (self._low, LOW_TIP), (self._high, HIGH_TIP),
                            (self._pick, PICK_TIP), (self._source, SOURCE_TIP)):
            widget.tooltip = Tooltip(widget, tip)  # type: ignore[attr-defined]
        self._visible_width: Optional[int] = None  # of the side panel; None until it says
        self._content: Optional[tk.Misc] = None
        self._switch_need: Optional[int] = None  # width of the switch on one line
        self._box_width: Optional[int] = None  # limit of the range box; None = as wide as its holder
        self._thr_box.bind("<Configure>", self._size_range_holder, add="+")
        self._thr_box.after_idle(self._size_range_holder)
        for widget in (self._thr_check, self._thr_holder):
            widget.bind("<Configure>", self._fit_range, add="+")
            widget.bind("<Map>", self._fit_range, add="+")
        ttk.Style(self.frame).configure(BAD_ENTRY, foreground="#b00020", fieldbackground="#fde8ea")
        self._range_bad = False
        self._picking = False
        for var in (self.thr_var, self.low_var, self.high_var):
            var.trace_add("write", self._on_range_change)
        self._on_range_change()
        # the button row of the section (Add Remove Rename, then Plot and Save label...) sits under the table
        self.bar = ttk.Frame(self.frame)
        self._save = icon_button(self.bar, "save", "Save label...", self.save)
        self._import = icon_button(self.bar, "import", "Import labels...", self.import_labels)
        self._build_table()
        # The viewport draws its ordinary pixel brush first. Refine that preview for a different
        # label grid after the canvas binding runs, including on newly created mosaic tiles.
        for event in ("<Motion>", "<bracketleft>", "<bracketright>"):
            self.frame.winfo_toplevel().bind(event, self._preview, add="+")
        self.refresh()

    # ----- state -----

    @property
    def mode(self) -> str:
        """"paint" while drawing is on (the right button erases per press), else "off"."""
        return "paint" if self._drawing else "off"

    @property
    def active(self) -> bool:
        return self._drawing

    def set_drawing(self, on: bool, tool: Optional[str] = None) -> None:
        """Drawing on or off (``tool``: brush, eraser or fill); turning it off ends any stroke."""
        on = bool(on)
        if self._drawing and not on:
            self.cancel()
        if on and not self._drawing:
            self._scan = self._state().get("scan")
        self._drawing = on
        if tool in ("brush", "eraser", "fill", "lasso"):
            self.tool = tool
        if self.tool != "lasso" or not on:
            self.cancel_lasso()

    def _state(self) -> dict:
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        return getter() if callable(getter) else {}

    def prefs(self) -> dict:
        return {"shape": self.brush_shape(), "size": self.brush_size(), "three_d": bool(self.three_d_var.get()),
                "threshold": bool(self.thr_var.get()), "low": str(self.low_var.get()), "high": str(self.high_var.get())}

    def _load_prefs(self) -> None:
        getter = getattr(self._callbacks, "paint_prefs", None)
        if not callable(getter):
            return
        try:
            p = dict(getter() or {})
        except Exception:
            return
        try:
            if p.get("shape") in BRUSH_SHAPES:
                self.shape_var.set(p["shape"])
            if isinstance(p.get("size"), (int, float)) and not isinstance(p.get("size"), bool):
                self.brush_var.set(min(BRUSH_MAX, max(1, int(p["size"]))))
            if isinstance(p.get("three_d"), bool):
                self.three_d_var.set(p["three_d"])
            if isinstance(p.get("threshold"), bool):
                self.thr_var.set(p["threshold"])
            for key, var in (("low", self.low_var), ("high", self.high_var)):
                if p.get(key) is not None:
                    var.set(str(p[key]))
        except (tk.TclError, ValueError):
            pass

    def _save_prefs(self, *_args) -> None:
        handler = getattr(self._callbacks, "on_paint_prefs_change", None)
        if callable(handler):
            try:
                handler(self.prefs())
            except Exception:
                pass

    def brush_size(self) -> int:
        try:
            return min(BRUSH_MAX, max(1, int(self.brush_var.get())))
        except (tk.TclError, ValueError):
            return 1

    def brush_shape(self) -> str:
        shape = str(self.shape_var.get())
        return shape if shape in BRUSH_SHAPES else "disc"

    def _preview(self, event) -> None:
        if not self._drawing or self.tool not in ("brush", "eraser"):
            return
        handler = getattr(self._callbacks, "viewer_paint_preview", None)
        if not callable(handler):
            return
        # The right panel records the viewport and pointer also for keyboard size changes.
        panel = event.widget
        while panel is not None and getattr(panel, "_paint", None) is not self:
            panel = getattr(panel, "master", None)
        if panel is None or panel._last_brush is None:
            return
        view, pointer = panel._last_brush
        if view._canvas is not event.widget or view._brush_preview_img_id is None:
            return
        rc = view.canvas_to_image(pointer.x, pointer.y)
        if rc is None:
            return
        plane = next((key for key, vp in panel._views.items() if vp is view), None)
        tile_index = None
        if plane is None:
            plane, tile_index = panel._mosaic.plane, panel._mosaic.slice_of(view)
        h, w, ox, oy, tw, th = view._render_state
        cw, ch = view.get_canvas_size()
        top, left = max(0, oy), max(0, ox)
        rows = h - 1 - np.floor((np.arange(top, min(ch, oy + th)) - oy + 0.5) * h / th)
        cols = np.floor((np.arange(left, min(cw, ox + tw)) - ox + 0.5) * w / tw)
        patch = handler(plane, *rc, self.brush_size(), self.brush_shape(), self.three_d_var.get(),
                        rows, cols, tile_index)
        if patch is None:
            return
        y, x, mask = patch
        if not mask.any():
            view.clear_brush_preview()
            return
        color = (255, 80, 80, 96) if self.tool == "eraser" else (255, 204, 0, 96)
        rgba = np.zeros((*mask.shape, 4), dtype=np.uint8)
        rgba[mask] = color
        view._brush_preview_tk_img = ImageTk.PhotoImage(Image.fromarray(rgba), master=view._canvas)
        view._canvas.itemconfigure(view._brush_preview_img_id, image=view._brush_preview_tk_img)
        view._canvas.coords(view._brush_preview_img_id, left + x, top + y)

    def adjust_brush(self, delta: int) -> int:
        """Grow (delta > 0) or shrink the brush by ``delta`` within 1..99; returns the new size."""
        size = min(BRUSH_MAX, max(1, self.brush_size() + int(delta)))
        self.brush_var.set(size)
        return size

    def _on_scale(self, value: str) -> None:
        size = min(BRUSH_MAX, max(1, int(round(float(value)))))
        if size != self.brush_size():
            self.brush_var.set(size)

    def _on_brush_var(self, *_args) -> None:
        try:
            self._scale.set(self.brush_size())
        except tk.TclError:
            pass

    def fit_width(self, visible: int, content: tk.Misc) -> None:
        """``visible`` pixels of ``content`` (the side panel's contents, counted from its left edge) show.

        The value range stays within them: a narrower range box, and the switch on two lines.
        """
        self._visible_width, self._content = int(visible), content
        self._fit_range()

    def _size_range_holder(self, _event: object = None) -> None:
        try:
            width, height = self._thr_box.winfo_reqwidth(), self._thr_box.winfo_reqheight()
            self._thr_holder.configure(width=width, height=height)
        except tk.TclError:
            pass

    def _fit_range(self, _event: object = None) -> None:
        """No loop: nothing here raises what the contents ask for, and an unchanged choice does nothing."""
        try:
            if self._visible_width is None or self._content is None or not self._thr_check.winfo_ismapped():
                return
            # the switch and the range box start at the same left edge
            room = self._visible_width - (self._thr_check.winfo_rootx() - self._content.winfo_rootx())
            if room <= 20:
                return
            text = str(self._thr_check.cget("text"))
            if self._switch_need is None and text == RANGE_SWITCH:
                self._switch_need = self._thr_check.winfo_reqwidth()
            if self._switch_need is not None:
                wanted = RANGE_SWITCH_NARROW if self._switch_need > room else RANGE_SWITCH
                if text != wanted:
                    self._thr_check.configure(text=wanted)
            if not self._thr_holder.winfo_ismapped():
                return
            limit = None
            if room < self._thr_holder.winfo_width():
                limit = max(room, self._thr_box.winfo_reqwidth())
            if limit == self._box_width:
                return
            self._box_width = limit
            if limit is None:
                self._thr_box.place_configure(relwidth=1.0, width="")
            else:
                self._thr_box.place_configure(relwidth=0, width=limit)
        except tk.TclError:
            pass

    def threshold(self) -> Optional[tuple]:
        """``(low, high, source)`` when the range switch is on and the entries are right, else None."""
        if not bool(self.thr_var.get()) or self.range_error() is not None:
            return None
        return (float(self.low_var.get()), float(self.high_var.get()), self.source_id())

    def range_error(self) -> Optional[str]:
        """Why the switched-on range cannot be used; None when it can or the switch is off."""
        if not bool(self.thr_var.get()):
            return None
        low, high = _number(self.low_var.get()), _number(self.high_var.get())
        if low is None:
            return "Low is not a number"
        if high is None:
            return "High is not a number"
        if low > high:
            return "Low is above High"
        return None

    def _say(self, text: str) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_message", None)
        if callable(handler):
            handler(text)

    def _choose_image(self, _event=None) -> None:
        index = self._draw_on.current()
        handler = getattr(self._callbacks, "on_viewer_paint_draw_on", None)
        if index >= 0 and callable(handler):
            try:
                handler(self._draw_options[index][0])
            except ValueError as exc:
                self._say(str(exc))
            self.refresh()

    def _refresh_draw_on(self, state: dict) -> None:
        options = state.get("draw_options", [])
        if options != self._draw_options:
            self._draw_options = options
            self._draw_on.configure(values=[name for _, name in options])
        if options:
            index = next(i for i, (key, _) in enumerate(options) if key == state["draw_on"])
            self._draw_on.current(index)
        else:
            self._draw_on.set("")
        self._draw_tip.text = self._draw_on.get()
        self._draw_on.configure(state="readonly" if state.get("draw_on") is not None else "disabled")

    def _range_allows(self) -> bool:
        """False, with a status line, when painting must not run because the range is wrong."""
        error = self.range_error()
        if error is None:
            return True
        self._say(f"{RANGE_SWITCH}: {error}; nothing is painted until it is right.")
        return False

    def _on_range_change(self, *_args) -> None:
        """Show the range widgets while the switch is on and mark the wrong entries."""
        if self._picking:
            return
        on = bool(self.thr_var.get())
        if on:
            self._thr_holder.grid()
        else:
            self._thr_holder.grid_remove()
        low, high = _number(self.low_var.get()), _number(self.high_var.get())
        reversed_ = low is not None and high is not None and low > high
        self._low.configure(style=BAD_ENTRY if on and (low is None or reversed_) else "TEntry")
        self._high.configure(style=BAD_ENTRY if on and (high is None or reversed_) else "TEntry")
        was, self._range_bad = self._range_bad, self.range_error() is not None
        if self._range_bad:
            self._range_allows()
        elif was:
            self._say("Ready")

    def source_id(self) -> str:
        name = str(self.source_var.get())
        for sid, label in self._sources:
            if label == name:
                return sid
        return "base"

    def pick_threshold(self) -> None:
        """Pick-from-crosshair: low and high become the range of the source's values around the crosshair."""
        handler = getattr(self._callbacks, "viewer_threshold_pick", None)
        found = handler(self.source_id()) if callable(handler) else None
        if found is None:
            return
        self._picking = True  # both ends first: a half-new range is not judged
        try:
            self.low_var.set(_bound_text(found[0], upper=False))
            self.high_var.set(_bound_text(found[1], upper=True))
        finally:
            self._picking = False
        self._on_range_change()

    def set_outline_sink(self, sink: Optional[Callable[[Optional[str], list, bool], None]]) -> None:
        """``sink(plane, points, closed)`` draws the lasso outline; ``plane`` None clears it."""
        self._outline_sink = sink

    def set_off(self) -> None:
        self.cancel()
        self._drawing = False

    def refresh(self) -> None:
        """Enable the widgets from the controller's state; drawing only for an editable label layer."""
        try:
            if not self._source.winfo_exists():
                return
        except Exception:
            return
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        enabled = bool(state.get("enabled"))
        target = bool(state.get("target", enabled))
        other_scan = state.get("scan") != self._scan
        if self._drawing and (not target or other_scan):
            self._drawing = False  # first: dropping the stroke redraws, which comes back here
            self.cancel()
            if self._on_activate is not None:
                self._on_activate(other_scan)
            state = self._state()
            enabled = bool(state.get("enabled"))
        self._refresh_draw_on(state)
        self._layer_name = str(state.get("name") or "") if enabled else ""
        self._show_layer_name()
        self._refresh_table(enabled)
        self._sources = list(state.get("sources") or [("base", "scan")])
        self._source.configure(values=[name for _sid, name in self._sources])
        if str(self.source_var.get()) not in [name for _sid, name in self._sources]:
            self.source_var.set(self._sources[0][1])
        edit = "normal" if enabled else "disabled"
        for w in (self._three_d, self._thr_check, self._pick, self._low, self._high):
            w.configure(state=edit)
        self._source.configure(state="readonly" if enabled else "disabled")
        self._brush.configure(state="normal" if enabled else "disabled")
        self._scale.configure(state="normal" if enabled else "disabled")
        self._shape.configure(state="readonly" if enabled else "disabled")
        self._undo_btn.configure(state="normal" if state.get("can_undo") else "disabled")
        self._save.configure(state="normal" if state.get("can_save") else "disabled")
        self._import.configure(state="normal" if enabled else "disabled")
        self._refresh_color()

    def _refresh_color(self) -> None:
        getter = getattr(self._callbacks, "viewer_paint_color", None)
        rgb = getter() if callable(getter) else None
        self.color = tuple(int(c) for c in rgb) if rgb is not None else None
        if self.color is None:
            default = self.frame.winfo_toplevel().cget("background") if self.frame.winfo_exists() else "#d9d9d9"
            self.color_button.configure(state="disabled", bg=default, activebackground=default)
            return
        hex_color = _hex(self.color)
        self.color_button.configure(state="normal", bg=hex_color, activebackground=hex_color)

    # ----- user actions -----

    def choose_color(self) -> None:
        """Open the color dialog; a chosen color goes to the controller, Cancel changes nothing."""
        handler = getattr(self._callbacks, "on_viewer_paint_color", None)
        if not callable(handler) or self.color is None:
            return
        rgb = color_picker.ask_color(self.frame, _hex(self.color), "Label color")
        if rgb is None:
            return
        try:
            handler(rgb)
        except ValueError as exc:
            messagebox.showerror("Label color", str(exc), parent=self.frame)
        self.refresh()

    def press(self, plane: str, row: float, col: float, erase: bool = False) -> bool:
        handler = getattr(self._callbacks, "on_viewer_paint_press", None)
        if not self._drawing or not callable(handler):
            return False
        if self.tool == "lasso":
            return self._lasso_press(plane, row, col, erase)
        if self.tool == "fill":
            mode = "fill_erase" if erase else "fill"
        else:
            mode = "erase" if (erase or self.tool == "eraser") else "paint"
        three_d = bool(self.three_d_var.get()) and not mode.startswith("fill")
        limited = mode in ("paint", "fill")  # erasing never looks at the range
        if limited and not self._range_allows():
            return False
        thr = self.threshold() if limited else None
        started = bool(handler(plane, row, col, mode, self.brush_size(), self.brush_shape(),
                               three_d=three_d, threshold=thr))
        if mode.startswith("fill"):
            self._refresh_table(bool(self._rows))  # voxel counts changed
            self.refresh_undo()
        return started

    def refresh_undo(self) -> None:
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        self._undo_btn.configure(state="normal" if state.get("can_undo") else "disabled")

    # ----- lasso / polygon -----

    def lasso_points(self) -> list[tuple[float, float]]:
        """The outline drawn so far (view image row, col)."""
        return list(self._lasso["pts"])

    @property
    def polygon_open(self) -> bool:
        return bool(self._lasso["poly"])

    def _lasso_draw(self, closed: bool = False) -> None:
        if self._outline_sink is not None:
            lasso = self._lasso
            self._outline_sink(lasso["plane"] if lasso["pts"] else None, list(lasso["pts"]), closed)

    def _lasso_press(self, plane: str, row: float, col: float, erase: bool) -> bool:
        lasso = self._lasso
        if lasso["poly"] and lasso["plane"] == plane:
            lasso["pts"].append((float(row), float(col)))  # click-by-click polygon: one more vertex
            lasso["pressed"] = False
            self._lasso_draw()
            return False
        if not erase and not self._range_allows():
            return False
        lasso.update(plane=plane, pts=[(float(row), float(col))], poly=False, pressed=True, dragged=False, erase=bool(erase))
        self._lasso_draw()
        return True  # the pointer owns the stroke until release

    def _lasso_move(self, plane: str, row: float, col: float) -> None:
        lasso = self._lasso
        if not lasso["pressed"] or lasso["plane"] != plane:
            return
        r0, c0 = lasso["pts"][0]
        if not lasso["dragged"] and (abs(row - r0) >= LASSO_MIN_DRAG or abs(col - c0) >= LASSO_MIN_DRAG):
            lasso["dragged"] = True
        if lasso["dragged"]:
            last = lasso["pts"][-1]
            if (row, col) != last:
                lasso["pts"].append((float(row), float(col)))
            self._lasso_draw()

    def _lasso_release(self) -> None:
        lasso = self._lasso
        if not lasso["pressed"]:
            return
        lasso["pressed"] = False
        if lasso["dragged"]:
            self.close_lasso()  # a free-hand drag closes on release
        else:
            lasso["poly"] = True  # a plain click starts a polygon; double-click closes it
            self._lasso_draw()

    def close_lasso(self) -> int:
        """Close the outline in progress and fill its inside into the active index; returns voxels changed."""
        lasso = self._lasso
        pts, plane, erase = list(lasso["pts"]), lasso["plane"], bool(lasso["erase"])
        self.cancel_lasso()
        handler = getattr(self._callbacks, "on_viewer_paint_polygon", None)
        if plane is None or len(pts) < 3 or not callable(handler):
            return 0
        if not erase and not self._range_allows():
            return 0
        n = int(handler(plane, pts, erase, threshold=None if erase else self.threshold()) or 0)
        self._refresh_table(bool(self._rows))
        self.refresh_undo()
        return n

    def cancel_lasso(self) -> None:
        self._lasso.update(plane=None, pts=[], poly=False, pressed=False, dragged=False)
        self._lasso_draw()

    def move(self, plane: str, row: float, col: float) -> None:
        if self._drawing and self.tool == "lasso":
            self._lasso_move(plane, row, col)
            return
        handler = getattr(self._callbacks, "on_viewer_paint_move", None)
        if self._drawing and callable(handler):
            handler(plane, row, col)

    def release(self) -> None:
        if self.tool == "lasso":
            self._lasso_release()
            return
        handler = getattr(self._callbacks, "on_viewer_paint_release", None)
        if callable(handler):
            handler()
        self._refresh_table(bool(self._rows))  # voxel counts changed

    def cancel(self) -> None:
        self.cancel_lasso()
        handler = getattr(self._callbacks, "on_viewer_paint_cancel", None)
        if callable(handler):
            handler()

    def undo(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_undo", None)
        if callable(handler):
            handler()
        self.refresh()

    def save(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_save", None)
        if not callable(handler):
            return
        path = filedialog.asksaveasfilename(
            parent=self.frame,
            title="Save label layer",
            defaultextension=".nii.gz",
            filetypes=[("NIfTI (gzip)", "*.nii.gz")],
        )
        if not path:
            return
        path = str(path)
        if not path.endswith(".nii.gz"):
            path += ".nii.gz"
        try:
            handler(path)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Save label", str(exc), parent=self.frame)
        self.refresh()

    def import_labels(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_label_import", None)
        if not callable(handler):
            return
        path = filedialog.askopenfilename(
            parent=self.frame,
            title="Import label descriptions",
            filetypes=[("Label descriptions", "*.txt *.json"), ("All files", "*")],
        )
        if not path:
            return
        try:
            handler(str(path))
        except (ValueError, OSError) as exc:
            messagebox.showerror("Import labels", str(exc), parent=self.frame)
        self.refresh()

    # ----- index table (one row per label index of the active label layer) -----

    def _build_table(self) -> None:
        self._rows: list[dict] = []
        self._swatches: list[tk.PhotoImage] = []
        self._quiet = False
        box = ttk.Frame(self.frame)
        box.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        box.columnconfigure(0, weight=1)
        # the layer the table, Undo, Save and Plot work on (also while another row is selected in Layers)
        self.layer_label = ttk.Label(box, text="", width=1, anchor="w")
        self.layer_label.grid(row=0, column=0, sticky="ew")
        self.layer_tip = Tooltip(self.layer_label, "")
        self.layer_label.bind("<Configure>", lambda _e: self._show_layer_name(), add="+")
        cols = ("index", "name", "voxels", "visible")
        self.table = ttk.Treeview(box, columns=cols, show="tree headings", height=5, selectmode="browse")
        self.table.heading("#0", text="Color")
        self.table.column("#0", width=scaled(self.table, 40), minwidth=scaled(self.table, 30), stretch=False)
        for col, text, width in (
            ("index", "Index", 40), ("name", "Name", 60), ("voxels", "Voxels", 60), ("visible", "Show", 40),
        ):
            self.table.heading(col, text=text)
            self.table.column(
                col, width=scaled(self.table, width), minwidth=scaled(self.table, 30),
                anchor="w" if col == "name" else "e", stretch=(col == "name"),
            )
        self.table.grid(row=1, column=0, sticky="ew")
        self.empty_label = ttk.Label(box, text="No label indices", anchor="center", style=empty_hint_style(self.table))
        self.empty_label.grid(row=1, column=0, sticky="nsew", pady=(24, 0))  # inside the empty list, under the headings
        self.table.bind("<ButtonRelease-1>", self._on_table_click)
        self.table.bind("<Double-Button-1>", self._on_table_double)
        self.table.bind("<<TreeviewSelect>>", self._on_table_select)
        self.bar.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(ROW_GAP, 0))
        self.add_button = icon_button(self.bar, "plus", "Add", self.add_index)
        self.remove_button = icon_button(self.bar, "minus", "Remove", self.remove_index)
        self.rename_button = icon_button(self.bar, "rename", "Rename", self.rename_index)
        self.layout_buttons()

    def layout_buttons(self, extra: Optional[tk.Misc] = None) -> None:
        """One right-aligned row of equal-width buttons; ``extra`` (the Plot button) goes before Save label..."""
        row = [self.add_button, self.remove_button, self.rename_button]
        if extra is not None:
            row.append(extra)
        row.append(self._import)
        row.append(self._save)
        icon_row(self.bar, row)

    def _show_layer_name(self) -> None:
        """The name of the layer above the table, cut in its middle when the line is too short."""
        try:
            whole = text = f"Layer: {self._layer_name}" if self._layer_name else ""
            width = int(self.layer_label.winfo_width())
            if text and width > 1:
                name = str(self.layer_label.cget("font") or "TkDefaultFont")
                font = tkfont.Font(root=self.layer_label, name=name, exists=True)
                text = fit_name("Layer: ", self._layer_name, "", font, width - 4)
            self.layer_tip.text = self._layer_name if text != whole else ""
            self.layer_label.configure(text=text)
        except tk.TclError:
            pass

    def _refresh_table(self, enabled: bool) -> None:
        getter = getattr(self._callbacks, "viewer_label_rows", None)
        rows = list(getter()) if enabled and callable(getter) else []
        self._rows = rows
        self._quiet = True
        try:
            if not self.table.winfo_exists():
                return
            for item in self.table.get_children():
                self.table.delete(item)
            self._swatches = []
            for row in rows:
                img = tk.PhotoImage(master=self.table, width=24, height=12)
                img.put(_hex(row["rgb"]), to=(0, 0, 24, 12))
                self._swatches.append(img)
                self.table.insert(
                    "", "end", iid=str(row["index"]), image=img,
                    values=(row["index"], row["name"], row["voxels"], "x" if row["visible"] else ""),
                )
                if row["active"]:
                    self.table.selection_set(str(row["index"]))
        finally:
            self._quiet = False
        if rows:
            self.empty_label.grid_remove()
        else:
            self.empty_label.grid()
        state = "normal" if enabled else "disabled"
        self.add_button.configure(state=state)
        for btn in (self.remove_button, self.rename_button):
            btn.configure(state="normal" if rows else "disabled")

    def table_rows(self) -> list[dict]:
        """The rows as shown (index, rgb, name, voxels, visible, active)."""
        return [dict(r) for r in self._rows]

    def _call(self, name: str, *args):
        handler = getattr(self._callbacks, name, None)
        if not callable(handler):
            return None
        try:
            return handler(*args)
        except ValueError as exc:
            messagebox.showerror("Label index", str(exc), parent=self.frame)
            return None
        finally:
            self.refresh()

    def _selected_index(self) -> Optional[int]:
        sel = self.table.selection()
        return int(sel[0]) if sel else None

    def _on_table_select(self, _event=None) -> None:
        if self._quiet:
            return
        idx = self._selected_index()
        if idx is None:
            return
        # <<TreeviewSelect>> is delivered after the refresh that set the selection; selecting the
        # already active index again would rebuild the table and re-fire the event without end.
        if any(r["index"] == idx and r["active"] for r in self._rows):
            return
        self.select_index(idx)

    def _on_table_click(self, event) -> None:
        row = self.table.identify_row(event.y)
        if not row:
            return
        col = self.table.identify_column(event.x)
        if col == "#0":
            self.recolor_index(int(row))
        elif col == "#4":
            self.toggle_visible(int(row))

    def _on_table_double(self, event) -> None:
        row = self.table.identify_row(event.y)
        if row and self.table.identify_column(event.x) == "#2":
            self.rename_index(int(row))

    def select_index(self, index: int) -> None:
        self._call("on_viewer_label_select", int(index))

    def add_index(self) -> None:
        self._call("on_viewer_label_add")

    def remove_index(self, index: Optional[int] = None) -> None:
        index = self._selected_index() if index is None else int(index)
        if index is not None:
            self._call("on_viewer_label_remove", index)  # the controller asks to confirm

    def rename_index(self, index: Optional[int] = None, name: Optional[str] = None) -> None:
        index = self._selected_index() if index is None else int(index)
        if index is None:
            return
        if name is None:
            current = next((r["name"] for r in self._rows if r["index"] == index), "")
            name = simpledialog.askstring("Label name", f"Name of index {index}", initialvalue=current, parent=self.frame)
            if name is None:
                return
        self._call("on_viewer_label_rename", index, name)

    def recolor_index(self, index: int, rgb: Optional[tuple] = None) -> None:
        if rgb is None:
            current = next((r["rgb"] for r in self._rows if r["index"] == int(index)), (255, 0, 0))
            rgb = color_picker.ask_color(self.frame, _hex(current), f"Color of index {index}")
            if rgb is None:
                return
        self._call("on_viewer_label_color", int(index), rgb)

    def toggle_visible(self, index: int) -> None:
        current = next((r["visible"] for r in self._rows if r["index"] == int(index)), True)
        self._call("on_viewer_label_visible", int(index), not current)
