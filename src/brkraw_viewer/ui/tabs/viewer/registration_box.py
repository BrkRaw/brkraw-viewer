"""The window side of the registration mode: the bar over the views, the numbers and buttons in the side
panel, and the frame with handles on the slice views (the maths is in ``core.registration``)."""
from __future__ import annotations

import logging
import math
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageTk

from brkraw_viewer.core import registration as reg
from brkraw_viewer.ui.components.column_fit import fit_name, style_font
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP

logger = logging.getLogger("brkraw.viewer")

#: (field kind, label)
ROWS = (("move", "Move mm"), ("turn", "Turn deg"), ("size", "Size %"))
TAG = "reghandles"
FRAME_COLOR = "#ffcc00"
ACTIVE_COLOR = "#fff2a8"  # the circle under the pointer
FILL_RGBA = (255, 204, 0, 38)  # the zone under the pointer: FRAME_COLOR, about 15 % opaque
HINT_BACKGROUND = "#202020"
HINT_TEXT = "#ffffff"
HELP_WRAP = 220  # px: the widest the help line gets; a narrower visible panel bounds it further
HELP_TEXT = ("Inside the circle: move. Outside it: turn. Squares: stretch. Shift: finer. "
             "Ctrl+click: crosshair.")
_SHIFT, _CONTROL, _MOD1 = 0x0001, 0x0004, 0x0008
#: a turn takes the first of these that the system knows
_TURN_CURSORS = ("exchange", "circle", "hand2")
_CURSORS = {"move": "fleur", "a+": "sb_h_double_arrow", "a-": "sb_h_double_arrow",
            "b+": "sb_v_double_arrow", "b-": "sb_v_double_arrow", "++": "sizing", "+-": "sizing",
            "-+": "sizing", "--": "sizing"}


def _call(parent: tk.Misc, callbacks: Any, title: str, name: str, *args) -> None:
    handler = getattr(callbacks, name, None)
    if not callable(handler):
        return
    try:
        handler(*args)
    except (ValueError, OSError) as exc:
        messagebox.showerror(title, str(exc), parent=parent)


def ask_save_transform(parent: tk.Misc, callbacks: Any, layer_id: str) -> None:
    path = filedialog.asksaveasfilename(parent=parent, title="Save transform", defaultextension=".json",
                                        filetypes=[("Transform", "*.json")])
    if path:
        _call(parent, callbacks, "Save transform", "save_layer_transform", layer_id, str(path))


def ask_load_transform(parent: tk.Misc, callbacks: Any, layer_id: str) -> None:
    path = filedialog.askopenfilename(parent=parent, title="Load transform",
                                      filetypes=[("Transform", "*.json"), ("All files", "*")])
    if path:
        _call(parent, callbacks, "Load transform", "load_layer_transform", layer_id, str(path))


def ask_save_on_grid(parent: tk.Misc, callbacks: Any, layer_id: str) -> None:
    path = filedialog.asksaveasfilename(parent=parent, title="Save layer on the scan's grid",
                                        defaultextension=".nii.gz", filetypes=[("NIfTI", "*.nii.gz")])
    if path:
        _call(parent, callbacks, "Save layer on the scan's grid", "save_layer_on_scan_grid", layer_id, str(path))


def _shape_picture(mode: str, fill: reg.Fill, inside, outside) -> Image.Image:
    picture = Image.new(mode, fill.size, outside)
    draw = ImageDraw.Draw(picture)  # writes the values, no blending
    x, y, r = fill.disc
    disc = (x - r, y - r, x + r, y + r)
    if fill.corners:
        draw.polygon(list(fill.corners), fill=inside)
        draw.ellipse(disc, fill=outside)
    else:
        draw.ellipse(disc, fill=inside)
    return picture


def fill_picture(fill: reg.Fill) -> Image.Image:
    """The RGBA picture of a fill: ``FILL_RGBA`` inside the shape, clear outside it."""
    return _shape_picture("RGBA", fill, FILL_RGBA, FILL_RGBA[:3] + (0,))


