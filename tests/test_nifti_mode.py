"""Spec section I, controller: NIfTI mode, world-space alignment and the Space lock (no Tk window).

Same set-up as tests/test_external_image.py (controller on a synthetic 4D phantom, worker in process).
"""
from __future__ import annotations

import json

import nibabel as nib
import numpy as np
import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)
from brkraw_viewer.core.resample import Grid, grid_matrix, sample_slice

A2 = np.diag([2.0, 2.0, 2.0, 1.0])


class _Spy:
    def __init__(self):
        self.status = []
        self.rows = []
        self.locks = []
        self.navigator = []
        self.hidden = 0

    def set_status(self, text):
        self.status.append(text)

    def set_viewer_status_rows(self, rows):
        self.rows.append(list(rows))

    def set_viewer_space_locked(self, locked, tooltip=""):
        self.locks.append((bool(locked), tooltip))

    def show_nifti_navigator(self, tree, select=None):
        self.navigator.append((tree, select))

    def hide_nifti_navigator(self):
        self.hidden += 1

    def after(self, ms, func):
        func()

    def __getattr__(self, name):
        return lambda *a, **k: None


def _save(path, arr=None, affine=A2, shape=(6, 6, 4), zooms=None, qform=None, dtype=np.float32):
    if arr is None:
        arr = np.arange(int(np.prod(shape)), dtype=dtype).reshape(shape)
    img = nib.Nifti1Image(arr, affine)
    img.header.set_sform(affine, code=1)
    if qform is not None:
        img.header.set_qform(qform, code=1)
    if zooms is not None:
        img.header.set_zooms(zooms)
    nib.save(img, str(path))
    return arr


def _open(ctrl, path):
    """Open the file and, the dataset of the fixture being open, choose "Show as image"."""
    ctrl.open_nifti_file(path)
    ctrl.nifti_show(path)


def test_open_nifti_file_shows_the_file_in_nifti_mode_with_status_rows(env, tmp_path):
    ctrl = env
    spy = ctrl._view = _Spy()
    _save(tmp_path / "bold.nii.gz", shape=(6, 6, 4, 3), zooms=(2.0, 2.0, 2.0, 9.0))
    (tmp_path / "bold.json").write_text(json.dumps({"RepetitionTime": 1.5}))
    _open(ctrl, tmp_path / "bold.nii.gz")
    assert ctrl.nifti_mode and ctrl.external_mode
    tree, select = spy.navigator[-1]
    assert tree.path == str(tmp_path) and select == str(tmp_path / "bold.nii.gz")
    assert ctrl.state.viewer.space == "subject_ras"
    rows = {r[0]: r[1] for r in spy.rows[-1]}
    assert rows["Image"] == "bold.nii.gz"
    assert rows["Matrix"] == "6 x 6 x 4" and rows["Frames"] == "3" and rows["Voxel"] == "2 mm"
    assert rows["TR"] == "1.5 s" and {r[0]: r for r in spy.rows[-1]}["Space"][3] == "Affine: sform"
    assert {r[0]: r for r in spy.rows[-1]}["TR"][3] == "sidecar"
    assert ctrl.space_locked() and spy.locks[-1][0] is True
    data, affine = ctrl.viewer_api.layers.get_image()
    assert data.shape == (6, 6, 4, 3) and np.allclose(affine, A2)


