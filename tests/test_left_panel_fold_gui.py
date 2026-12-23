"""GUI tests of the foldable left file panel (WI-0325 ported, WI-0673; real ``MainWindow``, Xvfb, BRKRAW_VIEWER_SMOKE=1)."""
from __future__ import annotations

import time

import _tkinter
import nibabel as nib
import numpy as np
import pytest

from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

PUMP_LIMIT_S = 5.0
MAX_PASSES = 40  # <Configure> events of the left pane and the tabs per fold or unfold


def _tree(tmp_path):
    arr = np.arange(4 * 4 * 4, dtype=np.float32).reshape(4, 4, 4)
    nib.save(nib.Nifti1Image(arr, np.diag([2.0, 2.0, 2.0, 1.0])), str(tmp_path / "a.nii"))
    return tmp_path


def _settle(gui):
    for _ in range(4):
        gui.root.update_idletasks()
        gui.root.update()


def _pump(root, limit: float = PUMP_LIMIT_S) -> None:
    end = time.monotonic() + limit
    while root.tk.dooneevent(_tkinter.DONT_WAIT):
        if time.monotonic() > end:
            pytest.fail("the layout did not settle: events are still handled after %.0f s" % limit)


def _no_empty_column(win) -> None:
    tree = win.sidebar.tree
    assert tree.winfo_ismapped()
    shown = win.sidebar._column_sum()
    assert shown + win.sidebar._border >= int(tree.winfo_width()) - 2, (shown, tree.winfo_width())


def test_strip_sits_on_the_inner_edge_full_height(gui):
    win = gui.win
    _settle(gui)
    strip = win._left_handle
    assert strip.winfo_ismapped()
    assert strip.winfo_rootx() >= win.sidebar.winfo_rootx() + win.sidebar.winfo_width() - 2
    assert strip.winfo_rootx() + strip.winfo_width() <= win.tabs.winfo_rootx() + 4
    assert abs(strip.winfo_height() - win._left.winfo_height()) <= 2
    assert str(strip.cget("text")) == "\u25c2"
    win.set_left_panel_open(False)
    _settle(gui)
    assert str(strip.cget("text")) == "\u25b8"


def test_navigator_is_visible_and_wide_at_launch(gui, tmp_path):
    gui.ctrl.open_nifti_folder(_tree(tmp_path))
    _settle(gui)
    nav = gui.win.nifti_nav
    assert nav.winfo_ismapped() and nav.winfo_width() > 150


def test_fold_and_unfold_nifti_navigator(gui, tmp_path):
    gui.ctrl.open_nifti_folder(_tree(tmp_path))
    _settle(gui)
    win = gui.win
    nav = win.nifti_nav
    tabs_w, left_w = win.tabs.winfo_width(), win._paned.sashpos(0)
    win.toggle_left_panel()
    _settle(gui)
    assert not win.left_panel_open() and not nav.winfo_ismapped()
    assert win.tabs.winfo_width() > tabs_w
    win.toggle_left_panel()
    _settle(gui)
    assert nav.winfo_ismapped() and abs(win._paned.sashpos(0) - left_w) <= 2


def test_opening_data_while_folded_unfolds(gui, tmp_path):
    win = gui.win
    _settle(gui)
    win.set_left_panel_open(False)
    _settle(gui)
    assert not win.sidebar.winfo_ismapped()
    gui.ctrl.open_nifti_folder(_tree(tmp_path))
    _settle(gui)
    assert win.left_panel_open() and win.nifti_nav.winfo_ismapped()


def test_study_mode_scan_tree_folds_and_unfolds(gui):
    win = gui.win
    _settle(gui)
    assert win.sidebar.winfo_ismapped() and win.sidebar.winfo_width() > 150
    left_w = win._paned.sashpos(0)
    tabs_w = win.tabs.winfo_width()
    win.set_left_panel_open(False)
    _settle(gui)
    assert not win.sidebar.winfo_ismapped()
    assert win.tabs.winfo_width() > tabs_w + 100  # the tabs get the room
    assert win._paned.sashpos(0) <= win._handle_width() + 4  # only the strip is left
    win.set_left_panel_open(True)
    _settle(gui)
    assert win.sidebar.winfo_ismapped() and abs(win._paned.sashpos(0) - left_w) <= 2
    assert abs(win.tabs.winfo_width() - tabs_w) <= 4


