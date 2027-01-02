"""Extension overlays over an underlay in a real window: the pictures that are drawn.

The window on the 4D phantom of tests/test_paint_tool_gui.py (32 x 28 x 6 voxels of 1 mm, identity
affine) with a 0.5 mm underlay, so that shown voxel k covers underlay pixels 2k and 2k + 1. An
extension marks one voxel per plane in pure red; every picture is read back and compared with the place
where that voxel must be. Needs a display and ``BRKRAW_VIEWER_SMOKE=1``.
"""
from __future__ import annotations

import time
from tkinter import messagebox

import numpy as np
import pytest
from PIL import Image, ImageTk

from brkraw_viewer.core import labeltable
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

PLANES = ("xy", "xz", "zy")
SCAN = (32, 28, 6)
UNDER = (64, 56, 12)
#: per plane: (rows, columns) of the shown grid's array, of the drawn underlay plane, and the marked voxel
ARRAY = {"xy": (28, 32), "xz": (6, 32), "zy": (28, 6)}
RENDER = {"xy": (56, 64), "xz": (12, 64), "zy": (56, 12)}
MARK = {"xy": (5, 7), "xz": (1, 7), "zy": (5, 1)}
RED, GREEN, YELLOW = (255, 0, 0), (0, 255, 0), (255, 255, 0)


def _settle(gui):  # noqa: F811
    for _ in range(30):
        gui.root.update()
        time.sleep(0.01)


def _underlay(gui, shape=UNDER):  # noqa: F811
    ctrl = gui.ctrl
    ctrl.state.viewer.show_crosshair = False  # the movie and the saved mosaic would draw it over the pictures
    affine = np.diag([0.5, 0.5, 0.5, 1.0])
    affine[:3, 3] = -0.25
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay((np.arange(np.prod(shape), dtype=np.float32).reshape(shape) % 97) + 1.0, affine)
    assert ctrl._ul_active()
    _settle(gui)


def _rgba(plane, rows, cols, color):
    arr = np.zeros(ARRAY[plane] + (4,), dtype=np.float32)
    arr[rows, cols, :3] = np.asarray(color) / 255.0
    arr[rows, cols, 3] = 1.0
    return arr


def _mark(gui, planes=PLANES):  # noqa: F811
    for plane in planes:
        gui.ctrl.viewer_api.overlays.set_rgba("ext", plane, _rgba(plane, *MARK[plane], RED))
    _settle(gui)


def _unmark(gui):  # noqa: F811
    gui.ctrl.viewer_api.overlays.clear("ext")
    _settle(gui)


def _block(plane):
    """The pixels of the underlay plane that lie in the marked voxel."""
    mask = np.zeros(RENDER[plane], bool)
    row, col = MARK[plane]
    mask[2 * row:2 * row + 2, 2 * col:2 * col + 2] = True
    return mask


def _on_screen(mask, size):
    """``mask`` (image rows bottom up) scaled as a view draws it."""
    image = Image.fromarray(np.flipud(mask).astype(np.uint8) * 255)
    return np.asarray(image.resize(size, Image.Resampling.NEAREST)) > 0


def _is(picture, color):
    return (np.asarray(picture)[..., :3] == color).all(axis=-1)


def _drawn(view):
    """The pixels of the image item on the view's canvas."""
    return np.asarray(ImageTk.getimage(view._tk_img).convert("RGB"))


def _size(view, plane):
    img_h, img_w, _ox, _oy, tw, th = view._render_state
    assert (img_h, img_w) == RENDER[plane]
    return tw, th


def _check_view(view, plane, *, marked):
    picture = _drawn(view)
    want = _on_screen(_block(plane), _size(view, plane))
    assert want.any()
    np.testing.assert_array_equal(_is(picture, RED), want if marked else np.zeros_like(want))


def _save_to(gui, monkeypatch, path):  # noqa: F811
    monkeypatch.setattr(gui.right._callbacks, "on_viewer_capture", lambda plane, indices: str(path))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)


# ----- U3: single, 2x2, 1x3 and the screenshot -----


@pytest.mark.parametrize("layout, single", [("2x2", None), ("1x3", None), ("single", "xy"), ("single", "xz"),
                                            ("single", "zy")])
