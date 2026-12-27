"""The window side of the registration mode: the bar over the views, the numbers and buttons in the side
panel, and the frame with handles on the slice views (the maths is in ``core.registration``)."""
from __future__ import annotations

import logging
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Optional

from brkraw_viewer.core import registration as reg
from brkraw_viewer.ui.tabs.viewer.layout import COL_GAP, FRAME_PAD, ROW_GAP

logger = logging.getLogger("brkraw.viewer")

#: (field kind, label)
ROWS = (("move", "Move mm"), ("turn", "Turn deg"), ("size", "Size %"))
TAG = "reghandles"
FRAME_COLOR = "#ffcc00"
_SHIFT, _CONTROL, _MOD1 = 0x0001, 0x0004, 0x0008
_CURSORS = {"move": "fleur", "turn": "exchange", "a+": "sb_h_double_arrow", "a-": "sb_h_double_arrow",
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
        self.apply_button = ttk.Button(self, text="Apply", command=lambda: _call(
            self, callbacks, "Registration", "apply_registration"))
        self.apply_button.grid(row=0, column=1, padx=(COL_GAP, 0))
        self.cancel_button = ttk.Button(self, text="Cancel", command=lambda: _call(
            self, callbacks, "Registration", "cancel_registration"))
        self.cancel_button.grid(row=0, column=2, padx=(COL_GAP, 0))

    def set_state(self, state: dict) -> None:
        self.label.configure(text=f"Registration: {state['layer_name']} to {state['scan_name']}")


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
        ttk.Label(self, text="Shift: finer. Ctrl+click: crosshair.").grid(
            row=6, column=0, sticky="w", pady=(ROW_GAP, 0))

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

    # ----- on and off -----

    def set_state(self, state: Optional[dict]) -> None:
        views = self._panel._views
        if state is None:
            if not self.on:
                return
            self.on, self.changed, self._layer = False, False, None
            self._stop()
            for view in views.values():
                view.handle_painter = None
                view._canvas.delete(TAG)
                view._canvas.configure(cursor="")
            return
        self.changed = state["changed"]
        if self.on and self._layer == state["layer_id"]:
            self.redraw()
            return
        self.on, self._layer = True, state["layer_id"]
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
        canvas = self._panel._views[plane]._canvas
        canvas.delete(TAG)
        try:
            got = self.geometry(plane)
        except Exception:
            logger.debug("Registration frame of %s failed", plane, exc_info=True)
            return
        if got is None:
            return
        _view_map, frame, places = got
        c, a, b = frame.center, frame.a, frame.b
        outline = [c + a + b, c + a - b, c - a - b, c - a + b, c + a + b]
        canvas.create_line(*[float(v) for p in outline for v in p], fill=FRAME_COLOR, width=1, tags=(TAG,))
        canvas.create_line(*places["b+"], *places["turn"], fill=FRAME_COLOR, tags=(TAG,))
        for name, (x, y) in places.items():
            make = canvas.create_oval if name == "turn" else canvas.create_rectangle
            half = 5 if name == "turn" else 4
            make(x - half, y - half, x + half, y + half, outline="#000000", fill=FRAME_COLOR,
                 tags=(TAG, f"{TAG}:{name}"))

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
            self._move_crosshair(plane, event)
            return
        got = self.geometry(plane)
        if got is None:
            return
        view_map, frame, places = got
        kind = reg.hit(frame, places, event.x, event.y)
        if kind is None:
            return
        self._drag = {"plane": plane, "kind": kind, "start": (event.x, event.y), "view": view_map,
                      "matrix": self._callbacks.registration_matrix(), "box": self._callbacks.registration_box(),
                      "now": (event.x, event.y), "fine": False}
        self._callbacks.registration_drag_begin()
        try:
            self._panel._views[plane]._canvas.focus_set()  # Esc and Ctrl+Z go to this view
        except tk.TclError:
            pass

    def motion(self, plane: str, event) -> None:
        if self._crosshair == plane:
            self._move_crosshair(plane, event)
            return
        drag = self._drag
        if drag is None or drag["plane"] != plane:
            return
        drag["now"] = (event.x, event.y)
        drag["fine"] = bool(int(getattr(event, "state", 0)) & _SHIFT)
        if self._job is None:  # one drawing for all the motion that has arrived: the picture follows
            self._job = self._panel.after_idle(self._draw)

    def _matrix(self, drag: dict):
        return reg.drag(drag["kind"], drag["matrix"], drag["box"], drag["view"], drag["start"], drag["now"],
                        fine=drag["fine"])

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
        drag["now"] = (event.x, event.y)
        drag["fine"] = bool(int(getattr(event, "state", 0)) & _SHIFT)
        matrix = self._matrix(drag)
        self._stop()
        self._callbacks.registration_drag_end(matrix)

    def hover(self, plane: str, event) -> None:
        if not self.on or self._drag is not None:
            return
        got = self.geometry(plane)
        kind = None if got is None else reg.hit(got[1], got[2], event.x, event.y)
        canvas = self._panel._views[plane]._canvas
        try:
            canvas.configure(cursor=_CURSORS.get(kind, ""))
        except tk.TclError:
            canvas.configure(cursor="")

    def _stop(self) -> None:
        if self._job is not None:
            self._panel.after_cancel(self._job)
        self._job, self._drag, self._crosshair = None, None, None

    # ----- keys -----

    def escape(self) -> None:
        """Esc drops the drag in progress; else it leaves the mode, and asks first when there are changes."""
        if self._drag is not None:
            start = self._drag["matrix"]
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
