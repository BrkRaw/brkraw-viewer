"""The value range of the Segment tool ("Only values between"): Brush, Fill and Lasso obey it, erasing does not.

Core tests run headless. The GUI tests use the set-up of tests/test_paint_tool_gui.py (real ``MainWindow``,
synthetic 4D phantom, mouse input by ``event_generate``) and need a display and ``BRKRAW_VIEWER_SMOKE=1``.
"""

from __future__ import annotations

from tkinter import font as tkfont
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.core.painter import LabelEditor, local_range
from brkraw_viewer.ui.tabs.viewer.layout import MIN_PANEL_WIDTH
from brkraw_viewer.ui.tabs.viewer.paint_tool import PaintTool
from test_mosaic import _setup, _tgen, _tile, _tile_stroke
from test_paint_tool_gui import _destroy_root, _new_layer, _open_window, _setup_window, gui  # noqa: F401

TIP = "Paint only voxels whose value in the chosen image lies between Low and High"


# ----- core -----


def test_local_range_is_the_finite_min_and_max_of_the_3x3x3_box():
    vol = np.arange(5 * 5 * 5, dtype=np.float32).reshape(5, 5, 5)
    assert local_range(vol, (2, 2, 2)) == (float(vol[1, 1, 1]), float(vol[3, 3, 3]))
    assert local_range(vol, (0, 0, 4)) == (float(vol[0, 0, 3]), float(vol[1, 1, 4]))  # cut at the edge
    vol[1, 1, 1], vol[3, 3, 3] = np.nan, np.inf
    assert local_range(vol, (2, 2, 2)) == (float(vol[1, 1, 2]), float(vol[3, 3, 2]))
    assert local_range(np.full((3, 3, 3), np.nan), (1, 1, 1)) is None
    assert local_range(vol, (5, 0, 0)) is None


def _blocks():
    """A label editor and a source with two separate blocks of 10 in a background of 0."""
    ed = LabelEditor(np.zeros((12, 12, 3), dtype=np.uint8))
    src = np.zeros(ed.data.shape)
    src[1:5, 1:5] = 10.0
    src[7:11, 1:5] = 10.0
    return ed, src


def test_fill_sets_only_the_connected_voxels_in_range_inside_the_plain_fill_area():
    ed, src = _blocks()
    ed.data[3, :, 1] = 2  # a wall of another label splits the first block
    ed.set_threshold(5, 15, src)
    assert ed.fill(2, 1, 2, 2) == 2 * 4  # rows 1..2 of the first block, not the part behind the wall
    assert (ed.data[1:3, 1:5, 1] == 1).all() and int((ed.data == 1).sum()) == 8
    assert ed.undo() and int((ed.data != 0).sum()) == 12
    assert ed.outside_range(2, 1, 0, 0) and not ed.outside_range(2, 1, 1, 1)
    assert ed.fill(2, 1, 0, 0) == 0 and int((ed.data != 0).sum()) == 12 and not ed.can_undo()


def test_polygon_sets_only_voxels_in_range_in_one_step():
    ed, src = _blocks()
    ed.set_threshold(5, 15, src)
    assert ed.fill_polygon(2, 1, [(0, 0), (0, 11), (11, 11), (11, 0)]) == 32
    assert ((ed.data[:, :, 1] == 1) == (src[:, :, 1] == 10)).all()
    assert ed.undo() and not ed.data.any()


def test_erasing_fill_and_polygon_ignore_the_range():
    ed, src = _blocks()
    ed.data[:] = 1
    ed.set_threshold(100, 200, src)
    ed.mode = "erase"
    assert ed.fill_polygon(2, 0, [(0, 0), (0, 11), (11, 11), (11, 0)]) == 144
    assert ed.fill(2, 1, 0, 0) == 144
    assert not ed.outside_range(2, 1, 0, 0)


# ----- GUI -----


def _settle(gui, n=6):
    for _ in range(n):
        gui.root.update_idletasks()
        gui.root.update()


