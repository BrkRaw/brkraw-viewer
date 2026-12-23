from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from brkraw_viewer.ui.components.collapsible import CollapsibleSection
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.roi_tool_box import RoiToolBox
from brkraw_viewer.ui.tabs.viewer.segment_tool_box import SegmentToolBox
from brkraw_viewer.ui.tabs.viewer.layers_box import LayersBox
from brkraw_viewer.ui.tabs.viewer.layout import (
    BUTTON_WIDTH,
    COL_GAP,
    FRAME_PAD,
    DEFAULT_PANEL_WIDTH,
    MAX_SAVED_FRACTION,
    MIN_PANEL_WIDTH,
    scaled,
    MIN_TOOLS_HEIGHT,
    ROW_GAP,
    SECTION_GAP,
    button_row,
    compact,
    two_columns,
)


class ViewerTopPanel(ttk.Frame):
    """The right side panel of the Viewer tab.

    Its width belongs to the user: a sash between the image area and the panel is dragged (double-click
    resets), and no section changes it when it is opened. A section wider than the panel is clipped with a
    horizontal scrollbar. A second sash splits the scrolling tools area (top) from the Layers box (bottom).
    The two sizes are remembered for the session and kept in the viewer settings (``viewer.ui.viewer_panel``)
    through the controller callbacks ``viewer_ui_prefs`` and ``on_viewer_ui_prefs_change`` when it has them.
    """

    _GAP = 8
    MIN_VIEWPORT_WIDTH = 480
    MIN_PANEL_WIDTH = MIN_PANEL_WIDTH
    _SASH_W = 6
    _VSASH_H = 8
    _OUTER_PAD = 20  # padding around the views and the panel in the Viewer tab

    def __init__(self, parent: tk.Misc, *, callbacks, on_fold=None) -> None:
        super().__init__(parent)
        self._callbacks = callbacks
        self._on_fold = on_fold
        self._suspend_zoom = False
        self._sections: dict[str, CollapsibleSection] = {}
        self._panel_open = True
        self._width: int | None = None  # chosen panel width (handle, sash and content); None until known
        self._default_width = MIN_PANEL_WIDTH
        self._layers_height: int | None = None  # chosen Layers box height; None = what the box needs
        self._drag: dict | None = None

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=0)
        self.columnconfigure(1, weight=0)
        self.columnconfigure(2, weight=1)
        self.grid_propagate(False)  # the width is the user's, not the sections'
        self._handle = ttk.Button(self, text="▸", width=2, command=self.toggle_panel)
        self._handle.grid(row=0, column=0, sticky="ns", padx=(0, 2))

        # Vertical bar between the image area and the panel: drag to resize, double-click to reset.
        self._hsash = ttk.Frame(self, width=self._SASH_W, cursor="sb_h_double_arrow")
        self._hsash.grid(row=0, column=1, sticky="ns")
        ttk.Separator(self._hsash, orient=tk.VERTICAL).place(relx=0.5, rely=0.0, relheight=1.0, anchor="n")
        grip = tk.Frame(self._hsash, width=4, height=36, relief=tk.RIDGE, borderwidth=1, cursor="sb_h_double_arrow")
        grip.place(relx=0.5, rely=0.5, anchor="center")
        for w in (self._hsash, grip):
            w.bind("<ButtonPress-1>", self._on_hsash_press)
            w.bind("<B1-Motion>", self._on_hsash_motion)
            w.bind("<ButtonRelease-1>", self._on_sash_release)
            w.bind("<Double-Button-1>", self._on_hsash_reset)

        self._wrap = ttk.Frame(self)
        self._wrap.grid(row=0, column=2, sticky="nsew")
        self._wrap.rowconfigure(0, weight=1)
        self._wrap.columnconfigure(0, weight=1)

        # Tools area (scrolls; clips at the sash above Layers).
        self._tools = ttk.Frame(self._wrap)
        self._tools.grid(row=0, column=0, sticky="nsew")
        self._tools.rowconfigure(0, weight=1)
        self._tools.columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(
            self._tools,
            highlightthickness=0,
            borderwidth=0,
            width=1,
            height=1,
            background=ttk.Style(self).lookup("TFrame", "background") or self.cget("background"),
        )
        self._scroll = ttk.Scrollbar(self._tools, orient=tk.VERTICAL, command=self._canvas.yview)
        self._hscroll = ttk.Scrollbar(self._tools, orient=tk.HORIZONTAL, command=self._canvas.xview)
        self._canvas.configure(yscrollcommand=self._scroll.set, xscrollcommand=self._hscroll.set)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._scroll.grid(row=0, column=1, sticky="ns")
        self._hscroll.grid(row=1, column=0, sticky="ew")
        self._hscroll.grid_remove()  # shown only while a section is wider than the panel
        self._inner = ttk.Frame(self._canvas)
        self._inner.columnconfigure(0, weight=1)
        self._window = self._canvas.create_window(0, 0, window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self._on_wheel, add="+")

        # Horizontal bar between the tools and the Layers box: drag up and down to share the height.
        self._vsash = ttk.Frame(self._wrap, height=self._VSASH_H, cursor="sb_v_double_arrow")
        self._vsash.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        ttk.Separator(self._vsash, orient=tk.HORIZONTAL).place(relx=0.0, rely=0.5, relwidth=1.0, anchor="w")
        vgrip = tk.Frame(self._vsash, width=36, height=4, relief=tk.RIDGE, borderwidth=1, cursor="sb_v_double_arrow")
        vgrip.place(relx=0.5, rely=0.5, anchor="center")
        for w in (self._vsash, vgrip):
            w.bind("<ButtonPress-1>", self._on_vsash_press)
            w.bind("<B1-Motion>", self._on_vsash_motion)
            w.bind("<ButtonRelease-1>", self._on_sash_release)
            w.bind("<Double-Button-1>", self._on_vsash_reset)

        dense = compact(self)  # large fonts: tighter paddings, so the same controls show
        frame_pad = (FRAME_PAD[0], 2) if dense else FRAME_PAD
        row_gap = 1 if dense else ROW_GAP
        section_gap = 2 if dense else SECTION_GAP

        def section(title: str, expanded: bool) -> CollapsibleSection:
            sec = CollapsibleSection(self._inner, title, expanded=expanded, dense=dense,
                                     on_toggle=lambda _o: self._after_fold())
            sec.grid(row=len(self._sections), column=0, sticky="ew", pady=(0, section_gap))
            sec.body.columnconfigure(0, weight=1)
            self._sections[title] = sec
            return sec

        # Created in screen order, so the Tab order follows the order on the screen.
        sec_control = section("Control", True)
        sec_orientation = section("Orientation", False)
        sec_tool = section("ROI tool", True)
        sec_segment = section("Segment tool", False)

        self.orientation_frame = ttk.Frame(sec_orientation.body, padding=FRAME_PAD)
        self.orientation_frame.grid(row=0, column=0, sticky="nsew")
        two_columns(self.orientation_frame)

        ttk.Label(self.orientation_frame, text="Space").grid(row=0, column=0, sticky="w", padx=(0, COL_GAP))
        space_radio_frame = ttk.Frame(self.orientation_frame)
        space_radio_frame.grid(row=0, column=1, sticky="ew")
        self._space_var = tk.StringVar(master=self, value="scanner")
        self._space_radios: dict = {}
        for idx, (label, value) in enumerate((("raw", "raw"), ("scanner", "scanner"), ("subject_ras", "subject_ras"))):
            radio = ttk.Radiobutton(
                space_radio_frame,
                text=label,
                value=value,
                command=lambda v=value: self._on_space(callbacks, v),
                variable=self._space_var,
            )
            # Two rows keep the section within the default width with wide fonts.
            if idx < 2:
                radio.grid(row=0, column=idx, sticky="w", padx=(0, 4))
            else:
                radio.grid(row=1, column=0, columnspan=2, sticky="w")
            self._space_radios[value] = radio
        self.space_lock_tip = ""

        ttk.Label(self.orientation_frame, text="Type").grid(row=1, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        self._subject_type_var = tk.StringVar(master=self, value="Biped")
        self._subject_type_combo = ttk.Combobox(
            self.orientation_frame,
            textvariable=self._subject_type_var,
            state="readonly",
            values=("Biped", "Quadruped", "Phantom", "Other", "OtherAnimal"),
            width=7,
        )
        self._subject_type_combo.grid(row=1, column=1, sticky="ew", pady=(ROW_GAP, 0))
        self._subject_type_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_subject_change(callbacks))

        ttk.Label(self.orientation_frame, text="Pose").grid(row=2, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        pose_row = ttk.Frame(self.orientation_frame)
        pose_row.grid(row=2, column=1, sticky="ew", pady=(ROW_GAP, 0))
        pose_row.columnconfigure(0, weight=1, uniform="viewer_pose_cols")
        pose_row.columnconfigure(1, weight=1, uniform="viewer_pose_cols")
        self._pose_primary_var = tk.StringVar(master=self, value="Head")
        self._pose_secondary_var = tk.StringVar(master=self, value="Supine")
        self._pose_primary_combo = ttk.Combobox(
            pose_row,
            textvariable=self._pose_primary_var,
            state="readonly",
            values=("Head", "Foot"),
            width=7,
        )
        self._pose_primary_combo.grid(row=0, column=0, sticky="ew", padx=(0, COL_GAP))
        self._pose_primary_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_subject_change(callbacks))
        self._pose_secondary_combo = ttk.Combobox(
            pose_row,
            textvariable=self._pose_secondary_var,
            state="readonly",
            values=("Supine", "Prone", "Left", "Right"),
            width=7,
        )
        self._pose_secondary_combo.grid(row=0, column=1, sticky="ew", padx=(COL_GAP, 0))
        self._pose_secondary_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_subject_change(callbacks))

        ttk.Label(self.orientation_frame, text="Flip").grid(row=3, column=0, sticky="w", padx=(0, COL_GAP), pady=(ROW_GAP, 0))
        flip_row = ttk.Frame(self.orientation_frame)
        flip_row.grid(row=3, column=1, sticky="ew", pady=(ROW_GAP, 0))
        self._flip_x_var = tk.BooleanVar(master=self, value=False)
        self._flip_y_var = tk.BooleanVar(master=self, value=False)
        self._flip_z_var = tk.BooleanVar(master=self, value=False)
        ttk.Checkbutton(
            flip_row,
            text="X",
            variable=self._flip_x_var,
            command=lambda: self._on_flip(callbacks, "x"),
        ).grid(row=0, column=0, sticky="w", padx=(0, 2))
        ttk.Checkbutton(
            flip_row,
            text="Y",
            variable=self._flip_y_var,
            command=lambda: self._on_flip(callbacks, "y"),
        ).grid(row=0, column=1, sticky="w", padx=(0, 2))
        ttk.Checkbutton(
            flip_row,
            text="Z",
            variable=self._flip_z_var,
            command=lambda: self._on_flip(callbacks, "z"),
        ).grid(row=0, column=2, sticky="w")

        self._reset_button = ttk.Button(
            flip_row,
            text="RESET",
            width=BUTTON_WIDTH,
            command=lambda: self._on_subject_reset(callbacks),
        )
        flip_row.columnconfigure(3, weight=1)
        self._reset_button.grid(row=0, column=4, sticky="e", padx=(2, 0))

        self.segment_box = SegmentToolBox(sec_segment.body, callbacks=callbacks)
        self.segment_box.grid(row=0, column=0, sticky="nsew")
        self.tool_box = RoiToolBox(sec_tool.body, callbacks=callbacks, segment=self.segment_box)
        self.tool_box.grid(row=0, column=0, sticky="nsew")

        self.control_frame = ttk.Frame(sec_control.body, padding=frame_pad)
        self.control_frame.grid(row=0, column=0, sticky="nsew")
        two_columns(self.control_frame)

        self._crosshair_var = tk.BooleanVar(master=self, value=True)
        self._rgb_var = tk.BooleanVar(master=self, value=False)
        style = self._read_crosshair_style(callbacks)
        self._ch_color = tuple(style["color"])
        self._ch_width_var = tk.StringVar(master=self, value=str(style["width"]))
        self._ch_style_var = tk.StringVar(master=self, value=str(style["style"]))
        self._ch_gap_var = tk.BooleanVar(master=self, value=bool(style["gap"]))
        checks_row = ttk.Frame(self.control_frame)
        checks_row.grid(row=0, column=0, columnspan=2, sticky="w")
        self._checks_row = checks_row
        # Crosshair line: check, colour, line style, width, Gap. Nothing is stretched; the comboboxes are
        # only as wide as their longest value. Gap drops to a second line when the first does not fit.
        self._ch_check = ttk.Checkbutton(
            checks_row,
            text="Crosshair",
            variable=self._crosshair_var,
            command=lambda: self._on_crosshair(callbacks),
        )
        self._ch_check.grid(row=0, column=0, padx=(0, 4))
        styles = ("solid", "dashed", "dotted")
        widths = ("1", "2", "3")
        self._ch_style = ttk.Combobox(
            checks_row, textvariable=self._ch_style_var, values=styles,
            width=max(len(v) for v in styles), state="readonly",
        )
        self._ch_width = ttk.Combobox(
            checks_row, textvariable=self._ch_width_var, values=widths,
            width=max(len(v) for v in widths), state="readonly",
        )
        side = max(self._ch_style.winfo_reqheight(), 16)
        self._ch_pixel = tk.PhotoImage(master=self, width=1, height=1)
        self._ch_swatch = tk.Button(
            checks_row, image=self._ch_pixel, width=side - 2, height=side - 2, relief=tk.SUNKEN, bd=1,
            command=lambda: self._pick_crosshair_colour(callbacks),
            bg="#%02x%02x%02x" % self._ch_color, activebackground="#%02x%02x%02x" % self._ch_color,
        )
        self._ch_swatch.grid(row=0, column=1, padx=(0, 4))
        self._ch_style.grid(row=0, column=2, padx=(0, 4))
        self._ch_width.grid(row=0, column=3, padx=(0, 4))
        self._ch_gap = ttk.Checkbutton(
            checks_row, text="Gap", variable=self._ch_gap_var, command=lambda: self._on_crosshair_style(callbacks)
        )
        self._ch_gap.grid(row=0, column=4, sticky="w")
        self._gap_line = 0
        self._ch_width.bind("<<ComboboxSelected>>", lambda _e: self._on_crosshair_style(callbacks))
        self._ch_style.bind("<<ComboboxSelected>>", lambda _e: self._on_crosshair_style(callbacks))
        self._ch_tips = [
            Tooltip(self._ch_swatch, "Crosshair colour"),
            Tooltip(self._ch_style, "Line style"),
            Tooltip(self._ch_width, "Line width in pixels"),
            Tooltip(self._ch_gap, "Leave the centre of the crosshair open"),
        ]
        self._crosshair_var.trace_add("write", lambda *_a: self._sync_crosshair_state())
        self._sync_crosshair_state()
        self.control_frame.bind("<Configure>", lambda _e: self._place_gap(), add="+")
        self.after_idle(self._place_gap)

        # Direction labels at the left, the RGB state indicator (shown for RGB candidates; the controller
        # sets the state; clicking toggles the per-channel view) at the right of the same line.
        self._dir_labels_var = tk.BooleanVar(master=self, value=self._read_direction_labels(callbacks))
        self.direction_labels_check = ttk.Checkbutton(
            self.control_frame,
            text="Direction labels",
            variable=self._dir_labels_var,
            command=lambda: self._on_direction_labels(callbacks),
        )
        self.direction_labels_check.grid(row=1, column=0, columnspan=2, sticky="w", pady=(row_gap, 0))
        self._rgb_check = ttk.Checkbutton(
            self.control_frame,
            text="RGB",
            variable=self._rgb_var,
            command=lambda: self._on_rgb(callbacks),
        )
        self._rgb_check.grid(row=1, column=1, sticky="e", pady=(row_gap, 0))
        self._rgb_check.grid_remove()

        ttk.Label(self.control_frame, text="Zoom").grid(row=2, column=0, sticky="w", padx=(0, COL_GAP), pady=(row_gap, 0))
        zoom_box = ttk.Frame(self.control_frame)
        zoom_box.grid(row=2, column=1, sticky="ew", pady=(row_gap, 0))
        zoom_box.columnconfigure(0, weight=1)
        self._zoom_box = zoom_box
        self._zoom_inset = 0
        self._zoom_entry_var = tk.StringVar(master=self, value="1.00")
        self._zoom_entry = ttk.Entry(zoom_box, textvariable=self._zoom_entry_var, width=6)
        self._zoom_entry.grid(row=0, column=1, sticky="e", padx=(COL_GAP, 0))
        self._zoom_entry.bind("<Return>", self._on_zoom_entry)
        self._zoom_entry.bind("<FocusOut>", self._on_zoom_entry)

        self._zoom_scale = tk.Scale(
            zoom_box,
            from_=1.0,
            to=4.0,
            resolution=0.01,
            digits=3,
            orient=tk.HORIZONTAL,
            showvalue=False,
            length=80,
            command=self._on_zoom,
        )
        self._zoom_scale.set(1.0)
        self._zoom_scale.grid(row=0, column=0, sticky="ew")

        # One toggle for the 2D views and the 3D view.
        background_row = ttk.Frame(self.control_frame)
        background_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(row_gap, 0))
        ttk.Label(background_row, text="Background:").pack(side=tk.LEFT, padx=(0, COL_GAP))
        getter = getattr(callbacks, "viewer_background", None)
        self._background_var = tk.StringVar(master=self, value=str(getter()) if callable(getter) else "black")
        self.background_radios: dict = {}
        for label, value in (("Black", "black"), ("White", "white")):
            radio = ttk.Radiobutton(
                background_row, text=label, value=value, variable=self._background_var,
                command=lambda: self._on_background(callbacks),
            )
            radio.pack(side=tk.LEFT, padx=(0, 4))
            self.background_radios[value] = radio

        self.layer_style_frame = ttk.LabelFrame(self.control_frame, text="Layer", padding=frame_pad)
        self.layer_style_frame.grid(row=4, column=0, columnspan=2, pady=(row_gap, 0), sticky="ew")
        self.layer_style_frame.columnconfigure(0, weight=1)

        # Layers is not foldable: its own always-expanded frame, pinned to the bottom of the side panel
        # and outside the scroll region.
        self.layers_frame = ttk.Frame(self._wrap)
        self.layers_frame.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        self.layers_frame.columnconfigure(0, weight=1)
        self.layers_frame.rowconfigure(0, weight=1)
        self.layers_box = LayersBox(
            self.layers_frame, callbacks=callbacks, on_changed=self.tool_box.refresh,
            style_parent=self.layer_style_frame,
        )
        self.layers_box.grid(row=0, column=0, sticky="nsew")
        # The Zoom and Opacity sliders end at the same x: the Layer frame insets its row, so the Zoom row
        # gets the same inset on its right.
        for widget in (self._zoom_scale, self.layers_box.opacity_scale):
            widget.bind("<Configure>", lambda _e: self.after_idle(self._align_sliders), add="+")

        # Start width: what the panel takes with the default sections open; then the saved choice.
        self._inner.update_idletasks()
        self.layers_frame.update_idletasks()
        # Default: the compact scaled width, raised to what the panel needs with ALL sections open (computed
        # once, so unfolding a section later never changes it); then no horizontal bar shows at the start.
        self._default_width = max(scaled(self, DEFAULT_PANEL_WIDTH), MIN_PANEL_WIDTH, self._all_open_width())
        prefs = self._read_prefs()
        self._width = self._as_width(prefs.get("width"))
        self._layers_height = self._as_height(prefs.get("layers_height"))
        self._saved_checked = self._width is None
        self._apply_width()
        self._apply_layers_height()
        self.master.bind("<Configure>", self._on_master_configure, add="+")

    # ---- side panel: size (sashes) and settings ----

    @staticmethod
    def _as_width(value: object) -> int | None:
        try:
            return max(int(value), MIN_PANEL_WIDTH)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _as_height(value: object) -> int | None:
        try:
            return max(int(value), 0)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    def _all_open_width(self) -> int:
        """Width that fits every section expanded: handle, sash, vertical scrollbar and the widest section
        (or the Layers box) with the crosshair line unwrapped. Measured with the bodies and the Colormap card
        of an image layer shown for a moment."""
        hidden = [sec for sec in self._sections.values() if not sec.expanded]
        card: list = []
        try:
            card = self.layers_box.open_card_for_measure()
            for sec in hidden:
                sec.body.grid()
            self._inner.update_idletasks()
            content = max(
                int(self._inner.winfo_reqwidth()) + int(self._scroll.winfo_reqwidth()),
                int(self.layers_box.winfo_reqwidth()),
            )
            beside = int(self._handle.winfo_reqwidth()) + 2 + int(self._SASH_W)  # the handle's padx is (0, 2)
            return int(beside + content + self._GAP)
        except tk.TclError:
            return MIN_PANEL_WIDTH
        finally:
            for widget in card:
                try:
                    widget.grid_remove()
                except tk.TclError:
                    pass
            for sec in hidden:
                try:
                    sec.body.grid_remove()
                except tk.TclError:
                    pass
            try:
                self._inner.update_idletasks()
            except tk.TclError:
                pass

    def _natural_width(self) -> int:
        """Width the default content asks for: handle, sash, tools (with scrollbar) or the Layers box."""
        content = max(self._inner.winfo_reqwidth() + self._scroll.winfo_reqwidth(), self.layers_box.winfo_reqwidth())
        return int(self._handle.winfo_reqwidth() + self._SASH_W + content + self._GAP)

    def _read_prefs(self) -> dict:
        getter = getattr(self._callbacks, "viewer_ui_prefs", None)
        if not callable(getter):
            return {}
        try:
            prefs = getter()
        except Exception:
            return {}
        return dict(prefs) if isinstance(prefs, dict) else {}

    def _save_prefs(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_ui_prefs_change", None)
        if not callable(handler):
            return
        try:
            handler({"width": self._width, "layers_height": self._layers_height})
        except Exception:
            pass

    def _max_width(self) -> int | None:
        """Widest panel that leaves the image area at least ``MIN_VIEWPORT_WIDTH`` (None while unmapped)."""
        try:
            avail = int(self.master.winfo_width())
        except tk.TclError:
            return None
        if avail <= 1:
            return None
        return max(avail - self.MIN_VIEWPORT_WIDTH - self._OUTER_PAD, MIN_PANEL_WIDTH)

    def _effective_width(self) -> int:
        width = self._default_width if self._width is None else self._width
        limit = self._max_width()
        if limit is not None:
            width = min(width, limit)
        return max(int(width), MIN_PANEL_WIDTH)

    def _apply_width(self) -> None:
        try:
            if self._panel_open:
                self.configure(width=self._effective_width(), height=1)
            else:
                self.configure(width=int(self._handle.winfo_reqwidth()) + 2, height=1)
        except tk.TclError:
            pass

    def panel_width(self) -> int:
        """Width of the side panel: the chosen width while open, the handle only while closed."""
        if self._panel_open:
            return self._effective_width()
        return int(self._handle.winfo_reqwidth()) + 2

    def default_width(self) -> int:
        return int(self._default_width)

    @property
    def chosen_width(self) -> int | None:
        """The width the user chose (None = default)."""
        return self._width

    @property
    def chosen_layers_height(self) -> int | None:
        """The Layers box height the user chose (None = what the box needs)."""
        return self._layers_height

    def set_crosshair(self, show: bool | None = None, style: dict | None = None) -> None:
        """The crosshair controls follow a restored look (no callback)."""
        if show is not None:
            self._crosshair_var.set(bool(show))
        if style is None:
            return
        from brkraw_viewer.core.crosshair import normalize_crosshair_style

        norm = normalize_crosshair_style(style)
        self._ch_color = tuple(norm["color"])
        self._ch_width_var.set(str(norm["width"]))
        self._ch_style_var.set(str(norm["style"]))
        self._ch_gap_var.set(bool(norm["gap"]))
        hexc = "#%02x%02x%02x" % self._ch_color
        self._ch_swatch.configure(bg=hexc, activebackground=hexc)

    def set_panel_width(self, width: int, *, save: bool = True) -> int:
        """Set the panel width (what a sash drag does); limited to ``MIN_PANEL_WIDTH`` and what leaves the
        image area ``MIN_VIEWPORT_WIDTH``. Returns the width in use."""
        width = max(int(width), MIN_PANEL_WIDTH)
        limit = self._max_width()
        if limit is not None:
            width = min(width, limit)
        self._width = width
        self._apply_width()
        self._after_fold()
        if save:
            self._save_prefs()
        return width

    def reset_panel_width(self) -> int:
        """Back to the default width (double-click on the sash); the saved choice is cleared."""
        self._width = None
        self._apply_width()
        self._after_fold()
        self._save_prefs()
        return self._effective_width()

    def layers_height(self) -> int:
        return int(self.layers_frame.winfo_height() or self.layers_frame.winfo_reqheight())

    def layers_min_height(self) -> int:
        """What the Layers box needs to show its list and button row."""
        return int(self.layers_box.winfo_reqheight())

    def _apply_layers_height(self) -> None:
        minsize = self.layers_min_height() if self._layers_height is None else max(self._layers_height, self.layers_min_height())
        try:
            self.layers_frame.rowconfigure(0, minsize=minsize)
        except tk.TclError:
            pass

    def set_layers_height(self, height: int, *, save: bool = True) -> int:
        """Set the Layers box height (what the horizontal sash does): at least what the box needs, and the
        tools area keeps ``MIN_TOOLS_HEIGHT``. Returns the height in use."""
        height = max(int(height), self.layers_min_height())
        total = int(self._wrap.winfo_height())
        if total > 1:
            room = total - self._VSASH_H - 4 - MIN_TOOLS_HEIGHT
            height = max(min(height, room), self.layers_min_height())
        self._layers_height = height
        self._apply_layers_height()
        if save:
            self._save_prefs()
        return height

    def reset_layers_height(self) -> int:
        self._layers_height = None
        self._apply_layers_height()
        self._save_prefs()
        return self.layers_min_height()

    def _check_saved_width(self) -> None:
        """Once, when the window size is known: a saved width wider than 60 % of it is replaced by the default."""
        if self._saved_checked:
            return
        try:
            avail = int(self.master.winfo_width())
        except tk.TclError:
            return
        if avail <= 1:
            return
        self._saved_checked = True
        if self._width is not None and self._width > MAX_SAVED_FRACTION * avail:
            self._width = None
            self._save_prefs()

    def _on_master_configure(self, _event: object = None) -> None:
        self._check_saved_width()
        if self._panel_open and self._width is not None:
            self._apply_width()

    def _on_hsash_press(self, event: tk.Event) -> None:
        self._drag = {"x": int(event.x_root), "w": self._effective_width()}

    def _on_hsash_motion(self, event: tk.Event) -> None:
        if not self._drag:
            return
        self.set_panel_width(self._drag["w"] + (self._drag["x"] - int(event.x_root)), save=False)

    def _on_hsash_reset(self, _event: object = None) -> str:
        self._drag = None
        self.reset_panel_width()
        return "break"

    def _on_vsash_press(self, event: tk.Event) -> None:
        self._drag = {"y": int(event.y_root), "h": self.layers_height()}

    def _on_vsash_motion(self, event: tk.Event) -> None:
        if not self._drag or "h" not in self._drag:
            return
        self.set_layers_height(self._drag["h"] + (self._drag["y"] - int(event.y_root)), save=False)

    def _on_vsash_reset(self, _event: object = None) -> str:
        self._drag = None
        self.reset_layers_height()
        return "break"

    def _on_sash_release(self, _event: object = None) -> None:
        if self._drag is not None:
            self._drag = None
            self._save_prefs()

    # ---- side panel: scrolling and folding ----

    def _on_inner_configure(self, _event: object = None) -> None:
        try:
            self._update_scroll()
            if self._inner.winfo_reqheight() <= self._canvas.winfo_height():
                self._canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event: tk.Event) -> None:
        try:
            self._update_scroll(int(event.width))
            if self._inner.winfo_reqheight() <= int(event.height):
                self._canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def _update_scroll(self, canvas_width: int | None = None) -> None:
        """The contents fill the panel width; when a section needs more, the inner frame keeps its width, the
        canvas scrolls sideways and the horizontal scrollbar shows."""
        if canvas_width is None:
            canvas_width = int(self._canvas.winfo_width())
        canvas_width = max(canvas_width, 1)
        self._place_gap(canvas_width)
        need = int(self._inner.winfo_reqwidth())
        width = max(canvas_width, need)
        self._canvas.itemconfigure(self._window, width=width)
        self._canvas.configure(scrollregion=(0, 0, width, max(int(self._inner.winfo_reqheight()), 1)))
        if need > canvas_width:
            self._hscroll.grid()
        else:
            self._hscroll.grid_remove()
            self._canvas.xview_moveto(0.0)

    def _on_wheel(self, event: tk.Event) -> None:
        try:
            if not self.winfo_exists() or not self._panel_open:
                return
            target = self.winfo_containing(event.x_root, event.y_root)
            while target is not None and target is not self:
                target = target.master
            if target is None:
                return
            if self._inner.winfo_reqheight() <= self._canvas.winfo_height():
                return
            num = getattr(event, "num", 0)
            if num == 4:
                step = -1
            elif num == 5:
                step = 1
            else:
                delta = int(getattr(event, "delta", 0))
                if delta == 0:
                    return
                step = -1 if delta > 0 else 1
                if abs(delta) >= 120:  # Windows reports multiples of 120; macOS small steps
                    step = int(-delta / 120)
            self._canvas.yview_scroll(step, "units")
        except (tk.TclError, KeyError, AttributeError):
            pass

    @property
    def sections(self) -> dict[str, CollapsibleSection]:
        """The foldable sections by title, in panel order."""
        return dict(self._sections)

    @property
    def panel_open(self) -> bool:
        return self._panel_open

    def toggle_panel(self) -> None:
        self.set_panel_open(not self._panel_open)

    def set_panel_open(self, is_open: bool) -> None:
        is_open = bool(is_open)
        if is_open == self._panel_open:
            return
        self._panel_open = is_open
        if is_open:
            self._hsash.grid()
            self._wrap.grid()
            self._handle.configure(text="▸")
        else:
            self._hsash.grid_remove()
            self._wrap.grid_remove()
            self._handle.configure(text="◂")
        self._apply_width()  # open: the remembered width comes back
        self._after_fold()

    def _after_fold(self) -> None:
        # Refresh the scroll region, then run the viewport refit (the one bound to <Configure>) explicitly.
        self.after_idle(self._refit)
        if callable(self._on_fold):
            self.after_idle(self._on_fold)

    def _refit(self) -> None:
        """Re-read what the sections ask for: the inner frame is forced to the canvas width, so a wider
        section opened later raises no <Configure> of its own and the scrollbar would stay wrong."""
        try:
            self._inner.update_idletasks()
        except tk.TclError:
            return
        self._on_inner_configure()

    def required_width(self) -> int:
        """Smallest sensible width: the side panel as it is now plus a minimum viewport width."""
        return self.panel_width() + self.MIN_VIEWPORT_WIDTH

    def _sync_crosshair_state(self) -> None:
        """Colour, style, width and Gap follow the Crosshair check (their values stay)."""
        on = bool(self._crosshair_var.get())
        try:
            self._ch_swatch.configure(state="normal" if on else "disabled")
            for combo in (self._ch_style, self._ch_width):
                combo.configure(state="readonly" if on else "disabled")
            self._ch_gap.configure(state="normal" if on else "disabled")
        except tk.TclError:
            pass

    def _place_gap(self, canvas_width: int | None = None) -> None:
        """Gap goes to a second line (under the colour button) when the first does not fit; no loop:
        the choice depends only on the widths, and an unchanged choice does nothing."""
        try:
            if canvas_width is None:
                canvas_width = int(self._canvas.winfo_width())
            # The visible room: the canvas width less what lies between the inner frame and the control frame.
            around = max(0, int(self._inner.winfo_width()) - int(self.control_frame.winfo_width()))
            avail = int(canvas_width) - around - 2 * int(FRAME_PAD[0])
            if avail <= 20:
                return
            first = (self._ch_check, self._ch_swatch, self._ch_style, self._ch_width, self._ch_gap)
            need = sum(w.winfo_reqwidth() for w in first) + 4 * 4
            where = 1 if need > avail else 0
            if where == self._gap_line:
                return
            self._gap_line = where
            if where:
                self._ch_gap.grid_configure(row=1, column=1, columnspan=3, pady=(ROW_GAP, 0))
            else:
                self._ch_gap.grid_configure(row=0, column=4, columnspan=1, pady=0)
        except tk.TclError:
            pass

    def _align_sliders(self) -> None:
        try:
            opacity = self.layers_box.opacity_scale
            if not (self._zoom_scale.winfo_ismapped() and opacity.winfo_ismapped()):
                return
            zoom_end = self._zoom_scale.winfo_rootx() + self._zoom_scale.winfo_width()
            opacity_end = opacity.winfo_rootx() + opacity.winfo_width()
            diff = zoom_end - opacity_end
            if diff == 0:
                return
            inset = max(0, self._zoom_inset + diff)
            if inset == self._zoom_inset:
                return
            self._zoom_inset = inset
            self._zoom_box.grid_configure(padx=(0, inset))
        except tk.TclError:
            pass

    def _on_crosshair(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_crosshair_toggle", None)
        if callable(handler):
            handler(self._crosshair_var.get())

    @staticmethod
    def _read_crosshair_style(callbacks) -> dict:
        from brkraw_viewer.core.crosshair import normalize_crosshair_style
        getter = getattr(callbacks, "viewer_crosshair_style", None)
        try:
            raw = getter() if callable(getter) else None
        except Exception:
            raw = None
        return normalize_crosshair_style(raw)

    def crosshair_style(self) -> dict:
        return {
            "color": tuple(self._ch_color),
            "width": int(self._ch_width_var.get()),
            "style": self._ch_style_var.get(),
            "gap": bool(self._ch_gap_var.get()),
        }

    def _on_crosshair_style(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_crosshair_style_change", None)
        if callable(handler):
            handler(self.crosshair_style())

    def _pick_crosshair_colour(self, callbacks) -> None:
        from brkraw_viewer.ui.components import colour_picker
        rgb = colour_picker.ask_colour(self, "#%02x%02x%02x" % self._ch_color, "Crosshair colour")
        if rgb is None:
            return
        self._ch_color = tuple(int(c) for c in rgb)
        hexc = "#%02x%02x%02x" % self._ch_color
        self._ch_swatch.configure(bg=hexc, activebackground=hexc)
        self._on_crosshair_style(callbacks)

    def set_background(self, name: str) -> None:
        """The toggle follows the controller (no callback)."""
        if self._background_var.get() != name:
            self._background_var.set(name)

    def _on_background(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_background_change", None)
        if callable(handler):
            handler(self._background_var.get())

    def _on_rgb(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_rgb_toggle", None)
        if callable(handler):
            handler(self._rgb_var.get())

    def _on_zoom(self, value: str) -> None:
        if self._suspend_zoom:
            return
        val = float(value)
        self._zoom_entry_var.set(f"{val:.2f}")
        handler = getattr(self._callbacks, "on_viewer_zoom_change", None)
        if callable(handler):
            handler(val)

    def _on_zoom_entry(self, _event: tk.Event) -> None:
        try:
            val = float(self._zoom_entry_var.get())
            self._zoom_scale.set(val) 
        except ValueError:
            pass

    def set_zoom_value(self, value: float) -> None:
        self._suspend_zoom = True
        try:
            self._zoom_scale.set(float(value))
            self._zoom_entry_var.set(f"{float(value):.2f}")
        finally:
            self._suspend_zoom = False

    @staticmethod
    def _read_direction_labels(callbacks) -> bool:
        getter = getattr(callbacks, "viewport_layout_pref", None)
        try:
            pref = getter() if callable(getter) else {}
            value = pref.get("labels", True) if isinstance(pref, dict) else True
        except Exception:
            return True
        return value if isinstance(value, bool) else True

    def set_direction_labels(self, enabled: bool) -> None:
        """The checkbox follows a change made by the API (no callback)."""
        self._dir_labels_var.set(bool(enabled))

    def _on_direction_labels(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_direction_labels_change", None)
        if callable(handler):
            handler(bool(self._dir_labels_var.get()))

    def _on_flip(self, callbacks, axis: str) -> None:
        var = getattr(self, f"_flip_{axis}_var", None)
        if var is None:
            return
        handler = getattr(callbacks, "on_viewer_flip_change", None)
        if callable(handler):
            handler(axis, var.get())

    def set_flip_values(self, x: bool, y: bool, z: bool) -> None:
        self._flip_x_var.set(bool(x))
        self._flip_y_var.set(bool(y))
        self._flip_z_var.set(bool(z))

    def _on_space(self, callbacks, value: str) -> None:
        handler = getattr(callbacks, "on_viewer_space_change", None)
        if callable(handler):
            handler(value)

    def _on_subject_reset(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_subject_reset", None)
        if callable(handler):
            handler()

    def _on_subject_change(self, callbacks) -> None:
        handler = getattr(callbacks, "on_viewer_subject_change", None)
        if callable(handler):
            handler(
                self._subject_type_var.get(),
                self._pose_primary_var.get(),
                self._pose_secondary_var.get(),
            )

    def set_space(self, space: str) -> None:
        """Show the space in use on the buttons; the variable is set only, no change handler runs."""
        if space in self._space_radios and str(self._space_var.get()) != space:
            self._space_var.set(space)

    def set_space_locked(self, locked: bool, tooltip: str = "") -> None:
        """Fix the Space choice to subject_ras (raw and scanner disabled) while a NIfTI is part of the view."""
        for value in ("raw", "scanner"):
            radio = self._space_radios.get(value)
            if radio is not None:
                radio.configure(state="disabled" if locked else "normal")
        self.space_lock_tip = tooltip if locked else ""
        if locked:
            self._space_var.set("subject_ras")
        self._bind_space_tip(locked, tooltip)

    def _bind_space_tip(self, locked: bool, text: str) -> None:
        tip = getattr(self, "_space_tip", None)
        if tip is None:
            self._space_tip = {"win": None, "after": None}
            for radio in self._space_radios.values():
                radio.bind("<Enter>", lambda e: self._show_space_tip(e), add="+")
                radio.bind("<Leave>", lambda e: self._hide_space_tip(), add="+")
        if not locked:
            self._hide_space_tip()

    def _show_space_tip(self, event) -> None:
        text = self.space_lock_tip
        self._hide_space_tip()
        if not text:
            return
        try:
            win = tk.Toplevel(self)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 14}")
            tk.Label(win, text=text, background="#ffffe0", relief="solid", borderwidth=1, padx=4).pack()
            self._space_tip["win"] = win
        except tk.TclError:
            self._space_tip["win"] = None

    def _hide_space_tip(self) -> None:
        tip = getattr(self, "_space_tip", None)
        if tip and tip.get("win") is not None:
            try:
                tip["win"].destroy()
            except tk.TclError:
                pass
            tip["win"] = None

    def set_subject_enabled(self, enabled: bool) -> None:
        state = "readonly" if enabled else "disabled"
        self._subject_type_combo.configure(state=state)
        self._pose_primary_combo.configure(state=state)
        self._pose_secondary_combo.configure(state=state)

    def set_subject_values(self, subject_type: str, pose_primary: str, pose_secondary: str) -> None:
        if subject_type:
            self._subject_type_var.set(subject_type)
        if pose_primary:
            self._pose_primary_var.set(pose_primary)
        if pose_secondary:
            self._pose_secondary_var.set(pose_secondary)

    def set_rgb_state(self, *, enabled: bool, active: bool) -> None:
        """The RGB indicator: hidden for data that is not RGB, else shown with the current state."""
        self._rgb_var.set(bool(active))
        try:
            if enabled:
                self._rgb_check.grid()
            else:
                self._rgb_check.grid_remove()
        except Exception:
            pass

    def set_value_display(self, value_text: str, *, plot_enabled: bool) -> None:
        """The ROI tool box only needs to know whether the crosshair voxel has a timecourse (Plot target)."""
        self.tool_box.set_voxel_plot(plot_enabled)

    def set_controls_enabled(self, enabled: bool) -> None:
        target_state = "normal" if enabled else "disabled"
        def _recursive_set(widget):
            try:
                if isinstance(widget, ttk.Combobox):
                    widget.configure(state="readonly" if enabled else "disabled")
                elif isinstance(widget, (ttk.Entry, tk.Entry, ttk.Button, ttk.Checkbutton, ttk.Radiobutton, tk.Scale)):
                    widget.configure(state=target_state)
            except Exception: pass
            for child in widget.winfo_children():
                _recursive_set(child)
        if hasattr(self, "orientation_frame"):
            _recursive_set(self.orientation_frame)
        if hasattr(self, "control_frame"):
            _recursive_set(self.control_frame)
            self._sync_crosshair_state()  # the settings still follow the Crosshair check
            try:
                self.layers_box._refresh_opacity()  # the Opacity field follows the layer, not this switch
                if enabled:
                    self.layers_box.colormap_card.sync_states()  # the negative row follows its switch
            except Exception:
                pass


ViewerSidePanel = ViewerTopPanel
