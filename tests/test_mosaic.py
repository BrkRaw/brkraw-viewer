"""Mosaic layout (G-0010 C2): pure helpers and a GUI test (Xvfb, BRKRAW_VIEWER_SMOKE=1)."""

from __future__ import annotations

import tkinter as tk
import time
import pytest
import numpy as np

from brkraw_viewer.ui.tabs.viewer import mosaic as mo
from test_paint_tool_gui import SHAPE, gui  # noqa: F401  (fixture: window on a 4D phantom)


@pytest.mark.parametrize("n, want", [  # (start, end, step)
    (1, (0, 0, 1)), (2, (0, 1, 1)), (16, (0, 15, 1)), (17, (1, 14, 1)), (20, (2, 17, 1)), (24, (4, 19, 1)),
    (28, (6, 21, 1)), (29, (6, 21, 1)), (30, (2, 26, 2)), (64, (9, 54, 3)), (192, (20, 170, 10)),
    (240, (22, 217, 13)), (1000, (102, 897, 53)),
])
def test_default_is_sixteen_slices_in_the_middle(n, want):
    start, end, step, columns = mo.defaults_for(n)
    assert (start, end, step) == want and columns == 4
    tiles = mo.tile_indices(n, start, step, end)
    assert 1 <= len(tiles) <= 16 and tiles[0] == start and tiles[-1] == end
    assert 0 <= start <= end < n and set(np.diff(tiles)) <= {step}
    assert 0 <= (n - 1 - end) - start <= 1  # the free ends are equal, or one slice apart
    if n <= 16:
        assert tiles == list(range(n))


def test_default_of_every_slice_count_lies_inside_and_in_the_middle():
    for n in range(17, 2000):
        start, end, step, _columns = mo.defaults_for(n)
        tiles = mo.tile_indices(n, start, step, end)
        assert 12 <= len(tiles) <= 16 and tiles[-1] == end < n and start >= 1, n
        assert 0 <= (n - 1 - end) - start <= 1, n


def test_clamp_to_volume_and_bad_input():
    assert mo.clamp_settings(10, -5, 0, 0) == (0, 1, 1)
    assert mo.clamp_settings(10, 99, 99, 99) == (9, 10, mo.MAX_COLUMNS)
    assert mo.clamp_settings(10, "x", None, "3") == (0, 1, 3)


def test_tile_indices_and_grid():
    assert mo.tile_indices(10, 2, 3) == [2, 5, 8]
    assert len(mo.tile_indices(500, 0, 1)) == mo.MAX_TILES
    assert mo.grid_shape(7, 3) == (3, 3)
    assert mo.grid_shape(2, 5) == (1, 2)


def test_click_indices_per_plane():
    cur = (1, 2, 3)
    assert mo.click_indices("xy", cur, 5, 7, 9) == (9, 7, 5)  # row = y, col = x, slice = z
    assert mo.click_indices("xz", cur, 5, 7, 9) == (9, 5, 7)  # row = z, col = x, slice = y
    assert mo.click_indices("zy", cur, 5, 7, 9) == (5, 7, 9)  # row = y, col = z, slice = x


def wait_views_settled(gui, planes=("xy", "xz", "zy"), timeout=3.0):
    """Pump events until every plane rendered and its canvas size is stable."""
    deadline = time.monotonic() + timeout
    last, stable = None, 0
    while time.monotonic() < deadline:
        gui.root.update()
        gui.root.update_idletasks()
        time.sleep(0.02)
        views = [gui.views[n] for n in planes]
        ok = all(v._render_state is not None and not v.refit.due for v in views)
        size = tuple((v.winfo_width(), v.winfo_height()) for v in views)
        if ok and size == last:
            stable += 1
        else:
            stable = 0
        last = size
        if stable >= 3:
            return True
    return False


def wait_tiles_settled(gui, right, timeout=3.0):
    """Pump events until every shown tile rendered and canvas sizes are stable."""
    deadline = time.monotonic() + timeout
    last, stable = None, 0
    while time.monotonic() < deadline:
        gui.root.update()
        gui.root.update_idletasks()
        time.sleep(0.02)
        tiles = [t for _i, t in right._mosaic.shown]
        ok = bool(tiles) and not right._mosaic.refit.due and all(
            t._render_state is not None for t in tiles
        )
        size = tuple((t._canvas.winfo_width(), t._canvas.winfo_height()) for t in tiles)
        if ok and size == last:
            stable += 1
        else:
            stable = 0
        last = size
        if stable >= 3:
            return True
    return False


