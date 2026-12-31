"""A pose chosen by hand holds from scan to scan, and what lies on the scan goes with it (controller, no Tk).

The studies and the controller are those of tests/test_keep_store_rois.py; here every scan records
Head_Supine and the affine depends on the type, the pose and the flips. A "place" is the voxel of the shown
scan that a mark voxel of a layer lies on: it is the same before and after a change.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from brkraw import api as brkapi

from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest
from test_keep_store_rois import _document, _open, _poll, _work, make  # noqa: F401
from test_keep_work import _StudyScan
from test_layer_safety import AFFINES, _nifti
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)

SHIFT = {1: 0.0, 2: 0.0, 3: 7.0}
POSES = {
    None: np.eye(4),
    "Head_Supine": np.eye(4),
    "Head_Prone": np.diag([-1.0, 1.0, -1.0, 1.0]),
    "Foot_Supine": np.diag([-1.0, -1.0, 1.0, 1.0]),
}
MARK = (1, 2, 3)
CHANGES = ("pose", "reset", "flip")


def _posed(scan, *, space, subject_type=None, subject_pose=None, flip_x=False, flip_y=False, flip_z=False, **_kw):
    out = AFFINES[space].copy()
    out[0, 3] += SHIFT[scan.sid]
    if space == "subject_ras":
        out = POSES[subject_pose] @ out
    for axis, flip in enumerate((flip_x, flip_y, flip_z)):
        if flip:
            mirror = np.eye(4)
            mirror[axis, axis], mirror[axis, 3] = -1.0, 9.0
            out = mirror @ out
    return out


def _get_affine(scan, reco_id=None, *, space, override_subject_type=None, override_subject_pose=None, **flips):
    """``get_affine`` of a scan, of the same geometry as the resolver above."""
    return _posed(scan, space=space, subject_type=override_subject_type, subject_pose=override_subject_pose, **flips)


@pytest.fixture
def build(make, monkeypatch):  # noqa: F811
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", _posed)
    monkeypatch.setattr(_StudyScan, "get_affine", _get_affine, raising=False)
    monkeypatch.setattr(brkapi.affine_resolver, "get_subject_type_and_position",
                        lambda _visu: ("Quadruped", "Head_Supine"))

    def go(**kw):
        ctrl = make(**kw)
        inner = ctrl.dataset.get_scan

        def get_scan(sid):
            scan = inner(sid)
            scan.avail[1].visu_pars = SimpleNamespace(get=lambda *_a: None)
            return scan

        monkeypatch.setattr(ctrl.dataset, "get_scan", get_scan)
        ctrl.state.viewer.space = "subject_ras"
        ctrl.titles = []
        ctrl._view.set_viewer_pose_by_hand = ctrl.titles.append
        return ctrl

    return go


def _pose(ctrl):
    return ctrl.state.viewer.subject_type, ctrl.state.viewer.subject_pose


def _choose(ctrl, pose="Head_Prone"):
    ctrl.on_viewer_subject_change("Quadruped", *pose.split("_"))


def _change(ctrl, kind):
    if kind == "pose":
        _choose(ctrl)
    elif kind == "reset":
        ctrl.on_viewer_subject_reset()
    else:
        ctrl.on_viewer_flip_change("x", True)


def _start(build, tmp_path, kind):
    """A study ready for the change ``kind`` (RESET starts from a pose chosen by hand)."""
    ctrl = _open(build(), tmp_path)
    if kind == "reset":
        _choose(ctrl)
    return ctrl


def _hold(ctrl):
    """Requests wait from now on; returns them and the worker."""
    held, real = [], ctrl._worker.submit
    ctrl._worker.submit = held.append
    return held, real


def _matrix(layer):
    return np.eye(4) if layer.transform is None else np.asarray(layer.transform)


def _place(ctrl, lid):
    layer = ctrl._layers.get(lid)
    world = _matrix(layer) @ layer.affine @ np.array([*MARK, 1.0])
    return np.linalg.solve(np.asarray(ctrl._viewer_raw_affine, float), world)[:3]


def _turned_transform():
    out = np.eye(4)
    out[:3, 3] = (1.0, 2.0, 3.0)
    return out


def _layers(ctrl, tmp_path):
    """A painted label, an image with a transform, the image of scan 2 and a NIfTI file without a transform."""
    grid = ctrl._display_grid()
    painted = ctrl._add_array_layer(np.ones(grid.shape, np.uint8), grid.affine, name="painted", kind="label",
                                    editable=True)
    moved = ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="moved", kind="image")
    ctrl.set_layer_transform(moved, _turned_transform())
    before = set(ctrl._layers.ids())
    ctrl.add_scan_layer(2, 1)
    (scan,) = set(ctrl._layers.ids()) - before
    _nifti(tmp_path / "atlas.nii.gz", np.ones((10, 8, 4), np.int16), np.eye(4))
    atlas = ctrl.add_nifti_label_layer(tmp_path / "atlas.nii.gz")
    return {"painted": painted, "moved": moved, "scan": scan, "atlas": atlas}


def _facts(ctrl, ids):
    return {name: (ctrl._layers.get(lid).affine.copy(), _matrix(ctrl._layers.get(lid)).copy())
            for name, lid in ids.items()}


def _assert_followed(ctrl, ids, places, facts, raw_before):
    link = np.asarray(ctrl._viewer_raw_affine, float) @ np.linalg.inv(raw_before)
    assert not np.allclose(link, np.eye(4))
    for name in ("painted", "moved", "scan"):
        assert _place(ctrl, ids[name]) == pytest.approx(places[name]), name
    moved = ctrl._layers.get(ids["moved"])
    assert moved.affine == pytest.approx(facts["moved"][0])
    assert moved.transform == pytest.approx(link @ facts["moved"][1])
    atlas = ctrl._layers.get(ids["atlas"])
    assert atlas.affine == pytest.approx(facts["atlas"][0]) and atlas.transform is None


def _before(ctrl, ids):
    return {n: _place(ctrl, i) for n, i in ids.items()}, _facts(ctrl, ids), np.array(ctrl._viewer_raw_affine, float)


# ----- P1 to P3 -----


def test_the_pose_holds_for_every_scan_and_coming_back(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    assert _pose(ctrl) == ("Quadruped", "Head_Supine")
    _choose(ctrl)
    for scan in (2, 3, 1):
        ctrl.action_select_scan(scan)
        assert _pose(ctrl) == ("Quadruped", "Head_Prone")
        assert ctrl._viewer_raw_affine == pytest.approx(
            _posed(SimpleNamespace(sid=scan), space="subject_ras", subject_pose="Head_Prone"))
    _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    ctrl.action_select_scan(2)
    assert _pose(ctrl) == ("Quadruped", "Head_Prone") and ctrl.titles[-1] == "Head Prone"


def test_reset_ends_the_choice(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    ctrl.on_viewer_subject_reset()
    assert _pose(ctrl) == ("Quadruped", "Head_Supine") and ctrl._pose_hand is None and ctrl.titles[-1] == ""
    ctrl.action_select_scan(2)
    assert _pose(ctrl) == ("Quadruped", "Head_Supine")


@pytest.mark.parametrize("close", [True, False])
def test_another_study_starts_with_its_recorded_pose(build, tmp_path, close):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    if close:
        ctrl.action_close_dataset()
    _open(ctrl, tmp_path, "two")
    assert _pose(ctrl) == ("Quadruped", "Head_Supine") and ctrl._pose_hand is None


# ----- P4, P5 -----


@pytest.mark.parametrize("kind", CHANGES)
def test_what_lies_on_the_image_stays_on_it(build, tmp_path, kind):
    ctrl = _start(build, tmp_path, kind)
    ids = _layers(ctrl, tmp_path)
    before = _before(ctrl, ids)
    data = ctrl._layer_data[ids["painted"]].copy()
    _change(ctrl, kind)
    _assert_followed(ctrl, ids, *before)
    assert np.array_equal(ctrl._layer_data[ids["painted"]], data) and ctrl._layer_turn_from is None


@pytest.mark.parametrize("kind", CHANGES)
def test_a_label_file_loaded_on_the_scan_grid_goes_with_the_image(build, tmp_path, kind):
    ctrl = _start(build, tmp_path, kind)
    grid = ctrl._display_grid()
    _nifti(tmp_path / "labels.nii.gz", np.ones(grid.shape, np.int16), grid.affine)
    ids = {"loaded": ctrl.layers_api.load_overlay(tmp_path / "labels.nii.gz"),
           "placed": ctrl.add_nifti_label_layer(tmp_path / "labels.nii.gz")}  # the same file, as a NIfTI layer
    places, _facts_before, raw = _before(ctrl, ids)
    _change(ctrl, kind)
    assert not np.allclose(ctrl._viewer_raw_affine, raw)
    for name in ids:  # a NIfTI layer on the grid of the scan too (tests/test_file_layer_position.py)
        assert _place(ctrl, ids[name]) == pytest.approx(places[name]), name
        assert ctrl._layers.get(ids[name]).transform is None


@pytest.mark.parametrize("kind", CHANGES)
def test_nothing_moves_before_the_volume_is_there_also_with_two_changes(build, tmp_path, kind):
    ctrl = _start(build, tmp_path, kind)
    ids = _layers(ctrl, tmp_path)
    places, facts, raw = _before(ctrl, ids)
    held, real = _hold(ctrl)
    ctrl._pending_frame_requests = {ctrl._viewer_job_id: 0}  # an answer is on its way: a flip asks again
    _change(ctrl, kind)
    ctrl._render_viewer_views()
    for name, (affine, transform) in _facts(ctrl, ids).items():
        assert affine == pytest.approx(facts[name][0]) and transform == pytest.approx(facts[name][1]), name
    ctrl.on_viewer_flip_change("y", True)
    real([r for r in held if isinstance(r, LoadVolumeRequest)][-1])
    _assert_followed(ctrl, ids, places, facts, raw)


@pytest.mark.parametrize("kind", CHANGES)
def test_another_scan_before_the_volume_is_there(build, tmp_path, kind):
    ctrl = _start(build, tmp_path, kind)
    ids = _layers(ctrl, tmp_path)
    places, facts, raw = _before(ctrl, ids)
    held, real = _hold(ctrl)
    ctrl._pending_frame_requests = {ctrl._viewer_job_id: 0}
    _change(ctrl, kind)  # its load never ends (as one that fails)
    ctrl._worker.submit = real
    ctrl.action_select_scan(2)
    ctrl.action_select_scan(1)
    _assert_followed(ctrl, ids, places, facts, raw)


@pytest.mark.parametrize("kind", CHANGES)
def test_a_change_ends_the_registration_mode(build, tmp_path, kind):
    ctrl = _start(build, tmp_path, kind)
    ids = _layers(ctrl, tmp_path)
    places, facts, raw = _before(ctrl, ids)
    ctrl.enter_registration(ids["moved"])
    ctrl.set_layer_transform(ids["moved"], np.eye(4))  # not applied
    _change(ctrl, kind)
    assert ctrl.registration_layer() is None
    _assert_followed(ctrl, ids, places, facts, raw)


# ----- P9 -----


def test_the_zero_point_stays_at_its_voxel_after_a_pose_change(build, tmp_path, monkeypatch):
    monkeypatch.setattr(_StudyScan, "get_affine", lambda self, reco_id=None, *, space, **_kw:
                        _posed(self, space=space), raising=False)  # the scanner frame the point is stored in
    ctrl = _open(build(), tmp_path)
    ctrl.state.viewer.x_index, ctrl.state.viewer.y_index, ctrl.state.viewer.z_index = 1, 2, 2
    ctrl.on_viewer_mosaic_center_set()

    def under_zero():
        world = np.array([*ctrl.viewer_api.view.center, 1.0])
        return world[:3], np.linalg.solve(np.asarray(ctrl._viewer_raw_affine, float), world)[:3]

    world, voxel = under_zero()
    _choose(ctrl)
    moved_world, moved_voxel = under_zero()
    assert not np.allclose(moved_world, world)
    assert moved_voxel == pytest.approx(voxel)


# ----- P6 to P8 -----


def test_a_pose_alone_is_kept_and_comes_back_for_all_scans(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    _poll(ctrl)
    ctrl.action_close_dataset()
    shown = _document(tmp_path)["shown"]
    assert (shown["subject_type"], shown["subject_pose"], shown["by_hand"]) == ("Quadruped", "Head_Prone", True)
    again = _open(build(), tmp_path)
    assert _pose(again) == ("Quadruped", "Head_Prone") and again.titles[-1] == "Head Prone"
    note = again._view.bar[0]
    assert note.startswith("Restored work of ") and note.endswith(": the pose Quadruped, Head Prone")
    again.action_select_scan(2)
    assert _pose(again) == ("Quadruped", "Head_Prone")
    # a pose alone is nothing to set aside: no empty state is made, and it is still there
    assert not again.on_start_fresh() and not again.on_start_fresh()
    assert again._keep.store.shelved_names() == [] and again._view.bar[1] == "Nothing to set aside"
    assert _pose(again) == ("Quadruped", "Head_Prone") and again._pose_hand is not None
    assert again.kept_work_enabled()
    again.action_close_dataset()
    assert _pose(_open(build(), tmp_path)) == ("Quadruped", "Head_Prone")


# ----- Start fresh keeps the pose -----

FRESH = "Started fresh; the work of before is kept under Earlier work"
STAYS = "; the pose Quadruped, Head Prone stays"


def _painted(ctrl):
    grid = ctrl._display_grid()
    ctrl._add_array_layer(np.ones(grid.shape, np.uint8), grid.affine, name="painted", kind="label", editable=True)


def test_start_fresh_keeps_the_pose_from_the_first_picture(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    _painted(ctrl)
    real, asked = ctrl._worker.submit, []

    def submit(request):
        if isinstance(request, LoadVolumeRequest):
            asked.append((request.subject_type, request.subject_pose))
        real(request)

    ctrl._worker.submit = submit
    assert ctrl.on_start_fresh()
    assert set(asked) <= {("Quadruped", "Head_Prone")}
    assert _pose(ctrl) == ("Quadruped", "Head_Prone") and ctrl.titles[-1] == "Head Prone"
    assert ctrl._viewer_raw_affine == pytest.approx(
        _posed(SimpleNamespace(sid=1), space="subject_ras", subject_pose="Head_Prone"))
    assert len(ctrl._layers.ids()) == 1 and ctrl._view.bar[0] == FRESH + STAYS
    ctrl.action_select_scan(2)
    assert _pose(ctrl) == ("Quadruped", "Head_Prone")
    assert not ctrl.on_start_fresh() and len(ctrl._keep.store.shelved_names()) == 1


def test_start_fresh_without_a_choice_says_what_it_said(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    _painted(ctrl)
    assert ctrl.on_start_fresh()
    assert ctrl._view.bar[0] == FRESH and ctrl._pose_hand is None


@pytest.mark.parametrize("close", [True, False])
def test_after_start_fresh_the_next_opening_has_the_pose_alone(build, tmp_path, close):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    _painted(ctrl)
    assert ctrl.on_start_fresh()
    if close:
        ctrl.action_close_dataset()
    else:  # a crash: nothing more is written, and the lock goes with the process
        assert ctrl._keep.saver.flush(5.0)
        ctrl._keep.store.unlock()
    again = _open(build(), tmp_path)
    assert _pose(again) == ("Quadruped", "Head_Prone") and again._pose_hand is not None
    assert len(again._layers.ids()) == 1
    note = again._view.bar[0]
    assert note.startswith("Restored work of ") and note.endswith(": the pose Quadruped, Head Prone")


@pytest.mark.parametrize("same", [True, False])
def test_going_back_sets_a_pose_alone_aside_only_when_the_state_has_another(build, tmp_path, same):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    _painted(ctrl)
    assert ctrl.on_start_fresh()
    (state,) = ctrl._keep.store.shelved_names()
    if not same:
        _choose(ctrl, "Foot_Supine")
    assert ctrl.on_go_back(state)
    assert _pose(ctrl) == ("Quadruped", "Head_Prone") and len(ctrl._layers.ids()) == 2
    left = ctrl._keep.store.shelved_names()
    assert len(left) == (0 if same else 1)
    if not same:
        assert ctrl.on_go_back(left[0])
        assert _pose(ctrl) == ("Quadruped", "Foot_Supine") and len(ctrl._layers.ids()) == 1


def test_work_and_pose_come_back_together_also_from_a_file_of_the_earlier_version(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    _choose(ctrl)
    ids = _layers(ctrl, tmp_path)
    place = _place(ctrl, ids["painted"])
    ctrl.action_close_dataset()
    path = _work(tmp_path) / "work.json"
    document = json.loads(path.read_text())
    assert document["shown"].pop("by_hand") is True  # the earlier version does not write it
    path.write_text(json.dumps(document))
    again = _open(build(), tmp_path)
    assert again._pose_hand == ("Quadruped", "Head_Prone")
    assert "the pose Quadruped, Head Prone" in again._view.bar[0]
    painted = next(i for i in again._layers.ids() if again._layers.get(i).name == "painted")
    assert _place(again, painted) == pytest.approx(place)
    again.action_select_scan(2)
    assert _pose(again) == ("Quadruped", "Head_Prone")


def test_work_saved_while_the_volume_is_not_there_lies_right(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    ids = _layers(ctrl, tmp_path)
    place = _place(ctrl, ids["painted"])
    _hold(ctrl)
    _choose(ctrl)
    ctrl.action_close_dataset()
    again = _open(build(), tmp_path)
    painted = next(i for i in again._layers.ids() if again._layers.get(i).name == "painted")
    assert _place(again, painted) == pytest.approx(place)


def test_recorded_values_are_not_taken_for_a_choice(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    _layers(ctrl, tmp_path)
    ctrl.action_close_dataset()
    assert "by_hand" not in _document(tmp_path)["shown"]
    again = _open(build(), tmp_path)
    assert again._pose_hand is None and "the pose" not in again._view.bar[0]


def test_the_convert_tab_follows_the_choice_from_scan_to_scan(build, tmp_path):
    ctrl = _open(build(), tmp_path)
    fields = []
    ctrl._view.set_convert_orientation_fields = lambda **kw: fields.append(kw)
    ctrl._convert_use_viewer_orientation = True
    _choose(ctrl)
    ctrl.action_select_scan(2)
    assert (fields[-1]["pose_primary"], fields[-1]["pose_secondary"]) == ("Head", "Prone")
