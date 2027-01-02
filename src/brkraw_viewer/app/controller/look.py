"""Controller side of the saved look: the last session and the named presets.

``LookMixin`` gathers what the controller knows about the look (colormaps, windows, 3D, orientation,
crosshair) and asks the window for the rest (window size, panels, layout, speed), applies a look again,
and writes it through ``services.look_store``. Data is never part of a look.
"""

from __future__ import annotations

import logging
from typing import Any

from brkraw_viewer.core import background as bg
from brkraw_viewer.core.layers import DEFAULT_NEG_CMAP, DisplayStyle
from brkraw_viewer.core.window import data_range

from ..services import look_store
from .underlay import DEFAULT_SCAN_ALPHA_OVER_UNDERLAY

logger = logging.getLogger("brkraw.viewer")


def window_fits(window: Any, data: Any) -> bool:
    """A remembered (vmin, vmax) is used only where it overlaps the data, so no image turns blank."""
    try:
        lo, hi = data_range(data)
        return float(window[0]) < hi and float(window[1]) > lo
    except Exception:
        return False


class LookMixin:
    # instance dicts made on first use (instances may be built without __init__):
    # ``_kind_look`` = remembered style of new image and label layers, ``_pending_base_window`` and
    # ``_pending_underlay_window`` = restored windows that wait for their image, ``_session_enabled`` = the
    # running program keeps sessions

    # ----- capture -----

    def capture_look(self) -> dict:
        """The current look (see ``look_store.default_look`` for the fields)."""
        st = self.state.viewer
        base = st.style
        alone, over = self._scan_alphas()
        window = base.window
        if getattr(self, "_window_frame", None) is None:
            window = self.__dict__.get("_pending_base_window") or window
        underlay = self._ul_style
        underlay_window = underlay.window
        if getattr(self, "_underlay", None) is None:
            underlay_window = self.__dict__.get("_pending_underlay_window") or underlay_window
        def signed(style: Any) -> dict:
            return {"negative": style.negative, "neg_cmap": style.neg_cmap,
                    "neg_window": None if style.neg_window is None else list(style.neg_window)}

        kinds = dict(self.__dict__.get("_kind_look", {}))
        for lay in list(self._layers)[1:]:  # the topmost layer of a kind wins
            if lay.kind == "image":
                kinds["image"] = {"cmap": lay.cmap, "window": None if lay.window is None else list(lay.window),
                                  "alpha": float(lay.alpha), "interpolation": lay.interpolation, **signed(lay),
                                  "below": lay.below, "outline": lay.outline, "border_color": lay.border_color}
                if lay.threshold_layer is None:  # else the number refers to another layer's values
                    kinds["image"]["threshold"] = lay.threshold
            elif lay.kind == "label":
                kinds["label"] = {"alpha": float(lay.alpha), "fill": lay.fill,
                                  "borders": lay.borders, "border_color": lay.border_color}
        chosen = self.__dict__.get("_cmap_chosen", ())

        def saved_cmap(key: str, cmap: str) -> str:
            # a map the user did not choose follows the background: keep its black-background default
            return cmap if key in chosen else bg.default_cmap(cmap, bg.BLACK)

        opt = self.viewer_layer_3d("base")
        cross = dict(self.viewer_crosshair_style())
        cross["color"] = list(cross["color"])
        view = self.viewport_layout_state()
        look: dict = {
            "crosshair": {"show": bool(st.show_crosshair), "style": cross},
            "position": self.position_mode(),
            "layout": {"layout": view["layout"], "single": view["single_view"],
                       "labels": self.direction_labels_enabled()},
            "display": {
                "base": {"cmap": saved_cmap("base", base.cmap), "chosen": "base" in chosen,
                         "window": None if window is None else [float(v) for v in window],
                         "alpha": alone, "interpolation": base.interpolation, **signed(base)},
                "alpha_over_underlay": over,
                "underlay": {"cmap": saved_cmap("underlay", underlay.cmap), "chosen": "underlay" in chosen,
                             "alpha": float(underlay.alpha),
                             "window": None if underlay_window is None else [float(v) for v in underlay_window],
                             "interpolation": underlay.interpolation, **signed(underlay)},
                "image": kinds.get("image"),
                "label": kinds.get("label"),
            },
            "view3d": {"mode": opt["mode"], "tf": [list(p) for p in opt["tf"]], "glass": opt["glass"]},
            "fps": self.viewer_playback_fps(),
            "background": self.viewer_background(),
            "colorbar": self.viewer_colorbar_enabled(),
        }
        # a NIfTI file fixes the space: that is not the user's choice (on_save_session keeps the earlier one)
        if not self.space_locked():
            look["orientation"] = {"space": st.space, "flip": [bool(st.flip_x), bool(st.flip_y), bool(st.flip_z)]}
        getter = getattr(self._view, "capture_window_look", None)
        if callable(getter):
            for key, value in getter().items():
                if isinstance(value, dict) and isinstance(look.get(key), dict):
                    look[key].update(value)
                else:
                    look[key] = value
        return look

    # ----- apply -----

    def apply_look(self, look: dict) -> None:
        """Show ``look``; a setting that is absent stays as it is."""
        look = look_store.sanitize(look)
        for part in (self._apply_look_display, self._apply_look_3d, self._apply_look_orientation,
                     self._apply_look_controls, self._apply_look_background):
            try:
                part(look)
            except Exception:
                logger.warning("Could not apply part of the saved viewer look", exc_info=True)
        apply_window = getattr(self._view, "apply_window_look", None)
        if callable(apply_window):
            apply_window(look)
        self._render_viewer_views()

    def _apply_look_display(self, look: dict) -> None:
        display = look.get("display", {})
        base = dict(display.get("base") or {})
        under = dict(display.get("underlay") or {})
        over = display.get("alpha_over_underlay")
        if over is None and "alpha" in base and "alpha" in under:
            # Through 0.6 the underlay controls described the scan over it, except for the window.
            under = dict(vars(DisplayStyle(interpolation="nearest", window=under.get("window"))), chosen=False)
            over = DEFAULT_SCAN_ALPHA_OVER_UNDERLAY
        if over is not None or "alpha" in base:
            alone, current_over = self._scan_alphas()
            self._restore_scan_alphas(base.pop("alpha", alone), current_over if over is None else over)
        if "window" in base:
            window = base.pop("window")
            window = None if window is None else tuple(window)
            shown = getattr(self, "_window_frame", None)
            self.__dict__["_pending_base_window"] = window if shown is None else None
            if shown is None:
                self.state.viewer.style.update(window=None)
            elif window is None or window_fits(window, shown):
                self.set_viewer_window(window)
        self._apply_look_chosen("base", base.pop("chosen", None))
        if base:
            self.state.viewer.style.update(**base)
        self._apply_look_chosen("underlay", under.pop("chosen", None))
        if "window" in under:
            window = under.pop("window")
            window = None if window is None else tuple(window)
            shown = getattr(self, "_underlay", None)
            self.__dict__["_pending_underlay_window"] = window if shown is None else None
            if shown is None or window is None:
                self._ul_style.update(window=None)
            elif window_fits(window, shown["data"]):
                self._ul_style.update(window=window)
        if under:
            self._ul_style.update(**under)
        kinds = self.__dict__.setdefault("_kind_look", {})
        for kind in ("image", "label"):
            if kind not in display:
                continue
            fields = dict(display[kind] or {})
            if fields.get("window") is not None:
                fields["window"] = tuple(fields["window"])
            kinds[kind] = fields
            for lay in list(self._layers)[1:]:
                if lay.kind != kind:
                    continue
                use = dict(fields)
                data = self._layer_data.get(lay.id)
                if use.get("window") is not None and (data is None or not window_fits(use["window"], data)):
                    use.pop("window")
                if lay.threshold_layer is not None:
                    use.pop("threshold", None)
                if use:
                    self._layers.update(lay.id, **use)

    def _apply_look_chosen(self, key: str, chosen: Any) -> None:
        """Whether the user chose the colormap of the ``key`` style; None leaves it as it is."""
        if chosen is None:
            return
        keys = self.__dict__.setdefault("_cmap_chosen", set())
        (keys.add if chosen else keys.discard)(key)

    def _look_layer_fields(self, kind: str, data: Any, fields: dict) -> dict:
        """``fields`` of a new layer, completed with the remembered style of its kind."""
        out = dict(fields)
        for key, value in self.__dict__.get("_kind_look", {}).get(kind, {}).items():
            if key in out or value is None:
                continue
            if key == "window" and not window_fits(value, data):
                continue
            if key == "threshold" and out.get("threshold_layer") is not None:
                continue
            out[key] = value
        return out

    def _apply_look_3d(self, look: dict) -> None:
        view3d = look.get("view3d", {})
        opts = dict(self._opts3d().get("base", {}))
        if "mode" in view3d:
            opts["mode"] = view3d["mode"]
        if "tf" in view3d:
            opts["tf"] = tuple(tuple(p) for p in view3d["tf"]) if view3d["tf"] else None
        if "glass" in view3d:
            opts["glass"] = view3d["glass"]
        self._opts3d()["base"] = opts

    def _apply_look_orientation(self, look: dict) -> None:
        # A NIfTI file fixes the space: the saved orientation is not forced on it.
        if self.space_locked():
            return
        orient = look.get("orientation", {})
        st = self.state.viewer
        if "space" in orient and orient["space"] != st.space:
            self.on_viewer_space_change(orient["space"])
        for axis, enabled in zip("xyz", orient.get("flip", [])):
            if bool(getattr(st, f"flip_{axis}")) != enabled:
                self.on_viewer_flip_change(axis, enabled)

    def _apply_look_controls(self, look: dict) -> None:
        cross = look.get("crosshair", {})
        if "show" in cross:
            self.state.viewer.show_crosshair = cross["show"]
        if "style" in cross:
            self.on_viewer_crosshair_style_change(cross["style"])
        if "position" in look:  # the next draw sets a zero point that "zero" lacks
            self.__dict__["_position_mode"] = look["position"]
        layout = look.get("layout", {})
        if "labels" in layout:
            self.on_viewer_direction_labels_change(layout["labels"])
        if "layout" in layout or "single" in layout:
            self.set_viewport_layout(layout.get("layout"), layout.get("single"))
        if "colorbar" in look:
            self.__dict__["_colorbar_on"] = look["colorbar"]
        if "fps" in look:
            self.on_viewer_playback_fps_change(look["fps"])

    def _apply_look_background(self, look: dict) -> None:
        # after the styles: unchosen colormaps turn into the default of the background, the views follow
        if "background" in look:
            self.__dict__["_background"] = look["background"]
        self._push_background()

    def _take_pending_base_window(self, data: Any) -> None:
        """At the first image after a restore: the remembered base window, if it fits the data."""
        window = self.__dict__.get("_pending_base_window")
        if window is None:
            return
        self.__dict__["_pending_base_window"] = None
        if window_fits(window, data):
            self.state.viewer.window = window

    def _take_pending_underlay_window(self, data: Any) -> None:
        """At the first underlay after a restore: the remembered window, if it fits the data."""
        window = self.__dict__.get("_pending_underlay_window")
        if window is None:
            return
        self.__dict__["_pending_underlay_window"] = None
        if window_fits(window, data):
            self._ul_style.update(window=window)

    # ----- last session -----

    def restore_session(self) -> bool:
        """At program start: keep sessions from now on and show the saved one. False when there is none."""
        self.__dict__["_session_enabled"] = True
        look = look_store.read_look(look_store.session_path())
        if look is None:
            return False
        self.apply_look(look)
        return True

    def on_save_session(self) -> None:
        """At exit: write the look; never stops the program from closing."""
        if not self.__dict__.get("_session_enabled"):
            return
        try:
            path = look_store.session_path()
            look = self.capture_look()
            if self.space_locked():  # the orientation of the earlier session file is carried over unchanged
                earlier = look_store.read_look(path) or {}
                if "orientation" in earlier:
                    look["orientation"] = earlier["orientation"]
            look_store.write_look(path, look)
        except Exception as exc:
            logger.warning("Could not save the session: %s", exc)

    # ----- presets -----

    def viewer_preset_names(self) -> list:
        return look_store.preset_names()

    def save_viewer_preset(self, name: str) -> None:
        path = look_store.preset_path(name)
        look_store.write_look(path, self.capture_look())
        self._look_status(f"Preset saved: {path.stem}")

    def apply_viewer_preset(self, name: str) -> bool:
        look = look_store.read_look(look_store.preset_path(name))
        if look is None:
            self._look_status(f"Preset could not be read: {name}")
            return False
        self.apply_look(look)
        self._look_status(f"Preset applied: {name}")
        return True

    def delete_viewer_preset(self, name: str) -> None:
        look_store.preset_path(name).unlink(missing_ok=True)
        self._look_status(f"Preset deleted: {name}")

    def reset_viewer_look(self) -> None:
        for lay in list(self._layers)[1:]:  # the default look names no layer: switch their negative rows off here
            if lay.kind == "image" and lay.negative:
                self._layers.update(lay.id, negative=False, neg_cmap=DEFAULT_NEG_CMAP, neg_window=None)
            if lay.kind == "image":
                self._layers.update(lay.id, threshold=None, below="fade", outline=False, border_color=None)
            elif lay.kind == "label" and (not lay.fill or lay.borders or lay.border_color is not None):
                self._layers.update(lay.id, fill=True, borders=False, border_color=None)
        # With an underlay chosen, apply_look updates the live scan opacity only.
        self._scan_alpha_over_underlay = DEFAULT_SCAN_ALPHA_OVER_UNDERLAY
        self.apply_look(look_store.default_look())
        self._look_status("View settings reset to defaults.")

    def _look_status(self, text: str) -> None:
        setter = getattr(self._view, "set_status", None)
        if callable(setter):
            setter(text)
