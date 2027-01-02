"""Viewport layout switch (G-0010 C1): pure helpers and a GUI test (Xvfb, BRKRAW_VIEWER_SMOKE=1)."""

from __future__ import annotations

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.ui.tabs.viewer import viewport_layout as vl
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_view3d_gui import _base_id, _wait_render


def test_default_is_1x3_and_2x2_keeps_its_3d_cell():
    assert vl.DEFAULT_LAYOUT == "1x3"
    cells = vl.cell_map("2x2")
    assert set(cells) == {"y", "z", "x", "3d"}
    assert len(set(cells.values())) == 4
    assert vl.visible_axes("2x2") == ("y", "z", "x")
    assert vl.cell_map("1x3") == {"y": (0, 0), "z": (0, 1), "x": (0, 2)}
    assert vl.visible_axes("1x3") == ("y", "z", "x")


@pytest.mark.parametrize("axis", ["y", "z", "x", "3d"])
def test_single_shows_only_the_picked_view(axis):
    assert list(vl.cell_map("single", axis)) == [axis]
    assert vl.visible_axes("single", axis) == (() if axis == "3d" else (axis,))


def test_four_layouts_and_bad_values_fall_back_to_1x3():
    assert vl.LAYOUTS == ("1x3", "2x2", "single", "mosaic")
    assert vl.normalize_layout("grid") == "1x3" and vl.normalize_layout(None) == "1x3"
    assert vl.normalize_layout("2x2") == "2x2" and vl.normalize_layout("1x3") == "1x3"
    assert vl.normalize_single("q") == vl.DEFAULT_SINGLE


def test_1x3_icon_is_three_cells_side_by_side_in_the_same_area():
    boxes = vl.icon_boxes("1x3")
    assert len(boxes) == 3
    assert {b[1] for b in boxes} == {4} and {b[3] for b in boxes} == {16}
    assert min(b[0] for b in boxes) == 4 and max(b[2] for b in boxes) == 20
    widths = {b[2] - b[0] for b in boxes}
    assert len(widths) == 1


def _right(gui):
    gui.root.update()
    return gui.win.tabs.get_tab("Viewer")._tab_instance.right


def _settle(gui):
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()


def test_toggles_switch_layout_sliders_and_persist(gui, monkeypatch):
    saved = []
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: saved.append(cfg))
    right = _right(gui)
    lay = right._layout
    assert lay.layout == "2x2"
    assert lay.pane3d.winfo_manager() == "grid"
    assert lay.pane3d.winfo_children()[0].cget("text") == "3D view"
    assert list(lay.toggles.buttons) == ["1x3", "2x2", "single", "mosaic"]
    assert all(right._axis_boxes[a].winfo_manager() == "grid" for a in "xyz")

    lay.toggles.buttons["single"].event_generate("<Button-1>")
    _settle(gui)
    assert lay.layout == "single"
    assert saved[-1]["ui"]["viewport"] == {"layout": "single", "single": "z"}
    assert right._xy.winfo_manager() == "grid"
    assert right._xz.winfo_manager() == "" and right._zy.winfo_manager() == ""
    assert lay.pane3d.winfo_manager() == ""
    assert right._axis_boxes["z"].winfo_manager() == "grid"
    assert right._axis_boxes["y"].winfo_manager() == "" and right._axis_boxes["x"].winfo_manager() == ""

    right._picker_buttons["y"].event_generate("<Button-1>")
    _settle(gui)
    assert lay.single == "y" and right._xz.winfo_manager() == "grid" and right._xy.winfo_manager() == ""
    assert right._axis_boxes["y"].winfo_manager() == "grid"

    right._picker_buttons["3d"].event_generate("<Button-1>")
    _settle(gui)
    assert lay.single == "3d" and lay.pane3d.winfo_manager() == "grid" and right._xz.winfo_manager() == ""
    assert saved[-1]["ui"]["viewport"]["single"] == "3d"

    lay.toggles.buttons["mosaic"].event_generate("<Button-1>")
    _settle(gui)
    assert lay.layout == "mosaic" and saved[-1]["ui"]["viewport"]["layout"] == "mosaic"

    lay.toggles.buttons["2x2"].event_generate("<Button-1>")
    _settle(gui)
    assert lay.layout == "2x2"
    assert all(right._axis_boxes[a].winfo_manager() == "grid" for a in "xyz")
    # a label click does nothing outside single layout
    right._axis_labels["y"].event_generate("<Button-1>")
    assert lay.layout == "2x2" and lay.single == "3d"


def test_saved_layout_is_read_back_at_start(gui, monkeypatch):
    right = _right(gui)
    monkeypatch.setattr(gui.ctrl, "viewport_layout_pref", lambda: {"layout": "single", "single": "x"})
    host = vl.tk.Frame(right.winfo_toplevel())
    other = vl.ViewportLayout(host, {"y": vl.tk.Frame(host), "z": vl.tk.Frame(host), "x": vl.tk.Frame(host)},
                              callbacks=gui.ctrl)
    assert (other.layout, other.single) == ("single", "x")


