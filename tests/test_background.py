"""Black / White background of the 2D views and the 3D view (0.6.0b4, part B).

The pure rules run everywhere; the window tests need a display and BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from brkraw_viewer.app.services import viewer_config
from brkraw_viewer.core import background as bg
from brkraw_viewer.core import movie as mv
from brkraw_viewer.core import render3d as r3d
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

WHITE = (255, 255, 255)


def test_default_colour_map_and_crosshair_follow_the_background():
    assert bg.normalize_background(None) == bg.normalize_background("blue") == "black"
    assert bg.default_cmap("gray", "white") == "gray_r" and bg.default_cmap("gray_r", "black") == "gray"
    assert bg.default_cmap("hot", "white") == bg.default_cmap("hot", "black") == "hot"
    assert bg.drawn_crosshair_colour((255, 255, 255), "white") == bg.DARK_CROSSHAIR
    assert bg.drawn_crosshair_colour((200, 0, 0), "white") == (200, 0, 0)
    assert bg.drawn_crosshair_colour((255, 255, 255), "black") == (255, 255, 255)


def test_inverted_gray_is_white_outside_the_data_and_when_hidden():
    plane = np.array([[0.0, 10.0, np.nan]])
    out = bg.inverted_gray(plane, (0.0, 10.0))
    assert out[0, :, 0].tolist() == [255, 0, 255]
    assert (bg.inverted_gray(plane, (0.0, 10.0), visible=False) == 255).all()


def test_mosaic_movie_fills_empty_places_with_the_background():
    tile = np.zeros((2, 2, 3), np.uint8)
    assert (mv.mosaic_rgb([tile] * 3, 2, fill=255)[2:, 2:] == 255).all()
    assert (mv.mosaic_rgb([tile] * 3, 2)[2:, 2:] == 0).all()


@pytest.fixture
def win(gui, monkeypatch, tmp_path):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    gui.ctrl.__dict__.pop("_background", None)
    return gui


def _toggle(gui, name):
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    top.background_radios[name].invoke()
    gui.root.update()


def _widgets(gui):
    """Every widget behind a view: slice views, mosaic and its tiles, 3D pane."""
    right = gui.right
    right._mosaic._tile(0)
    out = [v._canvas for v in gui.views.values()] + [t._canvas for t in right._mosaic.tiles]
    return out + [right._mosaic, right.pane3d, right.pane3d._canvas, right.pane3d._hint]


def _text_fills(view):
    canvas = view._canvas
    return {str(canvas.itemcget(i, "fill")) for i in canvas.find_all() if canvas.type(i) == "text"}


def test_one_toggle_switches_every_view_and_back(win):
    before = [str(w.cget("background")) for w in _widgets(win)]
    assert win.views["xy"]._dir_label_ids
    _toggle(win, "white")
    assert {str(w.cget("background")) for w in _widgets(win)} == {"#ffffff"}
    for view in win.views.values():
        assert _text_fills(view) == {bg.TEXT_DARK}  # view title and direction labels
        assert view._crosshair_style["color"] == bg.DARK_CROSSHAIR
    assert win.ctrl.viewer_crosshair_style()["color"] == (255, 255, 255)  # the saved choice is kept
    assert win.ctrl.capture_look()["background"] == "white"  # the session state is the one store
    assert "background" not in viewer_config.load_viewer_config().get("ui", {})
    _toggle(win, "black")
    assert [str(w.cget("background")) for w in _widgets(win)] == before
    assert _text_fills(win.views["xy"]) == {bg.TEXT_LIGHT}


def _pick_cmap(gui, name):
    """The user's pick in the Layer box of the base row (the shown map may be picked again)."""
    gui.layers.tree.selection_set(gui.ctrl._layers.ids()[0])
    gui.root.update()
    gui.layers.cmap_var.set(name)
    gui.layers.cmap_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()


def test_picking_the_shown_gray_keeps_it_on_white(win):
    style = win.ctrl.state.viewer.style
    assert style.cmap == "gray"
    _pick_cmap(win, "gray")
    _toggle(win, "white")
    assert style.cmap == "gray"


def _pick_cmap_on_card(gui, name):
    """The user's pick in the positive row of the Colormap card, base row selected."""
    gui.layers.tree.selection_set(gui.ctrl._layers.ids()[0])
    gui.root.update()
    card = gui.layers.colormap_card
    card.pos_cmap.set(name)
    card.pos_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()


@pytest.mark.parametrize("pick", [_pick_cmap, _pick_cmap_on_card], ids=["layer_box", "colormap_card"])
def test_the_first_pick_of_gray_on_white_is_kept(win, pick):
    style = win.ctrl.state.viewer.style
    _toggle(win, "white")
    assert style.cmap == "gray_r"
    pick(win, "gray")
    assert style.cmap == "gray"
    _toggle(win, "black")
    _toggle(win, "white")
    assert style.cmap == "gray"


def test_base_colour_map_follows_unless_the_user_chose_one(win):
    style = win.ctrl.state.viewer.style
    _toggle(win, "white")
    assert style.cmap == "gray_r" and win.views["xy"]._last_base.ndim == 3
    _toggle(win, "black")
    assert style.cmap == "gray"
    win.ctrl.set_display_style("base", cmap="hot")  # a programmatic change is not the user's choice
    win.ctrl.set_display_style("base", cmap="gray")
    _toggle(win, "white")
    assert style.cmap == "gray_r"
    _toggle(win, "black")
    _pick_cmap(win, "hot")
    _toggle(win, "white")
    assert style.cmap == "hot"
    _pick_cmap(win, "gray")
    _toggle(win, "black")
    _toggle(win, "white")
    assert style.cmap == "gray"


def test_3d_renderer_background_follows(win):
    assert win.ctrl.viewer_3d_settings().background == (0, 0, 0)
    base = win.ctrl._layers.ids()[0]
    win.ctrl.on_viewer_layer_3d(base, mode="MIP")
    _toggle(win, "white")
    scene = win.ctrl.viewer_3d_scene()
    assert scene.settings.background == WHITE
    image = r3d.render(scene, r3d.default_camera(), (64, 64), "fast")
    assert tuple(image[0, 0, :3]) == WHITE
    movie = win.right.movie_grab("3d")()
    assert tuple(movie[0, 0]) == WHITE
    _toggle(win, "black")
    assert win.ctrl.viewer_3d_settings().background == (0, 0, 0)


def test_exports_use_the_background(win, tmp_path):
    _toggle(win, "white")
    view = win.views["xy"]
    assert view.snapshot_image().getpixel((0, 0)) == WHITE
    path = tmp_path / "xy.png"
    assert view.capture_to_file(path)
    exported = np.asarray(Image.open(path).convert("RGB"))
    volume = np.asarray(win.ctrl._viewer_volume)
    while volume.ndim > 3:
        volume = volume[..., 0]
    plane = volume[:, :, win.ctrl.state.viewer.z_index].T  # as the xy view holds it (rows drawn flipped)
    row, col = np.unravel_index(int(np.argmin(plane)), plane.shape)
    assert exported[plane.shape[0] - 1 - row, col, 0] > 200  # the darkest voxel is drawn light (gray_r)