def _setup(gui):
    gui.root.update()
    right = gui.win.tabs.get_tab("Viewer")._tab_instance.right
    right._layout.set_layout("mosaic")
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()
    assert wait_tiles_settled(gui, right)
    return right


def test_mosaic_row_tiles_and_click(gui):
    right = _setup(gui)
    controls, view = right._mosaic_controls, right._mosaic
    assert controls.winfo_manager() == "grid"
    assert all(right._axis_boxes[a].winfo_manager() == "" for a in "xyz")
    assert controls.orientation == "Axial" and controls.n == SHAPE[2]
    assert controls.settings() == (0, 1, 4) and controls.end == SHAPE[2] - 1
    assert [i for i, _t in view.shown] == list(range(SHAPE[2]))
    assert all(t.winfo_manager() == "grid" for _i, t in view.shown)
    assert right._xy.winfo_manager() == ""
    # tiles reuse the slice rendering: same plane shape as the slice view
    assert view.shown[0][1]._last_base.shape == right._xy._last_base.shape

    # Step 2 shows every second slice
    controls.step_var.set(2)
    controls._edited()
    gui.root.update()
    assert [i for i, _t in view.shown] == [0, 2, 4]

    # a tile click moves the crosshair to that slice and pixel
    _i, tile = view.shown[2]
    view._tile_clicked(2, 5, 7)
    gui.root.update()
    st = gui.ctrl.state.viewer
    assert (st.x_index, st.y_index, st.z_index) == (7, 5, 4)

    # orientation switch: coronal slices along y
    controls.orientation_var.set("Coronal")
    controls._orientation_changed()
    gui.root.update()
    assert controls.n == SHAPE[1] and view._plane == "xz"
    assert all(i < SHAPE[1] for i, _t in view.shown)
    # the cursor is untouched by tile passes
    assert (st.x_index, st.y_index, st.z_index) == (7, 5, 4)

    # leaving mosaic restores the three sliders
    right._layout.set_layout("2x2")
    assert wait_views_settled(gui)
    assert controls.winfo_manager() == ""
    assert all(right._axis_boxes[a].winfo_manager() == "grid" for a in "xyz")


def test_mosaic_no_grid_gaps(gui):
    right = _setup(gui)
    view = right._mosaic
    assert str(view.cget("background")) == mo.MOSAIC_BACKGROUND
    assert len(view.shown) >= 2
    for _i, tile in view.shown:
        info = tile.grid_info()
        assert int(info["padx"]) == 0 and int(info["pady"]) == 0
        assert int(str(tile.cget("borderwidth")) or 0) == 0
        assert int(tile._canvas.cget("highlightthickness")) == 0
    _cols = view._grid[1]
    first = [t for _i, t in view.shown][:_cols]
    for a, b in zip(first, first[1:]):
        assert b.winfo_x() - a.winfo_x() == a.winfo_width()


def test_mosaic_crosshair_only_on_selected_tile(gui):
    right = _setup(gui)
    view, st = right._mosaic, gui.ctrl.state.viewer
    right._last_set_views = dict(right._last_set_views or {}, show_crosshair=True)
    right._refresh_mosaic()
    gui.root.update()
    selected = int(right._z_var.get())
    drawing = [i for i, t in view.shown if t._show_crosshair]
    assert drawing == ([selected] if selected in [i for i, _t in view.shown] else [])
    # click on another tile moves the crosshair to it
    target = [i for i, _t in view.shown if i != selected][0]
    k = [i for i, _t in view.shown].index(target)
    view._tile_clicked(k, 3, 4)
    gui.root.update()
    assert st.z_index == target
    assert [i for i, t in view.shown if t._show_crosshair] == [target]
    # selected slice not among the tiles: none draws
    controls = right._mosaic_controls
    controls.start_var.set(target + 1 if target + 1 < SHAPE[2] else 0)
    controls.step_var.set(SHAPE[2])
    controls._edited()
    gui.root.update()
    assert target not in [i for i, _t in view.shown]
    assert not any(t._show_crosshair for _i, t in view.shown)


