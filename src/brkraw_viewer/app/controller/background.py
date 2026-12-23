"""Controller side of the Black / White background toggle of the Control box.

``BackgroundMixin`` holds the choice (the saved look, see ``look.py``, is its only store), switches the gray
image styles the user did not choose to ``gray_r`` and back, and hands the look to the views.
"""
from __future__ import annotations

from brkraw_viewer.core import background as bg


class BackgroundMixin:
    # instance dict entries made on first use: ``_background`` (the choice) and ``_cmap_chosen``
    # (the image styles, "base" and "underlay", whose colour map the user chose)

    def viewer_background(self) -> str:
        """``"black"`` (default) or ``"white"``."""
        return self.__dict__.get("_background", bg.BLACK)

    def on_viewer_background_change(self, name: str) -> None:
        """Switch every 2D view and the 3D view to ``"black"`` or ``"white"`` and redraw."""
        if name not in bg.CHOICES:
            raise ValueError(f"background: got {name!r}, expected one of {list(bg.CHOICES)}")
        self.__dict__["_background"] = name
        self._push_background()
        self._render_viewer_views()

    def _push_background(self) -> None:
        """Set the default colour maps of the background and tell the view."""
        name = self.viewer_background()
        chosen = self.__dict__.get("_cmap_chosen", ())
        styles = (("base", getattr(self.state.viewer, "style", None)), ("underlay", self._ul_style))
        for key, style in styles:
            if style is None or key in chosen:
                continue
            cmap = bg.default_cmap(style.cmap, name)
            if cmap != style.cmap:
                style.update(cmap=cmap)
        push = getattr(getattr(self, "_view", None), "set_viewer_background", None)
        if callable(push):
            push(name)

    def on_viewer_cmap_chosen(self, row_id: str) -> None:
        """The user picked a colour map for a row, the shown one included: the background keeps it.

        Only the view's selection event calls this; programmatic style changes are not a choice.
        """
        target = self._style_target(row_id)
        if target in ("base", "underlay"):  # with an underlay the base row edits the "underlay" style
            if target == "base" and self._underlay_usable():
                target = "underlay"
            self.__dict__.setdefault("_cmap_chosen", set()).add(target)

    def drawn_crosshair_style(self) -> dict:
        """The saved crosshair style as drawn on the present background."""
        style = dict(self.viewer_crosshair_style())
        style["color"] = bg.drawn_crosshair_colour(style.get("color"), self.viewer_background())
        return style
