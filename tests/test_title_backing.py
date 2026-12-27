"""The title of a view has a backing rectangle in the background color: canvas, saved pictures and movies."""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from brkraw_viewer.core import movie as mv
from brkraw_viewer.core.background import text_color
from brkraw_viewer.core.movie import draw_title
from brkraw_viewer.ui.components.viewport import ViewportCanvas
from test_core_layers_in_viewer import ctrl, load  # noqa: F401  (fixture)


def _view(tk_roots, width=300, white=False):
    root = tk_roots()
    root.geometry("700x500+0+0")
    root.deiconify()
    view = ViewportCanvas(root)
    view.place(x=0, y=0, width=width, height=400)
    root.update()
    view.set_white_background(white)
    view.set_direction_labels({"left": "x-", "right": "x+", "top": "z+", "bottom": "z-"})
    return root, view


def _backings(view):
    canvas = view._canvas
    title = canvas.bbox(view._title_id)
    want = [title[0] - 2, title[1] - 2, title[2] + 2, title[3] + 2]
    return [i for i in canvas.find_all() if canvas.type(i) == "rectangle"
            and [int(v) for v in canvas.coords(i)] == want]


@pytest.mark.parametrize("white", [False, True])
@pytest.mark.parametrize("width", [160, 300])
def test_the_title_has_a_backing_that_moves_with_it(tk_roots, width, white):
    root, view = _view(tk_roots, width, white)
    canvas = view._canvas
    view.set_roi_outlines([("rect", 0, 32, 0, 32, "#ff0000", "")])
    view.set_view(base=np.ones((32, 32), np.float32), title="X-Y (z=0.00 mm)", crosshair=(16, 16),
                  show_crosshair=True)
    root.update()
    (backing,) = _backings(view)
    assert str(canvas.itemcget(backing, "fill")) == str(canvas.cget("background"))
    order = list(canvas.find_all())
    assert order.index(view._img_id) < order.index(backing) == order.index(view._title_id) - 1
    above = [i for i in order if canvas.type(i) == "line"] + view._roi_shape_ids
    assert above and all(order.index(i) > order.index(view._title_id) for i in above)
    count = len(order)
    view.set_view(base=np.ones((32, 32), np.float32), title="X-Y (z=0.00 mm)", crosshair=(3, 5),
                  show_crosshair=True)
    assert len(canvas.find_all()) == count
    view.set_view(base=np.ones((32, 32), np.float32), title="")
    assert view._title_id is None
    assert [i for i in canvas.find_all() if canvas.type(i) == "rectangle"
            and "dirlabel" not in canvas.gettags(i) and i not in view._roi_shape_ids] == []


@pytest.mark.parametrize("white", [False, True])
def test_the_snapshot_has_the_backing(tk_roots, white):
    root, view = _view(tk_roots, white=white)
    view.set_view(base=np.full((32, 32), 0.0 if white else 1.0, np.float32), title="7", window=(0.0, 1.0),
                  zoom_scale=4.0, zoom_fit=True)  # the image covers the corner: bright on black, dark on white
    root.update()
    ground = (255, 255, 255) if white else (0, 0, 0)
    x, y = view._title_xy
    bare = view.snapshot_image(title=False)
    titled = view.snapshot_image()
    near = [(x + dx, y + dy) for dx in range(-1, 12) for dy in range(-1, 16)]
    assert all(bare.getpixel(p) != ground for p in near)
    assert sum(titled.getpixel(p) == ground for p in near) > 10


@pytest.mark.parametrize("white", [False, True])
def test_the_saved_slice_has_the_backing_behind_its_position(tk_roots, tmp_path, white):
    root, view = _view(tk_roots, white=white)
    view.capture_title = "X-Y (z=0.00 mm)"
    view.set_view(base=np.full((128, 128), 0.0 if white else 1.0, np.float32), window=(0.0, 1.0))
    root.update()
    assert view.capture_to_file(tmp_path / "a.png")
    color = tuple(int(str(view._canvas.cget("background"))[i:i + 2], 16) for i in (1, 3, 5))
    with Image.open(tmp_path / "a.png") as picture:
        corner = np.asarray(picture.convert("RGB"))[:14, :40]
    assert (corner == color).all(axis=2).sum() > 40


@pytest.mark.parametrize("scale", [1, 3])
def test_the_backing_of_a_drawn_title(scale):
    white = np.full((24 * scale, 96 * scale, 3), 255, np.uint8)
    plain = draw_title(white, "+1.0 mm", "#ffffff", scale=scale)
    backed = draw_title(white, "+1.0 mm", "#ffffff", scale=scale, backing="#000000")
    assert np.array_equal(plain, white)
    assert (backed == 0).all(axis=2).any() and (backed[-1] == 255).all()


def _assert_backed(frame, plain, text, ground):
    """``frame`` is ``plain`` with ``text`` on a backing of ``ground``; both plain or both drawn at a scale."""
    scale = 1
    if isinstance(plain, mv.ScaledFrame):
        assert isinstance(frame, mv.ScaledFrame)
        scale = 3
        frame, plain = frame.at_scale(scale), plain.at_scale(scale)
    ink = text_color(ground)
    np.testing.assert_array_equal(frame, draw_title(plain, text, ink, scale=scale, backing=ground))
    assert not np.array_equal(frame, draw_title(plain, text, ink, scale=scale))


@pytest.mark.parametrize("borders", [False, True])
@pytest.mark.parametrize("white", [False, True])
def test_a_movie_tile_and_a_movie_plane_have_the_backing(ctrl, white, borders):  # noqa: F811
    load(ctrl, np.random.default_rng(3).integers(0, 1000, size=(64, 64, 8)).astype(np.float32))
    ctrl.state.viewer.show_crosshair = False
    ctrl.__dict__["_background"] = "white" if white else "black"
    ground = "#ffffff" if white else "#000000"
    if borders:  # border lines of a label layer: frames drawn at the export scale
        grid = ctrl._display_grid()
        labels = np.zeros(grid.shape, np.uint8)
        labels[tuple(slice(n // 4, -(n // 4)) for n in grid.shape)] = 1
        ctrl._add_array_layer(labels, grid.affine, name="atlas", kind="label", borders=True)

    info = ctrl.viewer_mosaic_tiles("z", [1])[0]
    color = ctrl.drawn_crosshair_style().get("color")
    bare = ctrl._movie_frame(info["base"], info.get("window"), info.get("layers"), None, color)
    _assert_backed(ctrl.viewer_movie_tile(info), bare, str(info.get("label", info["index"])), ground)

    ctrl.set_position_mode("number")
    plain = ctrl.viewer_movie_plane("xy")
    assert isinstance(plain, mv.ScaledFrame) == borders
    ctrl.set_position_mode("scanner")
    title = ctrl._position_state()["titles"]["xy"]
    _assert_backed(ctrl.viewer_movie_plane("xy"), plain, title, ground)
