"""Mosaic layout of the Viewer tab (G-0010 C2).

Pure helpers (no Tk): ``defaults_for`` / ``clamp_settings`` / ``tile_indices`` / ``grid_shape`` /
``order_choices`` / ``order_direction`` / ``order_reversed``.
``MosaicControls`` holds Orientation, Start, End, Step, Columns, Order for the slider row; ``MosaicView`` is the
tile area. Tiles are ``TileCanvas`` widgets fed through the same ``set_view`` path as the slice
views (layers, colormaps, opacity, crosshair). The controller gives a source per tile
(``viewer_mosaic_sources``); a tile asks it for the image pixels it shows, and only when its picture changes.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from brkraw_viewer.core.background import WHITE_HEX
from brkraw_viewer.core.composite import draw_borders, has_borders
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
TARGET_TILES = 16  # the default has at most this many tiles
DEFAULT_COLUMNS = 4
MAX_TILES = 64  # hard cap of drawn tiles (the Start value moves the window)
MAX_COLUMNS = 12


def normalize_orientation(value) -> str:
    return value if value in ORIENTATIONS else DEFAULT_ORIENTATION


def defaults_for(n: int) -> Tuple[int, int, int, int]:
    """(start, end, step, columns) of the default for ``n`` slices: at most ``TARGET_TILES`` tiles, evenly spaced, in
    the middle of the volume; with more slices than tiles about 10 % stay free at each end."""
    n = max(int(n), 1)
    if n <= TARGET_TILES:
        return 0, n - 1, 1, DEFAULT_COLUMNS
    span = n - 2 * ((n + 9) // 10) - 1  # from the first to the last slice between the free ends
    gaps = TARGET_TILES - 1
    step = max(1, (2 * span + gaps) // (2 * gaps))  # span / gaps, rounded half up
    count = min(TARGET_TILES, (span + step) // step + 1)
    start = (n - 1 - (count - 1) * step) // 2
    return start, start + (count - 1) * step, step, DEFAULT_COLUMNS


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
    when the field loses the focus. Values set by hand are kept per orientation, with the slice count they belong
    to (``kept``); "Auto" brings the default back. The groups go to further lines when one line has no room
    (``arrange``).
    """

    def __init__(self, parent: tk.Misc, *, on_change: Callable[[], None]) -> None:
        super().__init__(parent)
        self._on_change = on_change
        self._busy = False
        self._n = 1
        # per orientation what the user set by hand: n (the slice count it belongs to), start, end, step, columns
        # and by_hand (Step or Columns were set: the step does not grow with the range). None: the default
        self.kept: Dict[str, Optional[dict]] = {name: None for name in ORIENTATIONS}
        self._applied = (0, 0, 1, DEFAULT_COLUMNS)  # start, end, step, columns
        self._labels: Optional[Tuple[str, str]] = None  # (low, high) direction labels of the slice axis
        self.order: Dict[str, Optional[str]] = {name: None for name in ORIENTATIONS}  # "+", "-" or not chosen
        self.orientation_var = tk.StringVar(master=self, value=DEFAULT_ORIENTATION)
        self.start_var = tk.IntVar(master=self, value=0)
        self.end_var = tk.IntVar(master=self, value=0)
        self.step_var = tk.IntVar(master=self, value=1)
        self.columns_var = tk.IntVar(master=self, value=DEFAULT_COLUMNS)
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
        self.auto_button = ttk.Button(group(None), text="Auto", width=5, command=self._auto, state=tk.DISABLED)
        self.auto_button.pack(side=tk.LEFT, padx=(0, 8))
        Tooltip(self.auto_button, f"{TARGET_TILES} slices, evenly spaced")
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
        self.auto_button.configure(state=tk.DISABLED if self._kept_now() is None else tk.NORMAL)
        capped = len(_all_indices(self._n, start, step, end)) > MAX_TILES
        if capped != self._capped:
            self._capped = capped
            self.arrange()

    def _kept_now(self) -> Optional[dict]:
        """The values set by hand that are in effect: those of this orientation, on a scan with their slice count."""
        kept = self.kept[self.orientation]
        return kept if kept is not None and kept["n"] == self._n else None

    def _show_values(self) -> None:
        """Take the kept values where they fit, else the default."""
        kept = self._kept_now()
        self._apply_values(*(defaults_for(self._n) if kept is None else
                             (kept["start"], kept["end"], kept["step"], kept["columns"])))

    def set_extent(self, n: int) -> None:
        """The slice count along the orientation's axis changed (new volume or orientation)."""
        n = max(int(n), 1)
        if n == self._n:
            return
        self._n = n
        for key in ("start", "end"):
            self.spins[key].configure(to=n - 1)
        self.spins["step"].configure(to=n)
        self.spins["columns"].configure(to=MAX_COLUMNS)
        self._show_values()

    def range_look(self) -> dict:
        """The last orientation and the values set by hand, for the saved look."""
        return {"orientation": self.orientation,
                "kept": {name: None if kept is None else dict(kept) for name, kept in self.kept.items()}}

    def set_range_look(self, saved: dict) -> bool:
        """Take over a saved ``range_look`` (checked by ``look_store``); what is absent is the default. False when it
        is what the row has already."""
        entries = saved.get("kept") or {}
        kept = {name: entries.get(name) for name in ORIENTATIONS}
        orientation = normalize_orientation(saved.get("orientation"))
        if kept == self.kept and orientation == self.orientation:
            return False
        self.kept = {name: None if entry is None else dict(entry) for name, entry in kept.items()}
        self.orientation_var.set(orientation)
        self._new_axis()
        return True

    def _auto(self) -> None:
        """The button: forget what was set by hand for this orientation."""
        self.kept[self.orientation] = None
        self._show_values()
        self._on_change()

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

    def _new_axis(self) -> None:
        self._applied = (0, 0, 1, DEFAULT_COLUMNS)
        self._n = 0  # not known until the next set_extent, which shows the values of this orientation
        self._show_order()

    def _orientation_changed(self) -> None:
        self._new_axis()
        if not self._busy:
            self._on_change()

    def _edited(self) -> None:
        if self._busy or self._n < 1:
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
        if (start, end, step, columns) != old:
            kept = self._kept_now()
            by_hand = (step, columns) != old[2:] or (kept is not None and kept["by_hand"])
            if not by_hand:  # only Start or End were ever set: the step grows with the range
                step = max(step, math.ceil((end - start + 1) / TARGET_TILES))
            if by_hand or (start, end, step, columns) != defaults_for(self._n):
                self.kept[self.orientation] = {"n": self._n, "start": start, "end": end, "step": step,
                                               "columns": columns, "by_hand": by_hand}
            else:
                self.kept[self.orientation] = None  # back at the default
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


