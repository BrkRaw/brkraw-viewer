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
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from brkraw_viewer.ui.components.viewport import ViewportCanvas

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


class MosaicView(ttk.Frame):
    """Tile area: one ``ViewportCanvas`` per shown slice."""

    def __init__(self, parent: tk.Misc, *, on_click: Callable[[str, int, int, int], None]) -> None:
        super().__init__(parent)
        self._on_click = on_click
        self.tiles: List[ViewportCanvas] = []
        self.shown: List[Tuple[int, ViewportCanvas]] = []  # (slice index, tile) now drawn
        self._plane = "xy"

    def _tile(self, i: int) -> ViewportCanvas:
        while len(self.tiles) <= i:
            tile = ViewportCanvas(self)
            k = len(self.tiles)
            tile.set_click_callback(lambda r, c, k=k: self._tile_clicked(k, r, c))
            self.tiles.append(tile)
        return self.tiles[i]

    def _tile_clicked(self, k: int, row: int, col: int) -> None:
        if k < len(self.shown):
            self._on_click(self._plane, int(self.shown[k][0]), int(row), int(col))

    def show_tiles(self, plane: str, tiles: Sequence[dict], columns: int, *, show_crosshair: bool,
                   zoom_scale: Optional[float] = None) -> None:
        """Draw ``tiles`` (dicts: index, base, res, crosshair, window, layers) in a grid of ``columns``."""
        self._plane = plane
        rows, cols = grid_shape(len(tiles), columns)
        for i in range(max(rows, 1) + 1):
            self.rowconfigure(i, weight=1 if i < rows else 0, uniform="mrow" if i < rows else "")
        for j in range(MAX_COLUMNS):
            self.columnconfigure(j, weight=1 if j < cols else 0, uniform="mcol" if j < cols else "")
        self.shown = []
        for i, info in enumerate(tiles):
            tile = self._tile(i)
            tile.grid(row=i // cols, column=i % cols, sticky="nsew", padx=1, pady=1)
            tile.set_view(
                base=info["base"],
                title=str(info["index"]),
                res=info.get("res", (1.0, 1.0)),
                crosshair=info.get("crosshair"),
                focus_rc=info.get("crosshair"),
                show_crosshair=show_crosshair,
                zoom_scale=zoom_scale,
                window=info.get("window"),
                layers=info.get("layers"),
            )
            self.shown.append((int(info["index"]), tile))
        for tile in self.tiles[len(tiles):]:
            tile.grid_remove()

    def clear(self) -> None:
        self.shown = []
        for tile in self.tiles:
            tile.grid_remove()
            tile.clear()

    def set_crosshair_style(self, style: Optional[dict]) -> None:
        for tile in self.tiles:
            tile.set_crosshair_style(style)

    def set_smooth(self, smooth: bool) -> None:
        for tile in self.tiles:
            tile.set_smooth(smooth)
