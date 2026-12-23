"""The "Layers" box of the Viewer tab's top row.

Lists the layers in draw order (top row is drawn last, the base layer is the last row) with a
visibility toggle, and holds one row of icon buttons (Add menu, Up, Down, Delete). The Add (+) menu offers a new label layer, an underlay and image layers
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
from brkraw_viewer.core.colormaps import ALL_CMAPS, LABELS_CMAP, label_colour_table, table as colormap_table

from brkraw_viewer.core.window import WINDOW_PRESETS
from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.ui.components.label_checklist import LabelChecklist
from brkraw_viewer.ui.components.opacity_curve import OpacityCurve
from brkraw_viewer.ui.components.popup import place_popup
from brkraw_viewer.ui.components.range_slider import HistogramRange
from brkraw_viewer.ui import icons
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.colormap_card import ColormapCard
from brkraw_viewer.ui.tabs.viewer.layout import BUTTON_WIDTH, COL_GAP, FRAME_PAD, ROW_GAP, compact

CMAPS = ALL_CMAPS
_BOX = 13
_BOX_PAD = 4  # fixed padding on each side of the box image in the narrow check column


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
    """A greyed checked box: the base row's check box, which does nothing."""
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


class LayersBox(ttk.LabelFrame):
    def __init__(
        self, parent: tk.Misc, *, callbacks, on_changed: Optional[Callable[[], None]] = None,
        style_parent: Optional[tk.Misc] = None,
    ) -> None:
        dense = compact(parent)
        super().__init__(parent, text="Layers", padding=(FRAME_PAD[0], 1) if dense else FRAME_PAD)
        gap = 1 if dense else 3  # between the rows of the style controls
        self._callbacks = callbacks
        self._on_changed = on_changed
        self._rows: list[dict] = []
        self._selected: Optional[str] = None
        self._synced: Optional[tuple] = None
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
        self.tree = ttk.Treeview(
            list_frame,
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
        self.tree.column("name", width=100, minwidth=60, stretch=True, anchor="w")
        self.tree.heading("kind", text="Kind")
        self.tree.column("kind", width=44, minwidth=40, stretch=False)
        self.tree.heading("value", text="Value")
        self.tree.column("value", width=64, minwidth=40, stretch=False, anchor="e")
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Motion>", self._on_motion, add="+")
        self.tree.bind("<Leave>", self._hide_base_tip, add="+")
        self.tree.bind("<ButtonPress>", self._hide_base_tip, add="+")

        buttons = ttk.Frame(self)
        buttons.grid(row=1, column=0, sticky="ew", pady=(ROW_GAP, 0))
        buttons.columnconfigure(0, weight=1)  # the one button row is right-aligned
        self._icons = {
            name: (_make_icon(self, name, "#222222"), _make_icon(self, name, "#a0a0a0"))
            for name in ("plus", "up", "down", "minus")
        }
        self.new_button = self._icon_button(buttons, "plus", "Add layer", self._post_add_menu)
        self.up_button = self._icon_button(buttons, "up", "Up", lambda: self.move("up"))
        self.down_button = self._icon_button(buttons, "down", "Down", lambda: self.move("down"))
        self.delete_button = self._icon_button(buttons, "minus", "Delete", self.delete)
        for idx, btn in enumerate((self.new_button, self.up_button, self.down_button, self.delete_button)):
            btn.grid(row=0, column=idx + 1, padx=(0, 2), sticky="ns")
        self.add_menu: Optional[tk.Menu] = None

        # Colormap, range and opacity: built into ``style_parent`` (the side panel's Control section) when the
        # caller passes one, else into this box. Full width; every change applies at once (no Apply button).
        if style_parent is None:
            style_parent = ttk.Frame(self)
            style_parent.grid(row=2, column=0, sticky="ew", pady=(ROW_GAP, 0))
        self._style_parent = style_parent
        style_parent.columnconfigure(0, weight=1)
        # Underlay row: its Source (a scan of the study or none) sits above the style controls.
        self.source_frame = ttk.Frame(style_parent)
        self.source_frame.grid(row=0, column=0, sticky="ew", pady=(0, gap))
        self.source_frame.columnconfigure(1, weight=1)
        ttk.Label(self.source_frame, text="Source").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.underlay_var = tk.StringVar(master=self, value="none")
        self.underlay_combo = ttk.Combobox(
            self.source_frame, textvariable=self.underlay_var, values=("none",), state="readonly", width=16
        )
        self.underlay_combo.grid(row=0, column=1, sticky="ew")
        self.underlay_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_underlay_select())
        self.source_frame.grid_remove()
        self._underlay_synced: Optional[tuple] = None
        style = ttk.Frame(style_parent)
        style.grid(row=1, column=0, sticky="ew")
        style.columnconfigure(1, weight=1)
        ttk.Label(style, text="Colormap").grid(row=0, column=0, sticky="w", padx=(0, 4))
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
        # Folds and opens the Colormap card (positive / negative maps, colour bar) of an image row.
        self.card_button = ttk.Button(cmap_row, text="Card \u25b8", width=6, padding=0, command=self.toggle_colormap_card)
        self.card_button.grid(row=0, column=3, sticky="e", padx=(4, 0))
        self.card_button.grid_remove()
        self.card_open = True  # open by default; the button folds it
        #: set by the Viewer tab: receives the ``core.colorbar`` spec of the selected layer, or None
        self.colorbar_sink: Optional[Callable] = None
        self.colormap_card = ColormapCard(style_parent, callbacks=callbacks, on_changed=self._after_change)
        self.colormap_card.grid(row=4, column=0, sticky="ew", pady=(gap, 0))
        self.colormap_card.grid_remove()
        self.cmap_preview = tk.Canvas(style, width=1, height=10, highlightthickness=0, background="#f4f4f4")
        self.cmap_preview.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        self._preview_img: Optional[tk.PhotoImage] = None
        self._preview_big: Optional[tk.PhotoImage] = None
        self.cmap_preview.bind("<Configure>", lambda e: self._rescale_preview(int(e.width)))
        self._preview_name: Optional[str] = None
        self._preview_revision = -1  # colormaps.revision() of the drawn strip

        self.range_frame = ttk.Frame(style)
        self.range_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        self.range_frame.columnconfigure(0, weight=1)
        ttk.Label(self.range_frame, text="Range").grid(row=0, column=0, sticky="w")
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

        # Opacity of the selected non-base layer (any kind), in the same Control section.
        opacity = ttk.Frame(style_parent)
        opacity.grid(row=2, column=0, sticky="ew", pady=(gap, 0))
        opacity.columnconfigure(1, weight=1)
        self.opacity_title = ttk.Label(opacity, text="Opacity")
        self.opacity_title.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.underlay_opacity_label = self.opacity_title
        Tooltip(self.opacity_title, "opacity of the layer; for the underlay row: of the scan drawn over the underlay (0 shows only the underlay)")
        self.opacity_var = tk.DoubleVar(master=self, value=100.0)
        self.opacity_text_var = tk.StringVar(master=self, value="100 %")
        self.opacity_scale = ttk.Scale(
            opacity, from_=0.0, to=100.0, orient=tk.HORIZONTAL, variable=self.opacity_var,
            command=lambda _v: self._on_opacity_move(),
        )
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
        self.row3d.grid(row=3, column=0, sticky="ew", pady=(gap, 0))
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
        self.row3d.grid_remove()

        self.refresh()

    def _icon_button(self, parent: tk.Misc, name: str, tip: str, command) -> ttk.Button:
        normal, disabled = self._icons[name]
        # The text is the action name (findable by text); compound="image" shows only the icon.
        btn = ttk.Button(
            parent, text=tip, image=(normal, "disabled", disabled), compound="image", command=command, width=2
        )
        Tooltip(btn, tip)
        return btn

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
        """The Add menu: New label layer; Underlay > (scans, NIfTI file...); Image layer > (scans, NIfTI file...)."""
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
        menu.add_cascade(label="Underlay", menu=under)
        menu.add_cascade(label="Image layer", menu=image)
        self.add_menu = menu
        return menu

    def _post_add_menu(self) -> None:
        menu = self.build_add_menu()
        btn = self.new_button
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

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

    # ----- state -----

    @property
    def selected_layer(self) -> Optional[str]:
        return self._selected

    @staticmethod
    def _display_name(row: dict) -> str:
        name = f"{row['name']} (base)" if row["base"] else str(row["name"])
        return f"{name} [3D]" if row.get("in3d") else name  # the cube mark: this layer is drawn in 3D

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
            if self._selected is not None:
                self.tree.selection_set(self._selected)
                self.tree.see(self._selected)
        finally:
            self._busy = False
        self._refresh_buttons()
        self._refresh_style()
        self._refresh_underlay()
        self._refresh_3d()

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
        self._labels_win = LabelChecklist(
            self, getter(layer_id), row.get("labels3d"),
            lambda sel, lid=layer_id: self._labels_changed(lid, sel), title=f"3D labels: {row['name']}",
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

    # ----- underlay -----

    def _refresh_underlay(self) -> None:
        """Show the Source combo while the underlay row is selected and keep it in step with the controller."""
        if self._selected != UNDERLAY_ROW_ID:
            self.source_frame.grid_remove()
            return
        getter = getattr(self._callbacks, "viewer_underlay_state", None)
        state = getter() if callable(getter) else None
        if not state:
            self.source_frame.grid_remove()
            return
        self.source_frame.grid()
        key = (tuple(state["options"]), state["selected"])
        if key == self._underlay_synced:
            return
        self._underlay_synced = key
        self.underlay_combo.configure(values=tuple(state["options"]))
        self.underlay_var.set(state["selected"])

    def _on_underlay_select(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_underlay_select", None)
        if callable(handler):
            handler(self.underlay_var.get())
        self._after_change()

    def _refresh_buttons(self) -> None:
        row = self._row(self._selected)
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        self.new_button.configure(state="normal")  # the Add menu always offers NIfTI files; entries check themselves
        self.up_button.configure(state="normal" if row and row["can_up"] else "disabled")
        self.down_button.configure(state="normal" if row and row["can_down"] else "disabled")
        self.delete_button.configure(state="normal" if row and row["can_delete"] else "disabled")

    def _refresh_opacity(self) -> None:
        row = self._row(self._selected)
        self._opacity_syncing = True
        try:
            if row is None or not row.get("can_opacity"):
                self.opacity_title.configure(text="Opacity")
                self.opacity_scale.state(["disabled"])
                self.opacity_var.set(100.0)
                self.opacity_text_var.set("")
                self.opacity_entry.configure(state="disabled")
                self._opacity_owner = None
                return
            self.opacity_scale.state(["!disabled"])
            self.opacity_entry.configure(state="normal")
            self.opacity_title.configure(text="Scan opacity" if row["id"] == UNDERLAY_ROW_ID else "Opacity")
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
        """Show the card and its button, as with an image layer selected, so that the side panel can count
        their width. Returns the widgets that were hidden; the caller hides them again."""
        hidden = [w for w in (self.card_button, self.colormap_card) if not w.winfo_manager()]
        for widget in hidden:
            widget.grid()
        return hidden

    def toggle_colormap_card(self) -> None:
        self.card_open = not self.card_open
        self._refresh_card()

    def _refresh_card(self) -> None:
        """The Colormap card and the colour bar of the selected row (the bar falls back to the base row)."""
        row = self._row(self._selected)
        info = self._card_query("viewer_colormap_info", row)
        if info is None:
            self.card_button.grid_remove()
            self.colormap_card.grid_remove()
        else:
            self.card_button.configure(text="Card \u25be" if self.card_open else "Card \u25b8")
            self.card_button.grid()
            if self.card_open:
                self.colormap_card.grid()
            else:
                self.colormap_card.grid_remove()
        enabled = getattr(self._callbacks, "viewer_colorbar_enabled", None)
        self.colormap_card.show(info, bool(enabled()) if callable(enabled) else False)
        if self.colorbar_sink is not None:
            target = row if row is not None else next((r for r in self._rows if r["base"]), None)
            self.colorbar_sink(self._card_query("viewer_colorbar_data", target))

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
        parent = self._style_parent
        if isinstance(parent, ttk.LabelFrame):
            parent.configure(text="Layer" if row is None else f"Layer: {self._display_name(row)}")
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
        if info is None:
            self._synced = None
            self.cmap_var.set("gray")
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
            self._draw_preview("gray")
            self.error_var.set("")
            return
        label = info.get("source") is not None
        if label:  # a label layer follows its index table: no colormap combo, no range
            self.cmap_combo.grid_remove()
            self.source_var.set(str(info["source"]))
            self.source_tip.text = str(info["source"])
            self.cmap_source_label.grid()
            self.lut_button.grid()
            self.range_frame.grid_remove()
            self._draw_preview("labels")
        else:
            self.cmap_source_label.grid_remove()
            self.lut_button.grid_remove()
            self.cmap_combo.grid()
            self.cmap_combo.configure(state="readonly", values=tuple(info["cmaps"]))
            if info["cmap"] == LABELS_CMAP:
                self.range_frame.grid_remove()
            else:
                self.range_frame.grid()
            self._draw_preview(str(info["cmap"]))
        self.min_entry.configure(state="normal")
        self.max_entry.configure(state="normal")
        self.preset_combo.configure(state="readonly")
        self.auto_button.configure(state="normal")
        self.histogram.set_enabled(True)
        self._sync_scope(info)
        used = info.get("used")
        key = (row["id"], info["cmap"], info["window"], used)
        if key != self._synced:  # do not overwrite what the user is typing on unrelated redraws
            self._synced = key
            self.cmap_var.set(info["cmap"])
            window = info["window"]
            self.min_var.set("" if window is None else _fmt(window[0]))
            self.max_var.set("" if window is None else _fmt(window[1]))
            self._typed = (self.min_var.get(), self.max_var.get())
            if window is None:
                self.preset_var.set(next(iter(WINDOW_PRESETS)))
            self.error_var.set("")
            if used is not None:
                self.histogram.set_window(used[0], used[1])
        if not label:
            self._refresh_histogram(row["id"], used, info.get("range"), bool(info.get("computing")))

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
            if span is not None:
                lo, hi = min(lo, span[0]), max(hi, span[1])
            if self._hist_key != (id(data), lo, hi):
                self._hist_key = (id(data), lo, hi)
                self.histogram.set_data(data["counts"], lo, hi)
        if used is not None:
            self.histogram.set_window(used[0], used[1])

    def _draw_preview(self, name: str) -> None:
        revision = colormaps.revision()  # a saved map may change under the same name
        if (self._preview_name, self._preview_revision) == (name, revision) and self._preview_img is not None:
            return
        n = 128
        if name == LABELS_CMAP:
            table = label_colour_table(13)[1:]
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
        self._end_opacity_drag()  # a pending value goes to the OLD layer
        self._apply_opacity_text(self._opacity_owner)  # so does a typed value, if the old layer still exists
        self._opacity_owner = None  # the field is filled for the new layer
        self._selected = layer_id
        self._call("on_viewer_layer_select", layer_id)
        self._after_change()

    def _on_click(self, event: tk.Event) -> None:
        if not self._in_box_cell(event):
            return  # only the box cell toggles; a click on the name just selects
        layer_id = self.tree.identify_row(event.y)
        if layer_id:
            row = self._row(layer_id)
            if row is not None and row["base"]:
                return  # the base check box is disabled
            self.toggle_visible(layer_id)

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
        if self._selected is None:
            return
        try:
            self._call("on_viewer_layer_delete", self._selected)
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
        self._apply(window=None)

    def _on_hist_change(self, vmin: float, vmax: float) -> None:
        if self._apply(window=(vmin, vmax)):
            self._typed = (self.min_var.get(), self.max_var.get())

    def _on_entry_focus_out(self) -> None:
        if (self.min_var.get(), self.max_var.get()) != self._typed:
            self.apply_style()

    def import_lut(self) -> None:
        """Choose a colour table file for the selected label layer (ITK-SNAP, FreeSurfer, dseg.tsv, .ctbl)."""
        row = self._row(self._selected)
        if row is None or row["kind"] != "label":
            return
        path = filedialog.askopenfilename(
            parent=self, title="Colour table",
            filetypes=[("Colour tables", "*.txt *.tsv *.ctbl *.json *.lut"), ("All files", "*")],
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
        """Send the colormap and range; empty Min and Max mean the automatic window."""
        row = self._style_row()
        if row is None:
            return
        lo_text, hi_text = self.min_var.get().strip(), self.max_var.get().strip()
        window = None
        if lo_text or hi_text:
            try:
                lo, hi = float(lo_text), float(hi_text)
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
        self._apply(**fields)