def _marked(right):
    return [k for k, b in right._picker_buttons.items() if str(b.cget("background")) == "#3478f6"]


@pytest.mark.parametrize("start", ["y", "z", "x", "3d"])
def test_picker_goes_from_every_view_to_every_other(gui, monkeypatch, start):
    saved = []
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: saved.append(cfg))
    right = _right(gui)
    lay = right._layout
    lay.toggles.buttons["single"].event_generate("<Button-1>")
    _settle(gui)
    for target in ["y", "z", "x", "3d"]:
        if target == start:
            continue
        lay.set_single(start)
        _settle(gui)
        btn = right._picker_buttons[target]
        assert btn.winfo_ismapped()
        sizes = {k: (b.winfo_width(), b.winfo_height()) for k, b in right._picker_buttons.items()}
        btn.event_generate("<Button-1>")
        _settle(gui)
        assert lay.single == target
        assert saved[-1]["ui"]["viewport"]["single"] == target
        assert _marked(right) == [target]
        assert sizes == {k: (b.winfo_width(), b.winfo_height()) for k, b in right._picker_buttons.items()}
        views = {"y": right._xz, "z": right._xy, "x": right._zy}
        for a, v in views.items():
            assert (v.winfo_manager() == "grid") == (a == target)
        assert (lay.pane3d.winfo_manager() == "grid") == (target == "3d")
        for a in "xyz":
            assert (right._axis_boxes[a].winfo_manager() == "grid") == (a == target)


def test_picker_hidden_outside_single_and_row_height_kept(gui):
    right = _right(gui)
    lay = right._layout
    _settle(gui)
    bar = right._picker.master
    h = bar.winfo_height()
    assert not right._picker.winfo_ismapped()
    for name in ("mosaic", "2x2"):
        lay.toggles.buttons[name].event_generate("<Button-1>")
        _settle(gui)
        assert not right._picker.winfo_ismapped()
        assert name == "mosaic" or bar.winfo_height() == h
    assert right._axis_labels["y"].cget("cursor") in ("", None)


def test_single_slider_row_not_higher_than_2x2(gui):
    right = _right(gui)
    lay = right._layout
    lay.toggles.buttons["2x2"].event_generate("<Button-1>")
    _settle(gui)
    h_2x2 = right._picker.master.winfo_height()
    lay.toggles.buttons["single"].event_generate("<Button-1>")
    _settle(gui)
    assert right._picker.winfo_ismapped()
    assert right._picker.master.winfo_height() <= h_2x2 + 2


def _grid_ok(right, layout):
    """Every shown cell is in its place and the host has no empty row or column."""
    host = right._xz.master
    shown = [w for w in (right._xz, right._xy, right._zy, right.pane3d, right._mosaic) if w.winfo_manager() == "grid"]
    rows = {int(w.grid_info()["row"]) + k for w in shown for k in range(int(w.grid_info()["rowspan"]))}
    cols = {int(w.grid_info()["column"]) + k for w in shown for k in range(int(w.grid_info()["columnspan"]))}
    ncols, nrows = host.grid_size()
    assert rows == set(range(len(rows))) and cols == set(range(len(cols))), layout
    for i in range(3):
        weight = host.grid_columnconfigure(i)["weight"]
        assert (weight > 0) == (i < len(cols)), (layout, i)
    for i in range(2):
        weight = host.grid_rowconfigure(i)["weight"]
        assert (weight > 0) == (i < len(rows)), (layout, i)
    return len(rows), len(cols)


def test_default_without_a_setting_is_1x3_with_three_equal_cells_and_no_3d(gui, monkeypatch):
    monkeypatch.setattr(gui.ctrl, "viewport_layout_pref", lambda: {})
    host = vl.tk.Frame(gui.root, width=600, height=300)
    views = {k: vl.tk.Frame(host) for k in "yzx"}
    lay = vl.ViewportLayout(host, views, callbacks=gui.ctrl)
    host.place(x=0, y=0, width=600, height=300)
    _settle(gui)
    assert lay.layout == "1x3"
    assert lay.pane3d.winfo_manager() == ""
    widths = [views[k].winfo_width() for k in "yzx"]
    assert max(widths) - min(widths) <= 1
    assert all(views[k].winfo_height() == host.winfo_height() for k in "yzx")
    assert len({views[k].winfo_rooty() for k in "yzx"}) == 1
    assert [views[k].winfo_rootx() for k in "yzx"] == sorted(views[k].winfo_rootx() for k in "yzx")
    host.destroy()


def test_wrong_saved_value_gives_1x3_and_a_saved_2x2_stays(gui, monkeypatch):
    for pref, want in (({"layout": "grid"}, "1x3"), ({"layout": "2x2"}, "2x2"), ({"layout": "single"}, "single"),
                       ({"layout": "mosaic"}, "mosaic")):
        monkeypatch.setattr(gui.ctrl, "viewport_layout_pref", lambda pref=pref: pref)
        host = vl.tk.Frame(gui.root)
        lay = vl.ViewportLayout(host, {k: vl.tk.Frame(host) for k in "yzx"}, callbacks=gui.ctrl)
        assert lay.layout == want
        host.destroy()


