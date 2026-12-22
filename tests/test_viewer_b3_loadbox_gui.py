"""Viewer 0.6.0b3 L1 and L2: Full load beside Frame, scan list columns fill the list.

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

from types import SimpleNamespace

from brkraw_viewer.ui.main.sidebar import Sidebar
from brkraw_viewer.ui.tabs.viewer.right_panel import ViewerRightPanel
from test_paint_tool_gui import gui  # noqa: F401  (fixture)

# ----- L1 -----


def _panel(root, width=1100, frames=900):
    """A new right panel alone in a fresh root (its width is not shared with the scan list)."""
    panel = ViewerRightPanel(root, callbacks=SimpleNamespace())
    panel.pack(fill="both", expand=True)
    root.deiconify()
    root.geometry(f"{width}x700")
    panel.set_ranges(x=8, y=8, z=4, frames=frames, slicepacks=1)
    root.update()
    return panel


def _x(w):
    return w.winfo_rootx()


def test_badge_and_button_are_left_of_the_frame_label_on_the_same_line(tk_roots):
    root = tk_roots()
    panel = _panel(root)
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    assert panel._load_box.winfo_manager() == "pack"
    badge, button, label = panel._load_badge, panel._full_button, panel._frame_name_label
    assert badge.cget("text") == "Preview 1/900"
    assert _x(badge) + badge.winfo_width() <= _x(button) + 1
    assert _x(button) + button.winfo_width() <= _x(label)
    assert abs(button.winfo_rooty() - label.winfo_rooty()) < 30  # one line


def test_loading_shows_progress_and_cancel_in_place_of_the_button(tk_roots):
    root = tk_roots()
    panel = _panel(root)
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    assert panel._load_box.winfo_manager() == "pack"
    before = _x(panel._frame_name_label)
    panel.set_load_state({"mode": "loading", "frames": 900, "percent": 40.0})
    root.update()
    assert not panel._full_button.winfo_ismapped()
    assert panel._full_progress.winfo_ismapped() and panel._cancel_button.winfo_ismapped()
    assert _x(panel._cancel_button) + panel._cancel_button.winfo_width() <= _x(panel._frame_name_label)
    assert abs(_x(panel._frame_name_label) - before) < 60  # the slider does not jump much


def test_done_and_one_frame_take_no_space(tk_roots):
    root = tk_roots()
    panel = _panel(root)
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    assert panel._load_box.winfo_manager() == "pack"
    shifted = _x(panel._frame_name_label)
    panel.set_load_state({"mode": "none"})
    root.update()
    assert not panel._load_box.winfo_ismapped()
    assert _x(panel._frame_name_label) < shifted
    one = _panel(tk_roots(), frames=1)
    one.set_load_state({"mode": "none", "frames": 1})
    one.winfo_toplevel().update()
    assert not one._load_box.winfo_ismapped()


def test_notice_is_on_its_own_line_only_when_there_is_one(tk_roots):
    root = tk_roots()
    panel = _panel(root)
    panel.set_load_state({"mode": "preview", "frames": 900, "notice": "No preview for this hook"})
    root.update()
    assert panel._load_notice.winfo_ismapped()
    assert panel._load_notice.winfo_rooty() > panel._frame_name_label.winfo_rooty()
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    assert not panel._load_notice.winfo_ismapped()


def _line_without_box(panel):
    """Requested width of the Frame line (slider at its full length, box on the line not counted) and the box width."""
    from brkraw_viewer.ui.tabs.viewer.right_panel import FRAME_SLIDER_FULL, LOAD_LINE_GAP

    box = int(panel._load_box.winfo_reqwidth()) + 8
    inside = panel._load_box.winfo_manager() == "pack"
    inner = (
        int(panel._frame_inner.winfo_reqwidth()) - (box if inside else 0)
        - int(panel._frame_scale.cget("length")) + FRAME_SLIDER_FULL
    )
    extra = int(panel._extra_frame_ref.winfo_reqwidth()) if panel._extra_frame_ref.winfo_manager() else 0
    pack = int(panel._slicepack_ref.winfo_reqwidth()) if panel._slicepack_ref.winfo_manager() else 0
    gap = LOAD_LINE_GAP if (extra or pack or panel._extra_frame_ref.winfo_manager() or panel._slicepack_ref.winfo_manager()) else 0
    return inner + extra + pack + gap, box


def _resize(root, width):
    root.geometry(f"{width}x700")
    root.update()
    root.update()


def test_narrow_window_moves_the_load_box_to_its_own_line_and_back(tk_roots):
    from brkraw_viewer.ui.tabs.viewer.right_panel import FRAME_SLIDER_FULL, FRAME_SLIDER_MIN

    root = tk_roots()
    panel = _panel(root, width=1100)
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    assert panel._load_box.winfo_manager() == "pack"
    assert int(panel._frame_scale.cget("length")) == FRAME_SLIDER_FULL
    line, box = _line_without_box(panel)
    give = FRAME_SLIDER_FULL - FRAME_SLIDER_MIN
    # narrower by half of what the slider can give: the slider is shorter, the box stays on the line
    _resize(root, line + box - give // 2)
    assert panel._load_box.winfo_manager() == "pack"
    assert FRAME_SLIDER_MIN <= int(panel._frame_scale.cget("length")) < FRAME_SLIDER_FULL
    # narrower than the slider can give: the box is on its own line and the slider is full again
    _resize(root, line + box - give - 20)
    assert panel._load_box.winfo_manager() == "grid"
    assert panel._load_box.winfo_rooty() > panel._frame_name_label.winfo_rooty()
    assert panel._load_box.winfo_ismapped()
    assert int(panel._frame_scale.cget("length")) == FRAME_SLIDER_FULL
    # wide again: back to the first state
    _resize(root, 1100)
    assert panel._load_box.winfo_manager() == "pack"
    assert int(panel._frame_scale.cget("length")) == FRAME_SLIDER_FULL


def test_hidden_slicepack_slider_does_not_count_and_showing_it_replaces_the_box(tk_roots):
    from brkraw_viewer.ui.tabs.viewer.right_panel import FRAME_SLIDER_FULL

    root = tk_roots()
    panel = _panel(root, width=1100)
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    line, box = _line_without_box(panel)
    _resize(root, line + box + 10)
    assert panel._load_box.winfo_manager() == "pack" and not panel._load_wrapped
    panel.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=3)
    root.update()
    root.update()
    assert panel._load_wrapped
    panel.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    root.update()
    root.update()
    assert panel._load_box.winfo_manager() == "pack" and not panel._load_wrapped
    assert int(panel._frame_scale.cget("length")) == FRAME_SLIDER_FULL


def test_repeated_calls_without_update_settle_to_the_same_slider_length(tk_roots):
    from brkraw_viewer.ui.tabs.viewer.right_panel import FRAME_SLIDER_FULL, FRAME_SLIDER_MIN

    root = tk_roots()
    panel = _panel(root, width=1100)
    panel.set_load_state({"mode": "preview", "frames": 900})
    root.update()
    line, box = _line_without_box(panel)
    _resize(root, line + box - (FRAME_SLIDER_FULL - FRAME_SLIDER_MIN) // 2)

    def _again():
        for _ in range(3):
            panel.set_load_state({"mode": "preview", "frames": 900})
            panel.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
        root.update()
        root.update()
        return int(panel._frame_scale.cget("length"))

    first = _again()
    assert panel._load_box.winfo_manager() == "pack" and not panel._load_wrapped
    assert FRAME_SLIDER_MIN <= first < FRAME_SLIDER_FULL
    assert _again() == first


# ----- L2 -----

ROWS = [
    {"id": 1, "protocol": "A_long_protocol_name_here", "method": "FLASH", "method_full": "Bruker:FLASH", "recos": [(1, "Image")]},
    {"id": 2, "protocol": "T2", "method": "RARE", "method_full": "Bruker:RARE", "recos": [(1, "Image"), (2, "Phase")]},
]


def _sidebar(tk_roots, width, prefs=None, saved=None):
    root = tk_roots()
    root.deiconify()
    root.geometry(f"{width}x500+0+0")
    sb = Sidebar(
        root, on_select_scan=lambda s: None, on_select_reco=lambda r: None,
        get_prefs=lambda: prefs or {}, on_prefs_change=(saved.append if saved is not None else None),
    )
    sb.pack(fill="both", expand=True)
    sb.set_scan_list(ROWS)
    root.update()
    root.update()
    return root, sb


def _total(sb):
    t = sb.tree
    return int(t.column("#0", "width")) + sum(int(t.column(k, "width")) for k in sb.shown_columns())


def test_columns_add_up_to_the_list_width_at_two_widths_and_with_an_extra_column(tk_roots):
    root, sb = _sidebar(tk_roots, 520)
    assert abs(_total(sb) - sb.tree.winfo_width()) <= 2
    assert str(sb.tree.heading("#0", "anchor")) == "e"
    root.geometry("760x500+0+0")
    root.update()
    root.update()
    assert abs(_total(sb) - sb.tree.winfo_width()) <= 2
    assert int(sb.tree.column("protocol", "width")) > 110
    sb.set_column_shown("frames", True)
    root.update()
    assert abs(_total(sb) - sb.tree.winfo_width()) <= 2
    assert int(sb.tree.column("frames", "width")) == 56  # the other columns keep their width


def test_narrow_list_keeps_the_base_width_and_scrolls(tk_roots):
    root, sb = _sidebar(tk_roots, 200)
    assert int(sb.tree.column("protocol", "width")) == 110
    assert _total(sb) >= sb.tree.winfo_width()


def test_saved_protocol_width_is_the_base_width(tk_roots):
    saved: list = []
    root, sb = _sidebar(tk_roots, 760, saved=saved)
    assert int(sb.tree.column("protocol", "width")) > 110
    assert sb.prefs()["widths"]["protocol"] == 110
    root.geometry("900x500+0+0")
    root.update()
    root.update()
    assert sb.column_widths()["protocol"] == 110
    assert all(p["widths"]["protocol"] == 110 for p in saved)
    root2, sb2 = _sidebar(tk_roots, 760, prefs=sb.prefs())
    assert sb2.column_widths()["protocol"] == 110
    assert abs(_total(sb2) - sb2.tree.winfo_width()) <= 2


def test_dragged_protocol_width_holds_as_the_base(tk_roots):
    root, sb = _sidebar(tk_roots, 520, prefs={"widths": {"protocol": 200}})
    assert sb.column_widths()["protocol"] == 200
    assert int(sb.tree.column("protocol", "width")) >= 200


def _sep_x(sb, key):
    """x of the right separator of a column (``#0`` for the ID column)."""
    t = sb.tree
    order = ["#0"] + sb.shown_columns()
    return sum(int(t.column(k, "width")) for k in order[: order.index(key) + 1])


def _drag(sb, x0, x1, release_at=None, y=8):
    t = sb.tree
    t.event_generate("<ButtonPress-1>", x=x0, y=y)
    t.update()
    t.event_generate("<B1-Motion>", x=x1, y=y)
    t.update()
    rx, ry = release_at if release_at is not None else (x1, y)
    t.event_generate("<ButtonRelease-1>", x=rx, y=ry)
    t.update()


def test_resize_rounds_with_a_withdrawn_toplevel_keep_the_base_width(tk_roots):
    import tkinter

    root, sb = _sidebar(tk_roots, 520)
    top = tkinter.Toplevel(root)
    top.withdraw()
    for i in range(50):
        root.geometry(f"{500 + (i % 7) * 40}x500+0+0")
        root.update()
    root.update()
    assert sb.column_widths()["protocol"] == 110
    assert abs(_total(sb) - sb.tree.winfo_width()) <= 2
    assert int(sb.tree.column("protocol", "minwidth")) == 110


def test_drag_of_another_separator_never_changes_the_base(tk_roots):
    root, sb = _sidebar(tk_roots, 760)
    assert int(sb.tree.column("protocol", "width")) > 110
    for key in ("#0", "method"):
        x = _sep_x(sb, key)
        _drag(sb, x, x + 15)
        root.update()
        assert sb.column_widths()["protocol"] == 110, key
        assert int(sb.tree.column("protocol", "minwidth")) == 110, key


def test_release_away_from_a_separator_still_restores_the_minwidth(tk_roots):
    root, sb = _sidebar(tk_roots, 760)
    x = _sep_x(sb, "protocol")
    _drag(sb, x, x - 10, release_at=(x - 10, 200))  # released over the rows, not a separator
    root.update()
    assert int(sb.tree.column("protocol", "minwidth")) == sb.column_widths()["protocol"]
    assert int(sb.tree.column("protocol", "minwidth")) > 30


def test_drag_of_the_protocol_separator_makes_the_new_width_the_base(tk_roots):
    root, sb = _sidebar(tk_roots, 760)
    x = _sep_x(sb, "protocol")
    _drag(sb, x, x - 40)
    root.update()
    new = sb.column_widths()["protocol"]
    assert new != 110
    assert int(sb.tree.column("protocol", "minwidth")) == new


def test_extra_column_on_and_off_keeps_the_columns_filling_the_list(tk_roots):
    for width in (760, 330):
        root, sb = _sidebar(tk_roots, width)
        wide = width > 500
        t0 = _total(sb)
        sb.set_column_shown("frames", True)
        if wide:
            assert abs(_total(sb) - sb.tree.winfo_width()) <= 2
        else:
            assert int(sb.tree.column("protocol", "width")) >= 110
        sb.set_column_shown("frames", False)
        if wide:
            assert abs(_total(sb) - sb.tree.winfo_width()) <= 2
            assert abs(_total(sb) - t0) <= 2
        else:
            assert int(sb.tree.column("protocol", "width")) >= 110
