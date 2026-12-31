from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox
from typing import Optional

from brkraw_viewer.core import movie as mv
from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.ui.components.color_bar import ColorBar
from brkraw_viewer.ui.components.column_fit import fit_name, style_font
from brkraw_viewer.ui import icons
from brkraw_viewer.utils import debug_log
from brkraw_viewer.core.roi import RoiDrag, plane_axis, roi_extent
from brkraw_viewer.ui.components.refit import Refit
from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.position_box import PositionBox
from brkraw_viewer.ui.components.viewport import ViewportCanvas
from brkraw_viewer.ui.tabs.viewer.layout import compact
from brkraw_viewer.core.background import normalize_background
from brkraw_viewer.ui.tabs.viewer.movie_dialog import MovieExportDialog
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button, make_icon
from brkraw_viewer.ui.tabs.viewer.playback import DEFAULT_FPS, FramePlayer, clamp_fps
from brkraw_viewer.ui.tabs.viewer.mosaic import ORIENTATIONS, MosaicControls, MosaicView, click_indices
from brkraw_viewer.ui.tabs.viewer.roi_tool_box import RoiToolBox
from brkraw_viewer.ui.tabs.viewer.timecourse_panel import TimecoursePanel
from brkraw_viewer.ui.tabs.viewer.view3d import View3DPane
from brkraw_viewer.ui.tabs.viewer.viewport_layout import ViewportLayout, cell_map, visible_axes
from brkraw_viewer.ui.tabs.viewer.registration_box import RegistrationBar, RegistrationHandles


FRAME_SLIDER_FULL = 160
FRAME_SLIDER_MIN = 70
AXIS_SLIDER_MIN = 70  # narrower than this beside the other controls: the Y, Z and X boxes get their own line
AXIS_SLIDER_FLOOR = 24  # on that line the sliders narrow down to this; then the entries narrow
AXIS_ENTRY_MIN_CHARS = 3
AXIS_KNOB_MIN = 10  # the knob of the narrowest slider, so that it can still be moved
LOAD_BOX_PAD = 8
LOAD_LINE_GAP = 10
NAME_FLOOR_CHARS = 12  # what a name from the data under the views is sure of, in "0" widths
FRAME_TEXT_FLOOR_CHARS = 20  # the same for the group indices of the shown frame
NEEDS_FULL_LOAD = "needs Full load"  # tooltip of a control that is off in preview
POSITION_CHARS = 7  # width of a slice field that shows mm ("-123.45"): fixed, so nothing jumps