def _status(gui) -> str:
    return gui.win._status_var.get()


def _section(gui):
    panel = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    panel.sections["Segment tool"].set_expanded(True)
    _settle(gui)
    return panel


def _switch(gui):
    gui.paint._thr_check.invoke()
    _settle(gui)


def _range(gui, low, high):
    for entry, text in ((gui.paint._low, low), (gui.paint._high, high)):
        entry.delete(0, "end")
        entry.insert(0, text)
    gui.root.update()


def _scene(gui):
    """A label layer and an image "img" (two blocks of 10 on 0) chosen as the range's image."""
    _lid, data = _new_layer(gui)
    grid = gui.ctrl._display_grid()
    img = np.zeros(grid.shape, np.float32)
    img[2:8, 2:8] = 10.0
    img[12:17, 2:8] = 10.0
    gui.ctrl._add_array_layer(img, grid.affine, name="img")
    gui.root.update()
    gui.paint.refresh()
    gui.paint.source_var.set("img")
    return data, img


def _tool(gui, tool):
    gui.box.set_tool(tool)
    gui.root.update()


def _click(gui, row, col, button=1):
    gui.btn = button
    gui.press(row, col)
    gui.release(row, col)


def _lasso(gui, button=1):
    """A free-hand outline around rows 1..10, columns 1..20 of the axial view."""
    gui.btn = button
    gui.press(1, 1)
    for row, col in ((1, 20), (10, 20), (10, 1)):
        gui.motion(row, col)
    gui.release(10, 1)


def _inside_lasso(img, z):
    out = np.zeros(img.shape, dtype=bool)
    out[1:21, 1:11, z] = True  # data[x, y, z]
    return out


def _hover(gui, widget) -> str:
    widget.event_generate("<Enter>")
    assert gui.pump(lambda: widget.tooltip._tip is not None, 3.0)
    text = str(widget.tooltip._tip.winfo_children()[0].cget("text"))
    widget.event_generate("<Leave>")
    return text


def test_switch_name_and_tooltips(gui):
    _new_layer(gui)
    _section(gui)
    assert str(gui.paint._thr_check.cget("text")) == "Only values between"
    assert _hover(gui, gui.paint._thr_check) == TIP
    _switch(gui)
    for widget in (gui.paint._low, gui.paint._high, gui.paint._pick, gui.paint._source):
        assert _hover(gui, widget).strip()


@pytest.fixture(params=[9, 13], ids=lambda s: f"font-{s}")
def sized_gui(request, monkeypatch, tmp_path, gui_gate):
    stores = _setup_window(monkeypatch, tmp_path)

    def fonts(ctrl):
        root = ctrl._view.winfo_toplevel()
        for name in ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont"):
            tkfont.nametofont(name, root=root).configure(size=request.param)

    g = _open_window(tmp_path, before_load=fonts)
    try:
        yield g
    finally:
        _destroy_root(g.root)
    for store in stores:
        store.clear()


def test_range_widgets_show_only_while_on_and_fit_the_narrowest_panel(sized_gui):
    gui = sized_gui
    _new_layer(gui)
    panel = _section(gui)
    panel.set_panel_width(MIN_PANEL_WIDTH, save=False)
    _settle(gui)
    paint = gui.paint
    widgets = (paint._low, paint._high, paint._pick, paint._source)
    assert not any(w.winfo_viewable() for w in widgets)
    brush = (paint._three_d.winfo_x(), paint._three_d.winfo_y())
    _switch(gui)
    assert all(w.winfo_viewable() for w in widgets)
    assert (paint._three_d.winfo_x(), paint._three_d.winfo_y()) == brush
    right = panel._canvas.winfo_rootx() + panel._canvas.winfo_width()
    for w in (paint._three_d, paint._thr_check, *widgets):
        assert w.winfo_width() >= w.winfo_reqwidth(), w
        assert w.winfo_height() >= w.winfo_reqheight(), w
        assert w.winfo_rootx() + w.winfo_width() <= right, w
    assert paint._source.winfo_rooty() + paint._source.winfo_height() <= paint.table.winfo_rooty()  # not covered
    # back at the default width: the switch is on one line and the entries stretch again
    panel.set_panel_width(panel._default_width, save=False)
    _settle(gui, 10)
    assert str(paint._thr_check.cget("text")) == "Only values between"
    assert paint._thr_box.winfo_width() == paint._thr_holder.winfo_width()
    for entry in (paint._low, paint._high):
        assert entry.winfo_width() > entry.winfo_reqwidth()
    _switch(gui)
    assert not any(w.winfo_viewable() for w in widgets)


