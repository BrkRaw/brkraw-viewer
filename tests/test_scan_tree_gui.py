"""Scan tree and Status panel of the side bar (spec section H); Xvfb with BRKRAW_VIEWER_SMOKE=1."""

from __future__ import annotations

from brkraw_viewer.app.controller.dataset import (
    _frames_text,
    _matrix_text,
    _tr_text,
    strip_bruker_prefix,
)
from brkraw_viewer.ui.main.sidebar import Sidebar
from brkraw_viewer.ui.main.status_panel import WARN_COLOR, StatusPanel

ROWS = [
    {"id": 1, "protocol": "Localizer", "method": "FLASH", "method_full": "Bruker:FLASH", "recos": [(1, "Image")]},
    {"id": 2, "protocol": "T2_TurboRARE", "method": "RARE", "method_full": "Bruker:RARE",
     "frames": "3", "matrix": "128 x 128 x 20", "tr": "2500", "time": "2023-01-01",
     "recos": [(1, "Image"), (2, "Phase")]},
    {"id": 3, "protocol": "x", "method": "User:zte", "method_full": "User:zte", "recos": []},
]


def _make(tk_roots, prefs=None, saved=None):
    root = tk_roots()
    root.deiconify()
    calls = []
    sb = Sidebar(
        root,
        on_select_scan=lambda s: calls.append(("scan", s)),
        on_select_reco=lambda r: calls.append(("reco", r)),
        get_prefs=lambda: prefs or {},
        on_prefs_change=(saved.append if saved is not None else None),
    )
    sb.pack(fill="both", expand=True)
    sb.set_scan_list(ROWS)
    root.update()
    return root, sb, calls


def test_prefix_and_text_helpers():
    assert strip_bruker_prefix("Bruker:FLASH") == "FLASH"
    assert strip_bruker_prefix("User:zte") == "User:zte"
    assert _matrix_text([128, 128, 20]) == "128 x 128 x 20" and _matrix_text(None) == "-"
    assert _tr_text([2500.0, 1]) == "2500" and _tr_text(None) == "-"
    assert _frames_text({"Shape": [128, 128, 20, 7]}) == "7" and _frames_text({"Shape": [8, 8, 2]}) == "1"
    assert _frames_text({"NumRepeat": 4}) == "-" and _frames_text({}) == "-"


def test_tree_columns_rows_and_expanders(tk_roots):
    root, sb, _calls = _make(tk_roots)
    try:
        tree = sb.tree
        assert str(tree.column("#0", "anchor")) == "e"  # ID right-aligned, number only
        assert tree.item("s1", "text") == "1" and tree.item("s2", "text") == "2"
        assert tree.set("s1", "method") == "FLASH"  # no Bruker: prefix
        assert tree.set("s3", "method") == "User:zte"  # other prefixes kept
        assert tree.get_children("s1") == () and tree.get_children("s3") == ()  # no arrow without 2+ recos
        assert tree.get_children("s2") == ("s2p0", "s2p1")  # empty placeholders give the arrow
        assert all(tree.item(c, "text") == "" and not any(tree.item(c, "values")) for c in tree.get_children("s2"))
        assert tree.set("s1", "reco") == "1" and tree.set("s2", "reco") == "1, 2" and tree.set("s3", "reco") == ""
        assert sb.shown_columns() == ["protocol", "method", "reco"]
        assert sb.tooltip_at(0, 0) == ""
        assert sb._method_full["s1"] == "Bruker:FLASH"
    finally:
        tk_roots.destroy(root)


