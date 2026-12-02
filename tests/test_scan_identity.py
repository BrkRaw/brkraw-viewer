"""viewer_api.scan_identity(): dataset path, scan/reco and the reco's UIDs (spec fmri-cache-brkraw, item A)."""
from __future__ import annotations

from types import SimpleNamespace

from test_hook_frames import env  # noqa: F401  (fixture: controller on a 4D phantom)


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


def test_external_image(env):
    env._external_name = "demo"
    assert env.viewer_api.scan_identity() == {"external": "demo", "path": None}
    env._external_path = "/x/y.nii"
    assert env.viewer_api.scan_identity() == {"external": "demo", "path": "/x/y.nii"}