def test_mosaic_single_screenshot_button(gui, tmp_path, monkeypatch):
    from PIL import Image
    from tkinter import messagebox

    right = _setup(gui)
    view = right._mosaic
    assert all(not t.has_capture_button() for _i, t in view.shown)
    assert right._xy.has_capture_button()
    assert view.capture_button.winfo_manager() == "place"
    out = tmp_path / "mosaic.png"
    monkeypatch.setattr(gui.ctrl, "on_viewer_capture", lambda plane, idx: str(out), raising=False)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    view.capture_button.event_generate("<ButtonPress-1>")
    right._on_mosaic_capture()
    assert out.exists()
    rows, cols = view._grid
    tw = min(t.winfo_width() for _i, t in view.shown)
    th = min(t.winfo_height() for _i, t in view.shown)
    assert Image.open(out).size == (cols * tw, rows * th)


# ----- drawing tools on tiles (WI-0321) -----

from test_paint_tool_gui import _new_layer  # noqa: E402


def _tile_xy(tile, row, col):
    img_h, img_w, ox, oy, tw, th = tile._render_state
    return (int(ox + (col + 0.5) * tw / img_w), int(oy + (img_h - 1 - row + 0.5) * th / img_h))


def _tgen(gui, tile, seq, row, col, **kw):
    x, y = _tile_xy(tile, row, col)
    tile._canvas.event_generate(seq, x=x, y=y, **kw)
    gui.root.update()


def _tile_stroke(gui, tile, start, end):
    b = gui.btn
    _tgen(gui, tile, f"<ButtonPress-{b}>", *start)
    for i in range(1, 5):
        _tgen(gui, tile, f"<B{b}-Motion>", int(round(start[0] + (end[0] - start[0]) * i / 4)),
              int(round(start[1] + (end[1] - start[1]) * i / 4)), state=0x100 if b == 1 else 0x400)
    _tgen(gui, tile, f"<ButtonRelease-{b}>", *end)


def _tile(right, k):
    return right._mosaic.shown[k][1]


def test_mosaic_paint_on_tile_matches_slice_view(gui):
    right = _setup(gui)
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    k = 3
    index = right._mosaic.shown[k][0]
    _tile_stroke(gui, _tile(right, k), (5, 4), (12, 14))
    assert gui.idx()[2] == index  # the press selected the tile's slice
    assert [t._show_crosshair for _i, t in right._mosaic.shown].count(True) <= 1
    assert data[4, 5, index] == 1 and data[14, 12, index] == 1  # data[x, y, z]
    assert {int(z) for z in np.nonzero(data)[2]} == {index}  # only slice k
    painted = data.copy()
    # the same stroke in the xy slice view gives the same voxels
    right._paint.undo()
    assert not data.any()
    right._layout.set_layout("2x2")
    assert wait_views_settled(gui)
    gui.stroke((5, 4), (12, 14))
    assert np.array_equal(data != 0, painted != 0)


def test_render_state_survives_stroke_after_leaving_mosaic(gui):
    right = _setup(gui)
    _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    right._layout.set_layout("2x2")
    names = ("xy", "xz", "zy")
    assert wait_views_settled(gui)
    for n in names:
        assert gui.views[n]._render_state is not None
    gui.stroke((5, 4), (12, 14))
    for n in names:
        assert gui.views[n]._render_state is not None


def test_mosaic_erase_fill_undo_on_tile(gui):
    right = _setup(gui)
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    tile = _tile(right, 2)
    index = right._mosaic.shown[2][0]
    _tile_stroke(gui, tile, (5, 4), (5, 14))
    assert data[4:15, 5, index].tolist() == [1] * 11
    gui.mode("erase")
    _tile_stroke(gui, tile, (5, 8), (5, 10))
    assert data[4:15, 5, index].tolist() == [1] * 4 + [0] * 3 + [1] * 4
    right._paint.undo()
    gui.root.update()
    assert data[4:15, 5, index].tolist() == [1] * 11
    right._tool_box.set_tool("fill")
    gui.root.update()
    gui.btn = 1
    before = int((data != 0).sum())
    _tgen(gui, tile, "<ButtonPress-1>", 20, 20)
    _tgen(gui, tile, "<ButtonRelease-1>", 20, 20)
    assert int((data != 0).sum()) > before
    assert {int(z) for z in np.nonzero(data)[2]} == {index}