def nearest_pixels(source: int, target: int) -> np.ndarray:
    """The source pixel that each of ``target`` pixels shows when Pillow resizes ``source`` pixels to nearest."""
    ramp = Image.fromarray(np.arange(source, dtype=np.int32)[np.newaxis, :])
    return np.asarray(ramp.resize((int(target), 1), getattr(Image, "Resampling", Image).NEAREST))[0]


class TileCanvas(ViewportCanvas):
    """A tile. With a ``source`` its picture is made from the pixels that reach the screen, and kept in
    ``pictures`` (one per plane and slice, shared by the tiles) until the source's key or its size changes."""

    source = None  # controller's TileSource; None: the arrays given to set_view
    slot: Optional[Tuple[str, int]] = None
    pictures: Optional[dict] = None
    _drawn_as: Optional[tuple] = None  # what set_view last drew the canvas from

    def set_view(self, **kwargs: Any) -> None:
        """As ``ViewportCanvas.set_view``; a tile whose canvas would come out the same is not drawn again."""
        source = self.source
        if source is None:
            self._drawn_as = None
            super().set_view(**kwargs)
            return
        crosshair = kwargs.get("crosshair")
        drawn_as = (
            source.key(), source.shape, str(kwargs.get("title", "")), kwargs.get("res"),
            bool(kwargs.get("show_crosshair")), crosshair if kwargs.get("show_crosshair") else None,
            kwargs.get("zoom_scale"), kwargs.get("window"), bool(self._smooth), self._background,
            dict(self._crosshair_style),
        )
        if drawn_as == self._drawn_as and self._canvas_holds(drawn_as[0]):
            self._crosshair_rc = self._focus_rc = crosshair  # the place a later zoom holds on to
            return
        super().set_view(**kwargs)
        self._drawn_as = drawn_as

    def _canvas_holds(self, key: tuple) -> bool:
        """True when the canvas shows the picture of ``key`` at the present size, with nothing on it that a
        drawing would remove."""
        kept = self.pictures.get(self.slot) if self.pictures is not None else None
        if kept is None or kept[0][0] != key or kept[1] is not self._picture or self._tk_of is not kept[1]:
            return False
        if self.resting or self.refit.due or self._render_state is None or self._rendered_size != self._render_key():
            return False
        return self._brush_preview_img_id is None and self._overlay_rgba is None and self.picture_tint is None

    def _render_now(self) -> None:
        if self.source is not None and not self.winfo_manager():  # a tile of the pool that is not shown
            self._rendered_size = None  # its source is old: set_view draws it when it is shown again
            return
        super()._render_now()

    def _screen_picture(self, tw: int, th: int, ox: int, oy: int) -> Image.Image:
        source = self.source
        if source is None:
            return super()._screen_picture(tw, th, ox, oy)
        whole = bool(source.whole or self._smooth)  # colors from the whole plane, then resized
        cw, ch = self.get_canvas_size()
        top, bottom = max(0, -oy), min(th, ch - oy)  # the part of the picture inside the canvas
        left, right = max(0, -ox), min(tw, cw - ox)
        if whole or bottom <= top or right <= left:
            top, bottom, left, right = 0, th, 0, tw
        key = (source.key(), (tw, th, top, bottom, left, right, bool(self._smooth)))
        kept = self.pictures.get(self.slot) if self.pictures is not None else None
        if kept is not None and kept[0] == key:
            return kept[1]
        if whole:
            self._last_base, self._last_layers = source.planes(None)
            try:
                picture = super()._screen_picture(tw, th, ox, oy)
            finally:  # the planes are not kept
                self._last_base, self._last_layers = np.broadcast_to(np.uint8(0), source.shape), []
        else:
            picture = self._picked_picture(tw, th, (slice(top, bottom), slice(left, right)))
        if self.pictures is not None:
            self.pictures[self.slot] = (key, picture)
        return picture

    def _picked_picture(self, tw: int, th: int, part: Tuple[slice, slice]) -> Image.Image:
        """The nearest resize of the tile with only the image pixels of ``part`` of the picture colored."""
        height, width = self.source.shape
        rows, down = np.unique(height - 1 - nearest_pixels(height, th)[part[0]], return_inverse=True)
        cols, along = np.unique(nearest_pixels(width, tw)[part[1]], return_inverse=True)
        base, layers = self.source.planes((rows, cols))
        if np.iscomplexobj(base):
            base = np.abs(base)
        rgb = self._composite_layers(self._base_to_rgb(base, self._last_window), layers)
        out = np.zeros((th, tw, 3), dtype=np.uint8)  # what lies outside the canvas is not seen
        out[part] = rgb[down[:, np.newaxis], along[np.newaxis, :]]
        if has_borders(layers):
            out = draw_borders(out, layers, (height, width))
        return Image.fromarray(out, mode="RGB")

    def clear(self) -> None:
        self.source = None
        self._drawn_as = None
        super().clear()


