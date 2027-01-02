"""The 3D pane of the Viewer tab (G-0010 C3): a canvas that shows ``core.render3d`` output.

Mouse (in this pane only): left-drag rotates, right-drag or Shift + left-drag pans, the wheel zooms,
a double click resets the view. Corner icons: reset view, quality (fast / full), snapshot (PNG), "Cut"
(cut-away panel: a range per axis and a rough brain mask) and a menu with the "Glass brain" preset. The
empty pane has a "Turn on 3D" button. Rendering runs in ``core.render3d.RenderWorker`` (a newer request
cancels an older one); the pane polls the worker with ``after()``, so the Tk thread never waits.
While dragging the reduced ("fast") path is drawn, the full path follows on release.

An axis guide (``axis_guide.AxisGuide``, canvas items over the picture) stands in the top left corner; a
press on one of its ends turns the camera there in a short animation (``core.axisguide``). The "..." menu
switches it off.
"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Any, Callable, Optional

from PIL import Image, ImageTk

from brkraw_viewer.core import axisguide as ag
from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.ui.components.popup_menu import post_menu
from brkraw_viewer.ui.components.range_slider import HistogramRange
from brkraw_viewer.core.background import WHITE_HEX
from brkraw_viewer.utils import debug_log
from brkraw_viewer.ui.tabs.viewer.axis_guide import TAG as GUIDE_TAG, AxisGuide

HINT = "3D view"
TURN_ON = "Turn on 3D"
POLL_MS = 25
DRAG_DEGREES = 0.5
WHEEL_STEP = 1.1
TURN_SECONDS = 0.2
TURN_TICK_MS = 20


def drag_mode(button: int, shift: bool) -> str:
    """What a drag does: ``rotate`` (left), ``pan`` (right, or left with Shift)."""
    if button in (2, 3) or (button == 1 and shift):
        return "pan"
    return "rotate"


class View3DPane(tk.Frame):
    """Fourth cell of the 2x2 layout (or the single view "3D")."""

    def __init__(self, parent: tk.Misc, *, callbacks: Any = None) -> None:
        # Placed children request no space. Give grid a size above 1x1 so it
        # rearranges this pane even when the host stays the same size.
        super().__init__(parent, background="#111111", width=16, height=16)
        self._callbacks = callbacks
        # The hint is the first child (the layout contract of the empty pane).
        self._hint = tk.Label(self, text=HINT, foreground="#777777", background="#111111")
        self.turn_on_button: Optional[ttk.Button] = None
        self._canvas = tk.Canvas(self, background="#111111", highlightthickness=0, bd=0)
        self._canvas_id: Optional[int] = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._frame: Optional[Image.Image] = None
        self._worker = r3d.RenderWorker()
        self._provider: Optional[Callable[[], Optional[r3d.Scene]]] = None
        self._key: Any = None
        self._scene: Optional[r3d.Scene] = None
        self._built_key: Any = None
        self.camera = r3d.default_camera()
        self.quality = "full"
        self._drag: Optional[dict] = None
        self._last_size = (0, 0)
        self._poll_job: Optional[str] = None
        self._full_job: Optional[str] = None
        self._resize_job: Optional[str] = None
        self._resize_pending = False
        self._asked_at: Optional[float] = None  # debug log: when the awaited image was asked for
        self.rendered = 0  # images drawn so far (tests)
        self.last_quality: Optional[str] = None
        self._cut_drag = False
        self.guide = AxisGuide(self._canvas)
        self.guide_var = tk.BooleanVar(master=self, value=True)
        self._pointer: Optional[tuple] = None
        self._guide_press = False  # the last press was on an end of the guide
        self._turn: Optional[tuple] = None  # (start rot, target camera, start time) of a running turn
        self._turn_job: Optional[str] = None
        self._menu: Optional[tk.Menu] = None
        if callable(getattr(callbacks, "on_viewer_3d_turn_on", None)):
            self.turn_on_button = ttk.Button(self, text=TURN_ON, command=self.turn_on)
        self._place_empty()
        self._build_corner()
        self._build_cut_panel()
        self._canvas.bind("<ButtonPress-1>", lambda e: self._press(e, 1))
        self._canvas.bind("<ButtonPress-2>", lambda e: self._press(e, 2))
        self._canvas.bind("<ButtonPress-3>", lambda e: self._press(e, 3))
        for n in (1, 2, 3):
            self._canvas.bind(f"<B{n}-Motion>", self._motion)
            self._canvas.bind(f"<ButtonRelease-{n}>", self._release)
        self._canvas.bind("<Double-Button-1>", self._double)
        self._canvas.bind("<Motion>", self._hover)
        self._canvas.bind("<Leave>", self._leave)
        for modifier in ("", "Shift-"):
            for event in ("MouseWheel", "Button-4", "Button-5"):
                self._canvas.bind(f"<{modifier}{event}>", self._wheel)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", lambda _e: self._ensure())
        self.bind("<Destroy>", self._on_destroy, add="+")

    # ----- corner icons -----

    def _build_corner(self) -> None:
        self._corner = tk.Frame(self, background="#111111")
        self._corner.place(relx=1.0, y=2, anchor="ne")
        self.buttons: dict = {}

        def add(name: str, text: str, command: Callable[[], None]) -> None:
            b = tk.Label(self._corner, text=text, foreground="#cccccc", background="#2a2a2a", padx=4, pady=0,
                         cursor="hand2", relief="flat")
            b.pack(side=tk.LEFT, padx=1)
            b.bind("<Button-1>", lambda _e: command())
            self.buttons[name] = b

        add("reset", "Reset", self.reset_view)
        add("quality", "Full", self.toggle_quality)
        add("snapshot", "PNG", self.snapshot)
        add("cut", "Cut", self.toggle_cut_panel)
        add("menu", "...", self._post_menu)

    def _place_empty(self) -> None:
        """The hint, and under it the "Turn on 3D" button, in the middle of the empty pane."""
        if self.turn_on_button is None:
            self._hint.place(relx=0.5, rely=0.5, anchor="center")
            return
        self._hint.place(relx=0.5, rely=0.5, y=-4, anchor="s")
        self.turn_on_button.place(relx=0.5, rely=0.5, anchor="n")

    def turn_on(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_3d_turn_on", None)
        if callable(handler):
            handler()

    # ----- cut-away -----

    def _build_cut_panel(self) -> None:
        bg, fg = "#2a2a2a", "#cccccc"
        self.cut_panel = tk.Frame(self, background=bg)
        self.cut_panel.columnconfigure(1, weight=1)
        self.cut_sliders: dict = {}
        for row, axis in enumerate("xyz"):
            tk.Label(self.cut_panel, text=axis.upper(), foreground=fg, background=bg).grid(row=row, column=0, padx=4)
            slider = HistogramRange(self.cut_panel, height=14, width=80,
                                    on_change=lambda lo, hi, a=axis: self.set_clip(a, lo, hi))
            slider.set_data(None, 0.0, 1.0)
            slider.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=1)
            slider.bind("<ButtonPress-1>", lambda _e: self._set_cut_drag(True), add="+")
            slider.bind("<ButtonRelease-1>", lambda _e: self._set_cut_drag(False), add="+")
            self.cut_sliders[axis] = slider
        bottom = tk.Frame(self.cut_panel, background=bg)
        bottom.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.mask_var = tk.BooleanVar(master=self, value=False)
        self.mask_check = tk.Checkbutton(bottom, text="Brain mask", variable=self.mask_var, command=self._on_mask,
                                         foreground=fg, background=bg, activebackground=bg, activeforeground=fg,
                                         selectcolor="#111111", highlightthickness=0)
        self.mask_check.pack(side=tk.LEFT, padx=2)
        self.cut_reset = tk.Label(bottom, text="Reset cut", foreground=fg, background="#3a3a3a", padx=4,
                                  cursor="hand2")
        self.cut_reset.pack(side=tk.RIGHT, padx=4, pady=2)
        self.cut_reset.bind("<Button-1>", lambda _e: self.reset_cut())

    def toggle_cut_panel(self) -> None:
        if self.cut_panel.winfo_manager():
            self.cut_panel.place_forget()
            return
        self._sync_cut_panel()
        self.cut_panel.place(relx=0.0, rely=1.0, relwidth=1.0, anchor="sw")
        self.cut_panel.lift()

    def _sync_cut_panel(self) -> None:
        getter = getattr(self._callbacks, "viewer_3d_cut", None)
        if not callable(getter):
            return
        cut = getter()
        for axis, (lo, hi) in zip("xyz", cut["clip"]):
            self.cut_sliders[axis].set_window(lo, hi)
        self.mask_var.set(bool(cut["mask"]))

    def set_clip(self, axis: str, lo: float, hi: float) -> None:
        handler = getattr(self._callbacks, "on_viewer_3d_clip", None)
        if callable(handler):
            lo, hi = min(max(float(lo), 0.0), 1.0), min(max(float(hi), 0.0), 1.0)
            handler(axis, min(lo, hi), hi)

    def _on_mask(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_3d_mask", None)
        if callable(handler):
            handler(bool(self.mask_var.get()))

    def reset_cut(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_3d_cut_reset", None)
        if callable(handler):
            handler()
            self._sync_cut_panel()

    def _set_cut_drag(self, dragging: bool) -> None:
        """Reduced renders while a cut slider is dragged, the full one on release."""
        self._cut_drag = dragging
        if not dragging:
            self._schedule_full()

    def set_white_background(self, white: bool) -> None:
        """The empty pane and the canvas around the picture; the picture's own background comes from the scene."""
        color = WHITE_HEX if white else "#111111"
        for widget in (self, self._hint, self._canvas, self._corner):
            widget.configure(background=color)

    def _post_menu(self) -> None:
        menu = tk.Menu(self, tearoff=False)
        for name in r3d.VIEW_PRESETS:
            menu.add_command(label=name, command=lambda n=name: self.apply_preset(n))
        menu.add_separator()
        menu.add_checkbutton(label="Axis guide", variable=self.guide_var, command=self._draw_guide)
        self._menu = menu
        post_menu(menu, button=self.buttons["menu"], temporary=True)

    def apply_preset(self, name: str) -> None:
        handler = getattr(self._callbacks, "on_viewer_3d_preset", None)
        if callable(handler):
            handler(name)

    def toggle_quality(self) -> None:
        self.set_quality("fast" if self.quality == "full" else "full")

    def set_quality(self, quality: str) -> None:
        """``fast`` keeps the reduced path always; ``full`` renders full quality on release."""
        if quality not in r3d.QUALITIES:
            raise ValueError(f"quality: got {quality!r}, expected one of {r3d.QUALITIES}")
        self.quality = quality
        self.buttons["quality"].configure(text="Full" if quality == "full" else "Fast")
        self.request(quality)

    # ----- axis guide -----

    def set_axis_guide(self, on: bool) -> None:
        self.guide_var.set(bool(on))
        self._draw_guide()

    def guide_names(self) -> dict:
        """``{end: (name, positive)}`` for the grid drawn in 3D."""
        getter = getattr(self._callbacks, "viewer_3d_axis_labels", None)
        return ag.end_names(getter() if callable(getter) else None)

    def _draw_guide(self) -> None:
        scene = self._scene
        if scene is None or not self.guide_var.get() or not self._canvas.winfo_manager():
            self.guide.clear()
            hover = None
        else:
            hover = self.guide.draw(self.camera, self.guide_names(), scene.settings.background,
                                    (self.winfo_width(), self.winfo_height()),
                                    (self._corner.winfo_reqwidth(), self._corner.winfo_reqheight() + 2),  # at y=2
                                    self._pointer)
        self._canvas.configure(cursor="" if hover is None else "hand2")

    def _hover(self, event: tk.Event) -> None:
        before = None if self._pointer is None else self.guide.hit(*self._pointer)
        self._pointer = (event.x, event.y)
        if self.guide.hit(*self._pointer) != before:
            self._draw_guide()

    def _leave(self, _event: Optional[tk.Event] = None) -> None:
        if self._pointer is not None:
            self._pointer = None
            self._draw_guide()

    def _guide_end_at(self, event: tk.Event) -> Optional[ag.End]:
        """The end a left press without Shift is on; None for every other place."""
        if int(getattr(event, "state", 0)) & 0x1:
            return None
        return self.guide.hit(event.x, event.y)

    def press_end(self, end: ag.End) -> None:
        """Turn to ``end`` of the guide (to the opposite side when it already faces the viewer)."""
        self._end_turn()
        self._cancel_full()
        self._drag = None
        self._turn = (self.camera.rot, ag.press_target(self.camera, end), time.perf_counter())
        self._turn_job = self.after(TURN_TICK_MS, self._turn_step)

    def _turn_step(self) -> None:
        self._turn_job = None
        if self._turn is None:
            return
        start, target, began = self._turn
        t = (time.perf_counter() - began) / TURN_SECONDS
        if t >= 1.0:
            self._end_turn(finish=True)
            self.request("fast")
            self._schedule_full()
            return
        eased = t * t * (3.0 - 2.0 * t)
        self.camera = r3d.Camera(ag.turn_rotation(start, target.rot, eased), self.camera.zoom, self.camera.pan)
        self._turn_job = self.after(TURN_TICK_MS, self._turn_step)
        self._poll_now()
        if self._worker.busy:  # a newer request would cancel the picture in work: only the guide moves
            self._draw_guide()
        else:
            self.request("fast")

    def _end_turn(self, *, finish: bool = False) -> None:
        """Stop a running turn where it is, or at its target when ``finish``."""
        if self._turn is None:
            return
        if self._turn_job is not None:
            self.after_cancel(self._turn_job)
            self._turn_job = None
        if finish:
            self.camera = r3d.Camera(self._turn[1].rot, self.camera.zoom, self.camera.pan)
        self._turn = None

    def reset_view(self) -> None:
        self._end_turn()
        self.camera = r3d.default_camera()
        self._notify_zoom()
        self.request(self.quality)

    def snapshot(self, path: Optional[str] = None) -> Optional[str]:
        """Save the current view as a PNG at full quality; asks for the file when ``path`` is None."""
        scene = self._scene_now()
        if scene is None:
            return None
        if path is None:
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".png", filetypes=[("PNG", "*.png")])
            if not path:
                return None
        w, h = max(self.winfo_width(), 64), max(self.winfo_height(), 64)
        img = r3d.render(scene, self.camera, (w, h), "full")
        if img is None:
            return None
        r3d.to_png(img, str(path))
        return str(path)

    # ----- scene -----

    def set_scene_provider(self, provider: Optional[Callable[[], Optional[r3d.Scene]]], key: Any = None) -> None:
        """The controller's lazy scene and its change key; a new key re-renders (when visible)."""
        self._provider = provider
        if key != self._key:
            self._end_turn(finish=True)
            self._key = key
            self._scene = None
            self._built_key = None
            self._ensure()

    def _scene_now(self) -> Optional[r3d.Scene]:
        if self._provider is None:
            return None
        if self._scene is None or self._built_key != self._key:
            try:
                self._scene = self._provider()
            except Exception:
                self._scene = None
            self._built_key = self._key
        return self._scene

    def _ensure(self) -> None:
        if not self.winfo_ismapped():
            return
        moving = self._drag is not None or self._cut_drag or self._turn is not None or self._resize_job is not None
        self.request("fast" if moving else self.quality)

    def request(self, quality: str) -> None:
        """Ask the worker for an image of the current scene and camera (drawn when it is ready)."""
        scene = self._scene_now()
        w, h = self.winfo_width(), self.winfo_height()
        if scene is None or w < 8 or h < 8:
            self._show_empty(scene is None)
            return
        self._hint.place_forget()
        if self.turn_on_button is not None:
            self.turn_on_button.place_forget()
        if not self._canvas.winfo_ismapped():
            self._canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
            self._corner.lift()
            self.cut_panel.lift()
        self._resize_pending = False
        self._draw_guide()
        if debug_log.on():
            self._asked_at = time.perf_counter()
            debug_log.event("3d", "render asked canvas=%dx%d quality=%s", w, h, quality)
        self._worker.submit(scene, self.camera, (w, h), quality, token=quality)
        self._schedule_poll()

    def _show_empty(self, empty: bool) -> None:
        if empty:
            self._frame = None
            self._photo = None
            self._end_turn(finish=True)
            self.guide.clear()
            self._pointer = None
            self._canvas.place_forget()
            self.cut_panel.place_forget()
            self._place_empty()
            self._corner.lift()

    def _schedule_poll(self) -> None:
        if self._poll_job is None:
            self._poll_job = self.after(POLL_MS, self._poll)

    def _poll(self) -> None:
        self._poll_job = None
        got = self._worker.poll()
        if got is not None:
            self._draw(got[2], got[1])
        if self._worker.busy:
            self._schedule_poll()
        else:  # finished between the two reads
            got = self._worker.poll()
            if got is not None:
                self._draw(got[2], got[1])
            if self._resize_pending:
                self._ensure()

    def _draw(self, img: Any, quality: str) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        # A completed frame can still be waiting in the worker when the pane changes size.
        if img.shape[:2] != (h, w) or self._scene is None:
            return
        self._frame = Image.fromarray(img).convert("RGB")
        self._show_frame(w, h)
        self.rendered += 1
        self.last_quality = quality
        if debug_log.on():
            ms = -1.0 if self._asked_at is None else (time.perf_counter() - self._asked_at) * 1000.0
            debug_log.event("3d", "render drawn canvas=%dx%d quality=%s ms=%.1f", w, h, quality, ms)

    def _show_frame(self, w: int, h: int) -> None:
        """Fit the last render around its center. Pan also scales with the shorter side."""
        frame = self._frame
        if frame is None:
            return
        if frame.size != (w, h):
            scale = min(w, h) / min(frame.size)
            size = (round(frame.width * scale), round(frame.height * scale))
            frame = frame.resize(size, Image.Resampling.NEAREST)
        self._photo = ImageTk.PhotoImage(frame, master=self)
        if self._canvas_id is None:
            self._canvas_id = self._canvas.create_image(w // 2, h // 2, image=self._photo)
            self._canvas.tag_raise(GUIDE_TAG)
        else:
            self._canvas.itemconfigure(self._canvas_id, image=self._photo)
            self._canvas.coords(self._canvas_id, w // 2, h // 2)

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Block until the worker finished and its image is drawn (tests)."""
        ok = self._worker.wait(timeout)
        self._poll_now()
        return ok

    def _poll_now(self) -> None:
        got = self._worker.poll()
        if got is not None:
            self._draw(got[2], got[1])

    # ----- mouse -----

    def _press(self, event: tk.Event, button: int) -> None:
        self._end_turn()
        self._cancel_full()
        end = self._guide_end_at(event) if button == 1 else None
        self._guide_press = end is not None
        if end is not None:
            self.press_end(end)
            return
        shift = bool(int(getattr(event, "state", 0)) & 0x1)
        self._drag = {"mode": drag_mode(button, shift), "x": event.x, "y": event.y}

    def _double(self, event: tk.Event) -> None:
        end = self._guide_end_at(event)
        if end is not None:
            self._guide_press = True
            self.press_end(end)
        elif not self._guide_press:  # else: the second click on the guide, whose end has moved away
            self.reset_view()

    def _motion(self, event: tk.Event) -> None:
        d = self._drag
        if d is None:
            return
        dx, dy = event.x - d["x"], event.y - d["y"]
        d["x"], d["y"] = event.x, event.y
        if d["mode"] == "pan":
            m = float(max(min(self._last_size), 1))
            self.camera = self.camera.panned(dx / m, dy / m)
        else:
            self.camera = self.camera.dragged(dx, dy, DRAG_DEGREES)
        self.request("fast")

    def _release(self, _event: Optional[tk.Event] = None) -> None:
        if self._drag is None:
            return
        self._drag = None
        self._schedule_full()

    def _wheel(self, event: tk.Event) -> str:
        up = event.num == 4 if event.num in (4, 5) else event.delta > 0
        self._zoom(WHEEL_STEP if up else 1.0 / WHEEL_STEP)
        return "break"

    def set_zoom(self, value: float) -> None:
        """Apply the Zoom control's absolute value without changing rotation or pan."""
        self._zoom(value / self.camera.zoom)

    def _notify_zoom(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_3d_zoom", None)
        if callable(handler):
            handler(self.camera.zoom)

    def _zoom(self, factor: float) -> None:
        self._end_turn()
        self.camera = self.camera.zoomed(factor)
        self._notify_zoom()
        self.request("fast")
        self._schedule_full()

    def _schedule_full(self) -> None:
        self._cancel_full()
        if self.quality == "full":
            self._full_job = self.after(120, lambda: self.request("full"))

    def _cancel_full(self) -> None:
        if self._full_job is not None:
            try:
                self.after_cancel(self._full_job)
            except Exception:
                pass
            self._full_job = None

    def _on_configure(self, event: Optional[tk.Event] = None) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        debug_log.event("3d", "configure %sx%s", w, h)
        if (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        if self._provider is None:
            return
        self._show_frame(w, h)
        self._cancel_full()
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(80, self._resized)
        # During a continuous resize, let the worker finish and pick up the latest size in _poll.
        self._resize_pending = self._worker.busy
        if not self._resize_pending and self.winfo_ismapped():
            self.request("fast")

    def _resized(self) -> None:
        self._resize_job = None
        self._resize_pending = False
        debug_log.event("3d", "refit fired")
        if self._scene is not None or self._provider is not None:
            self._ensure()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._end_turn()
            self._worker.close()
