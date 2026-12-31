"""Controller side of the registration mode: a layer is fitted to the scan by hand (``core.registration``).

The mode acts on one image or label layer. While it is on, the layer's transform is changed live (so every
drawing shows it); Apply keeps it, Cancel puts back the one from before. The layer's array and affine are
never changed. No Tk here: the window is told through ``set_viewer_registration``.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import numpy as np

from brkraw_viewer.core import registration as reg
from brkraw_viewer.core.labelio import save_label_nifti
from brkraw_viewer.core.resample import Grid, grid_matrix

from .underlay import UNDERLAY_ROW_ID

logger = logging.getLogger("brkraw.viewer")

#: (row axis, column axis, fixed axis) of the display grid for every slice view.
_PLANE_AXES = {"xy": (1, 0, 2), "xz": (2, 0, 1), "zy": (1, 2, 0)}
#: While a handle is dragged the moved layer is sampled with at most this many pixels per axis.
DRAFT_SIZE = 256


class RegistrationMixin:
    _reg: Optional[dict] = None

    # ----- questions -----

    def registration_refusal(self, layer_id: Optional[str]) -> Optional[str]:
        """Why this layer cannot be registered; None when it can."""
        base = self._layers.base
        if layer_id in ("underlay", UNDERLAY_ROW_ID):  # the second: the row of the Layers list
            return "the underlay stays where it is"
        if layer_id is None or layer_id not in self._layers.ids():
            return "not a layer"
        if base is not None and layer_id == base.id:
            return "the scan stays where it is"
        if self._layers.get(layer_id).kind not in ("image", "label"):
            return "only image and label layers move"
        if self._layer_data.get(layer_id) is None:
            return "the layer has no data"
        return None

    def registration_layer(self) -> Optional[str]:
        """The layer in registration mode, or None."""
        return None if self._reg is None else self._reg["layer"]

    def _transform_layer(self, layer_id: str) -> Any:
        reason = self.registration_refusal(layer_id)
        if reason is not None:
            raise ValueError(f"layer_id: got {layer_id!r}, expected an image or label overlay: {reason}")
        return self._layers.get(layer_id)

    def layer_transform(self, layer_id: str) -> Optional[np.ndarray]:
        """A copy of the layer's transform (world of the layer to world of the scan), or None."""
        layer = self._transform_layer(layer_id)
        return None if layer.transform is None else layer.transform.copy()

    def registration_box(self) -> reg.Box:
        layer = self._layers.get(self._reg["layer"])
        return reg.world_box(layer.shape[:3], layer.affine)

    def registration_matrix(self) -> np.ndarray:
        layer = self._layers.get(self._reg["layer"])
        return np.eye(4) if layer.transform is None else layer.transform.copy()

    def registration_plane_geometry(self, plane: str) -> Optional[tuple]:
        """``(world of pixel (0, 0), world step per row, per column)`` of the shown slice of a view."""
        grid = self._ul_grid if self._ul_active() else self._display_grid()
        if grid is None:
            return None
        st = self.state.viewer
        cursor = self._ul_cursor if self._ul_active() else (st.x_index, st.y_index, st.z_index)
        row, col, fixed = _PLANE_AXES[plane]
        index = min(max(int(cursor[fixed]), 0), grid.shape[fixed] - 1)
        a = grid.affine
        return a[:3, 3] + index * a[:3, fixed], a[:3, row].copy(), a[:3, col].copy()

    def registration_state(self) -> Optional[dict]:
        """What the bar and the panel show; None outside the mode."""
        if self._reg is None:
            return None
        layer = self._layers.get(self._reg["layer"])
        matrix = self.registration_matrix()
        history = self._reg["history"]
        targets = [(lay.id, lay.name) for lay in list(self._layers)[1:]
                   if lay.kind == "label" and lay.id != layer.id]
        return {
            "layer_id": layer.id,
            "layer_name": layer.name,
            "scan_name": self._reg["scan_name"],
            "numbers": reg.numbers(matrix, self.registration_box()[0]),
            "can_undo": history.can_undo,
            "can_redo": history.can_redo,
            "changed": not np.allclose(matrix, self._reg["before"], rtol=0.0, atol=1e-9),
            "fit_targets": [("", "the scan")] + targets,
            "steps": [(token, label) for token, (label, _cb) in self.__dict__.get("_reg_steps", {}).items()],
        }

    def _registration_push(self) -> None:
        hook = getattr(self._view, "set_viewer_registration", None)
        if callable(hook):
            hook(self.registration_state())

    # ----- enter and leave -----

    def _registration_ident(self) -> tuple:
        grid = self._display_grid()
        ds = self.state.dataset
        return (ds.selected_scan_id, ds.selected_reco_id, self._derived_name, self._external_name,
                None if grid is None else (grid.shape, grid.affine.tobytes(), grid.space))

    def _registration_scan_name(self) -> str:
        if self._derived_name or self._external_name:
            return str(self._derived_name or self._external_name)
        ds = self.state.dataset
        if ds.selected_scan_id is None:
            return "the scan"
        reco = ds.selected_reco_id
        return f"scan {ds.selected_scan_id}" + (f" reco {reco}" if reco not in (None, 1) else "")

    def enter_registration(self, layer_id: str) -> None:
        """Start the registration mode for one layer (ValueError when it cannot start)."""
        if self._reg is not None:
            raise ValueError(f"registration: got {layer_id!r} while {self._reg['layer']!r} is being registered, "
                             "expected Apply or Cancel first")
        grid = self._display_grid()
        if grid is None:
            raise ValueError("image: got no loaded scan, expected a loaded scan (open a dataset and select a scan first)")
        self._sync_base_layer(grid)
        self._transform_layer(layer_id)
        if self._paint_stroke is not None:
            self.on_viewer_paint_release()
        layer = self._layers.get(layer_id)
        st = self.state.viewer
        before = np.eye(4) if layer.transform is None else layer.transform.copy()
        self._reg = {
            "layer": layer_id,
            "before": before,
            "history": reg.History(before),
            "ident": self._registration_ident(),
            "scan_name": self._registration_scan_name(),
            "crosshair": (st.x_index, st.y_index, st.z_index, self._ul_cursor, self._ul_cursor_key),
            "zoom": float(st.zoom),
            "frame": None,
            "cache": None,
        }
        panel = self._right_panel()
        if panel is not None:
            panel.viewport_layout().hold("2x2")
        self._registration_push()
        self._render_viewer_views()

    def apply_registration(self) -> None:
        """Keep the transform with the layer and leave the mode."""
        self._registration_leave(applied=True)

    def cancel_registration(self) -> None:
        """Put back the transform from before and leave the mode."""
        self._registration_leave(applied=False)

    def _registration_leave(self, *, applied: bool, crosshair: bool = True, render: bool = True) -> None:
        state, self._reg = self._reg, None
        if state is None:
            raise ValueError("registration: got no registration mode, expected one (enter it first)")
        self._keep_mark()  # applied or put back
        layer_id = state["layer"]
        transform = None
        if layer_id in self._layers.ids():
            if not applied:
                self._layers.set_transform(layer_id, _or_none(state["before"]))
            transform = self._layers.get(layer_id).transform
        panel = self._right_panel()
        if panel is not None:
            panel.viewport_layout().release()
        st = self.state.viewer
        if crosshair:
            st.x_index, st.y_index, st.z_index, self._ul_cursor, self._ul_cursor_key = state["crosshair"]
        zoom_changed = float(st.zoom) != state["zoom"]
        self._registration_push()
        if zoom_changed:
            st.zoom = state["zoom"]
            hook = getattr(self._view, "set_viewer_zoom_value", None)
            if callable(hook):
                hook(st.zoom)
        if render:
            self._render_viewer_views()
        self._emit_viewer_event("registration_finished", layer_id=layer_id, applied=applied,
                                transform=None if transform is None else transform.copy())

    def _registration_check(self) -> None:
        """Another scan, grid or a layer that is gone ends the mode as Cancel does."""
        if self._reg is None:
            return
        if self._reg["layer"] not in self._layers.ids() or self._reg["ident"] != self._registration_ident():
            self._registration_leave(applied=False, crosshair=False, render=False)

    # ----- actions -----

    def _registration_act(self, matrix: np.ndarray, *, render: bool = True) -> None:
        """One finished action: kept in the history, drawn and told to the listeners."""
        layer_id = self._reg["layer"]
        matrix = reg.check_matrix(matrix)
        self._layers.set_transform(layer_id, _or_none(matrix))
        changed = self._reg["history"].push(matrix)
        self._registration_push()
        if render:
            self._render_viewer_views()
        if changed:
            self._emit_viewer_event("registration_action", layer_id=layer_id, transform=matrix.copy())

    def set_layer_transform(self, layer_id: str, matrix: Any) -> None:
        """Set (None: clear) a layer's transform; for the layer in the mode this is one action."""
        self._transform_layer(layer_id)
        value = np.eye(4) if matrix is None else reg.check_matrix(matrix)
        if self._reg is not None and self._reg["layer"] == layer_id:
            self._registration_act(value)
            return
        self._layers.set_transform(layer_id, _or_none(value))
        self._registration_push()
        self._render_viewer_views()

    def on_viewer_registration_numbers(self, kind: str, values: Sequence[float]) -> None:
        """A field of the panel: ``kind`` is "move" (mm), "turn" (degrees) or "size" (percent)."""
        if self._reg is None:
            return
        if kind not in ("move", "turn", "size"):
            raise ValueError(f"kind: got {kind!r}, expected 'move', 'turn' or 'size'")
        values = [float(v) for v in values]
        if len(values) != 3 or not np.all(np.isfinite(values)):
            raise ValueError(f"{kind}: got {values!r}, expected three numbers")
        self._registration_act(reg.with_numbers(self.registration_matrix(), self.registration_box()[0],
                                                **{kind: values}))

    def registration_undo(self) -> bool:
        return self._registration_step_history("undo")

    def registration_redo(self) -> bool:
        return self._registration_step_history("redo")

    def _registration_step_history(self, name: str) -> bool:
        if self._reg is None:
            return False
        matrix = getattr(self._reg["history"], name)()
        if matrix is None:
            return False
        layer_id = self._reg["layer"]
        self._layers.set_transform(layer_id, _or_none(matrix))
        self._registration_push()
        self._render_viewer_views()
        self._emit_viewer_event("registration_action", layer_id=layer_id, transform=matrix)
        return True

    def registration_reset(self) -> None:
        """No transform, as one action."""
        if self._reg is not None:
            self._registration_act(np.eye(4))

    def registration_fit(self, target: Optional[str] = None) -> None:
        """Centers and box sizes on the shown scan (``target`` None) or on a mask (label) layer.

        On a mask the labeled voxels of both count: of the mask, and of the moved layer when it is a label."""
        if self._reg is None:
            return
        layer = self._layers.get(self._reg["layer"])
        source = self.registration_box()
        center = source[0]
        if not target:
            grid = self._display_grid()
            goal = reg.world_box(grid.shape, grid.affine)
        else:
            if target == layer.id or target not in self._layers.ids() or self._layers.get(target).kind != "label":
                raise ValueError(f"target: got {target!r}, expected a label layer other than the moved one")
            mask = self._layers.get(target)
            goal = reg.content_box(self._layer_data[mask.id], mask.placed_affine)
            if goal is None:
                raise ValueError(f"target: got {mask.name!r} without labeled voxels, expected a drawn mask")
            if layer.kind == "label":
                source = reg.content_box(self._layer_data[layer.id], layer.affine) or source
        self._registration_act(reg.fit(source, goal, center))

    # ----- automatic steps of extensions -----

    def add_registration_step(self, label: str, callback: Callable[[str, np.ndarray], Any]) -> int:
        """A button of the mode: ``callback(layer_id, transform)`` returns the new 4x4 transform, or None."""
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"label: got {label!r}, expected a button text")
        if not callable(callback):
            raise ValueError(f"callback: got {callback!r}, expected a callable")
        steps = self.__dict__.setdefault("_reg_steps", {})
        token = self.__dict__.get("_reg_token", 0) + 1
        self.__dict__["_reg_token"] = token
        steps[token] = (label.strip(), callback)
        self._registration_push()
        return token

    def remove_registration_step(self, token: int) -> None:
        if self.__dict__.get("_reg_steps", {}).pop(token, None) is None:
            raise ValueError(f"token: got {token!r}, expected a token returned by add_step and not yet removed")
        self._registration_push()

    def run_registration_step(self, token: int) -> None:
        """Run one automatic step; what it returns is one action, to correct by hand or to undo."""
        step = self.__dict__.get("_reg_steps", {}).get(token)
        if self._reg is None or step is None:
            return
        label, callback = step
        state = self._reg
        try:
            result = callback(state["layer"], self.registration_matrix())
            if result is None or self._reg is not state:
                return
            self._registration_act(result)
        except Exception as exc:
            logger.warning("Registration step %r failed: %s", label, exc, exc_info=True)
            if self._view is not None:
                self._view.set_status(f"{label} failed: {exc}")

    # ----- dragging a handle -----

    def registration_drag_begin(self) -> None:
        """A handle is taken: sample once what does not move."""
        frame = None if self._reg is None else self._reg["frame"]
        if frame is None:
            return
        grid, indices, base_frame, nearest = frame["planes"]
        self._reg["cache"] = {
            lay.id: self._layer_planes(grid, indices, base_frame, force_nearest=nearest, only=lay.id)
            for lay in list(self._layers)[1:] if lay.id != self._reg["layer"]
        }

    def registration_drag(self, matrix: np.ndarray) -> None:
        """While a handle is dragged: draw the three slices only, the moved layer as a draft."""
        if self._reg is None:
            return
        layer_id = self._reg["layer"]
        self._layers.set_transform(layer_id, _or_none(reg.check_matrix(matrix)))
        frame, cache = self._reg["frame"], self._reg["cache"]
        if frame is None or cache is None:
            self._render_viewer_views()
            return
        grid, indices, base_frame, _nearest = frame["planes"]
        panel = self._right_panel()
        if panel is None:  # no real window: the whole drawing
            self._render_viewer_views()
            return
        step = max(1, -(-max(grid.shape) // DRAFT_SIZE))
        moved = self._layer_planes(grid, indices, base_frame, force_nearest=True, only=layer_id, step=step)
        under: dict = {p: list(frame["below"].get(p, [])) for p in ("xy", "xz", "zy")}
        over: dict = {p: [] for p in under}
        side = under
        for lay in list(self._layers)[1:]:
            if lay.id == layer_id:
                side = over
                continue
            planes = cache.get(lay.id) or {}
            if lay.threshold_layer == layer_id:  # cut by the moved layer: it changes with the drag
                planes = self._layer_planes(grid, indices, base_frame, force_nearest=_nearest, only=lay.id)
            for name in side:
                side[name] += planes.get(name, [])
        for name in over:
            over[name] += frame["above"].get(name, [])
        panel.draw_draft({p: (under[p], moved[p][0] if moved[p] else None, over[p]) for p in under}, step)
        self._registration_push()

    def registration_drag_end(self, matrix: np.ndarray) -> None:
        """The button is released: one action, drawn in full."""
        if self._reg is None:
            return
        self._reg["cache"] = None
        self._registration_act(matrix)

    # ----- what uses the transform besides drawing -----

    def _labels_on_scan(self, layer: Any, data: np.ndarray) -> np.ndarray:
        """A moved label layer resampled (nearest) onto the scan's grid, for its statistics."""
        grid = self._display_grid()
        key = (layer.id, id(data), self.__dict__.get("_layer_voxels", {}).get(layer.id, 0),
               layer.placed_affine.tobytes(), grid.shape, grid.affine.tobytes())
        cached = self.__dict__.get("_reg_labels")
        if cached is None or cached[0] != key:
            matrix = grid_matrix(grid, Grid(tuple(data.shape[:3]), layer.placed_affine, layer.space))
            cached = self.__dict__["_reg_labels"] = (
                key, reg.resample_to_grid(data, matrix, grid.shape, "nearest"))
        return cached[1]

    def _paint_refusal(self, layer: Any) -> Optional[str]:
        """Why this layer cannot be painted now; None when it can."""
        if self._reg is not None:
            return "Painting is off in registration mode."
        if layer.id in self._layer_held:
            return f"Painting is off: '{layer.name}' is kept hidden from another space."
        if layer.transform is not None:
            return (f"Painting is off: '{layer.name}' has a transform. Save the layer on the scan's grid, "
                    "or clear the transform.")
        return None

    # ----- files -----

    def save_layer_transform(self, layer_id: str, path: Any) -> Path:
        layer = self._transform_layer(layer_id)
        matrix = np.eye(4) if layer.transform is None else layer.transform
        return reg.save_transform(path, matrix, layer=layer.name)

    def load_layer_transform(self, layer_id: str, path: Any) -> None:
        self._transform_layer(layer_id)
        self.set_layer_transform(layer_id, reg.load_transform(path))

    def save_layer_on_scan_grid(self, layer_id: str, path: Any, *, interpolation: Optional[str] = None) -> Path:
        """Write the layer resampled once from its original onto the shown scan's grid (.nii.gz).

        Labels are sampled nearest; an image linear or nearest (default: the layer's own setting).
        Voxels outside the layer are 0."""
        layer = self._transform_layer(layer_id)
        self._refuse_external("save")
        out = Path(path)
        if not out.name.endswith(".nii.gz"):
            raise ValueError(f"path: got {out.name!r}, expected a name ending in .nii.gz")
        how = "nearest" if layer.kind == "label" else (interpolation or layer.interpolation)
        if how not in ("linear", "nearest") or (layer.kind == "label" and interpolation not in (None, "nearest")):
            raise ValueError(f"interpolation: got {interpolation!r}, expected 'nearest' for labels, "
                             "'linear' or 'nearest' for images")
        grid = self._display_grid()
        data = self._layer_data[layer_id]
        matrix = grid_matrix(grid, Grid(tuple(data.shape[:3]), layer.placed_affine, layer.space))
        values = reg.resample_to_grid(data, matrix, grid.shape, how)
        if layer.kind == "label":
            saved = save_label_nifti(values, grid.affine, out)
            self._write_label_sidecar(layer_id, saved)
            return saved
        import nibabel as nib

        if values.dtype == bool:
            values = values.astype(np.uint8)
        image = nib.Nifti1Image(values, np.array(grid.affine))
        image.set_data_dtype(values.dtype)
        image.to_filename(str(out))
        return out


def _or_none(matrix: np.ndarray) -> Optional[np.ndarray]:
    return None if reg.is_identity(matrix) else matrix