def _mixed(value: int, color: int) -> int:
    """One channel of ``color`` with the fill over ``value``."""
    alpha = FILL_RGBA[3]
    return (value * (255 - alpha) + color * alpha + 127) // 255


#: 256 entries per channel: a pixel's value -> the value under the fill
_TINT = [_mixed(v, color) for color in FILL_RGBA[:3] for v in range(256)]


def tinted(picture: Image.Image, fill: reg.Fill, offset: tuple) -> Image.Image:
    """A copy of the RGB ``picture``, whose top left corner is at ``offset`` on the canvas, with the fill in its
    pixels. Only the bounding box of the shape is worked on; ``picture`` itself if the shape misses it."""
    left, top = fill.at[0] - offset[0], fill.at[1] - offset[1]
    x0, y0 = max(left, 0), max(top, 0)
    x1, y1 = min(left + fill.size[0], picture.width), min(top + fill.size[1], picture.height)
    if x1 <= x0 or y1 <= y0:
        return picture
    mask = _shape_picture("L", fill, 255, 0).crop((x0 - left, y0 - top, x1 - left, y1 - top))
    out = picture.copy()
    out.paste(picture.crop((x0, y0, x1, y1)).point(_TINT), (x0, y0), mask)
    return out


def _release_picture(canvas: tk.Misc) -> None:
    """Forget the fill's picture of a canvas."""
    canvas.__dict__.pop("registration_fill", None)


def _fmt(value: float) -> str:
    text = f"{value:.2f}"
    return "0.00" if text == "-0.00" else text


class RegistrationBar(ttk.Frame):
    """"Registration: <layer> to <scan>" with Apply and Cancel, over the views."""

    def __init__(self, parent: tk.Misc, *, callbacks) -> None:
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        # one character asked for: a long layer name never widens the window
        self.label = ttk.Label(self, text="", width=1, anchor="w")
        self.label.grid(row=0, column=0, sticky="ew")
        self.label.bind("<Configure>", self._fit, add="+")
        self.label_tip = Tooltip(self.label, "")
        self._names = ("", "")  # of the layer and of the scan
        self.apply_button = ttk.Button(self, text="Apply", command=lambda: _call(
            self, callbacks, "Registration", "apply_registration"))
        self.apply_button.grid(row=0, column=1, padx=(COL_GAP, 0))
        self.cancel_button = ttk.Button(self, text="Cancel", command=lambda: _call(
            self, callbacks, "Registration", "cancel_registration"))
        self.cancel_button.grid(row=0, column=2, padx=(COL_GAP, 0))

    def set_state(self, state: dict) -> None:
        self._names = (str(state["layer_name"]), str(state["scan_name"]))
        self._fit()

    def _fit(self, _event: object = None) -> None:
        """The layer's name is cut in its middle when the bar is too short for the line."""
        name, scan = self._names
        whole = text = f"Registration: {name} to {scan}"
        room = int(self.label.winfo_width()) - 4
        if room > 1:
            font = style_font(self.label, "TLabel", "TkDefaultFont")
            text = fit_name("Registration: ", name, f" to {scan}", font, room)
        self.label_tip.text = whole if text != whole else ""
        if str(self.label.cget("text")) != text:
            self.label.configure(text=text)


