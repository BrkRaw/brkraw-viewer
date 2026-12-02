"""Every application Toplevel gets the BrkRaw icon."""

from __future__ import annotations

from tkinter import ttk
from types import SimpleNamespace

from brkraw_viewer.ui import assets
from brkraw_viewer.ui.main.tabs import TabsArea
from brkraw_viewer.ui.windows.study_info import StudyInfoWindow


def test_apply_window_icon_sets_iconphoto(tk_roots) -> None:
    root = tk_roots()
    try:
        assets.apply_window_icon(root)
        assert id(root.tk) in assets._WINDOW_ICON_REFS
    finally:
        tk_roots.destroy(root)


def test_detached_tab_and_study_info_get_icon(tk_roots, monkeypatch) -> None:
    calls: list[object] = []
    monkeypatch.setattr(assets, "apply_window_icon", lambda win: calls.append(win))
    root = tk_roots()
    try:
        area = TabsArea(root, callbacks=SimpleNamespace())
        area.register_tab("Extra", lambda parent: ttk.Frame(parent))
        area.build_tabs()
        area.detach_tab("Extra")
        assert len(calls) == 1
        StudyInfoWindow(root, {})
        assert len(calls) == 2
    finally:
        tk_roots.destroy(root)