class ViewerRightPanel(ttk.Frame):
    TC_OPEN_HEIGHT = 330

    def __init__(self, parent: tk.Misc, *, callbacks, tool_box: Optional[RoiToolBox] = None) -> None:
        super().__init__(parent)
        self._callbacks = callbacks
        # the one refit step of the views, the mosaic, the axis boxes and the load box
        self._refit = Refit(self, self._draw_views, layout=self._lay_out, name="viewer-host")
        self._refit_forced = False  # asked for without a size change (layout, fold)
        self._stepped: dict = {}  # axis -> the index playback or an export set (an echo of it is not a manual edit)
        # wheel steps that wait to be drawn: axis -> (index before the first of them, wanted index)
        self._wheel: dict = {}
        self._wheel_scene = None  # what they belong to (viewer_wheel_state)
        self._wheel_applying = False
        self._wheel_job = Refit(self, self._apply_wheel, name="wheel")  # one draw when Tk is idle
        self._arrows: list = []  # (scale, var, left, right) of every slider row
        self._row_parts: dict = {}  # scale -> (entry, tooltips) of a slider row below the viewports
        self._gated: set = set()  # scales that are off until a Full load
        self._last_click_plane: Optional[str] = None
        self._movie_dialog: Optional[MovieExportDialog] = None
        self._axis_counts = {"x": 1, "y": 1, "z": 1}
        self._value_var = tk.StringVar(master=self, value="[ - ]")
        self._dense = compact(self)  # large fonts: narrower slider rows and bottom bar
        entry_chars = 4 if self._dense else 5  # of the slice, frame and slicepack entries
        tight = 2 if self._dense else 4  # the gap after a slider row's label and entry
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        axis_bar = ttk.LabelFrame(self, text="")
        axis_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        axis_bar.columnconfigure(0, weight=1, uniform="axes")
        axis_bar.columnconfigure(1, weight=1, uniform="axes")
        axis_bar.columnconfigure(2, weight=1, uniform="axes")
        axis_bar.columnconfigure(3, weight=0)  # the "3D" pick (single layout only)
        axis_bar.columnconfigure(4, weight=0)  # the position choice and its zero button
        axis_bar.columnconfigure(5, weight=0)  # layout toggles
        self._axis_boxes: dict = {}
        self._axis_labels: dict = {}
        self._axis_entries: dict = {}
        self._axis_vars: dict = {}  # axis -> the slice number, shared with the scale
        self._axis_texts: dict = {}  # axis -> the field's own text: a scale's variable refuses an empty field
        self._axis_shown: dict = {}  # axis -> the text (number or mm) last written into it
        self._position: dict = {}  # what the controller last said about the position
        self._entry_chars = entry_chars
        self._axis_tight = tight
        self._axis_fixed: dict = {}  # axis -> what stands beside its scale: (label, entry, "<", ">")
        # second line of a narrow bar: one slot per slider, placed over its view by ``_align_axis_row``. Placed
        # slots ask for no width, so the line never widens the bar. Made before the boxes: they are drawn above it.
        self._axis_row = ttk.Frame(axis_bar)
        self._axis_slots: dict = {}
        for name in "yzx":
            slot = ttk.Frame(self._axis_row)
            slot.columnconfigure(0, weight=1)
            slot.grid_propagate(False)
            self._axis_slots[name] = slot
        self._axis_place: Optional[tuple] = None  # (shown axes, single, narrow, wrap) of the present grid

        def _axis_box(parent: tk.Misc, axis: str, var: tk.IntVar, on_change, column: int):
            pad_x = (0, 4 if self._dense else 6) if column < 2 else (0, 0)
            box = ttk.Frame(parent)
            box.grid(row=0, column=column, sticky="new", padx=pad_x)
            box.columnconfigure(0, weight=1)

            row = ttk.Frame(box)
            row.grid(row=0, column=0, sticky="ew", pady=4)
            # label, entry, "<", scale, ">": only the scale's column has weight, so a narrow box
            # narrows the scale and never the arrows
            row.columnconfigure(3, weight=1)
            lbl = ttk.Label(row, text=axis)
            lbl.grid(row=0, column=0, padx=(0, tight))
            self._axis_boxes[axis.lower()] = box
            self._axis_labels[axis.lower()] = lbl

            self._axis_vars[axis.lower()] = var
            self._axis_texts[axis.lower()] = tk.StringVar(master=self, value=str(var.get()))
            self._axis_shown[axis.lower()] = str(var.get())
            # before the scale takes the variable: Tk calls the newest trace first, so the scale has
            # already brought the number into its range
            var.trace_add("write", lambda *_: self._show_number(axis.lower()))

            def _on_entry(_event):
                if self._position_fields():
                    self._on_position_entry(callbacks, axis.lower())
                    return
                try:
                    self._on_number_entry(axis.lower(), on_change)
                except Exception:
                    pass

            entry = ttk.Entry(row, textvariable=self._axis_texts[axis.lower()], width=entry_chars)
            entry.grid(row=0, column=1, padx=(0, tight))
            entry.bind("<Return>", _on_entry)
            entry.bind("<FocusOut>", _on_entry)
            self._axis_entries[axis.lower()] = entry

            left = self._arrow_button(row, "<")
            left.grid(row=0, column=2)
            scale = tk.Scale(
                row,
                from_=0,
                to=0,
                orient=tk.HORIZONTAL,
                showvalue=False,
                command=on_change,
                length=40,
            )
            scale.grid(row=0, column=3, sticky="ew")
            scale.configure(variable=var)
            right = self._arrow_button(row, ">")
            right.grid(row=0, column=4)
            self._axis_fixed[axis.lower()] = (lbl, entry, left, right)
            self._register_arrows(scale, var, on_change, left, right)
            return scale

        self._x_var = tk.IntVar(master=self, value=0)
        self._y_var = tk.IntVar(master=self, value=0)
        self._z_var = tk.IntVar(master=self, value=0)

        self._y_scale = _axis_box(axis_bar, "Y", self._y_var, lambda v: self._on_axis(callbacks, "y", v), 0)
        self._z_scale = _axis_box(axis_bar, "Z", self._z_var, lambda v: self._on_axis(callbacks, "z", v), 1)
        self._x_scale = _axis_box(axis_bar, "X", self._x_var, lambda v: self._on_axis(callbacks, "x", v), 2)
        self._axis_scales = {"y": self._y_scale, "z": self._z_scale, "x": self._x_scale}
        self._axis_knob = int(str(self._y_scale.cget("sliderlength")))
        entry_font = str(self._axis_entries["y"].cget("font")) or "TkTextFont"
        self._entry_char_px = max(int(self.tk.call("font", "measure", entry_font, "-displayof", self, "0")), 1)

        # the view picker (single layout only): Y Z X 3D, always on screen, left of the layout icons
        self._picker = ttk.Frame(axis_bar)
        self._picker.grid(row=0, column=3, sticky="e", padx=(6, 0))
        self._picker_buttons: dict = {}
        tips = {"y": "Show the X-Z view", "z": "Show the X-Y view", "x": "Show the Z-Y view", "3d": "Show the 3D view"}
        for key, text in (("y", "Y"), ("z", "Z"), ("x", "X"), ("3d", "3D")):
            btn = tk.Label(self._picker, text=text, width=2, relief=tk.RAISED, borderwidth=1, cursor="hand2")
            btn.pack(side=tk.LEFT, padx=1)
            btn.bind("<Button-1>", lambda _e, a=key: self._pick_axis(a))
            Tooltip(btn, tips[key])
            self._picker_buttons[key] = btn
        self._normal_bg = self._picker_buttons["y"].cget("background")
        self._normal_fg = self._picker_buttons["y"].cget("foreground")
        self._label_3d = self._picker_buttons["3d"]
        self._axis_labels["3d"] = self._label_3d

        # The ROI tool box lives in the top row (the tab passes it in); it decides who owns the mouse:
        # Crosshair, Selection (square ROI drag; sticky until another mode or Esc) or painting (Segment tool section)
        # (left paints, right erases).
        self._roi_drag = RoiDrag()
        self._roi_previewed = False
        self._roi_tool_var = tk.StringVar(master=self, value="off")  # the drag tool in effect; this window's root
        self._stroke_button: Optional[int] = None
        self._tool_box = tool_box if tool_box is not None else RoiToolBox(self, callbacks=callbacks)
        self._paint = self._tool_box.paint
        self._paint.set_outline_sink(self._draw_outline)
        self._registration = RegistrationHandles(self, callbacks)  # the frame and handles of the mode
        self._tool_box.set_listener(self._on_tool_mode)

        # viewports on top, the collapsible Timecourse panel under them, in a resizable vertical split
        self._split = ttk.PanedWindow(self, orient=tk.VERTICAL)
        self._split.grid(row=1, column=0, sticky="nsew")
        # The upper pane holds the views and, right of them, the color bar: the bar is as high as the views,
        # and the handle and the Timecourse panel take the full width under it.
        view_pane = ttk.Frame(self._split)
        view_pane.columnconfigure(0, weight=1)
        view_pane.rowconfigure(0, weight=0)  # the registration bar, shown in the mode only
        view_pane.rowconfigure(1, weight=1)
        self.registration_bar = RegistrationBar(view_pane, callbacks=callbacks)
        self.registration_bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.registration_bar.grid_remove()
        self._split.add(view_pane, weight=1)
        viewer_host = ttk.Frame(view_pane)
        viewer_host.grid(row=1, column=0, sticky="nsew")
        self.view_host = viewer_host
        self.color_bar = ColorBar(view_pane)  # of the selected layer; hidden until switched on
        self.color_bar.grid(row=1, column=1, sticky="ns", padx=(4, 0))
        self.color_bar.grid_remove()
        viewer_host.bind("<Configure>", self._on_resize)
        self.timecourse = TimecoursePanel(
            self._split,
            on_select=self._tc_cb("on_viewer_timecourse_select"),
            on_delete=self._tc_cb("on_viewer_timecourse_delete"),
            on_add=self._tc_cb("on_viewer_roi_add"),
            on_click=self._tc_cb("on_viewer_timecourse_click"),
        )
        self._split.add(self.timecourse, weight=0)
        self._tc_open_height = self.TC_OPEN_HEIGHT  # the handle and the tab strip take a little more than the old header
        self._tc_pending: Optional[dict] = None  # a restored state that waits for the split to have a size
        self._tc_job: Optional[str] = None
        self.timecourse.on_fold = self._on_timecourse_fold

        self._xz = ViewportCanvas(viewer_host)
        self._xy = ViewportCanvas(viewer_host)
        self._zy = ViewportCanvas(viewer_host)

        self._layout = ViewportLayout(
            viewer_host, {"y": self._xz, "z": self._xy, "x": self._zy},
            callbacks=callbacks, on_change=self._on_layout_change,
            pane3d=lambda host: View3DPane(host, callbacks=callbacks),
        )
        self.pane3d: View3DPane = self._layout.pane3d  # type: ignore[assignment]
        self._position_box = PositionBox(
            axis_bar, on_mode=lambda mode: self._position_call("on_viewer_position_mode", mode),
            on_zero=lambda: self._position_call("on_viewer_position_zero"),
        )
        self._position_box.grid(row=0, column=4, sticky="ne", padx=(6, 0), pady=4)
        self._layout.make_toggles(axis_bar).grid(row=0, column=5, sticky="e", padx=(6, 6))
        axis_bar.bind("<Configure>", lambda _e: self._refit.mark(), add="+")
        self._mosaic = MosaicView(viewer_host, on_click=self._on_mosaic_click, on_capture=self._on_mosaic_capture)
        self._mosaic.refit = self._refit
        self._mosaic_controls = MosaicControls(axis_bar, on_change=self._on_mosaic_change)
        self._mosaic_controls.grid(row=0, column=0, columnspan=3, sticky="w", padx=(4, 0), pady=4)
        self._mosaic_controls.grid_remove()
        self._layout.set_mosaic_widget(self._mosaic)
        self._stroke_tile: Optional[ViewportCanvas] = None  # the mosaic tile a stroke started on
        self._roi_tile: Optional[tuple] = None  # (tile, slice index) of a ROI drag on a mosaic tile
        self._rois_drawn: list = []  # the controller's ROI outlines, for the tiles
        self._roi_slices: dict = {}  # ROI id -> (axis, first slice, last slice)
        self._tile_voxels: list = []  # (x, y, z) of the shown scan at each shown tile's slice
        self._outline_tile: Optional[ViewportCanvas] = None  # the tile that draws the lasso outline
        self._follow: Optional[dict] = None  # the drawing press whose release moves the crosshair
        self._last_brush: Optional[tuple] = None  # (view, event) of the last pointer move
        self._mosaic.set_tile_binder(self._bind_tile)
        self._last_set_views: Optional[dict] = None
        self._background = "black"
        getter = getattr(callbacks, "viewer_background", None)
        if callable(getter):
            self.set_background(getter())
        self._on_layout_change(resize=False)
        self._xz.set_click_callback(lambda r, c: self._on_view_click("xz", r, c))
        self._xy.set_click_callback(lambda r, c: self._on_view_click("xy", r, c))
        self._zy.set_click_callback(lambda r, c: self._on_view_click("zy", r, c))
        self._xz.set_scroll_callback(lambda d: self._on_view_scroll("xz", d))
        self._xy.set_scroll_callback(lambda d: self._on_view_scroll("xy", d))
        self._zy.set_scroll_callback(lambda d: self._on_view_scroll("zy", d))
        self._last_zoom_source: Optional[str] = None
        self._xz.set_zoom_callback(lambda delta, rc: self._on_view_zoom("xz", delta, rc))
        self._xy.set_zoom_callback(lambda delta, rc: self._on_view_zoom("xy", delta, rc))
        self._zy.set_zoom_callback(lambda delta, rc: self._on_view_zoom("zy", delta, rc))
        for vp in (self._xz, self._xy, self._zy):
            vp.refit = self._refit
        self._xz.set_capture_callback(lambda: self._on_view_capture("xz", self._xz))
        self._xy.set_capture_callback(lambda: self._on_view_capture("xy", self._xy))
        self._zy.set_capture_callback(lambda: self._on_view_capture("zy", self._zy))

        self._views = {"xz": self._xz, "xy": self._xy, "zy": self._zy}
        for plane, vp in self._views.items():
            vp.debug_name = plane
            vp.bind_canvas("<ButtonPress-1>", lambda e, p=plane: self._on_tool_press(p, e, 1))
            vp.bind_canvas("<B1-Motion>", lambda e, p=plane: self._on_tool_move(p, e, 1))
            vp.bind_canvas("<ButtonRelease-1>", lambda e, p=plane: self._on_tool_release(p, e, 1))
            erase_buttons = [3]
            if self.tk.call("tk", "windowingsystem") == "aqua":
                erase_buttons.append(2)  # the right button is Button-2 on macOS
            for n in erase_buttons:
                vp.bind_canvas(f"<ButtonPress-{n}>", lambda e, p=plane, n=n: self._on_tool_press(p, e, n))
                vp.bind_canvas(f"<B{n}-Motion>", lambda e, p=plane, n=n: self._on_tool_move(p, e, n))
                vp.bind_canvas(f"<ButtonRelease-{n}>", lambda e, p=plane, n=n: self._on_tool_release(p, e, n))
            for n in erase_buttons:
                vp.bind_canvas(f"<Double-ButtonPress-{n}>", lambda e, p=plane, n=n: self._on_window_reset(p, n))
            vp.bind_canvas("<Double-ButtonPress-1>", lambda e, p=plane: self._on_tool_double(p, e))
            vp.bind_canvas("<bracketleft>", lambda _e: self._on_brush_key(-1))  # [ shrinks the brush
            vp.bind_canvas("<bracketright>", lambda _e: self._on_brush_key(1))  # ] grows it
            vp.bind_canvas("<Motion>", lambda e, p=plane: self._on_brush_cursor(p, e))
            vp.bind_canvas("<Motion>", lambda e, p=plane: self._registration.hover(p, e))
            vp.bind_canvas("<Leave>", lambda _e, p=plane: self._views[p].clear_brush_preview())
            vp.bind_canvas("<Leave>", lambda _e, p=plane: self._registration.leave(p))
            vp.bind_canvas("<Enter>", lambda _e, p=plane: self._focus_canvas(p))

        # The bar is placed in a room whose requested width does not count the load box, so the width the box is
        # placed by cannot change with that place.
        self._bar_room = ttk.Frame(self)
        self._bar_room.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        bottom_bar = ttk.Frame(self._bar_room)
        bottom_bar.place(x=0, y=0, relwidth=1.0)
        bottom_bar.columnconfigure(0, weight=0)
        bottom_bar.columnconfigure(1, weight=1)
        bottom_bar.columnconfigure(2, weight=0)
        bottom_bar.columnconfigure(3, weight=0)
        
        frame_inner = ttk.Frame(bottom_bar)
        frame_inner.grid(row=0, column=0, sticky="w")
        self._frame_var = tk.IntVar(master=self, value=0)
        frame_row, self._frame_scale = self._create_slider_row(
            frame_inner, "Frame", self._frame_var, 
            lambda v: self._on_frame(callbacks, v), length=160
        )
        frame_row.pack(side=tk.LEFT)
        self._frame_row = frame_row
        self._build_playback(frame_inner, callbacks)
        self._frame_name_label = frame_row.winfo_children()[0]
        # Scans with several frame groups (5 or more dimensions): the flatten toggle and the label of the shown frame.
        self._flatten_var = tk.BooleanVar(master=self, value=False)
        self._flatten_check = ttk.Checkbutton(
            frame_inner, text="Flatten frame groups", variable=self._flatten_var,
            command=lambda: self._on_flatten(callbacks),
        )
        self._fg_label_var = tk.StringVar(master=self, value="")
        self._fg_label = ttk.Label(frame_inner, textvariable=self._fg_label_var)
        self._fg_visible = False
        self._extra_names: tuple = ()
        # names from the data: whole texts, and the tooltips that say them where they are cut
        self._frame_name = ""
        self._fg_text = ""
        self._frame_name_tip = Tooltip(self._frame_name_label, "")
        self._fg_tip = Tooltip(self._fg_label, "")
        self._extra_name_labels: list = []  # (label, tooltip) of each extra dimension slider

        extra_frame = ttk.Frame(bottom_bar)
        extra_frame.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self._extra_frame = extra_frame
        self._extra_dim_vars: list[tk.IntVar] = []
        self._extra_dim_scales: list[tk.Scale] = []

        slicepack_box = ttk.Frame(bottom_bar)
        slicepack_box.grid(row=0, column=2, sticky="e")
        self._slicepack_var = tk.IntVar(master=self, value=0)
        sp_row, self._slicepack_scale = self._create_slider_row(
            slicepack_box, "Slicepack", self._slicepack_var,
            lambda v: self._on_slicepack(callbacks, v), length=160
        )
        sp_row.pack(side=tk.LEFT)

        # Preview first: the badge and the Full load button sit left of the Frame label (the progress bar with
        # Cancel replace them while loading); the notice has its own line below.
        load_box = ttk.Frame(bottom_bar)
        self._load_badge = ttk.Label(load_box, text="")
        self._full_button = ttk.Button(
            load_box, text="Full load", command=lambda: self._call(callbacks, "on_viewer_full_load")
        )
        self._full_progress = ttk.Progressbar(load_box, orient="horizontal", length=90, mode="determinate", maximum=100)
        self._cancel_button = ttk.Button(
            load_box, text="Cancel", command=lambda: self._call(callbacks, "on_viewer_full_load_cancel")
        )
        self._load_notice = ttk.Label(bottom_bar, text="")
        if self._dense:
            self._load_badge.configure(font="TkSmallCaptionFont")
            for button in (self._full_button, self._cancel_button):
                button.configure(width=0, style="FrameRow.TButton")  # only as wide as its text
        self._bottom_bar = bottom_bar
        self._load_box = load_box
        self._load_wrapped = False
        self._load_mode = "none"
        self._frame_inner = frame_inner
        self._extra_frame_ref = extra_frame
        self._slicepack_ref = slicepack_box
        for widget in (bottom_bar, frame_inner, extra_frame, slicepack_box, load_box, self._bar_room):
            widget.bind("<Configure>", lambda _e: self._refit.mark(), add="+")
        self._win_drag: Optional[dict] = None  # the canvas window drag (the Window bar is gone, spec G)

        self._slicepack_box = slicepack_box
        self._frame_box = frame_inner
        self._bottom_bar = bottom_bar
        self._frames_count = 1
        self._slicepacks_count = 1

        self._last_indices: Optional[tuple[int, int, int]] = None
        self._suspend_callbacks = False
        # Esc and Ctrl+Z act from anywhere in the main window (the views are part of it)
        self.winfo_toplevel().bind("<Escape>", self._on_window_escape, add="+")
        self.winfo_toplevel().bind("<Control-z>", self._on_window_undo, add="+")
        for sequence in ("<Control-y>", "<Control-Z>"):
            self.winfo_toplevel().bind(sequence, self._on_window_redo, add="+")

        # last: the gate it runs reads the counts and rows set above
        self.set_load_state({"mode": "none"})

    # ----- window / level of the base image -----

    def set_window(self, vmin: float, vmax: float, lo: float, hi: float, *, auto: bool = True) -> None:
        """Kept for the controller's push; the range now lives in the Layer box (spec G removed the Window bar)."""
        return None

    def set_colorbar(self, spec: Optional[dict]) -> None:
        """Show the color bar right of the views for a ``core.colorbar`` spec; None hides it."""
        self.color_bar.set_spec(spec)
        if spec is None:
            self.color_bar.grid_remove()
        else:
            self.color_bar.grid()

    def color_bar_size(self) -> Optional[tuple]:
        """(width, height) of the color bar on the screen, None while it is not shown."""
        bar = self.color_bar
        if not bar.winfo_ismapped() or bar.winfo_height() <= 1:
            return None
        return int(bar.winfo_width()), int(bar.winfo_height())

    def _on_window_auto(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_window_reset", None)
        if callable(handler):
            handler()

    def _window_button(self, button: int) -> bool:
        """A non-left press that drives the window (not the eraser of the drawing tool)."""
        return button != 1 and self._tool_box.mode != "drawing"

    def _on_window_reset(self, plane: str, button: int) -> None:
        if self._window_button(button):
            self._win_drag = None
            self._on_window_auto()

    def _window_press(self, event) -> None:
        handler = getattr(self._callbacks, "current_window", None)
        base = handler() if callable(handler) else None
        self._win_drag = None if base is None else {"x": int(event.x), "y": int(event.y), "base": tuple(base)}

    def _window_move(self, event) -> None:
        drag = self._win_drag
        handler = getattr(self._callbacks, "on_viewer_window_drag", None)
        if drag is None or not callable(handler):
            return
        handler(drag["base"], int(event.x) - drag["x"], int(event.y) - drag["y"])

    def _create_slider_row(self, parent: tk.Misc, label: str, var: tk.IntVar, command, length: int = 140) -> tuple[ttk.Frame, tk.Scale]:
        row = ttk.Frame(parent)
        tight = 2 if self._dense else 4
        ttk.Label(row, text=label).pack(side=tk.LEFT, padx=(0, tight))
        
        def _on_entry(_event):
            try:
                val = var.get()
                command(val)
            except Exception:
                pass

        entry = ttk.Entry(row, textvariable=var, width=4 if self._dense else 5)
        entry.pack(side=tk.LEFT, padx=(0, tight))
        entry.bind("<Return>", _on_entry)
        entry.bind("<FocusOut>", _on_entry)

        left = self._arrow_button(row, "<")
        left.pack(side=tk.LEFT)
        scale = tk.Scale(
            row,
            from_=0,
            to=0,
            orient=tk.HORIZONTAL,
            showvalue=False,
            command=command,
            length=length,
        )
        scale.pack(side=tk.LEFT)
        scale.configure(variable=var)
        right = self._arrow_button(row, ">")
        right.pack(side=tk.LEFT)
        self._register_arrows(scale, var, command, left, right)
        self._row_parts[scale] = (entry, [Tooltip(w, "") for w in (entry, left, scale, right)])
        return row, scale

    # ----- slider arrows -----

    ARROW_REPEAT_DELAY_MS = 400
    ARROW_REPEAT_INTERVAL_MS = 60

    def _arrow_button(self, parent: tk.Misc, text: str) -> tk.Button:
        """A small step button; holding it repeats (own timer, see ``_bind_hold_repeat``)."""
        return tk.Button(parent, text=text, width=1, padx=1 if self._dense else 2, pady=0, takefocus=0)

    def _register_arrows(self, scale, var, command, left, right) -> None:
        self._bind_hold_repeat(left, lambda: self._step_slider(scale, var, command, -1))
        self._bind_hold_repeat(right, lambda: self._step_slider(scale, var, command, 1))
        self._arrows = [a for a in self._arrows if a[0].winfo_exists()]
        self._arrows.append((scale, var, left, right))
        self._refresh_arrows()

    def _bind_hold_repeat(self, button: tk.Button, step) -> None:
        """Press steps once, then after 400 ms every 60 ms until release, leave or the range end.

        Own timer: Tk's repeatdelay/repeatinterval is not reliable under Xvfb. The bindings only
        route to ``_arrow_press`` / ``_arrow_release``. A real click also fires the button
        command on release; ``fired`` keeps that from stepping twice. ``step`` returns True
        when the value moved.
        """
        if not hasattr(self, "_hold"):
            self._hold = {}
        self._hold[button] = {"job": None, "fired": False, "step": step}

        def on_command() -> None:
            st = self._hold[button]
            if st["fired"]:
                st["fired"] = False
                return
            st["step"]()

        button.configure(command=on_command)
        button.bind("<ButtonPress-1>", lambda _e: self._arrow_press(button), add="+")
        button.bind("<ButtonRelease-1>", lambda _e: self._arrow_release(button), add="+")
        button.bind("<Leave>", lambda _e: self._arrow_cancel(button), add="+")

    def _arrow_cancel(self, button) -> None:
        st = self._hold.get(button)
        if st and st["job"] is not None:
            try:
                button.after_cancel(st["job"])
            except tk.TclError:
                pass
            st["job"] = None

    def _arrow_tick(self, button) -> None:
        st = self._hold[button]
        st["job"] = None
        try:
            if str(button.cget("state")) == "disabled":
                return
            if not st["step"]():  # clamp reached: stop instead of ticking as a no-op
                return
            st["job"] = button.after(self.ARROW_REPEAT_INTERVAL_MS, lambda: self._arrow_tick(button))
        except tk.TclError:
            st["job"] = None

    def _arrow_press(self, button) -> None:
        st = self._hold[button]
        if str(button.cget("state")) == "disabled":
            return
        self._arrow_cancel(button)
        st["fired"] = True
        if st["step"]():
            st["job"] = button.after(self.ARROW_REPEAT_DELAY_MS, lambda: self._arrow_tick(button))

    def _arrow_release(self, button) -> None:
        self._arrow_cancel(button)
        st = self._hold[button]
        button.after_idle(lambda: st.update(fired=False))

    @staticmethod
    def _slider_range(scale) -> tuple:
        return int(float(scale.cget("from"))), int(float(scale.cget("to")))

    def _step_slider(self, scale, var, command, delta: int) -> bool:
        """One index per click, clamped to the range (no wrap)."""
        self.flush_wheel()
        lo, hi = self._slider_range(scale)
        try:
            cur = int(var.get())
        except (tk.TclError, ValueError):
            cur = lo
        new = min(max(cur + int(delta), lo), hi)
        if new == cur:
            return False
        var.set(new)
        command(str(new))
        return True

    def _refresh_arrows(self) -> None:
        """Arrows are disabled while the slider holds one value."""
        alive = []
        for scale, var, left, right in self._arrows:
            try:
                lo, hi = self._slider_range(scale)
                state = tk.NORMAL if hi > lo and scale not in self._gated else tk.DISABLED
                left.configure(state=state)
                right.configure(state=state)
                alive.append((scale, var, left, right))
            except tk.TclError:
                continue
        self._arrows = alive

    # ----- playback and movie export (the Frame row; the stepped axis is Frame, X, Y or Z) -----

    def _build_playback(self, parent: tk.Misc, callbacks) -> None:
        """Play/pause, speed (fps), the axis to step and Save movie, right of the Frame slider."""
        getter = getattr(callbacks, "viewer_playback_fps", None)
        try:
            fps = clamp_fps(getter()) if callable(getter) else DEFAULT_FPS
        except Exception:
            fps = DEFAULT_FPS
        self._fps_var = tk.IntVar(master=self, value=fps)
        self._play_axis_var = tk.StringVar(master=self, value=mv.AXIS_LABELS[mv.DEFAULT_AXIS])
        box = ttk.Frame(parent.master)  # a child of the bar, so that it can go to a line of its own
        gap = 2 if self._dense else 4
        box.pack(side=tk.LEFT, padx=(2 * gap, 0), in_=parent)
        self._play_box = box
        self.play_button = icon_button(box, "play", "Play", self._toggle_play)
        self.play_button.pack(side=tk.LEFT, padx=(0, gap))
        self.stop_button = icon_button(box, "stop", "Stop", self._stop_play)
        self.stop_button.pack(side=tk.LEFT, padx=(0, gap))
        ttk.Label(box, text="fps").pack(side=tk.LEFT, padx=(0, 2))
        self.fps_spin = ttk.Spinbox(box, from_=1, to=60, width=2 if self._dense else 3, textvariable=self._fps_var,
                                    command=self._on_fps_edit)
        self.fps_spin.pack(side=tk.LEFT, padx=(0, gap))
        self.fps_spin.bind("<Return>", lambda _e: self._on_fps_edit())
        self.fps_spin.bind("<FocusOut>", lambda _e: self._on_fps_edit())
        self._fps_tip = Tooltip(self.fps_spin, "")  # says why the box is off in preview
        self.axis_combo = ttk.Combobox(box, state="readonly", width=5 if self._dense else 6, textvariable=self._play_axis_var,
                                       values=[mv.AXIS_LABELS[a] for a in mv.AXES])
        self.axis_combo.pack(side=tk.LEFT, padx=(0, gap))
        self.axis_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_play_axis_pick())
        self.save_movie_button = icon_button(box, "movie", "Save movie...", self.open_movie_dialog)
        self.save_movie_button.pack(side=tk.LEFT)
        # tight padding: the two buttons are as high as the arrow buttons beside the Frame slider
        ttk.Style(self).configure("FrameRow.TButton", padding=1)
        for btn in (self.play_button, self.stop_button, self.save_movie_button):
            btn.configure(style="FrameRow.TButton")
        self._quality_before: Optional[str] = None
        self._player = FramePlayer(
            self,
            get_frame=lambda: self.axis_index(self.play_axis()),
            get_count=lambda: self.axis_count(self.play_axis()),
            set_frame=lambda i: self._goto_axis(self.play_axis(), i),
            get_fps=self._current_fps,
            busy=self._frame_busy,
            on_state=self._on_play_state,
            on_active=self._on_play_active,
        )
        self.stop_button.state(["disabled"])
        self._set_playback_enabled(False)
        self.winfo_toplevel().bind("<<NotebookTabChanged>>", lambda _e: self.after_idle(self._on_tab_changed), add="+")

    def play_axis(self) -> str:
        """The axis playback and the export step by default: ``frame``, ``x``, ``y`` or ``z``."""
        try:
            return mv.normalize_axis(self._play_axis_var.get())
        except ValueError:
            return mv.DEFAULT_AXIS

    def set_play_axis(self, axis: str) -> None:
        self._player.reset()
        self._play_axis_var.set(mv.AXIS_LABELS[mv.normalize_axis(axis)])
        self._sync_playback_enabled()

    def _on_play_axis_pick(self) -> None:
        self._player.reset()
        self._sync_playback_enabled()

    def axis_count(self, axis: str) -> int:
        if axis == "frame":
            return int(self._frames_count)
        return int(self._axis_counts[mv.normalize_axis(axis)])

    def axis_index(self, axis: str) -> int:
        var = {"frame": self._frame_var, "x": self._x_var, "y": self._y_var, "z": self._z_var}[mv.normalize_axis(axis)]
        return int(var.get())

    def _sync_playback_enabled(self) -> None:
        if not hasattr(self, "_player"):
            return
        needs_load = self.play_axis() == "frame" and self.axis_count("frame") > 1 and not self.frames_ready()
        self._set_playback_enabled(self.axis_count(self.play_axis()) > 1 and not needs_load)
        for btn, tip in ((self.play_button, "Play"), (self.stop_button, "Stop"),
                         (self.save_movie_button, "Save movie...")):
            if btn is self.play_button and self._player.playing:
                continue  # its tooltip says Pause
            btn.tooltip.text = NEEDS_FULL_LOAD if needs_load else tip  # type: ignore[attr-defined]
        self._fps_tip.text = NEEDS_FULL_LOAD if needs_load else ""

    def _sync_load_gate(self) -> None:
        """In preview the controls that need every frame are off (Frame and frame group sliders, and, on the
        Frame axis, Play, Stop, fps and Save movie); the end of the Full load enables them."""
        self._gated = set() if self.frames_ready() else {self._frame_scale, *self._extra_dim_scales}
        for scale, (entry, tips) in list(self._row_parts.items()):
            if not scale.winfo_exists():
                del self._row_parts[scale]
                continue
            off = scale in self._gated
            entry.state(["disabled"] if off else ["!disabled"])
            scale.configure(state=tk.DISABLED if off else tk.NORMAL)
            for tip in tips:
                tip.text = NEEDS_FULL_LOAD if off else ""
        self._refresh_arrows()
        self._sync_playback_enabled()

    def _pause_if_playing(self, axis: str) -> None:
        player = getattr(self, "_player", None)
        if player is not None and (player.playing or player.active) and self.play_axis() == axis:
            player.reset()

    def _current_fps(self) -> int:
        try:
            return clamp_fps(self._fps_var.get())
        except (tk.TclError, ValueError):
            return DEFAULT_FPS

    def _on_fps_edit(self) -> None:
        fps = self._current_fps()  # the next tick uses it, also while playing
        handler = getattr(self._callbacks, "on_viewer_playback_fps_change", None)
        if callable(handler):
            handler(fps)

    def _frame_busy(self) -> bool:
        if self.play_axis() != "frame":
            return False
        handler = getattr(self._callbacks, "viewer_frame_busy", None)
        try:
            return bool(handler()) if callable(handler) else False
        except Exception:
            return False

    def frames_ready(self) -> bool:
        """False while the scan is in preview: only frame 0 is there, so a Frame movie would repeat it."""
        handler = getattr(self._callbacks, "viewer_frame_ready", None)
        try:
            return bool(handler()) if callable(handler) else True
        except Exception:
            return True

    def frames_loading(self) -> bool:
        handler = getattr(self._callbacks, "viewer_frames_loading", None)
        try:
            return bool(handler()) if callable(handler) else False
        except Exception:
            return False

    def _toggle_play(self) -> None:
        if not self._player.playing and self.play_axis() == "frame" and not self.frames_ready():
            return  # preview: only frame 0 is there (the button is off; Play starts no Full load)
        if not self._player.playing:
            # A tk.Scale calls its command later, from its redraw. One still pending from an index the
            # controller set must run now: after the start it counts as a manual edit and stops playback.
            self.update_idletasks()
        self._player.toggle()

    def _stop_play(self) -> None:
        self._player.stop()

    def _on_play_active(self, active: bool) -> None:
        self.stop_button.state(["!disabled"] if active else ["disabled"])

    def stop_playback(self) -> None:
        """End playback where it is (a scan change, a manual edit)."""
        self._wheel.clear()  # a waiting wheel step is never applied to another scan
        self._player.reset()
        self._stepped.clear()

    def _on_tab_changed(self) -> None:
        try:
            if not self.winfo_viewable():
                self._player.pause()
        except tk.TclError:
            pass

    def _set_playback_enabled(self, enabled: bool) -> None:
        if not enabled and hasattr(self, "_player"):
            self._player.reset()
        for w in (self.play_button, self.save_movie_button):
            w.state(["!disabled"] if enabled else ["disabled"])
        self.fps_spin.state(["!disabled"] if enabled else ["disabled"])

    def _set_play_icon(self, playing: bool) -> None:
        """The Play button shows pause (tooltip "Pause") while it plays; its size does not change."""
        kind, tip = ("pause", "Pause") if playing else ("play", "Play")
        btn = self.play_button
        normal, disabled = make_icon(btn, kind), make_icon(btn, kind, icons.DISABLED)
        btn.configure(image=(normal, "disabled", disabled), text=tip)
        btn._icons = (normal, disabled)  # type: ignore[attr-defined]  # keep the images alive
        btn.tooltip.text = tip  # type: ignore[attr-defined]

    def _on_play_state(self, playing: bool) -> None:
        debug_log.event("playback", "%s axis=%s", "play" if playing else "pause", self.play_axis())
        self._set_play_icon(playing)
        pane = self.pane3d
        try:
            if playing:
                self._quality_before = pane.quality
                if pane.quality != "fast":
                    pane.set_quality("fast")  # the 3D pane renders reduced while playing
            else:
                before, self._quality_before = self._quality_before, None
                if before is not None and pane.quality != before:
                    pane.set_quality(before)  # and in full quality once paused
        except Exception:
            pass

    def _goto_frame(self, frame: int) -> None:
        self._goto_axis("frame", frame)

    def _goto_axis(self, axis: str, index: int) -> None:
        """Move the slider of ``axis`` and tell the controller at once (no 120 ms settle delay for frames)."""
        self.flush_wheel()
        axis = mv.normalize_axis(axis)
        index = int(index)
        self._stepped[axis] = index
        if axis == "frame":
            self._frame_var.set(index)
            handler = getattr(self._callbacks, "on_viewer_frame_change", None)
            if callable(handler):
                try:
                    handler(index, immediate=True)
                except TypeError:
                    handler(index)
            return
        {"x": self._x_var, "y": self._y_var, "z": self._z_var}[axis].set(index)
        handler = getattr(self._callbacks, "on_viewer_axis_change", None)
        if callable(handler):
            handler(axis, index)

    def viewport_layout(self) -> ViewportLayout:
        """The viewport layout object (``layout``, ``single``, ``set_layout``, ``set_single``)."""
        return self._layout

    def movie_views(self) -> list:
        """The views the Save movie dialog offers now."""
        return ["xy", "xz", "zy"] + (["mosaic"] if self._layout.layout == "mosaic" else []) + ["3d"]

    def export_movie(self, path, *, view: str, axis: str, start: int, stop: Optional[int], step: int,
                     fps: Optional[int], scale: int, fmt: Optional[str], pump=None) -> int:
        """Save movie without the dialog: the same dialog logic (frames, writer) run withdrawn.

        ``start`` is the first index, ``stop`` the end (exclusive, None: the axis end), ``step`` the stride.
        Returns the number of frames written. ValueError for bad input or a Frame movie from a preview."""
        import time

        self.flush_wheel()
        axis = mv.normalize_axis(axis)
        views = self.movie_views()
        if view not in views:
            raise ValueError(f"view: got {view!r}, expected one of {views}")
        n = self.axis_count(axis)
        if n <= 1:
            raise ValueError(f"axis: got {axis!r}, expected an axis with more than one index (it has {n})")
        if axis == "frame" and not self.frames_ready():
            raise ValueError("axis: a Frame movie needs every frame; run a Full load first (the scan is in preview)")
        for name, v in (("start", start), ("stop", stop), ("step", step), ("scale", scale), ("fps", fps)):
            if v is None and name in ("stop", "fps"):
                continue
            if isinstance(v, bool) or not hasattr(v, "__index__"):
                raise ValueError(f"{name}: got {v!r}, expected an integer")
        start = int(start)
        stop = n if stop is None else int(stop)
        if not 0 <= start < n:
            raise ValueError(f"start: got {start}, expected 0..{n - 1}")
        if not start < stop <= n:
            raise ValueError(f"stop: got {stop}, expected {start + 1}..{n}")
        if int(step) < 1:
            raise ValueError(f"step: got {step}, expected 1 or more")
        if fps is not None and not mv.MIN_FPS <= int(fps) <= mv.MAX_FPS:
            raise ValueError(f"fps: got {fps}, expected {mv.MIN_FPS}..{mv.MAX_FPS}")
        if not mv.MIN_SCALE <= int(scale) <= mv.MAX_SCALE:
            raise ValueError(f"scale: got {scale}, expected {mv.MIN_SCALE}..{mv.MAX_SCALE}")
        target = str(path)
        if fmt is None:
            fmt = "gif" if target.lower().endswith(".gif") else "apng"
        fmt = mv.normalize_format(fmt)
        self._player.pause()  # ticks due all the time would keep dlg.update() below from returning
        dlg = MovieExportDialog(
            self.winfo_toplevel(), source=_MovieSource(self), views=views, default_view=view,
            fps=int(fps) if fps is not None else self._current_fps(), default_axis=axis,
        )
        dlg.withdraw()
        try:
            dlg._start.set(start + 1)
            dlg._end.set(stop)
            dlg._fps.set(int(fps) if fps is not None else self._current_fps())
            dlg._fmt.set(mv.FORMAT_LABELS[fmt])
            dlg._scale.set(int(scale))
            dlg.start(target, step=int(step))
            if dlg._job is None:
                text = dlg._msg.cget("text")
                raise ValueError(f"path: {text or 'the movie could not be started'}")
            while dlg._job is not None:
                if pump is not None:
                    pump()
                dlg.update()
                time.sleep(0.002)
            if dlg.result is None:
                text = dlg._msg.cget("text")
                raise ValueError(text or "the movie export failed")
            return len(dlg._frames)
        finally:
            try:
                dlg.destroy()
            except tk.TclError:
                pass

    def open_movie_dialog(self) -> Optional[MovieExportDialog]:
        self.flush_wheel()
        axis = self.play_axis()
        if self.axis_count(axis) <= 1 or (axis == "frame" and not self.frames_ready()):
            return None  # a Frame movie from a preview would repeat frame 0; this starts no Full load
        self._player.pause()
        if self._movie_dialog is not None:
            try:
                if self._movie_dialog.winfo_exists():
                    self._movie_dialog.lift()
                    return self._movie_dialog
            except tk.TclError:
                pass
        views = self.movie_views()
        if self._layout.layout == "mosaic":
            default = "mosaic"
        elif self._layout.layout == "single" and getattr(self._layout, "single", "") == "3d":
            default = "3d"
        else:
            default = self._last_click_plane or "xy"
        self._movie_dialog = MovieExportDialog(
            self.winfo_toplevel(), source=_MovieSource(self), views=views, default_view=default,
            fps=self._current_fps(), default_axis=axis,
        )
        return self._movie_dialog

    def movie_grab(self, view: str):
        """The current image of ``view`` for the export: an RGB array, or a callable for the 3D pane."""
        if view in ("xy", "xz", "zy"):
            handler = getattr(self._callbacks, "viewer_movie_plane", None)
            return handler(view) if callable(handler) else None
        if view == "mosaic":
            return self._movie_mosaic()
        if view == "3d":
            return self._movie_3d()
        raise ValueError(f"movie view: got {view!r}, expected xy, xz, zy, mosaic or 3d")

    def _movie_mosaic(self):
        controls = self._mosaic_controls
        columns = controls.settings()[2]
        tiles_h = getattr(self._callbacks, "viewer_mosaic_tiles", None)
        tile_h = getattr(self._callbacks, "viewer_movie_tile", None)
        if not callable(tiles_h) or not callable(tile_h):
            return None
        tiles = tiles_h(self._mosaic_axis(), controls.indices())
        if not tiles:
            return None
        show = bool((self._last_set_views or {}).get("show_crosshair", False))
        sel = self._mosaic_selected()  # the crosshair is on the selected slice's tile only
        parts = [tile_h(t, crosshair=show and sel is not None and int(t["index"]) == sel) for t in tiles]
        fill = 255 if self._background == "white" else 0
        if any(isinstance(p, mv.ScaledFrame) for p in parts):  # border lines: drawn at the export scale
            return mv.mosaic_frame(parts, columns, fill=fill)
        return mv.mosaic_rgb(parts, columns, fill=fill)

    def _movie_3d(self):
        pane = self.pane3d
        scene = pane._scene_now()
        if scene is None:
            raise ValueError("the 3D view has nothing to draw")
        camera = pane.camera
        size = (max(pane.winfo_width(), 64), max(pane.winfo_height(), 64))

        def render():
            rgba = r3d.render(scene, camera, size, "full")
            if rgba is None:
                raise ValueError("3D render was cancelled")
            return rgba[..., :3].copy()  # already composited over the background (A is coverage only)

        render.size = size  # type: ignore[attr-defined]
        return render

    def movie_probe(self, view: str):
        """Native size ``(w, h)`` of ``view`` at the shown index (for the default scale)."""
        item = self.movie_grab(view)
        if callable(item):
            return item.size  # type: ignore[attr-defined]
        if item is None:
            raise ValueError("nothing to export")
        return item.shape[1], item.shape[0]

    def _echo(self, axis: str, value: str) -> bool:
        """True when the slider only reports an index playback or an export just set."""
        try:
            return self._stepped.get(axis) == int(float(value))
        except (TypeError, ValueError):
            return False

    def _on_axis(self, callbacks, axis: str, value: str) -> None:
        if self._suspend_callbacks:
            return
        if axis in self._wheel:
            base, wanted = self._wheel[axis]
            new = int(float(value))
            if new == wanted:
                return  # the slider only reports the waiting wheel step
            stride = self._wheel_state().get("stride", (1, 1, 1))["xyz".index(axis)]
            if stride > 1 and 1 in (abs(new - base), abs(new - wanted)):
                self.flush_wheel()  # over an underlay a one-pixel move is a step: it starts from the waiting one
            else:
                del self._wheel[axis]  # the slider's own value is newer
        if self._echo(axis, value):
            return
        self.flush_wheel()
        self._pause_if_playing(axis)
        handler = getattr(callbacks, "on_viewer_axis_change", None)
        if callable(handler):
            handler(axis, int(float(value)))

    def _on_frame(self, callbacks, value: str) -> None:
        if self._suspend_callbacks or self._echo("frame", value):
            return
        self.flush_wheel()
        self._pause_if_playing("frame")  # a manual edit stops playback
        handler = getattr(callbacks, "on_viewer_frame_change", None)
        if callable(handler):
            handler(int(float(value)))

    def _on_view_capture(self, plane: str, viewport: ViewportCanvas) -> None:
        self.flush_wheel()
        if self._last_indices is None:
            return
        handler = getattr(self._callbacks, "on_viewer_capture", None)
        if not callable(handler):
            return
        try:
            path = handler(plane, self._last_indices)
        except Exception:
            return
        if not path:
            return
        filename = str(path)
        ok = messagebox.askyesno("Viewport Capture", f"Save capture to:\n{filename}")
        if not ok:
            return
        try:
            viewport.capture_to_file(filename)
        except Exception:
            pass

    def _on_slicepack(self, callbacks, value: str) -> None:
        if self._suspend_callbacks:
            return
        self.flush_wheel()
        handler = getattr(callbacks, "on_viewer_slicepack_change", None)
        if callable(handler):
            handler(int(float(value)))

    def _on_flatten(self, callbacks) -> None:
        if self._suspend_callbacks:
            return
        self.flush_wheel()
        handler = getattr(callbacks, "on_viewer_flatten_change", None)
        if callable(handler):
            handler(bool(self._flatten_var.get()))

    def set_frame_groups(self, state: dict) -> None:
        """Scans with several frame groups: show the Flatten toggle, the frame label and the groups' names."""
        visible = bool(state.get("visible"))
        self._suspend_callbacks = True
        try:
            self._flatten_var.set(bool(state.get("flatten")))
        finally:
            self._suspend_callbacks = False
        self._fg_text = str(state.get("label") or "")
        self._fg_label_var.set(self._fg_text)
        self._extra_names = tuple(str(n) for n in (state.get("names") or ()))
        self._frame_name = str(state.get("frame_name") or "")
        try:
            self._frame_name_label.configure(text=f"Frame ({self._frame_name})" if self._frame_name else "Frame")
        except Exception:
            pass
        if visible != self._fg_visible:
            self._fg_visible = visible
            if visible:
                self._flatten_check.pack(side=tk.LEFT, padx=(10, 0))
                self._fg_label.pack(side=tk.LEFT, padx=(10, 0))
            else:
                self._flatten_check.pack_forget()
                self._fg_label.pack_forget()
        last = getattr(self, "_last_extra", None)
        if last and last[0]:
            self.set_extra_dims(*last)  # the sliders take the axis names brkraw resolved
        self._place_load_box()  # the names are cut to their room

    def _on_extra_dim(self, index: int, value: str) -> None:
        if self._suspend_callbacks:
            return
        self.flush_wheel()
        handler = getattr(self._callbacks, "on_viewer_extra_dim_change", None)
        if callable(handler):
            handler(int(index), int(float(value)))

    # ----- ROI tool -----

    def _on_tool_mode(self) -> None:
        """The box changed mode or shape: one tool owns the mouse at a time."""
        self._follow = None  # a drag dropped by another tool does not move the crosshair
        mode = self._tool_box.mode
        tool = self._tool_box.shape if mode == "selection" else "off"
        if mode != "selection" and self._roi_drag.dragging:
            self._cancel_roi_drag()  # leaving Selection drops a drag in progress (ROIs stay)
        if mode != "drawing":
            self._stroke_button = None  # the box already ended any stroke
            self._stroke_tile = None
            self._outline_tile = None
            for vp in list(self._views.values()) + list(self._mosaic.tiles):
                vp.clear_brush_preview()
                vp.clear_lasso_outline()
        if tool != self._roi_drag.tool and self._roi_drag.dragging:
            self._cancel_roi_drag()  # another shape drops a drag in progress
        self._roi_drag.set_tool(tool)
        self._roi_tool_var.set(tool)
        self._sync_click_enabled()
        handler = getattr(self._callbacks, "on_viewer_tool_mode", None)
        if callable(handler):
            handler(mode)

    def _sync_click_enabled(self) -> None:
        free = self._tool_box.mode == "crosshair" and not self._registration.on
        for vp in list(self._views.values()) + list(self._mosaic.tiles):
            vp.set_click_enabled(free)  # voxel click only while no tool owns the button

    def set_registration(self, state: Optional[dict]) -> None:
        """The registration mode (None: off): the bar, the handles, and no other drawing tool."""
        was = self._registration.on
        if state is not None and not was:
            self._follow = None
            if self._tool_box.mode != "crosshair":
                self._on_tool_escape()
                self._tool_box.set_tool("crosshair")
        self._registration.set_state(state)
        if state is None:
            self.registration_bar.grid_remove()
        else:
            self.registration_bar.set_state(state)
            self.registration_bar.grid()
        if was != self._registration.on:
            self._sync_click_enabled()

    def _on_window_redo(self, event) -> None:
        if self._registration.on and not self._edits_text(event.widget) and self.winfo_viewable():
            self._registration.redo()

    def _on_tool_press(self, plane: str, event, button: int = 1) -> None:
        self.flush_wheel()
        mode = self._tool_box.mode
        if self._registration.on and button == 1:
            self._registration.press(plane, event)
            return
        if self._window_button(button):
            self._registration.leave(plane)  # a window drag moves the pointer without the hint
            self._window_press(event)
            return
        if mode == "selection":
            if button == 1:
                self._follow_press(self._views[plane], plane, None, event, button)
                self._on_roi_press(plane, event)
            return
        if mode != "drawing" or self._stroke_button is not None:
            return
        rc = self._roi_rc(plane, event)
        self._follow_press(self._views[plane], plane, None, event, button)
        if rc is not None and self._paint.press(plane, rc[0], rc[1], erase=button != 1):
            self._stroke_button = button
            try:
                self._views[plane]._canvas.focus_set()  # Ctrl+Z and Esc go to this view
            except Exception:
                pass

    def _on_tool_double(self, plane: str, event) -> None:
        """Second press of a double-click: closes an open lasso polygon, else acts as a plain press."""
        if self._registration.on:
            self._registration.press(plane, event)
            return
        if self._tool_box.mode == "drawing" and self._paint.tool == "lasso" and self._paint.polygon_open:
            self._follow_press(self._views[plane], plane, None, event, 1)
            self._paint.close_lasso()
            return
        self._on_tool_press(plane, event, 1)

    def _draw_outline(self, plane: Optional[str], points: list, closed: bool) -> None:
        tile = self._outline_tile if (plane is not None and points) else None
        for name, vp in self._views.items():
            if tile is None and plane is not None and name == plane and points:
                vp.set_lasso_outline(points, closed=closed)
            else:
                vp.clear_lasso_outline()
        for t in self._mosaic.tiles:
            if t is tile:
                t.set_lasso_outline(points, closed=closed)
            else:
                t.clear_lasso_outline()

    def _on_tool_move(self, plane: str, event, button: int = 1) -> None:
        mode = self._tool_box.mode
        if self._window_button(button):
            self._window_move(event)
            return
        if self._registration.on:
            self._registration.motion(plane, event)
            return
        self._follow_move(self._views[plane], event, button)
        if mode == "selection":
            if button == 1:
                self._on_roi_move(plane, event)
            return
        if mode != "drawing" or self._stroke_button != button:
            return
        rc = self._roi_rc(plane, event)
        if rc is not None:
            self._paint.move(plane, rc[0], rc[1])

    def _on_tool_release(self, plane: str, event, button: int = 1) -> None:
        mode = self._tool_box.mode
        if self._window_button(button):
            self._win_drag = None
            return
        if self._registration.on:
            self._registration.release(plane, event)
            return
        follow = self._follow_take(self._views[plane], event, button)
        if mode == "selection":
            if button == 1:
                self._on_roi_release(plane, event)
        elif mode == "drawing" and self._stroke_button == button:
            self._stroke_button = None
            self._paint.release()
        self._follow_move_crosshair(follow)

    # ----- the crosshair goes to the release point of a drawing tool -----

    def _follow_press(self, view: ViewportCanvas, plane: str, index: Optional[int], event, button: int) -> None:
        """``index``: the tile's slice on the mosaic, None for a slice view."""
        rc = view.canvas_to_image(int(event.x), int(event.y))
        if rc is not None:
            self._follow = {"view": view, "plane": plane, "index": index, "button": button, "rc": rc}

    def _follow_move(self, view: ViewportCanvas, event, button: int) -> None:
        follow = self._follow
        if follow is None or follow["view"] is not view or follow["button"] != button:
            return
        x, y = int(event.x), int(event.y)
        canvas = view._canvas
        if not (0 <= x < canvas.winfo_width() and 0 <= y < canvas.winfo_height()):
            return  # on another view or tile: a zoomed image would reach there
        rc = view.canvas_to_image(x, y)
        if rc is not None:
            follow["rc"] = rc  # a release outside uses the last voxel inside

    def _follow_take(self, view: ViewportCanvas, event, button: int) -> Optional[dict]:
        self._follow_move(view, event, button)
        follow = self._follow
        if follow is None or follow["view"] is not view or follow["button"] != button:
            return None
        self._follow = None
        return follow

    def _follow_move_crosshair(self, follow: Optional[dict]) -> None:
        """One move, after the stroke or the ROI is done; the slice drawn on stays."""
        if follow is None:
            return
        row, col = follow["rc"]
        if follow["index"] is None:
            self._on_view_click(follow["plane"], row, col)
        else:
            self._on_mosaic_click(follow["plane"], follow["index"], row, col)

    def _select_tile_slice(self, plane: str, index: int) -> None:
        """Select a tile's slice; the crosshair keeps its place inside the slice."""
        self.flush_wheel()
        if self._tile_call("on_viewer_tile_jump", plane, int(index)):
            return
        handler = getattr(self._callbacks, "on_viewer_jump", None)
        if not callable(handler):
            return
        current = [self._x_var.get(), self._y_var.get(), self._z_var.get()]
        wanted = list(current)
        wanted[{"xy": 2, "xz": 1, "zy": 0}[plane]] = int(index)
        if wanted != current:
            handler(*wanted)

    def _on_window_escape(self, event) -> None:
        """Esc on a view acts as it did there; anywhere else it ends the tool that is on."""
        widget = event.widget
        if self._edits_text(widget):
            return
        if self._registration.on:
            if self.winfo_viewable():
                self._registration.escape()
            return
        views = [vp._canvas for vp in list(self._views.values()) + list(self._mosaic.tiles)]
        if widget in views or self._tool_box.mode != "crosshair":
            self._on_tool_escape()

    def _on_window_undo(self, event) -> None:
        if self._edits_text(event.widget) or not self.winfo_viewable():
            return
        self._follow = None  # Undo does not move the crosshair
        if self._registration.on:
            self._registration.undo()
            return
        self._paint.undo()

    @staticmethod
    def _edits_text(widget) -> bool:
        """A text field (or a drop-down's list): Esc and Ctrl+Z keep their meaning there."""
        if isinstance(widget, str):
            return True
        kind = widget.winfo_class()
        if kind == "TCombobox":
            return str(widget.cget("state")) != "readonly"
        return kind in ("Entry", "TEntry", "Spinbox", "TSpinbox", "Text")

    def _focus_canvas(self, plane: str) -> None:
        """Keys ([ ] Esc Ctrl+Z) go to the view the pointer is over while a paint tool is pressed."""
        if self._tool_box.mode == "drawing":
            try:
                self._views[plane]._canvas.focus_set()
            except Exception:
                pass

    def _on_brush_key(self, delta: int) -> None:
        if self._tool_box.mode == "drawing" and self._paint.tool not in ("fill", "lasso"):
            self._paint.adjust_brush(delta)
            self._refresh_brush_cursor()

    def _on_brush_cursor(self, plane: str, event) -> None:
        """The brush outline follows the pointer (the exact voxel footprint of the brush)."""
        self._brush_cursor_on(self._views[plane], event)

    def _brush_cursor_on(self, view: ViewportCanvas, event) -> None:
        self._last_brush = (view, event)
        if self._tool_box.mode != "drawing" or self._paint.tool in ("fill", "lasso"):
            view.clear_brush_preview()
            return
        rc = view.canvas_to_image(int(event.x), int(event.y))
        if rc is None:
            view.clear_brush_preview()
            return
        size = 1 if self._paint.tool == "fill" else self._paint.brush_size()
        view.set_brush_preview(
            rc[0], rc[1], size=size, shape="circle" if self._paint.brush_shape() == "disc" else "square",
            color="#ff5050" if self._paint.tool == "eraser" else "#ffcc00",
        )

    def _refresh_brush_cursor(self) -> None:
        if self._last_brush is not None:
            self._brush_cursor_on(*self._last_brush)

    # ----- mosaic tiles over an underlay: slices of the scan, pixels finer than its voxels -----

    def _tile_call(self, name: str, *args):
        """What the controller answers for a tile; None or False: tile pixels are the voxels of the sliders."""
        handler = getattr(self._callbacks, name, None)
        return handler(*args) if callable(handler) else None

    def _on_tile_scroll(self, direction: int) -> None:
        if self._wheel and self._wheel_state().get("tiles"):
            self.flush_wheel()  # the tile step starts from the slice the waiting steps ask for
        if self._suspend_callbacks or self._tile_call("on_viewer_tile_step", self._mosaic.plane, int(direction)):
            return
        self._on_view_scroll(self._mosaic.plane, direction)

    def _on_tile_zoom(self, tile: ViewportCanvas, delta: float, rc: Optional[tuple[int, int]]) -> None:
        index = self._mosaic.slice_of(tile)
        if index is None or not self._tile_call("on_viewer_tile_zoom", float(delta), self._mosaic.plane, index, rc):
            self._on_view_zoom(self._mosaic.plane, delta, rc)

    # ----- drawing tools on mosaic tiles -----

    def _bind_tile(self, tile: ViewportCanvas) -> None:
        """Every tile acts as the slice view of the mosaic plane for its slice."""
        tile.set_click_enabled(self._tool_box.mode == "crosshair")
        # Wheel and Shift + wheel act as in the slice view of the mosaic plane (shared zoom state).
        tile.set_scroll_callback(self._on_tile_scroll)
        tile.set_zoom_callback(lambda delta, rc, t=tile: self._on_tile_zoom(t, delta, rc))
        tile.bind_canvas("<ButtonPress-1>", lambda e, t=tile: self._on_tile_press(t, e, 1))
        tile.bind_canvas("<B1-Motion>", lambda e, t=tile: self._on_tile_move(t, e, 1))
        tile.bind_canvas("<ButtonRelease-1>", lambda e, t=tile: self._on_tile_release(t, e, 1))
        erase_buttons = [3]
        if self.tk.call("tk", "windowingsystem") == "aqua":
            erase_buttons.append(2)
        for n in erase_buttons:
            tile.bind_canvas(f"<ButtonPress-{n}>", lambda e, t=tile, n=n: self._on_tile_press(t, e, n))
            tile.bind_canvas(f"<B{n}-Motion>", lambda e, t=tile, n=n: self._on_tile_move(t, e, n))
            tile.bind_canvas(f"<ButtonRelease-{n}>", lambda e, t=tile, n=n: self._on_tile_release(t, e, n))
        tile.bind_canvas("<Double-ButtonPress-1>", lambda e, t=tile: self._on_tile_double(t, e))
        tile.bind_canvas("<bracketleft>", lambda _e: self._on_brush_key(-1))
        tile.bind_canvas("<bracketright>", lambda _e: self._on_brush_key(1))
        tile.bind_canvas("<Motion>", lambda e, t=tile: self._brush_cursor_on(t, e))
        tile.bind_canvas("<Leave>", lambda _e, t=tile: t.clear_brush_preview())
        tile.bind_canvas("<Enter>", lambda _e, t=tile: self._focus_tile(t))

    def _focus_tile(self, tile: ViewportCanvas) -> None:
        if self._tool_box.mode == "drawing":
            try:
                tile._canvas.focus_set()
            except Exception:
                pass

    def _on_tile_press(self, tile: ViewportCanvas, event, button: int = 1) -> None:
        self.flush_wheel()
        if self._tool_box.mode == "selection":
            if button == 1:
                self._on_tile_roi_press(tile, event)
                index = self._mosaic.slice_of(tile)
                if index is not None:
                    self._follow_press(tile, self._mosaic.plane, index, event, button)
            return
        if self._tool_box.mode != "drawing" or self._stroke_button is not None:
            return
        index = self._mosaic.slice_of(tile)
        rc = tile.canvas_to_image(int(event.x), int(event.y))
        if index is None or rc is None:
            return
        plane = self._mosaic.plane
        if self._paint.tool == "lasso" and self._paint.polygon_open and tile is not self._outline_tile:
            return  # an open polygon belongs to its tile
        # a press first selects the tile's slice, then the paint entry point runs
        self._select_tile_slice(plane, index)
        self._follow_press(tile, plane, index, event, button)
        if self._paint.tool == "lasso":
            self._outline_tile = tile
        if self._paint.press(plane, rc[0], rc[1], erase=button != 1):
            self._stroke_button = button
            self._stroke_tile = tile
            self._focus_tile(tile)
        elif self._paint.tool == "lasso" and not self._paint.polygon_open:
            self._outline_tile = None

    def _on_tile_double(self, tile: ViewportCanvas, event) -> None:
        if self._tool_box.mode == "drawing" and self._paint.tool == "lasso" and self._paint.polygon_open:
            index = self._mosaic.slice_of(tile)
            if index is not None and tile is self._outline_tile:
                self._follow_press(tile, self._mosaic.plane, index, event, 1)
            self._paint.close_lasso()
            return
        self._on_tile_press(tile, event, 1)

    def _on_tile_move(self, tile: ViewportCanvas, event, button: int = 1) -> None:
        self._follow_move(tile, event, button)
        if self._tool_box.mode == "selection":
            if button == 1:
                self._on_tile_roi_move(tile, event)
            return
        if self._tool_box.mode != "drawing" or self._stroke_button != button or tile is not self._stroke_tile:
            return
        rc = tile.canvas_to_image(int(event.x), int(event.y))
        if rc is not None:  # leaving the tile never continues the stroke on another slice
            self._paint.move(self._mosaic.plane, rc[0], rc[1])

    def _on_tile_release(self, tile: ViewportCanvas, event, button: int = 1) -> None:
        follow = self._follow_take(tile, event, button)
        if self._tool_box.mode == "selection":
            if button == 1:
                self._on_tile_roi_release(tile, event)
        elif self._tool_box.mode == "drawing" and self._stroke_button == button and tile is self._stroke_tile:
            self._stroke_button = None
            self._stroke_tile = None
            self._paint.release()
        self._follow_move_crosshair(follow)

    # ----- ROI tool on mosaic tiles -----

    def _on_tile_roi_press(self, tile: ViewportCanvas, event) -> None:
        index = self._mosaic.slice_of(tile)
        rc = tile.canvas_to_image(int(event.x), int(event.y))
        if index is None or rc is None:
            return
        plane = self._mosaic.plane
        self._cancel_roi_drag()
        # as with the paint tools: the press selects the tile's slice, so the ROI is set on it
        self._select_tile_slice(plane, index)
        if self._roi_drag.press(plane, rc[0], rc[1]):
            self._roi_tile = (tile, index)
            try:
                tile._canvas.focus_set()  # Esc goes to this tile
            except Exception:
                pass

    def _on_tile_roi_move(self, tile: ViewportCanvas, event) -> None:
        if self._roi_tile is None or self._roi_tile[0] is not tile:
            return
        rc = tile.canvas_to_image(int(event.x), int(event.y))
        if rc is None:
            return
        shown = self._roi_drag.move(self._mosaic.plane, rc[0], rc[1])
        if shown is not None:
            self._roi_previewed = True
            _plane, shape, (r0, r1, c0, c1) = shown
            tile.set_shape_overlay(shape, r0, r1, c0, c1)

    def _on_tile_roi_release(self, tile: ViewportCanvas, event) -> None:
        if self._roi_tile is None or self._roi_tile[0] is not tile or not self._roi_drag.dragging:
            return
        index, plane = self._roi_tile[1], self._mosaic.plane
        rc = tile.canvas_to_image(int(event.x), int(event.y))
        done = self._roi_drag.release(plane, rc[0], rc[1]) if rc is not None else None
        self._cancel_roi_drag()  # the preview ends here; the controller draws the ROI
        if done is None or self._mosaic.slice_of(tile) != index:
            return
        if self._mosaic_selected() != index:  # the wheel moved the selected slice during the drag
            self._select_tile_slice(plane, index)
        axis, shape, geometry = done
        if callable(getattr(self._callbacks, "on_viewer_tile_roi_set", None)):
            self._callbacks.on_viewer_tile_roi_set(shape, geometry, axis, index)
            return
        handler = getattr(self._callbacks, "on_viewer_roi_set", None)
        if callable(handler):
            handler(shape, geometry, axis)

    def _draw_tile_rois(self) -> None:
        """Each shown tile gets the outlines of the ROIs that lie on its plane and slice."""
        drawn = self._tile_call("viewer_tile_rois") if self._mosaic.shown else None
        drawn = self._rois_drawn if drawn is None else drawn
        shown = {tile: k for k, (_i, tile) in enumerate(self._mosaic.shown)}
        for tile in self._mosaic.tiles:
            outlines = []
            k = shown.get(tile)
            voxel = self._tile_voxels[k] if k is not None and k < len(self._tile_voxels) else None
            for roi_id, shape, geometry, axis, color, _visible in drawn:
                span = self._roi_slices.get(roi_id)
                if voxel is None or span is None or plane_axis(self._mosaic.plane) != axis:
                    continue
                if span[1] <= voxel[span[0]] <= span[2]:
                    r0, r1, c0, c1 = roi_extent(self._mosaic.plane, shape, geometry)
                    outlines.append((shape, r0, r1, c0, c1, color, roi_id))
            tile.set_roi_outlines(outlines)

    def set_roi_slices(self, slices: dict) -> None:
        """``{ROI id: (axis, first, last)}``: the slices of the shown scan each ROI covers (for the tiles)."""
        self._roi_slices = dict(slices or {})

    def mosaic_order(self) -> dict:
        """The Order per orientation, for the saved look."""
        return dict(self._mosaic_controls.order)

    def set_mosaic_order(self, order: dict) -> None:
        self._mosaic_controls.set_order(order)
        self._on_mosaic_change()

    def mosaic_range(self) -> dict:
        """The mosaic's orientation and the values set by hand, for the saved look."""
        return self._mosaic_controls.range_look()

    def set_mosaic_range(self, saved: dict) -> None:
        if self._mosaic_controls.set_range_look(saved):
            self._on_mosaic_change()

    def _on_tool_escape(self) -> None:
        self._follow = None  # a drag dropped by Esc does not move the crosshair
        if self._tool_box.mode == "drawing":
            self._stroke_button = None
            self._stroke_tile = None
            self._paint.cancel()
            self._tool_box.set_tool("crosshair")  # Esc leaves the paint tool for the crosshair
        elif self._tool_box.mode == "selection":
            self._on_roi_escape()  # Esc ends the sticky ROI drag tool
        else:
            self._tool_box.clear_selection()  # Esc in Crosshair deselects the ROI (the voxel plot is reachable again)

    def _roi_rc(self, plane: str, event):
        return self._views[plane].canvas_to_image(int(event.x), int(event.y))

    def _on_roi_press(self, plane: str, event) -> None:
        rc = self._roi_rc(plane, event)
        if rc is None:
            return
        self._roi_tile = None
        if self._roi_drag.press(plane, rc[0], rc[1]):
            try:
                self._views[plane].focus_set()
                self._views[plane]._canvas.focus_set()
            except Exception:
                pass

    def _on_roi_move(self, plane: str, event) -> None:
        rc = self._roi_rc(plane, event)
        if rc is None:
            return
        shown = self._roi_drag.move(plane, rc[0], rc[1])
        if shown is not None:
            self._roi_previewed = True
            _plane, shape, (r0, r1, c0, c1) = shown
            self._show_only(plane)
            self._views[plane].set_shape_overlay(shape, r0, r1, c0, c1)

    def _on_roi_release(self, plane: str, event) -> None:
        if not self._roi_drag.dragging:
            return
        rc = self._roi_rc(plane, event)
        done = self._roi_drag.release(plane, rc[0], rc[1]) if rc is not None else None
        if rc is None:
            self._roi_drag.cancel()
        self._roi_previewed = False
        for vp in self._views.values():
            vp.clear_shape_overlay()  # the drag preview ends here; the controller draws the ROI
        if done is None:
            return  # a click or empty drag leaves no ROI; Selection stays active
        axis, shape, geometry = done
        handler = getattr(self._callbacks, "on_viewer_roi_set", None)
        if callable(handler):
            handler(shape, geometry, axis)  # the mode stays Selection; the release moves the crosshair after this

    def _cancel_roi_drag(self) -> None:
        self._roi_drag.cancel()
        self._roi_tile = None
        self._roi_previewed = False
        for vp in list(self._views.values()) + list(self._mosaic.tiles):
            vp.clear_shape_overlay()

    def _on_roi_escape(self) -> None:
        """Esc: drop a drag in progress and leave Selection for Crosshair; ROIs stay."""
        self._cancel_roi_drag()
        if self._tool_box.mode == "selection":
            self._tool_box.set_mode("crosshair")

    def _pick_axis(self, axis: str) -> None:
        self._layout.pick(axis)

    def _on_layout_change(self, resize: bool = True) -> None:
        """Show only the sliders the layout keeps (single: the picked view's) and refit the views."""
        self._follow = None  # a drag dropped by another layout does not move the crosshair
        shown = visible_axes(self._layout.layout, self._layout.single)
        in_mosaic = self._layout.layout == "mosaic"
        for vp in (self._xz, self._xy, self._zy):
            vp.resting = in_mosaic
        if in_mosaic:
            shown = ()
            self._mosaic_controls.grid()
        else:
            self._mosaic_controls.grid_remove()
            if self._roi_tile is not None:
                self._cancel_roi_drag()  # leaving the mosaic drops a drag on a tile
        single = self._layout.layout == "single"
        if single:
            self._picker.grid()
        else:
            self._picker.grid_remove()
        picked = self._layout.single
        for key, btn in self._picker_buttons.items():
            on = key == picked
            btn.configure(background="#3478f6" if on else self._normal_bg,
                          foreground="#ffffff" if on else self._normal_fg)
        self._place_axis_boxes()  # after the picker: its width counts
        self._place_mosaic_controls()
        if resize:
            self._on_resize()  # first: what is drawn below waits for the new sizes
        if in_mosaic:
            self._refresh_mosaic()
        if resize:
            self._fit_to_pane()

    def _axis_bar_narrow(self) -> bool:
        """True when the three boxes side by side would leave a slider under ``AXIS_SLIDER_MIN`` pixels."""
        bar = self._axis_boxes["x"].master
        width = int(bar.winfo_width())
        if width <= 1:  # not mapped yet
            return False
        need = 0
        chars = self._full_entry_chars()  # not the present width: the answer must not depend on itself
        for column, axis in enumerate(("y", "z", "x")):
            pad = (4 if self._dense else 6) if column < 2 else 0
            need = max(need, self._axis_over(axis, chars) + AXIS_SLIDER_MIN + pad)
        return 3 * need > width - self._bar_taken() - 4  # 4: the frame's border

    def _full_entry_chars(self) -> int:
        """Width of the slice fields (characters) where there is room."""
        return POSITION_CHARS if self._position_fields() else self._entry_chars

    def _axis_over(self, axis: str, chars: int) -> int:
        """Pixels a slider box needs beside its scale when its entry is ``chars`` characters wide."""
        entry = self._axis_entries[axis]
        fixed = sum(int(w.winfo_reqwidth()) for w in self._axis_fixed[axis]) + 2 * self._axis_tight
        return fixed + (int(chars) - int(entry.cget("width"))) * self._entry_char_px

    def _size_axis_boxes(self, chars: int, widths: Optional[dict] = None) -> None:
        """Set the entries' width and the knobs; ``widths``: the boxes' pixels in the narrow bar, None: full."""
        for axis, scale in self._axis_scales.items():
            entry = self._axis_entries[axis]
            knob = self._axis_knob
            if widths is not None:  # a knob as wide as its trough could not be moved
                room = widths[axis] - self._axis_over(axis, chars)
                knob = min(knob, max(knob * room // AXIS_SLIDER_MIN, AXIS_KNOB_MIN))
            if int(entry.cget("width")) != chars:
                entry.configure(width=chars)
            if int(str(scale.cget("sliderlength"))) != knob:
                scale.configure(sliderlength=knob)

    def _axis_spans(self) -> list:
        """(left, right) screen pixels of the Y, Z and X boxes of the narrow bar.

        1x3: those of the view below each. 2x2: three equal parts of the views' width.
        """
        if self._layout.layout == "1x3":
            views = (self._xz, self._xy, self._zy)
            return [(v.winfo_rootx(), v.winfo_rootx() + v.winfo_width()) for v in views]
        gap = 4 if self._dense else 6
        left, width = self.view_host.winfo_rootx(), self.view_host.winfo_width()
        part = (width - 2 * gap) / 3
        return [(left + round(k * (part + gap)), left + round(k * (part + gap) + part)) for k in range(3)]

    def _align_axis_row(self) -> None:
        """Put the sliders of a narrow bar over their views; called when Tk has applied the geometry.

        Only widths count that do not depend on the result (the views, the full entries), so it cannot loop.
        """
        if self._axis_place is None or not self._axis_place[2]:
            return
        row = self._axis_row
        row.configure(height=max(int(box.winfo_reqheight()) for box in self._axis_boxes.values()))
        origin, total = int(row.winfo_rootx()), int(row.winfo_width())
        if total <= 1 or int(self.view_host.winfo_width()) <= 1:  # not mapped yet
            return
        widths = {}
        for axis, (left, right) in zip("yzx", self._axis_spans()):
            left, right = max(left - origin, 0), min(right - origin, total)  # inside the bar's border
            widths[axis] = max(right - left, 1)
            self._axis_slots[axis].place(x=left, y=0, width=widths[axis], relheight=1.0)
        fit = min((widths[a] - AXIS_SLIDER_FLOOR - self._axis_over(a, 0)) // self._entry_char_px for a in "yzx")
        self._size_axis_boxes(min(self._full_entry_chars(), max(fit, AXIS_ENTRY_MIN_CHARS)), widths)

    def _single_wrap(self, axis: str) -> int:
        """What leaves the first line so the one slider of the single view keeps ``AXIS_SLIDER_MIN`` pixels.

        0: nothing; 1: the position box; 2: the position box and the view picker. Only requested widths and the
        width of the bar count, so moving the crosshair never changes the answer.
        """
        box = self._axis_boxes[axis]
        width = int(box.master.winfo_width())
        if width <= 1:  # not mapped yet
            return 0
        need = self._axis_over(axis, self._full_entry_chars()) + AXIS_SLIDER_MIN
        position = int(self._position_box.winfo_reqwidth()) + 6  # its padx
        picker = int(self._picker.winfo_reqwidth()) + 6
        room = width - (self._bar_taken() - position) - 4  # 4: the frame's border
        if need <= room - position - picker:
            return 0
        return 1 if need <= room - picker else 2

    def _bar_taken(self) -> int:
        """Width of the slider row the position box and the layout icons take."""
        toggles = self._layout.toggles
        taken = 0 if toggles is None else int(toggles.winfo_reqwidth()) + 12  # its padx
        return taken + int(self._position_box.winfo_reqwidth()) + 6

    def _place_mosaic_controls(self) -> None:
        """The mosaic row takes as many lines as the bar beside the layout icons needs."""
        if self._layout.layout != "mosaic":
            return
        width = int(self._axis_boxes["x"].master.winfo_width())
        if width > 1:
            width = max(width - self._bar_taken() - 8, 2)  # 8: own padx and the frame's border
        self._mosaic_controls.arrange(width)

    def _place_axis_boxes(self) -> None:
        """Grid the slice sliders the layout shows.

        Single: the one box takes the row; in a narrow bar the position box, and if needed the view picker too,
        go to a second line. Else side by side beside the other controls, or (a narrow bar) on a line of their own
        below them, each over its view (``_align_axis_row``). So every slider stays usable.
        """
        layout = self._layout.layout
        shown = () if layout == "mosaic" else tuple(visible_axes(layout, self._layout.single))
        single = layout == "single"
        narrow = bool(shown) and not single and self._axis_bar_narrow()
        wrap = self._single_wrap(shown[0]) if single and shown else 0
        state = (shown, single, narrow, wrap)
        if state == self._axis_place:
            return
        self._axis_place = state
        if wrap:  # both span the bar, so neither takes width from the columns of the first line
            self._position_box.grid(row=1, column=0, columnspan=6, sticky="e", padx=(6, 6), pady=(0, 4))
        else:
            self._position_box.grid(row=0, column=4, columnspan=1, sticky="ne", padx=(6, 0), pady=4)
        if single and wrap == 2:
            self._picker.grid(row=1, column=0, columnspan=6, sticky="w", padx=(4, 0), pady=(0, 4))
        elif single:
            self._picker.grid(row=0, column=3, columnspan=1, sticky="e", padx=(6, 0), pady=0)
        for box in self._axis_boxes.values():
            box.grid_forget()
        self._axis_row.grid_forget()
        if not narrow:
            self._size_axis_boxes(self._full_entry_chars())
        gap = 4 if self._dense else 6
        bar = self._axis_boxes["x"].master
        for column, axis in enumerate(("y", "z", "x")):
            if axis not in shown:
                continue
            options = {"in_": bar, "row": 0, "column": column, "columnspan": 1, "sticky": "new",
                       "padx": (0, gap if column < 2 else 0)}
            if single:
                options.update(column=0, columnspan=3)
            elif narrow:
                options.update(in_=self._axis_slots[axis], column=0, padx=0)
            self._axis_boxes[axis].grid(**options)
        if narrow:
            self._axis_row.grid(row=1, column=0, columnspan=6, sticky="ew")

    def _fit_to_pane(self) -> None:
        """A switched layout or picked view starts at 1x: the image fits the width or the height of its pane. The
        refit that is due draws it."""
        reset = getattr(self._callbacks, "on_viewer_zoom_reset", None)
        if callable(reset):
            reset()
            return
        handler = getattr(self._callbacks, "on_viewer_zoom_change", None)
        if callable(handler):
            handler(1.0)

    # ----- mosaic (G-0010 C2) -----

    def _mosaic_axis(self) -> str:
        return ORIENTATIONS[self._mosaic_controls.orientation][0]

    def _mosaic_extent(self) -> int:
        """Slices of the shown scan on the mosaic axis (over an underlay the sliders count its own)."""
        scan = self._tile_call("viewer_mosaic_scan")
        if scan is not None:
            return scan[0]["xyz".index(self._mosaic_axis())]
        scale = {"x": self._x_scale, "y": self._y_scale, "z": self._z_scale}[self._mosaic_axis()]
        try:
            return int(scale.cget("to")) + 1
        except Exception:
            return 1

    def _on_mosaic_change(self) -> None:
        self._follow = None
        if self._roi_tile is not None:
            self._cancel_roi_drag()  # the tiles change: a drag on one is dropped
        self._refresh_mosaic()

    def _refresh_mosaic(self) -> None:
        """Ask the controller for the tiles and draw them (mosaic layout only); a tile that waits for a refit, or
        shows the same picture as before, costs nothing here."""
        if self._layout.layout != "mosaic":
            return
        controls = self._mosaic_controls
        controls.set_extent(self._mosaic_extent())
        directions = getattr(self._callbacks, "viewer_axis_directions", None)
        labels = directions() if callable(directions) else None
        controls.set_directions(None if labels is None else labels["xyz".index(self._mosaic_axis())])
        columns = controls.settings()[2]
        handler = getattr(self._callbacks, "viewer_mosaic_sources", None)
        if not callable(handler):
            handler = getattr(self._callbacks, "viewer_mosaic_tiles", None)
        if not callable(handler):
            return
        indices = controls.indices()
        try:
            tiles = handler(self._mosaic_axis(), indices)
        except Exception:
            tiles = []
        if not tiles:
            self._mosaic.clear()
            return
        last = self._last_set_views or {}
        self._mosaic.show_tiles(
            ORIENTATIONS[controls.orientation][1], tiles, columns,
            show_crosshair=bool(last.get("show_crosshair", False)), zoom_scale=last.get("zoom_scale"),
            selected_index=self._mosaic_selected(),
        )
        self._tile_voxels = [t.get("voxel") for t in tiles]
        self._draw_tile_rois()

    # ----- position: voxel number, scanner mm or mm from the zero point -----

    def _position_call(self, name: str, *args) -> None:
        handler = getattr(self._callbacks, name, None)
        if callable(handler):
            handler(*args)

    def _position_fields(self) -> bool:
        """True while the slice fields show mm."""
        return self._position.get("values") is not None

    def _show_number(self, axis: str, force: bool = False) -> None:
        """The slice number in its field; a text being typed stays while the slice is the same."""
        if self._position_fields():
            return
        text = str(self._axis_vars[axis].get())
        if force or text != self._axis_shown.get(axis):
            self._axis_shown[axis] = text
            self._axis_texts[axis].set(text)

    def _on_number_entry(self, axis: str, on_change) -> None:
        """Take over the typed slice number (the scale keeps it in range); any other text goes back."""
        var = self._axis_vars[axis]
        typed = self._axis_texts[axis].get().strip()  # before a waiting wheel step rewrites the box
        self.flush_wheel()  # the typed number is newer than it
        try:
            var.set(int(float(typed)))
        except (ValueError, OverflowError):  # empty, a word, nan, inf
            self._show_number(axis, force=True)
            return
        self._show_number(axis, force=True)
        on_change(var.get())

    def _on_position_entry(self, callbacks, axis: str) -> None:
        text = self._axis_texts[axis].get()
        if text == self._axis_shown.get(axis):
            return  # nothing typed: rounding must not move the crosshair
        self.flush_wheel()
        try:
            value = float(text.strip())
        except ValueError:
            self._axis_texts[axis].set(self._axis_shown.get(axis, ""))
            return
        self._axis_shown[axis] = text
        handler = getattr(callbacks, "on_viewer_position_entry", None)
        if callable(handler):
            handler(axis, value)

    def set_position(self, state: dict) -> None:
        """The position choice, the slice fields and (for the next views) the slice titles."""
        was = self._position_fields()
        self._position = dict(state)
        self._position_box.show(state)
        values, names = state.get("values"), state.get("axes")
        for k, axis in enumerate("xyz"):
            entry, var = self._axis_entries[axis], self._axis_texts[axis]
            self._axis_labels[axis].configure(text=axis.upper() if values is None else names[k])
            if values is None:
                if was:
                    entry.configure(width=self._entry_chars)
                    self._show_number(axis, force=True)
                continue
            typing = was and var.get() != self._axis_shown.get(axis) and entry.focus_displayof() is entry
            if not was:
                entry.configure(width=POSITION_CHARS)
            self._axis_shown[axis] = values[k]
            if not typing:
                var.set(values[k])
        if was != (values is not None):
            self._refit.mark()  # the fields have another width

    def _mosaic_selected(self) -> Optional[int]:
        """Crosshair slice index on the mosaic axis (None when unknown)."""
        scan = self._tile_call("viewer_mosaic_scan")
        if scan is not None:
            return scan[1]["xyz".index(self._mosaic_axis())]
        var = {"x": self._x_var, "y": self._y_var, "z": self._z_var}[self._mosaic_axis()]
        try:
            return int(var.get())
        except Exception:
            return None

    def _on_mosaic_capture(self) -> None:
        """One screenshot of the whole mosaic (same save flow as the slice views)."""
        self.flush_wheel()
        if self._last_indices is None:
            return
        handler = getattr(self._callbacks, "on_viewer_capture", None)
        if not callable(handler):
            return
        try:
            path = handler(ORIENTATIONS[self._mosaic_controls.orientation][1], self._last_indices)
        except Exception:
            return
        if not path:
            return
        filename = str(path)
        if not messagebox.askyesno("Viewport Capture", f"Save capture to:\n{filename}"):
            return
        try:
            self._mosaic.capture_to_file(filename)
        except Exception:
            pass

    def _on_mosaic_click(self, plane: str, slice_index: int, row: int, col: int) -> None:
        self.flush_wheel()
        if self._tile_call("on_viewer_tile_jump", plane, int(slice_index), int(row), int(col)):
            return
        handler = getattr(self._callbacks, "on_viewer_jump", None)
        if not callable(handler):
            return
        current = (self._x_var.get(), self._y_var.get(), self._z_var.get())
        handler(*click_indices(plane, current, slice_index, row, col))

    def _show_only(self, plane: str) -> None:
        for name, vp in self._views.items():
            if name != plane:
                vp.clear_shape_overlay()

    def set_rois(self, rois) -> None:
        """Draw the controller's ROIs as outlines with their id.

        ``rois`` is a list of ``(id, shape, geometry, axis, color, visible)``; an outline is drawn on
        the plane of its axis only while ``visible`` (the ROI's slice is the shown one).
        """
        self._rois_drawn = list(rois or ())
        for plane, vp in self._views.items():
            outlines = []
            for roi_id, shape, geometry, axis, color, visible in rois or ():
                if visible and plane_axis(plane) == axis:
                    r0, r1, c0, c1 = roi_extent(plane, shape, geometry)
                    outlines.append((shape, r0, r1, c0, c1, color, roi_id))
            vp.set_roi_outlines(outlines)
        self._draw_tile_rois()

    def _on_view_click(self, plane: str, row: int, col: int) -> None:
        self._last_click_plane = plane
        self.flush_wheel()
        handler = getattr(self._callbacks, "on_viewer_jump", None)
        if not callable(handler):
            return
        xi = self._x_var.get()
        yi = self._y_var.get()
        zi = self._z_var.get()
        if plane == "xz":
            zi, xi = int(row), int(col)
        elif plane == "xy":
            yi, xi = int(row), int(col)
        elif plane == "zy":
            yi, zi = int(row), int(col)
        handler(xi, yi, zi)

    def _on_view_scroll(self, plane: str, direction: int) -> None:
        if self._suspend_callbacks:
            return
        axis = None
        var = None
        scale = None
        if plane == "xy":
            axis, var, scale = "z", self._z_var, self._z_scale
        elif plane == "xz":
            axis, var, scale = "y", self._y_var, self._y_scale
        elif plane == "zy":
            axis, var, scale = "x", self._x_var, self._x_scale
        if axis is None or var is None or scale is None:
            return
        try:
            max_val = int(scale.cget("to"))
        except Exception:
            max_val = 0
        state = self._drop_stale_wheel()
        cur = int(var.get())
        step = 1 if int(direction) > 0 else -1
        nxt = max(0, min(max_val, cur + step))
        if nxt == cur:
            return
        stride = state.get("stride", (1, 1, 1))["xyz".index(axis)]
        if stride > 1:  # over an underlay one step is one of its slices (``_ul_axis``): to its middle pixel
            nxt = max(0, min(max_val, (cur // stride + step) * stride + stride // 2))
            if nxt == cur:
                return
        if stride > 1 and axis in self._wheel and abs(nxt - self._wheel[axis][0]) == 1:
            self.flush_wheel()  # one pixel from the drawn index would be read as one step (``_ul_axis``)
        self._wheel[axis] = (self._wheel.get(axis, (cur, cur))[0], nxt)
        var.set(nxt)
        self._wheel_job.mark()

    # ----- merged wheel steps: the sliders move at once, the drawing follows when Tk is idle -----

    def _wheel_state(self) -> dict:
        return self._tile_call("viewer_wheel_state") or {}

    def _drop_stale_wheel(self) -> dict:
        """Forget waiting steps of another scan or grid; returns the current wheel state."""
        state = self._wheel_state()
        if state.get("scene") != self._wheel_scene:
            self._wheel.clear()
            self._wheel_scene = state.get("scene")
        return state

    def flush_wheel(self) -> None:
        """Apply the waiting wheel steps now: before anything else moves the position or reads it."""
        if self._wheel:
            self._wheel_job.run()

    def _apply_wheel(self) -> None:
        self._wheel_applying = True
        try:
            while self._wheel:
                self._drop_stale_wheel()
                if not self._wheel:
                    break
                axis = next(iter(self._wheel))
                base, index = self._wheel.pop(axis)
                if index == base:
                    continue  # back at the drawn index: nothing to draw
                {"x": self._x_var, "y": self._y_var, "z": self._z_var}[axis].set(index)
                handler = getattr(self._callbacks, "on_viewer_axis_change", None)
                if callable(handler):
                    handler(axis, index)
        finally:
            self._wheel_applying = False

    def _on_view_zoom(self, plane: str, delta: float, rc: Optional[tuple[int, int]]) -> None:
        self._last_zoom_source = str(plane)
        handler = getattr(self._callbacks, "on_viewer_zoom_step", None)
        if callable(handler):
            handler(float(delta), str(plane), rc)

    def set_3d(self, provider, key=None) -> None:
        """The scene of the layers drawn in 3D (see ``View3DPane.set_scene_provider``)."""
        self.pane3d.set_scene_provider(provider, key)

    @staticmethod
    def _call(callbacks, name: str) -> None:
        handler = getattr(callbacks, name, None)
        if callable(handler):
            handler()

    def _load_box_has_content(self) -> bool:
        return bool(self._load_box.pack_slaves())

    @staticmethod
    def _pack_pad_x(widget) -> int:
        try:
            pad = widget.pack_info().get("padx", 0)
        except tk.TclError:
            return 0
        if isinstance(pad, (tuple, list)):
            return sum(int(str(v)) for v in pad)
        return 2 * int(str(pad))

    def _leaf_need(self, widget) -> int:
        """Requested width of ``widget`` from its packed leaves (a frame's own request is stale until idle)."""
        if widget is self._frame_scale:
            border = int(widget.winfo_reqwidth()) - int(widget.cget("length"))
            return FRAME_SLIDER_FULL + border
        try:
            children = widget.pack_slaves()
        except tk.TclError:
            children = []
        if not children:
            return int(widget.winfo_reqwidth())
        total = 0
        for child in children:
            total += self._leaf_need(child) + self._pack_pad_x(child)
        return total

    def _play_pad(self) -> int:
        return 2 * (2 if self._dense else 4)  # left of the playback controls, on the Frame line

    def _frame_line_need(self) -> int:
        """Width the Frame line asks without the load box and with the full slider; independent of where the
        load box and the playback controls are."""
        total = self._leaf_need(self._play_box) + self._play_pad()
        for slave in self._frame_inner.pack_slaves():
            if slave is self._load_box or slave is self._play_box:
                continue
            total += self._leaf_need(slave) + self._pack_pad_x(slave)
        return total

    def _extra_need(self) -> int:
        """Width of the extra dimension rows side by side; independent of how they are stacked."""
        return sum(self._leaf_need(row) + 10 for row in self._extra_frame_ref.winfo_children())

    def _bar_names(self) -> list:
        """The labels under the views that hold a name from the data: (label, tooltip, text before the name,
        name, text after it, the text counted in the required width, the floor in characters)."""
        name = self._frame_name
        parts = [(self._frame_name_label, self._frame_name_tip, "Frame (" if name else "Frame", name,
                  ")" if name else "", "Frame", NAME_FLOOR_CHARS)]
        if self._fg_label.winfo_manager():
            head, equals, tail = self._fg_text.partition(" = ")
            parts.append((self._fg_label, self._fg_tip, head + equals, tail, "", head, FRAME_TEXT_FLOOR_CHARS))
        if self._extra_frame_ref.winfo_manager():
            for index, (label, tip) in enumerate(self._extra_name_labels):
                parts.append((label, tip, "", self._extra_labels[index], "", f"Dim {index + 5}", NAME_FLOOR_CHARS))
        return parts

    def _fit_bar_names(self, need: int, width: int) -> int:
        """Cut the names under the views to their room and return ``need`` with no name counted.

        The bar asks for that width, so no name widens the window. A name takes its share of what the bar has
        beyond it (``width``), and not less than its floor: the Frame slider and the lines below give that."""
        parts = self._bar_names()
        font = style_font(self._frame_name_label, "TLabel", "TkDefaultFont")

        def shown(label) -> str:  # a label with a textvariable has no "text" of its own
            return self._fg_label_var.get() if label is self._fg_label else str(label.cget("text"))

        bare = need
        for label, _tip, _before, _name, _after, counted, _floor in parts:
            bare -= font.measure(shown(label)) - font.measure(counted)
        named = sum(1 for part in parts if part[3])
        spare = max(0, width - bare) // max(named, 1)
        for label, tip, before, name, after, counted, floor in parts:
            whole = text = before + name + after
            room = font.measure(counted) + max(font.measure("0" * floor), spare)
            if name and font.measure(whole) > room:
                text = fit_name(before, name, after, font, room)
            tip.text = whole if text != whole else ""
            if shown(label) == text:
                continue
            if label is self._fg_label:
                self._fg_label_var.set(text)
            else:
                label.configure(text=text)
        return bare

    def _place_load_box(self) -> None:
        """Place the parts under the views so that every control is whole.

        The load box is left of the Frame label when the line has room, else on its own line. The Frame slider
        gives what is still missing, down to ``FRAME_SLIDER_MIN``. When that is not enough, the extra
        dimensions and Slicepack go below, then the playback controls. Only numbers that do not depend on
        where the parts are now are used (the room's width, requested widths of the parts).
        """
        box, scale = self._load_box, self._frame_scale
        content = self._load_box_has_content()
        box_need = self._leaf_need(box) + (LOAD_BOX_PAD // 2 if self._dense else LOAD_BOX_PAD) if content else 0
        has_extra = bool(self._extra_frame_ref.winfo_manager())
        has_pack = bool(self._slicepack_ref.winfo_manager())
        extra = self._extra_need() if has_extra else 0
        pack = self._leaf_need(self._slicepack_ref) if has_pack else 0
        side = extra + pack + (LOAD_LINE_GAP if has_extra or has_pack else 0)
        need = self._frame_line_need() + side
        width = int(self._bar_room.winfo_width())
        bare = self._fit_bar_names(need, width - box_need)
        extra = self._extra_need() if has_extra else 0  # with the names as they are now
        side = extra + pack + (LOAD_LINE_GAP if has_extra or has_pack else 0)
        need = self._frame_line_need() + side
        notice = int(self._load_notice.winfo_reqwidth()) if str(self._load_notice.cget("text")) else 0
        self._bar_room.configure(width=max(bare, notice))
        width = int(self._bar_room.winfo_width())
        give = FRAME_SLIDER_FULL - FRAME_SLIDER_MIN
        missing, wrap, side_below, play_below = 0, False, False, False
        if width > 1:
            missing = need - width
            if content:
                with_box = missing + box_need
                if with_box > give:
                    wrap = True
                else:
                    missing = with_box
            if missing > give and side:
                side_below = True
                missing -= side
            if missing > give and self._frame_row.winfo_manager() == "pack":
                play_below = True
                missing -= self._leaf_need(self._play_box) + self._play_pad()
        length = FRAME_SLIDER_FULL - max(0, min(missing, give))
        if int(scale.cget("length")) != length:
            scale.configure(length=length)
        self._load_wrapped = wrap
        self._place_play_box(play_below)
        self._place_side_boxes(side_below, width, extra, pack)
        if not content:
            box.pack_forget()
            box.grid_forget()
        elif wrap:
            if box.winfo_manager() != "grid":
                box.pack_forget()
                box.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0), in_=self._bottom_bar)
        elif box.winfo_manager() != "pack":
            box.grid_forget()
            ref = self._frame_row if self._frame_row.winfo_manager() == "pack" else self._play_box
            box.pack(side=tk.LEFT, padx=(0, 4 if self._dense else 8), before=ref)

    def _place_play_box(self, below: bool) -> None:
        """The playback controls on the Frame line, or on the line under it."""
        play = self._play_box
        if below:
            if play.winfo_manager() != "grid":
                play.pack_forget()
                play.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0), in_=self._bottom_bar)
        elif play.winfo_manager() != "pack":
            play.grid_forget()
            # before the frame group toggle and label, which follow the playback controls
            after = [w for w in self._frame_inner.pack_slaves() if w in (self._flatten_check, self._fg_label)]
            where = {"before": after[0]} if after else {"in_": self._frame_inner}
            play.pack(side=tk.LEFT, padx=(self._play_pad(), 0), **where)

    def _place_side_boxes(self, below: bool, width: int, extra: int, pack: int) -> None:
        """Extra dimensions and Slicepack right of the Frame line, or under it (side by side when they fit)."""
        rows = self._extra_frame_ref.winfo_children()
        stacked = below and len(rows) > 1 and extra > width
        for index, row in enumerate(rows):
            self._regrid(row, row=index if stacked else 0, column=0 if stacked else index)
        if self._extra_frame_ref.winfo_manager():
            if below:
                self._regrid(self._extra_frame_ref, row=3, column=0, columnspan=4, padx=0, pady=(4, 0))
            else:
                self._regrid(self._extra_frame_ref, row=0, column=1, columnspan=1, padx=(10, 0), pady=0)
        if not self._slicepack_ref.winfo_manager():
            return
        if not below:
            self._regrid(self._slicepack_ref, row=0, column=2, columnspan=1, sticky="e", pady=0)
        elif not extra:
            self._regrid(self._slicepack_ref, row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
        elif extra + pack + LOAD_LINE_GAP <= width:
            self._regrid(self._slicepack_ref, row=3, column=0, columnspan=4, sticky="e", pady=(4, 0))
        else:
            self._regrid(self._slicepack_ref, row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))

    @staticmethod
    def _regrid(widget, **options) -> None:
        """Grid ``widget`` again only when its cell changes (no layout work, no loop)."""
        info = widget.grid_info()
        if any(str(info.get(key)) != str(options[key]) for key in ("row", "column", "columnspan", "sticky")
               if key in options):
            widget.grid(**options)

    def set_load_state(self, state: dict) -> None:
        """``mode`` none / preview / loading; ``frames`` N; ``percent`` of a running Full load; ``notice``."""
        mode = str(state.get("mode", "none"))
        frames = int(state.get("frames", 1) or 1)
        for widget in (self._load_badge, self._full_button, self._full_progress, self._cancel_button):
            widget.pack_forget()
        if mode != "loading":
            self._full_progress.stop()
        if mode == "preview" and frames > 1:
            self._load_badge.configure(text=f"Preview 1/{frames}")
            self._load_badge.pack(side=tk.LEFT, padx=(0, 4 if self._dense else 8))
            self._full_button.pack(side=tk.LEFT)
        elif mode == "loading":
            self._load_badge.configure(text="")
            if state.get("indeterminate"):  # a hook that reports no progress: a moving bar, no percent
                self._full_progress.configure(mode="indeterminate")
                self._full_progress.start(40)
            else:
                self._full_progress.stop()
                self._full_progress.configure(mode="determinate", value=float(state.get("percent", 0.0) or 0.0))
            self._full_progress.pack(side=tk.LEFT, padx=(0, 6))
            self._cancel_button.pack(side=tk.LEFT)
        else:
            self._load_badge.configure(text="")
        notice = str(state.get("notice", "") or "")
        self._load_notice.configure(text=notice)
        if notice:
            self._load_notice.grid(row=5, column=0, columnspan=4, sticky="w", pady=(4, 0))
        else:
            self._load_notice.grid_forget()
        self._load_mode = mode
        self._sync_load_gate()
        self._place_load_box()

    def set_ranges(self, *, x: int, y: int, z: int, frames: int, slicepacks: int) -> None:
        for scale, count in ((self._x_scale, x), (self._y_scale, y), (self._z_scale, z)):
            if int(float(scale.cget("to"))) != max(count - 1, 0):
                self._wheel.clear()  # another range: a waiting step belongs to the old one
        self._x_scale.configure(to=max(x - 1, 0))
        self._y_scale.configure(to=max(y - 1, 0))
        self._z_scale.configure(to=max(z - 1, 0))
        self._frame_scale.configure(to=max(frames - 1, 0))
        self._slicepack_scale.configure(to=max(slicepacks - 1, 0))
        self._frames_count = max(int(frames), 1)
        self._slicepacks_count = max(int(slicepacks), 1)
        self._axis_counts = {"x": max(int(x), 1), "y": max(int(y), 1), "z": max(int(z), 1)}
        if self._frames_count <= 1:
            self._frame_row.pack_forget()  # the playback controls stay: they can step a slice axis
        else:
            after = [w for w in self._frame_inner.pack_slaves() if w not in (self._load_box, self._frame_row)]
            self._frame_row.pack(side=tk.LEFT, **({"before": after[0]} if after else {}))
        self._frame_box.grid()
        self._sync_load_gate()
        if self._slicepacks_count <= 1:
            self._slicepack_box.grid_remove()
        else:
            self._slicepack_box.grid()
        self._place_load_box()

    def set_extra_dims(self, sizes: list[int], indices: list[int], names: Optional[tuple] = None) -> None:
        if names is not None:
            self._extra_names = tuple(str(n) for n in names)
        self._last_extra = (list(sizes), list(indices))
        if not sizes:
            for widget in self._extra_frame.winfo_children():
                widget.destroy()
            self._extra_dim_vars = []
            self._extra_dim_scales = []
            self._extra_name_labels = []
            self._extra_frame.grid_remove()
            self._place_load_box()
            return
        labels = tuple(self._extra_label(i) for i in range(len(sizes)))
        if len(self._extra_dim_scales) != len(sizes) or labels != getattr(self, "_extra_labels", ()):
            self._extra_labels = labels
            for widget in self._extra_frame.winfo_children():
                widget.destroy()
            self._extra_dim_vars = []
            self._extra_dim_scales = []
            self._extra_name_labels = []
            for idx, size in enumerate(sizes):
                var = tk.IntVar(master=self, value=0)
                row, scale = self._create_slider_row(
                    self._extra_frame, labels[idx], var,
                    lambda v, i=idx: self._on_extra_dim(i, v), length=160
                )
                row.grid(row=0, column=idx, sticky="w", padx=(0, 10))
                name_label = row.winfo_children()[0]
                self._extra_name_labels.append((name_label, Tooltip(name_label, "")))
                self._extra_dim_vars.append(var)
                self._extra_dim_scales.append(scale)
        for idx, size in enumerate(sizes):
            try:
                self._extra_dim_scales[idx].configure(to=max(int(size) - 1, 0))
            except Exception:
                pass
            if idx < len(indices):
                self._extra_dim_vars[idx].set(int(indices[idx]))
        self._extra_frame.grid()
        self._place_load_box()
        self._sync_load_gate()

    def _extra_label(self, index: int) -> str:
        """Slider label of group ``index + 1``: brkraw's axis name (``Echo``), else ``Dim 5``."""
        name = self._extra_names[index] if index < len(self._extra_names) else ""
        return str(name).strip().replace("_", " ").capitalize() if str(name).strip() else f"Dim {index + 5}"

    def set_indices(self, *, x: int, y: int, z: int, frame: int, slicepack: int) -> None:
        if self._wheel:
            self._drop_stale_wheel()
        shown = {"x": int(x), "y": int(y), "z": int(z)}
        for axis, (base, index) in list(self._wheel.items()):
            if self._wheel_applying:  # drawn by another waiting step: this one still waits
                self._wheel[axis] = (shown[axis], index)
            elif shown[axis] != base:  # moved by something else, which is newer: the waiting step is done with
                del self._wheel[axis]
                continue
            shown[axis] = index
        self._suspend_callbacks = True
        try:
            self._x_var.set(shown["x"])
            self._y_var.set(shown["y"])
            self._z_var.set(shown["z"])
            self._frame_var.set(int(frame))
            self._slicepack_var.set(int(slicepack))
        finally:
            self._suspend_callbacks = False

    def set_background(self, name: str) -> None:
        """Black or white behind the slice views, the mosaic and the 3D pane (drawn by the next render)."""
        name = normalize_background(name)
        if name == self._background:
            return
        self._background = name
        white = name == "white"
        for vp in (self._xz, self._xy, self._zy):
            vp.set_white_background(white)
        self._mosaic.set_white_background(white)
        self.pane3d.set_white_background(white)

    def set_crosshair_style(self, style: Optional[dict]) -> None:
        for vp in (self._xz, self._xy, self._zy):
            vp.set_crosshair_style(style)
        self._mosaic.set_crosshair_style(style)

    def set_smooth(self, smooth: bool) -> None:
        for vp in (self._xz, self._xy, self._zy):
            vp.set_smooth(smooth)
        self._mosaic.set_smooth(smooth)

    def draw_draft(self, planes: dict, step: int) -> None:
        """The picture of a drag: ``planes`` maps a view to ``(layers below, moved layer, layers above)``."""
        for name, view in self._views.items():
            view.draft_draw(*planes[name], step)

    def set_views(
        self,
        views: dict,
        *,
        indices: Optional[tuple[int, int, int]] = None,
        res: Optional[dict[str, tuple[float, float]]] = None,
        crosshair: Optional[dict] = None,
        show_crosshair: bool = False,
        lock_scale: bool = True,
        allow_overflow: bool = False,
        overflow_blend: float | None = None,
        zoom_scale: float | None = None,
        window: tuple[float, float] | None = None,
        layers: dict | None = None,
        direction_labels: dict | None = None,
    ) -> None:
        self._last_indices = indices
        self._last_set_views = {"show_crosshair": show_crosshair, "zoom_scale": zoom_scale}
        self._tool_box.refresh()  # the selected layer or its undo state may have changed
        layers = layers or {}
        if not views:
            self._xz.clear()
            self._xy.clear()
            self._zy.clear()
            self._mosaic.clear()
            return
        crosshair = crosshair or {}
        res = res or {}
        direction_labels = direction_labels or {}
        titles = self._position.get("titles") or {}
        for plane, vp in (("xz", self._xz), ("xy", self._xy), ("zy", self._zy)):
            vp.set_direction_labels(direction_labels.get(plane))
            vp.capture_title = titles.get(plane, "")  # a saved slice in mm carries its position
        # Shared scale ensures planes stay consistent; blend fit/fill and apply zoom.
        lock_mm_per_px = (
            self._compute_shared_mm_per_px(
                views,
                res,
                fill=allow_overflow,
                overflow_blend=overflow_blend,
                zoom_scale=zoom_scale,
            )
            if lock_scale
            else None
        )
        debug_log.event("shared-scale", "mm_per_px=%s", lock_mm_per_px)
        if "xz" in views:
            self._xz.set_view(
                base=views["xz"],
                title=titles.get("xz") or f"X-Z (y={indices[1] if indices else 0})",
                res=res.get("xz", (1.0, 1.0)),
                crosshair=crosshair.get("xz"),
                focus_rc=crosshair.get("xz"),
                use_cursor_focus=self._last_zoom_source == "xz",
                show_crosshair=show_crosshair,
                mm_per_px=lock_mm_per_px,
                allow_overflow=allow_overflow,
                zoom_scale=zoom_scale,
                window=window,
                layers=layers.get("xz"),
                picture=self._seen("y"),
            )
        if "xy" in views:
            self._xy.set_view(
                base=views["xy"],
                title=titles.get("xy") or f"X-Y (z={indices[2] if indices else 0})",
                res=res.get("xy", (1.0, 1.0)),
                crosshair=crosshair.get("xy"),
                focus_rc=crosshair.get("xy"),
                use_cursor_focus=self._last_zoom_source == "xy",
                show_crosshair=show_crosshair,
                mm_per_px=lock_mm_per_px,
                allow_overflow=allow_overflow,
                zoom_scale=zoom_scale,
                window=window,
                layers=layers.get("xy"),
                picture=self._seen("z"),
            )
        if "zy" in views:
            self._zy.set_view(
                base=views["zy"],
                title=titles.get("zy") or f"Z-Y (x={indices[0] if indices else 0})",
                res=res.get("zy", (1.0, 1.0)),
                crosshair=crosshair.get("zy"),
                focus_rc=crosshair.get("zy"),
                use_cursor_focus=self._last_zoom_source == "zy",
                show_crosshair=show_crosshair,
                mm_per_px=lock_mm_per_px,
                allow_overflow=allow_overflow,
                zoom_scale=zoom_scale,
                window=window,
                layers=layers.get("zy"),
                picture=self._seen("x"),
            )
        self._last_zoom_source = None
        self._refresh_mosaic()

    def _seen(self, axis: str) -> bool:
        """True when the layout shows the view of ``axis`` (in the mosaic the views rest)."""
        return axis in cell_map(self._layout.layout, self._layout.single)

    def _compute_shared_mm_per_px(
        self,
        views: dict,
        res: dict[str, tuple[float, float]],
        *,
        fill: bool = False,
        overflow_blend: float | None = None,
        zoom_scale: float | None = None,
    ) -> Optional[float]:
        candidates: list[float] = []
        # only the viewports the layout shows (cell_map, not winfo_ismapped: the first drawing can come
        # before the window is mapped) take part; a hidden one keeps the size of its old cell
        shown = cell_map(self._layout.layout, self._layout.single)
        for plane, viewport in (("xz", self._xz), ("xy", self._xy), ("zy", self._zy)):
            if {"xz": "y", "xy": "z", "zy": "x"}[plane] not in shown:
                continue
            base = views.get(plane)
            if base is None:
                continue
            shape = getattr(base, "shape", None)
            if not shape or len(shape) < 2:
                continue
            rows = int(shape[0])
            cols = int(shape[1])
            row_res, col_res = res.get(plane, (1.0, 1.0))
            try:
                width_mm = float(cols) * float(col_res)
                height_mm = float(rows) * float(row_res)
            except Exception:
                continue
            if width_mm <= 0 or height_mm <= 0:
                continue
            cw, ch = viewport.get_canvas_size()
            if cw < 8 or ch < 8:
                continue
            fit_mm = max(width_mm / float(cw), height_mm / float(ch))
            fill_mm = min(width_mm / float(cw), height_mm / float(ch))
            if overflow_blend is not None:
                blend = max(0.0, min(float(overflow_blend), 1.0))
                target_mm = fit_mm - (fit_mm - fill_mm) * blend
            elif fill:
                target_mm = fill_mm
            else:
                target_mm = fit_mm
            if zoom_scale is not None:
                try:
                    zs = float(zoom_scale)
                    if zs > 0:
                        target_mm = target_mm / zs
                except Exception:
                    pass
            candidates.append(target_mm)
        if not candidates:
            return None
        if overflow_blend is not None:
            return max(candidates)
        if fill:
            # Use the narrow-side fit as the fill target, with a small buffer.
            min_mm = min(candidates)
            max_mm = max(candidates)
            relaxed = min_mm * 1.05
            return min(relaxed, max_mm)
        return max(candidates)

    def _tc_cb(self, name: str):
        def call(*args):
            handler = getattr(self._callbacks, name, None)
            if callable(handler):
                handler(*args)

        return call

    def timecourse_look(self) -> dict:
        """Fold state and open height of the Timecourse panel."""
        if self._tc_pending is not None:
            return dict(self._tc_pending)
        height = self._tc_open_height
        total = int(self._split.winfo_height())
        if not self.timecourse.folded and total > 1:
            height = total - int(self._split.sashpos(0))
        return {"folded": bool(self.timecourse.folded), "height": int(height)}

    def apply_timecourse_look(self, look: dict) -> None:
        """Restore the fold state and height, as soon as the split has a size."""
        self._tc_pending = {**self.timecourse_look(), **look}
        if self._tc_job is not None:
            self.after_cancel(self._tc_job)
            self._tc_job = None
        self._place_timecourse(50)

    def _place_timecourse(self, tries: int) -> None:
        self._tc_job = None
        if tries and (not self._split.winfo_ismapped() or int(self._split.winfo_height()) <= 1):
            self._tc_job = self.after(100, lambda: self._place_timecourse(tries - 1))
            return
        look, self._tc_pending = self._tc_pending, None
        if look is None:
            return
        self._tc_open_height = int(look.get("height") or self.TC_OPEN_HEIGHT)
        if look["folded"]:
            self.timecourse.fold()
        elif self.timecourse.folded:
            self.timecourse.unfold()  # moves the sash
        else:
            self._move_sash_for_fold(False)

    def set_fps(self, fps: int) -> None:
        self._fps_var.set(clamp_fps(fps))

    def _on_timecourse_fold(self, folded: bool) -> None:
        """Fold: the panel keeps its header only; unfold: it gets its last height back (the sash moves)."""
        try:
            self._move_sash_for_fold(folded)
        except tk.TclError:
            pass
        if not folded:  # the controller draws the shown tab (the sash is in place first)
            handler = getattr(self._callbacks, "on_viewer_timecourse_unfolded", None)
            if callable(handler):
                handler()

    def _move_sash_for_fold(self, folded: bool) -> None:
        total = int(self._split.winfo_height())
        if total <= 1:
            return
        if folded:
            cur = total - int(self._split.sashpos(0))
            if cur > self.timecourse.header_height() + 20:
                self._tc_open_height = cur
            pos = total - self.timecourse.header_height()
        else:
            pos = total - max(self._tc_open_height, 160)
        self._set_sash(max(pos, 60))

    def _set_sash(self, pos: int) -> None:
        try:
            self._split.sashpos(0, int(pos))
            self.update_idletasks()
        except tk.TclError:
            return
        self._refit.run()  # now, so the mapping is valid before the next mouse event

    def _on_resize(self, *events: object) -> None:
        """Mark the refit as due (``events``: a <Configure>; none: asked for, so drawn without a size change)."""
        if events:
            debug_log.event("viewer-host", "configure %sx%s",
                            getattr(events[0], "width", "?"), getattr(events[0], "height", "?"))
        else:
            self._refit_forced = True
        self._refit.mark()

    def _lay_out(self) -> None:
        """Refit, first part: what takes height from the views."""
        self._place_axis_boxes()
        self._place_mosaic_controls()
        self._place_load_box()
        self.update_idletasks()
        self._align_axis_row()  # the views have their widths now
        self._bar_room.configure(height=self._bottom_bar.winfo_reqheight())

    def _shown_views(self) -> list:
        if self._layout.layout == "mosaic":
            return [tile for _i, tile in self._mosaic.shown]
        shown = cell_map(self._layout.layout, self._layout.single)
        return [vp for axis, vp in (("y", self._xz), ("z", self._xy), ("x", self._zy)) if axis in shown]

    def _draw_views(self) -> None:
        """Refit, second part: the shared scale from the present sizes and one draw of each shown view."""
        forced, self._refit_forced = self._refit_forced, False
        if not forced and not any(vp.stale() for vp in self._shown_views()):
            return
        handler = getattr(self._callbacks, "on_viewer_resize", None)
        if callable(handler) and (forced or self._layout.layout != "mosaic"):  # tiles share no scale with the views
            handler()  # pushes the views again, with the shared scale of these sizes
        for vp in self._shown_views():
            vp.draw_if_stale()


class _MovieSource:
    """What the Save movie popup needs from the panel and the controller."""

    def __init__(self, panel: "ViewerRightPanel") -> None:
        self._p = panel

    def axis_count(self, axis: str) -> int:
        return self._p.axis_count(axis)

    def axis_index(self, axis: str) -> int:
        return self._p.axis_index(axis)

    def frames_ready(self) -> bool:
        return self._p.frames_ready()

    def frames_loading(self) -> bool:
        return self._p.frames_loading()

    def goto(self, axis: str, index: int) -> None:
        self._p._goto_axis(axis, index)

    def ready(self) -> bool:
        return not self._p._frame_busy()

    def grab(self, view: str):
        return self._p.movie_grab(view)

    def probe(self, view: str):
        return self._p.movie_probe(view)
