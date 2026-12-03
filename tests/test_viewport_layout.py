"""Viewport layout switch (G-0010 C1): pure helpers and a GUI test (Xvfb, BRKRAW_VIEWER_SMOKE=1)."""

from __future__ import annotations

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.ui.tabs.viewer import viewport_layout as vl
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def test_default_is_2x2_with_a_3d_cell():
    assert vl.DEFAULT_LAYOUT == "2x2"
    cells = vl.cell_map("2x2")
    assert set(cells) == {"y", "z", "x", "3d"}
    assert len(set(cells.values())) == 4
    assert vl.visible_axes("2x2") == ("y", "z", "x")


@pytest.mark.parametrize("axis", ["y", "z", "x", "3d"])
def test_single_shows_only_the_picked_view(axis):
    assert list(vl.cell_map("single", axis)) == [axis]
    assert vl.visible_axes("single", axis) == (() if axis == "3d" else (axis,))


def test_no_1x3_row_and_bad_values_fall_back():
    assert "1x3" not in vl.LAYOUTS and set(vl.LAYOUTS) == {"2x2", "single", "mosaic"}
    assert vl.normalize_layout("1x3") == "2x2" and vl.normalize_layout(None) == "2x2"
    assert vl.normalize_single("q") == vl.DEFAULT_SINGLE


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
    assert set(lay.toggles.buttons) == {"2x2", "single", "mosaic"}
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

    right._axis_labels["y"].event_generate("<Button-1>")
    _settle(gui)
    assert lay.single == "y" and right._xz.winfo_manager() == "grid" and right._xy.winfo_manager() == ""
    assert right._axis_boxes["y"].winfo_manager() == "grid"

    right._axis_labels["3d"].event_generate("<Button-1>")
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
