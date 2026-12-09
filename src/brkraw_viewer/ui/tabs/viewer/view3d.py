"""The 3D pane of the Viewer tab (G-0010 C3): a canvas that shows ``core.render3d`` output.

Mouse (in this pane only): left-drag rotates, right-drag or Shift + left-drag pans, the wheel zooms,
a double click resets the view. Corner icons: reset view, quality (fast / full), snapshot (PNG) and a
menu with the "Glass brain" preset. Rendering runs in ``core.render3d.RenderWorker`` (a newer request
cancels an older one); the pane polls the worker with ``after()``, so the Tk thread never waits.
While dragging the reduced ("fast") path is drawn, the full path follows on release.
"""

from __future__ import annotations

import base64
import tkinter as tk
from tkinter import filedialog
from typing import Any, Callable, Optional

from brkraw_viewer.core import render3d as r3d

HINT = "3D view"
POLL_MS = 25
DRAG_DEGREES = 0.5
WHEEL_STEP = 1.1


def drag_mode(button: int, shift: bool) -> str:
    """What a drag does: ``rotate`` (left), ``pan`` (right, or left with Shift)."""
    if button in (2, 3) or (button == 1 and shift):
        return "pan"
    return "rotate"


class View3DPane(tk.Frame):
    """Fourth cell of the 2x2 layout (or the single view "3D")."""

    def __init__(self, parent: tk.Misc, *, callbacks: Any = None) -> None:
        super().__init__(parent, background="#111111")
        self._callbacks = callbacks
        # The hint is the first child (the layout contract of the empty pane).
        self._hint = tk.Label(self, text=HINT, foreground="#777777", background="#111111")
        self._hint.place(relx=0.5, rely=0.5, anchor="center")
        self._canvas = tk.Canvas(self, background="#111111", highlightthickness=0, bd=0)
        self._canvas_id: Optional[int] = None
        self._photo: Optional[tk.PhotoImage] = None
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
        self.rendered = 0  # images drawn so far (tests)
        self.last_quality: Optional[str] = None
        self._build_corner()
        self._canvas.bind("<ButtonPress-1>", lambda e: self._press(e, 1))
        self._canvas.bind("<ButtonPress-2>", lambda e: self._press(e, 2))
        self._canvas.bind("<ButtonPress-3>", lambda e: self._press(e, 3))
        for n in (1, 2, 3):
            self._canvas.bind(f"<B{n}-Motion>", self._motion)
            self._canvas.bind(f"<ButtonRelease-{n}>", self._release)
        self._canvas.bind("<Double-Button-1>", lambda _e: self.reset_view())
        self._canvas.bind("<MouseWheel>", self._wheel)
        self._canvas.bind("<Button-4>", lambda e: self._zoom(WHEEL_STEP))
        self._canvas.bind("<Button-5>", lambda e: self._zoom(1.0 / WHEEL_STEP))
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
        add("menu", "...", self._post_menu)

    def _post_menu(self) -> None:
        menu = tk.Menu(self, tearoff=False)
        for name in r3d.VIEW_PRESETS:
            menu.add_command(label=name, command=lambda n=name: self.apply_preset(n))
        b = self.buttons["menu"]
        menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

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

    def reset_view(self) -> None:
        self.camera = r3d.default_camera()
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
        self.request(self.quality if self._drag is None else "fast")

    def request(self, quality: str) -> None:
        """Ask the worker for an image of the current scene and camera (drawn when it is ready)."""
        scene = self._scene_now()
        w, h = self.winfo_width(), self.winfo_height()
        if scene is None or w < 8 or h < 8:
            self._show_empty(scene is None)
            return
        self._hint.place_forget()
        if not self._canvas.winfo_ismapped():
            self._canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
            self._corner.lift()
        self._last_size = (w, h)
        self._worker.submit(scene, self.camera, (w, h), quality, token=quality)
        self._schedule_poll()

    def _show_empty(self, empty: bool) -> None:
        if empty:
            self._canvas.place_forget()
            self._hint.place(relx=0.5, rely=0.5, anchor="center")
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

    def _draw(self, img: Any, quality: str) -> None:
        data = base64.b64encode(r3d.png_bytes(img))
        self._photo = tk.PhotoImage(master=self, data=data, format="png")
        w, h = self.winfo_width(), self.winfo_height()
        if self._canvas_id is None:
            self._canvas_id = self._canvas.create_image(w // 2, h // 2, image=self._photo)
        else:
            self._canvas.itemconfigure(self._canvas_id, image=self._photo)
            self._canvas.coords(self._canvas_id, w // 2, h // 2)
        self.rendered += 1
        self.last_quality = quality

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
        self._cancel_full()
        shift = bool(int(getattr(event, "state", 0)) & 0x1)
        self._drag = {"mode": drag_mode(button, shift), "x": event.x, "y": event.y}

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

    def _wheel(self, event: tk.Event) -> None:
        self._zoom(WHEEL_STEP if event.delta > 0 else 1.0 / WHEEL_STEP)

    def _zoom(self, factor: float) -> None:
        self.camera = self.camera.zoomed(factor)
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

    def _on_configure(self, _event: Optional[tk.Event] = None) -> None:
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.after(80, self._resized)

    def _resized(self) -> None:
        self._resize_job = None
        if self._scene is not None or self._provider is not None:
            self._ensure()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._worker.close()