def test_u3_slice_views_and_their_screenshot_over_an_underlay(gui, monkeypatch, tmp_path, layout, single):  # noqa: F811
    _underlay(gui)
    axis = {None: None, "xy": "z", "xz": "y", "zy": "x"}[single]  # the layout names a view by its slice axis
    gui.ctrl.set_viewport_layout(layout=layout, single_view=axis)
    _settle(gui)
    assert gui.right.viewport_layout().layout == layout
    planes = (single,) if single else PLANES
    for plane in PLANES:
        assert bool(gui.views[plane].winfo_ismapped()) == (plane in planes)
    for marked in (False, True, False):
        _mark(gui) if marked else _unmark(gui)
        for plane in planes:
            view = gui.views[plane]
            _check_view(view, plane, marked=marked)
            path = tmp_path / f"{plane}-{int(marked)}.png"
            _save_to(gui, monkeypatch, path)
            gui.right._on_view_capture(plane, view)  # the screenshot button
            saved = np.asarray(Image.open(path).convert("RGB"))
            assert saved.shape[:2] == RENDER[plane]
            np.testing.assert_array_equal(_is(saved, RED), np.flipud(_block(plane)) & marked)


# ----- U3: mosaic and its screenshot -----


def test_u3_mosaic_and_its_screenshot_over_an_underlay(gui, monkeypatch, tmp_path):  # noqa: F811
    _underlay(gui)
    gui.ctrl.set_viewport_layout(layout="mosaic")
    _settle(gui)
    slice_of_scan = gui.idx()[2]
    assert gui.right._mosaic_axis() == "z"
    for marked in (False, True, False):
        _mark(gui, ("xy",)) if marked else _unmark(gui)
        view = gui.right._mosaic
        tiles = list(view.shown)
        assert [index for index, _tile in tiles] == list(range(SCAN[2]))  # the slices of the scan
        for index, tile in tiles:  # only the tile of the voxel's slice
            _check_view(tile, "xy", marked=marked and index == slice_of_scan)
        path = tmp_path / f"mosaic-{int(marked)}.png"
        _save_to(gui, monkeypatch, path)
        gui.right._on_mosaic_capture()
        saved = np.asarray(Image.open(path).convert("RGB"))
        rows, cols = view._grid
        tw = min(t.winfo_width() for _i, t in tiles)
        th = min(t.winfo_height() for _i, t in tiles)
        assert saved.shape[:2] == (rows * th, cols * tw)
        want = np.zeros(saved.shape[:2], bool)
        for k, (index, tile) in enumerate(tiles):
            if not (marked and index == slice_of_scan):
                continue
            _h, _w, ox, oy, pw, ph = tile._render_state
            canvas = Image.new("L", (tile._canvas.winfo_width(), tile._canvas.winfo_height()))
            canvas.paste(Image.fromarray(_on_screen(_block("xy"), (pw, ph)).astype(np.uint8) * 255), (ox, oy))
            top, left = (k // cols) * th, (k % cols) * tw
            want[top:top + th, left:left + tw] = np.asarray(canvas.crop((0, 0, tw, th))) > 0
        assert want.any() == marked
        np.testing.assert_array_equal(_is(saved, RED), want)


# ----- U3: movie -----


def test_u3_movie_frames_over_an_underlay(gui):  # noqa: F811
    _underlay(gui)
    ctrl = gui.ctrl
    slice_of_scan = gui.idx()[2]
    for marked in (False, True, False):
        _mark(gui) if marked else _unmark(gui)
        for plane in PLANES:
            frame = np.asarray(ctrl.viewer_movie_plane(plane))
            assert frame.shape[:2] == RENDER[plane]
            np.testing.assert_array_equal(_is(frame, RED), np.flipud(_block(plane)) & marked)
        for tile in ctrl.viewer_mosaic_tiles("z", list(range(SCAN[2]))):
            want = np.flipud(_block("xy")) & (marked and tile["index"] == slice_of_scan)
            np.testing.assert_array_equal(_is(ctrl.viewer_movie_tile(tile), RED), want)


# ----- U3: registration mode -----


def test_u3_registration_mode_draws_the_overlay_above_the_moved_layer(gui):  # noqa: F811
    _underlay(gui)
    ctrl = gui.ctrl
    lid = ctrl._add_array_layer(np.ones(SCAN, np.uint8), np.eye(4), name="moved", kind="label", alpha=1.0)
    _mark(gui)
    ctrl.enter_registration(lid)
    _settle(gui)
    assert gui.right.viewport_layout().layout == "2x2"
    for plane in PLANES:
        _check_view(gui.views[plane], plane, marked=True)
    moved = np.eye(4)
    moved[0, 3] = 1.0  # the layer still covers the marked voxels
    before = _drawn(gui.views["xy"])
    ctrl.registration_drag_begin()
    ctrl.registration_drag(moved)  # the draft drawn while a handle is dragged
    gui.root.update()
    assert gui.views["xy"]._draft is not None and not np.array_equal(_drawn(gui.views["xy"]), before)
    for plane in PLANES:
        _check_view(gui.views[plane], plane, marked=True)
    ctrl.registration_drag_end(moved)
    _settle(gui)
    for plane in PLANES:
        _check_view(gui.views[plane], plane, marked=True)
    _unmark(gui)
    for plane in PLANES:
        _check_view(gui.views[plane], plane, marked=False)
    ctrl.cancel_registration()


# ----- U2: the whole order in the drawn picture -----


def test_u2_underlay_scan_layer_overlays_and_borders_from_bottom_to_top(gui):  # noqa: F811
    _underlay(gui, (80, 56, 12))  # wider than the scan: columns 64 to 79 hold the underlay only
    ctrl = gui.ctrl
    view = gui.views["xy"]
    labels = np.zeros(SCAN, np.uint8)
    labels[8:24, 6:22, :] = 1
    lid = ctrl._add_array_layer(labels, np.eye(4), name="atlas", kind="label", alpha=1.0, borders=True,
                                border_color="#00ff00")
    ov = ctrl.viewer_api.overlays
    rows = slice(4, 25)
    ov.set_rgba("hi", "xy", _rgba("xy", rows, slice(4, 12), RED), zindex=5)  # registered first, drawn last
    ov.set_rgba("lo", "xy", _rgba("xy", rows, slice(4, 20), YELLOW), zindex=1)
    ctrl._render_viewer_views()
    _settle(gui)

    def screen(picture, *, underlay=True):
        """Read the color at (x, y) in world mm. Both grids start at the same edge, -0.5 mm."""
        img_h, img_w, _ox, _oy, tw, th = view._render_state
        assert (img_h, img_w) == ((56, 80) if underlay else ARRAY["xy"])
        assert picture.shape[:2] == (th, tw)
        mm_per_pixel = 0.5 if underlay else 1.0

        def at(x, y):
            col = int((x + 0.5) * tw / (img_w * mm_per_pixel))
            row = int(th - (y + 0.5) * th / (img_h * mm_per_pixel))
            return tuple(int(v) for v in picture[row, col])

        return at

    at = screen(_drawn(view))
    label = tuple(int(v) for v in labeltable.palette_color(1))
    assert label not in (RED, YELLOW, GREEN)
    y = 14
    assert at(22, y) == label  # the layer is above the shown scan
    assert at(16, y) == YELLOW  # an extension overlay is above the layer
    assert at(10, y) == RED  # the higher zindex is above the lower one
    assert len(set(at(2, y))) == 1  # scan and underlay, both gray

    # region borders on top of the extension overlay: the left edge of the region lies under the red one
    img_h, img_w, _ox, _oy, tw, th = view._render_state
    edge = 2 * 8 * tw / img_w
    band = (slice(int(th * (img_h - 2 * 20) / img_h), int(th * (img_h - 2 * 8) / img_h)),
            slice(int(edge - tw / img_w), int(edge + tw / img_w) + 1))
    picture = _drawn(view)
    assert _is(picture[band], GREEN).any() and _is(picture[band], RED).any()
    ctrl._layers.update(lid, borders=False)
    ctrl._render_viewer_views()
    _settle(gui)
    assert _is(_drawn(view)[band], RED).all()

    # the shown scan is above the underlay: opaque, it hides it; the underlay is the bottom picture
    def with_and_without_underlay():
        pictures = []
        for visible in (True, False):
            ctrl.on_viewer_layer_visible("__underlay__", visible)
            _settle(gui)
            pictures.append(screen(_drawn(view), underlay=visible))
        ctrl.on_viewer_layer_visible("__underlay__", True)
        _settle(gui)
        return pictures

    ctrl.set_underlay_style(alpha=1.0)
    shown, hidden = with_and_without_underlay()
    assert all(shown(x, y) == hidden(x, y) for x in range(4))
    outside_xy = (34.75, 13.75)  # center of underlay pixel (70, 28), outside the scan
    outside = shown(*outside_xy)
    assert outside != (0, 0, 0)
    ctrl.set_underlay_style(alpha=0.5)
    shown, hidden = with_and_without_underlay()
    assert shown(*outside_xy) == outside
    assert any(shown(x, y) != hidden(x, y) for x in range(4))
    assert shown(10, y) == hidden(10, y) == RED and shown(16, y) == YELLOW