def test_mosaic_stroke_stays_on_its_tile(gui):
    right = _setup(gui)
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    tile = _tile(right, 1)
    index = right._mosaic.shown[1][0]
    _tgen(gui, tile, "<ButtonPress-1>", 5, 5)
    # a drag that leaves the tile: motion events arrive on the tile with canvas coordinates beyond its edge
    x, y = _tile_xy(tile, 5, 5)
    tile._canvas.event_generate("<B1-Motion>", x=tile.winfo_width() + 40, y=y, state=0x100)
    gui.root.update()
    _tgen(gui, tile, "<ButtonRelease-1>", 5, 5)
    assert {int(z) for z in np.nonzero(data)[2]} == {index}
    assert int((data != 0).sum()) == 1


def test_mosaic_brush_preview_on_tile_under_pointer(gui):
    right = _setup(gui)
    _new_layer(gui)
    gui.mode("paint")
    tile, other = _tile(right, 1), _tile(right, 2)
    _tgen(gui, tile, "<Motion>", 6, 6)
    assert tile._brush_preview_img_id is not None
    assert other._brush_preview_img_id is None
    tile._canvas.event_generate("<Leave>")
    gui.root.update()
    assert tile._brush_preview_img_id is None


def test_mosaic_crosshair_mode_tile_press_does_not_paint(gui):
    right = _setup(gui)
    _lid, data = _new_layer(gui)
    gui.mode("off")
    tile = _tile(right, 2)
    index = right._mosaic.shown[2][0]
    _tgen(gui, tile, "<ButtonPress-1>", 5, 5)
    _tgen(gui, tile, "<ButtonRelease-1>", 5, 5)
    assert not data.any()
    assert gui.idx() == (5, 5, index)  # the click only moved the crosshair


# ----- zoom on tiles (WI-0323) -----


def _wheel(gui, tile, row, col, delta, shift=True):
    x, y = _tile_xy(tile, row, col)
    seq = "<Shift-MouseWheel>" if shift else "<MouseWheel>"
    tile._canvas.event_generate(seq, x=x, y=y, delta=delta)
    gui.root.update()
    for _ in range(3):
        gui.root.update_idletasks()
        gui.root.update()
    assert wait_tiles_settled(gui, gui.win.tabs.get_tab("Viewer")._tab_instance.right)


def _sizes(right):
    return [tuple(t._render_state[4:6]) for _i, t in right._mosaic.shown]


def test_mosaic_shift_wheel_zooms_every_tile_and_the_slice_view(gui):
    right = _setup(gui)
    before = _sizes(right)
    assert len(set(before)) == 1
    states = [t._render_state for _i, t in right._mosaic.shown]
    _wheel(gui, _tile(right, 2), 10, 12, 120)
    zoom = gui.ctrl.state.viewer.zoom
    assert zoom > 1.0
    after = _sizes(right)
    assert len(set(after)) == 1  # uniform tiles
    assert after[0][0] > before[0][0] and after[0][1] > before[0][1]
    assert all(abs(t._zoom_scale - zoom) < 1e-6 for _i, t in right._mosaic.shown)
    assert abs(right._xy._zoom_scale - zoom) < 1e-6  # the slice view of the plane shares the zoom
    # zoom back to 1 restores the tile images
    for _ in range(12):
        _wheel(gui, _tile(right, 2), 10, 12, -120)
    assert gui.ctrl.state.viewer.zoom == 1.0
    assert _sizes(right) == before
    assert [t._render_state for _i, t in right._mosaic.shown] == states


def test_mosaic_tiles_stay_uniform_when_the_container_resizes(gui):
    right = _setup(gui)
    for _ in range(20):
        for geom in ("900x600", "1300x900", "1000x700"):
            gui.root.geometry(geom)
            gui.root.update()
            assert wait_tiles_settled(gui, right)
            assert len(set(_sizes(right))) == 1


