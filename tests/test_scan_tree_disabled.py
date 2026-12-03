"""Scans without reconstructed data are listed grey and cannot be selected (WI-0300)."""

from __future__ import annotations

from pathlib import Path

from brkraw_viewer.app.controller.dataset import DatasetController, DatasetSummary
from brkraw_viewer.ui.main.sidebar import NO_RECO_TIP, Sidebar


def _acqp(folder: Path, name: str | None) -> None:
    folder.mkdir(parents=True)
    text = "##TITLE=Parameter List\n"
    if name is not None:
        text += f"##$ACQ_protocol_name=( 64 )\n<{name}>\n"
    (folder / "acqp").write_text(text + "##END=\n", encoding="latin-1")


def _controller(tmp_path: Path) -> DatasetController:
    _acqp(tmp_path / "1", "Localizer")
    _acqp(tmp_path / "3", "Truncated")
    _acqp(tmp_path / "2", "Scout")  # no reco: not listed by brkraw
    _acqp(tmp_path / "5", None)  # no protocol name
    (tmp_path / "4").mkdir()  # no acqp: ignored
    (tmp_path / "subject").write_text("x", encoding="latin-1")
    ctl = DatasetController()
    ctl._loader = object()  # type: ignore[assignment]
    ctl._summary = DatasetSummary(path=tmp_path, scan_ids=[1, 3])
    ctl._scan_info = {
        1: {"Protocol": "Localizer", "Method": "Bruker:FLASH", "Reco(s)": {1: {"Type": "Image"}}},
        3: {"Protocol": "Truncated", "Method": "Bruker:RARE", "Reco(s)": {1: {"Type": "Image"}}},
    }
    ctl.get_scan = lambda sid: None  # type: ignore[method-assign]
    return ctl


def test_rows_list_unavailable_scans_in_id_order(tmp_path):
    rows = _controller(tmp_path).scan_rows()
    assert [r["id"] for r in rows] == [1, 2, 3, 5]
    assert [bool(r.get("disabled")) for r in rows] == [False, True, False, True]
    assert rows[1]["protocol"] == "Scout" and rows[3]["protocol"] == "-"


def test_sidebar_disabled_rows(tk_roots, tmp_path):
    rows = _controller(tmp_path).scan_rows()
    root = tk_roots()
    root.deiconify()
    calls = []
    sb = Sidebar(root, on_select_scan=lambda s: calls.append(s), on_select_reco=lambda r: None)
    sb.pack(fill="both", expand=True)
    sb.set_scan_list(rows)
    root.update()
    try:
        assert sb.tree.get_children("") == ("s1", "s2", "s3", "s5")
        assert sb.tree.set("s2", "protocol") == "Scout" and sb.tree.set("s5", "protocol") == "-"
        assert "disabled" in sb.tree.item("s2", "tags") and "disabled" not in sb.tree.item("s3", "tags")
        assert sb.is_disabled(2) and not sb.is_disabled(3)
        sb.select_scan_id(2)
        assert sb.tree.selection() == ()
        sb.tree.selection_set("s2")
        root.update()
        assert calls == [] and sb.tree.selection() == ()
        sb.tree.selection_set("s3")
        root.update()
        assert calls == [3]
        sb.tree.selection_set("s5")
        root.update()
        assert calls == [3] and sb.tree.selection() == ("s3",)
        assert sb.row_ids("s2") == (None, None)
        iid_y = sb.tree.bbox("s2")[1] + 2
        assert sb.tooltip_at(5, iid_y) == NO_RECO_TIP
    finally:
        root.destroy()
