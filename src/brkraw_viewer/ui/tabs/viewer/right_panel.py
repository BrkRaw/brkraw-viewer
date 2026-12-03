from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox
from typing import Optional

from brkraw_viewer.core.roi import RoiDrag, plane_axis
from brkraw_viewer.ui.components.viewport import ViewportCanvas
from brkraw_viewer.ui.tabs.viewer.mosaic import ORIENTATIONS, MosaicControls, MosaicView, click_indices, tile_indices
from brkraw_viewer.ui.tabs.viewer.roi_tool_box import RoiToolBox
from brkraw_viewer.ui.tabs.viewer.view3d import View3DPane
from brkraw_viewer.ui.tabs.viewer.viewport_layout import ViewportLayout, visible_axes


class ViewerRightPanel(ttk.Frame):
    def __init__(self, parent: tk.Misc, *, callbacks, tool_box: Optional[RoiToolBox] = None) -> None:
        super().__init__(parent)
        self._callbacks = callbacks
        self._resize_job: Optional[str] = None
        self._value_var = tk.StringVar(master=self, value="[ - ]")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        axis_bar = ttk.LabelFrame(self, text="")
        axis_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        axis_bar.columnconfigure(0, weight=1)
        axis_bar.columnconfigure(1, weight=1)
        axis_bar.columnconfigure(2, weight=1)
        axis_bar.columnconfigure(3, weight=0)  # the "3D" pick (single layout only)
        axis_bar.columnconfigure(4, weight=0)  # layout toggles
        self._axis_boxes: dict = {}
        self._axis_labels: dict = {}

        def _axis_box(parent: tk.Misc, axis: str, var: tk.IntVar, on_change, column: int):
            pad_x = (0, 6) if column < 2 else (0, 0)
            box = ttk.Frame(parent)
            box.grid(row=0, column=column, sticky="n", padx=pad_x)
            
            row = ttk.Frame(box)
            row.pack(side=tk.TOP, pady=4)
            lbl = ttk.Label(row, text=axis)
            lbl.pack(side=tk.LEFT, padx=(0, 4))
            self._axis_boxes[axis.lower()] = box
            self._axis_labels[axis.lower()] = lbl
            lbl.bind("<Button-1>", lambda _e, a=axis.lower(): self._pick_axis(a))
            
            def _on_entry(_event):
                try:
                    val = var.get()
                    on_change(val)
                except Exception:
                    pass

            entry = ttk.Entry(row, textvariable=var, width=5)
            entry.pack(side=tk.LEFT, padx=(0, 4))
            entry.bind("<Return>", _on_entry)
            entry.bind("<FocusOut>", _on_entry)

            scale = tk.Scale(
                row,
                from_=0,
                to=0,
                orient=tk.HORIZONTAL,
                showvalue=False,
                command=on_change,
                length=100,
            )
            scale.pack(side=tk.LEFT)
            scale.configure(variable=var)
            return scale

        self._x_var = tk.IntVar(master=self, value=0)
        self._y_var = tk.IntVar(master=self, value=0)
        self._z_var = tk.IntVar(master=self, value=0)

        self._y_scale = _axis_box(axis_bar, "Y", self._y_var, lambda v: self._on_axis(callbacks, "y", v), 0)
        self._z_scale = _axis_box(axis_bar, "Z", self._z_var, lambda v: self._on_axis(callbacks, "z", v), 1)
        self._x_scale = _axis_box(axis_bar, "X", self._x_var, lambda v: self._on_axis(callbacks, "x", v), 2)

        self._label_3d = ttk.Label(axis_bar, text="3D")
        self._label_3d.grid(row=0, column=3, sticky="e", padx=(6, 6))
        self._label_3d.bind("<Button-1>", lambda _e: self._pick_axis("3d"))
        self._axis_labels["3d"] = self._label_3d

        # The ROI tool box lives in the top row (the tab passes it in); it decides who owns the mouse:
        # Crosshair, Selection (square / circle ROI drag; sticky until another mode or Esc) or painting (Segment tool section)
        # (left paints, right erases).
        self._roi_drag = RoiDrag()
        self._roi_previewed = False
        self._roi_tool_var = tk.StringVar(master=self, value="off")  # the drag tool in effect; this window's root
        self._stroke_button: Optional[int] = None
        self._tool_box = tool_box if tool_box is not None else RoiToolBox(self, callbacks=callbacks)
        self._paint = self._tool_box.paint
        self._paint.set_outline_sink(self._draw_outline)
        self._tool_box.set_listener(self._on_tool_mode)

        viewer_host = ttk.Frame(self)
        viewer_host.grid(row=1, column=0, sticky="nsew")
        viewer_host.bind("<Configure>", self._on_resize)

        self._xz = ViewportCanvas(viewer_host)
        self._xy = ViewportCanvas(viewer_host)
        self._zy = ViewportCanvas(viewer_host)

        self._layout = ViewportLayout(
            viewer_host, {"y": self._xz, "z": self._xy, "x": self._zy},
            callbacks=callbacks, on_change=self._on_layout_change,
            pane3d=lambda host: View3DPane(host, callbacks=callbacks),
        )
        self.pane3d: View3DPane = self._layout.pane3d  # type: ignore[assignment]
        self._layout.make_toggles(axis_bar).grid(row=0, column=4, sticky="e", padx=(6, 6))
        self._mosaic = MosaicView(viewer_host, on_click=self._on_mosaic_click)
        self._mosaic_controls = MosaicControls(axis_bar, on_change=self._on_mosaic_change)
        self._mosaic_controls.grid(row=0, column=0, columnspan=3, sticky="w", padx=(4, 0), pady=4)
        self._mosaic_controls.grid_remove()
        self._layout.set_mosaic_widget(self._mosaic)
        self._last_set_views: Optional[dict] = None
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
        self._xz.set_capture_callback(lambda: self._on_view_capture("xz", self._xz))
        self._xy.set_capture_callback(lambda: self._on_view_capture("xy", self._xy))
        self._zy.set_capture_callback(lambda: self._on_view_capture("zy", self._zy))

        self._views = {"xz": self._xz, "xy": self._xy, "zy": self._zy}
        for plane, vp in self._views.items():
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
            vp.bind_canvas("<Escape>", lambda _e: self._on_tool_escape())
            vp.bind_canvas("<Control-z>", lambda _e: self._paint.undo())
            vp.bind_canvas("<bracketleft>", lambda _e: self._on_brush_key(-1))  # [ shrinks the brush
            vp.bind_canvas("<bracketright>", lambda _e: self._on_brush_key(1))  # ] grows it
            vp.bind_canvas("<Motion>", lambda e, p=plane: self._on_brush_cursor(p, e))
            vp.bind_canvas("<Leave>", lambda _e, p=plane: self._views[p].clear_brush_preview())
            vp.bind_canvas("<Enter>", lambda _e, p=plane: self._focus_canvas(p))

        bottom_bar = ttk.Frame(self)
        bottom_bar.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        bottom_bar.columnconfigure(0, weight=0)
        bottom_bar.columnconfigure(1, weight=1)
        bottom_bar.columnconfigure(2, weight=0)
        
        frame_inner = ttk.Frame(bottom_bar)
        frame_inner.grid(row=0, column=0, sticky="w")
        self._frame_var = tk.IntVar(master=self, value=0)
        frame_row, self._frame_scale = self._create_slider_row(
            frame_inner, "Frame", self._frame_var, 
            lambda v: self._on_frame(callbacks, v), length=160
        )
        frame_row.pack(side=tk.LEFT)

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

        self._win_drag: Optional[dict] = None  # the canvas window drag (the Window bar is gone, spec G)

        self._slicepack_box = slicepack_box
        self._frame_box = frame_inner
        self._bottom_bar = bottom_bar
        self._frames_count = 1
        self._slicepacks_count = 1

        self._last_indices: Optional[tuple[int, int, int]] = None
        self._suspend_callbacks = False

    # ----- window / level of the base image -----

    def set_window(self, vmin: float, vmax: float, lo: float, hi: float, *, auto: bool = True) -> None:
        """Kept for the controller's push; the range now lives in the Layer box (spec G removed the Window bar)."""
        return None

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
        ttk.Label(row, text=label).pack(side=tk.LEFT, padx=(0, 4))
        
        def _on_entry(_event):
            try:
                val = var.get()
                command(val)
            except Exception:
                pass

        entry = ttk.Entry(row, textvariable=var, width=5)
        entry.pack(side=tk.LEFT, padx=(0, 4))
        entry.bind("<Return>", _on_entry)
        entry.bind("<FocusOut>", _on_entry)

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
        return row, scale

    def _on_axis(self, callbacks, axis: str, value: str) -> None:
        if self._suspend_callbacks:
            return
        handler = getattr(callbacks, "on_viewer_axis_change", None)
        if callable(handler):
            handler(axis, int(float(value)))

    def _on_frame(self, callbacks, value: str) -> None:
        if self._suspend_callbacks:
            return
        handler = getattr(callbacks, "on_viewer_frame_change", None)
        if callable(handler):
            handler(int(float(value)))

    def _on_view_capture(self, plane: str, viewport: ViewportCanvas) -> None:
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
        handler = getattr(callbacks, "on_viewer_slicepack_change", None)
        if callable(handler):
            handler(int(float(value)))

    def _on_extra_dim(self, index: int, value: str) -> None:
        if self._suspend_callbacks:
            return
        handler = getattr(self._callbacks, "on_viewer_extra_dim_change", None)
        if callable(handler):
            handler(int(index), int(float(value)))

    # ----- ROI tool -----

    def _on_tool_mode(self) -> None:
        """The box changed mode or shape: one tool owns the mouse at a time."""
        mode = self._tool_box.mode
        tool = self._tool_box.shape if mode == "selection" else "off"
        if mode != "selection" and self._roi_drag.dragging:
            self._cancel_roi_drag()  # leaving Selection drops a drag in progress (ROIs stay)
        if mode != "drawing":
            self._stroke_button = None  # the box already ended any stroke
            for vp in self._views.values():
                vp.clear_brush_preview()
                vp.clear_lasso_outline()
        self._roi_drag.set_tool(tool)
        self._roi_tool_var.set(tool)
        self._sync_click_enabled()
        handler = getattr(self._callbacks, "on_viewer_tool_mode", None)
        if callable(handler):
            handler(mode)

    def _sync_click_enabled(self) -> None:
        free = self._tool_box.mode == "crosshair"
        for vp in self._views.values():
            vp.set_click_enabled(free)  # voxel click only while no tool owns the button

    def _on_tool_press(self, plane: str, event, button: int = 1) -> None:
        mode = self._tool_box.mode
        if self._window_button(button):
            self._window_press(event)
            return
        if mode == "selection":
            if button == 1:
                self._on_roi_press(plane, event)
            return
        if mode != "drawing" or self._stroke_button is not None:
            return
        rc = self._roi_rc(plane, event)
        if rc is not None and self._paint.press(plane, rc[0], rc[1], erase=button != 1):
            self._stroke_button = button
            try:
                self._views[plane]._canvas.focus_set()  # Ctrl+Z and Esc go to this view
            except Exception:
                pass

    def _on_tool_double(self, plane: str, event) -> None:
        """Second press of a double-click: closes an open lasso polygon, else acts as a plain press."""
        if self._tool_box.mode == "drawing" and self._paint.tool == "lasso" and self._paint.polygon_open:
            self._paint.close_lasso()
            return
        self._on_tool_press(plane, event, 1)

    def _draw_outline(self, plane: Optional[str], points: list, closed: bool) -> None:
        for name, vp in self._views.items():
            if plane is not None and name == plane and points:
                vp.set_lasso_outline(points, closed=closed)
            else:
                vp.clear_lasso_outline()

    def _on_tool_move(self, plane: str, event, button: int = 1) -> None:
        mode = self._tool_box.mode
        if self._window_button(button):
            self._window_move(event)
            return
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
        if mode == "selection":
            if button == 1:
                self._on_roi_release(plane, event)
            return
        if mode == "drawing" and self._stroke_button == button:
            self._stroke_button = None
            self._paint.release()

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
        self._last_brush_event = (plane, event)
        if self._tool_box.mode != "drawing" or self._paint.tool in ("fill", "lasso"):
            self._views[plane].clear_brush_preview()
            return
        rc = self._roi_rc(plane, event)
        if rc is None:
            self._views[plane].clear_brush_preview()
            return
        size = 1 if self._paint.tool == "fill" else self._paint.brush_size()
        self._views[plane].set_brush_preview(
            rc[0], rc[1], size=size, shape="circle" if self._paint.brush_shape() == "disc" else "square",
            color="#ff5050" if self._paint.tool == "eraser" else "#ffcc00",
        )

    def _refresh_brush_cursor(self) -> None:
        last = getattr(self, "_last_brush_event", None)
        if last is not None:
            self._on_brush_cursor(*last)

    def _on_tool_escape(self) -> None:
        if self._tool_box.mode == "drawing":
            self._stroke_button = None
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
            handler(shape, geometry, axis)  # a drag never moves the crosshair; the mode stays Selection

    def _cancel_roi_drag(self) -> None:
        self._roi_drag.cancel()
        self._roi_previewed = False
        for vp in self._views.values():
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
        shown = visible_axes(self._layout.layout, self._layout.single)
        in_mosaic = self._layout.layout == "mosaic"
        if in_mosaic:
            shown = ()
            self._mosaic_controls.grid()
        else:
            self._mosaic_controls.grid_remove()
        for axis, box in self._axis_boxes.items():
            if axis in shown:
                box.grid()
            else:
                box.grid_remove()
        single = self._layout.layout == "single"
        if single:
            self._label_3d.grid()
        else:
            self._label_3d.grid_remove()
        for lbl in self._axis_labels.values():
            lbl.configure(cursor="hand2" if single else "")
        if in_mosaic:
            self._refresh_mosaic()
        if resize:
            self._on_resize()

    # ----- mosaic (G-0010 C2) -----

    def _mosaic_axis(self) -> str:
        return ORIENTATIONS[self._mosaic_controls.orientation][0]

    def _mosaic_extent(self) -> int:
        scale = {"x": self._x_scale, "y": self._y_scale, "z": self._z_scale}[self._mosaic_axis()]
        try:
            return int(scale.cget("to")) + 1
        except Exception:
            return 1

    def _on_mosaic_change(self) -> None:
        self._refresh_mosaic()

    def _refresh_mosaic(self) -> None:
        """Ask the controller for the tile planes and draw them (mosaic layout only)."""
        if self._layout.layout != "mosaic":
            return
        controls = self._mosaic_controls
        controls.set_extent(self._mosaic_extent())
        start, step, columns = controls.settings()
        handler = getattr(self._callbacks, "viewer_mosaic_tiles", None)
        if not callable(handler):
            return
        indices = tile_indices(controls.n, start, step)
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
        )

    def _on_mosaic_click(self, plane: str, slice_index: int, row: int, col: int) -> None:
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

        ``rois`` is a list of ``(id, shape, geometry, axis, colour, visible)``; an outline is drawn on
        the plane of its axis only while ``visible`` (the ROI's slice is the shown one).
        """
        from brkraw_viewer.core.roi import roi_extent

        for plane, vp in self._views.items():
            outlines = []
            for roi_id, shape, geometry, axis, colour, visible in rois or ():
                if visible and plane_axis(plane) == axis:
                    r0, r1, c0, c1 = roi_extent(plane, shape, geometry)
                    outlines.append((shape, r0, r1, c0, c1, colour, roi_id))
            vp.set_roi_outlines(outlines)

    def _on_view_click(self, plane: str, row: int, col: int) -> None:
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
        cur = int(var.get())
        step = 1 if int(direction) > 0 else -1
        nxt = max(0, min(max_val, cur + step))
        if nxt == cur:
            return
        var.set(nxt)
        handler = getattr(self._callbacks, "on_viewer_axis_change", None)
        if callable(handler):
            handler(axis, int(nxt))

    def _on_view_zoom(self, plane: str, delta: float, rc: Optional[tuple[int, int]]) -> None:
        self._last_zoom_source = str(plane)
        handler = getattr(self._callbacks, "on_viewer_zoom_step", None)
        if callable(handler):
            handler(float(delta), str(plane), rc)

    def set_3d(self, provider, key=None) -> None:
        """The scene of the layers drawn in 3D (see ``View3DPane.set_scene_provider``)."""
        self.pane3d.set_scene_provider(provider, key)

    def set_ranges(self, *, x: int, y: int, z: int, frames: int, slicepacks: int) -> None:
        self._x_scale.configure(to=max(x - 1, 0))
        self._y_scale.configure(to=max(y - 1, 0))
        self._z_scale.configure(to=max(z - 1, 0))
        self._frame_scale.configure(to=max(frames - 1, 0))
        self._slicepack_scale.configure(to=max(slicepacks - 1, 0))
        self._frames_count = max(int(frames), 1)
        self._slicepacks_count = max(int(slicepacks), 1)
        if self._frames_count <= 1:
            self._frame_box.grid_remove()
        else:
            self._frame_box.grid()
        if self._slicepacks_count <= 1:
            self._slicepack_box.grid_remove()
        else:
            self._slicepack_box.grid()
        self._update_bottom_visibility()

    def set_extra_dims(self, sizes: list[int], indices: list[int]) -> None:
        if not sizes:
            for widget in self._extra_frame.winfo_children():
                widget.destroy()
            self._extra_dim_vars = []
            self._extra_dim_scales = []
            self._extra_frame.grid_remove()
            self._update_bottom_visibility()
            return
        if len(self._extra_dim_scales) != len(sizes):
            for widget in self._extra_frame.winfo_children():
                widget.destroy()
            self._extra_dim_vars = []
            self._extra_dim_scales = []
            for idx, size in enumerate(sizes):
                var = tk.IntVar(master=self, value=0)
                row, scale = self._create_slider_row(
                    self._extra_frame, f"Dim {idx + 5}", var,
                    lambda v, i=idx: self._on_extra_dim(i, v), length=160
                )
                row.grid(row=0, column=idx, sticky="w", padx=(0, 10))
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
        self._update_bottom_visibility()

    def _update_bottom_visibility(self) -> None:
        has_extra = bool(self._extra_dim_scales)
        if self._frames_count <= 1 and self._slicepacks_count <= 1 and not has_extra:
            self._bottom_bar.grid_remove()
        else:
            self._bottom_bar.grid()

    def set_indices(self, *, x: int, y: int, z: int, frame: int, slicepack: int) -> None:
        self._suspend_callbacks = True
        try:
            self._x_var.set(int(x))
            self._y_var.set(int(y))
            self._z_var.set(int(z))
            self._frame_var.set(int(frame))
            self._slicepack_var.set(int(slicepack))
        finally:
            self._suspend_callbacks = False

    def set_crosshair_style(self, style: Optional[dict]) -> None:
        for vp in (self._xz, self._xy, self._zy):
            vp.set_crosshair_style(style)
        self._mosaic.set_crosshair_style(style)

    def set_smooth(self, smooth: bool) -> None:
        for vp in (self._xz, self._xy, self._zy):
            vp.set_smooth(smooth)
        self._mosaic.set_smooth(smooth)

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
        if "xz" in views:
            self._xz.set_view(
                base=views["xz"],
                title=f"X-Z (y={indices[1] if indices else 0})",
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
            )
        if "xy" in views:
            self._xy.set_view(
                base=views["xy"],
                title=f"X-Y (z={indices[2] if indices else 0})",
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
            )
        if "zy" in views:
            self._zy.set_view(
                base=views["zy"],
                title=f"Z-Y (x={indices[0] if indices else 0})",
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
            )
        self._last_zoom_source = None
        self._refresh_mosaic()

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
        for plane, viewport in (("xz", self._xz), ("xy", self._xy), ("zy", self._zy)):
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

    def _on_resize(self, *_: object) -> None:
        handler = getattr(self._callbacks, "on_viewer_resize", None)
        if not callable(handler):
            return
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.after(50, handler)