class MosaicView(tk.Frame):
    """Tile area: one ``TileCanvas`` per shown slice, abutting on the view background."""

    def __init__(self, parent: tk.Misc, *, on_click: Callable[[str, int, int, int], None],
                 on_capture: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent, background=MOSAIC_BACKGROUND, borderwidth=0, highlightthickness=0, padx=0, pady=0)
        self._on_click = on_click
        self._on_capture = on_capture
        self.tiles: List[TileCanvas] = []
        self._pictures: dict = {}  # (plane, slice) -> (key, picture) of the tiles drawn last
        self.shown: List[Tuple[int, ViewportCanvas]] = []  # (slice index, tile) now drawn
        self._plane = "xy"
        self._grid = (1, 1)
        self._tile_binder: Optional[Callable[[ViewportCanvas], None]] = None
        self.tile_tips: List[Tooltip] = []
        self._white = False
        self._smooth = False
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
            tile = TileCanvas(self, background=MOSAIC_BACKGROUND)
            tile.pictures = self._pictures
            tile.set_capture_button_visible(False)
            tile.set_white_background(self._white)
            tile.set_smooth(self._smooth)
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
        """Draw ``tiles`` (dicts: index, base, res, crosshair, window, layers) in a grid of ``columns``; with a
        ``source`` in place of ``layers`` the pixels are asked for when the tile is drawn.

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
        slots = {(plane, index) for index, _tile in self.shown}
        for slot in [s for s in self._pictures if s not in slots]:
            del self._pictures[slot]
        for i, info in enumerate(tiles):
            index, tile = self.shown[i]
            tile.source, tile.slot = info.get("source"), (plane, index)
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
        self._pictures.clear()
        self.shown = []
        for tile in self.tiles:
            tile.grid_remove()
            tile.clear()

    def set_white_background(self, white: bool) -> None:
        """Set by the controller just before it draws the views, as ``set_smooth``."""
        self._white = bool(white)
        self.configure(background=WHITE_HEX if self._white else MOSAIC_BACKGROUND)
        for tile in self.tiles:
            tile.set_white_background(self._white, draw=tile.source is None)

    def set_crosshair_style(self, style: Optional[dict]) -> None:
        self._crosshair_style = style
        for tile in self.tiles:
            tile.set_crosshair_style(style)

    def set_smooth(self, smooth: bool) -> None:
        """Set by the controller just before it draws the views: a tile with a source is drawn then, once (the
        source it has now may be of an underlay that is gone). Tiles made later take the setting over."""
        self._smooth = bool(smooth)
        for tile in self.tiles:
            if tile.source is None:
                tile.set_smooth(smooth)
            else:
                tile._smooth = bool(smooth)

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
