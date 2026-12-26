"""Viewport layout of the Viewer tab: 1x3 row, 2x2, single view or mosaic (G-0010 C1).

``cell_map`` and ``visible_axes`` are pure helpers (no Tk). ``ViewportLayout`` places the three slice
viewports and the 3D cell in a host frame, owns the three icon toggles at the end of the slider row and
persists the choice through the controller (``viewport_layout_pref`` / ``on_viewport_layout_change``).
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Dict, Optional, Tuple

from brkraw_viewer.utils import debug_log

LAYOUT_1X3 = "1x3"
LAYOUT_2X2 = "2x2"
LAYOUT_SINGLE = "single"
LAYOUT_MOSAIC = "mosaic"
LAYOUTS = (LAYOUT_1X3, LAYOUT_2X2, LAYOUT_SINGLE, LAYOUT_MOSAIC)
DEFAULT_LAYOUT = LAYOUT_1X3

# Slider-row labels: Y = xz view, Z = xy view, X = zy view, plus the 3D cell.
AXES = ("y", "z", "x", "3d")
DEFAULT_SINGLE = "z"
HINT_3D = "3D view"

# (row, column) of each cell in the 2x2 grid; the fourth cell is the 3D pane.
_GRID_2X2: Dict[str, Tuple[int, int]] = {"y": (0, 0), "z": (0, 1), "x": (1, 0), "3d": (1, 1)}
# 1x3: X-Z, X-Y, Z-Y from left to right in one row; no 3D cell.
_GRID_1X3: Dict[str, Tuple[int, int]] = {"y": (0, 0), "z": (0, 1), "x": (0, 2)}


def normalize_layout(value) -> str:
    return value if value in LAYOUTS else DEFAULT_LAYOUT


def normalize_single(value) -> str:
    return value if value in AXES else DEFAULT_SINGLE


def cell_map(layout: str, single: str = DEFAULT_SINGLE) -> Dict[str, Tuple[int, int]]:
    """Grid cell of every shown axis ('y', 'z', 'x', '3d') for ``layout``.

    Mosaic keeps the 2x2 arrangement of the views until the mosaic tiles take the area over.
    """
    layout = normalize_layout(layout)
    if layout == LAYOUT_SINGLE:
        return {normalize_single(single): (0, 0)}
    if layout == LAYOUT_1X3:
        return dict(_GRID_1X3)
    return dict(_GRID_2X2)


def visible_axes(layout: str, single: str = DEFAULT_SINGLE) -> Tuple[str, ...]:
    """Axes whose slider stays in the slider row ('3d' has none)."""
    shown = cell_map(layout, single)
    return tuple(a for a in AXES[:3] if a in shown)


# Every button is 25 x 21 px outside, border included; the icon is 17 x 13 px with 4 px free on every side.
BUTTON_W, BUTTON_H = 25, 21
_ICON_X0, _ICON_Y0 = 4, 4


def icon_boxes(kind: str) -> list:
    """Rectangle coordinates (x0, y0, x1, y1), inclusive pixels, in widget coordinates."""
    x0, y0 = _ICON_X0, _ICON_Y0
    if kind == LAYOUT_1X3:
        return [(x0, y0, x0 + 4, y0 + 12), (x0 + 6, y0, x0 + 10, y0 + 12), (x0 + 12, y0, x0 + 16, y0 + 12)]
    if kind == LAYOUT_2X2:
        return [(x0, y0, x0 + 7, y0 + 5), (x0 + 9, y0, x0 + 16, y0 + 5),
                (x0, y0 + 7, x0 + 7, y0 + 12), (x0 + 9, y0 + 7, x0 + 16, y0 + 12)]
    if kind == LAYOUT_SINGLE:
        return [(x0, y0, x0 + 16, y0 + 12)]
    return [(x0 + 4 * c, y0 + 4 * r, x0 + 4 * c + 4, y0 + 4 * r + 4) for r in range(3) for c in range(4)]


def _draw_icon(canvas: tk.Canvas, kind: str, color: str) -> None:
    canvas.delete("all")
    for x0, y0, x1, y1 in icon_boxes(kind):
        canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=1)


def _size_for(thickness: int) -> Tuple[int, int]:
    return BUTTON_W - 2 * thickness, BUTTON_H - 2 * thickness


class LayoutToggles(tk.Frame):
    """Four small icon toggles (1x3, 2x2, single, mosaic); exactly one is selected."""

    def __init__(self, parent: tk.Misc, *, on_select: Callable[[str], None]) -> None:
        super().__init__(parent)
        self._on_select = on_select
        self.buttons: Dict[str, tk.Canvas] = {}
        self._value = DEFAULT_LAYOUT
        self.enabled = True
        for col, kind in enumerate(LAYOUTS):
            cv = tk.Canvas(self, width=_size_for(1)[0], height=_size_for(1)[1], highlightthickness=1, bd=0, cursor="hand2")
            cv.grid(row=0, column=col, padx=(0 if col == 0 else 2, 0))
            cv.bind("<Button-1>", lambda _e, k=kind: self.enabled and self.select(k))
            self.buttons[kind] = cv
        self.select(DEFAULT_LAYOUT, notify=False)

    @property
    def value(self) -> str:
        return self._value

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        for cv in self.buttons.values():
            cv.configure(cursor="hand2" if self.enabled else "arrow")
        self.select(self._value, notify=False)

    def select(self, kind: str, *, notify: bool = True) -> None:
        kind = normalize_layout(kind)
        self._value = kind
        for k, cv in self.buttons.items():
            on = k == kind
            thick = 2 if on else 1
            w, h = _size_for(thick)
            cv.configure(highlightbackground="#3478f6" if on else "#999999",
                         highlightthickness=thick, width=w, height=h)
            _draw_icon(cv, k, ("#3478f6" if on else "#555555") if self.enabled else "#bbbbbb")
        if notify:
            self._on_select(kind)


class ViewportLayout:
    """Places the slice viewports and the 3D cell in ``host`` for the chosen layout."""

    def __init__(self, host: tk.Misc, views: Dict[str, tk.Misc], *, callbacks=None,
                 on_change: Optional[Callable[[], None]] = None,
                 pane3d: Optional[Callable[[tk.Misc], tk.Misc]] = None) -> None:
        """``views`` maps 'y', 'z', 'x' to the three viewport widgets (children of ``host``)."""
        self._host = host
        self._callbacks = callbacks
        self._on_change = on_change
        if pane3d is not None:  # the real 3D pane (its first child is the same hint)
            self.pane3d = pane3d(host)
        else:
            self.pane3d = tk.Frame(host, background="#111111")
            self._hint = tk.Label(self.pane3d, text=HINT_3D, foreground="#777777", background="#111111")
            self._hint.place(relx=0.5, rely=0.5, anchor="center")
        self._widgets: Dict[str, tk.Misc] = {**views, "3d": self.pane3d}
        self._layout, self._single = self._read()
        self.toggles: Optional[LayoutToggles] = None
        self._mosaic: Optional[tk.Misc] = None
        self._held: Optional[Tuple[str, str]] = None  # the choice to come back to while the layout is held
        debug_log.event("layout", "start layout=%s picked=%s", self._layout, self._single)
        self.apply()

    @property
    def layout(self) -> str:
        return self._layout

    @property
    def single(self) -> str:
        return self._single

    def set_mosaic_widget(self, widget: tk.Misc) -> None:
        """The tile area that takes the whole host in mosaic layout."""
        self._mosaic = widget
        self.apply()

    def make_toggles(self, parent: tk.Misc) -> LayoutToggles:
        self.toggles = LayoutToggles(parent, on_select=self.set_layout)
        self.toggles.select(self._layout, notify=False)
        return self.toggles

    @property
    def held(self) -> bool:
        return self._held is not None

    def hold(self, layout: str) -> None:
        """Show ``layout`` and keep it until ``release``; the saved choice does not change."""
        if self._held is None:
            self._held = (self._layout, self._single)
        self._layout = normalize_layout(layout)
        self._show_held(False)

    def release(self) -> None:
        """Back to the choice from before ``hold``."""
        if self._held is None:
            return
        (self._layout, self._single), self._held = self._held, None
        self._show_held(True)

    def _show_held(self, enabled: bool) -> None:
        if self.toggles is not None:
            self.toggles.select(self._layout, notify=False)
            self.toggles.set_enabled(enabled)
        self.apply()
        if self._on_change is not None:
            self._on_change()

    def set_layout(self, layout: str) -> None:
        layout = normalize_layout(layout)
        if layout == self._layout or self.held:
            return
        self._layout = layout
        self._finish()

    def set_single(self, axis: str) -> None:
        axis = normalize_single(axis)
        if axis == self._single or self.held:
            return
        self._single = axis
        self._finish()

    def pick(self, axis: str) -> bool:
        """A click on a slider-row label: in single layout it picks that view. Returns True if it did."""
        if self._layout != LAYOUT_SINGLE:
            return False
        self.set_single(axis)
        return True

    def _finish(self) -> None:
        debug_log.event("layout", "change layout=%s picked=%s", self._layout, self._single)
        if self.toggles is not None and self.toggles.value != self._layout:
            self.toggles.select(self._layout, notify=False)
        self.apply()
        self._save()
        if self._on_change is not None:
            self._on_change()

    def apply(self) -> None:
        cells = cell_map(self._layout, self._single)
        self._configure_host()
        single = self._layout == LAYOUT_SINGLE
        mosaic = self._layout == LAYOUT_MOSAIC and self._mosaic is not None
        if self._mosaic is not None:
            if mosaic:
                self._mosaic.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
            else:
                self._mosaic.grid_remove()
        for axis, widget in self._widgets.items():
            if mosaic:
                widget.grid_remove()
            elif axis in cells:
                row, col = cells[axis]
                row_layout = self._layout == LAYOUT_1X3
                last_col = 2 if row_layout else 1
                if single:
                    padx = 0
                elif row_layout:
                    padx = ((0, 4), (2, 2), (4, 0))[col]
                else:
                    padx = (0, 6) if col < last_col else 0
                widget.grid(row=row, column=col, rowspan=2 if single else 1, columnspan=2 if single else 1,
                            sticky="nsew", padx=padx,
                            pady=(0, 6) if (row == 0 and not single and not row_layout) else 0)
            else:
                widget.grid_remove()

    def _configure_host(self) -> None:
        """Equal weights only for the rows and columns of this layout; no empty track stays behind."""
        row = self._layout == LAYOUT_1X3
        ncols = 3 if row else 2
        nrows = 1 if row else 2
        for i in range(3):
            on = i < ncols
            self._host.columnconfigure(i, weight=1 if on else 0, uniform="vpcol" if on else "", minsize=0)
        for i in range(2):
            on = i < nrows
            self._host.rowconfigure(i, weight=1 if on else 0, uniform="vprow" if on else "", minsize=0)

    def _read(self) -> Tuple[str, str]:
        getter = getattr(self._callbacks, "viewport_layout_pref", None)
        if not callable(getter):
            return DEFAULT_LAYOUT, DEFAULT_SINGLE
        try:
            pref = getter()
        except Exception:
            return DEFAULT_LAYOUT, DEFAULT_SINGLE
        pref = pref if isinstance(pref, dict) else {}
        return normalize_layout(pref.get("layout")), normalize_single(pref.get("single"))

    def _save(self) -> None:
        handler = getattr(self._callbacks, "on_viewport_layout_change", None)
        if callable(handler):
            try:
                handler({"layout": self._layout, "single": self._single})
            except Exception:
                pass
