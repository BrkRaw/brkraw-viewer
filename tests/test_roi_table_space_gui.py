"""WI-0664: the ROI table fills its width; the space buttons follow every space change.

Window tests (a real mapped tool box; same set-up as tests/test_roi_tool_box_gui.py). Run only with a
display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb).
"""

from __future__ import annotations

from tkinter import ttk

from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

from brkraw_viewer.ui.tabs.viewer import roi_tool_box as rtb


def _inner_width(tree) -> int:
    style = ttk.Style(tree)
    bd = style.lookup(str(tree.cget("style")) or "Treeview", "borderwidth")
    try:
        bd = int(float(bd))
    except (TypeError, ValueError):
        bd = 0
    return tree.winfo_width() - 2 * bd


def _columns(tree):
    return ["#0", *tree["columns"]]


def _box(gui):
    gui.root.update()
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    box = tab.top.tool_box
    box.set_roi_list([("R1", "#ff0000", "square", 12, 1.5), ("R2", "#00ff00", "square", 7, -3.25)], None)
    gui.root.update()
    return tab, box


def test_columns_fill_the_inner_width_at_two_panel_widths(gui):
    tab, box = _box(gui)
    tree = box.tree
    assert tree.winfo_ismapped()
    for width in (tree.winfo_width(), tree.winfo_width() + 60):
        if width != tree.winfo_width():
            box.roi_frame.grid_propagate(False)
            box.roi_frame.configure(width=width + 20)
            gui.root.update()
        total = sum(int(tree.column(c, "width")) for c in _columns(tree))
        assert abs(total - _inner_width(tree)) <= 2, (total, _inner_width(tree))
    assert tree.column("mean", "stretch") in (True, 1)
    assert rtb.ROI_TREE_BUDGET == 260


def test_swatch_column_is_tight_and_starts_at_the_left_edge(gui):
    tab, box = _box(gui)
    tree = box.tree
    x, _y, w, _h = tree.bbox("R1", "#0")
    assert x <= 2  # no indicator indent
    assert int(tree.column("#0", "width")) <= rtb.SWATCH_W + 2 * rtb.SWATCH_MARGIN + 2
    assert w <= rtb.SWATCH_W + 2 * rtb.SWATCH_MARGIN + 2
    assert str(tree.cget("style")) == rtb.ROI_TREE_STYLE


def test_swatch_click_selects_through_the_colour_handler(gui):
    tab, box = _box(gui)
    asked = []
    box.choose_colour = lambda roi_id: asked.append(roi_id)
    x, y, w, h = box.tree.bbox("R2", "#0")
    box.tree.event_generate("<Button-1>", x=x + w // 2, y=y + h // 2)
    gui.root.update()
    assert asked == ["R2"]


def test_space_buttons_follow_the_api(gui):
    tab, _box_ = _box(gui)
    ctrl = gui.ctrl
    top = tab.top
    requests = []
    real = ctrl._request_viewer_volume

    def counted(*a, **kw):
        requests.append(1)
        return real(*a, **kw)

    ctrl._request_viewer_volume = counted
    for space in ("subject_ras", "raw", "scanner", "raw"):
        requests.clear()
        ctrl.viewer_api.view.space = space
        gui.root.update()
        assert top._space_var.get() == space
        assert ctrl.state.viewer.space == space
        assert len(requests) == 1, (space, len(requests))


def test_space_button_click_still_works(gui):
    tab, _box_ = _box(gui)
    ctrl = gui.ctrl
    top = tab.top
    top._space_radios["raw"].invoke()
    gui.root.update()
    assert ctrl.state.viewer.space == "raw"
    assert top._space_var.get() == "raw"
    top.set_space("not-a-space")  # unknown value: ignored
    assert top._space_var.get() == "raw"
