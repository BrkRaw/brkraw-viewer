from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from brkraw_viewer.core.layers import DisplayStyle


__all__ = [
    "DatasetState",
    "ViewerState",
    "SettingsState",
    "AppState"
]

@dataclass
class DatasetState:
    path: Optional[Path] = None
    is_open: bool = False

    selected_scan_id: Optional[int] = None
    selected_reco_id: Optional[int] = None


@dataclass
class ViewerState:
    view: str = "axial"  # "axial" | "coronal" | "sagittal"
    slice_index: int = 0
    frame_index: int = 0
    x_index: int = 0
    y_index: int = 0
    z_index: int = 0
    show_crosshair: bool = True
    rgb_mode: bool = False
    zoom: float = 1.0
    flip_x: bool = False
    flip_y: bool = False
    flip_z: bool = False
    slicepack_index: int = 0
    space: str = "scanner"
    subject_type: Optional[str] = None
    subject_pose: Optional[str] = None
    extra_indices: list[int] = field(default_factory=list)
    # scans with several frame groups: one frame axis over all frames (``viewer.view.flatten_frame_groups``)
    flatten_frame_groups: bool = False
    hook_locked: bool = False
    # the base scan's style (cmap/window/alpha/interpolation), the same model as the underlay and the layers;
    # style.window is the user (vmin, vmax) of the base image, None = Auto
    style: DisplayStyle = field(default_factory=lambda: DisplayStyle(cmap="gray", alpha=1.0, interpolation="nearest"))

    @property
    def window(self) -> Optional[tuple[float, float]]:
        """Read-through alias of ``style.window`` (kept for existing callers)."""
        return self.style.window

    @window.setter
    def window(self, value: Optional[tuple[float, float]]) -> None:
        self.style.update(window=value)


@dataclass
class SettingsState:
    worker_popup: bool = True


@dataclass
class AppState:
    dataset: DatasetState = field(default_factory=DatasetState)
    viewer: ViewerState = field(default_factory=ViewerState)
    settings: SettingsState = field(default_factory=SettingsState)