def test_scan_selection_and_reco_block(tk_roots):
    root, sb, calls = _make(tk_roots)
    try:
        sb.tree.selection_set("s1")  # one reco: opens directly, no block
        root.update()
        assert calls == [("scan", 1)] and sb.selected_ids() == (1, 1) and not sb.reco_block_visible()
        sb.tree.selection_set("s2")
        root.update()
        assert calls[-1] == ("scan", 2) and sb.selected_ids() == (2, 1) and sb.reco_block_visible()
        assert sb.tree.item("s2", "open")  # arrow open while the block shows
        bt = sb._block_tree
        assert [str(x) for x in root.tk.splitlist(str(bt.cget("show")))] == ["headings"] or [str(x) for x in bt.cget("show")] == ["headings"]
        assert [bt.heading(c, "text") for c in ("reco", "type")] == ["Reco", "Type"]
        assert int(sb._block.cget("borderwidth")) == 0
        assert [bt.item(i, "values") for i in bt.get_children("")] == [("1", "Image"), ("2", "Phase")]
        # spans the tree width over spacer rows just under the scan row; the next scan is pushed down
        row, sp0, below = sb.tree.bbox("s2"), sb.tree.bbox("s2p0"), sb.tree.bbox("s3")
        assert sb._block.winfo_y() == row[1] + row[3] == sp0[1] and sb._block.winfo_x() == 0
        assert sb._block.winfo_width() == sb.tree.winfo_width()
        assert sb._block.winfo_height() == 3 * row[3] and below[1] == sp0[1] + 3 * row[3]
        assert sb.tree.exists("s2p2")
        bt.update_idletasks()
        bx, by, _bw, bh = bt.bbox("s2r2")
        bt.event_generate("<ButtonRelease-1>", x=bx + 5, y=by + bh // 2)
        root.update()
        assert calls[-1] == ("reco", 2) and sb.selected_ids() == (2, 2) and not sb.reco_block_visible()
        assert not sb.tree.item("s2", "open") and not sb.tree.exists("s2p2")  # closed again, spacer removed
        # the arrow toggles the block
        sb.tree.focus("s2")
        sb.tree.item("s2", open=True)
        sb.tree.event_generate("<<TreeviewOpen>>")
        root.update()
        assert sb.reco_block_visible() and sb.tree.item("s2", "open")
        sb.tree.item("s2", open=False)
        sb.tree.event_generate("<<TreeviewClose>>")
        root.update()
        assert not sb.reco_block_visible() and not sb.tree.item("s2", "open")
        sb.tree.selection_set("s2p0")  # placeholders cannot be selected
        root.update()
        assert sb.tree.selection() == ("s2",)
        # Escape and another row close the block; reclicking the selected scan reopens it
        sb.show_reco_block(2)
        assert sb.reco_block_visible()
        sb.tree.focus_force()
        sb.tree.event_generate("<Escape>")
        root.update()
        assert not sb.reco_block_visible()
        sb.show_reco_block(2)
        sb.tree.selection_set("s3")
        root.update()
        assert not sb.reco_block_visible() and calls[-1] == ("scan", 3)
        assert sb.reco_ids(1) == [1] and sb.reco_ids(2) == [1, 2]
        sb.show_reco_block(1)  # fewer than two recos: nothing
        assert not sb.reco_block_visible()
    finally:
        tk_roots.destroy(root)


def test_programmatic_selection_does_not_call_back(tk_roots):
    root, sb, calls = _make(tk_roots)
    try:
        sb.select_scan_id(2)
        sb.select_reco_id(2)
        root.update()
        assert calls == [] and not sb.reco_block_visible()
        assert sb.tree.selection() == ("s2",) and sb.selected_ids() == (2, 2)
        sb.select_scan_id(1)
        sb.select_reco_id(1)
        root.update()
        assert sb.tree.selection() == ("s1",) and calls == []
    finally:
        tk_roots.destroy(root)


def test_optional_columns_toggle_and_persist(tk_roots):
    saved: list = []
    root, sb, _ = _make(tk_roots, saved=saved)
    try:
        sb.set_column_shown("frames", True)
        sb.set_column_shown("tr", True)
        assert sb.shown_columns() == ["protocol", "method", "reco", "frames", "tr"]
        assert saved[-1]["columns"] == ["frames", "tr"]
        assert "id" in saved[-1]["widths"] and saved[-1]["reco"] is True
        sb.set_column_shown("reco", False)
        assert sb.shown_columns() == ["protocol", "method", "frames", "tr"] and saved[-1]["reco"] is False
        sb.set_column_shown("reco", True)
        sb.set_column_shown("frames", False)
        assert sb.shown_columns() == ["protocol", "method", "reco", "tr"]
        sb.set_column_shown("protocol", False)  # not optional: ignored
        assert "protocol" in sb.shown_columns()
    finally:
        tk_roots.destroy(root)
    root2, sb2, _ = _make(tk_roots, prefs={"columns": ["matrix", "time", "bogus"], "widths": {"method": 140}})
    try:
        assert sb2.shown_columns() == ["protocol", "method", "reco", "matrix", "time"]
        assert int(sb2.tree.column("method", "width")) == 140
    finally:
        tk_roots.destroy(root2)


def test_no_selected_lines_or_recos_box(tk_roots):
    root, sb, _ = _make(tk_roots)
    try:
        def texts(w):
            out = []
            for c in w.winfo_children():
                try:
                    out.append(str(c.cget("text")))
                except Exception:
                    pass
                out += texts(c)
            return out
        assert not [t for t in texts(sb) if t.startswith("Selected") or t.startswith("Recos")]
    finally:
        tk_roots.destroy(root)


def test_status_panel_rows_and_warning_color(tk_roots):
    root = tk_roots()
    root.deiconify()
    try:
        panel = StatusPanel(root)
        panel.pack()
        panel.set_rows([("Space", "Subject RAS"), ("Frames", "5 of 10", True), ("TR", "-", False)])
        root.update()
        assert panel.value_of("Frames") == "5 of 10" and panel.value_of("RGB") is None
        warned = [i for i in panel.canvas.find_all()
                  if panel.canvas.type(i) == "text" and panel.canvas.itemcget(i, "fill") == WARN_COLOR]
        assert [panel.canvas.itemcget(i, "text") for i in warned] == ["5 of 10"]
        panel.set_rows([("Space", "Scanner")])
        root.update()
        assert panel.rows == [("Space", "Scanner", False)]
        assert "Frames" not in [panel.canvas.itemcget(i, "text") for i in panel.canvas.find_all()
                                if panel.canvas.type(i) == "text"]
    finally:
        tk_roots.destroy(root)
