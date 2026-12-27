"""The tabs Scans and NIfTI in a real window (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb)."""
from __future__ import annotations

from types import SimpleNamespace

from brkraw_viewer.app.bootstrap import MIN_HEIGHT, MIN_WIDTH

from test_nifti_navigator_gui import _tree
from test_paint_tool_gui import gui  # noqa: F401  (window on a 4D phantom)


def _settle(gui):
    for _ in range(3):
        gui.root.update()


def _tab(gui, name):
    gui.win.list_tabs.select(gui.win._tab_pages[name])
    _settle(gui)


def test_changing_the_tab_changes_the_list_only(gui):
    win, ctrl = gui.win, gui.ctrl
    _settle(gui)
    assert [win.list_tabs.tab(t, "text") for t in win.list_tabs.tabs()] == ["Scans", "NIfTI"]
    volume = ctrl._viewer_volume
    rows = [win.sidebar.status_panel.value_of(n) for n in ("Image", "Matrix")]
    _tab(gui, "nifti")
    nav = win.nifti_nav
    assert nav.winfo_ismapped() and not win.sidebar.winfo_ismapped()
    assert ctrl._viewer_volume is volume and not ctrl.external_mode
    assert [nav.status_panel.value_of(n) for n in ("Image", "Matrix")] == rows
    assert not win.close_folder_button.winfo_ismapped()  # no folder yet
    _tab(gui, "scans")
    assert win.sidebar.winfo_ismapped() and not nav.winfo_ismapped()


def test_a_click_selects_a_double_click_shows_and_the_scan_row_brings_the_scan_back(gui, monkeypatch, tmp_path):
    win, ctrl = gui.win, gui.ctrl
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "")])
    win.set_scan_list([{"id": 1, "protocol": "epi"}])
    win.set_scan_selected(1)
    _tree(tmp_path)
    ctrl.open_nifti_folder(tmp_path)
    _settle(gui)
    nav = win.nifti_nav
    top = str(tmp_path / "top.nii")
    nav.tree.selection_set(nav.iid_of(top))
    _settle(gui)
    assert not ctrl.external_mode and nav.selected_path() == top
    x, y, _w, h = nav.tree.bbox(nav.iid_of(top))
    nav._on_double(SimpleNamespace(x=x + 4, y=y + h // 2))
    _settle(gui)
    assert ctrl.external_mode and win.sidebar.tree.selection() == ()
    nav.update_menu(top)
    assert nav.menu.entrycget(0, "label") == "Show as image (already shown)"
    assert str(nav.menu.entrycget(0, "state")) == "disabled"
    _tab(gui, "scans")
    assert ctrl.external_mode  # the tab alone brings nothing back
    win.sidebar.tree.selection_set("s1")  # the scan that was selected before
    _settle(gui)
    assert not ctrl.external_mode and ctrl.state.dataset.selected_scan_id == 1
    assert win.nifti_nav is nav


def test_a_click_on_a_row_already_selected_shows_it_once_no_scan_is_shown(gui, tmp_path):
    win, ctrl = gui.win, gui.ctrl
    _tree(tmp_path)
    top = str(tmp_path / "top.nii")
    ctrl.open_nifti_file(tmp_path / "top.nii")  # a scan is shown: selected, not shown
    _settle(gui)
    nav = win.nifti_nav
    assert not ctrl.external_mode and nav.selected_path() == top
    ctrl.state.dataset.path = None
    ctrl.state.dataset.selected_scan_id = None
    x, y, _w, h = nav.tree.bbox(nav.iid_of(top))
    for seq in ("<ButtonPress-1>", "<ButtonRelease-1>"):
        nav.tree.event_generate(seq, x=x + 4, y=y + h // 2)
    _settle(gui)
    assert ctrl.external_mode


def test_close_button_and_tabs_fit_at_the_smallest_size(gui, tmp_path):
    win, ctrl = gui.win, gui.ctrl
    gui.root.geometry(f"{max(gui.root.minsize()[0], MIN_WIDTH)}x{MIN_HEIGHT}")
    _tree(tmp_path)
    ctrl.open_nifti_folder(tmp_path)
    _settle(gui)
    button = win.close_folder_button
    assert button.winfo_ismapped() and win._close_folder_tip.text == "Close the NIfTI folder"
    right = win._left.winfo_rootx() + win._left.winfo_width()
    assert button.winfo_rootx() + button.winfo_width() <= right
    assert win.list_tabs.winfo_width() >= win.list_tabs.winfo_reqwidth()
    assert win.nifti_nav.status_panel.winfo_ismapped()
    win.set_left_panel_open(False)
    _settle(gui)
    assert not win.list_tabs.winfo_ismapped() and not win.nifti_nav.winfo_ismapped()
    win.set_left_panel_open(True)
    button.invoke()
    _settle(gui)
    assert win.nifti_nav is None and win.sidebar.winfo_ismapped() and not ctrl.nifti_mode


def test_the_space_stays_locked_while_a_nifti_layer_lies_on_the_scan(gui, monkeypatch, tmp_path):
    win, ctrl = gui.win, gui.ctrl
    radios = win.orientation._space_radios

    def states():
        return [str(radios[n].cget("state")) for n in ("raw", "scanner")]

    loads, take = [], ctrl._on_volume_result
    monkeypatch.setattr(ctrl, "_on_volume_result", lambda result: (loads.append(result), take(result)))
    ctrl.on_viewer_space_change("scanner")
    assert gui.pump(lambda: len(loads) == 1)
    _tree(tmp_path)
    ctrl.on_nifti_add_image(str(tmp_path / "top.nii"))  # waits for the scan in subject_ras
    assert gui.pump(lambda: len(loads) == 2 and len(ctrl._layers.ids()) == 2)
    _settle(gui)
    assert states() == ["disabled", "disabled"] and ctrl.state.viewer.space == "subject_ras"
    ctrl.on_viewer_frame_change(1, immediate=True)
    assert gui.pump(lambda: len(loads) == 3)
    _settle(gui)
    assert states() == ["disabled", "disabled"]
    ctrl.on_viewer_layer_delete(ctrl._layers.ids()[-1])
    _settle(gui)
    assert states() == ["normal", "normal"]