def test_mosaic_refit_rerenders_all_tiles_when_only_the_smallest_canvas_changes(gui_gate):
    import types
    root = tk.Tk()
    try:
        view = mo.MosaicView(root, on_click=lambda *a: None)
        canvases = {}
        rendered = {}
        tiles = []
        for k in range(3):
            t = types.SimpleNamespace(_last_base=object(), _render_state=None, _rendered_size=None)
            canvases[k] = [100 + 10 * k, 80 + 10 * k]
            t.get_canvas_size = (lambda k=k: tuple(canvases[k]))
            t._fit_size = (lambda t=t: (min(c[0] for c in canvases.values()), min(c[1] for c in canvases.values())))
            t._render_key = (lambda t=t, k=k: tuple(canvases[k]) + t._fit_size())

            def render(t=t, k=k):
                t._render_state = (0,) * 6
                t._rendered_size = t._render_key()
                rendered[k] = t._fit_size()
            t._render = render
            tiles.append(t)
        view.shown = [(i, t) for i, t in enumerate(tiles)]
        view._refit()
        assert set(rendered.values()) == {(100, 80)}
        canvases[0] = [90, 70]  # only the smallest canvas changes
        rendered.clear()
        view._refit()
        assert set(rendered) == {0, 1, 2}
        assert set(rendered.values()) == {(90, 70)}
    finally:
        root.destroy()


def test_mosaic_plain_wheel_moves_selected_slice(gui):
    right = _setup(gui)
    z0 = gui.idx()[2]
    _wheel(gui, _tile(right, 0), 5, 5, -120, shift=False)
    assert gui.idx()[2] == max(0, z0 - 1)
    assert len(right._mosaic.shown) > 0
    assert gui.ctrl.state.viewer.zoom == 1.0


def test_mosaic_paint_on_zoomed_tile_and_screenshot(gui, tmp_path, monkeypatch):
    right = _setup(gui)
    _lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    _wheel(gui, _tile(right, 3), 10, 12, 120)
    assert gui.ctrl.state.viewer.zoom > 1.0
    gui.mode("paint")
    k = 3
    index = right._mosaic.shown[k][0]
    _tile_stroke(gui, _tile(right, k), (10, 12), (12, 14))
    assert data[12, 10, index] == 1 and data[14, 12, index] == 1  # data[x, y, z]; the tile pixels are (row, col)
    assert {int(z) for z in np.nonzero(data)[2]} == {index}
    pic = right._mosaic.snapshot_image()
    view = right._mosaic
    rows, cols = view._grid
    tw = min(t.winfo_width() for _i, t in view.shown)
    th = min(t.winfo_height() for _i, t in view.shown)
    assert pic is not None and pic.size == (cols * tw, rows * th)


# ----- the saved picture and the movie frame (WI-0672) -----


def _save_png(gui, right, tmp_path, monkeypatch, name="mosaic.png"):
    from tkinter import messagebox

    out = tmp_path / name
    monkeypatch.setattr(gui.ctrl, "on_viewer_capture", lambda plane, idx: str(out), raising=False)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)  # the file dialog answers yes
    right._on_mosaic_capture()
    assert out.exists()
    return out


