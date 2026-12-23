"""Mosaic layout of the Viewer tab (G-0010 C2).

Pure helpers (no Tk): ``defaults_for`` / ``clamp_settings`` / ``tile_indices`` / ``grid_shape``.
``MosaicControls`` holds Orientation, Start, Step and Columns for the slider row; ``MosaicView`` is the
tile area. Tiles are ``ViewportCanvas`` widgets fed through the same ``set_view`` path as the slice
views (layers, colormaps, opacity, crosshair); the tile planes come from the controller
(``viewer_mosaic_tiles``), which runs the slice rendering once per tile slice.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from brkraw_viewer.core.background import WHITE_HEX
from brkraw_viewer.ui.assets import load_icon
from brkraw_viewer.ui.components.icon_button import IconButton
from brkraw_viewer.ui.components.refit import Refit
from brkraw_viewer.ui.components.viewport import ViewportCanvas

MOSAIC_BACKGROUND = "#000000"
_ALL = object()  # show_tiles(selected_index=...) not given: every tile may draw the crosshair

# orientation -> (slice axis, view plane); axial slices run along z and are shown in the xy plane.
ORIENTATIONS: Dict[str, Tuple[str, str]] = {
    "Axial": ("z", "xy"),
    "Coronal": ("y", "xz"),
    "Sagittal": ("x", "zy"),
}
DEFAULT_ORIENTATION = "Axial"
TARGET_TILES = 20  # the default step keeps at most this many tiles
MAX_TILES = 64  # hard cap of drawn tiles (the Start value moves the window)
MAX_COLUMNS = 12


def normalize_orientation(value) -> str:
    return value if value in ORIENTATIONS else DEFAULT_ORIENTATION


def defaults_for(n: int) -> Tuple[int, int, int]:
    """(start, step, columns) for a volume with ``n`` slices along the orientation's axis."""
    n = max(int(n), 1)
    step = max(1, math.ceil(n / TARGET_TILES))
    count = len(range(0, n, step))
    return 0, step, max(1, min(MAX_COLUMNS, math.ceil(math.sqrt(count))))


def clamp_settings(n: int, start, step, columns) -> Tuple[int, int, int]:
    """Clamp the three values to the volume: start in [0, n-1], step in [1, n], columns in [1, MAX_COLUMNS]."""
    n = max(int(n), 1)

    def _int(v, fallback):
        try:
            return int(float(v))
        except Exception:
            return fallback

    start = min(max(_int(start, 0), 0), n - 1)
    step = min(max(_int(step, 1), 1), n)
    columns = min(max(_int(columns, 1), 1), MAX_COLUMNS)
    return start, step, columns


def tile_indices(n: int, start: int, step: int) -> List[int]:
    """Slice indices of the tiles: ``start``, ``start + step``, ... below ``n`` (at most MAX_TILES)."""
    start, step, _ = clamp_settings(n, start, step, 1)
    return list(range(start, max(int(n), 1), step))[:MAX_TILES]


def grid_shape(count: int, columns: int) -> Tuple[int, int]:
    """(rows, columns) of the tile grid for ``count`` tiles."""
    columns = max(1, min(int(columns), max(int(count), 1)))
    return max(1, math.ceil(max(int(count), 0) / columns)), columns


def click_indices(plane: str, current: Tuple[int, int, int], slice_index: int, row: int, col: int) -> Tuple[int, int, int]:
    """Voxel (x, y, z) for a click at (row, col) of the tile of ``slice_index`` in ``plane``."""
    x, y, z = current
    if plane == "xy":
        z, y, x = int(slice_index), int(row), int(col)
    elif plane == "xz":
        y, z, x = int(slice_index), int(row), int(col)
    elif plane == "zy":
        x, y, z = int(slice_index), int(row), int(col)
    return int(x), int(y), int(z)