def test_pick_sets_the_range_of_the_voxels_around_the_crosshair(gui):
    _new_layer(gui)
    _section(gui)
    _switch(gui)
    src, _grid = gui.ctrl._source_volume("base")
    state = gui.ctrl.state.viewer
    for idx in ((10, 11, 3), (0, 0, 0)):  # inside, and a corner of the volume
        state.x_index, state.y_index, state.z_index = idx
        _range(gui, "-5", "500")  # each press sets the range anew
        gui.paint._pick.invoke()
        low, high = float(gui.paint.low_var.get()), float(gui.paint.high_var.get())
        box = src[tuple(slice(max(0, i - 1), i + 2) for i in idx)].astype(np.float64)
        assert low <= box.min() and high >= box.max()  # the extreme voxels are inside
        assert (low, high) == (pytest.approx(box.min(), rel=1e-5), pytest.approx(box.max(), rel=1e-5))


def test_pick_without_a_usable_value_changes_nothing_and_says_why(gui):
    _new_layer(gui)
    _section(gui)
    _switch(gui)
    grid = gui.ctrl._display_grid()
    holed = np.ones(grid.shape, np.float32)
    x, y, z = gui.idx()
    holed[x - 1 : x + 2, y - 1 : y + 2, max(0, z - 1) : z + 2] = np.nan  # nothing usable at the crosshair
    gui.ctrl._add_array_layer(holed, grid.affine, name="nans")
    gui.root.update()
    gui.paint.refresh()
    gui.paint.source_var.set("nans")
    _range(gui, "3", "4")
    gui.paint._pick.invoke()
    assert (gui.paint.low_var.get(), gui.paint.high_var.get()) == ("3", "4")
    assert _status(gui).startswith("Pick:") and "finite" in _status(gui)


def test_fill_keeps_to_the_range_and_to_the_connected_part(gui):
    data, _img = _scene(gui)
    _switch(gui)
    _range(gui, "5", "15")
    _tool(gui, "fill")
    z = gui.idx()[2]
    _click(gui, 4, 4)
    want = np.zeros(data.shape, dtype=bool)
    want[2:8, 2:8, z] = True  # the other block is not connected
    assert np.array_equal(data != 0, want)
    gui.key("<Control-z>")
    assert not data.any()
    _click(gui, 15, 25)  # a voxel outside the range
    assert not data.any() and "outside Low to High" in _status(gui)
    assert not gui.ctrl.viewer_paint_state()["can_undo"]


def test_lasso_paints_only_the_voxels_in_range(gui):
    data, img = _scene(gui)
    _switch(gui)
    _range(gui, "5", "15")
    _tool(gui, "lasso")
    z = gui.idx()[2]
    _lasso(gui)
    assert np.array_equal(data != 0, _inside_lasso(img, z) & (img == 10.0))
    gui.key("<Control-z>")  # one step
    assert not data.any()


def test_brush_paints_only_the_voxels_in_range_in_one_step(gui):
    data, img = _scene(gui)
    _switch(gui)
    _range(gui, "5", "15")
    _tool(gui, "brush")
    gui.paint.brush_var.set(5)
    gui.stroke((4, 0), (4, 20))
    painted = data != 0
    assert painted.any() and (img[painted] == 10.0).all()
    gui.key("<Control-z>")
    assert not data.any()


