"""Fit the active label to its drawing image. Only the array calculation leaves the main thread."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Optional

import numpy as np

from brkraw_viewer.core import fit
from brkraw_viewer.core.layers import Layer
from brkraw_viewer.core.painter import LabelEditor

from ..services.viewer_config import load_viewer_config, save_viewer_config

logger = logging.getLogger("brkraw.viewer")

DEFAULTS = {"distance": 0.5, "direction": "both", "smoothness": 3.0, "three_d": True}
DIRECTIONS = {"both": "Grow and shrink", "grow": "Only grow", "shrink": "Only shrink"}
RANGES = {"distance": ("Distance", 0.01, 10), "smoothness": ("Smoothness", 0.1, 10)}
_CHANGED = "Fit to image: the label or the image changed meanwhile; nothing was changed."


def fit_options(values: dict, *, saved: bool = False) -> dict:
    """Validate the controls. A bad saved field falls back to its own default."""
    options = DEFAULTS.copy()
    for name, default in DEFAULTS.items():
        value = values.get(name, default)
        if name in RANGES:
            title, low, high = RANGES[name]
            if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high:
                options[name] = float(value)
            elif not saved:
                raise ValueError(f"{title} must be between {low} and {high}.")
        elif name == "direction":
            if isinstance(value, str) and value in DIRECTIONS:
                options[name] = value
            elif not saved:
                raise ValueError("Choose a direction.")
        elif isinstance(value, bool):
            options[name] = value
        elif not saved:
            raise ValueError("Choose whether to fit in 3D.")
    return options


@dataclass(frozen=True)
class _Target:
    layer: Layer
    editor: LabelEditor  # holds the exact data array
    index: int
    source: str
    stamp: tuple


def _calculate(mask, image, spacing, blocked, options):
    """The slice fitter works along the last axis. Prefer the last largest spacing."""
    axis = 2 if options["three_d"] else 2 - int(np.argmax(spacing[::-1]))
    if axis != 2:
        mask, image, blocked = (np.moveaxis(a, axis, 2) for a in (mask, image, blocked))
        spacing = spacing[[i for i in range(3) if i != axis] + [axis]]
    result = fit.fit_mask(mask, image, spacing, blocked=blocked, **options)
    if result.shape != mask.shape or result.dtype != bool:
        raise ValueError("Expected a boolean fitted mask on the label grid.")
    return np.moveaxis(result, 2, axis)


class FitLabelMixin:
    """A debounced preview and a press share the same worker and validity check."""

    _fit_busy = False
    _fit_controls = None
    _fit_options = None
    _fit_preview = None
    _fit_target = None
    _fit_timer = None
    _fit_pending = False

    def fit_prefs(self) -> dict:
        try:
            prefs = load_viewer_config().get("ui", {}).get("fit", {})
        except Exception:
            prefs = {}
        return fit_options(prefs if isinstance(prefs, dict) else {}, saved=True)

    def on_fit_prefs_change(self, prefs: dict) -> None:
        try:
            options = fit_options(prefs)
        except ValueError:
            self._fit_controls = None
            return
        self._fit_controls = options
        try:
            config = load_viewer_config()
            if not isinstance(config.get("ui"), dict):
                config["ui"] = {}
            config["ui"]["fit"] = options
            save_viewer_config(config)
        except Exception:
            logger.warning("Could not save the fit settings", exc_info=True)

    def _fit_current(self) -> Optional[_Target]:
        target = self._segment_layer()
        if target is None or self._paint_stroke is not None:
            return None
        layer, data = target
        if self._paint_refusal(layer) or self._missing_paint_grid(layer):
            return None
        editor = self._paint_editor(layer.id, data)
        if editor._active is not None:
            return None
        choice, _ = self._draw_choices()
        source = choice or "base"
        volume = self._source_volume(source)
        if volume is None:
            return None
        # A frame can be a new numpy view on every call. Identify its backing
        # image, offset and grid without copying or sampling it during a redraw.
        image, grid = volume
        viewer = self.state.viewer
        stamp = (self._paint_scan_key(), id(data), editor.last_step(), layer.placed_affine.tobytes(),
                 choice, id(self._viewer_volume if source == "base" else self._underlay["data"]),
                 viewer.frame_index, tuple(viewer.extra_indices or ()), image.ctypes.data,
                 image.shape, image.strides, grid.affine.tobytes())
        return _Target(layer, editor, self.active_label_index(layer.id), source, stamp)

    def _fit_watch(self) -> None:
        """Observe paint and frame changes both on panel refresh and before drawing a slice."""
        if not self._fit_options:
            return
        target = self._fit_current()
        if target != self._fit_target:
            self._fit_queue(target)

    def _fit_queue(self, target) -> None:
        self._fit_pending = False
        if self._fit_timer is not None:
            self._view.after_cancel(self._fit_timer)
            self._fit_timer = None
        self._fit_target = target
        self._fit_preview = None
        if target is not None and self._fit_options:
            self._fit_timer = self._view.after(300, self._fit_due)

    def _fit_due(self) -> None:
        self._fit_timer = None
        self._fit_watch()
        if self._fit_timer is not None or self._fit_target is None:
            return
        if self._fit_busy:
            # The debounce elapsed while the previous calculation was finishing.
            self._fit_pending = True
        else:
            self._fit_pending = False
            self._fit_start(self._fit_target, self._fit_options, preview=True)

    def _fit_outline(self):
        self._fit_watch()
        if self._fit_preview is not None:
            return self._fit_target.layer, self._fit_preview
        return None

    def viewer_fit_state(self) -> dict:
        had_line = self._fit_preview is not None
        self._fit_watch()
        if had_line and self._fit_preview is None:
            # The active index can change without an image redraw.
            self._view.after(0, self._render_viewer_views)
        return {"enabled": self._segment_layer() is not None, "busy": self._fit_busy,
                "preview": self._fit_options is not None, "ready": self._fit_preview is not None}

    def on_viewer_fit_preview(self, options: Optional[dict]) -> None:
        try:
            self._fit_options = None if options is None else fit_options(options)
        except ValueError:
            self._fit_options = {}  # keep the switch on while a number is incomplete
        if options is not None:
            self._fit_controls = self._fit_options
        redraw = self._fit_preview is not None
        self._fit_queue(self._fit_current() if self._fit_options else None)
        if redraw:
            self._render_viewer_views()

    def on_viewer_fit(self, options: dict) -> None:
        if self._fit_busy:
            return
        try:
            options = fit_options(options)
        except ValueError as exc:
            self.on_viewer_paint_message(f"Fit to image: {exc}")
            return
        self._fit_controls = options
        target = self._segment_layer()
        if target is None:
            self.on_viewer_paint_message("Fit to image: draw the label first.")
            return
        refusal = self._paint_refusal(target[0]) or self._missing_paint_grid(target[0])
        if refusal:
            self.on_viewer_paint_message(refusal)
            return
        current = self._fit_current()
        if current is None:
            self.on_viewer_paint_message(_CHANGED)
            return
        if self._fit_options is not None and self._fit_options != options:
            self.on_viewer_fit_preview(options)
        if self._fit_preview is not None and current == self._fit_target:
            self._fit_apply(current, self._fit_preview)
        else:
            self._fit_start(current, options, preview=False)

    def _fit_start(self, target, options, *, preview: bool) -> None:
        data = target.editor.data.copy()
        mask = data == target.index
        if not mask.any():
            if not preview:
                self.on_viewer_paint_message("Fit to image: draw the label first.")
            return
        try:
            image = self._threshold_array(target.layer, data, target.source).copy()
            spacing = np.linalg.norm(target.layer.placed_affine[:3, :3], axis=0)
            blocked = (data != 0) & ~mask
        except Exception as exc:
            self._fit_failed(exc)
            return

        self._fit_busy = True
        if self._fit_timer is not None:
            # A press during the debounce interval takes the place of the preview.
            self._view.after_cancel(self._fit_timer)
            self._fit_timer = None
        self._render_viewer_views()
        self.on_viewer_paint_message("Fit to image: working...")

        def work():
            error = result = None
            try:
                result = _calculate(mask, image, spacing, blocked, options)
            except Exception as exc:
                error = exc
            while threading.main_thread().is_alive():
                try:
                    self.call_on_main(lambda: self._fit_finish(target, data, options, preview, result, error))
                    return
                except TimeoutError:
                    # The main thread canceled the queued call before it started.
                    continue
                except RuntimeError:
                    # Closing the viewer releases queued main-thread calls.
                    break
            self._fit_busy = False

        try:
            # Let Rust finish before interpreter shutdown to avoid a native abort.
            threading.Thread(target=work, daemon=False).start()
        except RuntimeError as exc:
            self._fit_busy = False
            self._fit_failed(exc)
            self._render_viewer_views()

    def _fit_failed(self, error: Exception) -> None:
        logger.error("Fit to image failed", exc_info=error)
        self.on_viewer_paint_message(f"Fit to image: failed: {error}")

    def _fit_finish(self, target, data, options, preview, result, error) -> None:
        self._fit_busy = False
        current = self._fit_current()
        if error is not None:
            self._fit_failed(error)
        elif (target != current or not np.array_equal(data, target.editor.data)
              or self._fit_controls != options or (preview and self._fit_options != options)):
            self.on_viewer_paint_message("Fit to image: preview canceled." if preview else _CHANGED)
        elif preview:
            self._fit_target = target
            self._fit_preview = result
            self.on_viewer_paint_message("Fit to image: preview.")
        else:
            self._fit_apply(target, result)
            return
        self._fit_watch()
        if self._fit_pending:
            self._fit_due()
        self._render_viewer_views()

    def _fit_apply(self, target, result) -> None:
        editor, index = target.editor, target.index
        added = np.count_nonzero(result & (editor.data == 0))
        changed = editor.replace_index(index, result)
        if not changed:
            self._render_viewer_views()
            self.on_viewer_paint_message("Fit to image: nothing to change.")
            return
        lid = target.layer.id
        self._paint_last = lid
        self._mark_layer_dirty(lid)
        self._paint_refresh(lid)
        self._schedule_label_plot()
        self.on_viewer_paint_message(f"Fit to image: {added} voxels added, {changed - added} removed.")
