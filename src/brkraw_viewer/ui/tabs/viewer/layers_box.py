"""The "Layers" box of the Viewer tab's top row.

Lists the layers in draw order (top row is drawn last, the base layer is the last row) with a
visibility toggle, and holds one button row: Register... (registration by hand of the chosen
row) and icon buttons (Add menu, Up, Down, Delete). The Add (+) menu offers a new label layer, an underlay and image layers
(scans of the study, NIfTI files); the underlay is one row at the bottom. Selecting an editable
label layer makes it the paint target; for a non-base image layer the box also sets the colormap and
the display range. The widgets are thin: every change goes through the controller callbacks, and the
list is rebuilt from ``viewer_layer_rows`` whenever the controller renders (so layers added or removed
from the GUI, from the Python layers API or by a scan reload show up).
"""

from __future__ import annotations

import re

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from brkraw_viewer.core import colormaps
from brkraw_viewer.core.colormaps import ALL_CMAPS, LABELS_CMAP, label_color_table, table as colormap_table
from brkraw_viewer.core.layers import BELOW

from brkraw_viewer.core.window import WINDOW_PRESETS
from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.ui.components.column_fit import (
    CELL_PAD,
    SummedFont,
    ellipsize,
    fit_name,
    font_key,
    middle_ellipsize_all,
    style_font,
)
from brkraw_viewer.ui.components.label_checklist import LabelChecklist
from brkraw_viewer.ui.components.opacity_curve import OpacityCurve
from brkraw_viewer.ui.components.popup import place_popup
from brkraw_viewer.ui.components.popup_menu import post_menu
from brkraw_viewer.ui.components.range_slider import HistogramRange
from brkraw_viewer.ui import icons
from brkraw_viewer.ui.components import color_picker
from brkraw_viewer.ui.components.tooltip import CellTip, Tooltip
from brkraw_viewer.ui.tabs.viewer.colormap_card import ColormapCard
from brkraw_viewer.ui.windows.color_bar_save import open_save_window
from brkraw_viewer.ui.tabs.viewer.layout import BUTTON_WIDTH, COL_GAP, FRAME_PAD, ROW_GAP, compact
from brkraw_viewer.ui.tabs.viewer.registration_box import ask_load_transform, ask_save_on_grid, ask_save_transform

CMAPS = ALL_CMAPS
#: The choices of a label layer's line color.
_LABEL_COLORS, _ONE_COLOR = "Label colors", "One color"
_DEFAULT_LINE_COLOR = "#ffff00"
_BOX = 13
_BOX_PAD = 4  # fixed padding on each side of the box image in the narrow check column
_VALUE_WIDTH = 64  # px; the Value column is wider when a number needs it, and Name gives the room
_NAME_WIDTH, _NAME_MIN = 100, 60  # px
_KIND_WIDTH = 44  # px; the nominal width the Name column is sized against
_KINDS = ("image", "label", "rgb", "underlay")
_WIDEST_NUMBER = "-1.234e+05"  # the longest text of a value with 4 significant digits
_BASE_MARK, _MARK_3D = " (base)", " [3D]"  # after the name in the list
_AUTO_GRAY = "#767676"  # Min and Max that show the automatic range
_ICON_GAP = 1  # px between the icon buttons of the Layers box
_ROW_SPARE = 4  # px: with less room than this left over, the icon buttons get narrower


def check_column_width(image_width: int = _BOX) -> int:
    """Width of cell #0: the box image plus fixed padding on both sides (computed, not guessed)."""
    return int(image_width) + 2 * _BOX_PAD


def _to_int(value: object) -> int:
    try:
        return int(float(str(value).split()[0]))
    except Exception:
        return 0


UNDERLAY_ROW_ID = "__underlay__"  # same id as app.controller.underlay (the ui does not import the controller)
_NIFTI_TYPES = [("NIfTI", "*.nii *.nii.gz"), ("All files", "*")]


def _make_icon(master: tk.Misc, kind: str, color: str):
    """A vector icon (plus, up, down, minus, save) from ``brkraw_viewer.ui.icons``."""
    return icons.get_icon(master, kind, color, size=icons.pixel_size(master, icons.DENSE_SIZE))


def _make_box_image(master: tk.Misc, checked: bool) -> tk.PhotoImage:
    """Draw a small checkbox (13x13) with pixel puts; no font or glyph is involved."""
    img = tk.PhotoImage(master=master, width=_BOX, height=_BOX)
    img.put("#ffffff", to=(0, 0, _BOX, _BOX))
    edge = "#444444"
    img.put(edge, to=(0, 0, _BOX, 1))
    img.put(edge, to=(0, _BOX - 1, _BOX, _BOX))
    img.put(edge, to=(0, 0, 1, _BOX))
    img.put(edge, to=(_BOX - 1, 0, _BOX, _BOX))
    if checked:
        # a check mark: short down stroke then long up stroke, two pixels thick
        for i in range(3):
            x, y = 3 + i, 6 + i
            img.put("#1a5fb4", to=(x, y, x + 2, y + 2))
        for i in range(5):
            x, y = 5 + i, 8 - i
            img.put("#1a5fb4", to=(x, y, x + 2, y + 2))
    return img


def _make_disabled_box_image(master: tk.Misc) -> tk.PhotoImage:
    """A grayed checked box: the base row's check box, which does nothing."""
    img = tk.PhotoImage(master=master, width=_BOX, height=_BOX)
    img.put("#ececec", to=(0, 0, _BOX, _BOX))
    edge = "#b0b0b0"
    img.put(edge, to=(0, 0, _BOX, 1))
    img.put(edge, to=(0, _BOX - 1, _BOX, _BOX))
    img.put(edge, to=(0, 0, 1, _BOX))
    img.put(edge, to=(_BOX - 1, 0, _BOX, _BOX))
    for i in range(3):
        x, y = 3 + i, 6 + i
        img.put("#9a9a9a", to=(x, y, x + 2, y + 2))
    for i in range(5):
        x, y = 5 + i, 8 - i
        img.put("#9a9a9a", to=(x, y, x + 2, y + 2))
    return img


_SCOPE_SCAN_TIP = "Range and histogram of every volume of the scan"
_BASE_TIP = "Base image: always shown"


def place_near(dlg: tk.Toplevel, main: tk.Misc, anchor: Optional[tk.Misc] = None) -> None:
    """Kept name of the shared pop-up helper (ui.components.popup.place_popup)."""
    place_popup(dlg, main, anchor)


def _fmt(value: float) -> str:
    return f"{float(value):g}"


class _FrameTitle:
    """The title of a LabelFrame that asks for no width: a long name is cut to the width the frame has.

    A short stand-in is the frame's ``labelwidget`` (it gives the height) and the title is placed over it, so
    that its text never reaches the frame's requested size. The frame's ``text`` holds the shown title too.
    """

    def __init__(self, frame: ttk.LabelFrame, title: str) -> None:
        self.frame = frame
        self.spacer = ttk.Label(frame, text=" ", width=1, style="TLabelframe.Label")
        frame.configure(labelwidget=self.spacer)
        self.label = ttk.Label(frame, style="TLabelframe.Label")
        self.label.place(in_=self.spacer, x=0, y=0, bordermode="outside")
        self.tip = Tooltip(self.label, "")
        self._parts = (title, "", "")
        for widget in (frame, self.spacer):  # a new width, or a new font (a new height)
            widget.bind("<Configure>", self.fit, add="+")
        self.fit()

    def set(self, prefix: str, name: str = "", suffix: str = "") -> None:
        self._parts = (prefix, name, suffix)
        self.fit()

    def fit(self, _event: object = None) -> None:
        try:
            prefix, name, suffix = self._parts
            whole = shown = prefix + name + suffix
            width = int(self.frame.winfo_width())
            if name and width > 1:
                font = style_font(self.label, "TLabelframe.Label", "TkDefaultFont")
                room = width - 2 * max(int(self.spacer.winfo_x()), 4) - 4
                shown = fit_name(prefix, name, suffix, font, room)
            self.tip.text = name + suffix if shown != whole else ""
            if str(self.label.cget("text")) != shown:
                self.label.configure(text=shown)
                self.frame.configure(text=shown)
            elif str(self.frame.cget("text")) != shown:
                self.frame.configure(text=shown)
        except tk.TclError:
            pass


