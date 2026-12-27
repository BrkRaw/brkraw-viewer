"""The tabs Scans and NIfTI, controller side: NIfTI files beside an open scan (no Tk window)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.ui.windows import unsaved_labels
from test_layer_safety import _nifti, _oblique, _painted
from test_roi_timecourse import env  # noqa: F401  (controller on a 4D phantom)


@pytest.fixture
def ctrl(env, monkeypatch):
    _oblique(env, monkeypatch)
    monkeypatch.setattr(env.dataset, "reco_entries", lambda sid: [(1, "")])
    env.on_viewer_space_change("scanner")
    return env


@pytest.fixture
def files(tmp_path):
    folder = tmp_path / "nii"
    folder.mkdir()
    for name in ("a.nii.gz", "b.nii.gz"):
        _nifti(folder / name, np.ones((5, 5, 3), np.float32), np.eye(4))
    return folder


def _answer(monkeypatch, answer):
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: asked.append(names) or answer)
    return asked


def _view_of(c):
    st = c.state
    return (st.dataset.path, st.dataset.selected_scan_id, st.dataset.selected_reco_id, st.viewer.space,
            tuple(c._layers.ids()), c._external_name)


def test_opening_a_folder_or_file_beside_a_scan_changes_nothing_shown_and_asks_nothing(ctrl, files):
    _painted(ctrl)
    before, volume = _view_of(ctrl), ctrl._viewer_volume
    ctrl.open_nifti_folder(files)  # the dialog blocker would raise on a question
    ctrl.open_nifti_file(files / "a.nii.gz")
    assert _view_of(ctrl) == before and ctrl._viewer_volume is volume
    assert ctrl.nifti_mode and not ctrl.nifti_click_opens()


def test_without_a_dataset_a_file_is_shown_at_once(ctrl, files):
    ctrl.state.dataset.path = None
    ctrl.state.dataset.selected_scan_id = ctrl.state.dataset.selected_reco_id = None
    ctrl.open_nifti_file(files / "a.nii.gz")
    assert ctrl.external_mode and ctrl.nifti_click_opens()
    assert ctrl.close_nifti_folder() and not ctrl.external_mode and ctrl._viewer_volume is None


def test_show_as_image_keeps_the_dataset_and_selecting_the_scan_brings_it_back(ctrl, files):
    path, shape = ctrl.state.dataset.path, ctrl._viewer_volume.shape
    ctrl.open_nifti_folder(files)
    ctrl.nifti_show(files / "a.nii.gz")
    assert ctrl.external_mode and ctrl.state.dataset.path == path
    assert ctrl.state.dataset.selected_scan_id is None and ctrl.nifti_click_opens()
    ctrl.nifti_show(files / "b.nii.gz")
    assert ctrl._scan_behind["scan"] == 1
    ctrl.action_select_scan(1)
    assert not ctrl.external_mode and ctrl.state.dataset.selected_scan_id == 1
    assert ctrl._viewer_volume.shape == shape and ctrl.state.viewer.space == "scanner"
    assert not ctrl.space_locked() and ctrl.nifti_mode


def test_show_as_image_keeps_layers_roi_and_underlay_of_the_scan_without_a_question(ctrl, files):
    grid = ctrl._display_grid()
    painted = _painted(ctrl)
    ctrl.set_roi("rect", (0, 2, 0, 1))
    ctrl._ul_choice = (2, 1)  # another scan as the underlay: the Space stays scanner
    ctrl._install_underlay(np.full(grid.shape, 5.0, np.float32), grid.affine)

    def on_scan():
        return (_view_of(ctrl), tuple(ctrl._rois), ctrl._ul_choice, ctrl._underlay is not None)

    before = on_scan()
    assert painted in ctrl._layers.ids() and before[1] and before[2] == (2, 1) and before[3]
    ctrl.open_nifti_folder(files)
    ctrl.nifti_show(files / "a.nii.gz")  # the dialog blocker would raise on a question
    assert ctrl.external_mode and painted not in ctrl._layers.ids() and not ctrl._rois
    assert ctrl._ul_choice is None and ctrl._underlay is None

    ctrl.action_select_scan(1)
    assert on_scan() == before and ctrl._layer_data[painted].any() and painted in ctrl._layer_dirty


@pytest.mark.parametrize("answer", ["cancel", "discard"])
def test_leaving_a_shown_file_asks_about_labels_painted_on_it(ctrl, files, monkeypatch, answer):
    ctrl.open_nifti_folder(files)
    ctrl.nifti_show(files / "a.nii.gz")
    lid = _painted(ctrl)
    asked = _answer(monkeypatch, answer)
    ctrl.action_select_scan(1)
    assert asked == [["painted"]]
    assert ctrl.external_mode == (answer == "cancel")
    assert (lid in ctrl._layers.ids()) == (answer == "cancel")


@pytest.mark.parametrize("answer", ["cancel", "discard"])
def test_closing_the_folder_of_the_shown_file_asks_once_and_brings_the_scan_back(ctrl, files, monkeypatch, answer):
    ctrl.open_nifti_folder(files)
    ctrl.nifti_show(files / "a.nii.gz")
    _painted(ctrl)
    asked = _answer(monkeypatch, answer)
    assert ctrl.close_nifti_folder() is (answer == "discard")
    assert asked == [["painted"]]
    assert ctrl.external_mode == ctrl.nifti_mode == (answer == "cancel")
    if answer == "discard":
        assert ctrl.state.dataset.selected_scan_id == 1 and ctrl._viewer_volume is not None


def test_closing_the_folder_while_the_scan_is_shown_leaves_it(ctrl, files):
    _painted(ctrl)
    ctrl.open_nifti_folder(files)
    before = _view_of(ctrl)
    assert ctrl.close_nifti_folder()
    assert _view_of(ctrl) == before and not ctrl.nifti_mode


def test_closing_or_opening_a_dataset_keeps_the_folder(ctrl, files, monkeypatch, tmp_path):
    ctrl.open_nifti_folder(files)
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.action_close_dataset()
    assert ctrl.external_mode and ctrl.nifti_mode and ctrl.state.dataset.path is None
    monkeypatch.setattr(ctrl.dataset, "open_dataset", lambda p: SimpleNamespace(path=p))
    assert ctrl.action_open_dataset(tmp_path / "other")
    assert not ctrl.external_mode and ctrl.nifti_mode and ctrl._scan_behind is None


def test_a_label_from_the_tab_lies_on_the_scan_and_the_layers_stay(ctrl, files):
    lid = _painted(ctrl)
    ctrl.open_nifti_folder(files)
    ctrl.on_nifti_add_label(str(files / "a.nii.gz"))
    assert ctrl.state.viewer.space == "subject_ras" and not ctrl.external_mode
    assert lid in ctrl._layers.ids() and len(ctrl._layers.ids()) == 3


def test_menu_entries_say_why_they_cannot_work(ctrl, files, tmp_path):
    assert ctrl.nifti_menu_reasons(str(files / "a.nii.gz")) == [None] * 4
    (tmp_path / "bad.nii").write_bytes(b"zz")
    assert ctrl.nifti_menu_reasons(str(tmp_path / "bad.nii")) == ["cannot be read"] * 4
    ctrl.nifti_show(files / "a.nii.gz")
    assert ctrl.nifti_menu_reasons(str(files / "a.nii.gz"))[0] == "already shown"
    ctrl.close_external()
    ctrl._clear_viewer_volume()
    assert ctrl.nifti_menu_reasons(str(files / "b.nii.gz"))[1:] == ["no image shown"] * 3