class RegistrationPanel(ttk.LabelFrame):
    """Numbers and buttons of the mode; stands where the ROI and Segment tools are."""

    def __init__(self, parent: tk.Misc, *, callbacks) -> None:
        super().__init__(parent, text="Registration", padding=FRAME_PAD)
        self._callbacks = callbacks
        self._state: Optional[dict] = None
        self.columnconfigure(0, weight=1)
        fields = ttk.Frame(self)
        fields.grid(row=0, column=0, sticky="ew")
        for col, axis in enumerate("xyz", start=1):
            ttk.Label(fields, text=axis).grid(row=0, column=col)
            fields.columnconfigure(col, weight=1)
        self.entries: dict = {}
        self.vars: dict = {}
        self._shown: dict = {}
        for row, (kind, text) in enumerate(ROWS, start=1):
            ttk.Label(fields, text=text).grid(row=row, column=0, sticky="w", padx=(0, COL_GAP))
            self.entries[kind], self.vars[kind] = [], []
            for col in range(3):
                var = tk.StringVar(master=self, value="")
                entry = ttk.Entry(fields, textvariable=var, width=7, justify=tk.RIGHT)
                entry.grid(row=row, column=col + 1, sticky="ew", padx=1, pady=(ROW_GAP, 0))
                entry.bind("<Return>", lambda _e, k=kind: self._commit(k))
                entry.bind("<FocusOut>", lambda _e, k=kind: self._commit(k))
                self.entries[kind].append(entry)
                self.vars[kind].append(var)

        def button_line(row: int, items) -> list:
            line = ttk.Frame(self)
            line.grid(row=row, column=0, sticky="w", pady=(ROW_GAP, 0))
            out = []
            for text, command in items:
                button = ttk.Button(line, text=text, width=0, command=command)
                button.pack(side=tk.LEFT, padx=(0, COL_GAP))
                out.append(button)
            return out

        self.undo_button, self.redo_button, self.reset_button = button_line(1, (
            ("Undo", lambda: self._run("registration_undo")),
            ("Redo", lambda: self._run("registration_redo")),
            ("Reset", lambda: self._run("registration_reset")),
        ))
        fit = ttk.Frame(self)
        fit.grid(row=2, column=0, sticky="ew", pady=(ROW_GAP, 0))
        fit.columnconfigure(1, weight=1)
        ttk.Label(fit, text="Fit to").grid(row=0, column=0, padx=(0, COL_GAP))
        self.fit_combo = ttk.Combobox(fit, state="readonly", width=12, values=("the scan",))
        self.fit_combo.grid(row=0, column=1, sticky="ew")
        self.fit_combo.current(0)
        self.fit_button = ttk.Button(fit, text="Fit", width=0, command=self._fit)
        self.fit_button.grid(row=0, column=2, padx=(COL_GAP, 0))
        self.steps_frame = ttk.Frame(self)
        self.steps_frame.grid(row=3, column=0, sticky="w")
        self.step_buttons: list = []
        self._steps: list = []
        self.save_button, self.load_button = button_line(4, (
            ("Save transform...", lambda: self._file(ask_save_transform)),
            ("Load transform...", lambda: self._file(ask_load_transform)),
        ))
        (self.grid_button,) = button_line(5, (
            ("Save layer on the scan's grid...", lambda: self._file(ask_save_on_grid)),
        ))
        # one character asked for: the text takes the width that is there and never widens the panel
        self.help_label = ttk.Label(self, text=HELP_TEXT, width=1, justify=tk.LEFT, anchor="w",
                                    wraplength=HELP_WRAP)
        self.help_label.grid(row=6, column=0, sticky="ew", pady=(ROW_GAP, 0))
        self.help_label.bind("<Configure>", self._wrap_help)
        if isinstance(parent.master, tk.Canvas):  # the side panel scrolls: it may show less than the label
            parent.master.bind("<Configure>", self._wrap_help, add="+")

    def _wrap_help(self, _event: object = None) -> None:
        width = self.help_label.winfo_width()
        if width <= 1:  # not laid out yet
            return
        wrap = min(width - 4, HELP_WRAP)
        canvas = self.master.master
        if isinstance(canvas, tk.Canvas) and canvas.winfo_width() > 1:
            left = self.winfo_x() + self.help_label.winfo_x()  # the same room is left on the right
            wrap = min(wrap, canvas.winfo_width() - 2 * left)
        self.help_label.configure(wraplength=max(wrap, 1))

    def _run(self, name: str, *args) -> None:
        _call(self, self._callbacks, "Registration", name, *args)

    def _file(self, ask) -> None:
        if self._state is not None:
            ask(self, self._callbacks, self._state["layer_id"])

    def _fit(self) -> None:
        if self._state is None:
            return
        index = max(self.fit_combo.current(), 0)
        self._run("registration_fit", self._state["fit_targets"][index][0] or None)

    def _commit(self, kind: str) -> None:
        if self._state is None:
            return
        values = list(self._state["numbers"][kind])  # an unchanged field keeps its exact value
        changed = False
        for i, var in enumerate(self.vars[kind]):
            text = var.get().strip()
            if text == self._shown.get((kind, i)):
                continue
            try:
                values[i] = float(text)
                changed = True
            except ValueError:
                var.set(self._shown.get((kind, i), ""))
        if not changed:
            return
        self._run("on_viewer_registration_numbers", kind, values)
        self._write(force=True)  # a refused value goes back

    def _write(self, *, force: bool = False) -> None:
        if self._state is None:
            return
        for kind, _text in ROWS:
            for i, value in enumerate(self._state["numbers"][kind]):
                text = _fmt(value)
                if force or self._shown.get((kind, i)) != text or self.vars[kind][i].get() == "":
                    self.vars[kind][i].set(text)
                    self._shown[(kind, i)] = text

    def set_state(self, state: dict) -> None:
        if self._state is None or self._state["layer_id"] != state["layer_id"]:
            self._shown = {}
            self.fit_combo.current(0)
        self._state = state
        self._write()
        for button, on in ((self.undo_button, state["can_undo"]), (self.redo_button, state["can_redo"])):
            button.state(["!disabled"] if on else ["disabled"])
        names = tuple(name for _id, name in state["fit_targets"])
        if tuple(self.fit_combo.cget("values")) != names:
            self.fit_combo.configure(values=names)
            self.fit_combo.current(0)
        if state["steps"] != self._steps:
            self._steps = list(state["steps"])
            for button in self.step_buttons:
                button.destroy()
            self.step_buttons = []
            for token, label in self._steps:
                button = ttk.Button(self.steps_frame, text=label, width=0,
                                    command=lambda t=token: self._run("run_registration_step", t))
                button.pack(side=tk.LEFT, padx=(0, COL_GAP), pady=(ROW_GAP, 0))
                self.step_buttons.append(button)

    def clear(self) -> None:
        self._state = None
        self._shown = {}


