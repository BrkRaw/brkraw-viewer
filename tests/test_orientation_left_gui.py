"""The Orientation section at the top of the left panel (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

from test_layers_box_gui import _walk
from test_nifti_navigator_gui import _tree
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _header(section) -> str:
    return str(section.section.header.cget("text"))


def _bottom(widget) -> int:
    return widget.winfo_rooty() + widget.winfo_height()


def test_above_the_list_folded_and_gone_from_the_side_panel(gui):  # noqa: F811
    _settle(gui)
    win, orient = gui.win, gui.win.orientation
    assert "Orientation" not in win.tabs.get_tab("Viewer")._tab_instance.top.sections
    assert orient.master is win._left and not orient.expanded and orient.winfo_ismapped()
    assert _bottom(orient) <= win.sidebar.winfo_rooty()
    children = win._left.winfo_children()
    assert children.index(orient) < children.index(win.sidebar)  # Tab order as on the screen


def test_header_shows_the_setting_while_folded(gui):  # noqa: F811
    orient = gui.win.orientation
    assert _header(orient).endswith("Orientation: scanner")
    gui.ctrl.on_viewer_flip_change("x", True)
    orient.set_flip_values(True, False, False)
    assert _header(orient).endswith("Orientation: scanner, flip X")
    orient.set_expanded(True)
    assert _header(orient).endswith("Orientation")


def test_open_it_fits_the_left_panel_and_the_list_gives_the_height(gui):  # noqa: F811
    _settle(gui)
    win, orient = gui.win, gui.win.orientation
    width, wanted = win.sidebar_width(), win._left.winfo_reqwidth()
    list_height = win.sidebar.tree.winfo_height()
    orient.set_expanded(True)
    _settle(gui)
    assert win.sidebar_width() == width and win._left.winfo_reqwidth() == wanted
    right = orient.winfo_rootx() + orient.winfo_width()
    for widget in (*orient._space_radios.values(), orient._reset_button, orient._pose_secondary_combo,
                   orient._subject_type_combo, *orient._flip_checks):
        assert widget.winfo_ismapped()
        assert widget.winfo_rootx() + widget.winfo_width() <= right, widget
        assert _bottom(widget) <= _bottom(orient), widget
    assert win.sidebar.tree.winfo_height() < list_height
    assert win.sidebar.status_panel.winfo_ismapped()
    assert _bottom(win.sidebar.status_panel) <= _bottom(win._left)


def test_rows_wrap_in_a_narrow_panel(gui):  # noqa: F811
    win, orient = gui.win, gui.win.orientation
    orient.set_expanded(True)
    gui.ctrl.on_viewer_flip_change("x", True)
    orient.set_flip_values(True, True, True)
    win._left_width = win._LEFT_MIN
    win._apply_left_width()
    _settle(gui)
    left, right = orient.winfo_rootx(), orient.winfo_rootx() + orient.winfo_width()
    kinds = ("TLabel", "TRadiobutton", "TCombobox", "TCheckbutton", "TButton")
    widgets = [w for w in _walk(orient.frame) if w.winfo_class() in kinds]
    assert len(widgets) == 15  # 4 names, 3 space buttons, 3 lists, 3 flips, RESET, Reorient...
    for widget in widgets:
        assert widget.winfo_ismapped(), widget
        assert widget.winfo_width() >= widget.winfo_reqwidth(), widget  # no text cut
        assert widget.winfo_rootx() >= left and widget.winfo_rootx() + widget.winfo_width() <= right, widget
        assert widget.winfo_height() >= widget.winfo_reqheight() and _bottom(widget) <= _bottom(orient), widget
    assert orient.section.header.winfo_rootx() + orient.section.header.winfo_width() <= right
    for name, control in orient._rows_of:  # each name stands above its controls
        assert _bottom(name) <= control.winfo_rooty(), name


def test_folding_the_left_panel_hides_it_with_the_list(gui):  # noqa: F811
    gui.win.set_left_panel_open(False, save=False)
    _settle(gui)
    assert not gui.win.orientation.winfo_ismapped() and not gui.win.sidebar.winfo_ismapped()
    gui.win.set_left_panel_open(True, save=False)
    _settle(gui)
    assert gui.win.orientation.winfo_ismapped() and gui.win.sidebar.winfo_ismapped()


def test_with_a_nifti_file_it_stays_above_the_navigator_and_locks(gui, tmp_path):  # noqa: F811
    win, orient = gui.win, gui.win.orientation
    _tree(tmp_path)
    gui.ctrl.open_nifti_folder(tmp_path)
    orient.set_expanded(True)
    _settle(gui)
    nav = win.nifti_nav
    assert nav is not None and orient.winfo_ismapped() and _bottom(orient) <= nav.winfo_rooty()
    gui.ctrl.on_nifti_select(str(tmp_path / "top.nii"))  # "Show as image" over the scan
    _settle(gui)
    assert str(orient._space_radios["raw"].cget("state")) == "disabled" and orient.space_lock_tip
    gui.ctrl.close_external()
    gui.ctrl.close_nifti_folder()
    _settle(gui)
    assert _bottom(orient) <= win.sidebar.winfo_rooty()


def test_state_is_saved_with_the_look(gui, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    orient = gui.win.orientation
    orient.set_expanded(True)
    assert gui.ctrl.capture_look()["side_panel"]["sections"]["Orientation"] is True
    gui.ctrl.save_viewer_preset("o")
    orient.set_expanded(False)
    assert gui.ctrl.apply_viewer_preset("o")
    assert orient.expanded


def test_header_names_a_pose_chosen_by_hand(gui):  # noqa: F811
    orient = gui.win.orientation
    orient.set_by_hand("Head Prone")
    assert _header(orient).endswith("Orientation: scanner, Head Prone by hand")
    orient.set_flip_values(True, False, False)
    assert _header(orient).endswith("Orientation: scanner, Head Prone by hand, flip X")
    _settle(gui)
    header = orient.section.header
    assert header.winfo_reqwidth() <= orient.winfo_width()  # it wraps, nothing is cut
    assert header.winfo_reqheight() <= header.winfo_height()  # the second line is seen whole
    orient.set_by_hand("")
    assert _header(orient).endswith("Orientation: scanner, flip X")
