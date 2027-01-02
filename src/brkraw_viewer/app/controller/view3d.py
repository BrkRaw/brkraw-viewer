"""Controller side of the 3D view (G-0010 C3): per-layer 3D options and the scene the 3D pane renders.

``View3DMixin`` keeps one option set per layer (``mode``, ``labels``, ``tf``, ``glass``), resamples the
volumes of the layers drawn in 3D into the display grid, and hands the pane a ``core.render3d.Scene``.
The pane asks for the scene lazily (only while it is visible); ``viewer_3d_key`` is the cheap signature
that tells it when a new scene is needed.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Optional

import numpy as np

from brkraw_viewer.core import brainmask as _brainmask
from brkraw_viewer.core import colormaps as _colormaps
from brkraw_viewer.core.composite import effective_ranges
from brkraw_viewer.core.direction_labels import axis_direction_labels
from brkraw_viewer.core import render3d as r3d
from brkraw_viewer.core.resample import Grid, SpaceMismatchError, grid_matrix, sample_slice
from brkraw_viewer.core.window import default_window

logger = logging.getLogger("brkraw.viewer")

_FIELDS = ("mode", "labels", "tf", "glass")
_SURFACE_TWIN = {"Surface": "Surfaces", "Surfaces": "Surface"}  # the same view of a mask and of an atlas


class View3DMixin:
    _3D_CACHE_MAX = 6

    # ----- changes in place -----

    def _3d_count(self, layer_id: str) -> int:
        """How often the voxels of a layer were announced as changed (``_keep_voxels_changed``). While a stroke
        is open on the layer this is the count from before it, so the 3D view waits for the end of the stroke."""
        count = self.__dict__.get("_layer_voxels", {}).get(layer_id, 0)
        stroke = self.__dict__.get("_paint_stroke")
        if stroke is not None and stroke["layer"] == layer_id:
            return stroke.get("count", count)
        return count

    def _3d_forget(self, layer_id: str) -> None:
        """Drop what is cached for a removed layer: a later layer may reuse the id, and its count starts anew."""
        if layer_id == "base":
            self.__dict__.pop("_3d_brain_cache", None)
        for name in ("_3d_cache", "_3d_mask_cache"):
            cache = self.__dict__.get(name, {})
            for key in [k for k in cache if k[0] == layer_id]:
                del cache[key]

    @staticmethod
    def _3d_mode(mode: str, choices: tuple) -> str:
        """The chosen mode; "Surface" and "Surfaces" stand for each other when a mask became an atlas or back."""
        if mode not in choices and _SURFACE_TWIN.get(mode) in choices:
            return _SURFACE_TWIN[mode]
        return mode

    # ----- options -----

    def _opts3d(self) -> dict:
        return self.__dict__.setdefault("_layer_3d", {})

    def viewer_layer_3d(self, layer_id: str) -> dict:
        """The 3D options of a layer: ``mode`` (a choice of ``viewer_3d_choices`` or "Off"), ``labels`` (None = all),
        ``tf`` (opacity curve of Composite) and ``glass``."""
        cur = dict(self._opts3d().get(layer_id, {}))
        return {"mode": cur.get("mode", r3d.OFF), "labels": cur.get("labels"),
                "tf": tuple(cur["tf"]) if cur.get("tf") else r3d.TF_PRESETS["Linear"],
                "glass": bool(cur.get("glass", False))}

    def viewer_3d_choices(self, layer_id: str) -> tuple:
        """Choices of the "3D" row of a layer; empty when the layer cannot be drawn in 3D."""
        lays = self._layers
        if layer_id not in lays.ids():
            return ()
        layer = lays.get(layer_id)
        if layer.kind == "rgb":
            return ()
        # A label subset needs the atlas renderer and its popup even on a binary frame.
        selected = self._opts3d().get(layer_id, {}).get("labels") is not None
        labels_map = self._3d_labels_map(layer)
        if labels_map is not None:  # drawn as a label layer: no mode with other colors
            present = labels_map[1]
            mask = not present.size or int(present[-1]) <= 1
            return r3d.layer_3d_choices("label", None, mask and not selected)
        mask = None
        if layer.kind == "label":
            data = self._layer_data.get(layer_id)
            if data is not None:
                cache = self.__dict__.setdefault("_3d_mask_cache", {})
                frame = self._layers.frame_for(layer_id, int(self.state.viewer.frame_index))
                key = (layer_id, id(data), self._3d_count(layer_id), frame)
                if key not in cache:
                    if len(cache) > 32:
                        cache.clear()
                    cache[key] = r3d.is_mask_volume(self._first3d(data, frame))
                mask = cache[key] and not selected
        return r3d.layer_3d_choices(layer.kind, None, mask)

    def _3d_labels_map(self, layer: Any) -> Optional[tuple]:
        """``(map name, labels present)`` of an image layer (the shown scan too) colored with a saved map
        of N colors, else None."""
        if layer.kind != "image":
            return None
        base = self._layers.base
        if base is not None and layer.id == base.id:
            cmap = self.state.viewer.style.cmap
            data = self._viewer_volume
        else:
            cmap, data = layer.cmap, self._layer_data.get(layer.id)
        if data is None or not _colormaps.is_labels(cmap):
            return None
        return cmap, self._labels_present(layer.id, data)

    def _row_3d(self, layer_id: str) -> dict:
        """Fields of a Layers-box row for the 3D row: ``choices3d``, ``mode3d``, ``in3d``, ``labels3d``, ``tf3d``, ``glass3d``."""
        owner = self._layer_generations.get(layer_id, 0)
        try:
            choices = self.viewer_3d_choices(layer_id)
            o = self.viewer_layer_3d(layer_id)
        except Exception:
            return {"choices3d": (), "mode3d": r3d.OFF, "in3d": False, "labels3d": None,
                    "_owner3d": owner, "tf3d": None, "glass3d": False}
        mode = self._3d_mode(o["mode"], choices)
        mode = mode if mode in choices else r3d.OFF
        return {"choices3d": choices, "mode3d": mode, "in3d": mode != r3d.OFF, "labels3d": o["labels"],
                "_owner3d": owner,
                "tf3d": o["tf"], "glass3d": o["glass"]}

    def _push_3d(self) -> None:
        """Tell the 3D pane what to draw (a lazy scene provider plus the key that says when it changed)."""
        view = getattr(self, "_view", None)
        push = getattr(view, "set_viewer_3d", None)
        if not callable(push):
            return
        try:
            push(self.viewer_3d_scene, self.viewer_3d_key())
        except Exception:
            logger.debug("3D push failed", exc_info=True)

    def _reveal_3d(self) -> None:
        """Turning the 3D view on must show it: the 1x3 layout has no 3D cell, so switch to 2x2."""
        try:
            if self.viewport_layout_state()["layout"] == "1x3":  # type: ignore[attr-defined]
                self.set_viewport_layout(layout="2x2")  # type: ignore[attr-defined]
        except Exception:
            logger.debug("could not reveal the 3D view", exc_info=True)

    def on_viewer_layer_3d(self, layer_id: str, **fields: Any) -> None:
        """Set 3D options of a layer (``mode``, ``labels``, ``tf``, ``glass``); every field is checked first."""
        if layer_id not in self._layers.ids():
            raise ValueError(f"layer_id: got {layer_id!r}, expected one of {self._layers.ids()}")
        bad = sorted(set(fields) - set(_FIELDS))
        if bad:
            raise ValueError(f"fields: got {bad}, expected some of {list(_FIELDS)}")
        new = dict(self._opts3d().get(layer_id, {}))
        if "mode" in fields:
            mode = fields["mode"]
            choices = self.viewer_3d_choices(layer_id)
            if "Surface" in choices and fields.get("labels") is not None:
                choices = (*choices, "Surfaces")
            elif "Surfaces" in choices and new.get("labels") is not None:
                choices = (*choices, "Surface")
            if mode != r3d.OFF and mode not in choices:
                raise ValueError(f"mode: got {mode!r}, expected one of {list(choices)}")
            new["mode"] = mode
        if "labels" in fields:
            labels = fields["labels"]
            new["labels"] = None if labels is None else sorted({int(v) for v in labels})
        if "tf" in fields:
            pts = [(float(x), float(a)) for x, a in fields["tf"]]
            if len(pts) < 2 or any(not (0.0 <= x <= 1.0 and 0.0 <= a <= 1.0) for x, a in pts):
                raise ValueError(f"tf: got {fields['tf']!r}, expected at least 2 points (x, opacity) inside 0..1")
            new["tf"] = tuple(sorted(pts))
        if "glass" in fields:
            new["glass"] = bool(fields["glass"])
        self._opts3d()[layer_id] = new
        if new.get("mode", r3d.OFF) != r3d.OFF:
            self._reveal_3d()
        self._render_viewer_views()

    def on_viewer_3d_preset(self, name: str) -> None:
        """A 3D corner-menu preset. "Glass brain": every mask and atlas layer as translucent glass surfaces."""
        if name != r3d.GLASS_BRAIN:
            raise ValueError(f"preset: got {name!r}, expected one of {list(r3d.VIEW_PRESETS)}")
        for lay in list(self._layers):
            if lay.kind != "label":
                continue
            choices = self.viewer_3d_choices(lay.id)
            on = [c for c in choices if c != r3d.OFF]
            if on:
                cur = dict(self._opts3d().get(lay.id, {}))
                cur["mode"] = on[0]
                cur["glass"] = True
                self._opts3d()[lay.id] = cur
                self._reveal_3d()
        self._render_viewer_views()

    # ----- one click on, cut-away -----

    def on_viewer_3d_turn_on(self) -> bool:
        """The "Turn on 3D" button: the first layer (bottom first, visible ones first) that can be drawn in 3D
        gets its 3D mode, as with the "3D" row of the Layers box. False when no layer can."""
        layers = list(self._layers)
        for lay in [x for x in layers if x.visible] + [x for x in layers if not x.visible]:
            on = [c for c in self.viewer_3d_choices(lay.id) if c != r3d.OFF]
            if not on:
                continue
            if not lay.visible:
                self._layers.update(lay.id, visible=True)
            current = self.viewer_layer_3d(lay.id)["mode"]
            self.on_viewer_layer_3d(lay.id, mode=current if current in on else on[0])
            return True
        return False

    def viewer_3d_cut(self) -> dict:
        """The cut-away: ``clip`` ((lo, hi) fractions of X, Y, Z) and ``mask`` (rough brain mask on)."""
        return {"clip": self.__dict__.get("_3d_clip", r3d.FULL_CLIP), "mask": bool(self.__dict__.get("_3d_mask_on"))}

    def on_viewer_3d_clip(self, axis: str, lo: float, hi: float) -> None:
        """Keep only ``lo``..``hi`` (fractions) of the axis ``"x"``, ``"y"`` or ``"z"`` in the 3D view."""
        if axis not in ("x", "y", "z"):
            raise ValueError(f"axis: got {axis!r}, expected 'x', 'y' or 'z'")
        lo, hi = float(lo), float(hi)
        if not 0.0 <= lo <= hi <= 1.0:
            raise ValueError(f"clip: got {(lo, hi)}, expected 0 <= lo <= hi <= 1")
        clip = list(self.viewer_3d_cut()["clip"])
        clip["xyz".index(axis)] = (lo, hi)
        self.__dict__["_3d_clip"] = tuple(clip)
        self._push_3d()

    def on_viewer_3d_mask(self, on: bool) -> None:
        """Hide the voxels outside a rough brain mask of the base layer in the 3D view."""
        self.__dict__["_3d_mask_on"] = bool(on)
        self._push_3d()

    def on_viewer_3d_cut_reset(self) -> None:
        self.__dict__["_3d_clip"] = r3d.FULL_CLIP
        self.__dict__["_3d_mask_on"] = False
        self._push_3d()

    def _3d_base_index(self) -> tuple:
        """The scan frame and sampling used by the 3D volume and mask."""
        st = self.state.viewer
        extra = self._fg_tuple() if self._fg is not None else tuple(st.extra_indices or ())
        return (int(st.frame_index), str(extra), st.style.interpolation)

    def _3d_brain_mask(self, grid: Grid) -> Optional[np.ndarray]:
        layers = list(self._layers)
        if not layers or layers[0].kind == "rgb":
            return None
        key = (id(self._viewer_volume), self._3d_count("base"), self._3d_base_index(), grid.shape,
               grid.affine.tobytes(), grid.space, layers[0].placed_affine.tobytes(), layers[0].space)
        cached = self.__dict__.get("_3d_brain_cache")
        if cached is not None and cached[0] == key:
            return cached[1]
        vol = self._3d_volume(layers[0], 0, grid, nearest=False)
        mask = None
        if vol is not None and tuple(vol.shape) == tuple(grid.shape):
            mask = _brainmask.brain_mask(vol)
        self.__dict__["_3d_brain_cache"] = (key, mask)
        return mask

    def viewer_3d_label_choices(self, layer_id: str) -> list:
        """``[(value, name)]`` of the labels of an atlas layer, for the Labels popup."""
        labels_map = self._3d_labels_map(self._layers.get(layer_id)) if layer_id in self._layers.ids() else None
        if labels_map is not None:
            vals = labels_map[1]
        else:
            data = self._layer_data.get(layer_id)
            if data is None:
                return []
            vals = self._labels_present(layer_id, data)
        names = self._layer_label_names.get(layer_id, {})
        return [(int(v), str(names.get(int(v), ""))) for v in vals if int(v) > 0]

    def viewer_3d_settings(self) -> r3d.Settings3D:
        """Global 3D settings from the viewer config (Config tab, "Viewer > 3D view")."""
        import time

        cached = self.__dict__.get("_3d_settings_cache")
        now = time.monotonic()
        if cached is not None and now - cached[0] < 2.0:
            return self._on_background_3d(cached[1])
        try:
            from ..services.viewer_config import load_viewer_config

            cfg = load_viewer_config()
        except Exception:
            cfg = {}
        sub = cfg.get("view3d") if isinstance(cfg, dict) else None
        out = r3d.settings_from_config(sub)
        self.__dict__["_3d_settings_cache"] = (now, out)
        return self._on_background_3d(out)

    def _on_background_3d(self, settings: r3d.Settings3D) -> r3d.Settings3D:
        """The Control box's White background wins over ``view3d.background``; on Black the config applies."""
        if self.viewer_background() == "white":
            return replace(settings, background=r3d.BACKGROUNDS["white"])
        return settings

    # ----- the scene -----

    @staticmethod
    def _first3d(arr: Any, frame: int) -> np.ndarray:
        arr = np.asarray(arr)
        if arr.ndim >= 4:
            arr = arr[:, :, :, min(max(int(frame), 0), arr.shape[3] - 1)]
        while arr.ndim > 3:
            arr = arr[..., 0]
        return arr

    def _3d_layers(self) -> list:
        """``[(layer, position, options)]`` of the visible layers with a 3D mode, bottom first."""
        out = []
        opts = self._opts3d()
        for pos, lay in enumerate(self._layers):
            o = opts.get(lay.id)
            if not o or o.get("mode", r3d.OFF) == r3d.OFF or not lay.visible or lay.kind == "rgb":
                continue
            choices = self.viewer_3d_choices(lay.id)
            mode = self._3d_mode(o["mode"], choices)
            if mode not in choices:
                continue
            out.append((lay, pos, {**o, "mode": mode}))
        return out

    def viewer_3d_active(self) -> bool:
        try:
            return bool(self._3d_layers())
        except Exception:
            return False

    def viewer_3d_key(self) -> tuple:
        """Cheap signature of everything the 3D scene depends on (not the crosshair)."""
        try:
            st = self.state.viewer
            parts = []
            for lay, pos, o in self._3d_layers():
                src = self._viewer_volume if pos == 0 else self._layer_data.get(lay.id)
                style = st.style if pos == 0 else lay
                frame = self._3d_base_index() if pos == 0 else self._layers.frame_for(lay.id, int(st.frame_index))
                parts.append((lay.id, id(src), self._3d_count(lay.id), o["mode"], tuple(o.get("labels") or ()) if o.get("labels") is not None else None,
                              tuple(o.get("tf") or ()), bool(o.get("glass")), float(style.alpha), style.cmap, style.window,
                              lay.placed_affine.tobytes(), style.negative, style.neg_cmap, style.neg_window,
                              style.interpolation, frame, str(st.space), lay.space,
                              _colormaps.revision(), (self._3d_labels_map(lay) or (None,))[0],
                              tuple(sorted(self._layer_custom_colors.get(lay.id, {}).items()))
                              if lay.kind == "label" else ()))
            g = self._3d_grid()
            gkey = (g.shape, g.affine.tobytes(), g.space) if g is not None else None
            cut = self.viewer_3d_cut()
            base = self._layers.base
            mask_source = None
            if cut["mask"] and base is not None:
                mask_source = (self._3d_base_index(), base.placed_affine.tobytes(), base.space)
            ckey = (cut["clip"], cut["mask"], mask_source)
            return (tuple(parts), id(self._viewer_volume), self._3d_count("base"), gkey,
                    tuple(sorted(self.viewer_3d_settings().__dict__.items(), key=str)), ckey)
        except Exception:
            logger.debug("3D key failed", exc_info=True)
            return ()

    @staticmethod
    def _3d_tf(cmap: str, tf: Any) -> Any:
        """The opacity curve times the alpha of a saved map with transparent parts; else ``tf`` as given."""
        alpha = _colormaps.alpha(cmap)
        if alpha is None:
            return tf
        pts = sorted((float(x), float(a)) for x, a in (tf or ((0.0, 0.0), (1.0, 1.0))))
        x = np.linspace(0.0, 1.0, 256)
        y = np.interp(x, [p for p, _ in pts], [a for _, a in pts]) * alpha
        return tuple(zip(x.tolist(), y.tolist()))

    @staticmethod
    def _3d_signed_layers(vol: np.ndarray, mode: str, window: tuple, signed: dict, *, cmap: str,
                          opacity: float, tf: Any, name: str, glass: bool = False) -> list:
        """One ``Layer3D`` per side of a signed map: the negative side renders ``-vol`` over its magnitudes.

        MIP and Composite: the opacity curve is pinned to 0 at Low, so the band between the two sides stays
        transparent. Surface and atlas: the surface of the voxels at or beyond Low, in the color of the map's
        High end.
        """
        pts = sorted((float(x), float(a)) for x, a in (tf or ((0.0, 0.0), (1.0, 1.0))))
        first = float(np.interp(0.0, [x for x, _ in pts], [a for _, a in pts]))
        pts = [(0.0, 0.0), (1e-6, first)] + [p for p in pts if p[0] > 1e-6]
        pos, neg = effective_ranges(window, True, signed["neg_window"])
        out = []
        for data, rng, table in ((vol, pos, cmap), (-vol, neg, signed["neg_cmap"])):
            if rng is None:
                continue
            lut = _colormaps.lut(table)
            if mode in ("mip", "composite"):
                out.append(r3d.Layer3D(data, mode=mode, lut=lut, vmin=rng[0], vmax=rng[1],
                                       opacity=opacity, tf=View3DMixin._3d_tf(table, tuple(pts)), name=name))
                continue
            top = tuple(int(c) for c in lut[255])
            mask = ((data >= rng[0]) & (data > 0)).astype(np.uint8)
            out.append(r3d.Layer3D(mask, mode=mode, lut=lut, opacity=opacity, glass=glass, color=top,
                                   label_colors=np.asarray([(0, 0, 0), top], dtype=np.uint8), name=name))
        return out

    def _3d_grid(self) -> Optional[Grid]:
        """The common grid: the underlay's render grid when one is drawn, else the shown scan's grid."""
        try:
            if self._ul_active():
                return self._ul_grid
        except Exception:
            pass
        return self._display_grid()

    def viewer_3d_axis_labels(self) -> Optional[list]:
        """``direction_labels.axis_direction_labels`` of the grid drawn in 3D; None without a usable affine."""
        try:
            grid = self._3d_grid()
            if grid is None or (self._viewer_raw_affine is None and not self._ul_active()):
                return None
            return axis_direction_labels(grid.affine, grid.space)
        except Exception:
            return None

    def _3d_volume(self, lay: Any, pos: int, grid: Grid, nearest: bool) -> Optional[np.ndarray]:
        """The layer's 3D frame in the common grid (float32; NaN outside the layer), cached."""
        base_frame = int(self.state.viewer.frame_index)
        shown = self._display_grid()
        if pos == 0:
            vol = self._base_frame_view(self._viewer_volume)
            # saved label values are rounded in the precision of the source, before float32
            vol = _colormaps._rounded_labels(vol) if nearest else np.asarray(vol, dtype=np.float32)
            if shown is None or (shown.shape == grid.shape and shown.space == grid.space
                                 and np.allclose(shown.affine, grid.affine, rtol=0.0, atol=1e-6)):
                return np.asarray(vol, dtype=np.float32)
            src_grid = shown
            interp = "nearest" if nearest else self.state.viewer.style.interpolation
            key = ("base", id(self._viewer_volume), self._3d_count("base"), self._3d_base_index(), grid.shape,
                   grid.affine.tobytes(), nearest, shown.affine.tobytes(), shown.space, grid.space)
            fill = 0 if nearest else np.nan
        else:
            data = self._layer_data.get(lay.id)
            if data is None:
                return None
            frame = self._layers.frame_for(lay.id, base_frame)
            interp = "nearest" if nearest else lay.interpolation
            key = (lay.id, id(data), self._3d_count(lay.id), frame, grid.shape, grid.affine.tobytes(), str(grid.space),
                   nearest, interp, lay.placed_affine.tobytes(), lay.space)
            vol = self._first3d(data, frame)
            src_grid = Grid(tuple(vol.shape[:3]), lay.placed_affine, lay.space)
            fill = 0 if nearest else np.nan
        cache = self.__dict__.setdefault("_3d_cache", {})
        if key in cache:
            return cache[key]
        try:
            matrix = grid_matrix(grid, src_grid)
        except SpaceMismatchError:
            return None
        out = np.empty(grid.shape, dtype=np.float32)
        # A saved label map uses the same indices in Surface and Surfaces modes. The base is rounded above.
        round_plane = nearest and pos != 0 and lay.kind == "image"
        for k in range(grid.shape[2]):
            plane = sample_slice(vol, matrix, grid.shape, 2, k, interpolation=interp, fill=fill)
            out[:, :, k] = _colormaps._rounded_labels(plane) if round_plane else plane
        # k[1:3] is (id of the array, count): volumes of the layer made from another array or before a change leave
        for old in [k for k in cache if k[0] == key[0] and k[1:3] != key[1:3]]:
            del cache[old]
        if len(cache) >= self._3D_CACHE_MAX:
            cache.pop(next(iter(cache)))
        cache[key] = out
        return out

    def viewer_3d_scene(self) -> Optional[r3d.Scene]:
        """The scene of the layers drawn in 3D, in the display grid; None when none is drawn."""
        grid = self._3d_grid()
        if grid is None or self._viewer_volume is None:
            return None
        layers3d = []
        for lay, pos, o in self._3d_layers():
            mode = r3d.CHOICE_MODES.get(o["mode"])
            if mode is None:
                continue
            try:
                labels_map = self._3d_labels_map(lay)
                vol = self._3d_volume(lay, pos, grid, nearest=lay.kind == "label" or labels_map is not None)
                if vol is None or tuple(vol.shape) != tuple(grid.shape):
                    continue
                if pos == 0:
                    style = self._style_state(lay.id)
                    cmap, alpha = style["cmap"], float(style["alpha"])
                    window = style.get("used") or style.get("window")
                    signed = style
                else:
                    cmap, alpha = lay.cmap, float(lay.alpha)
                    window = None if labels_map is not None else self._layer_window(
                        lay, self._layers.frame_for(lay.id, int(self.state.viewer.frame_index)), vol)
                    signed = {"negative": lay.negative, "neg_cmap": lay.neg_cmap, "neg_window": lay.neg_window}
                alpha = min(max(alpha, 0.0), 1.0)
                if lay.kind == "label":
                    layers3d.append(r3d.Layer3D(
                        vol, mode=mode, opacity=alpha, glass=bool(o.get("glass")),
                        labels=o.get("labels"), label_colors=self._3d_label_table(lay, vol), name=lay.name,
                        color=self._3d_mask_color(lay),
                    ))
                elif labels_map is not None:
                    table = _colormaps.saved_labels_table(*labels_map)
                    layers3d.append(r3d.Layer3D(
                        vol, mode=mode, opacity=alpha, glass=bool(o.get("glass")), labels=o.get("labels"),
                        label_colors=table, name=lay.name,
                        color=tuple(int(c) for c in table[1]) if len(table) > 1 else None,
                    ))
                else:
                    if window is None:
                        window = default_window(vol)
                    if signed["negative"]:
                        layers3d.extend(self._3d_signed_layers(
                            vol, mode, window, signed, cmap=cmap, opacity=alpha, tf=o.get("tf"), name=lay.name,
                            glass=bool(o.get("glass"))))
                        continue
                    layers3d.append(r3d.Layer3D(
                        vol, mode=mode, lut=_colormaps.lut(cmap), vmin=float(window[0]), vmax=float(window[1]),
                        opacity=alpha, tf=self._3d_tf(cmap, o.get("tf") or None), name=lay.name,
                    ))
            except Exception as exc:
                logger.warning("3D layer %s skipped: %s", getattr(lay, "id", "?"), exc, exc_info=True)
        if not layers3d:
            return None
        if self._ul_active():
            res = tuple(float(np.linalg.norm(grid.affine[:3, k])) for k in range(3))
        else:
            res = tuple(float(v) for v in (getattr(self, "_viewer_res", None) or (1.0, 1.0, 1.0)))
        cut = self.viewer_3d_cut()
        mask = None
        if cut["mask"]:
            try:
                mask = self._3d_brain_mask(grid)
            except Exception as exc:
                logger.warning("3D brain mask skipped: %s", exc, exc_info=True)
        clip = None if cut["clip"] == r3d.FULL_CLIP else cut["clip"]
        return r3d.Scene(layers3d, spacing=res, settings=self.viewer_3d_settings(), clip=clip, mask=mask)

    def _3d_label_table(self, lay: Any, vol: np.ndarray) -> Optional[np.ndarray]:
        try:
            colors = self._label_colors(lay, self._layer_data.get(lay.id, vol))
            top = int(max(colors)) if colors else 0
            table = _colormaps.label_color_table(top + 1).copy()
            for k, rgb in colors.items():
                if 0 <= int(k) <= top:
                    table[int(k)] = rgb
            return table
        except Exception:
            return None

    def _3d_mask_color(self, lay: Any) -> Optional[tuple]:
        try:
            colors = self._layer_custom_colors.get(lay.id, {})
            if 1 in colors:
                return tuple(int(c) for c in colors[1])
            from brkraw_viewer.core import labeltable

            return tuple(int(c) for c in labeltable.palette_color(1))
        except Exception:
            return None