def test_mosaic_png_is_one_picture_without_borders_and_unused_cells_black(gui, tmp_path, monkeypatch):
    from PIL import Image

    right = _setup(gui)
    controls, view = right._mosaic_controls, right._mosaic
    controls.columns_var.set(4)  # 6 slices in 4 columns: two unused cells in the last row
    controls._edited()
    gui.root.update()
    assert wait_tiles_settled(gui, right)
    right._last_set_views = dict(right._last_set_views or {}, show_crosshair=True)
    right._refresh_mosaic()
    assert wait_tiles_settled(gui, right)
    rows, cols = view._grid
    assert (rows, cols) == (2, 4) and len(view.shown) == 6
    out = _save_png(gui, right, tmp_path, monkeypatch)
    png = np.asarray(Image.open(out).convert("RGB"))
    tw = min(t.winfo_width() for _i, t in view.shown)
    th = min(t.winfo_height() for _i, t in view.shown)
    assert png.shape == (rows * th, cols * tw, 3)
    # every tile sits in its place and equals the tile as shown: no line of another color at any border
    for k, (_i, tile) in enumerate(view.shown):
        r, c = divmod(k, cols)
        shown = np.asarray(tile.snapshot_image().convert("RGB"))[:th, :tw]
        assert np.array_equal(png[r * th:(r + 1) * th, c * tw:(c + 1) * tw], shown)
    # the pixels beside each vertical and horizontal tile border are the tiles' own edge pixels
    for k, (_i, tile) in enumerate(view.shown):
        r, c = divmod(k, cols)
        shown = np.asarray(tile.snapshot_image().convert("RGB"))[:th, :tw]
        if c > 0:
            assert np.array_equal(png[r * th:(r + 1) * th, c * tw - 1], np.asarray(
                view.shown[k - 1][1].snapshot_image().convert("RGB"))[:th, tw - 1])
            assert np.array_equal(png[r * th:(r + 1) * th, c * tw], shown[:, 0])
        if r > 0:
            assert np.array_equal(png[r * th, c * tw:(c + 1) * tw], shown[0])
    # unused cells are black
    for k in range(len(view.shown), rows * cols):
        r, c = divmod(k, cols)
        assert not png[r * th:(r + 1) * th, c * tw:(c + 1) * tw].any()
    # the button is not in the picture: its corner (top right of the area) holds tile pixels only
    assert np.array_equal(png[:th, 3 * tw:], np.asarray(view.shown[3][1].snapshot_image().convert("RGB"))[:th, :tw])


def test_mosaic_movie_frame_has_the_crosshair_on_the_selected_tile_only(gui):
    from brkraw_viewer.core import movie as mv

    right = _setup(gui)
    controls = right._mosaic_controls
    columns = controls.settings()[2]
    indices = controls.indices()
    sel = int(right._z_var.get())
    assert sel in indices
    # the chosen color (white by default) is also a gray value of the images, so the frames are compared
    # with and without the crosshair instead of searching the picture for the color
    right._last_set_views = dict(right._last_set_views or {}, show_crosshair=False)
    plain = right._movie_mosaic()
    tiles = gui.ctrl.viewer_mosaic_tiles(right._mosaic_axis(), indices)
    fill = 255 if right._background == "white" else 0
    assert np.array_equal(plain, mv.mosaic_rgb(  # the crosshair setting off: none draws
        [gui.ctrl.viewer_movie_tile(t, crosshair=False) for t in tiles], columns, fill=fill))
    right._last_set_views = dict(right._last_set_views, show_crosshair=True)
    frame = right._movie_mosaic()
    rows, cols = mo.grid_shape(len(indices), columns)
    th, tw = frame.shape[0] // rows, frame.shape[1] // cols
    assert frame.shape == plain.shape == (rows * th, cols * tw, 3)
    changed = (frame != plain).any(axis=2)
    color = mv._hex_rgb(gui.ctrl.drawn_crosshair_style().get("color"))
    assert (frame[changed] == color).all()
    for k, index in enumerate(indices):
        r, c = divmod(k, cols)
        assert changed[r * th:(r + 1) * th, c * tw:(c + 1) * tw].any() == (index == sel), index


def test_mosaic_png_has_no_black_line_when_cells_are_unequal(gui, tmp_path, monkeypatch):
    from PIL import Image

    right = _setup(gui)
    view = right._mosaic
    top = gui.root
    base_w = top.winfo_width()
    unequal = False
    for extra in range(1, 9):
        top.geometry(f"{base_w + extra}x{top.winfo_height()}")
        gui.root.update()
        assert wait_tiles_settled(gui, right)
        sizes = {(t.winfo_width(), t.winfo_height()) for _i, t in view.shown}
        if len(sizes) > 1:
            unequal = True
            break
    assert unequal, "no window width gave unequal cells"
    rows, cols = view._grid
    tw = min(t.winfo_width() for _i, t in view.shown)
    th = min(t.winfo_height() for _i, t in view.shown)
    png = np.asarray(Image.open(_save_png(gui, right, tmp_path, monkeypatch)).convert("RGB"))
    assert png.shape == (rows * th, cols * tw, 3)
    for k, (_i, tile) in enumerate(view.shown):
        r, c = divmod(k, cols)
        shown = np.asarray(tile.snapshot_image().convert("RGB"))[:th, :tw]
        assert np.array_equal(png[r * th:(r + 1) * th, c * tw:(c + 1) * tw], shown)
