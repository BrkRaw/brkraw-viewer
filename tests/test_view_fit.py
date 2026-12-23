"""The shown view fits its pane (WI-0660 F1): Xvfb, BRKRAW_VIEWER_SMOKE=1, the 4D phantom window of test_paint_tool_gui."""

from __future__ import annotations

import time

import numpy as np

from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _click_layout(gui, kind):
    gui.right._layout.toggles.buttons[kind].event_generate("<Button-1>")
    gui.root.update()


def _fill(vp):
    """How much of its pane the drawn image uses along the tighter side (1.0 = fits the width or the height)."""
    if vp._render_state is None:
        return 0.0, False
    _h, _w, _ox, _oy, tw, th = vp._render_state
    cw, ch = vp.get_canvas_size()
    return max(tw / cw, th / ch), tw <= cw + 1 and th <= ch + 1


def _drawn(gui):
    assert gui.pump(lambda: all(v._render_state is not None for v in gui.views.values()), 5.0)


def _fits(vp):
    ratio, inside = _fill(vp)
    return ratio >= 0.97 and inside


def test_single_layout_fits_the_whole_pane(gui):
    right = gui.right
    _drawn(gui)
    _click_layout(gui, "single")
    assert gui.pump(lambda: right._xy.winfo_manager() == "grid" and _fits(right._xy), 5.0), _fill(right._xy)
    # the pane is the whole area: far more than the 2x2 cell the image had before
    assert right._xy.get_canvas_size()[0] > 1.5 * right._xz.get_canvas_size()[0]
    right._picker_buttons["y"].event_generate("<Button-1>")  # another picked view fits too
    gui.root.update()
    assert right._layout.single == "y"
    assert gui.pump(lambda: right._xz.winfo_manager() == "grid" and _fits(right._xz), 5.0), _fill(right._xz)
    right._picker_buttons["x"].event_generate("<Button-1>")
    gui.root.update()
    assert gui.pump(lambda: right._zy.winfo_manager() == "grid" and _fits(right._zy), 5.0), _fill(right._zy)


def test_back_in_2x2_the_views_keep_one_common_scale_and_fit_their_cells(gui):
    right = gui.right
    _drawn(gui)
    _click_layout(gui, "single")
    assert gui.pump(lambda: _fits(right._xy), 5.0)
    _click_layout(gui, "2x2")

    def ok():
        fills = [_fill(v) for v in (right._xz, right._xy, right._zy)]
        return all(inside for _r, inside in fills) and max(r for r, _i in fills) >= 0.97

    assert gui.pump(ok, 5.0), [_fill(v) for v in (right._xz, right._xy, right._zy)]
    # one common scale: pixels per mm are equal in the three views (resolution is 1 mm here)
    scales = []
    for v in (right._xz, right._xy, right._zy):
        h, w, _ox, _oy, tw, th = v._render_state
        scales.append(tw / w)
    assert max(scales) - min(scales) < 0.05 * max(scales)


def test_shared_scale_counts_only_the_shown_views(gui):
    right = gui.right
    _drawn(gui)
    _click_layout(gui, "single")
    assert gui.pump(lambda: _fits(right._xy), 5.0)
    cw, ch = right._xy.get_canvas_size()
    views = {"xy": np.zeros((28, 32)), "xz": np.zeros((6, 32)), "zy": np.zeros((28, 6))}
    res = {"xy": (1.0, 1.0), "xz": (1.0, 1.0), "zy": (1.0, 1.0)}
    mm = right._compute_shared_mm_per_px(views, res)
    assert abs(mm - max(32 / cw, 28 / ch)) < 1e-9  # the hidden views and their small old cells do not count
    _click_layout(gui, "2x2")
    gui.pump(lambda: False, 0.3)
    sizes = [v.get_canvas_size() for v in (right._xz, right._xy, right._zy)]
    want = max(max(w / s[0], h / s[1]) for (h, w), s in zip((views["xz"].shape, views["xy"].shape, views["zy"].shape), sizes))
    assert abs(right._compute_shared_mm_per_px(views, res) - want) < 1e-9


