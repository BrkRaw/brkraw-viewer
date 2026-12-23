from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .top_panel import ViewerTopPanel
from .left_panel import ViewerLeftPanel
from .right_panel import ViewerRightPanel


class ViewerTab:
    TITLE = "Viewer"

    def __init__(self, parent: tk.Misc, callbacks) -> None:
        self._cb = callbacks
        self.frame = ttk.Frame(parent)
        self.frame.columnconfigure(0, weight=1)
        self.frame.columnconfigure(1, weight=0)
        self.frame.rowconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=0)
        try:
            self.frame.grid_anchor("n")
        except Exception:
            pass

        setattr(self.frame, "_tab_instance", self)

        # The control boxes live in a foldable side panel on the right; the viewports take the rest.
        self.top = ViewerTopPanel(self.frame, callbacks=self._cb, on_fold=lambda: self.right._on_resize())
        self.top.grid(row=0, column=1, sticky="ns", padx=(0, 8), pady=(8, 0))

        self.right = ViewerRightPanel(self.frame, callbacks=self._cb, tool_box=self.top.tool_box)
        self.right.grid(row=0, column=0, sticky="nsew", padx=(8, 4), pady=(8, 0))
        self.top.layers_box.colorbar_sink = self.right.set_colorbar

        self.last_status = ""  # the status line moved to the Status panel under the scan tree

    def set_background(self, name: str) -> None:
        self.top.set_background(name)
        self.right.set_background(name)

    def set_crosshair_style(self, style: dict | None) -> None:
        self.right.set_crosshair_style(style)

    def set_smooth(self, smooth: bool) -> None:
        self.right.set_smooth(smooth)

    def set_views(
        self,
        views: dict,
        *,
        indices: tuple[int, int, int] | None = None,
        res: dict[str, tuple[float, float]] | None = None,
        crosshair: dict | None = None,
        show_crosshair: bool = False,
        lock_scale: bool = True,
        allow_overflow: bool = False,
        overflow_blend: float | None = None,
        zoom_scale: float | None = None,
        window: tuple[float, float] | None = None,
        layers: dict | None = None,
        direction_labels: dict | None = None,
    ) -> None:
        self.right.set_views(
            views,
            indices=indices,
            res=res,
            crosshair=crosshair,
            show_crosshair=show_crosshair,
            lock_scale=lock_scale,
            allow_overflow=allow_overflow,
            overflow_blend=overflow_blend,
            zoom_scale=zoom_scale,
            window=window,
            layers=layers,
            direction_labels=direction_labels,
        )
        self.top.layers_box.refresh()  # layers may have been added, removed, reordered or restyled

    def stop_playback(self) -> None:
        self.right.stop_playback()

    def set_3d(self, provider, key=None) -> None:
        self.right.set_3d(provider, key)

    def set_subject_enabled(self, enabled: bool) -> None:
        self.top.set_subject_enabled(enabled)

    def set_space(self, space: str) -> None:
        self.top.set_space(space)

    def set_space_locked(self, locked: bool, tooltip: str = "") -> None:
        self.top.set_space_locked(locked, tooltip)

    def set_status(self, text: str) -> None:
        self.last_status = str(text)

    def set_subject_values(self, subject_type: str, pose_primary: str, pose_secondary: str) -> None:
        self.top.set_subject_values(subject_type, pose_primary, pose_secondary)

    def set_rgb_state(self, *, enabled: bool, active: bool) -> None:
        self.top.set_rgb_state(enabled=enabled, active=active)

    def set_zoom_value(self, value: float) -> None:
        self.top.set_zoom_value(value)

    def set_load_state(self, state: dict) -> None:
        self.right.set_load_state(state)

    def set_frame_groups(self, state: dict) -> None:
        self.right.set_frame_groups(state)

    def set_controls_enabled(self, enabled: bool) -> None:
        self.top.set_controls_enabled(enabled)

    def set_value_display(self, value_text: str, *, plot_enabled: bool) -> None:
        self.top.set_value_display(value_text, plot_enabled=plot_enabled)
