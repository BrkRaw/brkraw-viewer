"""The zero point of the position is kept with the study's work (clauses Z1 to Z5).

The studies and the controller are those of tests/test_keep_store_rois.py. Scans 1 and 2 share a grid, scan 3
lies 7 mm along x in the scanner. ``linked`` gives the scans the scanner affine, without it there is no link.

Clauses: Z1 test_the_point_is_at_the_same_place_after_opening, test_another_space_before_closing,
test_without_a_link_the_point_is_kept_in_its_world; Z2 test_a_study_with_only_a_zero_point_and_clearing_it;
Z3 test_a_session_with_from_zero_uses_the_kept_point; Z4 test_a_shown_file_does_not_change_the_kept_point,
test_start_fresh_and_go_back, test_a_value_that_cannot_be_read_is_left_out.
Putting the point back: test_opening_with_a_kept_point_shows_the_first_scan,
test_without_a_link_it_is_asked_once_for_a_view.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from test_keep_store_rois import _document, _draw, _open, _poll, _work, make  # noqa: F401
from test_keep_work import _affine, _StudyScan
from test_layer_safety import _nifti
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)

VOXEL = (2, 3, 1)


@pytest.fixture
def linked(monkeypatch):
    def get_affine(self, reco_id=None, *, space, flip_x=False, **_kw):
        return _affine(self, space=space, flip_x=flip_x)

    monkeypatch.setattr(_StudyScan, "get_affine", get_affine, raising=False)


def _at(ctrl, voxel=VOXEL):
    st = ctrl.state.viewer
    st.x_index, st.y_index, st.z_index = voxel


def _positions(ctrl):
    """What the orthogonal and single views and the mosaic write."""
    _at(ctrl)
    tiles = [{"index": i} for i in range(ctrl._display_grid().shape[2])]
    ctrl._center_label_tiles(2, tiles)
    state = ctrl._position_state()
    return state["values"], state["titles"], state["crosshair"], [t.get("label") for t in tiles]


def _set_zero(ctrl, voxel=(1, 2, 2)):
    _at(ctrl, voxel)
    ctrl.on_viewer_mosaic_center_set()
    return ctrl.viewer_api.view.center


@pytest.mark.parametrize("scan", [1, 3])
def test_the_point_is_at_the_same_place_after_opening(make, tmp_path, linked, scan):
    ctrl = _open(make(), tmp_path)
    _set_zero(ctrl)
    ctrl.action_select_scan(scan)
    center, before = ctrl.viewer_api.view.center, _positions(ctrl)
    ctrl.action_close_dataset()
    assert list(_document(tmp_path)["shown"]["zero"]) == ["scanner"]
    again = _open(make(), tmp_path)
    again.set_position_mode("zero")
    assert again.state.dataset.selected_scan_id == scan
    assert again.viewer_api.view.center == pytest.approx(center)
    assert _positions(again) == before
    assert again._view.bar[0].startswith("Restored work of ") and again._view.bar[0].endswith(": a zero point")


def test_another_space_before_closing(make, tmp_path, linked):
    ctrl = _open(make(), tmp_path)
    center = _set_zero(ctrl)
    before = _positions(ctrl)
    ctrl.on_viewer_space_change("raw")
    assert ctrl.viewer_api.view.center != pytest.approx(center)
    ctrl.action_close_dataset()
    again = _open(make(), tmp_path)  # this controller starts in the Space "scanner"
    again.set_position_mode("zero")
    assert again.viewer_api.view.center == pytest.approx(center)
    assert _positions(again) == before


def test_without_a_link_the_point_is_kept_in_its_world(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    center = _set_zero(ctrl)
    ctrl.action_close_dataset()
    record = _document(tmp_path)["shown"]["zero"]
    assert record["world"] == pytest.approx(list(center))
    assert (record["space"][0], record["scan"], record["reco"]) == ("scanner", 1, 1)
    again = _open(make(), tmp_path)
    assert again.viewer_api.view.center == pytest.approx(center)
    again.set_position_mode("zero")
    again.action_select_scan(3)  # it cannot be shown here: "From zero" sets another one that is not kept
    assert again._keep.shown["zero"] == record
    again.action_select_scan(1)
    assert again.viewer_api.view.center == pytest.approx(center)
    again.action_close_dataset()
    assert _document(tmp_path)["shown"]["zero"] == record


def test_a_study_with_only_a_zero_point_and_clearing_it(make, tmp_path, linked):
    ctrl = _open(make(), tmp_path)
    _set_zero(ctrl)
    _poll(ctrl)
    ctrl._keep.saver.flush(5.0)
    assert "zero" in _document(tmp_path)["shown"]
    ctrl.clear_mosaic_center()
    ctrl.action_close_dataset()
    assert "zero" not in _document(tmp_path)["shown"]
    again = _open(make(), tmp_path)
    assert again.viewer_api.view.center is None


def test_a_session_with_from_zero_uses_the_kept_point(make, tmp_path, linked):
    ctrl = _open(make(), tmp_path)
    center = _set_zero(ctrl)
    ctrl.action_close_dataset()
    again = make()
    again._position_mode = "zero"  # as the session is restored
    _open(again, tmp_path)
    assert again.viewer_api.view.center == pytest.approx(center)
    assert not any("Zero point set" in line for line in again._view.status)


def test_a_shown_file_does_not_change_the_kept_point(make, tmp_path, linked):
    ctrl = _open(make(), tmp_path)
    center = _set_zero(ctrl)
    _poll(ctrl)
    record = dict(ctrl._keep.shown["zero"])
    _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    _set_zero(ctrl, (3, 3, 3))
    ctrl.clear_mosaic_center()
    assert ctrl._keep.shown["zero"] == record
    ctrl.action_select_scan(1)
    assert ctrl.viewer_api.view.center == pytest.approx(center)
    ctrl.action_close_dataset()
    assert _document(tmp_path)["shown"]["zero"] == record


def test_start_fresh_and_go_back(make, tmp_path, linked):
    ctrl = _open(make(), tmp_path)
    center = _set_zero(ctrl)
    ctrl._position_mode = "number"
    assert ctrl.on_start_fresh()
    assert ctrl.viewer_api.view.center is None and "zero" not in ctrl._keep.shown
    (state,) = ctrl._keep.store.shelved()
    assert ctrl.on_go_back(state.name)
    assert ctrl.viewer_api.view.center == pytest.approx(center)
    assert ctrl._view.bar[0].endswith(": a zero point")


@pytest.mark.parametrize("value", ["junk", {"scanner": [1.0, 2.0]}, {"world": [0.0, 0.0, 0.0]}])
def test_a_value_that_cannot_be_read_is_left_out(make, tmp_path, linked, value):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.action_close_dataset()
    path = _work(tmp_path) / "work.json"
    document = json.loads(path.read_text())
    document["shown"]["zero"] = value
    path.write_text(json.dumps(document))
    again = _open(make(), tmp_path)
    assert again.viewer_api.view.center is None and [r["id"] for r in again.rois()] == ["R1"]
    assert again._view.bar[0].endswith(": 1 ROI")
    again.action_close_dataset()
    assert _document(tmp_path)["shown"]["zero"] == value


def test_opening_with_a_kept_point_shows_the_first_scan(make, tmp_path, linked, caplog):
    ctrl = _open(make(), tmp_path)
    center = _set_zero(ctrl)
    ctrl.action_close_dataset()
    caplog.clear()
    again = _open(make(), tmp_path)
    assert "First scan could not be shown" not in caplog.text
    assert again._viewer_volume is not None
    assert again.viewer_api.view.center == pytest.approx(center)


def test_without_a_link_it_is_asked_once_for_a_view(make, tmp_path, linked, monkeypatch):
    ctrl = _open(make(), tmp_path)
    _set_zero(ctrl)
    ctrl.action_close_dataset()
    asked = []

    def no_link(self, reco_id=None, **_kw):
        asked.append(self.sid)
        raise ValueError("no link")

    monkeypatch.setattr(_StudyScan, "get_affine", no_link, raising=False)
    again = make()
    again._position_mode = "zero"  # a stand-in is set at the crosshair, the kept point stays wanted
    _open(again, tmp_path)
    assert asked
    before = len(asked)
    for voxel in ((0, 0, 0), (1, 2, 3), (2, 1, 1)):
        again.on_viewer_jump(*voxel)
        again.crosshair_position("zero")
    assert len(asked) == before
    again.action_select_scan(3)  # another view: asked again
    assert len(asked) > before
