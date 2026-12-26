"""Mosaic layout of the Viewer tab (G-0010 C2).

Pure helpers (no Tk): ``defaults_for`` / ``clamp_settings`` / ``tile_indices`` / ``grid_shape`` /
``order_choices`` / ``order_direction`` / ``order_reversed``.
``MosaicControls`` holds Orientation, Start, End, Step, Columns, Order for the slider row; ``MosaicView`` is the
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
from brkraw_viewer.ui.components.tooltip import Tooltip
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


def _all_indices(n: int, start: int, step: int, end: Optional[int] = None) -> range:
    start, step, _ = clamp_settings(n, start, step, 1)
    last = max(int(n), 1) - 1
    if end is not None:
        last = min(max(int(end), 0), last)
    return range(start, last + 1, step)


def tile_indices(n: int, start: int, step: int, end: Optional[int] = None) -> List[int]:
    """Slice indices of the tiles: ``start``, ``start + step``, ... up to ``end`` (included; the last slice
    of the volume when None), at most MAX_TILES."""
    return list(_all_indices(n, start, step, end))[:MAX_TILES]


_POSITIVE = frozenset(("R", "A", "S", "x+", "y+", "z+"))  # labels at the world-positive end of an axis


def _index_runs_positive(labels: Optional[Sequence[str]]) -> bool:
    """True when the slice index grows toward world positive (also without labels: low to high)."""
    return labels is None or labels[1] in _POSITIVE


def order_choices(labels: Optional[Sequence[str]]) -> Tuple[str, str]:
    """The two Order texts, toward world positive (``"+"``) first; ``labels``: (low, high) of the axis."""
    if labels is None:
        return "low to high", "high to low"
    low, high = labels
    neg, pos = (low, high) if _index_runs_positive(labels) else (high, low)
    return f"{neg} to {pos}", f"{pos} to {neg}"


def order_direction(direction: Optional[str], labels: Optional[Sequence[str]]) -> str:
    """The direction in effect, ``"+"`` or ``"-"`` (None, nothing chosen: the low index first)."""
    if direction in ("+", "-"):
        return direction
    return "+" if _index_runs_positive(labels) else "-"


def order_reversed(direction: Optional[str], labels: Optional[Sequence[str]]) -> bool:
    """True when the tiles run from the high slice index to the low one."""
    return (order_direction(direction, labels) == "+") != _index_runs_positive(labels)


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
    """Orientation, Start, End, Step, Columns and Order for the slider row (shown in mosaic layout only).

    The tiles follow the applied values (``settings()`` and ``end``): a typed value applies on Return or
    when the field loses the focus. The groups go to further lines when one line has no room (``arrange``).
    """

    def __init__(self, parent: tk.Misc, *, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self._busy = False
        self._n = 1
        self._custom = False  # the user changed Step or Columns: keep them
        self._end_last = True  # End stands at the last slice: it stays there on another volume
        self._applied = (0, 0, 1, 1)  # start, end, step, columns
        self._labels: Optional[Tuple[str, str]] = None  # (low, high) direction labels of the slice axis
        self.order: Dict[str, Optional[str]] = {name: None for name in ORIENTATIONS}  # "+", "-" or not chosen
        self.orientation_var = tk.StringVar(master=self, value=DEFAULT_ORIENTATION)
        self.start_var = tk.IntVar(master=self, value=0)
        self.end_var = tk.IntVar(master=self, value=0)
        self.step_var = tk.IntVar(master=self, value=1)
        self.columns_var = tk.IntVar(master=self, value=1)
        self.order_var = tk.StringVar(master=self, value="")
        # the lines are made before the groups, so the groups lie above them
        self._lines = [ttk.Frame(self) for _ in range(8)]
        self._groups: List[ttk.Frame] = []
        self._placed: Optional[list] = None
        self._width = 0
        self._capped = False

        def group(label: Optional[str]) -> ttk.Frame:
            frame = ttk.Frame(self)
            if label:
                ttk.Label(frame, text=label).pack(side=tk.LEFT, padx=(0, 4))
            self._groups.append(frame)
            return frame

        box = group("Orientation")
        self.orientation_box = ttk.Combobox(box, textvariable=self.orientation_var, values=list(ORIENTATIONS),
                                            state="readonly", width=9)
        self.orientation_box.pack(side=tk.LEFT, padx=(0, 8))
        self.orientation_box.bind("<<ComboboxSelected>>", lambda _e: self._orientation_changed())
        self.spins: Dict[str, ttk.Spinbox] = {}
        for key, label, var in (("start", "Start", self.start_var), ("end", "End", self.end_var),
                                ("step", "Step", self.step_var), ("columns", "Columns", self.columns_var)):
            box = group(label)
            spin = ttk.Spinbox(box, textvariable=var, from_=0 if key in ("start", "end") else 1, to=1, width=4,
                               command=self._edited)
            spin.pack(side=tk.LEFT, padx=(0, 8))
            spin.bind("<Return>", lambda _e: self._edited())
            spin.bind("<FocusOut>", lambda _e: self._edited())
            self.spins[key] = spin
        box = group("Order")
        self.order_box = ttk.Combobox(box, textvariable=self.order_var, state="readonly", width=11)
        self.order_box.pack(side=tk.LEFT, padx=(0, 8))
        self.order_box.bind("<<ComboboxSelected>>", lambda _e: self._order_chosen())
        self._cap_group = group(None)
        self.cap_label = ttk.Label(self._cap_group, text=f"max {MAX_TILES} tiles")
        self.cap_label.pack(side=tk.LEFT, padx=(0, 8))
        Tooltip(self.cap_label, f"Only {MAX_TILES} tiles are drawn: raise Step or Start to reach End")
        self._show_order()
        self.arrange()

    @property
    def orientation(self) -> str:
        return normalize_orientation(self.orientation_var.get())

    @property
    def n(self) -> int:
        return self._n

    def settings(self) -> Tuple[int, int, int]:
        """(start, step, columns)."""
        start, _end, step, columns = self._applied
        return start, step, columns

    @property
    def end(self) -> int:
        """The last slice that may get a tile (included)."""
        return self._applied[1]

    def indices(self) -> List[int]:
        """Slice indices of the tiles in the order they are shown."""
        start, end, step, _columns = self._applied
        out = tile_indices(self._n, start, step, end)
        if order_reversed(self.order[self.orientation], self._labels):
            out.reverse()
        return out

    def _apply_values(self, start: int, end: int, step: int, columns: int) -> None:
        self._applied = (start, end, step, columns)
        self._busy = True
        try:
            for var, value in zip((self.start_var, self.end_var, self.step_var, self.columns_var), self._applied):
                var.set(value)
        finally:
            self._busy = False
        capped = len(_all_indices(self._n, start, step, end)) > MAX_TILES
        if capped != self._capped:
            self._capped = capped
            self.arrange()

    def set_extent(self, n: int) -> None:
        """The slice count along the orientation's axis changed (new volume or orientation)."""
        n = max(int(n), 1)
        if n == self._n:
            return
        self._n = n
        start, end, step, columns = self._applied
        end = n - 1 if self._end_last else min(max(end, 0), n - 1)
        start = min(max(start, 0), end)
        if not self._custom:
            _start, step, columns = defaults_for(end - start + 1)
        _start, step, columns = clamp_settings(n, start, step, columns)
        for key in ("start", "end"):
            self.spins[key].configure(to=n - 1)
        self.spins["step"].configure(to=n)
        self.spins["columns"].configure(to=MAX_COLUMNS)
        self._apply_values(start, end, step, columns)

    def set_directions(self, labels: Optional[Sequence[str]]) -> None:
        """(low, high) direction labels of the slice axis (None without a usable affine): the Order texts."""
        labels = None if labels is None else (str(labels[0]), str(labels[1]))
        if labels != self._labels:
            self._labels = labels
            self._show_order()

    def set_order(self, order: Dict[str, Optional[str]]) -> None:
        """A saved Order: orientation -> ``"+"``, ``"-"`` or None; absent orientations stay as they are."""
        for name, value in dict(order).items():
            if name in self.order:
                self.order[name] = value if value in ("+", "-") else None
        self._show_order()

    def _show_order(self) -> None:
        choices = order_choices(self._labels)
        self.order_box.configure(values=list(choices))
        direction = order_direction(self.order[self.orientation], self._labels)
        self.order_var.set(choices[0 if direction == "+" else 1])

    def _order_chosen(self) -> None:
        choices = order_choices(self._labels)
        if self.order_var.get() not in choices:
            return
        self.order[self.orientation] = "+" if self.order_var.get() == choices[0] else "-"
        self._on_change()

    def _orientation_changed(self) -> None:
        self._custom = False  # a new axis has its own extent: defaults again
        self._end_last = True
        self._applied = (0, 0, 1, 1)
        self._n = 0  # force defaults in the next set_extent
        self._show_order()
        if not self._busy:
            self._on_change()

    def _edited(self) -> None:
        if self._busy:
            return
        old = self._applied
        values = []
        for var, fallback in zip((self.start_var, self.end_var, self.step_var, self.columns_var), old):
            try:
                values.append(int(float(var.get())))
            except Exception:
                values.append(fallback)
        start, end, step, columns = values
        start, step, columns = clamp_settings(self._n, start, step, columns)
        end = min(max(end, 0), self._n - 1)
        if start > end:  # the value just changed wins and moves the other one
            if end != old[1] and start == old[0]:
                start = end
            else:
                end = start
        if (step, columns) != old[2:]:
            self._custom = True
        elif (start, end) != old[:2] and not self._custom:
            _start, step, columns = defaults_for(end - start + 1)
        if end != old[1]:
            self._end_last = end == self._n - 1
        self._apply_values(start, end, step, columns)
        if self._applied != old:
            self._on_change()

    def arrange(self, width: Optional[int] = None) -> None:
        """Put the groups on as many lines as ``width`` pixels need (0 or unknown: one line)."""
        if width is not None:
            self._width = int(width)
        lines: list = [[]]
        used = 0
        for frame in self._groups:
            if frame is self._cap_group and not self._capped:
                continue
            need = 0
            for child in frame.pack_slaves():
                pad = child.pack_info().get("padx", 0)
                pad = sum(int(str(v)) for v in pad) if isinstance(pad, (tuple, list)) else 2 * int(str(pad))
                need += int(child.winfo_reqwidth()) + pad
            if lines[-1] and self._width > 1 and used + need > self._width:
                lines.append([])
                used = 0
            lines[-1].append(frame)
            used += need
        if lines == self._placed:
            return
        self._placed = lines
        for widget in self._groups + self._lines:
            widget.pack_forget()
        for i, (line, frames) in enumerate(zip(self._lines, lines)):
            line.pack(side=tk.TOP, anchor="w", pady=(2 if i else 0, 0))
            for frame in frames:
                frame.pack(in_=line, side=tk.LEFT)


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
        self.tile_tips: List[Tooltip] = []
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
            self.tile_tips.append(Tooltip(tile._canvas, ""))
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

        A tile is titled with its ``label`` (else its slice number); ``note`` is its tooltip.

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
                title=str(info.get("label", info["index"])),
                res=info.get("res", (1.0, 1.0)),
                crosshair=info.get("crosshair"),
                focus_rc=info.get("crosshair"),
                show_crosshair=draws,
                zoom_scale=zoom_scale,
                zoom_fit=True,
                window=info.get("window"),
                layers=info.get("layers"),
            )
            self.tile_tips[i].text = str(info.get("note", ""))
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