def test_choosing_another_file_replaces_the_image_and_keeps_the_mode(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _save(tmp_path / "a.nii.gz")
    _save(tmp_path / "b.nii.gz", shape=(5, 5, 3))
    ctrl.open_nifti_folder(tmp_path)
    assert ctrl.nifti_mode and not ctrl.external_mode
    ctrl.on_nifti_select(str(tmp_path / "a.nii.gz"))
    ctrl.on_nifti_select(str(tmp_path / "b.nii.gz"))
    assert ctrl.external_mode and ctrl.nifti_mode
    assert ctrl.viewer_api.layers.get_image()[0].shape == (5, 5, 3)


def test_leaving_the_mode_hides_the_navigator_and_unlocks_the_space(env, tmp_path):
    ctrl = env
    spy = ctrl._view = _Spy()
    _save(tmp_path / "a.nii.gz")
    _open(ctrl, tmp_path / "a.nii.gz")
    ctrl.close_external()
    ctrl.close_nifti_folder()
    assert not ctrl.nifti_mode and spy.hidden == 1
    assert not ctrl.space_locked() and spy.locks[-1] == (False, "")


def test_image_layer_uses_the_files_world_affine_not_the_qform(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _save(tmp_path / "base.nii.gz")
    _open(ctrl, tmp_path / "base.nii.gz")
    ctrl.viewer_api.layers.list_layers()  # brings the base layer up to date
    shift = A2.copy()
    shift[:3, 3] = [2.0, 0.0, 0.0]  # layer voxel i sits at base voxel i + 1
    decoy = A2.copy()
    decoy[:3, 3] = [40.0, 40.0, 40.0]
    arr = _save(tmp_path / "over.nii.gz", affine=shift, qform=decoy)
    lid = ctrl.add_nifti_layer(tmp_path / "over.nii.gz")
    layer = ctrl._layers.get(lid)
    assert np.allclose(layer.affine, shift) and layer.space == "subject_ras"
    grid = ctrl._display_grid()
    matrix = grid_matrix(grid, Grid(layer.shape[:3], layer.affine, layer.space))
    plane = sample_slice(ctrl._layer_data[lid], matrix, grid.shape, 2, 2, interpolation="nearest")
    assert plane[3, 3] == arr[2, 3, 2]  # base voxel (3, 3, 2) reads the layer at inv(A) . world = (2, 3, 2)
    assert np.array_equal(ctrl._layer_data[lid], arr)  # values unchanged, nothing resampled


def test_a_disjoint_image_warns_about_the_world_extents(env, tmp_path):
    ctrl = env
    spy = ctrl._view = _Spy()
    _save(tmp_path / "base.nii.gz")
    _open(ctrl, tmp_path / "base.nii.gz")
    ctrl.viewer_api.layers.list_layers()
    far = A2.copy()
    far[:3, 3] = [5000.0, 0.0, 0.0]
    _save(tmp_path / "far.nii.gz", affine=far)
    ctrl.add_nifti_layer(tmp_path / "far.nii.gz")
    assert any("do not overlap" in s for s in spy.status)
    spy.status.clear()
    near = A2.copy()
    near[:3, 3] = [4.0, 0.0, 0.0]
    _save(tmp_path / "near.nii.gz", affine=near)
    ctrl.add_nifti_layer(tmp_path / "near.nii.gz")
    assert not any("do not overlap" in s for s in spy.status)


def test_nifti_layer_on_a_scan_switches_the_space_and_locks_it(env):
    ctrl = env
    spy = ctrl._view = _Spy()
    ctrl.on_viewer_space_change("scanner")
    ctrl.viewer_api.layers.list_layers()  # brings the base layer up to date
    assert ctrl._layers.base.space == "scanner" and not ctrl.space_locked()
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "over.nii.gz"
        _save(path, affine=np.eye(4), shape=(10, 8, 4))
        ctrl.add_nifti_layer(path)
    assert ctrl.state.viewer.space == "subject_ras"
    assert any(getattr(r, "space", None) == "subject_ras" for r in ctrl.submitted)  # the scan was read again
    assert ctrl._layers.base.space == "subject_ras" and len(ctrl._layers.ids()) == 2  # the layer followed
    assert ctrl.space_locked() and spy.locks[-1][0] is True
    ctrl._remove_layer(ctrl._layers.ids()[1])
    assert not ctrl.space_locked() and spy.locks[-1] == (False, "")


def test_nifti_underlay_switches_the_space_and_locks_it(env, tmp_path):
    ctrl = env
    spy = ctrl._view = _Spy()
    ctrl.on_viewer_space_change("scanner")
    _save(tmp_path / "under.nii.gz", affine=np.eye(4), shape=(10, 8, 4))
    ctrl.set_underlay_file(tmp_path / "under.nii.gz")
    assert ctrl.state.viewer.space == "subject_ras" and ctrl.space_locked()
    ctrl.clear_underlay()
    assert not ctrl.space_locked() and spy.locks[-1] == (False, "")


def test_dseg_with_a_table_opens_as_a_label_layer_with_that_table(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    labels = np.zeros((6, 6, 4), np.uint8)
    labels[:3] = 1
    labels[3:] = 2
    _save(tmp_path / "sub-01_dseg.nii.gz", arr=labels)
    (tmp_path / "sub-01_dseg.tsv").write_text("index\tname\tcolor\n1\tLeft\t#ff0000\n2\tRight\t#00ff00\n")
    _open(ctrl, tmp_path / "sub-01_dseg.nii.gz")
    ids = ctrl._layers.ids()
    assert len(ids) == 2 and ctrl._layers.get(ids[1]).kind == "label"
    table = ctrl.label_table(ids[1])
    assert table[1]["name"] == "Left" and tuple(table[1]["rgb"]) == (255, 0, 0)
    assert table[2]["name"] == "Right"
    assert ctrl.__dict__["_layer_lut_source"][ids[1]] == "sub-01_dseg.tsv"


def test_label_layer_without_a_table_uses_palette_colors(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _save(tmp_path / "base.nii.gz")
    _open(ctrl, tmp_path / "base.nii.gz")
    ctrl.viewer_api.layers.list_layers()
    _save(tmp_path / "seg.nii.gz", arr=np.ones((6, 6, 4), np.uint8))
    lid = ctrl.add_nifti_label_layer(tmp_path / "seg.nii.gz")
    assert ctrl._layers.get(lid).kind == "label"
    with pytest.raises(ValueError):
        _save(tmp_path / "float.nii.gz", arr=np.full((6, 6, 4), 0.5, np.float32))
        ctrl.add_nifti_label_layer(tmp_path / "float.nii.gz")


def test_bad_files_are_refused_and_nothing_changes(env, tmp_path):
    ctrl = env
    spy = ctrl._view = _Spy()
    (tmp_path / "bad.nii").write_bytes(b"zz")
    with pytest.raises(ValueError):
        ctrl.nifti_show(tmp_path / "bad.nii")
    ctrl.on_nifti_select(str(tmp_path / "bad.nii"))  # the GUI path reports instead of raising
    assert any(s.startswith("NIfTI file:") for s in spy.status)
    with pytest.raises(ValueError):
        ctrl.open_nifti_folder(tmp_path / "missing")
    assert not ctrl.nifti_mode and not ctrl.external_mode