class LayersBox(ttk.LabelFrame):
    def __init__(
        self, parent: tk.Misc, *, callbacks, on_changed: Optional[Callable[[], None]] = None,
        style_parent: Optional[tk.Misc] = None, card_parent: Optional[tk.Misc] = None,
    ) -> None:
        dense = compact(parent)
        super().__init__(parent, text="Layers", padding=(FRAME_PAD[0], 1) if dense else FRAME_PAD)
        gap = 1 if dense else 3  # between the rows of the style controls
        self._callbacks = callbacks
        self._on_changed = on_changed
        self.rows_sink: Optional[Callable[[list], None]] = None  # gets the rows at every refresh
        self._rows: list[dict] = []
        self._selected: Optional[str] = None
        self._synced: Optional[tuple] = None
        self._cut_cache: Optional[tuple] = None  # (what the names were cut from, the cut names)
        self._value_cuts: dict = {}  # (label value, font, room) -> the cut label value
        self._busy = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)  # a taller Layers box gives the list the extra height

        list_frame = ttk.Frame(self)
        list_frame.grid(row=0, column=0, sticky="nsew")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        tree_style = ttk.Style(self)
        if not _to_int(tree_style.lookup("Layers.Treeview", "indent")):
            tree_style.configure("Layers.Treeview", indent=0, padding=0)
        # Cell #0 holds only the box image: no tree indicator (its space is the left margin) and no text.
        tree_style.layout(
            "Layers.Treeview.Item",
            [("Treeitem.padding", {"sticky": "nswe", "children": [("Treeitem.image", {"side": "left", "sticky": ""})]})],
        )
        tree_style.configure("Layers.Treeview.Item", padding=(_BOX_PAD, 0, _BOX_PAD, 0))
        # The list is placed in a holder with a width of its own: the columns never ask the side panel for room
        # (the Name column takes what the tree is given).
        holder = ttk.Frame(list_frame)
        holder.grid(row=0, column=0, sticky="nsew")
        self.tree = ttk.Treeview(
            holder,
            style="Layers.Treeview",
            columns=("name", "kind", "value"),
            show="tree headings",
            selectmode="browse",
            height=4,
        )
        self.img_on = _make_box_image(self, True)
        self.img_off = _make_box_image(self, False)  # kept referenced on the widget
        self.img_base = _make_disabled_box_image(self)
        self._base_tip: Optional[tk.Toplevel] = None
        self._base_tip_job: Optional[str] = None
        self.tree.heading("#0", text="", anchor="w")
        self.tree.column("#0", width=check_column_width(), minwidth=check_column_width(), stretch=False, anchor="w")
        self.tree.heading("name", text="Name", anchor="w")
        self.tree.column("name", width=_NAME_WIDTH, minwidth=_NAME_MIN, stretch=True, anchor="w")
        self.tree.heading("kind", text="Kind")
        self.tree.column("kind", width=_KIND_WIDTH, minwidth=40, stretch=False)
        self.tree.heading("value", text="Value")
        self.tree.column("value", width=_VALUE_WIDTH, minwidth=40, stretch=False, anchor="e")
        self._kind_width = 0
        self._fit_kind_column()
        self._fit_value_column()
        self.tree.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        floor = check_column_width() + _NAME_MIN + self._kind_width + _VALUE_WIDTH
        holder.configure(width=floor, height=self.tree.winfo_reqheight())
        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        # a column border dragged by the user, or a new tree width: the texts are cut again for the new width
        self.tree.bind("<ButtonRelease-1>", lambda _e: self._show_values(), add="+")
        self.tree.bind("<Configure>", lambda _e: self.after_idle(self._refit), add="+")
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Button-3>", self._on_layer_menu, add="+")
        if self.tk.call("tk", "windowingsystem") == "aqua":  # the right button is Button-2 on macOS
            self.tree.bind("<Button-2>", self._on_layer_menu, add="+")
            self.tree.bind("<Control-Button-1>", self._on_layer_menu)
        self.layer_menu: Optional[tk.Menu] = None
        self.tree.bind("<Motion>", self._on_motion, add="+")
        self.tree.bind("<Leave>", self._hide_base_tip, add="+")
        self.tree.bind("<ButtonPress>", self._hide_base_tip, add="+")
        self.name_tip = CellTip(self.tree, self.cut_name_at)

        buttons = ttk.Frame(self)
        buttons.grid(row=1, column=0, sticky="ew", pady=(ROW_GAP, 0))
        buttons.columnconfigure(0, weight=1)  # Register... at the left end, the icon buttons at the right
        self._icons = {
            name: (_make_icon(self, name, "#222222"), _make_icon(self, name, "#a0a0a0"))
            for name in ("plus", "up", "down", "minus")
        }
        self.new_button = self._icon_button(buttons, "plus", "Add layer", self._post_add_menu)
        self.up_button = self._icon_button(buttons, "up", "Up", lambda: self.move("up"))
        self.down_button = self._icon_button(buttons, "down", "Down", lambda: self.move("down"))
        self.delete_button = self._icon_button(buttons, "minus", "Delete", self.delete)
        self._icon_row = (self.new_button, self.up_button, self.down_button, self.delete_button)
        for idx, btn in enumerate(self._icon_row):
            gap_after = 0 if btn is self.delete_button else _ICON_GAP
            btn.grid(row=0, column=idx + 1, padx=(0, gap_after), sticky="ns")
        # text, not an icon: it must be found by reading (width 0: as wide as the text)
        ttk.Style(self).configure("Register.TButton", padding=(1, 1))  # narrow sides: five buttons
        ttk.Style(self).configure("LayerIcon.TButton", padding=(1, 1))  # only where the row is short of room
        self._row_narrow = False
        self._row_need = 0  # px the row asks for with the icon buttons at their usual width
        self.register_button = ttk.Button(
            buttons, text="Register...", style="Register.TButton", width=0, command=self._start_registration)
        self.register_button.grid(row=0, column=0, sticky="w")
        self.register_tip = Tooltip(self.register_button, "")
        buttons.bind("<Configure>", lambda e: self._fit_button_row(int(e.width)))
        self.add_menu: Optional[tk.Menu] = None
        #: why the selected label layer cannot be painted: it has a transform
        self.moved_note = ttk.Label(self, text="Has a transform: painting is off.", width=1, anchor="w")

        # Colormap, range and opacity: built into ``style_parent`` (the side panel's Control section) when the
        # caller passes one, else into this box. Full width; every change applies at once (no Apply button).
        if style_parent is None:
            style_parent = ttk.Frame(self)
            style_parent.grid(row=2, column=0, sticky="ew", pady=(ROW_GAP, 0))
        self._style_parent = style_parent
        self._layer_title = (
            _FrameTitle(style_parent, "Layer") if isinstance(style_parent, ttk.LabelFrame) else None
        )
        style_parent.columnconfigure(0, weight=1)
        style = ttk.Frame(style_parent)
        style.grid(row=0, column=0, sticky="ew")
        style.columnconfigure(1, weight=1)
        self.cmap_title = ttk.Label(style, text="Colormap")
        self.cmap_title.grid(row=0, column=0, sticky="w", padx=(0, 4))
        title_font = style_font(self.cmap_title, "TLabel", "TkDefaultFont")
        # room for the "(+)" of a signed layer at all times: the panel keeps its width
        style.columnconfigure(0, minsize=title_font.measure("Colormap (+)") + 6)
        cmap_row = ttk.Frame(style)
        cmap_row.grid(row=0, column=1, sticky="ew")
        cmap_row.columnconfigure(1, weight=1)
        self.cmap_var = tk.StringVar(master=self, value="gray")
        self.cmap_combo = ttk.Combobox(cmap_row, textvariable=self.cmap_var, values=ALL_CMAPS, state="disabled", width=10)
        self.cmap_combo.configure(values=colormaps.all_names())
        self.cmap_combo.grid(row=0, column=0, sticky="w")
        self.cmap_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_cmap_selected())
        self.source_var = tk.StringVar(master=self, value="")
        # A label layer's source text takes the room the button leaves and wraps in it: it asks for one
        # character only, so it never makes the side panel wider.
        self.cmap_source_label = ttk.Label(cmap_row, textvariable=self.source_var, width=1, justify=tk.LEFT)
        self.cmap_source_label.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.cmap_source_label.bind("<Configure>", self._wrap_source_label)
        self.source_tip = Tooltip(self.cmap_source_label, "")
        self.cmap_source_label.grid_remove()
        self.lut_button = ttk.Button(cmap_row, text="Load table...", command=self.import_lut)
        self.lut_button.grid(row=0, column=2, sticky="e", padx=(6, 0))
        self.lut_button.grid_remove()
        #: set by the Viewer tab: receives the ``core.colorbar`` spec of the selected layer, or None
        self.colorbar_sink: Optional[Callable] = None
        #: set by the Viewer tab: returns the (width, height) of the bar on the screen, or None
        self.colorbar_size_source: Optional[Callable] = None
        self._bar_row: Optional[dict] = None  # the row whose bar is on the main window
        self._build_colormap(card_parent, callbacks, gap)
        self._build_borders(style, title_font, gap)
        self._build_threshold(style, gap)
        self.range_frame = ttk.Frame(style)
        self.range_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        self.range_frame.columnconfigure(0, weight=1)
        self.range_title = ttk.Label(self.range_frame, text="Range")
        self.range_title.grid(row=0, column=0, sticky="w")
        self.range_frame.columnconfigure(0, minsize=title_font.measure("Range (+)") + 2)
        # Span and histogram of the shown volume or of the whole scan (per layer).
        scope_row = ttk.Frame(self.range_frame)
        scope_row.grid(row=0, column=1, sticky="e")
        self.scope_var = tk.StringVar(master=self, value="volume")
        scope_pad = {"padding": 0} if dense else {}  # about as tall as the Range label
        self.scope_volume = ttk.Radiobutton(scope_row, text="Volume", value="volume", variable=self.scope_var,
                                            command=self._on_scope, state="disabled", **scope_pad)
        self.scope_volume.pack(side=tk.LEFT)
        self.scope_scan = ttk.Radiobutton(scope_row, text="Scan", value="scan", variable=self.scope_var,
                                          command=self._on_scope, state="disabled", **scope_pad)
        self.scope_scan.pack(side=tk.LEFT, padx=(6, 0))
        Tooltip(self.scope_volume, "Range and histogram of the shown volume")
        self.scope_tip = Tooltip(self.scope_scan, _SCOPE_SCAN_TIP)
        self.histogram = HistogramRange(self.range_frame, on_change=self._on_hist_change, height=44 if dense else 56)
        self.histogram.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.min_var = tk.StringVar(master=self, value="")
        self.max_var = tk.StringVar(master=self, value="")
        range_row = ttk.Frame(self.range_frame)
        range_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        preset_row = ttk.Frame(self.range_frame)
        preset_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        ttk.Label(range_row, text="Min").pack(side=tk.LEFT, padx=(0, 4))
        self.min_entry = ttk.Entry(range_row, textvariable=self.min_var, width=4, state="disabled")
        self.min_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(range_row, text="Max").pack(side=tk.LEFT, padx=(6, 4))
        self.max_entry = ttk.Entry(range_row, textvariable=self.max_var, width=4, state="disabled")
        self.max_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        for entry in (self.min_entry, self.max_entry):
            entry.bind("<Return>", lambda _e: self.apply_style())
            entry.bind("<FocusOut>", lambda _e: self._on_entry_focus_out())
        self.preset_var = tk.StringVar(master=self, value=next(iter(WINDOW_PRESETS)))
        # The preset combobox takes the free width; the Auto button stands at the right end.
        preset_row.columnconfigure(0, weight=1)
        self.preset_combo = ttk.Combobox(
            preset_row, textvariable=self.preset_var, values=list(WINDOW_PRESETS), state="disabled", width=8
        )
        self.preset_combo.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.preset_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_preset_selected())
        self.auto_button = ttk.Button(preset_row, text="Auto", width=5, command=self._on_auto, state="disabled")
        self.auto_button.grid(row=0, column=1, sticky="e")
        self.error_var = tk.StringVar(master=self, value="")
        ttk.Label(style, textvariable=self.error_var, foreground="#b00020", wraplength=260).grid(
            row=3, column=0, columnspan=2, sticky="w"
        )
        self._typed: tuple = ("", "")
        self._auto: Optional[tuple] = None  # (texts, values) of Min and Max while they show the automatic range
        for var in (self.min_var, self.max_var):
            var.trace_add("write", lambda *_a: self._tint_range())
        self._hist_key: Optional[tuple] = None

        # Opacity curve of the Composite 3D mode: under the Range histogram, only for that mode.
        self.curve_frame = ttk.Frame(self.range_frame)
        self.curve_frame.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(3, 0))
        self.curve_frame.columnconfigure(0, weight=1)
        ttk.Label(self.curve_frame, text="3D opacity").grid(row=0, column=0, sticky="w")
        self.tf_preset_var = tk.StringVar(master=self, value="Linear")
        self.tf_preset_combo = ttk.Combobox(self.curve_frame, textvariable=self.tf_preset_var,
                                            values=tuple(r3d.TF_PRESETS), state="readonly", width=16)
        self.tf_preset_combo.grid(row=0, column=1, sticky="e")
        self.tf_preset_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_tf_preset())
        self.curve = OpacityCurve(self.curve_frame, on_change=self._on_curve_change)
        self.curve.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        Tooltip(self.curve, "opacity of the value bands in the Composite 3D view: drag a point, double-click to add one, right-click to remove one")
        self.curve_frame.grid_remove()

        # Opacity of the selected row, in the same Control section.
        opacity = ttk.Frame(style_parent)
        opacity.grid(row=1, column=0, sticky="ew", pady=(gap, 0))
        opacity.columnconfigure(1, weight=1)
        self.opacity_title = ttk.Label(opacity, text="Opacity")
        self.opacity_title.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.underlay_opacity_label = self.opacity_title
        self.opacity_var = tk.DoubleVar(master=self, value=100.0)
        self.opacity_text_var = tk.StringVar(master=self, value="100 %")
        self.opacity_scale = ttk.Scale(
            opacity, from_=0.0, to=100.0, orient=tk.HORIZONTAL, variable=self.opacity_var,
            command=lambda _v: self._on_opacity_move(),
        )
        self.opacity_tip = Tooltip(self.opacity_scale, "Adjust the opacity of the selected row's own image.")
        Tooltip(self.opacity_title, self.opacity_tip.text)
        self.opacity_scale.state(["disabled"])
        self.opacity_scale.bind("<ButtonRelease-1>", lambda e: self._end_opacity_drag(e), add="+")
        self.opacity_scale.grid(row=0, column=1, sticky="ew")
        # The value is an entry field (width 6, like the Zoom field): empty and disabled without a layer that
        # has an opacity, typed in with Return or focus out ("80", "80 %", "80%"; 0 to 100).
        self.opacity_entry = ttk.Entry(opacity, textvariable=self.opacity_text_var, width=6, state="disabled")
        self.opacity_label = self.opacity_entry
        self.opacity_entry.grid(row=0, column=2, sticky="e", padx=(4, 0))
        self.opacity_entry.bind("<Return>", self._on_opacity_entry)
        self.opacity_entry.bind("<FocusOut>", self._on_opacity_entry)
        self._opacity_syncing = False
        self._opacity_job = None
        self._opacity_pending: Optional[tuple] = None
        self._opacity_owner: Optional[str] = None  # the layer the field's text belongs to

        # One row under Opacity: how the selected layer is drawn in the 3D pane.
        self.row3d = ttk.Frame(style_parent)
        self.row3d.grid(row=2, column=0, sticky="ew", pady=(gap, 0))
        self.row3d.columnconfigure(1, weight=1)
        ttk.Label(self.row3d, text="3D").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.mode3d_var = tk.StringVar(master=self, value=r3d.OFF)
        self.mode3d_combo = ttk.Combobox(self.row3d, textvariable=self.mode3d_var, values=(r3d.OFF,),
                                         state="disabled", width=12)
        self.mode3d_combo.grid(row=0, column=1, sticky="w")
        self.mode3d_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_mode3d())
        self.glass_var = tk.BooleanVar(master=self, value=False)
        self.glass_check = ttk.Checkbutton(self.row3d, text="Glass", variable=self.glass_var, command=self._on_glass)
        self.glass_check.grid(row=0, column=2, padx=(6, 0))
        self.labels_button = ttk.Button(self.row3d, text="Labels...", width=9, command=self.open_labels)
        self.labels_button.grid(row=0, column=3, padx=(6, 0))
        Tooltip(self.mode3d_combo, "draw this layer in the 3D pane")
        self._labels_win: Optional[LabelChecklist] = None
        self._labels_name = ""  # the layer name in its title
        self._labels_owner: Optional[tuple] = None
        self.row3d.grid_remove()

        self.refresh()

    def _build_borders(self, style: ttk.Frame, title_font, gap: int) -> None:
        """A label layer's fill and border switches and the color of its border lines (hidden for other rows)."""
        self.border_frame = ttk.Frame(style)
        self.border_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        self.border_frame.columnconfigure(0, minsize=title_font.measure("Colormap (+)") + 6)
        ttk.Label(self.border_frame, text="Draw").grid(row=0, column=0, sticky="w", padx=(0, 4))
        switches = ttk.Frame(self.border_frame)
        switches.grid(row=0, column=1, columnspan=2, sticky="w")
        self.fill_var = tk.BooleanVar(master=self, value=True)
        self.fill_check = ttk.Checkbutton(switches, text="Fill", variable=self.fill_var,
                                          command=lambda: self._set_borders(fill=bool(self.fill_var.get())))
        self.fill_check.grid(row=0, column=0, sticky="w")
        self.borders_var = tk.BooleanVar(master=self, value=False)
        self.borders_check = ttk.Checkbutton(switches, text="Borders", variable=self.borders_var,
                                             command=lambda: self._set_borders(borders=bool(self.borders_var.get())))
        self.borders_check.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.line_label = ttk.Label(self.border_frame, text="Lines")
        self.line_label.grid(row=1, column=0, sticky="w", padx=(0, 4), pady=(gap, 0))
        self.line_var = tk.StringVar(master=self, value=_LABEL_COLORS)
        self.line_combo = ttk.Combobox(self.border_frame, textvariable=self.line_var,
                                       values=(_LABEL_COLORS, _ONE_COLOR), state="readonly", width=14)
        self.line_combo.grid(row=1, column=1, sticky="w", pady=(gap, 0))
        self.line_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_line_choice())
        self.line_swatch = tk.Canvas(self.border_frame, width=14, height=14, highlightthickness=1,
                                     highlightbackground="#888888", cursor="hand2")
        self.line_swatch.grid(row=1, column=2, sticky="w", padx=(4, 0), pady=(gap, 0))
        self.line_swatch.bind("<Button-1>", lambda _e: self.pick_line_color())
        Tooltip(self.line_swatch, "Color of the border lines; click to choose")
        self._line_color: Optional[str] = None
        self.border_frame.grid_remove()

    def _refresh_borders(self, row: Optional[dict], info: Optional[dict]) -> None:
        if row is None or info is None or info.get("borders") is None:
            self.border_frame.grid_remove()
            return
        self.border_frame.grid()
        lines, color = bool(info["borders"]), info.get("border_color")
        self.fill_var.set(bool(info["fill"]))
        self.borders_var.set(lines)
        self._line_color = color
        self.line_var.set(_LABEL_COLORS if color is None else _ONE_COLOR)
        for widget in (self.line_label, self.line_combo):
            widget.grid() if lines else widget.grid_remove()
        if lines and color is not None:
            self.line_swatch.configure(background=color)
            self.line_swatch.grid()
        else:
            self.line_swatch.grid_remove()

    def _set_borders(self, **fields) -> None:
        row = self._row(self._selected)
        if row is None:
            return
        try:
            self._call("on_viewer_label_style", row["id"], **fields)
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self._after_change()

    def _on_line_choice(self) -> None:
        one = self.line_var.get() == _ONE_COLOR
        self._set_borders(border_color=(self._line_color or _DEFAULT_LINE_COLOR) if one else None)

    def pick_line_color(self) -> None:
        """Ask for the one color of the border lines."""
        rgb = color_picker.ask_color(self, self._line_color or _DEFAULT_LINE_COLOR, "Border color")
        if rgb is not None:
            self._set_borders(border_color=color_picker.to_hex(rgb))

    def _build_threshold(self, style: ttk.Frame, gap: int) -> None:
        """An image layer's threshold, what lies below it and the outline, on one line (hidden for other rows).

        No label column of its own width: the line must not ask the side panel for more room."""
        self.threshold_frame = ttk.Frame(style)
        self.threshold_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        ttk.Label(self.threshold_frame, text="Threshold").pack(side=tk.LEFT, padx=(0, 4))
        self.threshold_var = tk.StringVar(master=self, value="")
        self.threshold_entry = ttk.Entry(self.threshold_frame, textvariable=self.threshold_var, width=4)
        self.threshold_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        for event in ("<Return>", "<FocusOut>"):
            self.threshold_entry.bind(event, lambda _e: self._on_threshold_entry())
        Tooltip(self.threshold_entry, "compared with the absolute value; empty: off")
        self.below_var = tk.StringVar(master=self, value="fade")
        self.below_combo = ttk.Combobox(self.threshold_frame, textvariable=self.below_var, values=BELOW,
                                        state="readonly", width=4)
        self.below_combo.pack(side=tk.LEFT, padx=(4, 0))
        self.below_combo.bind("<<ComboboxSelected>>", lambda _e: self._set_threshold(below=self.below_var.get()))
        Tooltip(self.below_combo, "values under the threshold: faded or hidden")
        self.outline_var = tk.BooleanVar(master=self, value=False)
        self.outline_check = ttk.Checkbutton(
            self.threshold_frame, text="Outline", variable=self.outline_var,
            command=lambda: self._set_threshold(outline=bool(self.outline_var.get())))
        self.outline_check.pack(side=tk.LEFT, padx=(4, 0))
        #: (layer id, text shown) of the field: typed text goes to that layer
        self._threshold_synced: Optional[tuple] = None
        self.threshold_frame.grid_remove()

    def _refresh_threshold(self, row: Optional[dict], info: Optional[dict]) -> None:
        if row is None or info is None or "below" not in info:
            self.threshold_frame.grid_remove()
            self._threshold_synced = None
            return
        self.threshold_frame.grid()
        value = info.get("threshold")
        synced = (row["id"], "" if value is None else f"{value:g}")
        if synced != self._threshold_synced:  # a redraw does not overwrite what is being typed
            self._threshold_synced = synced
            self.threshold_var.set(synced[1])
        self.below_var.set(str(info["below"]))
        self.outline_var.set(bool(info["outline"]))

    def _apply_threshold_text(self) -> bool:
        """The typed threshold goes to the layer the field belongs to (empty: off); True when it did."""
        if self._threshold_synced is None:
            return False
        layer_id, shown = self._threshold_synced
        text = self.threshold_var.get().strip()
        if text == shown or self._row(layer_id) is None:
            return False
        try:
            self._call("on_viewer_style_change", layer_id, threshold=float(text) if text else None)
        except ValueError:
            self.threshold_var.set(shown)
            self.error_var.set(f"Threshold: got {text!r}, expected a number >= 0 or nothing")
            return False
        self._threshold_synced = (layer_id, text)
        self.error_var.set("")
        return True

    def _on_threshold_entry(self) -> None:
        if self._apply_threshold_text():
            self._after_change()

    def _set_threshold(self, **fields) -> None:
        if self._threshold_synced is None:
            return
        self._apply_threshold_text()
        self._call("on_viewer_style_change", self._threshold_synced[0], **fields)
        self._after_change()

    def _build_colormap(self, card_parent: Optional[tk.Misc], callbacks, gap: int) -> None:
        """The Colormap section's content: the layer's name, then the card, or why there is nothing to set
        with the strip of the layer's colors (a label table, an underlay, the "labels" map).

        Built into ``card_parent`` (the side panel's Colormap section), else under the style controls.
        """
        holder = ttk.Frame(self._style_parent if card_parent is None else card_parent)
        holder.grid(row=3 if card_parent is None else 0, column=0, sticky="ew", pady=(gap, 0))
        holder.columnconfigure(0, weight=1)
        self.colormap_holder = holder
        self._colormap_name = ("", "")  # the layer's name and its marks
        # Both labels ask for one character only: a long name never makes the side panel wider.
        self.colormap_layer_label = ttk.Label(holder, width=1, anchor="w", padding=(4, 0))
        self.colormap_layer_label.grid(row=0, column=0, sticky="ew")
        self.colormap_name_tip = Tooltip(self.colormap_layer_label, "")
        self.colormap_layer_label.bind("<Configure>", lambda _e: self._fit_colormap_name(), add="+")
        self.colormap_alone = ttk.Frame(holder)
        self.colormap_alone.grid(row=1, column=0, sticky="new")
        self.colormap_alone.columnconfigure(0, weight=1)
        self.colormap_reason = ttk.Label(self.colormap_alone, width=1, anchor="nw", justify=tk.LEFT, padding=(4, 2))
        self.colormap_reason.grid(row=0, column=0, sticky="ew")
        self.colormap_reason.bind("<Configure>", lambda e: self.colormap_reason.configure(
            wraplength=max(int(e.width) - 8, 1)), add="+")
        self.cmap_preview = tk.Canvas(self.colormap_alone, width=1, height=10, highlightthickness=0,
                                      background="#f4f4f4")
        self.cmap_preview.grid(row=1, column=0, sticky="ew", padx=4, pady=(gap, 0))
        self.cmap_preview.grid_remove()
        self.random_button = ttk.Button(self.colormap_alone, text="Random colors...",
                                        command=self._on_random_colors)
        self.random_button.grid(row=2, column=0, sticky="w", padx=4, pady=(gap, 0))
        self.random_button.grid_remove()
        self._preview_img: Optional[tk.PhotoImage] = None
        self._preview_big: Optional[tk.PhotoImage] = None
        self.cmap_preview.bind("<Configure>", lambda e: self._rescale_preview(int(e.width)))
        self._preview_name: Optional[str] = None
        self._preview_revision = -1  # colormaps.revision() of the drawn strip
        self._preview_colors: tuple = ()  # the layer's own label colors in the drawn strip
        self.colormap_card = ColormapCard(holder, callbacks=callbacks, on_changed=self._after_change,
                                          on_save=self.save_selected_color_bar,
                                          on_resized=lambda: self.after_idle(self._hold_card_height))
        self.colormap_card.grid(row=1, column=0, sticky="ew")
        self.colormap_card.grid_remove()
        self.after_idle(self._hold_card_height)

    def _fit_colormap_name(self) -> None:
        label = self.colormap_layer_label
        name, marks = self._colormap_name
        room = int(label.winfo_width()) - 8
        whole = text = f"Layer: {name}{marks}" if name else ""
        if name and room > 1:
            text = fit_name("Layer: ", name, marks, style_font(label, "TLabel", "TkDefaultFont"), room)
        self.colormap_name_tip.text = name + marks if text != whole else ""
        label.configure(text=text)

    def _hold_card_height(self) -> None:
        """The section keeps the card's height while a line stands in for it: nothing below jumps."""
        try:
            self.colormap_holder.rowconfigure(1, minsize=self.colormap_card.winfo_reqheight())
        except tk.TclError:
            pass

    def _on_random_colors(self) -> None:
        row = self._row(self._selected)
        if row is not None and row["kind"] == "label":
            self.colormap_card.open_editor(layer_id=row["id"])

    def _no_maps_reason(self, row: Optional[dict]) -> str:
        if not self._rows:
            return "No scan is open."
        if row is None:
            return "No layer is selected."
        return {
            "label": "Label layer: uses its label table.",
            "rgb": "RGB layer: it has its own colors.",
            "underlay": "Underlay: no signed colormaps.",
        }.get(row["kind"], "No colormaps for this layer now.")

    def _icon_button(self, parent: tk.Misc, name: str, tip: str, command) -> ttk.Button:
        normal, disabled = self._icons[name]
        # The text is the action name (findable by text); compound="image" shows only the icon.
        btn = ttk.Button(
            parent, text=tip, image=(normal, "disabled", disabled), compound="image", command=command, width=2
        )
        Tooltip(btn, tip)
        return btn

    def _fit_button_row(self, width: int) -> None:
        """Narrow sides of the icon buttons only while a row of ``width`` pixels is short of room.

        The room is compared with what the usual widths ask for, so the two states cannot take turns."""
        if width <= 1:
            return
        if not self._row_narrow:
            gaps = _ICON_GAP * (len(self._icon_row) - 1)
            self._row_need = gaps + sum(b.winfo_reqwidth() for b in (self.register_button, *self._icon_row))
        narrow = width < self._row_need + _ROW_SPARE
        if narrow != self._row_narrow:
            self._row_narrow = narrow
            for btn in self._icon_row:
                btn.configure(style="LayerIcon.TButton" if narrow else "TButton")

    def _wrap_source_label(self, event: tk.Event) -> None:
        """Wrap at the label's own width (the height follows, the width does not: no layout loop)."""
        if event.width > 1:
            self.cmap_source_label.configure(wraplength=event.width)

    # ----- the Add (+) menu -----

    def _scan_options(self) -> list:
        getter = getattr(self._callbacks, "underlay_options", None)
        try:
            return list(getter()) if callable(getter) else []
        except Exception:
            return []

    def build_add_menu(self) -> tk.Menu:
        """The Add menu: New label layer; Label layer > (NIfTI file...); Underlay and Image layer > (scans,
        NIfTI file...)."""
        menu = tk.Menu(self, tearoff=0)
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        can_new = bool((getter() if callable(getter) else {}).get("can_new"))
        menu.add_command(label="New label layer", command=self.new_layer, state="normal" if can_new else "disabled")
        scans = self._scan_options()
        under = tk.Menu(menu, tearoff=0)
        image = tk.Menu(menu, tearoff=0)
        for opt in scans:
            under.add_command(label=opt["label"], command=lambda o=opt: self.add_underlay_scan(o))
            image.add_command(label=opt["label"], command=lambda o=opt: self.add_image_scan(o))
        if scans:
            under.add_separator()
            image.add_separator()
        under.add_command(label="NIfTI file...", command=self.add_underlay_nifti)
        image.add_command(label="NIfTI file...", command=self.add_image_nifti)
        label = tk.Menu(menu, tearoff=0)
        label.add_command(label="NIfTI file...", command=self.add_label_nifti)
        menu.add_cascade(label="Label layer", menu=label)
        menu.add_cascade(label="Underlay", menu=under)
        menu.add_cascade(label="Image layer", menu=image)
        self.add_menu = menu
        return menu

    def build_layer_menu(self, layer_id: str) -> tk.Menu:
        """The menu of one layer row: registration and its files; the underlay's row can be removed first.

        What a row cannot do is off, with why."""
        if self.layer_menu is not None:
            self.layer_menu.destroy()
        menu = self.layer_menu = tk.Menu(self, tearoff=0)
        if layer_id == UNDERLAY_ROW_ID:
            menu.add_command(label="Remove underlay", command=lambda: self._delete_layer(layer_id))
            menu.add_separator()
        reason, off = self._register_reasons(layer_id)
        register = "Register to the scan..."
        menu.add_command(
            label=register if off is None else f"{register} ({off})", state="normal" if off is None else "disabled",
            command=lambda: self._registration_call("enter_registration", layer_id))
        state = "normal" if reason is None else "disabled"
        moved = reason is None and self._callbacks.layer_transform(layer_id) is not None
        menu.add_separator()
        menu.add_command(label="Save transform...", state=state,
                         command=lambda: ask_save_transform(self, self._callbacks, layer_id))
        menu.add_command(label="Load transform...", state=state,
                         command=lambda: ask_load_transform(self, self._callbacks, layer_id))
        menu.add_command(label="Save layer on the scan's grid...", state=state,
                         command=lambda: ask_save_on_grid(self, self._callbacks, layer_id))
        menu.add_command(label="Clear transform", state="normal" if moved else "disabled",
                         command=lambda: self._registration_call("set_layer_transform", layer_id, None))
        return menu

    def _register_reasons(self, layer_id: Optional[str]) -> tuple:
        """``(why the layer cannot be registered, why Register is off for it)``; None where nothing stands against it.

        The menu entry and the Register... button both ask here."""
        refusal = getattr(self._callbacks, "registration_refusal", None)
        reason = refusal(layer_id) if callable(refusal) else "not available"
        busy = getattr(self._callbacks, "registration_layer", None)
        if callable(busy) and busy() is not None:
            return reason, "registration is on: Apply or Cancel first"
        return reason, reason

    def _start_registration(self) -> None:
        if self._selected is not None:
            self._registration_call("enter_registration", self._selected)

    def _refresh_register(self) -> None:
        reason, off = self._register_reasons(self._selected)
        if off is None:
            tip = "Move, turn and stretch this layer by hand to fit it to the scan"
        elif off != reason or not callable(getattr(self._callbacks, "registration_refusal", None)):
            tip = off  # a registration is on, or there is no registration here
        elif self._selected is None:
            tip = "Select an added image or label layer first"
        else:
            tip = f"{off}; add an image or label layer with + and select it"
        self.register_button.configure(state="normal" if off is None else "disabled")
        self.register_tip.text = tip

    def _registration_call(self, name: str, *args) -> None:
        try:
            self._call(name, *args)
        except ValueError as exc:
            messagebox.showerror("Registration", str(exc), parent=self)
        self._after_change()

    def _on_layer_menu(self, event: tk.Event) -> Optional[str]:
        layer_id = self.tree.identify_row(event.y)
        if not layer_id:
            return None
        menu = self.build_layer_menu(layer_id)
        post_menu(menu, at=(event.x_root, event.y_root), temporary=True)
        return "break"

    def _post_add_menu(self) -> None:
        post_menu(self.build_add_menu(), button=self.new_button, temporary=True)

    def add_underlay_scan(self, option: dict) -> None:
        """Choose a scan as the underlay (one at most: choosing again replaces it)."""
        handler = getattr(self._callbacks, "on_viewer_underlay_select", None)
        if callable(handler):
            handler(option["label"])
        self._after_change()

    def add_image_scan(self, option: dict) -> None:
        self._call("on_viewer_layer_add_scan", int(option["scan_id"]), int(option["reco_id"]))
        self._after_change()

    def _ask_nifti(self, title: str) -> str:
        return str(filedialog.askopenfilename(parent=self, title=title, filetypes=_NIFTI_TYPES) or "")

    def add_underlay_nifti(self, path: Optional[str] = None) -> None:
        path = path or self._ask_nifti("Underlay (NIfTI)")
        if not path:
            return
        self._call("on_viewer_underlay_nifti", path)
        self._after_change()

    def add_image_nifti(self, path: Optional[str] = None) -> None:
        path = path or self._ask_nifti("Image layer (NIfTI)")
        if not path:
            return
        self._call("on_viewer_layer_add_nifti", path)
        self._after_change()

    def add_label_nifti(self, path: Optional[str] = None) -> None:
        path = path or self._ask_nifti("Label layer (NIfTI)")
        if not path:
            return
        self._call("on_viewer_layer_add_label_nifti", path)
        self._after_change()

    # ----- state -----

    @property
    def selected_layer(self) -> Optional[str]:
        return self._selected

    @staticmethod
    def _marks(row: dict) -> str:
        base = _BASE_MARK if row["base"] else ""
        return base + _MARK_3D if row.get("in3d") else base  # the cube mark: this layer is drawn in 3D

    @classmethod
    def _display_name(cls, row: dict) -> str:
        return f"{row['name']}{cls._marks(row)}"

    def _cut_names(self, font, room: int) -> list:
        """The text of every row's name for ``room`` px, the first that fits: the whole name; the name part cut
        in its middle before the marks, down to the dots alone; the marks alone; the last mark alone. Names that
        differ are cut so that they can be told apart."""
        summed = SummedFont(font)
        texts: list = [""] * len(self._rows)
        places, names, widths, suffixes = [], [], [], []
        for i, row in enumerate(self._rows):
            marks = self._marks(row)
            left = room - summed.measure(marks)
            full = self._display_name(row)
            if not marks or summed.measure("...") <= left or summed.measure(full) <= room:
                places.append(i)
                names.append(str(row["name"]))
                widths.append(left)
                suffixes.append(marks)
            elif summed.measure(marks.lstrip()) <= room:
                texts[i] = marks.lstrip()
            else:
                texts[i] = (_MARK_3D if row.get("in3d") else marks).lstrip()
        for i, text in zip(places, middle_ellipsize_all(names, font, widths, suffixes)):
            texts[i] = text
        return texts

    def _cut_texts(self, font, name_room: int, value_room: int) -> tuple:
        """The cut names of all rows and the cut label values (None for another row). The names are kept until
        a name, a mark, the font or the room changes, and each label value by its text, the font and the room:
        a value that changes at a move of the crosshair cuts no name again."""
        drawn = font_key(font)
        names_key = (drawn, name_room, tuple((str(row["name"]), self._marks(row)) for row in self._rows))
        if self._cut_cache is None or self._cut_cache[0] != names_key:
            self._cut_cache = (names_key, self._cut_names(font, name_room))
        kept, values = {}, []
        for row in self._rows:
            if row["kind"] != "label":
                values.append(None)
                continue
            key = (str(row.get("value", "")), drawn, value_room)
            cut = self._value_cuts.get(key)
            if cut is None:
                cut = ellipsize(key[0], font, value_room)
            kept[key] = cut
            values.append(cut)
        self._value_cuts = kept  # only what is shown now
        return self._cut_cache[1], values

    def _row(self, layer_id: Optional[str]) -> Optional[dict]:
        for row in self._rows:
            if row["id"] == layer_id:
                return row
        return None

    def refresh(self) -> None:
        """Rebuild the list from the controller; keeps the selection and any typed range."""
        getter = getattr(self._callbacks, "viewer_layer_rows", None)
        rows = list(getter()) if callable(getter) else []
        sel_getter = getattr(self._callbacks, "viewer_selected_layer", None)
        ctrl_sel = sel_getter() if callable(sel_getter) else None
        ids = [r["id"] for r in rows]
        if ctrl_sel is not None and ctrl_sel in ids:
            self._selected = ctrl_sel  # the paint target (new layer, API, Python) wins
        elif self._selected not in ids:
            self._selected = None
        else:
            chosen = next(r for r in rows if r["id"] == self._selected)
            if chosen["kind"] == "label" and chosen["editable"]:
                self._selected = None  # the paint target was cleared elsewhere
        self._rows = rows
        self._sync_open_labels()
        if self.rows_sink is not None:
            self.rows_sink(rows)
        self._busy = True
        try:
            self.tree.delete(*self.tree.get_children())
            for row in rows:
                name = self._display_name(row)
                self.tree.insert(
                    "", tk.END, iid=row["id"], text="",
                    image=self.img_base if row["base"] else (self.img_on if row["visible"] else self.img_off),
                    values=(name, row["kind"], row.get("value", "")),
                )
            self._fit_value_column()
            self._refit()
            if self._selected is not None:
                self.tree.selection_set(self._selected)
                self.tree.see(self._selected)
        finally:
            self._busy = False
        self._refresh_buttons()
        self._refresh_style()
        self._refresh_3d()
        row = self._row(self._selected)
        if row is not None and row.get("moved") and row["kind"] == "label":
            self.moved_note.grid(row=3, column=0, sticky="ew")
        else:
            self.moved_note.grid_remove()

    def _refit(self) -> None:
        """The Kind column for the rows and the tree's width, then the texts cut for their columns."""
        try:
            self._fit_kind_column()
        except tk.TclError:
            return  # the box was closed before the idle call ran
        self._show_values()

    def _fit_kind_column(self) -> None:
        """Every kind is shown whole. The column is wide enough for any kind; where the Name column would then
        have no room for "..." and a row's marks, only as wide as the kinds in the list. Name takes the room."""
        font = style_font(self.tree, "Treeview", "TkDefaultFont")
        head = style_font(self.tree, "Treeview.Heading", "TkHeadingFont")
        value = int(self.tree.column("value", "width"))
        shown = int(self.tree.winfo_width())

        def need(kinds) -> int:
            return max([head.measure("Kind"), *(font.measure(kind) for kind in kinds)]) + CELL_PAD

        def name_width(kind: int) -> int:
            if shown > 1:
                return shown - int(self.tree.column("#0", "width")) - kind - value - 2
            return _NAME_WIDTH - (kind - _KIND_WIDTH) - (value - _VALUE_WIDTH)

        width = need(_KINDS)
        marked = [font.measure("..." + self._marks(row)) + CELL_PAD for row in self._rows if self._marks(row)]
        if marked and name_width(width) < max(marked):
            width = need(row["kind"] for row in self._rows)
        if width == self._kind_width:
            return
        self._kind_width = width
        self.tree.column("kind", width=width, minwidth=width)
        self.tree.column("name", width=max(name_width(width), _NAME_MIN))

    # ----- the Value column -----

    def _fit_value_column(self) -> None:
        """Wide enough that no number is cut; the Name column gives the room."""
        font = style_font(self.tree, "Treeview", "TkDefaultFont")
        numbers = [str(row.get("value", "")) for row in self._rows if row["kind"] != "label"]
        width = max(_VALUE_WIDTH, max(font.measure(t) for t in (_WIDEST_NUMBER, *numbers)) + CELL_PAD + 4)
        if width <= int(self.tree.column("value", "width")):  # a column dragged wider stays
            return
        self.tree.column("value", width=width, minwidth=width)
        shown = int(self.tree.winfo_width())
        if shown > 1:
            name = shown - int(self.tree.column("#0", "width")) - self._kind_width - width - 2
        else:
            name = _NAME_WIDTH - (self._kind_width - _KIND_WIDTH) - (width - _VALUE_WIDTH)
        self.tree.column("name", width=max(name, _NAME_MIN))

    def _show_values(self) -> None:
        """A layer name too long for its column is cut in its middle, a label name ends in "..."."""
        try:
            font = style_font(self.tree, "Treeview", "TkDefaultFont")
            name_room = int(self.tree.column("name", "width")) - CELL_PAD
            value_room = int(self.tree.column("value", "width")) - CELL_PAD
            for row, name, value in zip(self._rows, *self._cut_texts(font, name_room, value_room)):
                if not self.tree.exists(row["id"]):
                    continue
                self.tree.set(row["id"], "name", name)
                if value is not None:
                    self.tree.set(row["id"], "value", value)
        except tk.TclError:
            pass  # the box was closed before the idle call ran

    def cut_name_at(self, x: int, y: int) -> str:
        """The whole name of the Name cell at (x, y) when it is shown cut, else an empty string."""
        iid = self.tree.identify_row(y)
        row = self._row(iid)
        if row is None or self.tree.identify_column(x) != "#1":
            return ""
        full = self._display_name(row)
        return full if str(self.tree.set(iid, "name")) != full else ""

    # ----- 3D options -----

    def _refresh_3d(self) -> None:
        row = self._row(self._selected)
        choices = tuple(row.get("choices3d", ())) if row is not None else ()
        if row is None or not choices:
            self.row3d.grid_remove()
            self.curve_frame.grid_remove()
            return
        mode = row.get("mode3d", r3d.OFF)
        self.row3d.grid()
        self.mode3d_combo.configure(state="readonly", values=choices)
        self.mode3d_var.set(mode)
        surface = mode in ("Surface", "Surfaces")
        if surface:
            self.glass_check.grid()
            self.glass_var.set(bool(row.get("glass3d")))
        else:
            self.glass_check.grid_remove()
        if mode == "Surfaces":
            self.labels_button.grid()
        else:
            self.labels_button.grid_remove()
        if mode == "Composite":
            self.curve_frame.grid()
            self.curve.set_points(row.get("tf3d") or r3d.TF_PRESETS["Linear"])
            for name, pts in r3d.TF_PRESETS.items():
                if tuple(tuple(p) for p in pts) == tuple(tuple(p) for p in self.curve.points):
                    self.tf_preset_var.set(name)
                    break
        else:
            self.curve_frame.grid_remove()

    def _set_3d(self, **fields) -> None:
        row = self._row(self._selected)
        if row is None:
            return
        try:
            self._call("on_viewer_layer_3d", row["id"], **fields)
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self._after_change()

    def _on_mode3d(self) -> None:
        self._set_3d(mode=self.mode3d_var.get())

    def _on_glass(self) -> None:
        self._set_3d(glass=bool(self.glass_var.get()))

    def _on_curve_change(self, points) -> None:
        self._set_3d(tf=[tuple(p) for p in points])

    def _on_tf_preset(self) -> None:
        name = self.tf_preset_var.get()
        if name in r3d.TF_PRESETS:
            self._set_3d(tf=[tuple(p) for p in r3d.TF_PRESETS[name]])

    def _sync_open_labels(self) -> None:
        """Refresh only an open checklist, including when another row is selected."""
        win = self._labels_win
        if win is None or self._labels_owner is None:
            return
        if not win.winfo_exists():
            self._labels_win = None
            self._labels_owner = None
            return
        layer_id, owner = self._labels_owner
        row = self._row(layer_id)
        if row is None or row.get("_owner3d") != owner:
            self._labels_win = None
            self._labels_owner = None
            win.destroy()
            return
        if row["name"] != self._labels_name:
            self._labels_name = row["name"]
            win.title(f"3D labels: {row['name']}")
        items = self._callbacks.viewer_3d_label_choices(layer_id)
        present = {value for value, _ in items}
        selected = row.get("labels3d")
        checked = present if selected is None else present.intersection(selected)
        if items != win._items or checked != win._checked:
            # Refill the existing tree so the search text and window position survive.
            win._items = items
            win._checked = checked
            win._fill()

    def open_labels(self) -> Optional[LabelChecklist]:
        """The "Labels..." checklist of the selected atlas layer (All / None / search)."""
        row = self._row(self._selected)
        getter = getattr(self._callbacks, "viewer_3d_label_choices", None)
        if row is None or not callable(getter):
            return None
        if self._labels_win is not None:
            try:
                self._labels_win.destroy()
            except Exception:
                pass
        layer_id = row["id"]
        owner = row.get("_owner3d")
        items = getter(layer_id)
        selected = row.get("labels3d")
        if selected is not None:
            selected = [v for v, _ in items if v in selected]

        def change(values):
            if self._labels_win is not win or not win.winfo_exists():
                return
            # A queued click can arrive before the refresh that closes a removed layer's popup.
            current = next((r for r in self._callbacks.viewer_layer_rows() if r["id"] == layer_id), None)
            if current is not None and current.get("_owner3d") == owner:
                self._labels_changed(layer_id, values)

        self._labels_owner = (layer_id, owner)
        self._labels_name = row["name"]
        win = self._labels_win = LabelChecklist(
            self, items, selected, change, title=f"3D labels: {row['name']}",
        )
        return self._labels_win

    def _labels_changed(self, layer_id: str, selected) -> None:
        try:
            self._call("on_viewer_layer_3d", layer_id, labels=selected)
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        if self._on_changed is not None:
            self._on_changed()

    def _refresh_buttons(self) -> None:
        row = self._row(self._selected)
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        self.new_button.configure(state="normal")  # the Add menu always offers NIfTI files; entries check themselves
        self.up_button.configure(state="normal" if row and row["can_up"] else "disabled")
        self.down_button.configure(state="normal" if row and row["can_down"] else "disabled")
        self.delete_button.configure(state="normal" if row and row["can_delete"] else "disabled")
        self._refresh_register()

    def sync_states(self) -> None:
        """Put each field back to the chosen row after all controls of the panel were switched on."""
        self._refresh_style()
        self.colormap_card.sync_states()  # the negative row follows its switch

    def _refresh_opacity(self) -> None:
        row = self._row(self._selected)
        self._opacity_syncing = True
        try:
            if row is None or not row.get("can_opacity"):
                self.opacity_scale.state(["disabled"])
                self.opacity_var.set(100.0)
                self.opacity_text_var.set("")
                self.opacity_entry.configure(state="disabled")
                self._opacity_owner = None
                return
            self.opacity_scale.state(["!disabled"])
            self.opacity_entry.configure(state="normal")
            if self._opacity_pending is None:  # do not fight a value not yet applied
                pct = round(float(row["alpha"]) * 100.0)
                self.opacity_var.set(float(pct))
                if self._opacity_owner != row["id"] or not self._opacity_typing():
                    # another layer always gets its own value; a redraw of the same layer does not
                    # overwrite what the user is typing
                    self.opacity_text_var.set(f"{pct} %")
                self._opacity_owner = row["id"]
        finally:
            self._opacity_syncing = False

    def _opacity_typing(self) -> bool:
        try:
            return self.focus_get() is self.opacity_entry
        except (KeyError, tk.TclError):
            return False

    def _on_opacity_entry(self, _event: Optional[tk.Event] = None) -> None:
        """Return or focus out in the Opacity field: "80", "80 %" or "80%" (0 to 100) is applied as the
        slider does; anything else puts the present value back. It applies to the layer the text belongs to."""
        self._apply_opacity_text(self._opacity_owner)

    def _apply_opacity_text(self, layer_id: Optional[str]) -> None:
        row = self._row(layer_id) if layer_id is not None else None
        if row is None or not row.get("can_opacity"):
            return
        present = int(round(float(self.opacity_var.get())))
        match = re.fullmatch(r"\s*(\d+(?:\.\d*)?)\s*%?\s*", str(self.opacity_text_var.get()))
        if match is None:
            self.opacity_text_var.set(f"{present} %")
            return
        pct = int(round(min(max(float(match.group(1)), 0.0), 100.0)))
        self.opacity_text_var.set(f"{pct} %")
        if pct == present and self._opacity_pending is None:
            return
        self._opacity_syncing = True  # the slider follows; its own callback must not apply a second time
        try:
            self.opacity_var.set(float(pct))
        finally:
            self._opacity_syncing = False
        self._opacity_pending = (row["id"], pct / 100.0)
        self._end_opacity_drag()

    def _on_opacity_move(self) -> None:
        if self._opacity_syncing:
            return
        row = self._row(self._selected)
        if row is None or not row.get("can_opacity"):
            return
        pct = int(round(float(self.opacity_var.get())))
        self.opacity_text_var.set(f"{pct} %")
        self._opacity_pending = (row["id"], pct / 100.0)
        if self._opacity_job is None:  # throttle: one redraw per ~40 ms while dragging
            self._flush_opacity()
            self._opacity_job = self.after(40, self._opacity_tick)

    def _opacity_tick(self) -> None:
        self._opacity_job = None
        if self._opacity_pending is not None:
            self._flush_opacity()
            self._opacity_job = self.after(40, self._opacity_tick)

    def _end_opacity_drag(self, _event: Optional[tk.Event] = None) -> None:
        if self._opacity_job is not None:
            try:
                self.after_cancel(self._opacity_job)
            except Exception:
                pass
            self._opacity_job = None
        self._flush_opacity()

    def _flush_opacity(self) -> None:
        pending, self._opacity_pending = self._opacity_pending, None
        if pending is None:
            return
        try:
            if callable(getattr(self._callbacks, "on_viewer_style_change", None)):
                self._call("on_viewer_style_change", pending[0], alpha=pending[1])
            else:
                self._call("on_viewer_layer_alpha", pending[0], pending[1])
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self._after_change()

    def open_card_for_measure(self) -> list:
        """Show the card, as with an image layer selected, so that the side panel can count its width.
        Returns the widgets that were hidden; the caller hides them again."""
        hidden = [] if self.colormap_card.winfo_manager() else [self.colormap_card]
        for widget in hidden:
            widget.grid()
        return hidden

    def _refresh_card(self) -> None:
        """The Colormap section and the color bar of the selected row (the bar falls back to the base row)."""
        row = self._row(self._selected)
        info = self._card_query("viewer_colormap_info", row)
        self._colormap_name = ("none", "") if row is None else (str(row["name"]), self._marks(row))
        self._fit_colormap_name()
        self._hold_card_height()
        if info is None:
            self.colormap_card.grid_remove()
            self.colormap_reason.configure(text=self._no_maps_reason(row))
            self.colormap_alone.grid()
        else:
            self.colormap_alone.grid_remove()
            self.colormap_card.grid()
        usable = callable(getattr(self._callbacks, "on_viewer_apply_label_colors", None))
        if usable and self._card_query("viewer_has_label_table", row):
            self.random_button.grid()
        else:
            self.random_button.grid_remove()
        signed = bool(info and info["negative"])  # the Layer box then holds the positive side
        self.cmap_title.configure(text="Colormap (+)" if signed else "Colormap")
        self.range_title.configure(text="Range (+)" if signed else "Range")
        enabled = getattr(self._callbacks, "viewer_colorbar_enabled", None)
        self.colormap_card.show(info, bool(enabled()) if callable(enabled) else False)
        self.after_idle(self._hold_card_height)  # after the card's rows are laid out again
        if self.colorbar_sink is not None:
            target = row if row is not None else next((r for r in self._rows if r["base"]), None)
            self._bar_row = target
            self.colorbar_sink(self._card_query("viewer_colorbar_data", target))

    def save_selected_color_bar(self) -> None:
        """"Save color bar..." of the Colormap section: the bar of the selected row."""
        self._save_color_bar(self._row(self._selected))

    def save_shown_color_bar(self) -> None:
        """The icon at the bar on the main window: the row that bar belongs to."""
        self._save_color_bar(self._bar_row)

    def _save_color_bar(self, row: Optional[dict]) -> None:
        if row is None or self._card_query("viewer_colormap_info", row) is None:
            return
        row_id = row["id"]

        def spec() -> Optional[dict]:
            try:
                info = self._card_query("viewer_colormap_info", {"id": row_id})
            except KeyError:  # the layer was removed
                return None
            return None if info is None else {k: info[k] for k in ("cmap", "window", "negative", "neg_cmap",
                                                                  "neg_window")}

        size = None if self.colorbar_size_source is None else self.colorbar_size_source()
        open_save_window(self, spec_source=spec, layer=str(row["name"]), screen_size=size)

    def _card_query(self, name: str, row: Optional[dict]) -> Optional[dict]:
        getter = getattr(self._callbacks, name, None)
        if row is None or not callable(getter):
            return None
        try:
            return getter(row["id"])
        except ValueError:
            return None

    def _refresh_style(self) -> None:
        self._refresh_opacity()
        self._refresh_card()
        row = self._row(self._selected)
        if self._layer_title is not None:
            if row is None:
                self._layer_title.set("Layer")
            else:
                self._layer_title.set("Layer: ", str(row["name"]), self._marks(row))
        info = None
        if row is not None and row["can_style"]:
            getter = getattr(self._callbacks, "viewer_style_info", None)
            if callable(getter):
                try:
                    info = getter(row["id"])
                except ValueError:
                    info = None
            if info is None:  # a controller without the style info: the row's own fields
                info = {"cmap": row["cmap"], "window": row["window"], "used": row["window"], "range": None,
                        "source": None, "discrete": row["kind"] == "label", "cmaps": colormaps.all_names(),
                        "presets": tuple(WINDOW_PRESETS), "kind": row["kind"]}
        self._refresh_borders(row, info)
        self._refresh_threshold(row, info)
        if info is None:
            self._synced = None
            self._auto = None
            self.cmap_var.set("gray")
            self.preset_var.set(next(iter(WINDOW_PRESETS)))
            self.min_var.set("")
            self.max_var.set("")
            self.cmap_combo.configure(state="disabled")
            self.min_entry.configure(state="disabled")
            self.max_entry.configure(state="disabled")
            self.preset_combo.configure(state="disabled")
            self.auto_button.configure(state="disabled")
            self.histogram.set_enabled(False)
            self.histogram.set_data(None, 0.0, 1.0)
            self._hist_key = None
            self._sync_scope(None)
            self.cmap_source_label.grid_remove()
            self.lut_button.grid_remove()
            self.range_frame.grid()
            self.cmap_preview.grid_remove()
            self.error_var.set("")
            return
        self.cmap_preview.grid()  # seen only while the card is hidden
        label = info.get("source") is not None
        if label:  # a label layer follows its index table: no colormap combo, no range
            self.cmap_combo.grid_remove()
            self.source_var.set(str(info["source"]))
            self.source_tip.text = str(info["source"])
            self.cmap_source_label.grid()
            self.lut_button.grid()
            self.range_frame.grid_remove()
            self._draw_alone_preview("labels", info.get("label_colors"))
        else:
            self.cmap_source_label.grid_remove()
            self.lut_button.grid_remove()
            self.cmap_combo.grid()
            self.cmap_combo.configure(state="readonly", values=tuple(info["cmaps"]))
            if colormaps.is_discrete(info["cmap"]):
                self.range_frame.grid_remove()
            else:
                self.range_frame.grid()
            self._draw_alone_preview(str(info["cmap"]))
        self.min_entry.configure(state="normal")
        self.max_entry.configure(state="normal")
        self.preset_combo.configure(state="readonly")
        self.auto_button.configure(state="normal")
        self.histogram.set_enabled(True)
        self._sync_scope(info)
        used = info.get("used")
        key = (row["id"], info["cmap"], info["window"], used)
        if key != self._synced:  # do not overwrite what the user is typing on unrelated redraws
            window = info["window"]
            same = self._synced is not None and (self._synced[0], self._synced[2]) == (row["id"], window)
            self._synced = key
            self.cmap_var.set(info["cmap"])
            self._show_range(window, used, same)
            if window is None:
                self.preset_var.set(next(iter(WINDOW_PRESETS)))
            self.error_var.set("")
            if used is not None:
                self.histogram.set_window(used[0], used[1])
        if not label:
            self._refresh_histogram(row["id"], used, info.get("range"), bool(info.get("computing")))

    def _show_range(self, window, used, same: bool) -> None:
        """Min and Max show the range in use: the typed window, else the automatic one (gray).

        ``same``: the row and its window are as shown before (only the automatic range moved); a number
        the user is typing is then kept.
        """
        shown = window if window is not None else used
        texts = ("", "") if shown is None else (_fmt(shown[0]), _fmt(shown[1]))
        self._auto = (texts, (float(used[0]), float(used[1]))) if window is None and used is not None else None
        try:
            focus = self.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        typing = same and focus in (self.min_entry, self.max_entry)
        for var, text, before in zip((self.min_var, self.max_var), texts, self._typed):
            if not (typing and var.get() != before):
                var.set(text)
        self._typed = texts
        self._tint_range()

    def _tint_range(self) -> None:
        for index, (var, entry) in enumerate(((self.min_var, self.min_entry), (self.max_var, self.max_entry))):
            auto = self._auto is not None and var.get() == self._auto[0][index]
            entry.configure(foreground=_AUTO_GRAY if auto else "")

    def _sync_scope(self, info: Optional[dict]) -> None:
        usable = callable(getattr(self._callbacks, "on_viewer_style_scope", None))
        info = info or {}
        available = usable and bool(info.get("scope_available"))
        note = str(info.get("scope_note") or "")
        self.scope_var.set(str(info.get("scope") or "volume"))
        # Volume stays usable where only Scan is not (a note says why); neither without an image
        self.scope_volume.configure(state="normal" if available or (usable and note) else "disabled")
        self.scope_scan.configure(state="normal" if available else "disabled")
        self.scope_tip.text = f"{_SCOPE_SCAN_TIP} ({note})" if note else _SCOPE_SCAN_TIP

    def _on_scope(self) -> None:
        row = self._row(self._selected)
        if row is None:
            return
        try:
            self._call("on_viewer_style_scope", row["id"], self.scope_var.get())
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self._after_change()

    def _refresh_histogram(self, row_id: str, used, span, computing: bool = False) -> None:
        getter = getattr(self._callbacks, "viewer_style_histogram", None)
        data = None
        if callable(getter):
            try:
                data = getter(row_id)
            except ValueError:
                data = None
        if data is None:
            self.histogram.set_data(None, *(span if span is not None else (0.0, 1.0)))
            if computing:
                self.histogram.set_message("computing...")
            self._hist_key = None
        else:
            lo, hi = data["lo"], data["hi"]
            bins = (lo, hi)
            if span is not None:
                lo, hi = min(lo, span[0]), max(hi, span[1])
            if self._hist_key is None or self._hist_key[0] is not data or self._hist_key[1:] != (lo, hi):
                self._hist_key = (data, lo, hi)
                self.histogram.set_data(data["counts"], lo, hi, bins)
        if used is not None:
            self.histogram.set_window(used[0], used[1])

    def _draw_alone_preview(self, name: str, label_colors: Optional[list] = None) -> None:
        """The strip in the Colormap section, for a row whose card (with its own strip) is hidden."""
        if not self.colormap_card.winfo_manager():
            self._draw_preview(name, label_colors)

    def _draw_preview(self, name: str, label_colors: Optional[list] = None) -> None:
        """The strip of a colormap; for "labels" the layer's own colors when it has them."""
        own = tuple(tuple(int(c) for c in rgb) for rgb in label_colors or ())
        revision = colormaps.revision()  # a saved map may change under the same name
        key = (name, revision, own)
        if (self._preview_name, self._preview_revision, self._preview_colors) == key and self._preview_img is not None:
            return
        n = max(128, len(own))
        listed = colormaps.label_list(name)
        if listed is not None:  # N colors in index order, each at least one pixel wide
            own, n = tuple(tuple(int(c) for c in rgb) for rgb in listed), max(128, len(listed))
        if name == LABELS_CMAP or listed is not None:
            table = own or label_color_table(13)[1:]
            cols = [tuple(int(c) for c in table[min(i * len(table) // n, len(table) - 1)]) for i in range(n)]
        else:
            lut = colormap_table(name)
            cols = []
            for i in range(n):
                px = [int(c) for c in lut[min(i * 256 // n, 255)]]
                if len(px) == 4:  # transparent parts over a checker
                    under = 255 if (i // 5) % 2 == 0 else 190
                    px = [(c * px[3] + under * (255 - px[3])) // 255 for c in px[:3]]
                cols.append(tuple(px))
        img = tk.PhotoImage(master=self, width=n, height=10)
        img.put("{" + " ".join("#%02x%02x%02x" % c for c in cols) + "}", to=(0, 0, n, 10))
        self._preview_img = img
        self._preview_name = name
        self._preview_revision = revision
        self._preview_colors = key[2]
        self._rescale_preview(int(self.cmap_preview.winfo_width()))

    def _rescale_preview(self, width: int) -> None:
        img = self._preview_img
        if img is None:
            return
        factor = max(width // max(img.width(), 1), 1) if width > 1 else 1
        self.cmap_preview.delete("all")
        self._preview_big = img.zoom(factor, 1) if factor > 1 else img
        self.cmap_preview.create_image(0, 0, anchor="nw", image=self._preview_big)

    # ----- user actions -----

    def _call(self, name: str, *args, **kwargs):
        handler = getattr(self._callbacks, name, None)
        if not callable(handler):
            return None
        return handler(*args, **kwargs)

    def _after_change(self) -> None:
        self.refresh()
        if self._on_changed is not None:
            self._on_changed()

    def _on_select(self, _event: Optional[tk.Event] = None) -> None:
        if self._busy:
            return
        chosen = self.tree.selection()
        layer_id = chosen[0] if chosen else None
        if layer_id == self._selected:
            return  # the echo of a refresh
        self._choose(layer_id)

    def select_row(self, layer_id: str) -> None:
        """Select the row of ``layer_id``, as a click on it does."""
        if self._row(layer_id) is not None:
            self._choose(layer_id)

    def select_base(self) -> None:
        """Select the scan's row, as a click on it does."""
        self._choose(next((r["id"] for r in self._rows if r["base"]), None))

    def _choose(self, layer_id: Optional[str]) -> None:
        self._end_opacity_drag()  # a pending value goes to the OLD layer
        self._apply_opacity_text(self._opacity_owner)  # so does a typed value, if the old layer still exists
        self._opacity_owner = None  # the field is filled for the new layer
        self._apply_threshold_text()
        self._selected = layer_id
        self._call("on_viewer_layer_select", layer_id)
        self._after_change()

    def _on_click(self, event: tk.Event) -> None:
        layer_id = self.tree.identify_row(event.y)
        row = self._row(layer_id)
        if row is None:
            return
        if self._in_box_cell(event):
            if not row["base"]:
                self.toggle_visible(layer_id)
            return
        # Draw on can change without moving the highlight. Only a deliberate
        # name click should repeat the selection that _on_select filters out.
        drawable = row["base"] or (layer_id == UNDERLAY_ROW_ID and row["visible"])
        if (drawable and layer_id == self._selected and self.tree.identify_column(event.x) == "#1"
                and self.tree.identify_region(event.x, event.y) == "cell"):
            self._choose(layer_id)

    def _in_box_cell(self, event: tk.Event) -> bool:
        return self.tree.identify_region(event.x, event.y) in ("tree", "cell") and self.tree.identify_column(event.x) == "#0"

    def _on_motion(self, event: tk.Event) -> None:
        over_base = False
        if self._in_box_cell(event):
            row = self._row(self.tree.identify_row(event.y))
            over_base = row is not None and bool(row["base"])
        if not over_base:
            self._hide_base_tip()
            return
        if self._base_tip is None and self._base_tip_job is None:
            x, y = event.x_root + 12, event.y_root + 16
            self._base_tip_job = self.after(500, lambda: self._show_base_tip(x, y))

    def _show_base_tip(self, x: int, y: int) -> None:
        self._base_tip_job = None
        if self._base_tip is not None:
            return
        try:
            tip = tk.Toplevel(self)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tk.Label(tip, text=_BASE_TIP, background="#ffffe0", relief="solid", borderwidth=1, padx=3, pady=1).pack()
            self._base_tip = tip
        except tk.TclError:
            self._base_tip = None

    def _hide_base_tip(self, _event: object = None) -> None:
        if self._base_tip_job is not None:
            try:
                self.after_cancel(self._base_tip_job)
            except tk.TclError:
                pass
            self._base_tip_job = None
        if self._base_tip is not None:
            try:
                self._base_tip.destroy()
            except tk.TclError:
                pass
            self._base_tip = None

    def toggle_visible(self, layer_id: str) -> None:
        row = self._row(layer_id)
        if row is None:
            return
        self._call("on_viewer_layer_visible", layer_id, not row["visible"])
        self._after_change()

    def new_layer(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_new_layer", None)
        if not callable(handler):
            return
        try:
            handler()
        except ValueError as exc:
            messagebox.showerror("New label layer", str(exc), parent=self)
        self._after_change()

    def move(self, direction: str) -> None:
        if self._selected is None:
            return
        try:
            self._call("on_viewer_layer_move", self._selected, direction)
        except ValueError as exc:
            messagebox.showerror("Layers", str(exc), parent=self)
        self._after_change()

    def delete(self) -> None:
        if self._selected is not None:
            self._delete_layer(self._selected)

    def _delete_layer(self, layer_id: str) -> None:
        try:
            self._call("on_viewer_layer_delete", layer_id)
        except ValueError as exc:
            messagebox.showerror("Layers", str(exc), parent=self)
        self._after_change()

    def _style_row(self) -> Optional[dict]:
        row = self._row(self._selected)
        return row if row is not None and row["can_style"] else None

    def _apply(self, **fields) -> bool:
        """Send style fields of the selected row at once; an error is shown and nothing changes."""
        row = self._style_row()
        if row is None:
            return False
        try:
            if callable(getattr(self._callbacks, "on_viewer_style_change", None)):
                self._call("on_viewer_style_change", row["id"], **fields)
            else:  # an older controller: colormap and window through the layer callback
                self._call("on_viewer_layer_style", row["id"], fields.get("cmap", row["cmap"]),
                           fields.get("window", row["window"]))
        except ValueError as exc:
            self.error_var.set(str(exc))
            return False
        self.error_var.set("")
        self._after_change()
        return True

    def _on_cmap_selected(self) -> None:
        """A picked map is kept on either background; marked first, as the change redraws at once."""
        row = self._style_row()
        if row is None:
            return
        name = str(self.cmap_var.get())  # read before marking: nothing may resync the combo in between
        self._call("on_viewer_cmap_chosen", row["id"])
        self._apply(cmap=name)

    def _on_preset_selected(self) -> None:
        row = self._style_row()
        if row is None:
            return
        try:
            self._call("on_viewer_style_preset", row["id"], str(self.preset_var.get()))
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self.error_var.set("")
        self._synced = None
        self._after_change()

    def _on_auto(self) -> None:
        self.preset_var.set(next(iter(WINDOW_PRESETS)))
        self._synced = None  # the fields show the automatic values again
        self._apply(window=None)

    def _on_hist_change(self, vmin: float, vmax: float) -> None:
        if self._apply(window=(vmin, vmax)):
            self._typed = (self.min_var.get(), self.max_var.get())

    def _on_entry_focus_out(self) -> None:
        if (self.min_var.get(), self.max_var.get()) != self._typed:
            self.apply_style()

    def import_lut(self) -> None:
        """Choose a color table file for the selected label layer (ITK-SNAP, FreeSurfer, dseg.tsv, .ctbl)."""
        row = self._row(self._selected)
        if row is None or row["kind"] != "label":
            return
        path = filedialog.askopenfilename(
            parent=self, title="Color table",
            filetypes=[("Color tables", "*.txt *.tsv *.ctbl *.json *.lut"), ("All files", "*")],
        )
        if not path:
            return
        try:
            self._call("on_viewer_layer_lut_import", row["id"], path)
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self.error_var.set("")
        self._after_change()

    def apply_style(self) -> None:
        """Send the colormap and range; empty or untouched automatic Min and Max mean the automatic window."""
        row = self._style_row()
        if row is None:
            return
        lo_text, hi_text = self.min_var.get().strip(), self.max_var.get().strip()
        auto = self._auto if self._synced is not None and self._synced[0] == row["id"] else None
        window = None  # both empty, or both as the automatic range shows them: Auto stays
        if (lo_text or hi_text) and (auto is None or (lo_text, hi_text) != auto[0]):
            try:
                # a field left as Auto filled it keeps the exact value, not its shortened text
                lo, hi = (auto[1][i] if auto is not None and text == auto[0][i] else float(text)
                          for i, text in enumerate((lo_text, hi_text)))
            except ValueError:
                self.error_var.set(f"Min and Max: got {lo_text!r} and {hi_text!r}, expected two numbers or both empty")
                return
            if not lo < hi:
                self.error_var.set(f"Min and Max: got {lo_text!r} and {hi_text!r}, expected Min < Max")
                return
            window = (lo, hi)
        fields = {"window": window}
        if row["kind"] != "label":
            fields["cmap"] = str(self.cmap_var.get())
        self._typed = (self.min_var.get(), self.max_var.get())
        if window is None:
            self._synced = None  # filled again with the automatic range
        self._apply(**fields)