@pytest.mark.parametrize("mode", ["Off", "MIP"])
def test_single_3d_fills_the_stationary_host(gui, mode):
    gui.root.geometry("1440x940+0+0")
    right = _right(gui)
    lay = right._layout
    pane = right.pane3d
    host = pane.master
    base = _base_id(gui)
    if mode == "MIP":
        gui.ctrl.on_viewer_layer_3d(base, mode=mode)
        _wait_render(gui, pane)
    assert gui.ctrl.viewer_layer_3d(base)["mode"] == mode

    def click(button):
        button.event_generate("<Button-1>")
        _settle(gui)

    def check_pane(layout):
        assert lay.layout == layout
        assert pane.winfo_ismapped()
        assert (host.winfo_width(), host.winfo_height()) == (w, h)
        bounds = pane.winfo_x(), pane.winfo_y(), pane.winfo_width(), pane.winfo_height()
        if layout == "2x2":
            assert bounds == (w // 2, h // 2, w - w // 2, h - h // 2)
        else:
            assert lay.single == "3d"
            assert bounds == (0, 0, w, h)

    buttons = lay.toggles.buttons
    lay.set_single("3d")  # The single-view button recalls the last pick.
    click(buttons["1x3"])
    assert lay.layout == "1x3" and not pane.winfo_ismapped()
    click(buttons["2x2"])
    w, h = host.winfo_width(), host.winfo_height()
    check_pane("2x2")
    click(buttons["single"])
    check_pane("single")
    click(right._picker_buttons["z"])
    assert lay.single == "z" and right._xy.winfo_ismapped() and not pane.winfo_ismapped()
    click(right._picker_buttons["3d"])
    check_pane("single")
    click(buttons["2x2"])
    check_pane("2x2")
    click(buttons["single"])
    check_pane("single")


def test_real_window_1x3_row_and_every_change_between_layouts(gui):
    right = _right(gui)
    lay = right._layout
    names = ["1x3", "2x2", "single", "mosaic"]
    for first in names:
        for second in names:
            for k in (first, second, "1x3"):
                lay.toggles.buttons[k].event_generate("<Button-1>")
                _settle(gui)
                assert lay.layout == k
                nrows, ncols = _grid_ok(right, k)
                want = {"1x3": (1, 3), "2x2": (2, 2), "single": (2, 2), "mosaic": (2, 2)}[k]
                assert (nrows, ncols) == want, (first, second, k)
    lay.toggles.buttons["1x3"].event_generate("<Button-1>")
    _settle(gui)
    views = [right._xz, right._xy, right._zy]
    assert right.pane3d.winfo_manager() == ""
    widths = [v.winfo_width() for v in views]
    assert max(widths) - min(widths) <= 1 and min(widths) > 1
    gaps = [views[i + 1].winfo_rootx() - (views[i].winfo_rootx() + views[i].winfo_width()) for i in (0, 1)]
    assert gaps == [6, 6]
    host = views[0].master
    assert all(v.winfo_height() == host.winfo_height() for v in views)
    assert len({v.winfo_rooty() for v in views}) == 1
    xs = [v.winfo_rootx() for v in views]
    assert xs == sorted(xs)
    assert all(right._axis_boxes[a].winfo_manager() == "grid" for a in "xyz")


def test_icons_are_four_in_order(gui):
    right = _right(gui)
    btns = right._layout.toggles.buttons
    assert list(btns) == ["1x3", "2x2", "single", "mosaic"]
    xs = [b.winfo_rootx() for b in btns.values()]
    assert xs == sorted(xs) and len(set(xs)) == 4


def test_turning_3d_on_from_1x3_shows_it(gui):
    right = _right(gui)
    lay = right._layout
    lay.toggles.buttons["1x3"].event_generate("<Button-1>")
    _settle(gui)
    assert right.pane3d.winfo_manager() == ""
    gui.ctrl._reveal_3d()
    _settle(gui)
    assert lay.layout == "2x2" and right.pane3d.winfo_manager() == "grid"
    gui.ctrl._reveal_3d()  # no change when 3D is already there
    assert lay.layout == "2x2"


def test_images_fill_the_panes_in_1x3_with_the_timecourse_open(gui):
    right = _right(gui)
    lay = right._layout
    lay.toggles.buttons["1x3"].event_generate("<Button-1>")
    right.timecourse.unfold()
    _settle(gui)
    host = right._xz.master
    for v in (right._xz, right._xy, right._zy):
        assert v.winfo_width() <= host.winfo_width() // 3 + 1
        cw, ch = v.get_canvas_size()
        assert cw > 1 and ch > 1
        assert cw <= v.winfo_width() + 1 and ch <= v.winfo_height() + 1
