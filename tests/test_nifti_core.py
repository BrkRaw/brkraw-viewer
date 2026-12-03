"""Spec section I, core: NIfTI header facts, world affine choice, folder tree (no Tk, no worker)."""
from __future__ import annotations

import json

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.core import niftiinfo


def _save(path, shape=(6, 5, 4), affine=None, zooms=None, dtype=np.float32):
    arr = np.arange(int(np.prod(shape)), dtype=dtype).reshape(shape)
    img = nib.Nifti1Image(arr, np.diag([2.0, 2.0, 2.0, 1.0]) if affine is None else affine)
    if zooms is not None:
        img.header.set_zooms(zooms)
    nib.save(img, str(path))
    return arr


def test_world_affine_prefers_sform_then_qform_then_default():
    a = np.diag([2.0, 2.0, 2.0, 1.0])
    a[:3, 3] = [1.0, 2.0, 3.0]
    b = np.diag([3.0, 3.0, 3.0, 1.0])
    b[:3, 3] = [-5.0, 0.0, 4.0]
    hdr = nib.Nifti1Header()
    hdr.set_data_shape((4, 4, 4))
    hdr.set_sform(a, code=1)
    hdr.set_qform(b, code=1)
    assert niftiinfo.affine_source(hdr) == "sform"
    assert np.allclose(niftiinfo.world_affine(hdr), a)
    hdr.set_sform(a, code=0)
    assert niftiinfo.affine_source(hdr) == "qform"
    assert np.allclose(niftiinfo.world_affine(hdr), b, atol=1e-5)
    hdr.set_qform(b, code=0)
    assert niftiinfo.affine_source(hdr) == "default"
    assert np.allclose(niftiinfo.world_affine(hdr), hdr.get_base_affine())


def test_read_info_reads_header_only_facts(tmp_path):
    _save(tmp_path / "a.nii.gz", shape=(6, 5, 4, 3), zooms=(2.0, 2.0, 2.0, 1.5))
    info = niftiinfo.read_info(tmp_path / "a.nii.gz")
    assert info.shape == (6, 5, 4, 3) and info.frames == 3 and info.dims_text == "6 x 5 x 4"
    assert info.voxel == (2.0, 2.0, 2.0) and info.voxel_text == "2 x 2 x 2 mm"
    assert info.tr == 1.5 and info.tr_source == "pixdim[4]"
    assert info.affine_source == "sform" and np.allclose(info.affine, np.diag([2.0, 2.0, 2.0, 1.0]))


def test_tr_from_the_json_sidecar_wins_over_pixdim(tmp_path):
    _save(tmp_path / "b_bold.nii.gz", shape=(4, 4, 4, 2), zooms=(2.0, 2.0, 2.0, 9.0))
    (tmp_path / "b_bold.json").write_text(json.dumps({"RepetitionTime": 2.5}))
    info = niftiinfo.read_info(tmp_path / "b_bold.nii.gz")
    assert info.tr == 2.5 and info.tr_source == "sidecar"
    (tmp_path / "b_bold.json").write_text(json.dumps({"RepetitionTime": "x"}))
    assert niftiinfo.read_info(tmp_path / "b_bold.nii.gz").tr_source == "pixdim[4]"


def test_3d_file_has_no_tr(tmp_path):
    _save(tmp_path / "c.nii", shape=(4, 4, 4))
    info = niftiinfo.read_info(tmp_path / "c.nii")
    assert info.tr is None and info.tr_source is None and info.frames == 1


def test_read_info_refuses_bad_input(tmp_path):
    (tmp_path / "bad.nii").write_bytes(b"not a nifti")
    with pytest.raises(ValueError):
        niftiinfo.read_info(tmp_path / "bad.nii")
    with pytest.raises(ValueError):
        niftiinfo.read_info(tmp_path / "missing.nii.gz")
    with pytest.raises(ValueError):
        niftiinfo.read_info(tmp_path / "x.txt")


def test_load_volume_returns_data_unchanged_and_the_world_affine(tmp_path):
    arr = _save(tmp_path / "d.nii.gz", shape=(5, 4, 3))
    data, aff = niftiinfo.load_volume(tmp_path / "d.nii.gz")
    assert np.array_equal(data, arr.astype(float)) and np.allclose(aff, np.diag([2.0, 2.0, 2.0, 1.0]))


def test_scan_folder_lists_bids_layout_and_prunes_empty_folders(tmp_path):
    (tmp_path / "sub-01" / "anat").mkdir(parents=True)
    _save(tmp_path / "sub-01" / "anat" / "sub-01_T1w.nii.gz")
    (tmp_path / "sub-01" / "func").mkdir()
    _save(tmp_path / "sub-01" / "func" / "sub-01_task-x_bold.nii.gz", shape=(4, 4, 4, 5))
    (tmp_path / "sub-02" / "empty").mkdir(parents=True)
    (tmp_path / "sub-02" / "notes.txt").write_text("x")
    _save(tmp_path / "top.nii")
    (tmp_path / "broken.nii.gz").write_bytes(b"zz")
    (tmp_path / ".hidden.nii").write_bytes(b"zz")
    root = niftiinfo.scan_folder(tmp_path)
    names = [c.name for c in root.children]
    assert names == ["sub-01", "broken.nii.gz", "top.nii"]  # folders first, empty ones pruned, hidden skipped
    sub = root.children[0]
    assert [c.name for c in sub.children] == ["anat", "func"]
    bold = sub.children[1].children[0]
    assert bold.info is not None and bold.info.frames == 5
    broken = root.children[1]
    assert broken.info is None and broken.error and not broken.is_dir


def test_scan_folder_refuses_a_missing_folder(tmp_path):
    with pytest.raises(ValueError):
        niftiinfo.scan_folder(tmp_path / "nope")


def test_name_helpers():
    assert niftiinfo.is_nifti_name("a.NII.GZ") and niftiinfo.is_nifti_name("a.nii") and not niftiinfo.is_nifti_name("a.nii.txt")
    assert niftiinfo.stem_of("sub-01_dseg.nii.gz") == "sub-01_dseg"
    assert niftiinfo.is_dseg_name("sub-01_dseg.nii.gz") and not niftiinfo.is_dseg_name("sub-01_T1w.nii.gz")
