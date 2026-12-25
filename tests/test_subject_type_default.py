"""A scan without a recorded subject type is taken as brkraw's default (no window, synthetic study)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from brkraw import api as brkapi

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import viewer_config
from brkraw_viewer.app.workers.convert_worker import _resolve_affine_for_space
from synth_study import make_study

_TYPE = "##$VisuSubjectType=Quadruped\n"
_POSE = "##$VisuSubjectPosition=Head_Supine\n"


@pytest.fixture
def open_scan(monkeypatch, tmp_path):
    """``open_scan(subject_type, pose)``: a controller with one scan selected; None records nothing."""
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: viewer_config.default_viewer_config())
    monkeypatch.setattr(viewer_module.Path, "home", classmethod(lambda cls: tmp_path))

    def _open(subject_type, pose="Head_Supine"):
        root = make_study(tmp_path / "study", {1: ("FLASH", 1)})
        visu = root / "1" / "pdata" / "1" / "visu_pars"
        text = visu.read_text(encoding="utf-8")
        assert _TYPE in text and _POSE in text
        text = text.replace(_TYPE, "" if subject_type is None else _TYPE.replace("Quadruped", subject_type))
        text = text.replace(_POSE, "" if pose is None else _POSE.replace("Head_Supine", pose))
        visu.write_text(text, encoding="utf-8")
        ctrl = ViewerController()
        ctrl._worker = SimpleNamespace(submit=lambda req: None, log_queue=None)
        ctrl._view = MagicMock(name="view")
        ctrl.dataset.open_dataset(root)
        ctrl.state.dataset.path = root
        ctrl.state.dataset.selected_scan_id = 1
        ctrl.state.dataset.selected_reco_id = 1
        ctrl._apply_subject_defaults_from_reco()
        return ctrl

    return _open


def test_no_recorded_type_gives_brkraws_default(open_scan):
    ctrl = open_scan(None)
    assert brkapi.DEFAULT_SUBJECT_TYPE == "Quadruped"
    assert ctrl.state.viewer.subject_type == "Quadruped"
    assert ctrl.state.viewer.subject_pose == "Head_Supine"
    ctrl._view.set_viewer_subject_values.assert_called_once_with("Quadruped", "Head", "Supine")


def test_a_recorded_type_is_kept(open_scan):
    ctrl = open_scan("Biped")
    assert ctrl.state.viewer.subject_type == "Biped"
    ctrl._view.set_viewer_subject_values.assert_called_once_with("Biped", "Head", "Supine")


def test_no_recorded_pose_is_head_supine(open_scan):
    ctrl = open_scan("Biped", pose=None)
    assert ctrl.state.viewer.subject_pose == "Head_Supine"


@pytest.mark.parametrize("pose", ["Head_Supine", "Head_Prone"])
def test_shown_subject_ras_affine_is_brkraws_own(open_scan, pose):
    ctrl = open_scan(None, pose=pose)
    st = ctrl.state.viewer
    assert st.subject_pose == pose
    scan = ctrl.dataset.get_scan(1)
    shown = _resolve_affine_for_space(
        scan,
        reco_id=1,
        space="subject_ras",
        subject_type=st.subject_type,
        subject_pose=st.subject_pose,
        flip_x=False,
        flip_y=False,
        flip_z=False,
        hook_args={},
    )
    own = scan.get_affine(1, space="subject_ras")
    assert shown is not None and own is not None
    np.testing.assert_allclose(shown, own)
