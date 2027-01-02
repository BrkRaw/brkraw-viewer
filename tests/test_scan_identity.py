"""viewer_api.scan_identity(): dataset path, scan/reco and the reco's UIDs (spec fmri-cache-brkraw, item A)."""
from __future__ import annotations

from types import SimpleNamespace

import nibabel as nib
import numpy as np

from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)


def _with_visu(env, params):
    reco = SimpleNamespace(file_visu_pars=params)
    scan = SimpleNamespace(avail={1: reco})
    env.dataset.get_scan = lambda sid: scan


def test_identity_of_shown_scan(env):
    _with_visu(env, {"VisuUid": "1.2.3", "VisuStudyUid": "4.5.6"})
    got = env.viewer_api.scan_identity()
    assert got == {
        "dataset_path": str(env.state.dataset.path),
        "scan_id": 1,
        "reco_id": 1,
        "visu_uid": "1.2.3",
        "study_uid": "4.5.6",
    }


def test_missing_uids_are_none(env):
    _with_visu(env, {})
    got = env.viewer_api.scan_identity()
    assert got["visu_uid"] is None and got["study_uid"] is None
    assert got["scan_id"] == 1 and got["reco_id"] == 1


def test_none_without_scan(env):
    env.state.dataset.selected_scan_id = None
    assert env.viewer_api.scan_identity() is None


def _nifti(folder, name):
    path = folder / name
    nib.save(nib.Nifti1Image(np.arange(96, dtype=np.float32).reshape(6, 4, 4), np.eye(4)), str(path))
    return path


def _identity(path):
    return {"external": path.name, "path": str(path)}


def test_array_has_no_path_also_after_a_file(env, tmp_path):
    first = _nifti(tmp_path, "a.nii.gz")
    env.nifti_show(first)
    assert env.viewer_api.scan_identity() == _identity(first)
    env.viewer_api.open_external(np.zeros((4, 4, 4)), np.eye(4), name="demo")
    assert env.viewer_api.scan_identity() == {"external": "demo", "path": None}


def test_open_file_and_folder_give_the_path_then_none_after_close(env, tmp_path):
    first, second = _nifti(tmp_path, "a.nii"), _nifti(tmp_path, "b.nii.gz")
    env.action_close_dataset()  # with no dataset open, the selected file is shown at once
    env.open_nifti_file(first)
    assert env.viewer_api.scan_identity() == _identity(first)
    env.open_nifti_folder(tmp_path, select=second)
    assert env.viewer_api.scan_identity() == _identity(second)
    env.viewer_api.close_external()
    assert env.viewer_api.scan_identity() is None


def test_second_file_then_the_scan_again_after_close(env, tmp_path, monkeypatch):
    monkeypatch.setattr(env.dataset, "reco_entries", lambda sid: [(1, "001")])
    scan = env.viewer_api.scan_identity()
    assert scan["scan_id"] == 1
    first, second = _nifti(tmp_path, "a.nii"), _nifti(tmp_path, "b.nii")
    env.nifti_show(first)  # "Show as image" and a click in the NIfTI list
    env.nifti_show(second)
    assert env.viewer_api.scan_identity() == _identity(second)
    env.viewer_api.close_external()
    assert env.viewer_api.scan_identity() == scan


def test_path_is_there_when_the_image_change_is_told(env, tmp_path):
    first, second = _nifti(tmp_path, "a.nii"), _nifti(tmp_path, "b.nii")
    seen = []
    for event in ("viewer_ready", "external_opened"):
        env.viewer_api.events.subscribe(event, lambda **kw: seen.append(env.viewer_api.scan_identity()))
    env.nifti_show(first)
    env.nifti_show(second)
    assert seen == [_identity(first)] * 2 + [_identity(second)] * 2