def test_switching_layout_or_view_resets_zoom_but_a_slice_change_keeps_it(gui):
    ctrl, right = gui.ctrl, gui.right
    _drawn(gui)
    ctrl.on_viewer_zoom_change(2.0)
    gui.root.update()
    assert ctrl.state.viewer.zoom == 2.0
    ctrl.state.viewer.z_index = 1  # a slice change keeps the zoom
    ctrl._render_viewer_views()
    gui.root.update()
    assert ctrl.state.viewer.zoom == 2.0
    gui.root.geometry("1100x800+0+0")  # so does a window size change
    gui.pump(lambda: False, 0.3)
    assert ctrl.state.viewer.zoom == 2.0
    _click_layout(gui, "single")
    assert ctrl.state.viewer.zoom == 1.0
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    assert abs(float(top._zoom_scale.get()) - 1.0) < 1e-6
    assert gui.pump(lambda: _fits(right._xy), 5.0), _fill(right._xy)
    ctrl.on_viewer_zoom_change(3.0)
    right._picker_buttons["y"].event_generate("<Button-1>")  # picking another view resets it too
    gui.root.update()
    assert ctrl.state.viewer.zoom == 1.0
    ctrl.on_viewer_zoom_change(2.5)
    _click_layout(gui, "2x2")
    assert ctrl.state.viewer.zoom == 1.0


def _all_fit_2x2(right):
    fills = [_fill(v) for v in (right._xz, right._xy, right._zy)]
    return all(inside for _r, inside in fills) and max(r for r, _i in fills) >= 0.97


def test_views_fit_their_final_size_when_a_switch_is_slow(gui, monkeypatch):
    right = gui.right
    _drawn(gui)
    arm = right._on_resize

    def slow(*args):
        arm(*args)  # the refit timer is armed here
        time.sleep(0.15)  # it expires before Tk applies the new geometry

    monkeypatch.setattr(right, "_on_resize", slow)
    _click_layout(gui, "single")
    assert gui.pump(lambda: right._xy.winfo_manager() == "grid" and _fits(right._xy), 5.0), _fill(right._xy)
    for axis, view in (("y", right._xz), ("x", right._zy)):
        right._picker_buttons[axis].event_generate("<Button-1>")
        gui.root.update()
        assert gui.pump(lambda: view.winfo_manager() == "grid" and _fits(view), 5.0), (axis, _fill(view))
    _click_layout(gui, "2x2")
    assert gui.pump(lambda: _all_fit_2x2(right), 5.0), [_fill(v) for v in (right._xz, right._xy, right._zy)]
    _click_layout(gui, "single")
    assert gui.pump(lambda: _fits(right._zy), 5.0), _fill(right._zy)
    _click_layout(gui, "2x2")
    assert gui.pump(lambda: _all_fit_2x2(right), 5.0), [_fill(v) for v in (right._xz, right._xy, right._zy)]


def test_redraw_without_a_size_change_asks_for_no_refit(gui, monkeypatch):
    right = gui.right
    _drawn(gui)
    gui.pump(lambda: False, 0.5)  # the start-up geometry and its refits are done
    calls = []
    arm = right._on_resize

    def counted(*args):
        calls.append(1)
        arm(*args)

    monkeypatch.setattr(right, "_on_resize", counted)
    gui.ctrl._render_viewer_views()
    gui.pump(lambda: False, 0.3)
    assert calls == []
    _click_layout(gui, "single")
    gui.pump(lambda: False, 0.5)
    assert _fits(right._xy), _fill(right._xy)
    calls.clear()
    gui.ctrl._render_viewer_views()  # the hidden views keep their old cell size and ask for nothing
    gui.pump(lambda: False, 0.3)
    assert calls == []