class RegistrationHandles:
    """The frame with handles on the slice views; in the mode the handles own the left button."""

    def __init__(self, panel: Any, callbacks: Any) -> None:
        self._panel = panel  # the ViewerRightPanel
        self._callbacks = callbacks
        self.on = False
        self.changed = False
        self._drag: Optional[dict] = None
        self._job: Optional[str] = None
        self._crosshair: Optional[str] = None  # the plane of a Ctrl drag
        self._layer: Optional[str] = None
        self._pointer: Optional[tuple] = None  # (plane, x, y) while the pointer is over a view
        self._ctrl = False  # Ctrl (Command) is held: a press moves the crosshair
        self._keys_bound = False
        self._views_bound = False

    # ----- on and off -----

    def set_state(self, state: Optional[dict]) -> None:
        views = self._panel._views
        if state is None:
            if not self.on:
                return
            self.on, self.changed, self._layer = False, False, None
            self._pointer, self._ctrl = None, False
            self._stop()
            for view in views.values():
                view.handle_painter = None
                view._canvas.delete(TAG)
                view._canvas.configure(cursor="")
                _release_picture(view._canvas)
            return
        self.changed = state["changed"]
        if self.on and self._layer == state["layer_id"]:
            self.redraw()
            return
        self.on, self._layer = True, state["layer_id"]
        self._bind_keys()
        self._bind_views()
        for plane, view in views.items():
            view.handle_painter = lambda p=plane: self.paint(p)
        self.redraw()

    # ----- drawing -----

    def redraw(self) -> None:
        for plane in self._panel._views:
            self.paint(plane)

    def geometry(self, plane: str) -> Optional[tuple]:
        """``(view map, frame, handle places)`` of one view as it is drawn now."""
        view = self._panel._views[plane]
        state = view._render_state
        getter = getattr(self._callbacks, "registration_plane_geometry", None)
        if not self.on or state is None or not callable(getter):
            return None
        got = getter(plane)
        if got is None:
            return None
        view_map = reg.ViewMap.from_plane(*got, state)
        frame = reg.view_frame(self._callbacks.registration_matrix(), self._callbacks.registration_box(), view_map)
        return view_map, frame, reg.handles(frame, view.get_canvas_size())

    def paint(self, plane: str) -> None:
        """The fill of the zone under the pointer, the frame, the circle, the marks and the hint: canvas items
        only."""
        view = self._panel._views[plane]
        canvas = view._canvas
        try:
            got = self.geometry(plane)
        except Exception:
            logger.debug("Registration frame of %s failed", plane, exc_info=True)
            got = None
        if got is None:
            canvas.delete(TAG)
            return
        _view_map, frame, places = got
        size = view.get_canvas_size()
        circle = reg.move_circle(frame, size)
        drag = self._drag if self._drag is not None and self._drag["plane"] == plane else None
        pointer = None
        if drag is not None:
            pointer = drag["now"]
        elif self._drag is None and not self._ctrl and self._pointer is not None and self._pointer[0] == plane:
            pointer = self._pointer[1:]
        zone = None
        if drag is not None:
            zone = drag["kind"]
        elif pointer is not None:
            zone = reg.hit(frame, places, *pointer, circle)
        fill = None if pointer is None else reg.zone_fill(zone, frame, circle, size)
        turning = drag is not None and zone == "turn"  # the fill is in the picture's pixels, not above it

        # The marks that stay are left alone while they do not change: deleting them would make Tk draw the
        # whole frame and its fill again for every step of the pointer.
        marks = (zone, turning, fill, circle, tuple(float(v) for p in (frame.center, frame.a, frame.b) for v in p),
                 tuple(places.items()))
        kept = getattr(canvas, "registration_marks", None) == marks and bool(canvas.find_withtag(f"{TAG}:frame"))
        if kept:
            canvas.delete(f"{TAG}:moving")
        else:
            canvas.delete(TAG)
            if fill is not None:
                # first: everything of the mode lies above it
                if turning:
                    self._paint_beside(canvas, fill)
                else:
                    self._paint_fill(view, fill)
            self._paint_marks(canvas, frame, circle, places, zone)
            canvas.registration_marks = marks
        if pointer is None or zone is None:
            return
        if zone == "turn":
            self._paint_turn(canvas, frame, circle, pointer, dragging=drag is not None)
        text = reg.zone_label(zone) if drag is None else self._drag_hint(drag)
        if not kept:
            view._raise_direction_labels()  # the hint lies above them
        elif zone == "turn" and canvas.find_withtag("dirlabel"):
            canvas.tag_lower(f"{TAG}:moving", "dirlabel")
        self._paint_hint(canvas, pointer, text, size)

    @staticmethod
    def _paint_marks(canvas, frame, circle, places, zone) -> None:
        """The frame, the circle, the cross and the squares."""
        c, a, b = frame.center, frame.a, frame.b
        outline = [c + a + b, c + a - b, c - a - b, c - a + b, c + a + b]
        canvas.create_line(*[float(v) for p in outline for v in p], fill=FRAME_COLOR, width=1,
                           tags=(TAG, f"{TAG}:frame"))
        x, y, r = circle.x, circle.y, circle.radius
        look = {"outline": ACTIVE_COLOR, "width": 3} if zone == "move" else {"outline": FRAME_COLOR, "width": 1}
        if zone == "turn":
            look["dash"] = (4, 4)
        canvas.create_oval(x - r, y - r, x + r, y + r, tags=(TAG, f"{TAG}:circle"), **look)
        if circle.at_center:  # the cross marks the turning point, so it is not drawn anywhere else
            for line in ((x - 4, y, x + 5, y), (x, y - 4, x, y + 5)):
                canvas.create_line(*line, fill=FRAME_COLOR, tags=(TAG, f"{TAG}:cross"))
        for name, (px, py) in places.items():
            half = 7 if name == zone else 4
            canvas.create_rectangle(px - half, py - half, px + half, py + half, outline="#000000",
                                    fill=FRAME_COLOR, tags=(TAG, f"{TAG}:{name}"))

    @staticmethod
    def _paint_fill(view, fill: reg.Fill) -> None:
        """The transparent picture of the zone; the same picture while its shape stays."""
        canvas = view._canvas
        kept = getattr(canvas, "registration_fill", None)
        if kept is None or kept[0] != fill.shape:
            kept = (fill.shape, ImageTk.PhotoImage(fill_picture(fill), master=canvas))
            canvas.registration_fill = kept  # Tk drops a picture that nothing refers to
        canvas.create_image(*fill.at, anchor="nw", image=kept[1], tags=(TAG, f"{TAG}:fill"))
        title = getattr(view, "_title_id", None)
        if title is not None:
            canvas.tag_raise(title)

    @staticmethod
    def _paint_beside(canvas, fill: reg.Fill) -> None:
        """The fill where there is no image, during a turn drag: opaque shapes below the image, in the color
        the fill has over the background."""
        background = str(canvas.cget("background"))
        color = "#%02x%02x%02x" % tuple(
            _mixed(value // 257, over) for value, over in zip(canvas.winfo_rgb(background), FILL_RGBA[:3]))
        left, top = fill.at
        tags = (TAG, f"{TAG}:under")
        if len(fill.corners) >= 3:
            points = [v for x, y in fill.corners for v in (left + x, top + y)]
            canvas.create_polygon(*points, fill=color, outline="", tags=tags)
        x, y, r = fill.disc
        canvas.create_oval(left + x - r, top + y - r, left + x + r, top + y + r, fill=background, outline="",
                           tags=tags)
        canvas.tag_lower(f"{TAG}:under")

    def _tint(self, plane: str, picture: Image.Image) -> Image.Image:
        """The view's picture with the turn zone's fill in it."""
        view = self._panel._views[plane]
        try:
            got = self.geometry(plane)
            if got is None:
                return picture
            frame, size = got[1], view.get_canvas_size()
            fill = reg.zone_fill("turn", frame, reg.move_circle(frame, size), size)
            return picture if fill is None else tinted(picture, fill, view._render_state[2:4])
        except Exception:
            logger.debug("Registration fill of %s failed", plane, exc_info=True)
            return picture

    @staticmethod
    def _paint_turn(canvas, frame, circle, pointer, *, dragging: bool) -> None:
        """A short curved arrow about the turning point near the pointer; in a drag also the ray to it."""
        cx, cy = float(frame.center[0]), float(frame.center[1])
        dx, dy = pointer[0] - cx, pointer[1] - cy
        distance = math.hypot(dx, dy)
        if dragging:
            canvas.create_line(cx, cy, pointer[0], pointer[1], fill=FRAME_COLOR,
                               tags=(TAG, f"{TAG}:ray", f"{TAG}:moving"))
        inner = circle.radius + 10.0  # the arc lies outside the circle, a little off the pointer
        radius = distance - 18.0 if distance - 18.0 >= inner else max(distance + 18.0, inner)
        middle = math.atan2(dy, dx)
        half = min(22.0 / radius, 0.7)
        points = []
        for i in range(9):
            angle = middle - half + half * i / 4.0
            points += [cx + radius * math.cos(angle), cy + radius * math.sin(angle)]
        canvas.create_line(*points, fill=ACTIVE_COLOR, width=2, arrow=tk.BOTH, arrowshape=(7, 8, 3),
                           tags=(TAG, f"{TAG}:arrow", f"{TAG}:moving"))

    def _drag_hint(self, drag: dict) -> str:
        values = reg.drag_values(drag["kind"], drag["matrix"], self._callbacks.registration_matrix(), drag["box"],
                                 drag["view"], fine=drag["fine"], swept=drag["swept"])
        return reg.drag_text(drag["kind"], values, fine=drag["fine"])

    @staticmethod
    def _paint_hint(canvas, pointer, text: str, size) -> None:
        tags = (TAG, f"{TAG}:hint", f"{TAG}:moving")
        item = canvas.create_text(0, 0, anchor="nw", text=text, fill=HINT_TEXT, font="TkDefaultFont", tags=tags)
        x0, y0, x1, y1 = canvas.bbox(item)
        width, height = x1 - x0 + 8, y1 - y0 + 4
        left, top = reg.hint_place(pointer, (width, height), size)
        canvas.coords(item, left + 4 - x0, top + 2 - y0)
        plate = canvas.create_rectangle(left, top, left + width, top + height, fill=HINT_BACKGROUND,
                                        outline=HINT_BACKGROUND, tags=(TAG, f"{TAG}:plate", f"{TAG}:moving"))
        canvas.tag_lower(plate, item)

    # ----- the mouse -----

    def _is_crosshair(self, event) -> bool:
        keys = _CONTROL
        if self._panel.tk.call("tk", "windowingsystem") == "aqua":
            keys |= _MOD1  # Command
        return bool(int(getattr(event, "state", 0)) & keys)

    def _move_crosshair(self, plane: str, event) -> None:
        rc = self._panel._views[plane].canvas_to_image(int(event.x), int(event.y))
        if rc is not None:
            self._panel._on_view_click(plane, rc[0], rc[1])

    def press(self, plane: str, event) -> None:
        self._stop()
        if self._is_crosshair(event):
            self._crosshair = plane
            self._ctrl = True
            self._move_crosshair(plane, event)
            self.paint(plane)
            return
        got = self.geometry(plane)
        if got is None:
            return
        view_map, frame, places = got
        circle = reg.move_circle(frame, self._panel._views[plane].get_canvas_size())
        kind = reg.hit(frame, places, event.x, event.y, circle)
        if kind is None:
            return
        self._drag = {"plane": plane, "kind": kind, "start": (event.x, event.y), "view": view_map,
                      "matrix": self._callbacks.registration_matrix(), "box": self._callbacks.registration_box(),
                      "now": (event.x, event.y), "fine": False, "swept": 0.0}
        self._ctrl = False
        self._callbacks.registration_drag_begin()
        if kind == "turn":
            view = self._panel._views[plane]
            view.picture_tint = lambda picture: self._tint(plane, picture)
            view.repaint_picture()
        self.paint(plane)
        try:
            self._panel._views[plane]._canvas.focus_set()  # Esc and Ctrl+Z go to this view
        except tk.TclError:
            pass

    def motion(self, plane: str, event) -> None:
        if self.on:
            self._pointer = (plane, event.x, event.y)
        if self._crosshair == plane:
            self._move_crosshair(plane, event)
            return
        drag = self._drag
        if drag is None or drag["plane"] != plane:
            return
        self._take(drag, event)
        if self._job is None:  # one drawing for all the motion that has arrived: the picture follows
            self._job = self._panel.after_idle(self._draw)

    @staticmethod
    def _take(drag: dict, event) -> None:
        """The pointer and Shift of an event of the drag."""
        now = (event.x, event.y)
        if drag["kind"] == "turn":
            drag["swept"] = reg.sweep(drag["swept"], drag["matrix"], drag["box"], drag["view"], drag["now"], now)
        drag["now"] = now
        drag["fine"] = bool(int(getattr(event, "state", 0)) & _SHIFT)

    def _matrix(self, drag: dict):
        return reg.drag(drag["kind"], drag["matrix"], drag["box"], drag["view"], drag["start"], drag["now"],
                        fine=drag["fine"], swept=drag["swept"])

    def _draw(self) -> None:
        self._job = None
        if self._drag is not None:
            self._callbacks.registration_drag(self._matrix(self._drag))

    def release(self, plane: str, event) -> None:
        if self._crosshair is not None:
            self._crosshair = None
            return
        drag = self._drag
        if drag is None or drag["plane"] != plane:
            return
        self._take(drag, event)
        matrix = self._matrix(drag)
        self._stop()
        width, height = self._panel._views[plane].get_canvas_size()
        inside = 0 <= event.x < width and 0 <= event.y < height
        self._pointer = (plane, event.x, event.y) if inside else None
        self._callbacks.registration_drag_end(matrix)
        self.paint(plane)
        self._set_cursor(plane)

    def hover(self, plane: str, event) -> None:
        if not self.on or self._drag is not None:
            return
        old = self._pointer
        self._pointer = (plane, event.x, event.y)
        self._ctrl = self._is_crosshair(event)
        if old is not None and old[0] != plane:
            self.paint(old[0])
        self.paint(plane)
        self._set_cursor(plane)

    def leave(self, plane: str) -> None:
        """The pointer left a view: its hint and marks go (a drag keeps its own until the release)."""
        if not self.on or self._pointer is None or self._pointer[0] != plane or self._drag is not None:
            return
        self._pointer = None
        self.paint(plane)

    def _set_cursor(self, plane: str) -> None:
        """The pointer shape of the place under the pointer."""
        if self._pointer is None or self._pointer[0] != plane:
            return
        view = self._panel._views[plane]
        got = self.geometry(plane)
        kind = None
        if got is not None and not self._ctrl:
            circle = reg.move_circle(got[1], view.get_canvas_size())
            kind = reg.hit(got[1], got[2], *self._pointer[1:], circle)
        names = _TURN_CURSORS if kind == "turn" else (_CURSORS.get(kind, ""),)
        if str(view._canvas.cget("cursor")) == names[0]:
            return  # configuring a canvas draws all of it again
        for name in names:
            try:
                view._canvas.configure(cursor=name)
                return
            except tk.TclError:
                continue
        view._canvas.configure(cursor="")

    def _bind_views(self) -> None:
        """A view that is destroyed lets go of its picture."""
        if self._views_bound:
            return
        self._views_bound = True
        for view in self._panel._views.values():
            view._canvas.bind("<Destroy>", lambda e: _release_picture(e.widget), add="+")

    def _bind_keys(self) -> None:
        """Ctrl (Command) pressed or let go without a motion: the hint goes or comes back."""
        if self._keys_bound:
            return
        self._keys_bound = True
        names = ["Control_L", "Control_R"]
        if self._panel.tk.call("tk", "windowingsystem") == "aqua":
            names += ["Meta_L", "Meta_R"]
        top = self._panel.winfo_toplevel()
        for name in names:
            top.bind(f"<KeyPress-{name}>", lambda _e: self._hold(True), add="+")
            top.bind(f"<KeyRelease-{name}>", lambda _e: self._hold(False), add="+")

    def _hold(self, down: bool) -> None:
        if not self.on or down == self._ctrl:
            return
        self._ctrl = down
        if self._pointer is not None and self._drag is None:
            self.paint(self._pointer[0])
            self._set_cursor(self._pointer[0])

    def _stop(self) -> None:
        if self._job is not None:
            self._panel.after_cancel(self._job)
        self._job, self._drag, self._crosshair = None, None, None
        for view in self._panel._views.values():
            if getattr(view, "picture_tint", None) is not None:
                view.picture_tint = None
                view.repaint_picture()

    # ----- keys -----

    def escape(self) -> None:
        """Esc drops the drag in progress; else it leaves the mode, and asks first when there are changes."""
        if self._drag is not None:
            start = self._drag["matrix"]
            x, y = self._drag["now"]
            width, height = self._panel._views[self._drag["plane"]].get_canvas_size()
            if not (0 <= x < width and 0 <= y < height):
                self._pointer = None  # the drag had left the view
            self._stop()
            self._callbacks.registration_drag_end(start)
            return
        if self.changed and not messagebox.askyesno(
                "Registration", "Leave registration and discard the changes?", parent=self._panel):
            return
        self._callbacks.cancel_registration()

    def undo(self) -> None:
        if self._drag is None:
            self._callbacks.registration_undo()

    def redo(self) -> None:
        if self._drag is None:
            self._callbacks.registration_redo()
