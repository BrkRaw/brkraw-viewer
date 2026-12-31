"""The "Save color bar" window: size, numbers and background of the PNG file (core.colorbar_png)."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from PIL import ImageTk

from brkraw_viewer.core import background as bg
from brkraw_viewer.core import colorbar_png as png
from brkraw_viewer.ui.assets import apply_window_icon
from brkraw_viewer.ui.components.color_bar import window_colors

WINDOW_COLOR, WHITE, BLACK, TRANSPARENT = "Window color", "White", "Black", "Transparent"
BACKGROUNDS = (WINDOW_COLOR, WHITE, BLACK, TRANSPARENT)
PREVIEW_BOX = (240, 240)
PREVIEW_PIXELS = 2_000_000  # a larger picture is previewed from a smaller drawing of the same shape
_STATE = "_brkraw_color_bar_save"  # on the Tk root: the open window and the choices, while the program runs


def open_save_window(parent: tk.Misc, *, spec_source: Callable[[], Optional[dict]], layer: str,
                     screen_size: Optional[tuple]) -> "ColorBarSave":
    """Open the window (one per program), or show it again for another layer."""
    root = parent.nametowidget(".")
    state = root.__dict__.setdefault(_STATE, {"window": None, "choices": {}})
    window = state["window"]
    if window is not None and window.winfo_exists():
        window.retarget(spec_source, layer)
        window.deiconify()
        window.lift()
    else:
        window = ColorBarSave(parent.winfo_toplevel(), spec_source=spec_source, layer=layer,
                               screen_size=screen_size, choices=state["choices"])
        state["window"] = window
    return window


class ColorBarSave(tk.Toplevel):
    def __init__(self, parent: tk.Misc, *, spec_source: Callable[[], Optional[dict]], layer: str,
                 screen_size: Optional[tuple], choices: dict) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.title("Save color bar")
        self.resizable(False, False)
        try:
            self.transient(parent)
        except tk.TclError:
            pass
        self._spec_source = spec_source
        self._layer = layer
        self._choices = choices
        self._job: Optional[str] = None
        self._img: Optional[ImageTk.PhotoImage] = None
        width, height = screen_size or png.OFFERED_SIZE
        self.width_var = tk.StringVar(master=self, value=choices.get("width", str(width)))
        self.height_var = tk.StringVar(master=self, value=choices.get("height", str(height)))
        self.numbers_var = tk.BooleanVar(master=self, value=choices.get("numbers", True))
        self.background_var = tk.StringVar(master=self, value=choices.get("background", WINDOW_COLOR))
        self.error_var = tk.StringVar(master=self, value="")
        self._build()
        for key, var in self._vars():
            var.trace_add("write", lambda *_a, k=key, v=var: self._changed(k, v))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._update_preview()

    def _vars(self) -> tuple:
        return (("width", self.width_var), ("height", self.height_var), ("numbers", self.numbers_var),
                ("background", self.background_var))

    def _build(self) -> None:
        body = ttk.Frame(self, padding=12)
        body.grid(row=0, column=0, sticky="nsew")
        fields = ttk.Frame(body)
        fields.grid(row=0, column=0, sticky="nw")
        entries = []
        for row, (text, var) in enumerate((("Width", self.width_var), ("Height", self.height_var))):
            ttk.Label(fields, text=text).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)
            entry = ttk.Entry(fields, textvariable=var, width=7)
            entry.grid(row=row, column=1, sticky="w", pady=2)
            entry.bind("<Return>", lambda _e: self.save())
            ttk.Label(fields, text="pixels").grid(row=row, column=2, sticky="w", padx=(4, 0))
            entries.append(entry)
        self.width_entry, self.height_entry = entries
        self.numbers_check = ttk.Checkbutton(fields, text="Numbers", variable=self.numbers_var)
        self.numbers_check.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 2))
        ttk.Label(fields, text="Background").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=2)
        self.background_combo = ttk.Combobox(fields, textvariable=self.background_var, values=BACKGROUNDS,
                                             state="readonly", width=max(map(len, BACKGROUNDS)) + 1)
        self.background_combo.grid(row=3, column=1, columnspan=2, sticky="w", pady=2)
        self.preview_canvas = tk.Canvas(body, width=PREVIEW_BOX[0], height=PREVIEW_BOX[1], highlightthickness=0,
                                        background=window_colors(self)[0])
        self.preview_canvas.grid(row=0, column=1, sticky="n", padx=(12, 0))
        error = ttk.Label(body, textvariable=self.error_var, foreground="#b00020", width=1, justify=tk.LEFT)
        error.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        error.bind("<Configure>", lambda e: error.configure(wraplength=max(int(e.width), 1)))
        buttons = ttk.Frame(body)
        buttons.grid(row=2, column=0, columnspan=2, sticky="e", pady=(6, 0))
        self.save_button = ttk.Button(buttons, text="Save", command=self.save)
        self.save_button.pack(side=tk.RIGHT)
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.destroy)
        self.cancel_button.pack(side=tk.RIGHT, padx=(0, 8))

    def retarget(self, spec_source: Callable[[], Optional[dict]], layer: str) -> None:
        self._spec_source, self._layer = spec_source, layer
        self._update_preview()

    def _changed(self, key: str, var: tk.Variable) -> None:
        self._choices[key] = var.get()
        if self._job is None:
            self._job = self.after_idle(self._update_preview)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._job is not None:
            self.after_cancel(self._job)
            self._job = None

    def _request(self) -> tuple:
        """(spec, width, height, render keywords) of the fields; ValueError with the message to show."""
        width = png.parse_size(self.width_var.get(), "Width")
        height = png.parse_size(self.height_var.get(), "Height")
        spec = self._spec_source()
        if spec is None:
            raise ValueError("This layer has no colormap any more")
        window_bg, window_ink = window_colors(self)
        background, ink = {
            WHITE: (bg.WHITE_HEX, bg.TEXT_DARK), BLACK: ("#000000", bg.TEXT_LIGHT), TRANSPARENT: (None, window_ink),
        }.get(self.background_var.get(), (window_bg, window_ink))
        numbers = bool(self.numbers_var.get())
        if numbers:
            png.layout(spec, width, height)  # raises when the numbers do not fit
        return spec, width, height, {"numbers": numbers, "background": background, "ink": ink}

    def _update_preview(self) -> None:
        self._job = None
        self.preview_canvas.delete("all")
        self._img = None
        try:
            spec, width, height, options = self._request()
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self.error_var.set("")
        scale = min(1.0, (PREVIEW_PIXELS / (width * height)) ** 0.5)
        size = (max(png.SIZE_MIN, int(width * scale)), max(png.SIZE_MIN, int(height * scale)))
        try:
            picture = png.render(spec, *size, **options)
        except png.NumbersNeedRoom:  # only the smaller drawing is too small
            picture = png.render(spec, *size, **dict(options, numbers=False))
        self._img = ImageTk.PhotoImage(png.preview(picture, PREVIEW_BOX), master=self)
        self.preview_canvas.create_image(PREVIEW_BOX[0] // 2, PREVIEW_BOX[1] // 2, anchor="center", image=self._img)

    def save(self) -> None:
        try:
            spec, width, height, options = self._request()
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".png", filetypes=[("PNG", "*.png")],
                                            initialfile=png.file_name(self._layer))
        if not path:
            return
        path = str(path)
        if not path.lower().endswith(".png"):
            path += ".png"  # the dialog asked about the name without it
            if os.path.exists(path) and not messagebox.askyesno(
                    "Save color bar", f"{os.path.basename(path)} exists. Replace it?", parent=self):
                return
        try:
            png.render(spec, width, height, **options).save(path, format="PNG")
        except (OSError, ValueError, MemoryError) as exc:
            self.error_var.set(f"The file was not written: {exc}")
            return
        self._choices.update({key: var.get() for key, var in self._vars()})
        self.destroy()
