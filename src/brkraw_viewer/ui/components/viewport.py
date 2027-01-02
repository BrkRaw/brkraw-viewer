from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from dataclasses import dataclass
from typing import Callable, Optional, Tuple, Dict, List

import numpy as np
from PIL import Image, ImageTk, ImageDraw

from ...core.background import WHITE_HEX, text_color
from ...core.composite import (
    composite_over,
    draw_borders,
    has_borders,
    label_borders,
    screen_borders,
    window_to_index,
)
from ...core.window import default_window, normalize_window
from ...utils import debug_log
from ..assets import load_icon
from .icon_button import IconButton
from .refit import Refit


ClickCallback = Callable[[int, int], None]
ZoomCallback = Callable[[float, Optional[Tuple[int, int]]], None]
ScrollCallback = Callable[[int], None]

from brkraw_viewer.core.movie import draw_title  # noqa: E402
from brkraw_viewer.core.crosshair import (  # noqa: E402
    CROSSHAIR_DASH,
    CROSSHAIR_GAP_PX,
    DEFAULT_CROSSHAIR_STYLE,
    _hex,
    normalize_crosshair_style,
)


@dataclass(frozen=True)
class OverlaySpec:
    data: np.ndarray                 # (H, W) float or uint
    lut: np.ndarray                  # (256, 3) uint8
    alpha: float = 0.6               # constant alpha
    alpha_map: Optional[np.ndarray] = None  # (H, W) float in [0,1]
    vmin: Optional[float] = None
    vmax: Optional[float] = None
    mask: Optional[np.ndarray] = None       # (H, W) bool, True means draw
    # If you already normalized in controller, set vmin/vmax=None and provide data in [0,1].


class ColorbarWidget(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, width: int = 14, height: int = 160) -> None:
        super().__init__(parent)
        self._bar_w = int(width)
        self._bar_h = int(height)

        self._background = "#111111"
        self._canvas = tk.Canvas(self, highlightthickness=0, background=self._background)
        self._canvas.pack(fill="both", expand=True)

        self._tk_img: Optional[ImageTk.PhotoImage] = None
        self._img_id: Optional[int] = None
        self._text_ids: List[int] = []

        self._lut: Optional[np.ndarray] = None
        self._ticks: List[Tuple[float, str]] = []
        self._label: str = ""

        self._canvas.bind("<Configure>", self._on_resize)

    def set_background(self, color: str) -> None:
        """The next draw of the bar uses this background and a text color that reads on it."""
        self._background = color
        self._canvas.configure(background=color)

    def set_colorbar(
        self,
        *,
        lut: np.ndarray,
        ticks: List[Tuple[float, str]],
        label: str = "",
    ) -> None:
        self._lut = np.asarray(lut, dtype=np.uint8)
        self._ticks = list(ticks)
        self._label = str(label)
        self._render()

    def clear(self) -> None:
        self._lut = None
        self._ticks = []
        self._label = ""
        self._canvas.delete("all")
        self._tk_img = None
        self._img_id = None
        self._text_ids = []

    def _on_resize(self, *_: object) -> None:
        self._render()

    def _render(self) -> None:
        self._canvas.delete("all")
        self._text_ids = []
        w = max(self._canvas.winfo_width(), 1)
        h = max(self._canvas.winfo_height(), 1)

        if self._lut is None:
            return

        bar_w = min(self._bar_w, w)
        bar_h = min(self._bar_h, h)
        x0 = 6
        y0 = 10
        x1 = x0 + bar_w
        y1 = y0 + bar_h

        # gradient image (top=max, bottom=min)
        grad = np.zeros((bar_h, bar_w, 3), dtype=np.uint8)
        ramp = np.linspace(255, 0, bar_h, dtype=np.int32)
        grad[:, :, :] = self._lut[ramp][:, None, :]

        pil = Image.fromarray(grad, mode="RGB")
        self._tk_img = ImageTk.PhotoImage(pil, master=self._canvas)
        self._img_id = self._canvas.create_image(x0, y0, anchor="nw", image=self._tk_img)

        # border
        self._canvas.create_rectangle(x0, y0, x1, y1, outline="#444444", width=1)

        # ticks: tick position expects 0..1 (normalized). controller can map values to 0..1.
        for t, txt in self._ticks:
            tt = float(t)
            tt = 0.0 if tt < 0.0 else 1.0 if tt > 1.0 else tt
            yy = y0 + int(round((1.0 - tt) * (bar_h - 1)))
            self._canvas.create_line(x1 + 2, yy, x1 + 8, yy, fill=text_color(self._background), width=1)
            tid = self._canvas.create_text(
                x1 + 10,
                yy,
                anchor="w",
                fill=text_color(self._background),
                text=str(txt),
                font=("TkDefaultFont", 9),
            )
            self._text_ids.append(tid)

        if self._label:
            self._canvas.create_text(
                x0,
                y1 + 8,
                anchor="nw",
                fill=text_color(self._background),
                text=self._label,
                font=("TkDefaultFont", 9, "bold"),
            )


TITLE_XY = (10, 10)  # the view title's usual place (top left)