@pytest.mark.parametrize("tool,button,low,high", [
    (tool, button, "100", "200") for tool, button in (("eraser", 1), ("brush", 3), ("fill", 3), ("lasso", 3))
] + [("eraser", 1, "2", "1")])  # a wrong range does not stop erasing either
def test_erasing_never_looks_at_the_range(gui, tool, button, low, high):
    data, _img = _scene(gui)
    data[...] = 1
    _switch(gui)
    _range(gui, low, high)
    _tool(gui, tool)
    gui.paint.brush_var.set(3)
    if tool == "lasso":
        _lasso(gui, button)
    else:
        _click(gui, 4, 4, button)
    assert data[4, 4, gui.idx()[2]] == 0


@pytest.mark.parametrize("low,high,bad", [
    ("15", "5", ("low", "high")), ("abc", "5", ("low",)), ("1", "", ("high",)), ("nan", "5", ("low",)),
])
def test_a_wrong_range_is_marked_said_and_nothing_is_painted(gui, low, high, bad):
    data, _img = _scene(gui)
    _switch(gui)
    _range(gui, low, high)
    entries = {"low": gui.paint._low, "high": gui.paint._high}
    for name, entry in entries.items():
        assert (str(entry.cget("style")) == "PaintBad.TEntry") == (name in bad), name
    assert "Only values between" in _status(gui)
    for tool in ("brush", "fill", "lasso"):
        _tool(gui, tool)
        gui.ctrl._view.set_status("Ready")
        if tool == "lasso":
            _lasso(gui)
            assert gui.paint.lasso_points() == []
        else:
            _click(gui, 4, 4)
        assert not data.any(), tool
        assert "nothing is painted" in _status(gui), tool
    _range(gui, "5", "15")
    assert all(str(e.cget("style")) == "TEntry" for e in entries.values())
    _tool(gui, "fill")
    _click(gui, 4, 4)
    assert data.any()


def test_fill_lasso_and_brush_on_a_mosaic_tile_obey_the_range(gui):
    right = _setup(gui)
    data, img = _scene(gui)
    _switch(gui)
    _range(gui, "5", "15")
    index = right._mosaic.shown[3][0]
    _tool(gui, "fill")
    tile = _tile(right, 3)
    _tgen(gui, tile, "<ButtonPress-1>", 4, 4)
    _tgen(gui, tile, "<ButtonRelease-1>", 4, 4)
    want = np.zeros(data.shape, dtype=bool)
    want[2:8, 2:8, index] = True
    assert np.array_equal(data != 0, want)
    right._paint.undo()
    assert not data.any()
    _tool(gui, "lasso")
    tile = _tile(right, 3)
    _tgen(gui, tile, "<ButtonPress-1>", 1, 1)
    for row, col in ((1, 20), (10, 20), (10, 1)):
        _tgen(gui, tile, "<B1-Motion>", row, col, state=0x100)
    _tgen(gui, tile, "<ButtonRelease-1>", 10, 1)
    assert np.array_equal(data != 0, _inside_lasso(img, index) & (img == 10.0))
    right._paint.undo()
    assert not data.any()
    _tool(gui, "brush")
    gui.paint.brush_var.set(3)
    _tile_stroke(gui, _tile(right, 3), (4, 0), (4, 20))
    painted = data != 0
    assert painted.any() and (img[painted] == 10.0).all()


def test_saved_settings_of_060b4_load(gui):
    saved = {"shape": "square", "size": 7, "three_d": False, "threshold": True, "low": "2", "high": "9"}
    tool = PaintTool(gui.root, callbacks=SimpleNamespace(paint_prefs=lambda: saved), master=gui.root)
    assert tool.thr_var.get() and tool.threshold() == (2.0, 9.0, "base")
    assert tool.prefs() == saved
