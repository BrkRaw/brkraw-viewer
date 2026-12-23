"""A clicked row is highlighted before it is opened, and only the last of quick selections opens."""

from __future__ import annotations

from brkraw_viewer.ui.main.nifti_navigator import NiftiNavigator
from brkraw_viewer.ui.main.sidebar import Sidebar
from test_nifti_navigator_gui import _tree
from test_scan_tree_gui import ROWS


def _sidebar(tk_roots):
    root = tk_roots()
    root.deiconify()
    calls = []

    def scan(sid):
        calls.append(("scan", sid, sb.tree.selection(), sb.tree.focus(), str(root.cget("cursor"))))

    sb = Sidebar(root, on_select_scan=scan, on_select_reco=lambda r: calls.append(("reco", r)))
    sb.pack(fill="both", expand=True)
    sb.set_scan_list(ROWS)
    root.update()
    return root, sb, calls


def _select(widget, iid):
    widget.tree.selection_set(iid)
    widget._handle_select(None)  # the selection event, without running the idle queue


def test_highlight_and_busy_cursor_come_before_the_open(tk_roots):
    root, sb, calls = _sidebar(tk_roots)
    try:
        _select(sb, "s1")
        assert calls == [] and sb.tree.selection() == ("s1",) and sb.tree.focus() == "s1"
        assert str(root.cget("cursor")) == "watch"
        root.update()
        assert calls == [("scan", 1, ("s1",), "s1", "watch")]
        assert str(root.cget("cursor")) == ""
    finally:
        tk_roots.destroy(root)


def test_only_the_last_of_quick_selections_is_opened(tk_roots):
    root, sb, calls = _sidebar(tk_roots)
    try:
        _select(sb, "s1")
        _select(sb, "s3")
        root.update()
        assert [c[:2] for c in calls] == [("scan", 3)] and sb.tree.selection() == ("s3",)
    finally:
        tk_roots.destroy(root)


def test_a_programmatic_selection_drops_the_pending_open(tk_roots):
    root, sb, calls = _sidebar(tk_roots)
    try:
        _select(sb, "s1")
        sb.select_scan_id(3)
        root.update()
        assert calls == [] and sb.tree.selection() == ("s3",) and str(root.cget("cursor")) == ""
    finally:
        tk_roots.destroy(root)


def test_reco_row_is_highlighted_before_it_is_opened(tk_roots):
    root, sb, calls = _sidebar(tk_roots)
    try:
        sb.tree.selection_set("s2")
        root.update()
        bt = sb._block_tree
        bt.update_idletasks()
        bx, by, _bw, bh = bt.bbox("s2r2")
        sb._on_block_click(type("E", (), {"y": by + bh // 2})())
        assert bt.selection() == ("s2r2",) and [c[0] for c in calls] == ["scan"]
        root.update()
        assert calls[-1] == ("reco", 2) and not sb.reco_block_visible()
    finally:
        tk_roots.destroy(root)


def test_navigator_opens_only_the_last_file_after_the_highlight(tk_roots, tmp_path):
    root = tk_roots()
    root.deiconify()
    picked = []
    nav = NiftiNavigator(root, on_select=picked.append)
    nav.pack(fill="both", expand=True)
    nav.set_tree(_tree(tmp_path))
    root.update()
    try:
        bold = nav.iid_of(str(tmp_path / "sub-01" / "bold.nii.gz"))
        top = nav.iid_of(str(tmp_path / "top.nii"))
        _select(nav, bold)
        assert picked == [] and nav.tree.focus() == bold
        _select(nav, top)
        root.update()
        assert picked == [str(tmp_path / "top.nii")]
    finally:
        tk_roots.destroy(root)