class ViewportCanvas(ttk.Frame):
    """
    Fast viewport:
      - base: grayscale or RGB
      - overlay: optional parametric map with LUT + alpha
      - no matplotlib, uses numpy + PIL + ImageTk
    """

    debug_name = "tile"  # the plane in debug lines; the panel names its three views

    def __init__(self, parent: tk.Misc, *, background: str = "#111111") -> None:
        super().__init__(parent)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self._dark_background = background
        self._background = background
        self._canvas = tk.Canvas(self, background=background, highlightthickness=0)
        self._canvas.grid(row=0, column=0, sticky="nsew")

        # Optional colorbar on the right
        self._right = ttk.Frame(self)
        self._right.grid(row=0, column=1, sticky="ns")
        self._right.grid_remove()

        self._colorbar = ColorbarWidget(self._right)
        self._colorbar.pack(side="top", fill="y", expand=True, padx=(6, 6), pady=(6, 6))

        self._tk_img: Optional[ImageTk.PhotoImage] = None
        self._img_id: Optional[int] = None
        self._title_id: Optional[int] = None
        self._title_xy: Tuple[int, int] = TITLE_XY
        self._dir_labels: Optional[dict] = None  # left/right/top/bottom texts of the direction labels
        self._dir_label_ids: dict = {}
        self._capture_icon: Optional[tk.PhotoImage] = None

        # Independent RGBA overlay layer (e.g., label painting)
        self._overlay_rgba: Optional[np.ndarray] = None  # (H, W, 4) uint8
        self._overlay_tk_img: Optional[ImageTk.PhotoImage] = None
        self._overlay_img_id: Optional[int] = None

        # Brush preview (shadow) drawn as a small RGBA image patch (pixel-accurate, NEAREST).
        self._brush_preview_tk_img: Optional[ImageTk.PhotoImage] = None
        self._brush_preview_img_id: Optional[int] = None

        self._click_cb: Optional[ClickCallback] = None
        self._zoom_cb: Optional[ZoomCallback] = None
        self._scroll_cb: Optional[ScrollCallback] = None
        self._capture_cb: Optional[Callable[[], None]] = None

        self._markers: List[int] = []
        self._boxes: List[int] = []
        self._marker_data: List[Tuple[int, int, str]] = []
        self._box_data: List[Tuple[int, int, int, int, str, int]] = []
        # One temporary shape (ROI): (shape, row0, row1, col0, col1, color) in pixel-edge image space.
        self._preview_shape: Optional[Tuple[str, float, float, float, float, str]] = None
        self._shape_id: Optional[int] = None
        # Persistent ROI outlines: (shape, row0, row1, col0, col1, color, label); drawn with their id.
        self._roi_shapes: List[Tuple[str, float, float, float, float, str, str]] = []
        self._roi_shape_ids: List[int] = []
        self._click_enabled = True
        self._lasso_outline: Optional[tuple] = None  # (points, closed, color) of the lasso / polygon drawn
        self.handle_painter: Optional[Callable[[], None]] = None  # draws the registration frame after the image
        self._draft: Optional[dict] = None  # what a drag keeps (draft_draw)
        # colors a part of the screen picture before Tk gets it; set only during a turn drag
        self.picture_tint: Optional[Callable[[Image.Image], Image.Image]] = None
        self._picture: Optional[Image.Image] = None  # the screen picture, without the tint
        self._tk_of: Optional[Image.Image] = None  # the picture ``_tk_img`` holds unchanged
        self.resting = False  # True while the mosaic takes the place of the slice views: they do not draw
        self._blind = False  # not seen (set_view picture=False): laid out, no picture
        self._pan_offset = (0.0, 0.0)
        self._last_cursor: Optional[Tuple[int, int]] = None
        self._focus_rc: Optional[Tuple[int, int]] = None
        self._use_cursor_focus = False
        self._zoom_scale = 1.0
        self._zoom_fit = False
        self._zoom_changed = False

        # last render state: (img_h, img_w, offset_x, offset_y, target_w, target_h)
        self._render_state: Optional[Tuple[int, int, int, int, int, int]] = None
        self._rendered_size: Optional[Tuple[int, ...]] = None
        self._fit_size_fn: Optional[Callable[[], Optional[Tuple[int, int]]]] = None
        self.refit = Refit(self, self.draw_if_stale)  # the owner of several views puts its own here

        # cache
        self._last_base: Optional[np.ndarray] = None
        self._last_title: str = ""
        self.capture_title: str = ""  # written on the saved picture of this view (a position in mm)
        self._last_res: Tuple[float, float] = (1.0, 1.0)
        self._last_overlay: Optional[OverlaySpec] = None
        # Display window (vmin, vmax) of the base, computed by the caller once per frame
        # None falls back to the slice's own 1-99 percentiles.
        self._last_window: Optional[Tuple[float, float]] = None
        # Layers drawn over the base, bottom to top: (rgb float (H, W, 3), alpha (H, W)) from
        # the layer core, already sampled on this slice by the controller.
        self._last_layers: List[Tuple[np.ndarray, np.ndarray]] = []
        self._show_crosshair: bool = False
        self._crosshair_style: dict = dict(DEFAULT_CROSSHAIR_STYLE)
        self._smooth = False
        self._crosshair_rc: Optional[Tuple[int, int]] = None
        self._show_colorbar: bool = False
        self._allow_upsample: bool = True
        self._lock_mm_per_px: Optional[float] = None
        self._allow_overflow: bool = False

        self._canvas.bind("<Configure>", self._on_resize)
        self._canvas.bind("<Map>", lambda _e: self._on_resize())
        self._canvas.bind("<Button-1>", self._on_click)
        self._canvas.bind("<MouseWheel>", self._on_mousewheel)
        self._canvas.bind("<Button-4>", self._on_mousewheel)
        self._canvas.bind("<Button-5>", self._on_mousewheel)
        self._canvas.bind("<Shift-MouseWheel>", self._on_zoom_wheel)
        self._canvas.bind("<Shift-Button-4>", self._on_zoom_wheel)
        self._canvas.bind("<Shift-Button-5>", self._on_zoom_wheel)
        self._canvas.bind("<Motion>", self._on_motion)

        # capture button (bottom-right)
        self._capture_icon = load_icon("viewport-capture.png", size=(12, 12), invert=True, master=self)
        if self._capture_icon is not None:
            self._capture_btn = IconButton(
                self._canvas,
                image=self._capture_icon,
                command=self._on_capture,
                bg=background,
            )
        else:
            self._capture_btn = tk.Button(
                self._canvas,
                text="◉",
                width=1,
                height=1,
                font=("TkDefaultFont", 10),
                bg=background,
                fg="#f6f6f6",
                activebackground="#3a3a3a",
                activeforeground="#ffff00",
                highlightthickness=0,
                borderwidth=0,
                command=self._on_capture,
            )
        self._capture_btn.place(relx=1.0, rely=1.0, x=-3, y=-3, anchor="se")

    # -------- public API --------

    def set_white_background(self, white: bool, *, draw: bool = True) -> None:
        """White or the widget's own dark background; texts drawn on it follow. ``draw`` False: the next
        render shows them."""
        color = WHITE_HEX if white else self._dark_background
        if color == self._background:
            return
        self._background = color
        self._canvas.configure(background=color)
        self._colorbar.set_background(color)
        if draw and self._last_base is not None:
            self._render()

    def set_click_callback(self, cb: Optional[ClickCallback]) -> None:
        self._click_cb = cb

    def set_zoom_callback(self, cb: Optional[ZoomCallback]) -> None:
        self._zoom_cb = cb

    def set_scroll_callback(self, cb: Optional[ScrollCallback]) -> None:
        self._scroll_cb = cb

    def set_capture_callback(self, cb: Optional[Callable[[], None]]) -> None:
        self._capture_cb = cb

    def set_capture_button_visible(self, visible: bool) -> None:
        """Show or hide the camera button (shown by default; the mosaic tiles hide it)."""
        if visible:
            self._capture_btn.place(relx=1.0, rely=1.0, x=-3, y=-3, anchor="se")
        else:
            self._capture_btn.place_forget()

    def has_capture_button(self) -> bool:
        return bool(self._capture_btn.winfo_manager())

    def snapshot_image(self, *, crosshair: bool = True, title: bool = True) -> Optional[Image.Image]:
        """RGB picture of the canvas as shown (image at its shown size and place, ROI outlines, title, crosshair)."""
        state = self._render_state
        if self._last_base is None or state is None:
            return None
        cw = max(int(self._canvas.winfo_width()), 1)
        ch = max(int(self._canvas.winfo_height()), 1)
        img_h, img_w, ox, oy, tw, th = state
        pic = self._screen_picture(tw, th, int(ox), int(oy))
        ground = (255, 255, 255) if self._background == WHITE_HEX else (0, 0, 0)
        out = Image.new("RGB", (cw, ch), ground)
        out.paste(pic, (int(ox), int(oy)))
        draw = ImageDraw.Draw(out)
        if title and self._last_title:  # the backing of the title: under the ROI outlines
            mask = Image.new("L", out.size)
            ImageDraw.Draw(mask).text(self._title_xy, self._last_title, fill=255)
            box = mask.getbbox()
            if box:
                draw.rectangle((box[0] - 2, box[1] - 2, box[2] + 1, box[3] + 1), fill=ground)
        for shape, r0, r1, c0, c1, color, label in self._roi_shapes:  # the persistent ROI outlines, not a preview
            x0, x1 = ox + c0 * tw / img_w, ox + c1 * tw / img_w
            y0, y1 = oy + (img_h - r1) * th / img_h, oy + (img_h - r0) * th / img_h
            (draw.ellipse if shape == "ellipse" else draw.rectangle)((x0, y0, x1, y1), outline=color, width=2)
            if label:
                draw.text((x0 + 3, y0 - 13), label, fill=color)
        if title and self._last_title:
            draw.text(self._title_xy, self._last_title, fill=text_color(self._background))
        rc = self._crosshair_rc
        if crosshair and self._show_crosshair and rc is not None and 0 <= rc[0] < img_h and 0 <= rc[1] < img_w:
            x = ox + (int(rc[1]) + 0.5) * tw / img_w
            y = oy + (img_h - 1 - int(rc[0]) + 0.5) * th / img_h
            st = self._crosshair_style
            color = _hex(st["color"])
            width = int(st["width"])
            gap = float(CROSSHAIR_GAP_PX) if st["gap"] else 0.0
            for seg in ((ox, y, max(ox, x - gap), y), (min(ox + tw, x + gap), y, ox + tw, y),
                        (x, oy, x, max(oy, y - gap)), (x, min(oy + th, y + gap), x, oy + th)):
                draw.line(seg, fill=color, width=width)
        return out

    def capture_to_file(self, path: str | Path) -> bool:
        if self._last_base is None:
            return False
        base = np.asarray(self._last_base)
        if np.iscomplexobj(base):
            base = np.abs(base)

        base_rgb = self._base_to_rgb(base, self._last_window)
        base_rgb = self._composite_layers(base_rgb, self._last_layers)
        if self._last_overlay is not None:
            base_rgb = self._apply_overlay(base_rgb, self._last_overlay)

        # Border lines are about one screen pixel wide: with them the picture is saved enlarged by the whole
        # factor nearest to the size on the screen, so the saved lines are as thin as the shown ones.
        factor = 1
        state = self._render_state
        if has_borders(self._last_layers) and state is not None:
            img_h, img_w, _ox, _oy, tw, th = state
            factor = max(1, min(8, int(round(max(tw / img_w, th / img_h)))))
        shape = base_rgb.shape[:2]
        if has_borders(self._last_layers):
            large = np.repeat(np.repeat(base_rgb, factor, axis=0), factor, axis=1)
            base_rgb = np.flipud(draw_borders(np.flipud(large).copy(), self._last_layers, shape))

        rgba = self._overlay_rgba
        if rgba is not None:
            arr = np.asarray(rgba)
            if factor > 1 and arr.ndim == 3 and arr.shape[:2] == shape:
                arr = np.repeat(np.repeat(arr, factor, axis=0), factor, axis=1)
            if arr.shape[:2] == base_rgb.shape[:2] and arr.shape[2] == 4:
                alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
                over = arr[:, :, :3].astype(np.float32)
                base_rgb = (base_rgb.astype(np.float32) * (1.0 - alpha) + over * alpha).astype(np.uint8)

        picture = np.flipud(base_rgb)
        if self.capture_title:
            picture = draw_title(np.array(picture), self.capture_title, text_color(self._background),
                                 backing=self._background)
        pil_img = Image.fromarray(picture, mode="RGB")
        out_path = Path(path)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            pil_img.save(out_path)
        except Exception:
            return False
        return True

    def bind_canvas(self, sequence: str, func: Callable, add: bool = True) -> str:
        # Helper for external components (eg painter) to bind to the drawing surface.
        return str(self._canvas.bind(sequence, func, add=add))

    def get_image_shape(self) -> Optional[Tuple[int, int]]:
        if self._last_base is None:
            return None
        b = np.asarray(self._last_base)
        if b.ndim < 2:
            return None
        return int(b.shape[0]), int(b.shape[1])

    def canvas_to_image(self, x: int, y: int) -> Optional[Tuple[int, int]]:
        # Map canvas pixel coords to image (row, col) in image index space.
        state = self._render_state
        if state is None:
            return None
        img_h, img_w, ox, oy, tw, th = state
        if img_h <= 0 or img_w <= 0:
            return None

        tw_f = float(max(int(tw), 1))
        th_f = float(max(int(th), 1))

        xx = float(int(x) - int(ox))
        yy = float(int(y) - int(oy))
        if xx < 0.0 or yy < 0.0 or xx >= tw_f or yy >= th_f:
            return None

        # Sample the screen pixel center, as in _screen_picture's NEAREST resize.
        col = int(np.floor((xx + 0.5) * img_w / tw_f))
        disp_row = int(np.floor((yy + 0.5) * img_h / th_f))
        row = int(img_h - 1 - disp_row)

        # Clamp for safety at boundaries.
        if col < 0:
            col = 0
        elif col >= img_w:
            col = img_w - 1
        if row < 0:
            row = 0
        elif row >= img_h:
            row = img_h - 1

        return row, col

    def set_overlay_rgba(self, rgba: Optional[np.ndarray]) -> None:
        # Set an independent overlay in image space (H,W,4 uint8).
        if rgba is None:
            self._overlay_rgba = None
            self._overlay_tk_img = None
            if self._overlay_img_id is not None:
                try:
                    self._canvas.delete(self._overlay_img_id)
                except Exception:
                    pass
            self._overlay_img_id = None
            return

        arr = np.asarray(rgba)
        if arr.ndim != 3 or arr.shape[2] != 4:
            raise ValueError("overlay RGBA must be (H,W,4)")
        self._overlay_rgba = arr.astype(np.uint8, copy=False)
        # Only redraw overlay layer if we already rendered base once.
        if self._render_state is not None:
            self._render_overlay_layer()

    def clear_brush_preview(self) -> None:
        if self._brush_preview_img_id is not None:
            try:
                self._canvas.delete(self._brush_preview_img_id)
            except Exception:
                pass
        self._brush_preview_img_id = None
        self._brush_preview_tk_img = None

    def set_brush_preview(
        self,
        row: int,
        col: int,
        *,
        size: int = 1,
        shape: str = "square",
        color: str = "#ffcc00",
        show: bool = True,
    ) -> None:
        """Show a pixel-accurate brush preview aligned to the image voxel grid.

        The preview is rendered as a small RGBA image patch (NEAREST) so it matches
        the exact voxel mask footprint that would be painted.
        """
        if not show:
            self.clear_brush_preview()
            return

        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state
        if img_h <= 0 or img_w <= 0:
            return

        r = int(row)
        c = int(col)
        if r < 0 or c < 0 or r >= img_h or c >= img_w:
            self.clear_brush_preview()
            return

        s = int(size)
        if s < 1:
            s = 1

        # Size semantics: size=N means NxN footprint centered at (r,c)
        half_lo = (s - 1) // 2
        half_hi = s // 2

        r0 = max(0, r - half_lo)
        r1 = min(img_h - 1, r + half_hi)
        c0 = max(0, c - half_lo)
        c1 = min(img_w - 1, c + half_hi)

        ph = int(r1 - r0 + 1)
        pw = int(c1 - c0 + 1)
        if ph <= 0 or pw <= 0:
            self.clear_brush_preview()
            return

        # Parse #RRGGBB
        col_str = str(color).strip()
        rr, gg, bb = 255, 204, 0
        if col_str.startswith("#") and len(col_str) == 7:
            try:
                rr = int(col_str[1:3], 16)
                gg = int(col_str[3:5], 16)
                bb = int(col_str[5:7], 16)
            except Exception:
                rr, gg, bb = 255, 204, 0

        shp = str(shape or "square").lower().strip()
        if shp not in ("square", "circle"):
            shp = "square"

        # Build voxelized mask in patch coords
        mask = np.ones((ph, pw), dtype=bool)
        if shp == "circle" and s > 1:
            eff_r = min(half_lo, half_hi)
            yy, xx = np.ogrid[0:ph, 0:pw]
            cy = int(r - r0)
            cx = int(c - c0)
            mask = (yy - cy) ** 2 + (xx - cx) ** 2 <= int(eff_r) * int(eff_r)

        # RGBA patch (shadow)
        alpha = 96
        patch = np.zeros((ph, pw, 4), dtype=np.uint8)
        patch[mask, 0] = np.uint8(rr)
        patch[mask, 1] = np.uint8(gg)
        patch[mask, 2] = np.uint8(bb)
        patch[mask, 3] = np.uint8(alpha)

        # Convert patch bounds to display space (y flipped vs image row)
        disp_r0 = img_h - 1 - r1
        disp_r1 = img_h - 1 - r0

        x0 = float(ox) + float(c0) * float(tw) / float(img_w)
        x1 = float(ox) + float(c1 + 1) * float(tw) / float(img_w)
        y0 = float(oy) + float(disp_r0) * float(th) / float(img_h)
        y1 = float(oy) + float(disp_r1 + 1) * float(th) / float(img_h)

        dw = max(int(round(x1 - x0)), 1)
        dh = max(int(round(y1 - y0)), 1)

        pil = Image.fromarray(np.flipud(patch), mode="RGBA")
        resampling = getattr(Image, "Resampling", Image)
        resample = getattr(resampling, "NEAREST")
        pil = pil.resize((int(dw), int(dh)), resample)

        self._brush_preview_tk_img = ImageTk.PhotoImage(pil, master=self._canvas)

        # id might be stale if canvas was cleared
        if self._brush_preview_img_id is not None:
            try:
                if not self._canvas.type(self._brush_preview_img_id):
                    self._brush_preview_img_id = None
            except Exception:
                self._brush_preview_img_id = None

        if self._brush_preview_img_id is None:
            self._brush_preview_img_id = self._canvas.create_image(
                int(round(x0)), int(round(y0)),
                anchor="nw",
                image=self._brush_preview_tk_img,
            )
        else:
            try:
                self._canvas.itemconfigure(self._brush_preview_img_id, image=self._brush_preview_tk_img)
                self._canvas.coords(self._brush_preview_img_id, int(round(x0)), int(round(y0)))
            except Exception:
                try:
                    self._canvas.delete(self._brush_preview_img_id)
                except Exception:
                    pass
                self._brush_preview_img_id = self._canvas.create_image(
                    int(round(x0)), int(round(y0)),
                    anchor="nw",
                    image=self._brush_preview_tk_img,
                )

        try:
            self._canvas.tag_raise(self._brush_preview_img_id)
        except Exception:
            pass

    def set_smooth(self, smooth: bool) -> None:
        """Draw the image with linear (True) or nearest (False) interpolation when it is scaled."""
        smooth = bool(smooth)
        if smooth == self._smooth:
            return
        self._smooth = smooth
        if self._last_base is not None:
            try:
                self._render()
            except Exception:
                pass

    def clear_lasso_outline(self) -> None:
        self._lasso_outline = None
        try:
            self._canvas.delete("lasso")
        except Exception:
            pass

    def set_lasso_outline(self, points, *, closed: bool = False, color: str = "#ffcc00") -> None:
        """Draw the lasso / polygon outline; ``points`` are image (row, col) pixel centers."""
        self.clear_lasso_outline()
        if points:
            self._lasso_outline = (list(points), closed, color)  # a redraw draws it again
            self._draw_lasso_outline()

    def _draw_lasso_outline(self) -> None:
        if self._lasso_outline is None:
            return
        points, closed, color = self._lasso_outline
        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state
        if img_h <= 0 or img_w <= 0:
            return
        xy: list = []
        for r, c in points:
            xy.append(float(ox) + (float(c) + 0.5) * float(tw) / float(img_w))
            xy.append(float(oy) + (float(img_h - 1) - float(r) + 0.5) * float(th) / float(img_h))
        if len(xy) < 4:  # one point: a small dot
            x, y = xy
            self._canvas.create_oval(x - 2, y - 2, x + 2, y + 2, outline=color, tags=("lasso",))
            return
        if closed:
            xy += xy[:2]
        self._canvas.create_line(*xy, fill=color, width=1, tags=("lasso",))

    def set_crosshair_style(self, style: Optional[dict]) -> None:
        """Set the crosshair look (``color`` rgb, ``width`` px, ``style`` solid|dashed|dotted, ``gap``)."""
        new = normalize_crosshair_style(style)
        if new == self._crosshair_style:
            return
        self._crosshair_style = new
        if self._show_crosshair and self._last_base is not None:
            try:
                self._render()
            except Exception:
                pass

    def set_view(
        self,
        *,
        base: np.ndarray,
        title: str = "",
        res: Tuple[float, float] = (1.0, 1.0),
        overlay: Optional[OverlaySpec] = None,
        crosshair: Optional[Tuple[int, int]] = None,
        focus_rc: Optional[Tuple[int, int]] = None,
        use_cursor_focus: bool = False,
        show_crosshair: bool = False,
        show_colorbar: bool = False,
        colorbar_ticks: Optional[List[Tuple[float, str]]] = None,  # normalized 0..1 ticks
        colorbar_label: str = "",
        allow_upsample: bool = True,
        mm_per_px: Optional[float] = None,
        allow_overflow: bool = False,
        zoom_scale: Optional[float] = None,
        zoom_fit: bool = False,
        window: Optional[Tuple[float, float]] = None,
        layers: Optional[List[Tuple[np.ndarray, np.ndarray]]] = None,
        picture: bool = True,
    ) -> None:
        """Show ``base``. ``picture`` False (a view that is not seen): what the next drawing builds on, the
        place of the image and the pan, is kept up to date, but no picture is made and an old one is removed."""
        self._blind = not picture
        self._zoom_fit = bool(zoom_fit)  # no shared scale: enlarge the fitted image by the zoom (mosaic tiles)
        self._last_base = np.asarray(base)
        self._last_title = str(title)
        self._last_res = (float(res[0]), float(res[1]))
        self._last_overlay = overlay
        self._last_window = normalize_window(window)
        self._last_layers = list(layers or [])
        self._crosshair_rc = crosshair
        self._focus_rc = focus_rc
        self._use_cursor_focus = bool(use_cursor_focus)
        self._show_crosshair = bool(show_crosshair)
        self._show_colorbar = bool(show_colorbar)
        self._allow_upsample = bool(allow_upsample)
        self._lock_mm_per_px = None if mm_per_px is None else float(mm_per_px)
        self._allow_overflow = bool(allow_overflow)
        prev_zoom = self._zoom_scale
        if zoom_scale is None:
            self._zoom_scale = 1.0
        else:
            try:
                self._zoom_scale = max(float(zoom_scale), 0.01)
            except Exception:
                self._zoom_scale = 1.0
        self._zoom_changed = abs(self._zoom_scale - prev_zoom) > 1e-6

        if show_colorbar and overlay is not None:
            self._right.grid()
            ticks = colorbar_ticks or [(0.0, "min"), (0.5, "mid"), (1.0, "max")]
            self._colorbar.set_colorbar(lut=overlay.lut, ticks=ticks, label=colorbar_label)
        else:
            self._right.grid_remove()
            self._colorbar.clear()

        self._render()

    def set_direction_labels(self, labels: Optional[dict]) -> None:
        """Texts for the middle of the left, right, top and bottom edge (None or empty: none); drawn by the next render."""
        clean = {k: str(v) for k, v in dict(labels or {}).items() if k in ("left", "right", "top", "bottom") and v}
        self._dir_labels = clean or None

    def direction_label_texts(self) -> dict:
        """The labels drawn now: side -> text."""
        out = {}
        for side, item in self._dir_label_ids.items():
            try:
                out[side] = str(self._canvas.itemcget(item, "text"))
            except tk.TclError:
                continue
        return out

    def direction_label_items(self) -> dict:
        """The canvas item id of each drawn label: side -> id."""
        return dict(self._dir_label_ids)

    def _draw_direction_labels(self, cw: int, ch: int) -> None:
        self._dir_label_ids = {}
        if not self._dir_labels:
            return
        spots = {
            "left": (6, ch // 2, "w"),
            "right": (cw - 6, ch // 2, "e"),
            "top": (cw // 2, 6, "n"),
            "bottom": (cw // 2, ch - 6, "s"),
        }
        try:
            bg = str(self._canvas.cget("background"))
        except tk.TclError:
            bg = "#000000"
        for side, text in self._dir_labels.items():
            x, y, anchor = spots[side]
            item = self._canvas.create_text(
                x, y, anchor=anchor, fill=text_color(bg), text=text, font=("TkDefaultFont", 10, "bold"), tags=("dirlabel",)
            )
            self._dir_label_ids[side] = item
            box = self._canvas.bbox(item)
            if box:
                rect = self._canvas.create_rectangle(
                    box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2, fill=bg, outline="", tags=("dirlabel",)
                )
                self._canvas.tag_lower(rect, item)
        self._raise_direction_labels()

    def _move_title_off_labels(self) -> None:
        """A title that a direction label would cover (narrow view) goes to a line below that label."""
        if self._title_id is None:
            return
        boxes = [self._canvas.bbox(item) for item in self._dir_label_ids.values()]
        for box in sorted((b for b in boxes if b), key=lambda b: b[1]):
            title = self._canvas.bbox(self._title_id)
            x0, y0, x1, y1 = box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2  # the label's backing rectangle
            if title and title[0] < x1 and x0 < title[2] and title[1] < y1 and y0 < title[3]:
                self._canvas.move(self._title_id, 0, y1 + 1 - title[1])
        x, y = self._canvas.coords(self._title_id)
        self._title_xy = (int(x), int(y))

    def _draw_title_backing(self) -> None:
        """A rectangle in the background color directly under the title, where the title now is: everything
        drawn later (crosshair, ROI outlines, registration marks) lies above both."""
        if self._title_id is None:
            return
        box = self._canvas.bbox(self._title_id)
        if box:
            rect = self._canvas.create_rectangle(box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2,
                                                 fill=str(self._canvas.cget("background")), outline="")
            self._canvas.tag_lower(rect, self._title_id)

    def _raise_direction_labels(self) -> None:
        """Keep the labels (rectangle under text) above the crosshair, ROI outlines and image."""
        if not self._dir_label_ids:
            return
        self._canvas.tag_raise("dirlabel")
        for item in self._dir_label_ids.values():
            self._canvas.tag_raise(item)

    def clear(self) -> None:
        self._last_base = None
        self._last_overlay = None
        self._last_layers = []
        self._canvas.delete("all")
        self._lasso_outline = None
        self._tk_img = None
        self._img_id = None
        self._title_id = None
        self._title_xy = TITLE_XY
        self._dir_label_ids = {}
        self._render_state = None
        self._overlay_rgba = None
        self._overlay_tk_img = None
        self._overlay_img_id = None
        self._brush_preview_img_id = None
        self._brush_preview_tk_img = None

    def set_fit_size_provider(self, fn: Optional[Callable[[], Optional[Tuple[int, int]]]]) -> None:
        """``fn()`` returns the (width, height) the image is fitted to (mosaic: one size for every tile)."""
        self._fit_size_fn = fn

    def _fit_size(self) -> Tuple[int, int]:
        cw, ch = self.get_canvas_size()
        if self._fit_size_fn is not None:
            try:
                size = self._fit_size_fn()
            except Exception:
                size = None
            if size is not None:
                cw, ch = min(cw, int(size[0])), min(ch, int(size[1]))
        return (cw, ch)

    def _render_key(self) -> Tuple[int, int, int, int]:
        cw, ch = self.get_canvas_size()
        fw, fh = self._fit_size()
        return (cw, ch, fw, fh)

    def get_canvas_size(self) -> Tuple[int, int]:
        try:
            return (int(self._canvas.winfo_width()), int(self._canvas.winfo_height()))
        except Exception:
            return (0, 0)

    def add_marker(self, row: int, col: int, color: str) -> None:
        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state
        if img_h <= 0 or img_w <= 0:
            return
        disp_row = img_h - 1 - int(row)
        x = ox + (int(col) + 0.5) * tw / img_w
        y = oy + (disp_row + 0.5) * th / img_h
        r = 4
        mid = self._canvas.create_oval(x - r, y - r, x + r, y + r, outline=color, width=2)
        self._markers.append(mid)
        self._marker_data.append((int(row), int(col), str(color)))

    def add_box(self, row0: int, col0: int, row1: int, col1: int, *, color: str, width: int = 2) -> None:
        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state
        if img_h <= 0 or img_w <= 0:
            return
        r0 = max(0, min(int(row0), img_h - 1))
        r1 = max(0, min(int(row1), img_h - 1))
        c0 = max(0, min(int(col0), img_w - 1))
        c1 = max(0, min(int(col1), img_w - 1))
        row_min, row_max = sorted((r0, r1))
        col_min, col_max = sorted((c0, c1))
        disp_row_min = img_h - 1 - row_max
        disp_row_max = img_h - 1 - row_min
        x0 = ox + col_min * tw / img_w
        x1 = ox + (col_max + 1) * tw / img_w
        y0 = oy + disp_row_min * th / img_h
        y1 = oy + (disp_row_max + 1) * th / img_h
        bid = self._canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=int(width))
        self._boxes.append(bid)
        self._box_data.append((int(row0), int(col0), int(row1), int(col1), str(color), int(width)))

    def set_click_enabled(self, enabled: bool) -> None:
        """Turn the voxel-click callback off while a drawing tool owns the left button."""
        self._click_enabled = bool(enabled)

    @property
    def _shape_data(self) -> Optional[Tuple[str, float, float, float, float, str]]:
        """The drag preview if any, else the last persistent ROI outline (6-tuple), else None."""
        if self._preview_shape is not None:
            return self._preview_shape
        if self._roi_shapes:
            return self._roi_shapes[-1][:6]
        return None

    def set_shape_overlay(
        self, shape: str, row0: float, row1: float, col0: float, col1: float, *, color: str = "#ffcc00"
    ) -> None:
        """Draw the drag preview: one 'rect' or 'ellipse' given by its pixel-edge extent (image space)."""
        if shape not in ("rect", "ellipse"):
            raise ValueError("shape must be 'rect' or 'ellipse'")
        self._preview_shape = (str(shape), float(row0), float(row1), float(col0), float(col1), str(color))
        self._draw_shape()

    def clear_shape_overlay(self) -> None:
        """Remove the drag preview (persistent ROI outlines stay)."""
        self._preview_shape = None
        self._draw_shape()

    def set_roi_outlines(self, outlines) -> None:
        """Replace the persistent ROI outlines: ``(shape, row0, row1, col0, col1, color, label)`` each."""
        out = []
        for shape, r0, r1, c0, c1, color, label in outlines:
            if shape not in ("rect", "ellipse"):
                raise ValueError("shape must be 'rect' or 'ellipse'")
            out.append((str(shape), float(r0), float(r1), float(c0), float(c1), str(color), str(label)))
        self._roi_shapes = out
        self._draw_shape()

    def roi_outlines(self) -> list:
        return list(self._roi_shapes)

    def _draw_shape(self) -> None:
        for item in ([self._shape_id] if self._shape_id is not None else []) + list(self._roi_shape_ids):
            try:
                self._canvas.delete(item)
            except Exception:
                pass
        self._shape_id = None
        self._roi_shape_ids = []
        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state
        if img_h <= 0 or img_w <= 0:
            return

        def _make(shape, r0, r1, c0, c1, color):
            x0 = ox + c0 * tw / img_w
            x1 = ox + c1 * tw / img_w
            y0 = oy + (img_h - r1) * th / img_h
            y1 = oy + (img_h - r0) * th / img_h
            make = self._canvas.create_oval if shape == "ellipse" else self._canvas.create_rectangle
            return make(x0, y0, x1, y1, outline=color, width=2), x0, y0

        for shape, r0, r1, c0, c1, color, label in self._roi_shapes:
            item, x0, y0 = _make(shape, r0, r1, c0, c1, color)
            self._roi_shape_ids.append(item)
            if label:
                self._roi_shape_ids.append(
                    self._canvas.create_text(x0 + 3, y0 - 2, text=label, fill=color, anchor="sw")
                )
        if self._preview_shape is not None:
            shape, r0, r1, c0, c1, color = self._preview_shape
            self._shape_id = _make(shape, r0, r1, c0, c1, color)[0]

    def clear_overlays(self) -> None:
        self._last_overlay = None
        self._render()

    # -------- internal rendering --------

    def _on_resize(self, *events: object) -> None:
        if events:
            debug_log.event(self.debug_name, "configure %sx%s",
                            getattr(events[0], "width", "?"), getattr(events[0], "height", "?"))
        if self._last_base is None:
            return

        # A Configure event for the size already rendered changes nothing: keep the mapping valid.
        try:
            size = self._render_key()
        except tk.TclError:
            return
        if self._render_state is not None and size == getattr(self, "_rendered_size", None):
            return

        # Invalidate mapping while geometry is changing so painters don't stamp with stale state.
        self._render_state = None
        self.refit.mark()

    def stale(self) -> bool:
        """True when the view has an image and a size that it is not drawn at."""
        cw, ch = self.get_canvas_size()
        if self._last_base is None or cw < 8 or ch < 8:
            return False
        return self._render_state is None or self._rendered_size != self._render_key()

    def draw_if_stale(self) -> None:
        if self.stale():
            self._render()

    def _on_click(self, event: tk.Event) -> None:
        if self._click_cb is None or not self._click_enabled:
            return
        rc = self.canvas_to_image(int(event.x), int(event.y))
        if rc is None:
            return
        r, c = rc
        self._click_cb(int(r), int(c))

    def _on_motion(self, event: tk.Event) -> None:
        try:
            self._last_cursor = (int(event.x), int(event.y))
        except Exception:
            pass

    def _on_mousewheel(self, event: tk.Event) -> Optional[str]:
        direction = 0
        delta = getattr(event, "delta", 0)
        if isinstance(delta, (int, float)) and delta != 0:
            direction = 1 if delta > 0 else -1
        else:
            num = getattr(event, "num", None)
            if num == 4:
                direction = 1
            elif num == 5:
                direction = -1
        if direction == 0:
            return None

        state = int(getattr(event, "state", 0))
        shift_down = bool(state & 0x0001)
        if shift_down and self._zoom_cb is not None:
            try:
                if isinstance(delta, (int, float)) and delta != 0:
                    zoom_delta = float(delta)
                    if abs(zoom_delta) < 4.0:
                        zoom_delta *= 120.0
                else:
                    zoom_delta = float(direction) * 120.0
                rc = self.canvas_to_image(int(event.x), int(event.y))
                self._zoom_cb(zoom_delta, rc)
            except Exception:
                pass
            return "break"
        if self._scroll_cb is not None:
            try:
                self._scroll_cb(direction)
            except Exception:
                pass
            return "break"
        return None

    def _on_zoom_wheel(self, event: tk.Event) -> Optional[str]:
        if self._zoom_cb is None:
            return None
        direction = 0
        delta = getattr(event, "delta", 0)
        if isinstance(delta, (int, float)) and delta != 0:
            direction = 1 if delta > 0 else -1
        else:
            num = getattr(event, "num", None)
            if num == 4:
                direction = 1
            elif num == 5:
                direction = -1
        if direction == 0:
            return None
        try:
            if isinstance(delta, (int, float)) and delta != 0:
                zoom_delta = float(delta)
                if abs(zoom_delta) < 4.0:
                    zoom_delta *= 120.0
            else:
                zoom_delta = float(direction) * 120.0
            rc = self.canvas_to_image(int(event.x), int(event.y))
            self._zoom_cb(zoom_delta, rc)
        except Exception:
            pass
        return "break"

    def _on_capture(self) -> None:
        if self._capture_cb is None:
            return
        try:
            self._capture_cb()
        except Exception:
            pass

    def _render(self) -> None:
        if not debug_log.on():
            self._render_now()
            return
        began = time.perf_counter()
        self._render_now()
        state = self._render_state
        if state is not None and self._rendered_size is not None:
            cw, ch = self.get_canvas_size()
            debug_log.event(self.debug_name, "render canvas=%dx%d image=%dx%d ms=%.1f",
                            cw, ch, state[4], state[5], (time.perf_counter() - began) * 1000.0)

    def _render_now(self) -> None:
        if self._blind:
            self._delete_items()  # before any return: an old picture must not come back with the view
        # A shown view waits for a pending refit; a view not shown takes no part in one.
        if self.resting or (self.refit.due if self.winfo_manager() else self.refit.running):
            self._rendered_size = None  # drawn when the step runs, or when it is shown
            return

        prev_state = self._render_state
        # During live resize (especially on macOS), the canvas can report transient 1px sizes.
        # If we clear/redraw in that moment, the image can appear to disappear and not recover.
        cw = int(self._canvas.winfo_width())
        ch = int(self._canvas.winfo_height())
        if cw < 8 or ch < 8:
            self._render_state = None  # not shown: its <Configure> marks the refit
            return

        self._rendered_size = self._render_key()
        self._draft = None
        self._delete_items()

        if self._last_base is None:
            return

        base = self._last_base
        img_h, img_w = int(base.shape[0]), int(base.shape[1])

        # cw/ch already computed at the start of _render()
        base_cw, base_ch = cw, ch
        fit_w, fit_h = self._fit_size()
        used_key = (int(base_cw), int(base_ch), int(fit_w), int(fit_h))  # the fit this render really used
        cw = max(int(fit_w), 1)
        ch = max(int(fit_h), 1)

        # aspect from physical resolution if meaningful
        res_row, res_col = self._last_res
        width_mm = float(img_w) * res_col
        height_mm = float(img_h) * res_row
        lock_mm_per_px = self._lock_mm_per_px
        if lock_mm_per_px is not None and width_mm > 0 and height_mm > 0:
            mm_per_px = max(float(lock_mm_per_px), 1e-6)
            tw = max(int(round(width_mm / mm_per_px)), 1)
            th = max(int(round(height_mm / mm_per_px)), 1)
        else:
            if width_mm > 0 and height_mm > 0:
                aspect = width_mm / height_mm
            else:
                aspect = img_w / max(img_h, 1)

            canvas_aspect = cw / max(ch, 1)
            if canvas_aspect >= aspect:
                th = ch
                tw = max(int(th * aspect), 1)
            else:
                tw = cw
                th = max(int(tw / aspect), 1)
            if self._zoom_fit and self._zoom_scale > 1.0:
                tw = max(int(round(tw * self._zoom_scale)), 1)
                th = max(int(round(th * self._zoom_scale)), 1)

        # Pixel-perfect mode: do not enlarge beyond native pixel size.
        if not self._allow_upsample:
            tw = min(int(tw), img_w)
            th = min(int(th), img_h)
            tw = max(int(tw), 1)
            th = max(int(th), 1)

        base_ox = (base_cw - tw) // 2
        base_oy = (base_ch - th) // 2

        # Keep the focus point (cursor or crosshair) anchored while zooming.
        pan_x, pan_y = self._pan_offset
        if self._zoom_scale <= 1.0:
            pan_x, pan_y = (0.0, 0.0)
        elif self._zoom_changed and prev_state is not None:
            prev_h, prev_w, prev_ox, prev_oy, prev_tw, prev_th = prev_state
            if prev_tw > 0 and prev_th > 0:
                target = None
                if self._use_cursor_focus and self._last_cursor is not None:
                    cx, cy = self._last_cursor
                    u = (float(cx) - float(prev_ox)) / float(prev_tw)
                    v = (float(cy) - float(prev_oy)) / float(prev_th)
                    if 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0:
                        target = (float(cx), float(cy), u, v)
                if target is None and self._focus_rc is not None and prev_w > 0 and prev_h > 0:
                    fr, fc = self._focus_rc
                    u = (float(fc) + 0.5) / float(prev_w)
                    v = (float(prev_h - 1 - int(fr)) + 0.5) / float(prev_h)
                    target_x = float(prev_ox) + u * float(prev_tw)
                    target_y = float(prev_oy) + v * float(prev_th)
                    target = (target_x, target_y, u, v)
                if target is not None:
                    tx, ty, u, v = target
                    pan_x = float(tx) - float(base_ox) - (u * float(tw))
                    pan_y = float(ty) - float(base_oy) - (v * float(th))
        self._pan_offset = (pan_x, pan_y)

        ox = base_ox
        oy = base_oy
        ox = int(round(float(ox) + self._pan_offset[0]))
        oy = int(round(float(oy) + self._pan_offset[1]))
        if self._blind:
            self._render_state = (img_h, img_w, int(ox), int(oy), int(tw), int(th))
            self._rendered_size = used_key
            self._zoom_changed = False
            return
        pil_img = self._screen_picture(int(tw), int(th), ox, oy)
        self._render_state = (img_h, img_w, int(ox), int(oy), int(tw), int(th))
        self._rendered_size = used_key
        self._picture = pil_img
        if self._tk_img is None or self._tk_of is not pil_img:  # the same picture stays in Tk
            self._tk_img = ImageTk.PhotoImage(self._tinted(pil_img), master=self._canvas)
        self._tk_of = pil_img if self.picture_tint is None else None

        self._img_id = self._canvas.create_image(ox, oy, anchor="nw", image=self._tk_img)

        # Draw independent RGBA overlay layer (eg label painting) on top of base
        if self._overlay_rgba is not None:
            self._render_overlay_layer()

        self._title_xy = TITLE_XY
        if self._last_title:
            self._title_id = self._canvas.create_text(
                *TITLE_XY, anchor="nw", fill=text_color(self._background), text=self._last_title,
                font=("TkDefaultFont", 10, "bold")
            )
        self._draw_direction_labels(cw, ch)
        self._move_title_off_labels()
        self._draw_title_backing()

        if self._show_crosshair and self._crosshair_rc is not None:
            self._draw_crosshair(self._crosshair_rc[0], self._crosshair_rc[1])

        self._zoom_changed = False

        # redraw marker/box overlays from stored data
        for r, c, color in self._marker_data:
            self.add_marker(r, c, color)
        for r0, c0, r1, c1, color, width in self._box_data:
            self.add_box(r0, c0, r1, c1, color=color, width=width)
        self._draw_shape()
        self._draw_lasso_outline()
        if self.handle_painter is not None:
            self.handle_painter()
        self._raise_direction_labels()

    def _delete_items(self) -> None:
        """Empty the canvas. The stored ids go too, so that layers are made anew."""
        self._picture = None
        self._canvas.delete("all")
        if self._blind:  # no picture is held for a view that is not seen
            self._tk_img = None
            self._tk_of = None
        self._img_id = None
        self._title_id = None
        self._overlay_img_id = None
        self._brush_preview_img_id = None
        self._brush_preview_tk_img = None
        self._markers = []
        self._boxes = []
        self._shape_id = None
        self._roi_shape_ids = []
        self._dir_label_ids = {}

    def _screen_picture(self, tw: int, th: int, ox: int, oy: int) -> Image.Image:
        """The image with its layers and border lines at its size on the screen, placed at ``(ox, oy)``."""
        base = np.asarray(self._last_base)
        if np.iscomplexobj(base):
            base = np.abs(base)
        rgb = self._composite_layers(self._base_to_rgb(base, self._last_window), self._last_layers)
        if self._last_overlay is not None:
            rgb = self._apply_overlay(rgb, self._last_overlay)
        resampling = getattr(Image, "Resampling", Image)
        resample = getattr(resampling, "BILINEAR" if self._smooth else "NEAREST")
        picture = Image.fromarray(np.flipud(rgb), mode="RGB").resize((tw, th), resample)
        return self._with_borders(picture, base.shape[:2])

    def draft_draw(self, under: list, moved: Optional[tuple], over: list, step: int) -> None:
        """Put a new picture on the view while a layer is dragged, without drawing the view anew.

        ``under`` and ``over`` are the planes of the layers that stay; they are composed once, at the size on
        the screen. ``moved`` is the moved layer's plane, ``step`` times smaller than the image. Only the part
        of the screen the moved layer covers is composed again.
        """
        state = self._render_state
        if state is None or self._last_base is None or self._tk_img is None:
            return
        parts = [self._last_base, *under, None, *over]
        cache = self._draft
        if (cache is None or cache["state"] != state or len(cache["parts"]) != len(parts)
                or any(a is not b for a, b in zip(cache["parts"], parts))):
            cache = self._draft = self._draft_prepare(state, parts, under, over)
        rows, cols = cache["rows"] // step, cache["cols"] // step
        out = cache["under"].copy()
        codes = None
        if moved is not None:
            rgb, alpha = moved
            rows = np.minimum(rows, alpha.shape[0] - 1)
            cols = np.minimum(cols, alpha.shape[1] - 1)
            border = getattr(moved, "border", None)
            used = alpha > 0 if border is None else (alpha > 0) | (border.codes != 0)
            ys = np.flatnonzero(used.any(axis=1)[rows])
            xs = np.flatnonzero(used.any(axis=0)[cols])
            if ys.size and xs.size:
                # one pixel more on every side: the border of a region is found against what is around it
                box = (slice(max(ys[0] - 1, 0), ys[-1] + 2), slice(max(xs[0] - 1, 0), xs[-1] + 2))
                take = np.ix_(rows[box[0]], cols[box[1]])
                part = out[box].astype(np.float32)
                blend = rgb[take].astype(np.float32)
                blend -= part
                blend *= alpha[take][:, :, np.newaxis]
                blend += part + 0.5
                out[box] = np.clip(blend, 0, 255).astype(np.uint8)
                if border is not None:
                    codes = (box, border.codes[take], border.palette, border.under)
        if cache["over"] is not None:
            color, through = cache["over"]
            out = np.clip(color + through * out + 0.5, 0, 255).astype(np.uint8)
        for outlines in (True, False):  # outlines first: region borders lie above them
            for where, colors, under_borders in cache["lines_under"]:
                if under_borders == outlines:
                    out[where] = colors
            if codes is not None and codes[3] == outlines:
                box, screen, palette, _under = codes
                lines = label_borders(screen)
                out[box][lines] = palette[screen[lines]]
            for where, colors, under_borders in cache["lines_over"]:
                if under_borders == outlines:
                    out[where] = colors
        self._picture = Image.fromarray(out, mode="RGB")
        self.repaint_picture()

    def _tinted(self, picture: Image.Image) -> Image.Image:
        return picture if self.picture_tint is None else self.picture_tint(picture)

    def repaint_picture(self) -> None:
        """Hand the screen picture to Tk again, with ``picture_tint`` as it is now."""
        if self._picture is not None and self._tk_img is not None:
            self._tk_of = None
            self._tk_img.paste(self._tinted(self._picture))

    def _draft_prepare(self, state: tuple, parts: list, under: list, over: list) -> dict:
        """What stays during a drag, at the size on the screen (top row first)."""
        img_h, img_w, _ox, _oy, tw, th = state
        base = np.asarray(self._last_base)
        if np.iscomplexobj(base):
            base = np.abs(base)
        resampling = getattr(Image, "Resampling", Image)
        resample = getattr(resampling, "BILINEAR" if self._smooth else "NEAREST")

        def scaled(rgb: np.ndarray) -> np.ndarray:
            return np.array(Image.fromarray(np.flipud(rgb), mode="RGB").resize((tw, th), resample))

        def lines(layers: list) -> list:
            found = []
            for layer in layers:
                border = getattr(layer, "border", None)
                if border is None or border.codes.shape != base.shape[:2]:
                    continue
                codes = screen_borders(np.flipud(border.codes), (th, tw))
                where = np.nonzero(codes)
                found.append((where, border.palette[codes[where]], border.under))
            return found

        above = None
        if over:  # color and what shows through, from the layers composed over black and over white
            black = np.zeros((img_h, img_w, 3), dtype=np.uint8)
            color = scaled(self._composite_layers(black, over)).astype(np.float32)
            white = scaled(self._composite_layers(black + np.uint8(255), over)).astype(np.float32)
            above = (color, (white - color) / np.float32(255.0))
        return {
            "state": state,
            "parts": parts,
            "under": scaled(self._composite_layers(self._base_to_rgb(base, self._last_window), under)),
            "over": above,
            "lines_under": lines(under),
            "lines_over": lines(over),
            # the image row and column of every screen row and column
            "rows": img_h - 1 - ((np.arange(th) * 2 + 1) * img_h) // (2 * th),
            "cols": ((np.arange(tw) * 2 + 1) * img_w) // (2 * tw),
        }

    def _with_borders(self, picture: Image.Image, shape: Tuple[int, int]) -> Image.Image:
        """``picture`` (scaled, as shown) with the border lines of the layers, found at its size."""
        if not has_borders(self._last_layers):
            return picture
        return Image.fromarray(draw_borders(np.array(picture), self._last_layers, tuple(shape)), mode="RGB")

    def _render_overlay_layer(self) -> None:
        if self._overlay_rgba is None:
            return
        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state

        arr = np.asarray(self._overlay_rgba)
        if arr.shape[0] != img_h or arr.shape[1] != img_w or arr.shape[2] != 4:
            return

        pil = Image.fromarray(np.flipud(arr), mode="RGBA")
        resampling = getattr(Image, "Resampling", Image)
        resample = getattr(resampling, "NEAREST")
        pil = pil.resize((int(tw), int(th)), resample)

        self._overlay_tk_img = ImageTk.PhotoImage(pil, master=self._canvas)

        # If the canvas was cleared (delete("all")), the stored id may refer to a non-existent item.
        if self._overlay_img_id is not None:
            try:
                if not self._canvas.type(self._overlay_img_id):
                    self._overlay_img_id = None
            except Exception:
                self._overlay_img_id = None

        if self._overlay_img_id is None:
            self._overlay_img_id = self._canvas.create_image(int(ox), int(oy), anchor="nw", image=self._overlay_tk_img)
        else:
            try:
                self._canvas.itemconfigure(self._overlay_img_id, image=self._overlay_tk_img)
                self._canvas.coords(self._overlay_img_id, int(ox), int(oy))
            except Exception:
                try:
                    self._canvas.delete(self._overlay_img_id)
                except Exception:
                    pass
                self._overlay_img_id = self._canvas.create_image(int(ox), int(oy), anchor="nw", image=self._overlay_tk_img)

        # Keep overlay above base image
        if self._img_id is not None and self._overlay_img_id is not None:
            try:
                self._canvas.tag_raise(self._overlay_img_id, self._img_id)
            except Exception:
                pass

    @staticmethod
    def _base_to_rgb(base: np.ndarray, window: Optional[Tuple[float, float]] = None) -> np.ndarray:
        if base.ndim == 3 and base.shape[2] == 3:
            arr = np.asarray(base)
            if arr.dtype != np.uint8:
                # accept 0..1 float or any numeric
                if np.issubdtype(arr.dtype, np.floating):
                    arr = (np.clip(arr, 0.0, 1.0) * 255.0).astype(np.uint8)
                else:
                    arr = np.clip(arr, 0, 255).astype(np.uint8)
            return arr

        img = np.asarray(base)
        if np.iscomplexobj(img):
            img = np.abs(img)
        # the caller's frame-wide window; without one (older callers) the slice's own.
        win = normalize_window(window)
        if win is None:
            win = default_window(img)
        u8 = window_to_index(img, win[0], win[1])
        return np.stack([u8, u8, u8], axis=2)

    @staticmethod
    def _composite_layers(base_rgb: np.ndarray, layers: List[Tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
        """Straight-alpha "over" of the layers on the base; a layer whose shape does not
        match this slice is skipped rather than drawn misaligned."""
        h, w = base_rgb.shape[0], base_rgb.shape[1]
        usable = [(rgb, a) for rgb, a in layers if np.shape(rgb) == (h, w, 3) and np.shape(a) == (h, w)]
        if not usable:
            return base_rgb
        return composite_over(base_rgb, usable)

    def _apply_overlay(self, base_rgb: np.ndarray, ov: OverlaySpec) -> np.ndarray:
        h, w = base_rgb.shape[0], base_rgb.shape[1]
        data = np.asarray(ov.data)

        if data.shape[0] != h or data.shape[1] != w:
            # UI component assumes overlay already sliced/resampled in controller.
            # If you want, you can add nearest resize here, but it costs CPU.
            return base_rgb

        mask = np.ones((h, w), dtype=bool)
        if ov.mask is not None:
            m = np.asarray(ov.mask).astype(bool, copy=False)
            if m.shape == (h, w):
                mask &= m

        # normalize to 0..1
        if ov.vmin is None and ov.vmax is None and np.issubdtype(data.dtype, np.floating):
            # assume already normalized 0..1 if within range
            dmin = float(np.nanmin(data)) if np.size(data) else 0.0
            dmax = float(np.nanmax(data)) if np.size(data) else 1.0
            if dmin >= 0.0 and dmax <= 1.0:
                norm = np.clip(data, 0.0, 1.0)
            else:
                vmin, vmax = float(np.nanpercentile(data, 1.0)), float(np.nanpercentile(data, 99.0))
                if np.isclose(vmin, vmax):
                    vmax = vmin + 1.0
                norm = np.clip((data - vmin) / (vmax - vmin), 0.0, 1.0)
        else:
            vmin = float(ov.vmin) if ov.vmin is not None else float(np.nanpercentile(data, 1.0))
            vmax = float(ov.vmax) if ov.vmax is not None else float(np.nanpercentile(data, 99.0))
            if np.isclose(vmin, vmax):
                vmax = vmin + 1.0
            norm = np.clip((data - vmin) / (vmax - vmin), 0.0, 1.0)

        idx = (norm * 255.0).astype(np.uint8)
        lut = np.asarray(ov.lut, dtype=np.uint8)
        if lut.shape != (256, 3):
            return base_rgb

        rgba = lut[idx]  # (H, W, 3)
        out = base_rgb.copy()

        alpha = float(ov.alpha)
        if ov.alpha_map is not None:
            a = np.asarray(ov.alpha_map)
            if a.shape == (h, w):
                a = np.clip(a, 0.0, 1.0).astype(np.float32, copy=False)
                # broadcast to 3 channels
                a3 = a[:, :, None]
                m3 = mask[:, :, None]
                out[m3] = (out[m3].astype(np.float32) * (1.0 - a3[m3]) + rgba[m3].astype(np.float32) * a3[m3]).astype(np.uint8)
                return out

        # constant alpha
        if alpha <= 0.0:
            return out
        if alpha >= 1.0:
            out[mask] = rgba[mask]
            return out

        m = mask
        out[m] = (out[m].astype(np.float32) * (1.0 - alpha) + rgba[m].astype(np.float32) * alpha).astype(np.uint8)
        return out

    def _draw_crosshair(self, row: int, col: int) -> None:
        self._draw_crosshair_items(row, col)
        self._raise_direction_labels()

    def _draw_crosshair_items(self, row: int, col: int) -> None:
        state = self._render_state
        if state is None:
            return
        img_h, img_w, ox, oy, tw, th = state
        if row < 0 or col < 0 or row >= img_h or col >= img_w:
            return
        disp_row = img_h - 1 - int(row)
        x = ox + (int(col) + 0.5) * tw / img_w
        y = oy + (disp_row + 0.5) * th / img_h
        x0, x1 = ox, ox + tw
        y0, y1 = oy, oy + th
        st = self._crosshair_style
        opts: dict = {"fill": _hex(st["color"]), "width": int(st["width"])}
        dash = CROSSHAIR_DASH.get(st["style"])
        if dash:
            opts["dash"] = dash
        gap = float(CROSSHAIR_GAP_PX) if st["gap"] else 0.0
        if gap > 0:
            self._canvas.create_line(x0, y, max(x0, x - gap), y, **opts)
            self._canvas.create_line(min(x1, x + gap), y, x1, y, **opts)
            self._canvas.create_line(x, y0, x, max(y0, y - gap), **opts)
            self._canvas.create_line(x, min(y1, y + gap), x, y1, **opts)
        else:
            self._canvas.create_line(x0, y, x1, y, **opts)
            self._canvas.create_line(x, y0, x, y1, **opts)