def _list_pane_width(win) -> int:
    return int(win.sidebar.winfo_width())


def test_first_start_shows_all_default_columns_without_scroll_bar(gui, monkeypatch):
    win = gui.win
    saved = []
    monkeypatch.setattr(gui.ctrl, "on_scan_list_prefs_change", lambda prefs: saved.append(dict(prefs)))
    _settle(gui)
    tree = win.sidebar.tree
    assert "reco" in win.sidebar.shown_columns()
    shown = win.sidebar._column_sum() + win.sidebar._border
    assert int(tree.winfo_width()) >= shown - 2, (tree.winfo_width(), shown)
    assert not win.sidebar._sb_x.winfo_ismapped()
    assert win._left_width is None  # nobody chose a width
    win.set_left_panel_open(False)
    win.set_left_panel_open(True)
    assert all("sidebar_width" not in p for p in saved), saved  # a default is not written as a choice


def test_saved_width_is_the_panel_without_the_strip(gui, monkeypatch):
    win = gui.win
    saved = []
    monkeypatch.setattr(gui.ctrl, "on_scan_list_prefs_change", lambda prefs: saved.append(dict(prefs)))
    _settle(gui)
    width = 420
    win._paned.sashpos(0, width + win._handle_width())  # a drag
    win._save_sidebar_width()
    _settle(gui)
    assert saved[-1]["sidebar_width"] == width
    assert win.sidebar_width() == width
    assert abs(win._left.winfo_width() - (width + win._handle_width())) <= 2
    win.set_left_panel_open(False)
    _settle(gui)
    assert saved[-1]["sidebar_open"] is False and saved[-1]["sidebar_width"] == width
    win.set_left_panel_open(True)
    _settle(gui)
    assert abs(win.sidebar_width() - width) <= 2
    # the next start reads the saved values back
    win.set_left_panel_open(False)
    prefs = dict(saved[-1])
    monkeypatch.setattr(gui.ctrl, "scan_list_prefs", lambda: dict(prefs))
    win._left_open, win._left_width = True, None
    win._left_applied = False
    win._restore_sidebar_width()
    _settle(gui)
    assert not win.left_panel_open() and win._left_width == width
    assert not win.sidebar.winfo_ismapped()
    prefs.pop("sidebar_open")  # default: open
    win._left_open = False
    win._restore_sidebar_width()
    _settle(gui)
    assert win.left_panel_open() and win.sidebar.winfo_ismapped()
    assert abs(win.sidebar_width() - width) <= 2
    assert abs(win.sidebar.winfo_width() - width) <= 4


def test_dragging_a_folded_panel_does_nothing(gui):
    win = gui.win
    _settle(gui)
    win.set_left_panel_open(False)
    _settle(gui)
    win._paned.sashpos(0, 300)  # a drag
    win._save_sidebar_width()
    _settle(gui)
    assert win._paned.sashpos(0) <= win._handle_width() + 4
    assert not win.left_panel_open()


def test_scan_list_has_no_empty_column_after_fold_and_unfold(gui):
    win = gui.win
    _settle(gui)
    _no_empty_column(win)
    for width in (1100, 1500, 1280):
        win.set_left_panel_open(False)
        _settle(gui)
        gui.root.geometry("%dx900" % width)
        _settle(gui)
        win.set_left_panel_open(True)
        _settle(gui)
        _no_empty_column(win)


def test_fold_ends_after_a_bounded_number_of_layout_passes(gui):
    win = gui.win
    _settle(gui)
    count = []
    sash = []
    win._left.bind("<Configure>", lambda e: count.append(1), add="+")
    win.tabs.bind("<Configure>", lambda e: count.append(1), add="+")
    original = win._paned.sashpos

    def counted(*a):
        if a:
            sash.append(1)
        return original(*a)

    win._paned.sashpos = counted  # type: ignore[method-assign]
    for is_open in (False, True, False, True):
        del count[:], sash[:]
        win.set_left_panel_open(is_open)
        _pump(gui.root)
        assert len(count) <= MAX_PASSES, len(count)
        assert len(sash) <= 6, len(sash)
    del count[:], sash[:]
    _pump(gui.root)
    assert not count  # nothing keeps relaying out once settled
