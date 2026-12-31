"""Save-movie popup of the Viewer tab: view, axis, range, fps, format and scale; export with progress.

The export steps one axis (Frame, X, Y or Z). The Tk thread steps the viewer through its indices and
renders each one (cheap); the encoding runs on a
``core.movie.MovieJob`` thread. A 3D frame is handed over as a callable and rendered on the thread.
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Any, Callable, Dict, List, Optional, Sequence

from brkraw_viewer.core import movie as mv
from brkraw_viewer.ui.assets import apply_window_icon
from brkraw_viewer.ui.components.tooltip import Tooltip

TICK_MS = 5
READY_TIMEOUT_S = 30.0
NEEDS_FULL_LOAD = "needs Full load"  # tooltip of the Axis box while Frame is left out of the list

VIEW_LABELS = {"xy": "xy", "xz": "xz", "zy": "zy", "mosaic": "Mosaic", "3d": "3D"}


class MovieExportDialog(tk.Toplevel):
    """``source`` offers ``axis_count(axis)``, ``axis_index(axis)``, ``goto(axis, index)``, ``ready()``,
    ``grab(view)`` (an RGB array, a callable giving one, or None) and ``probe(view)`` (native (w, h)).
    ``axes`` lists the steppable axes (``frame``, ``x``, ``y``, ``z``); the range and fps apply to the one picked.
    While frames are missing (preview) Frame is left out of the list (tooltip "needs Full load"); the popup never
    starts a Full load."""

    def __init__(self, parent: tk.Misc, *, source: Any, views: Sequence[str], default_view: str,
                 fps: int, ask_path: Optional[Callable[[str, str], str]] = None,
                 axes: Sequence[str] = mv.AXES, default_axis: str = mv.DEFAULT_AXIS) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.title("Save movie")
        self.transient(parent.winfo_toplevel())
        self._src = source
        self._ask_path = ask_path or self._ask_path_dialog
        self._job: Optional[mv.MovieJob] = None
        self._frames: List[int] = []
        self._pos = 0
        self._origin = 0
        self._axis_run = mv.DEFAULT_AXIS
        self._after: Optional[str] = None
        self._waited = 0.0
        self.result: Optional[str] = None  # the file written, once done
        self._axes = [mv.normalize_axis(a) for a in axes]
        first = mv.normalize_axis(default_axis)
        if first not in self._axes:
            first = self._axes[0]
        n = max(int(source.axis_count(first)), 1)
        self._n = n
        pad = {"padx": 6, "pady": 3}
        body = ttk.Frame(self, padding=8)
        body.grid(row=0, column=0, sticky="nsew")
        self._view = tk.StringVar(master=self, value=default_view if default_view in views else views[0])
        self._axis = tk.StringVar(master=self, value=mv.AXIS_LABELS[first])
        self._start = tk.IntVar(master=self, value=1)
        self._end = tk.IntVar(master=self, value=n)
        self._fps = tk.IntVar(master=self, value=int(fps))
        self._fmt = tk.StringVar(master=self, value=mv.FORMAT_LABELS["apng"])
        self._scale = tk.IntVar(master=self, value=1)
        r = 0
        ttk.Label(body, text="View").grid(row=r, column=0, sticky="w", **pad)
        self.view_box = ttk.Combobox(body, state="readonly", width=12, textvariable=self._view,
                                     values=[VIEW_LABELS.get(v, v) for v in views])
        self._view_names = list(views)
        self.view_box.set(VIEW_LABELS.get(self._view.get(), self._view.get()))
        self.view_box.grid(row=r, column=1, sticky="w", **pad)
        self.view_box.bind("<<ComboboxSelected>>", lambda _e: self._view_changed())
        r += 1
        ttk.Label(body, text="Axis").grid(row=r, column=0, sticky="w", **pad)
        self.axis_box = ttk.Combobox(body, state="readonly", width=12, textvariable=self._axis,
                                     values=[mv.AXIS_LABELS[a] for a in self._axes],
                                     postcommand=self._sync_axis_choices)
        self._axis_tip = Tooltip(self.axis_box, "")
        self._picked = first
        self.axis_box.grid(row=r, column=1, sticky="w", **pad)
        self.axis_box.bind("<<ComboboxSelected>>", lambda _e: self._axis_changed())
        r += 1
        ttk.Label(body, text="Range").grid(row=r, column=0, sticky="w", **pad)
        rng = ttk.Frame(body)
        rng.grid(row=r, column=1, sticky="w", **pad)
        self.start_spin = ttk.Spinbox(rng, from_=1, to=n, width=5, textvariable=self._start)
        self.start_spin.pack(side=tk.LEFT)
        ttk.Label(rng, text=" to ").pack(side=tk.LEFT)
        self.end_spin = ttk.Spinbox(rng, from_=1, to=n, width=5, textvariable=self._end)
        self.end_spin.pack(side=tk.LEFT)
        r += 1
        ttk.Label(body, text="fps").grid(row=r, column=0, sticky="w", **pad)
        self.fps_spin = ttk.Spinbox(body, from_=1, to=60, width=5, textvariable=self._fps)
        self.fps_spin.grid(row=r, column=1, sticky="w", **pad)
        r += 1
        ttk.Label(body, text="Format").grid(row=r, column=0, sticky="w", **pad)
        self.format_box = ttk.Combobox(body, state="readonly", width=16, textvariable=self._fmt,
                                       values=[mv.FORMAT_LABELS[f] for f in mv.FORMATS])
        self.format_box.grid(row=r, column=1, sticky="w", **pad)
        self.format_box.bind("<<ComboboxSelected>>", lambda _e: self._format_changed())
        r += 1
        ttk.Label(body, text="Scale").grid(row=r, column=0, sticky="w", **pad)
        self.scale_spin = ttk.Spinbox(body, from_=mv.MIN_SCALE, to=mv.MAX_SCALE, width=5, textvariable=self._scale)
        self.scale_spin.grid(row=r, column=1, sticky="w", **pad)
        r += 1
        self._note = ttk.Label(body, text=mv.NO_INTERPOLATION_NOTE, wraplength=320, justify=tk.LEFT)
        self._note.grid(row=r, column=0, columnspan=2, sticky="w", **pad)
        r += 1
        self._gif_note = ttk.Label(body, text="", wraplength=320, justify=tk.LEFT)
        self._gif_note.grid(row=r, column=0, columnspan=2, sticky="w", **pad)
        r += 1
        self.progress = ttk.Progressbar(body, maximum=100, mode="determinate")
        self.progress.grid(row=r, column=0, columnspan=2, sticky="ew", **pad)
        r += 1
        self._msg = ttk.Label(body, text="", wraplength=320, justify=tk.LEFT)
        self._msg.grid(row=r, column=0, columnspan=2, sticky="w", **pad)
        r += 1
        btns = ttk.Frame(body)
        btns.grid(row=r, column=0, columnspan=2, sticky="e", **pad)
        self.save_button = ttk.Button(btns, text="Save...", command=self.start)
        self.save_button.pack(side=tk.LEFT, padx=(0, 6))
        self.cancel_button = ttk.Button(btns, text="Cancel", command=self.cancel)
        self.cancel_button.pack(side=tk.LEFT)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self._ready_after: Optional[str] = None
        self._view_changed()
        self._format_changed()
        self._sync_ready()

    # ----- inputs -----

    @staticmethod
    def _ask_path_dialog(suffix: str, initial: str) -> str:
        return filedialog.asksaveasfilename(defaultextension=suffix, initialfile=initial,
                                            filetypes=[(suffix.lstrip(".").upper(), "*" + suffix)]) or ""

    def view_name(self) -> str:
        shown = self.view_box.get()
        for name in self._view_names:
            if VIEW_LABELS.get(name, name) == shown or name == shown:
                return name
        return self._view_names[0]

    def format_name(self) -> str:
        return mv.normalize_format(self._fmt.get())

    def axis_name(self) -> str:
        return mv.normalize_axis(self._axis.get())

    def _preview(self) -> bool:
        """True while a scan with more than one frame holds frame 0 only."""
        probe = getattr(self._src, "frames_ready", None)
        if not callable(probe):
            return False
        try:
            return not bool(probe()) and int(self._src.axis_count("frame")) > 1
        except Exception:
            return False

    def _frames_missing(self) -> bool:
        """True for the Frame axis in preview: such a movie would repeat frame 0."""
        return self.axis_name() == "frame" and self._preview()

    def _sync_axis_choices(self) -> bool:
        """Leave Frame out of the Axis choices in preview; returns True in preview."""
        preview = self._preview()
        self.axis_box.configure(values=[mv.AXIS_LABELS[a] for a in self._axes if not (preview and a == "frame")])
        self._axis_tip.text = NEEDS_FULL_LOAD if preview else ""
        return preview

    def _frames_loading(self) -> bool:
        probe = getattr(self._src, "frames_loading", None)
        if not callable(probe):
            return False
        try:
            return bool(probe())
        except Exception:
            return False

    def _sync_ready(self) -> None:
        """Follows the load state: the Frame choice, and Save while the Frame axis is picked in preview."""
        self._ready_after = None
        preview = self._sync_axis_choices()
        if preview:  # poll until the Full load (started elsewhere) ends
            try:
                self._ready_after = self.after(300, self._sync_ready)
            except tk.TclError:
                self._ready_after = None
        if self._job is not None:
            return
        missing = self._frames_missing()
        self.save_button.state(["disabled" if missing else "!disabled"])
        if missing:
            if self._frames_loading():
                self._msg.configure(text="Save needs all frames: loading all frames...")
            else:
                self._msg.configure(text="Save needs all frames: run a Full load first.")
        elif self._msg.cget("text").startswith("Save needs all frames"):
            self._msg.configure(text="")

    def _axis_changed(self) -> None:
        """The range follows the picked axis: all its indices by default. Frame cannot be picked in preview."""
        if self._frames_missing() and self._picked != "frame":
            self._axis.set(mv.AXIS_LABELS[self._picked])
            return
        self._picked = self.axis_name()
        self._stop_ready_poll()
        self._sync_ready()
        try:
            n = max(int(self._src.axis_count(self.axis_name())), 1)
        except Exception:
            n = 1
        self._n = n
        self.start_spin.configure(to=n)
        self.end_spin.configure(to=n)
        self._start.set(1)
        self._end.set(n)

    def _view_changed(self) -> None:
        try:
            w, h = self._src.probe(self.view_name())
            self._scale.set(mv.default_scale(w, h))
        except Exception:
            self._scale.set(1)

    def _format_changed(self) -> None:
        self._gif_note.configure(text=self._gif_message() if self.format_name() == "gif" else "")

    def _gif_message(self) -> str:
        """GIF is lossless only up to 256 colors; the popup says so before the data is known."""
        return "GIF is lossless for up to 256 colors; with more it says: " + mv.GIF_WARNING

    def settings(self) -> Dict[str, Any]:
        n = self._n
        start = min(max(int(self._start.get()), 1), n)
        end = min(max(int(self._end.get()), start), n)
        return {"view": self.view_name(), "axis": self.axis_name(), "start": start - 1, "end": end - 1,
                "fps": min(max(int(self._fps.get()), 1), 60), "format": self.format_name(),
                "scale": mv.clamp_scale(self._scale.get())}

    # ----- run -----

    def start(self, path: Optional[str] = None, *, step: int = 1) -> None:
        if self._job is not None:
            return
        if self._frames_missing():  # the scan went back to preview while the popup was open
            self._stop_ready_poll()
            self._sync_ready()
            return
        try:
            s = self.settings()
        except (tk.TclError, ValueError):
            self._msg.configure(text="Error: a field is not a number")
            return
        suffix = mv.FORMAT_SUFFIX[s["format"]]
        target = path or self._ask_path(suffix, "movie" + suffix)
        if not target:
            return
        if not target.lower().endswith(suffix):
            target += suffix
        self._frames = list(range(s["start"], s["end"] + 1, max(int(step), 1)))
        self._pos = 0
        self._axis_run = s["axis"]
        self._origin = int(self._src.axis_index(self._axis_run))
        self._waited = 0.0
        self._target = target
        self._settings = s
        try:
            self._job = mv.MovieJob(target, s["format"], s["fps"], s["scale"])
        except Exception as exc:
            self._msg.configure(text=f"Error: {exc}")
            return
        self.progress.configure(maximum=max(len(self._frames), 1), value=0)
        self.save_button.state(["disabled"])
        self._msg.configure(text="Exporting...")
        self._stepping = False
        self._after = self.after(0, self._step)

    def _finish_viewer(self) -> None:
        try:
            if int(self._src.axis_index(self._axis_run)) != self._origin:
                self._src.goto(self._axis_run, self._origin)
        except Exception:
            pass

    def _step(self) -> None:
        self._after = None
        job = self._job
        if job is None:
            return
        written, state, err = job.poll()
        if state != "running":
            self._ended(state, err)
            return
        if self._pos >= len(self._frames):
            self._after = self.after(TICK_MS * 4, self._wait_end)
            return
        frame = self._frames[self._pos]
        try:
            if not self._stepping:
                self._src.goto(self._axis_run, frame)
                self._stepping = True
                self._waited = 0.0
            if not self._src.ready():
                self._waited += TICK_MS / 1000.0
                if self._waited > READY_TIMEOUT_S:
                    raise TimeoutError(f"{mv.AXIS_LABELS[self._axis_run].lower()} {frame + 1} did not load")
                self._after = self.after(TICK_MS * 2, self._step)
                return
            item = self._src.grab(self._settings["view"])
            if item is None:
                raise ValueError(f"{mv.AXIS_LABELS[self._axis_run].lower()} {frame + 1} has no image")
            if not job.feed(item):
                self._after = self.after(TICK_MS * 4, self._step)  # the encoder is behind: grab again later
                return
        except Exception as exc:
            job.cancel()
            self._error_line(exc)
            return
        self._stepping = False
        self._pos += 1
        self.progress.configure(value=self._pos)
        self._after = self.after(0, self._step)

    def _wait_end(self) -> None:
        self._after = None
        job = self._job
        if job is None:
            return
        if self._pos >= len(self._frames) and not getattr(self, "_finishing", False):
            self._finishing = True
            self._finish_viewer()
            job.finish()
            self._msg.configure(text="Writing file...")
        _w, state, err = job.poll()
        if state == "running":
            self._after = self.after(TICK_MS * 4, self._wait_end)
        else:
            self._ended(state, err)

    def _error_line(self, exc: BaseException) -> None:
        line = (str(exc).splitlines() or [type(exc).__name__])[0]
        self._ended("error", line or type(exc).__name__)

    def _ended(self, state: str, err: Optional[str]) -> None:
        job, self._job = self._job, None
        self._finishing = False
        self._finish_viewer()
        if job is not None:
            if state != "done":
                job.cancel()
            job.join(5.0)
        if state == "done":
            self.result = self._target
            self._msg.configure(text=f"Saved {os.path.basename(self._target)}")
            if self._settings["format"] == "gif" and job is not None and not job.info.get("lossless", True):
                self._gif_note.configure(text=mv.GIF_WARNING)
        elif state == "cancelled":
            self._msg.configure(text="Cancelled")
        else:
            self._msg.configure(text=f"Error: {err}")
        self.save_button.state(["!disabled"])

    def _stop_ready_poll(self) -> None:
        after, self._ready_after = getattr(self, "_ready_after", None), None
        if after is not None:
            try:
                self.after_cancel(after)
            except Exception:
                pass

    def destroy(self) -> None:
        self._stop_ready_poll()
        super().destroy()

    def cancel(self) -> None:
        """Cancel a running export (the partial file is removed), else close the popup."""
        if self._job is not None:
            self._job.cancel()
            if self._after is not None:
                try:
                    self.after_cancel(self._after)
                except Exception:
                    pass
                self._after = None
            for _ in range(200):
                _w, state, err = self._job.poll()
                if state != "running":
                    break
                self._job.join(0.05)
            _w, state, err = self._job.poll()
            self._ended("cancelled" if state == "running" else state, err)
            return
        self.destroy()
