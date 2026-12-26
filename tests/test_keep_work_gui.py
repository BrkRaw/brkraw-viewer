"""What waits stays visible to the user, in a real window (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.bootstrap import MIN_HEIGHT, MIN_WIDTH

from test_layer_safety import _nifti
from test_paint_tool_gui import gui  # noqa: F401  (window on a 4D phantom)

LONG = "sub-01_task-rest_run-01_desc-preprocessed_space-template_bold.nii.gz"


def _settle(gui):
    for _ in range(3):
        gui.root.update()


@pytest.fixture
def shown(gui, monkeypatch, tmp_path):
    """A ROI on scan 1, then a NIfTI file shown over it, the tab NIfTI open."""
    ctrl = gui.ctrl
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "")])
    folder = tmp_path / "nii"
    folder.mkdir()
    for name in ("a.nii.gz", LONG):
        _nifti(folder / name, np.ones((16, 16, 4), np.float32), np.eye(4))
    ctrl.set_roi("rect", (1, 4, 1, 4))
    ctrl.open_nifti_folder(folder)
    _settle(gui)
    assert not gui.win.nifti_nav.back_button.winfo_ismapped()  # nothing waits yet
    assert gui.win.nifti_nav.back_button.winfo_manager() == ""  # and no space is kept for it
    ctrl.nifti_show(folder / "a.nii.gz")
    _settle(gui)
    return SimpleNamespace(gui=gui, ctrl=ctrl, nav=gui.win.nifti_nav, folder=folder)


def _inside(widget, root):
    assert widget.winfo_ismapped()
    assert widget.winfo_height() >= widget.winfo_reqheight()
    assert widget.winfo_rooty() + widget.winfo_height() <= root.winfo_rooty() + root.winfo_height()


def test_the_button_back_to_the_scan_brings_everything_back(shown):
    button = shown.nav.back_button
    assert button.winfo_ismapped() and button.cget("text") == "Back to scan 1"
    assert "scan 1" in shown.nav.back_tip.text
    assert shown.gui.box.empty_label.cget("text") == "1 ROI waits on scan 1"
    assert shown.gui.right.timecourse.roi_keys() == []  # no plot of a waiting ROI
    button.invoke()
    _settle(shown.gui)
    assert not shown.ctrl.external_mode and not button.winfo_ismapped()
    assert [r["id"] for r in shown.ctrl.rois()] == ["R1"] and shown.gui.right.timecourse.roi_keys() == ["R1"]
    assert shown.gui.box.empty_label.cget("text") == "No ROIs yet"
    assert shown.gui.box.waiting_label.winfo_manager() == ""


def test_nothing_is_cut_at_the_smallest_window(shown):
    gui = shown.gui
    gui.root.geometry(f"{MIN_WIDTH}x{MIN_HEIGHT}+0+0")
    _settle(gui)
    _inside(shown.nav.back_button, gui.root)
    shown.ctrl.set_roi("rect", (1, 4, 1, 4))  # a list with a row, and a ROI that waits
    _settle(gui)
    box, line = gui.box, gui.box.waiting_label
    assert line.cget("text") == "1 ROI waits on scan 1"
    canvas = gui.win.tabs.get_tab("Viewer")._tab_instance.top._canvas  # the side panel scrolls: the ROI card may lie below the fold
    canvas.yview_moveto(1.0)
    _settle(gui)
    assert line.winfo_ismapped()
    assert line.winfo_height() >= line.winfo_reqheight() and line.winfo_width() >= line.winfo_reqwidth()
    for start, size in (("winfo_rootx", "winfo_width"), ("winfo_rooty", "winfo_height")):
        low = getattr(canvas, start)()
        first = getattr(line, start)()
        assert low <= first and first + getattr(line, size)() <= low + getattr(canvas, size)()
    with_line = box.winfo_reqheight()
    box.set_roi_waiting("")
    _settle(gui)
    assert not line.winfo_ismapped() and with_line <= box.winfo_reqheight()


def test_a_cut_name_of_the_nifti_list_has_its_full_name_as_tooltip(shown):
    nav = shown.nav
    nav.tree.column("#0", width=80, stretch=False)
    _settle(shown.gui)

    def tip(name):
        x, y, _w, h = nav.tree.bbox(nav.iid_of(str(shown.folder / name)), "#0")
        return nav.tooltip_at(x + 4, y + h // 2)

    assert tip(LONG) == LONG
    nav.tree.column("#0", width=900)
    _settle(shown.gui)
    assert tip(LONG) == "" and tip("a.nii.gz") == ""