class MosaicControls(ttk.Frame):
    """Orientation, Start, Step and Columns for the slider row (shown in mosaic layout only)."""

    def __init__(self, parent: tk.Misc, *, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self._busy = False
        self._n = 1
        self._touched = False  # the user changed Start, Step or Columns: keep them across volumes
        self.orientation_var = tk.StringVar(master=self, value=DEFAULT_ORIENTATION)
        self.start_var = tk.IntVar(master=self, value=0)
        self.step_var = tk.IntVar(master=self, value=1)
        self.columns_var = tk.IntVar(master=self, value=1)
        ttk.Label(self, text="Orientation").pack(side=tk.LEFT, padx=(0, 4))
        self.orientation_box = ttk.Combobox(self, textvariable=self.orientation_var, values=list(ORIENTATIONS),
                                            state="readonly", width=9)
        self.orientation_box.pack(side=tk.LEFT, padx=(0, 8))
        self.orientation_box.bind("<<ComboboxSelected>>", lambda _e: self._orientation_changed())
        self.spins: Dict[str, ttk.Spinbox] = {}
        for key, label, var in (("start", "Start", self.start_var), ("step", "Step", self.step_var),
                                ("columns", "Columns", self.columns_var)):
            ttk.Label(self, text=label).pack(side=tk.LEFT, padx=(0, 4))
            spin = ttk.Spinbox(self, textvariable=var, from_=0 if key == "start" else 1, to=1, width=4,
                               command=self._edited)
            spin.pack(side=tk.LEFT, padx=(0, 8))
            spin.bind("<Return>", lambda _e: self._edited())
            spin.bind("<FocusOut>", lambda _e: self._edited())
            self.spins[key] = spin

    @property
    def orientation(self) -> str:
        return normalize_orientation(self.orientation_var.get())

    @property
    def n(self) -> int:
        return self._n

    def settings(self) -> Tuple[int, int, int]:
        try:
            raw = (self.start_var.get(), self.step_var.get(), self.columns_var.get())
        except Exception:
            raw = (0, 1, 1)
        return clamp_settings(self._n, *raw)

    def set_extent(self, n: int) -> None:
        """The slice count along the orientation's axis changed (new volume or orientation)."""
        n = max(int(n), 1)
        changed = n != self._n
        self._n = n
        self._busy = True
        try:
            if changed and not self._touched:
                start, step, columns = defaults_for(n)
            else:
                start, step, columns = self.settings()
            self.start_var.set(start)
            self.step_var.set(step)
            self.columns_var.set(columns)
            self.spins["start"].configure(to=n - 1)
            self.spins["step"].configure(to=n)
            self.spins["columns"].configure(to=MAX_COLUMNS)
        finally:
            self._busy = False

    def _orientation_changed(self) -> None:
        self._touched = False  # a new axis has its own extent: defaults again
        self._n = 0  # force defaults in the next set_extent
        if not self._busy:
            self._on_change()

    def _edited(self) -> None:
        if self._busy:
            return
        self._touched = True
        start, step, columns = self.settings()
        self._busy = True
        try:
            self.start_var.set(start)
            self.step_var.set(step)
            self.columns_var.set(columns)
        finally:
            self._busy = False
        self._on_change()


class MosaicView(tk.Frame):
    """Tile area: one ``ViewportCanvas`` per shown slice, abutting on the view background."""

    def __init__(self, parent: tk.Misc, *, on_click: Callable[[str, int, int, int], None],
                 on_capture: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent, background=MOSAIC_BACKGROUND, borderwidth=0, highlightthickness=0, padx=0, pady=0)
        self._on_click = on_click
        self._on_capture = on_capture
        self.tiles: List[ViewportCanvas] = []
        self.shown: List[Tuple[int, ViewportCanvas]] = []  # (slice index, tile) now drawn
        self._plane = "xy"
        self._grid = (1, 1)
        self._tile_binder: Optional[Callable[[ViewportCanvas], None]] = None
        self._white = False
        self._crosshair_style: Optional[dict] = None
        self.refit = Refit(self, self._refit)  # the panel puts its own here
        self.bind("<Configure>", lambda _e: self.refit.mark(), add="+")
        icon = load_icon("viewport-capture.png", size=(12, 12), invert=True, master=self)
        self._icon = icon
        if icon is not None:
            self.capture_button: tk.Widget = IconButton(self, image=icon, command=self._capture_clicked,
                                                        bg=MOSAIC_BACKGROUND)
        else:
            self.capture_button = tk.Button(self, text="\u25c9", width=1, height=1, bg=MOSAIC_BACKGROUND,
                                            fg="#f6f6f6", activebackground="#3a3a3a", highlightthickness=0,
                                            borderwidth=0, command=self._capture_clicked)
        self.capture_button.place(relx=1.0, rely=0.0, x=-3, y=3, anchor="ne")

    def set_capture_callback(self, cb: Optional[Callable[[], None]]) -> None:
        self._on_capture = cb

    def _capture_clicked(self) -> None:
        if self._on_capture is not None:
            try:
                self._on_capture()
            except Exception:
                pass

    def _tile(self, i: int) -> ViewportCanvas:
        while len(self.tiles) <= i:
            tile = ViewportCanvas(self, background=MOSAIC_BACKGROUND)
            tile.set_capture_button_visible(False)
            tile.set_white_background(self._white)
            if self._crosshair_style is not None:
                tile.set_crosshair_style(self._crosshair_style)
            tile.set_fit_size_provider(self._common_fit_size)
            tile.refit = self.refit
            k = len(self.tiles)
            tile.set_click_callback(lambda r, c, k=k: self._tile_clicked(k, r, c))
            self.tiles.append(tile)
            if self._tile_binder is not None:
                self._tile_binder(tile)
        return self.tiles[i]

    def _common_fit_size(self) -> Optional[Tuple[int, int]]:
        """The smallest canvas of the shown tiles: every tile is fitted to it, so all draw at one scale."""
        sizes = [t.get_canvas_size() for _, t in self.shown]
        sizes = [s for s in sizes if s[0] >= 8 and s[1] >= 8]
        if not sizes:
            return None
        return (min(s[0] for s in sizes), min(s[1] for s in sizes))

    def _refit(self) -> None:
        """Re-render every shown tile whose fit differs from the common size."""
        for _i, tile in self.shown:
            try:
                if tile._last_base is None:
                    continue
                if tile._render_state is None or tile._rendered_size != tile._render_key():
                    tile._render()
            except Exception:
                pass

    def set_tile_binder(self, binder: Optional[Callable[[ViewportCanvas], None]]) -> None:
        """``binder(tile)`` wires the drawing-tool events of a tile; called for every tile, now and later."""
        self._tile_binder = binder
        if binder is not None:
            for tile in self.tiles:
                binder(tile)

    @property
    def plane(self) -> str:
        return self._plane

    def slice_of(self, tile: ViewportCanvas) -> Optional[int]:
        """Slice index the tile shows now (None when it is not shown)."""
        for index, shown in self.shown:
            if shown is tile:
                return int(index)
        return None

    def _tile_clicked(self, k: int, row: int, col: int) -> None:
        if k < len(self.shown):
            self._on_click(self._plane, int(self.shown[k][0]), int(row), int(col))

    def show_tiles(self, plane: str, tiles: Sequence[dict], columns: int, *, show_crosshair: bool,
                   zoom_scale: Optional[float] = None, selected_index=_ALL) -> None:
        """Draw ``tiles`` (dicts: index, base, res, crosshair, window, layers) in a grid of ``columns``.

        Only the tile whose slice index equals ``selected_index`` draws the crosshair (none when that
        slice is not shown or ``selected_index`` is None).
        """
        self._plane = plane
        rows, cols = grid_shape(len(tiles), columns)
        if (rows, cols) != self._grid or len(tiles) != len(self.shown):
            self.refit.mark()  # the tiles get new sizes: they are drawn once, after that
        self._grid = (rows, cols)
        for i in range(max(rows, 1) + 1):
            self.rowconfigure(i, weight=1 if i < rows else 0, uniform="mrow" if i < rows else "")
        for j in range(MAX_COLUMNS):
            self.columnconfigure(j, weight=1 if j < cols else 0, uniform="mcol" if j < cols else "")
        # all tiles are known before the first is drawn: they share one fit size
        self.shown = [(int(info["index"]), self._tile(i)) for i, info in enumerate(tiles)]
        for i, info in enumerate(tiles):
            index, tile = self.shown[i]
            tile.grid(row=i // cols, column=i % cols, sticky="nsew", padx=0, pady=0)
            draws = bool(show_crosshair) and (selected_index is _ALL or (selected_index is not None
                                                                         and index == int(selected_index)))
            tile.set_view(
                base=info["base"],
                title=str(info["index"]),
                res=info.get("res", (1.0, 1.0)),
                crosshair=info.get("crosshair"),
                focus_rc=info.get("crosshair"),
                show_crosshair=draws,
                zoom_scale=zoom_scale,
                zoom_fit=True,
                window=info.get("window"),
                layers=info.get("layers"),
            )
        for tile in self.tiles[len(tiles):]:
            tile.grid_remove()
        self.capture_button.lift()

    def clear(self) -> None:
        self.shown = []
        for tile in self.tiles:
            tile.grid_remove()
            tile.clear()

    def set_white_background(self, white: bool) -> None:
        self._white = bool(white)
        self.configure(background=WHITE_HEX if self._white else MOSAIC_BACKGROUND)
        for tile in self.tiles:
            tile.set_white_background(self._white)

    def set_crosshair_style(self, style: Optional[dict]) -> None:
        self._crosshair_style = style
        for tile in self.tiles:
            tile.set_crosshair_style(style)

    def set_smooth(self, smooth: bool) -> None:
        for tile in self.tiles:
            tile.set_smooth(smooth)

    def snapshot_image(self) -> Optional[Image.Image]:
        """The whole mosaic as one picture: tiles in their grid at their shown size, no gaps."""
        if not self.shown:
            return None
        self.update_idletasks()
        rows, cols = self._grid
        tw = min(int(t.winfo_width()) for _i, t in self.shown)
        th = min(int(t.winfo_height()) for _i, t in self.shown)
        out = Image.new("RGB", (cols * tw, rows * th), (255, 255, 255) if self._white else (0, 0, 0))
        for k, (_i, tile) in enumerate(self.shown):
            pic = tile.snapshot_image()
            if pic is None:
                continue
            out.paste(pic.crop((0, 0, tw, th)) if pic.size != (tw, th) else pic, ((k % cols) * tw, (k // cols) * th))
        return out

    def capture_to_file(self, path) -> bool:
        pic = self.snapshot_image()
        if pic is None:
            return False
        out = Path(path)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            pic.save(out, format="PNG")
        except Exception:
            return False
        return True
