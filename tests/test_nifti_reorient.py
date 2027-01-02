"""NIfTI mode: orientation controls disabled, Reorient... tool (core math, controller and GUI)."""
from __future__ import annotations

import dataclasses
import errno
import gzip
import hashlib
import json
import os
import shutil
import threading
import tkinter as tk

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.core import reorient as ro, underlay as ul

from test_keep_store_rois import _document, _draw, _open as _open_study, _poll, _work, make  # noqa: F401  (fixture)
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)
from test_nifti_mode import _Spy, _open, _save, A2
from test_underlay import _ras_frame0, uenv  # noqa: F401  (fixture)

LAS = ro.axes_matrix(A2, "LAS")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_pose_correction_identity_when_made_with_equals_actual():
    m = ro.pose_matrix("Quadruped", ("Head", "Prone"), "Quadruped", ("Head", "Prone"))
    assert np.allclose(m, np.eye(4))


def test_pose_correction_matches_brkraw_transform():
    from brkraw.resolver.affine import wrap_to_subject_ras

    for made, actual in ((("Head", "Prone"), ("Foot", "Prone")), (("Head", "Supine"), ("Head", "Left"))):
        m = ro.pose_matrix("Biped", made, "Biped", actual)
        scanner = np.diag([1.0, 2.0, 3.0, 1.0])
        scanner[:3, 3] = [4, 5, 6]
        a_made = wrap_to_subject_ras(scanner, "Biped", "_".join(made))
        want = wrap_to_subject_ras(scanner, "Biped", "_".join(actual))
        assert np.allclose(m @ a_made, want)  # about the origin: M . A(made) is brkraw's own result
        assert ro.is_signed_permutation(m)


def test_pose_marker_voxel_lands_on_the_corrected_side():
    from brkraw.resolver.affine import wrap_to_subject_ras

    shape = (5, 5, 5)
    scanner = np.diag([1.0, 1.0, 1.0, 1.0])
    made = wrap_to_subject_ras(scanner, "Biped", "Head_Supine")
    m = ro.pose_matrix("Biped", ("Head", "Supine"), "Biped", ("Foot", "Supine"))
    corrected = ro.centered_affine(m, made, shape)
    want = wrap_to_subject_ras(scanner, "Biped", "Foot_Supine")
    marker = np.array([4, 2, 2, 1.0])
    center = (np.array(shape) - 1) / 2.0
    # brkraw's conversion rotates about the origin; ours about the grid center: same linear part, same side
    assert np.allclose(corrected[:3, :3], want[:3, :3])
    shift = (corrected @ np.append(center, 1.0))[:3] - (made @ np.append(center, 1.0))[:3]
    assert np.allclose(shift, 0)
    assert np.sign((corrected @ marker)[0] - (corrected @ np.append(center, 1.0))[0]) == np.sign(
        (want @ marker)[0] - (want @ np.append(center, 1.0))[0])


def test_axes_las_on_ras_mirrors_x_and_keeps_the_center():
    aff = np.diag([2.0, 2.0, 2.0, 1.0])
    m = ro.axes_matrix(aff, "LAS")
    assert np.allclose(np.diag(m)[:3], [-1, 1, 1]) and ro.is_mirror(m)
    assert ro.describe(m) == "mirror: left and right swap"
    shape = (6, 5, 4)
    new = ro.centered_affine(m, aff, shape)
    c = np.append((np.array(shape) - 1) / 2.0, 1.0)
    assert np.allclose(new @ c, aff @ c)
    marker = np.array([5, 2, 2, 1.0])
    assert (aff @ marker)[0] > (aff @ c)[0] and (new @ marker)[0] < (new @ c)[0]
    assert np.allclose(np.linalg.norm(new[:3, :3], axis=0), 2.0)


def test_axes_flip_and_permutation_and_bad_code():
    aff = np.diag([1.0, 1.0, 1.0, 1.0])
    assert np.allclose(ro.axes_matrix(aff, "RAS", (False, True, False))[:3, :3], np.diag([1, -1, 1]))
    perm = ro.axes_matrix(aff, "ASR")
    assert ro.is_signed_permutation(perm) and not ro.is_mirror(perm)
    for bad in ("RLS", "RA", "XYZ"):
        with pytest.raises(ValueError):
            ro.axes_matrix(aff, bad)


def test_save_as_writes_new_file_with_sidecar_and_refuses_same_path(tmp_path):
    src = tmp_path / "bold.nii.gz"
    arr = _save(src, shape=(6, 5, 4))
    before = _sha(src)
    m = ro.axes_matrix(A2, "LAS")
    out = ro.save_reoriented(src, ro.default_output(src), m, {"MadeWithPose": "Head_Prone"})
    assert out.name == "bold_reoriented.nii.gz"
    new = nib.load(str(out))
    assert np.array_equal(np.asanyarray(new.dataobj), arr)
    want = ro.centered_affine(m, A2, arr.shape)
    assert np.allclose(new.affine, want) and np.allclose(new.get_qform(), want, atol=1e-4)
    assert int(new.header["sform_code"]) == 1 and int(new.header["qform_code"]) == 1
    side = json.loads((tmp_path / "bold_reoriented.json").read_text())
    assert side["ReorientedFrom"] == "bold.nii.gz" and np.allclose(side["ReorientMatrix"] @ A2, want)
    assert side["MadeWithPose"] == "Head_Prone"
    assert _sha(src) == before
    with pytest.raises(ValueError):
        ro.save_reoriented(src, src, m)
    assert _sha(src) == before


def test_an_oblique_file_keeps_its_voxel_sizes_center_and_angles():
    angle = np.deg2rad(17)
    turn = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    aff = np.eye(4)
    aff[:3, :3] = turn @ np.diag([-0.2, 0.3, 1.5])
    aff[:3, 3] = [7.0, -3.0, 40.0]
    shape = (9, 7, 5)
    assert ro.is_identity(ro.axes_matrix(aff, ro.header_code(aff)))  # as the header says: no change
    m = ro.pose_matrix("Quadruped", ("Head", "Prone"), "Quadruped", ("Foot", "Left"))
    new = ro.centered_affine(m, aff, shape)
    c = np.append((np.array(shape) - 1) / 2.0, 1.0)
    assert np.allclose(new[:3, :3], m[:3, :3] @ aff[:3, :3]) and np.allclose(new @ c, aff @ c)
    assert np.allclose(new[:3, :3].T @ new[:3, :3], aff[:3, :3].T @ aff[:3, :3])


@pytest.mark.parametrize("names", [("a.nii.gz", "b.nii"), ("a.nii", "b.nii.gz")])
def test_scaled_data_is_copied_byte_for_byte(tmp_path, names):
    src, out = tmp_path / names[0], tmp_path / names[1]
    raw = np.arange(6 * 5 * 4 * 3, dtype=np.int16).reshape(6, 5, 4, 3)
    img = nib.Nifti1Image(raw, A2)
    img.header.set_slope_inter(0.37, 2.5)
    img.header.set_zooms((2.0, 2.0, 2.0, 1.25))
    img.header["sform_code"], img.header["qform_code"] = 4, 0
    nib.save(img, str(src))
    before = _sha(src)
    ro.save_reoriented(src, out, LAS)
    a, b = nib.load(str(src)), nib.load(str(out))
    assert np.array_equal(np.asanyarray(a.dataobj), np.asanyarray(b.dataobj))
    assert b.get_data_dtype() == np.int16 and (b.dataobj.slope, b.dataobj.inter) == (a.dataobj.slope, a.dataobj.inter)
    assert (int(b.header["sform_code"]), int(b.header["qform_code"])) == (4, 1)
    assert np.allclose(b.header.get_zooms(), (2.0, 2.0, 2.0, 1.25))

    def tail(path):
        plain = gzip.decompress(path.read_bytes()) if path.name.endswith(".gz") else path.read_bytes()
        return plain[348:]

    assert tail(src) == tail(out) and _sha(src) == before


def test_no_name_of_the_original_is_accepted(tmp_path):
    src = tmp_path / "bold.nii.gz"
    _save(src)
    (tmp_path / "bold.json").write_text('{"RepetitionTime": 1.5}')
    os.link(src, tmp_path / "hard.nii.gz")
    (tmp_path / "soft.nii.gz").symlink_to(src)
    (tmp_path / "sub").mkdir()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    for name in ("bold.nii.gz", "sub/../bold.nii.gz", "hard.nii.gz", "soft.nii.gz", "bold.nii", "bold.txt",
                 "missing/x.nii"):
        with pytest.raises(ValueError):
            ro.save_reoriented(src, tmp_path / name, LAS)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before
    out = ro.save_reoriented(src, tmp_path / "new.nii.gz", LAS)
    assert json.loads(ro.sidecar_of(out).read_text())["RepetitionTime"] == 1.5  # known only from the JSON file


@pytest.mark.parametrize("code, text", [(errno.ENOSPC, "is full"), (errno.EACCES, "no permission")])
def test_a_failed_write_leaves_no_half_file(tmp_path, monkeypatch, code, text):
    src, out = tmp_path / "bold.nii.gz", tmp_path / "new.nii.gz"
    _save(src, shape=(20, 20, 20))
    before = _files(tmp_path)

    def fail(_fd):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(ro.os, "fsync", fail)
    with pytest.raises(OSError) as err:
        ro.save_reoriented(src, out, LAS)
    assert text in str(err.value) and "Errno" not in str(err.value)
    assert _files(tmp_path) == before


def _files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


class _Disk:
    """A file being written whose flush and close are steps too."""

    def __init__(self, file, tick):
        self._file, self._tick = file, tick

    def __getattr__(self, name):
        return getattr(self._file, name)

    def flush(self):
        self._tick("flush")
        self._file.flush()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self._file.close()
        self._tick("close")


def _failing(monkeypatch, fails):
    """Every step of a save that touches the disk is counted, and every call of the step that gives a file its
    name; the steps for which ``fails(n, name)`` fail."""
    steps, placing = [], []

    def tick(name):
        steps.append(name)
        if fails(len(steps), name):
            raise OSError(errno.EIO, "Input/output error")

    def step(name, real, only_placing=False):
        def call(*args, **kw):
            if placing or not only_placing:
                tick(name)
            return real(*args, **kw)
        return call

    def opened(*args, **kw):
        new = "x" in args[1]
        if new or placing:
            tick("open")
        file = open(*args, **kw)
        if not (new and placing):
            return file
        try:
            tick("opened")  # fails when the file is there already
        except OSError:
            file.close()
            raise
        return _Disk(file, tick)

    def place(*args, _real=ro._place):
        placing.append(1)
        try:
            _real(*args)
        finally:
            placing.pop()

    monkeypatch.setattr(ro, "open", opened, raising=False)
    monkeypatch.setattr(ro, "_place", place)
    for name in ("lstat", "open", "fstat"):
        monkeypatch.setattr(ro.os, name, step(f"os.{name}", getattr(os, name), only_placing=True))
    monkeypatch.setattr(ro.os, "fsync", step("fsync", os.fsync))
    monkeypatch.setattr(ro.shutil, "copyfileobj", step("copy", shutil.copyfileobj))
    monkeypatch.setattr(ro.json, "dumps", step("dumps", json.dumps))
    monkeypatch.setattr(ro.gzip.GzipFile, "write", step("write", gzip.GzipFile.write))
    return steps


def _no_links(*_args, **_kw):
    raise OSError(errno.EPERM, "Operation not permitted")


@pytest.mark.parametrize("links", [True, False])
def test_a_failure_at_any_step_leaves_nothing(tmp_path, monkeypatch, links):
    src, out = tmp_path / "bold.nii.gz", tmp_path / "new.nii.gz"
    _save(src)
    before = _files(tmp_path)
    if not links:  # a disk without hard links
        monkeypatch.setattr(ro.os, "link", _no_links)
    with pytest.MonkeyPatch.context() as mp:
        steps = _failing(mp, lambda _n, _name: False)
        ro.save_reoriented(src, out, LAS)
    assert set(_files(tmp_path)) == {"bold.nii.gz", "new.nii.gz", "new.json"}
    assert nib.load(str(out)).shape == nib.load(str(src)).shape
    assert json.loads(ro.sidecar_of(out).read_text())["ReorientedFrom"] == "bold.nii.gz"
    assert steps.count("fsync") == (2 if links else 4) and steps.count("os.lstat") == 2
    for name in ("os.open", "opened", "os.fstat", "copy", "flush", "close"):
        assert steps.count(name) == (0 if links else 2), name
    for nth in range(1, len(steps) + 1):
        out.unlink(missing_ok=True)
        ro.sidecar_of(out).unlink(missing_ok=True)
        with pytest.MonkeyPatch.context() as mp:
            _failing(mp, lambda n, _name: n == nth)
            with pytest.raises(OSError) as err:
                ro.save_reoriented(src, out, LAS)
        assert str(err.value) == "Not saved: Input/output error.", steps[nth - 1]
        assert _files(tmp_path) == before, (nth, steps[nth - 1])


@pytest.mark.parametrize("links", [True, False])
@pytest.mark.parametrize("name", ["new.nii.gz", "new.json"])
@pytest.mark.parametrize("late", ["while the image is written", "right before it gets its name"])
def test_a_file_made_meanwhile_is_never_lost(tmp_path, monkeypatch, links, name, late):
    src, out = tmp_path / "bold.nii.gz", tmp_path / "new.nii.gz"
    _save(src)
    before = _files(tmp_path)
    link = os.link if links else _no_links

    def other(*_args):
        (tmp_path / name).write_bytes(b"of another program")

    def late_link(part, target):
        if target.name == name:
            other()
        link(part, target)

    monkeypatch.setattr(ro.os, "link", link if late.startswith("while") else late_link)
    with pytest.raises(OSError, match=f"^Not saved: {name} was made by another program") as err:
        ro.save_reoriented(src, out, LAS, progress=other if late.startswith("while") else None)
    assert "Choose another name." in str(err.value)
    assert _files(tmp_path) == {**before, name: b"of another program"}


def test_a_file_that_cannot_be_removed_is_named(tmp_path, monkeypatch):
    src, out = tmp_path / "bold.nii.gz", tmp_path / "new.nii.gz"
    _save(src)

    def unlink(self, missing_ok=False):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(ro.Path, "unlink", unlink)
    part = r"reorient-unfinished-\w+/"
    with pytest.raises(OSError, match=f"^Saved as new.nii.gz, but could not be removed: {part}nii.part and "):
        ro.save_reoriented(src, out, LAS)
    assert json.loads(ro.sidecar_of(out).read_text())["ReorientedFrom"] == "bold.nii.gz"

    def full(_fd):
        raise OSError(errno.ENOSPC, "x")

    monkeypatch.setattr(ro.os, "fsync", full)
    with pytest.raises(OSError, match=rf"is full\. Could not be removed: {part}nii\.part"):
        ro.save_reoriented(src, tmp_path / "other.nii.gz", LAS)


def _everything(folder):
    """Every entry of ``folder``: the target of a link, the bytes of a file, None for a folder."""
    return {p.name: os.readlink(p) if p.is_symlink() else None if p.is_dir() else p.read_bytes()
            for p in folder.iterdir()}


@pytest.mark.parametrize("linked", [".reorient-{pid}-nii.part", ".reorient-{pid}-json.part", "new.json.earlier"])
def test_save_touches_only_what_it_made(env, tmp_path, linked):
    """The original is a link to a file in the output folder, among other files with names that a save once
    used for itself."""
    work = tmp_path / "work"
    work.mkdir()
    for name in (f".reorient-{os.getpid()}-nii.part", f".reorient-{os.getpid()}-json.part", "new.json.earlier",
                 "new.nii.gz.part", "new.json.part", "notes.txt"):
        (work / name).write_bytes(name.encode())
    (work / "reorient-unfinished-old").mkdir()
    linked = linked.format(pid=os.getpid())
    _save(work / "real.nii")
    (work / "real.nii").replace(work / linked)
    src, out = work / "bold.nii", work / "new.nii.gz"
    src.symlink_to(linked)
    before = _everything(work)
    outputs = ("new.nii.gz", "new.json")

    ctrl = env
    ctrl._view = _Spy()
    _open(ctrl, src)
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(LAS)
    ctrl.nifti_reorient_cancel()
    assert _everything(work) == before

    with pytest.MonkeyPatch.context() as mp:
        steps = _failing(mp, lambda _n, _name: False)
        ro.save_reoriented(src, out, LAS)
    after = _everything(work)
    assert {k: v for k, v in after.items() if k not in outputs} == before  # nothing temporary is left
    assert set(after) == {*before, *outputs}

    def reset():
        for name in outputs:
            (work / name).unlink(missing_ok=True)

    for nth in range(1, len(steps) + 1):
        reset()
        with pytest.MonkeyPatch.context() as mp:
            _failing(mp, lambda n, _name: n == nth)
            with pytest.raises(OSError):
                ro.save_reoriented(src, out, LAS)
        assert _everything(work) == before, (nth, steps[nth - 1])

    def stop(_done):
        raise KeyboardInterrupt

    def refuse(**_kw):
        raise PermissionError(errno.EACCES, "x")

    reset()
    with pytest.raises(KeyboardInterrupt):
        ro.save_reoriented(src, out, LAS, progress=stop)
    assert _everything(work) == before
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ro.tempfile, "mkdtemp", refuse)
        with pytest.raises(OSError, match="no permission to write"):
            ro.save_reoriented(src, out, LAS)
    assert _everything(work) == before


def test_a_file_changed_on_the_disk_is_not_saved(tmp_path):
    from brkraw_viewer.core import niftiinfo

    src = tmp_path / "bold.nii.gz"
    _save(src)
    shown = niftiinfo.read_info(src)
    _save(src, affine=np.diag([3.0, 2.0, 2.0, 1.0]))
    with pytest.raises(ValueError, match="changed on the disk"):
        ro.save_reoriented(src, tmp_path / "new.nii.gz", LAS, shown=shown)
    assert [p.name for p in tmp_path.iterdir()] == ["bold.nii.gz"]


# ---- controller ----


@pytest.mark.parametrize("shape", [(6, 6, 4), (6, 6, 4, 3)])
def test_controller_preview_cancel_apply_and_save(env, tmp_path, shape):
    ctrl = env
    ctrl._view = _Spy()
    src = tmp_path / "t.nii.gz"
    _save(src, shape=shape)
    before = _sha(src)
    _open(ctrl, src)
    base_vol = np.array(ctrl._viewer_volume)
    ctrl.nifti_reorient_preview(LAS)
    assert np.array_equal(np.array(ctrl._viewer_volume), base_vol[::-1])  # the marker moves to the other side
    c = np.append((np.array((6, 6, 4)) - 1) / 2.0, 1.0)
    assert np.allclose(ctrl.nifti_reorient_affine(LAS) @ c, A2 @ c)
    ctrl.nifti_reorient_cancel()
    assert np.array_equal(np.array(ctrl._viewer_volume), base_vol)
    ctrl.nifti_reorient_apply_view(LAS)
    assert ctrl._view.status[-1] == "orientation corrected (not saved)"
    out = ctrl.nifti_reorient_save(LAS, tmp_path / "saved.nii.gz", {})
    assert out.is_file() and ctrl.nifti_mode and ctrl._nifti_current.name == "saved.nii.gz"
    assert np.allclose(ctrl._nifti_current.affine, ro.centered_affine(LAS, A2, (6, 6, 4)))
    assert np.array_equal(np.array(ctrl._viewer_volume), base_vol[::-1])
    tree, select = ctrl._view.navigator[-1]
    assert select == str(out) and [n.name for n in tree.children] == ["saved.nii.gz", "t.nii.gz"]
    ctrl.nifti_show(src)  # the original is what its header says
    assert np.array_equal(np.array(ctrl._viewer_volume), base_vol) and _sha(src) == before


def test_reorient_needs_a_nifti(env):
    ctrl = env
    ctrl._view = _Spy()
    ctrl.on_nifti_reorient()
    assert "NIfTI" in ctrl._view.status[-1]


def _marked():
    arr = np.zeros((6, 7, 4), np.float32)
    arr[1, 2, 3] = 100.0
    return arr


def _under(ctrl, layer_id):
    """What the layer holds at the voxel of the shown image that holds 100."""
    grid, layer = ctrl._display_grid(), ctrl._layers.get(layer_id)
    spot = np.argwhere(np.asarray(ctrl._viewer_volume) == 100.0)[0]
    voxel = np.linalg.inv(layer.placed_affine) @ grid.affine @ np.append(spot, 1.0)
    assert np.allclose(voxel, np.rint(voxel), atol=1e-4)
    return ctrl._layer_data[layer_id][tuple(int(v) for v in np.rint(voxel)[:3])]


@pytest.mark.parametrize("matrix", [LAS, ro.axes_matrix(A2, "ASR"),
                                    ro.pose_matrix("Quadruped", ("Head", "Prone"), "Quadruped", ("Foot", "Left"))])
def test_layers_rois_crosshair_and_zero_point_go_with_the_file(env, tmp_path, matrix):
    ctrl = env
    ctrl._view = _Spy()
    src = tmp_path / "t.nii.gz"
    _save(src, arr=_marked())
    _save(tmp_path / "over.nii.gz", arr=_marked() * 3)
    _open(ctrl, src)
    ctrl.viewer_api.layers.list_layers()
    over = ctrl.add_nifti_layer(tmp_path / "over.nii.gz")
    label = ctrl._add_array_layer((_marked() > 0).astype(np.uint8) * 7, A2, name="mine", kind="label")
    ctrl._layer_dirty.add(label)  # not saved
    ctrl.on_viewer_jump(1, 2, 3)
    roi = ctrl.set_roi("rect", (1, 1, 2, 2), axis=2, index=3)
    ctrl.on_viewer_jump(1, 2, 3)
    ctrl.set_position_mode("zero")
    world = ctrl.mosaic_center()

    def check():
        st = ctrl.state.viewer
        assert ctrl._viewer_volume[st.x_index, st.y_index, st.z_index] == 100.0
        assert _under(ctrl, over) == 300.0 and _under(ctrl, label) == 7
        info = ctrl._rois[roi]
        assert info["n"] == 1 and np.take(ctrl._viewer_volume, info["index"], info["axis"])[info["mask"]] == [100.0]
        spot = np.linalg.inv(ctrl._display_grid().affine) @ np.append(ctrl.mosaic_center(), 1.0)
        assert np.allclose(spot[:3], (st.x_index, st.y_index, st.z_index), atol=1e-4)

    check()
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(matrix)
    check()
    ctrl.nifti_reorient_cancel()
    check()
    assert np.allclose(ctrl.mosaic_center(), world) and np.allclose(ctrl._layers.get(label).affine, A2)
    assert ctrl._rois[roi]["geometry"] == (1.0, 1.0, 2.0, 2.0) and ctrl._rois[roi]["axis"] == 2
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_save(matrix, tmp_path / "new.nii.gz", {})
    check()
    assert label in ctrl._layer_dirty  # still there and still unsaved


def test_apply_to_view_is_of_the_session_and_changes_nothing_kept(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    for name in ("a.nii.gz", "b.nii.gz"):
        _save(tmp_path / name, arr=_marked())
    _open(ctrl, tmp_path / "a.nii.gz")
    ctrl.on_viewer_jump(1, 2, 3)
    ctrl.set_position_mode("zero")
    roi = ctrl.set_roi("rect", (1, 1, 2, 2), axis=2, index=3)
    world, plain = ctrl.mosaic_center(), np.array(ctrl._viewer_volume)
    ctrl.nifti_reorient_apply_view(LAS, {"OrientationCode": "LAS", "Flips": [False] * 3})
    assert ("Orientation", "corrected (not saved)", False) in ctrl._view.rows[-1]
    moved = ctrl.mosaic_center()
    assert not np.allclose(moved, world)
    ctrl.nifti_show(tmp_path / "b.nii.gz")  # another file: as its header says, the zero point too
    assert np.array_equal(ctrl._viewer_volume, plain) and np.allclose(ctrl.mosaic_center(), world)
    assert ctrl._rois[roi]["geometry"] == (1.0, 1.0, 2.0, 2.0)
    ctrl.nifti_show(tmp_path / "a.nii.gz")  # the file again: the view as before
    assert np.array_equal(ctrl._viewer_volume, plain[::-1]) and np.allclose(ctrl.mosaic_center(), moved)
    assert ctrl.nifti_reorient_begin()[1]["OrientationCode"] == "LAS"
    ctrl.nifti_reorient_apply_view(np.eye(4))
    assert np.array_equal(ctrl._viewer_volume, plain) and not ctrl._nifti_corrections()
    assert sorted(p.name for p in tmp_path.glob("*.nii*")) == ["a.nii.gz", "b.nii.gz"]
    assert not list(tmp_path.glob("*.json"))


def test_a_mask_of_the_file_added_later_lies_on_the_corrected_image(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _save(tmp_path / "a.nii.gz", arr=_marked())
    _save(tmp_path / "mask.nii.gz", arr=(_marked() > 0).astype(np.uint8), dtype=np.uint8)
    _open(ctrl, tmp_path / "a.nii.gz")
    ctrl.nifti_reorient_apply_view(LAS)
    assert _under(ctrl, ctrl.add_nifti_label_layer(tmp_path / "mask.nii.gz")) == 1


def test_a_file_underlay_goes_with_the_file(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _save(tmp_path / "a.nii.gz", arr=_marked())
    _save(tmp_path / "under.nii.gz", arr=_marked())
    _open(ctrl, tmp_path / "a.nii.gz")
    ctrl.set_underlay_file(tmp_path / "under.nii.gz")
    ctrl.nifti_reorient_begin()
    for matrix in (LAS, ro.axes_matrix(A2, "ASR"), None):
        ctrl.nifti_reorient_preview(matrix)
        data, affine = ctrl.underlay_data()
        assert np.array_equal(data, ctrl._viewer_volume)
        assert np.allclose(affine, ctrl._display_grid().affine)


@pytest.mark.parametrize("source", ["scan", "file"])
def test_browsing_a_kept_mirror_and_back_leaves_the_underlay_in_place(uenv, tmp_path, source):
    from test_underlay_place import _check, _place

    ctrl = uenv
    ctrl.on_viewer_space_change("subject_ras")
    plain, mirrored = tmp_path / "plain.nii.gz", tmp_path / "mirrored.nii.gz"
    _save(plain, shape=(10, 8, 4), affine=np.eye(4))
    data = _save(mirrored, shape=(6, 5, 3), affine=np.eye(4))
    ctrl.nifti_show(mirrored)
    ctrl.nifti_reorient_apply_view(LAS)
    ctrl.on_nifti_back()
    if source == "scan":
        ctrl.set_underlay(2)
    else:
        under = tmp_path / "under.nii.gz"
        _save(under, shape=(10, 8, 4), affine=np.eye(4))
        ctrl.set_underlay_file(under)
    ctrl.on_viewer_jump(1, 2, 3)
    place, planes = _place(ctrl), ctrl._view.views
    volume, affine = ctrl.underlay_data()

    def unchanged():
        _check(ctrl, place, planes)
        current, grid = ctrl.underlay_data()
        np.testing.assert_array_equal(current, volume)
        np.testing.assert_array_equal(grid, affine)

    ctrl.nifti_show(plain)
    unchanged()
    ctrl.nifti_show(mirrored, keep_layers=True)
    unchanged()
    np.testing.assert_array_equal(ctrl._viewer_volume, data[::-1])
    notice = "orientation corrected (not saved) | The scan does not cover this place."
    assert ctrl._view.status_text().endswith(notice)
    assert ctrl._layer_values()["base"] == "outside"
    ctrl.on_viewer_jump(1, 2, 1)
    assert float(ctrl._layer_values()["base"]) == data[4, 2, 1]
    assert "does not cover" not in ctrl._view.status_text()
    ctrl.on_viewer_jump(1, 2, 3)
    assert ctrl._view.status_text().endswith(notice)
    ctrl.nifti_show(plain, keep_layers=True)
    unchanged()
    ctrl.on_nifti_back()
    unchanged()


@pytest.mark.parametrize("action", ["remove", "replace", "restyle"])
def test_save_and_reopen_the_shared_underlay_while_a_file_is_shown(make, tmp_path, action):
    ctrl = _open_study(make(), tmp_path)
    ctrl.on_viewer_space_change("subject_ras")
    _draw(ctrl)
    ctrl.set_underlay(2)
    _poll(ctrl)
    assert _document(tmp_path)["shown"]["underlay"]["from"]["scan"] == 2
    path = tmp_path / "shown.nii.gz"
    _save(path)
    ctrl.nifti_show(path)
    assert ctrl.underlay_choice == {"scan_id": 2, "reco_id": 1}
    if action == "remove":
        ctrl.clear_underlay()
    elif action == "replace":
        ctrl.set_underlay(3)
    else:
        ctrl.set_display_style("underlay", cmap="hot", alpha=0.35, interpolation="linear", window=(2., 17.))
        ctrl.set_display_style("base", alpha=0.25)
        ctrl.on_viewer_layer_visible("__underlay__", False)
    _poll(ctrl)
    saved = _document(tmp_path)["shown"].get("underlay")
    ctrl.action_close_dataset()
    assert _document(tmp_path)["shown"].get("underlay") == saved
    again = _open_study(make(), tmp_path)
    if action == "remove":
        assert saved is None and again.underlay_choice is None
    else:
        assert again.underlay_choice == {"scan_id": 3 if action == "replace" else 2, "reco_id": 1}
        assert again.underlay_data() is not None
        if action == "restyle":
            assert (again._ul_cmap, again._ul_alpha, again._ul_smooth, again._ul_window, again._ul_visible) == (
                "hot", 0.35, True, (2., 17.), False)
            assert again.state.viewer.style.alpha == 0.25


@pytest.mark.parametrize("space", ["subject_ras", "scanner"])
def test_a_shown_file_shares_the_underlay_only_in_its_space(env, tmp_path, space):
    from test_underlay import HI, HI_AFF, _RecView

    ctrl = env
    ctrl._view = _RecView()
    ctrl.dataset.reco_entries = lambda sid: [(1, "R1")]
    ctrl.on_viewer_space_change(space)
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(HI, HI_AFF)
    ctrl.on_viewer_jump(4, 6, 2)
    planes = ctrl._view.views
    for name, shape in (("a", (6, 5, 3)), ("b", (6, 5, 1))):
        path = tmp_path / f"{name}.nii.gz"
        _save(path, shape=shape, affine=np.eye(4))
        ctrl.nifti_show(path)
        if space == "scanner":
            assert ctrl.underlay_choice is None and "the underlay" in ctrl._waiting_scan_text()
            continue
        assert ctrl._ul_cursor == (4, 6, 2) and "the underlay" not in ctrl._waiting_scan_text()
        for key, plane in planes.items():
            np.testing.assert_array_equal(ctrl._view.views[key], plane)
        assert ("outside" in ctrl._view.value) == (name == "b")
    if space == "subject_ras":
        ctrl.on_viewer_jump(6, 4, 1)
    ctrl.action_select_scan(1)
    assert ctrl._ul_choice == (2, 1)
    assert ctrl._ul_cursor == ((6, 4, 1) if space == "subject_ras" else (4, 6, 2))


@pytest.mark.parametrize("space", ["subject_ras", "scanner"])
def test_underlay_reply_after_a_file_opens(uenv, tmp_path, monkeypatch, space):
    ctrl = uenv
    ctrl.on_viewer_space_change(space)
    path = tmp_path / "shown.nii.gz"
    shown = _save(path, shape=(6, 5, 3), affine=np.eye(4))
    replies = []
    with monkeypatch.context() as patch:
        patch.setattr(ctrl, "_on_volume_result", replies.append)
        ctrl.set_underlay(2)
    (reply,) = replies
    try:
        ctrl.nifti_show(path)
        if space == "subject_ras":
            assert ctrl._ul_job == reply.job_id and ctrl._ul_choice == (2, 1)
            assert "the underlay" not in ctrl._waiting_scan_text()
            assert ctrl._view.views == {}
        else:
            assert ctrl.underlay_choice is None and "the underlay" in ctrl._waiting_scan_text()
    finally:
        ctrl._on_volume_result(reply)

    if space == "subject_ras":
        np.testing.assert_array_equal(ctrl._view.views["xy"], _ras_frame0()[:, :, 1].T)
        _, alpha = ctrl._view.kw["layers"]["xy"][0]
        assert alpha[2, 3] > 0 and alpha[2, 6] == 0  # the file covers only its own six columns
        assert ctrl._layer_values()["base"] == f"{shown[3, 2, 1]:.4g}"
        ctrl.on_viewer_jump(2, 3, 0)
    else:
        assert ctrl.underlay_data() is None
        np.testing.assert_array_equal(ctrl._view.views["xy"], shown[:, :, 1].T)

    ctrl.action_select_scan(1)
    assert ctrl._ul_choice == (2, 1) and ctrl._underlay_usable()
    np.testing.assert_array_equal(ctrl.underlay_data()[0], _ras_frame0())
    if space == "subject_ras":
        assert ctrl._ul_cursor == (2, 3, 0)


@pytest.mark.parametrize("action", ["share", "park", "replace", "remove"])
def test_kept_file_underlay_read_finishes_after_a_file_opens(make, tmp_path, monkeypatch, action):
    from test_underlay import _RecView

    (tmp_path / "one").mkdir()
    under = tmp_path / "kept.nii.gz"
    data = _save(under, shape=(10, 8, 4), affine=np.eye(4))
    shown = tmp_path / "shown.nii.gz"
    _save(shown, shape=(6, 5, 3), affine=np.eye(4))
    first = _open_study(make(), tmp_path)
    _draw(first)
    first.set_underlay_file(under)
    first.action_close_dataset()
    if action == "park":
        path = _work(tmp_path) / "work.json"
        document = _document(tmp_path)
        document["shown"]["space"] = "scanner"
        path.write_text(json.dumps(document))

    ctrl = make()
    reads = []
    start = threading.Thread.start

    def hold_read(thread):
        if thread.name == "brkraw-viewer-work-read":
            reads.append(thread.run)
        else:
            start(thread)

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", hold_read)
        _open_study(ctrl, tmp_path)
    (read,) = reads
    ctrl._view = _RecView()
    ctrl.nifti_show(shown)
    if action == "park":
        assert ctrl.underlay_choice is None and "the underlay" in ctrl._waiting_scan_text()
    else:
        assert ctrl.underlay_choice["path"] == str(under) and ctrl._view.views == {}
        if action == "replace":
            ctrl.set_underlay_file(shown)
        elif action == "remove":
            ctrl.clear_underlay()
    read()
    ctrl._keep_sources_step()
    if action == "park":
        assert ctrl.underlay_data() is None and ctrl._keep.inbox
        ctrl.action_select_scan(1)
    elif action in ("replace", "remove"):
        assert not ctrl._keep.inbox
        if action == "replace":
            assert ctrl.underlay_choice["path"] == str(shown)
        else:
            assert ctrl.underlay_choice is None
        return
    else:
        assert ctrl._external_name is not None
        np.testing.assert_array_equal(ctrl._view.views["xy"], data[:, :, 1].T)
        _, alpha = ctrl._view.kw["layers"]["xy"][0]
        assert alpha[2, 3] > 0 and alpha[2, 6] == 0
        ctrl.on_viewer_jump(2, 3, 0)
        ctrl.action_select_scan(1)
        # The finer study scan subdivides the same underlay voxel into several display pixels.
        assert tuple(i // n for i, n in zip(ctrl._ul_cursor, ctrl._ul_n)) == (2, 3, 0)
    assert ctrl._underlay_usable()
    np.testing.assert_array_equal(ctrl.underlay_data()[0], data)


def test_a_failed_save_keeps_the_view_and_the_file(env, tmp_path, monkeypatch):
    ctrl = env
    ctrl._view = _Spy()
    src = tmp_path / "a.nii.gz"
    _save(src, arr=_marked())
    _open(ctrl, src)
    plain = np.array(ctrl._viewer_volume)

    def full(_fd):
        raise OSError(errno.ENOSPC, "x")

    monkeypatch.setattr(ro.os, "fsync", full)
    with pytest.raises(OSError):
        ctrl.nifti_reorient_save(LAS, tmp_path / "new.nii.gz")
    assert ctrl.nifti_shown_path() == str(src)
    ctrl.nifti_reorient_cancel()
    assert np.array_equal(ctrl._viewer_volume, plain) and [p.name for p in tmp_path.glob("*.nii.gz")] == ["a.nii.gz"]


# ---- a preview changes nothing for good ----


def _plainly(value):
    if isinstance(value, np.ndarray):
        return value.dtype.str, value.shape, value.tobytes()
    if dataclasses.is_dataclass(value):
        value = vars(value)
    if isinstance(value, dict):
        return {k: _plainly(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return tuple(_plainly(v) for v in value)
    return value


def _all_of(ctrl):
    """Everything the viewer holds that a preview could touch, bit for bit."""
    rois = {k: {n: v for n, v in roi.items() if n not in ("win", "job_id", "was_active")}
            for where in (ctrl._rois, ctrl._roi_waiting) for k, roi in where.items()}
    chosen = {k: roi.get("was_active") for k, roi in ctrl._roi_waiting.items()}  # says nothing of a shown one
    store, key = ctrl.overlays_api.held()
    park = ctrl._park
    return _plainly({
        "rois": rois, "shown": list(ctrl._rois), "waiting": sorted(ctrl._roi_waiting),
        "active": (ctrl._active_roi_id, chosen),
        "layers": [ctrl._layers.get(i) for i in ctrl._layers.ids()], "arrays": ctrl._layer_data,
        "marks": {n: sorted(ctrl.__dict__.get(n) or ())
                  for n in ("_layer_dirty", "_layer_carried", "_nifti_layer_ids")},
        "selected": ctrl._selected_layer_id, "underlay": (ctrl._ul_choice, str(ctrl._ul_file), ctrl._underlay),
        "on the underlay": (ctrl._ul_cursor, ctrl._ul_cursor_key, ctrl._ul_grid, ctrl._ul_n),
        "parked": None if park is None else (park["layers"], park["ready"], park["view"]),
        "overlays": {k: (id(e), e.data) for k, e in store.items()}, "overlay grid": key,
        "zero": ctrl._center, "mode": ctrl._position_mode, "view": ctrl.state.viewer,
        "image": np.array(ctrl._viewer_volume), "affine": np.array(ctrl._viewer_raw_affine),
        "names": (ctrl._external_name, ctrl._derived_name, ctrl.nifti_shown_path()), "matrix": ctrl._nifti_matrix,
        "corrections": ctrl._nifti_corrections(),
    })


def _same(now, before):
    assert now.keys() == before.keys()
    for name in before:
        assert now[name] == before[name], name


PREVIEWS = (LAS, ro.axes_matrix(A2, "ASR"), np.eye(4), ro.axes_matrix(A2, "ILP"))


def _furnish(ctrl, folder):
    """A file with all kinds of things on it; ROIs of other files wait on grids that previews give (a flip gives
    the same grid: ROIs of such a file are shown on both)."""
    _save(folder / "a.nii.gz", arr=_marked())
    for i, matrix in enumerate((PREVIEWS[1], PREVIEWS[3])):
        other = folder / f"other{i}.nii.gz"
        _save(other, arr=_marked(), affine=ro.centered_affine(matrix, A2, (6, 7, 4)))
        _open(ctrl, other)
        ctrl.set_roi("rect", (0, 1, 0, 2), axis=2, index=1)
    _save(folder / "under.nii.gz", arr=_marked())
    _open(ctrl, folder / "a.nii.gz")
    ctrl.viewer_api.layers.list_layers()
    ctrl.add_nifti_layer(folder / "under.nii.gz")
    label = ctrl._add_array_layer((_marked() > 0).astype(np.uint8), A2, name="mine", kind="label")
    ctrl._layer_dirty.add(label)
    ctrl.select_layer(label)
    fine = np.diag([2 / 3, 2 / 3, 2 / 3, 1.0])
    fine[:3, 3] = -2 / 3  # three voxels in each of the file
    _save(folder / "fine.nii.gz", arr=np.arange(18.0 * 21 * 12, dtype=np.float32).reshape(18, 21, 12), affine=fine)
    ctrl.set_underlay_file(folder / "fine.nii.gz")
    ctrl.set_roi("rect", (0.3, 2.1, 1.2, 3.4), axis=1, index=2)
    ctrl.set_roi("ellipse", (2.3, 3.1, 1.7, 1.1), axis=2, index=3, thickness=3)
    ctrl.on_viewer_roi_add()  # still to be drawn
    ctrl.on_viewer_jump(5, 6, 11)  # on the underlay: voxel 1, 2, 3 of the file, not its middle
    ctrl.set_position_mode("zero")
    ctrl.set_viewer_window((3.0, 77.0))
    ctrl.overlays_api.set_param("my-extension", "xy", np.arange(42.0).reshape(7, 6))


@pytest.mark.parametrize("applied", [False, True])
def test_several_previews_and_cancel_give_back_everything(env, tmp_path, applied):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    if applied:
        ctrl.nifti_reorient_apply_view(PREVIEWS[1])
        ctrl.overlays_api.set_param("my-extension", "xy", np.arange(24.0).reshape(6, 4))
    waiting = sorted(ctrl._roi_waiting)
    assert len(waiting) == 2  # the ROI of the other file with this very grid did not come back
    before, files = _all_of(ctrl), _everything(tmp_path)
    ids, seen = ctrl._layers.ids(), []
    ctrl._layers.subscribe(lambda event, *_: seen.append(event))
    for rounds in (1, len(PREVIEWS)):
        ctrl.nifti_reorient_begin()
        for matrix in PREVIEWS[:rounds]:
            ctrl.nifti_reorient_preview(matrix)
            assert sorted(ctrl._roi_waiting) == waiting and len(ctrl._rois) == 3
            assert ctrl._layers.ids() == ids
        ctrl.nifti_reorient_cancel()
        _same(_all_of(ctrl), before)
    assert "layer_removed" not in seen and "layer_added" not in seen
    assert _everything(tmp_path) == files


def _with_waiting_work(ctrl, folder, matrix):
    """The file over a scan whose layer and label wait, and a ROI of a derived image on the grid that ``matrix``
    gives: it waits under the path of the file. Returns the id of the ROI."""
    grid = ctrl._display_grid()
    ctrl.viewer_api.layers.list_layers()
    for name, kind, dtype in (("map", "image", np.float32), ("mine", "label", np.uint8)):
        lid = ctrl._add_array_layer(np.ones(grid.shape, dtype), grid.affine, name=name, kind=kind)
    ctrl._layer_dirty.add(lid)
    _save(folder / "a.nii.gz", arr=_marked())
    _open(ctrl, folder / "a.nii.gz")
    ctrl.set_roi("rect", (1, 2, 0, 3), axis=2, index=3)
    ctrl.show_derived(_marked(), ro.centered_affine(matrix, A2, (6, 7, 4)), name="map")
    roi = ctrl.set_roi("rect", (0, 1, 0, 2), axis=2, index=1)
    ctrl.close_derived()
    assert roi in ctrl._roi_waiting and ctrl._roi_waiting[roi]["on"] == str(folder / "a.nii.gz")
    assert len(ctrl._rois) == 1 and [lay.name for lay in ctrl._park["layers"]] == ["map", "mine"]
    return roi


def _parked(ctrl):
    return _plainly([ctrl._park["layers"], ctrl._park["state"]])


def _lies(roi):
    return _plainly({n: roi[n] for n in ("geometry", "axis", "index", "mask", "grid", "on", "where")})


@pytest.mark.parametrize("matrix", [PREVIEWS[1], PREVIEWS[3]])
@pytest.mark.parametrize("end", ["cancel", "apply", "save", "leave", "derived"])
def test_a_preview_wakes_nothing_that_waits_under_the_path_of_the_file(env, tmp_path, matrix, end):
    ctrl = env
    ctrl._view = _Spy()
    roi = _with_waiting_work(ctrl, tmp_path, matrix)
    before, parked, lies = _all_of(ctrl), _parked(ctrl), _lies(ctrl._roi_waiting[roi])
    ctrl.nifti_reorient_begin()
    for one in (*PREVIEWS, matrix):
        ctrl.nifti_reorient_preview(one)
        assert list(ctrl._roi_waiting) == [roi] and _lies(ctrl._roi_waiting[roi]) == lies
        assert len(ctrl._rois) == 1 and _parked(ctrl) == parked
    if end == "cancel":
        ctrl.nifti_reorient_cancel()
        _same(_all_of(ctrl), before)
    elif end == "apply":  # the file lies there for this session only: the ROI does not become one of the file
        ctrl.nifti_reorient_apply_view(matrix)
        assert list(ctrl._roi_waiting) == [roi] and _lies(ctrl._roi_waiting[roi]) == lies
    elif end == "save":
        ctrl.nifti_reorient_save(matrix, tmp_path / "new.nii.gz", {})
        assert not ctrl._roi_waiting
        now = ctrl._rois[roi]
        assert now["geometry"] == (0, 1, 0, 2) and (now["axis"], now["index"]) == (2, 1)
        assert {r["on"] for r in ctrl._rois.values()} == {str(tmp_path / "new.nii.gz")}
    else:
        if end == "leave":
            _save(tmp_path / "far.nii.gz", arr=_marked(), affine=np.diag([5.0, 5.0, 5.0, 1.0]))
            ctrl.nifti_show(tmp_path / "far.nii.gz")
        else:
            ctrl.show_derived(np.ones((3, 4, 5)), np.diag([3.0, 3.0, 3.0, 1.0]), name="other")
        assert not ctrl._rois and len(ctrl._roi_waiting) == 2 and _lies(ctrl._roi_waiting[roi]) == lies
        if end == "leave":
            ctrl.nifti_show(tmp_path / "a.nii.gz")
        else:
            ctrl.close_derived()
        now = _all_of(ctrl)
        assert now["shown"] == before["shown"] and now["waiting"] == before["waiting"]
        for name in before["shown"]:
            lying = _lies(ctrl._rois[name])
            assert lying == {n: before["rois"][name][n] for n in lying}
    assert ctrl._nifti_start is None and _parked(ctrl) == parked


def test_layers_that_could_come_back_wait_until_the_dialog_ends(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _with_waiting_work(ctrl, tmp_path, PREVIEWS[1])
    parked, ids = _parked(ctrl), ctrl._layers.ids()
    ctrl.nifti_reorient_begin()
    ctrl._park.update(ready=True, report={lay.id for lay in ctrl._park["layers"]})  # as kept work joins an image
    for matrix in PREVIEWS:
        ctrl.nifti_reorient_preview(matrix)
        assert ctrl._layers.ids() == ids and _parked(ctrl) == parked
    ctrl.nifti_reorient_cancel()
    assert ctrl._park is None and len(ctrl._layers.ids()) == len(ids) + 2  # the usual look


def test_a_failed_cancel_does_not_hold_back_what_waits(env, tmp_path, monkeypatch):
    ctrl = env
    ctrl._view = _Spy()
    _with_waiting_work(ctrl, tmp_path, PREVIEWS[1])
    ctrl.nifti_reorient_begin()

    def fail(*_args, **_kw):
        raise RuntimeError("no")

    monkeypatch.setattr(ctrl, "nifti_reorient_preview", fail)
    with pytest.raises(RuntimeError):
        ctrl.nifti_reorient_cancel()
    assert ctrl._nifti_start is None


def test_leaving_the_file_while_the_dialog_is_open_is_a_cancel(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    ctrl._layer_dirty.clear()  # no question about labels
    drawn = [r for r in ctrl._rois if ctrl._rois[r]["mask"] is not None]

    def lying():
        return {r: _plainly([ctrl._rois[r][n] for n in ("geometry", "axis", "index", "mask", "grid")]) for r in drawn}

    before = lying()
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(PREVIEWS[1])
    ctrl.nifti_show(tmp_path / "other0.nii.gz")
    assert len(ctrl._rois) == 1  # its own
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    assert lying() == before


def test_redrawn_roi_and_position_survive_more_previews_and_cancel(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    path = tmp_path / "draw.nii.gz"
    _save(path, arr=_marked())
    _open(ctrl, path)
    ctrl.viewer_api.layers.list_layers()
    lid = ctrl._add_array_layer(_marked(), A2, name="overlay")
    ctrl.on_viewer_jump(0, 0, 0)
    rid = ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=0)
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(LAS)
    shift = np.eye(4)
    shift[1, 3] = 2.0  # the left-right flip leaves this translation along Y unchanged
    ctrl.set_layer_transform(lid, shift)
    x, y, z = (int(v) for v in np.argwhere(ctrl._viewer_volume == 100.0)[0])
    ctrl.on_viewer_jump(x, y, z)
    ctrl.on_viewer_position_zero()
    ctrl._three_slices = False
    ctrl.on_viewer_roi_set("rect", (x, x, y, y), 2)
    assert ctrl._rois[rid]["n"] == 1
    ctrl.nifti_reorient_preview(PREVIEWS[1])
    ctrl.nifti_reorient_cancel()

    roi = ctrl._rois[rid]
    assert roi["n"] == ctrl._roi_voxels(roi) == 1
    assert roi["index"] == 3 and roi["axis"] == 2 and roi["mask"][1, 2]
    st = ctrl.state.viewer
    assert (st.x_index, st.y_index, st.z_index) == (1, 2, 3)
    assert np.allclose(ctrl.mosaic_center(), (A2 @ [1, 2, 3, 1])[:3])
    np.testing.assert_allclose(ctrl._layers.get(lid).transform, shift)


def test_what_is_made_during_the_dialog_stays_after_cancel(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(LAS)
    x, y, z = (int(v) for v in np.argwhere(ctrl._viewer_volume == 100.0)[0])
    roi = ctrl.set_roi("rect", (x, x, y, y), axis=2, index=z)
    ctrl.nifti_reorient_cancel()
    assert ctrl._rois[roi]["geometry"] == (1.0, 1.0, 2.0, 2.0) and ctrl._rois[roi]["index"] == 3


def _on_the_underlay(ctrl):
    """The value of the underlay under its crosshair (each voxel has its own), and whether this is another pixel
    than the voxel of the file alone gives."""
    cursor, render, shown = ctrl._ul_cursor, ctrl._ul_grid, ctrl._display_grid()
    st = ctrl.state.viewer
    middle = ul.view_index_of(shown.affine, (st.x_index, st.y_index, st.z_index), render.affine, render.shape)
    return float(ctrl._underlay["data"][cursor]), cursor != middle


def test_the_crosshair_keeps_its_place_on_a_finer_underlay(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    value, between = _on_the_underlay(ctrl)
    assert between
    ctrl.nifti_reorient_begin()
    for matrix in PREVIEWS:
        ctrl.nifti_reorient_preview(matrix)
        assert _on_the_underlay(ctrl) == (value, True)
    ctrl.on_viewer_jump(*(n - 1 for n in ctrl._ul_grid.shape))  # moved while the dialog is open: it stays there
    moved = _on_the_underlay(ctrl)
    assert moved[0] != value and moved[1]
    ctrl.nifti_reorient_cancel()
    assert _on_the_underlay(ctrl) == moved
    ctrl.nifti_reorient_apply_view(PREVIEWS[1])
    assert _on_the_underlay(ctrl) == moved


def test_an_underlay_chosen_or_removed_during_the_dialog_stays_so(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    for other in (tmp_path / "under.nii.gz", None):
        ctrl.nifti_reorient_begin()
        ctrl.nifti_reorient_preview(PREVIEWS[1])
        if other is None:
            ctrl.clear_underlay()
        else:
            ctrl.set_underlay_file(other)
        chosen = ctrl._underlay
        ctrl.nifti_reorient_preview(PREVIEWS[3])
        ctrl.nifti_reorient_cancel()
        assert ctrl._underlay is chosen and (chosen is None) == (other is None)


def test_reorient_is_refused_over_a_derived_image_and_changes_nothing(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    ctrl.show_derived(np.arange(60.0).reshape(3, 4, 5), np.diag([3.0, 3.0, 3.0, 1.0]), name="map")
    ctrl.set_roi("rect", (0, 1, 0, 1), axis=2, index=2)
    before = _all_of(ctrl)
    for call in (ctrl.nifti_reorient_begin, lambda: ctrl.nifti_reorient_preview(LAS),
                 lambda: ctrl.nifti_reorient_apply_view(LAS),
                 lambda: ctrl.nifti_reorient_save(LAS, tmp_path / "new.nii.gz")):
        with pytest.raises(ValueError, match="The image map is shown over the NIfTI file"):
            call()
        _same(_all_of(ctrl), before)
    ctrl.nifti_reorient_cancel()
    _same(_all_of(ctrl), before)
    assert not (tmp_path / "new.nii.gz").exists()


def test_a_roi_of_another_file_does_not_go_with_an_applied_correction(env, tmp_path):
    ctrl = env
    ctrl._view = _Spy()
    _furnish(ctrl, tmp_path)
    ctrl._layer_dirty.clear()
    other = min(ctrl._roi_waiting)
    grid = _plainly(ctrl._roi_waiting[other]["grid"])
    ctrl.nifti_reorient_apply_view(PREVIEWS[1])
    assert other in ctrl._roi_waiting
    ctrl.nifti_show(tmp_path / "other0.nii.gz")
    assert _plainly(ctrl._rois[other]["grid"]) == grid and ctrl._rois[other]["geometry"] == (0, 1, 0, 2)


def _study_with_work(ctrl, folder, matrix):
    """A study whose scan has a ROI, a label and a layer of a file, with the file a.nii.gz over it: a ROI on the
    file, and one of a derived image that waits on the grid ``matrix`` gives. Returns the ids of the last two."""
    _open_study(ctrl, folder)
    _draw(ctrl)
    grid = ctrl._display_grid()
    _save(folder / "layer.nii.gz", arr=np.ones(grid.shape, np.float32), affine=grid.affine)
    ctrl.add_nifti_layer(folder / "layer.nii.gz")
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_data[lid][1:3, 1:3, 1] = 1
    ctrl._keep_voxels_changed(lid)
    _save(folder / "a.nii.gz", arr=_marked())
    ctrl.nifti_show(folder / "a.nii.gz")
    shown = ctrl.set_roi("rect", (1, 2, 0, 3), axis=2, index=3)
    ctrl.show_derived(_marked(), ro.centered_affine(matrix, A2, (6, 7, 4)), name="map")
    waits = ctrl.set_roi("rect", (0, 1, 0, 2), axis=2, index=1)
    ctrl.close_derived()
    assert waits in ctrl._roi_waiting and shown in ctrl._rois
    return shown, waits


@pytest.mark.parametrize("end", ["cancel", "apply", "save", "leave", "derived", "close study", "keep", "quit"])
def test_the_kept_work_on_the_disk_knows_no_preview(make, tmp_path, end):
    ctrl, matrix = make(), PREVIEWS[1]
    shown, waits = _study_with_work(ctrl, tmp_path, matrix)
    closed = []
    ctrl._view.close_reorient_dialog = lambda: closed.append(True)
    ctrl.nifti_reorient_begin()  # what is due is written first
    before, files = _document(tmp_path), _everything(_work(tmp_path))
    kept = {r["id"]: r for r in before["rois"]}
    assert {shown, waits} < set(kept) and len(kept) == 3 and len(before["layers"]) == 2
    assert np.allclose(kept[shown]["grid"]["affine"], A2) and kept[waits]["geometry"] == [0, 1, 0, 2]
    for one in (*PREVIEWS, matrix):
        ctrl.nifti_reorient_preview(one)
        ctrl._keep_mark()
        _poll(ctrl)
        assert _everything(_work(tmp_path)) == files and ctrl._keep.changed  # still due
    if end == "save":
        ctrl.nifti_reorient_save(matrix, tmp_path / "new.nii.gz", {})
        _poll(ctrl)
        now = {r["id"]: r for r in _document(tmp_path)["rois"]}
        grid = ctrl._display_grid()
        assert now[shown]["where"] == "new.nii.gz" and np.allclose(now[shown]["grid"]["affine"], grid.affine)
        assert now[shown]["geometry"] == list(ctrl._rois[shown]["geometry"])
        for name in ("geometry", "axis", "index"):
            assert now[waits][name] == kept[waits][name]
        assert np.allclose(now[waits]["grid"]["affine"], kept[waits]["grid"]["affine"], atol=1e-5)
        assert _document(tmp_path)["layers"] == before["layers"]
        return
    if end == "cancel":
        ctrl.nifti_reorient_cancel()
    elif end == "apply":
        ctrl.nifti_reorient_apply_view(matrix)
    elif end == "leave":
        ctrl.close_external()
    elif end == "derived":
        ctrl.show_derived(np.ones((3, 4, 5)), np.diag([3.0, 3.0, 3.0, 1.0]), name="other")
    elif end == "close study":  # the file stays, its dialog goes
        ctrl.action_close_dataset()
        assert closed and ctrl.nifti_shown_path() and ctrl._nifti_matrix is None
    elif end == "keep":
        assert ctrl._keep_for_next_time() and closed
    else:
        ctrl._keep_leave(closing=True)
        assert closed
    assert ctrl._nifti_start is None
    if ctrl._keep is not None:
        assert ctrl._keep.changed or end == "keep"
        _poll(ctrl)
        assert not ctrl._keep.changed
    after = _document(tmp_path)
    if end == "leave":  # the scan is shown again
        assert after["rois"] == before["rois"] and len(after["layers"]) == 2
    else:
        assert after == before
    if end == "apply":  # also under another image, and when the file goes
        ctrl.show_derived(np.ones((3, 4, 5)), np.diag([3.0, 3.0, 3.0, 1.0]), name="other")
        _poll(ctrl)
        assert _document(tmp_path) == before
        ctrl.close_external(replaced=True)
        _poll(ctrl)
        assert _document(tmp_path)["rois"] == before["rois"]


@pytest.mark.parametrize("matrix", [LAS, PREVIEWS[1]], ids=["LAS", "turned"])
@pytest.mark.parametrize("redrawn", [False, True])
def test_a_roi_drawn_on_a_derived_image_after_apply_never_lies_on_the_file(make, tmp_path, matrix, redrawn):
    ctrl = make()
    shown, _ = _study_with_work(ctrl, tmp_path, PREVIEWS[1])
    ctrl.nifti_reorient_apply_view(matrix)
    lies = _lies(ctrl._rois[shown])
    corrected = np.array(ctrl._display_grid().affine)

    def cover():
        ctrl.show_derived(np.array(ctrl._viewer_volume), corrected, name="smooth")

    cover()
    assert _lies(ctrl._rois[shown]) == {**lies, "where": "a.nii.gz"}  # the ROI of the file is seen on it
    if redrawn:  # added on the file, drawn on the derived image
        ctrl.close_derived()
        ctrl.on_viewer_roi_add()
        roi = ctrl._active_roi_id
        cover()
        ctrl._roi_replace = roi
        assert ctrl.set_roi("rect", (0, 1, 0, 2), axis=2, index=1) == roi
        ctrl._roi_replace = None
    else:
        roi = ctrl.set_roi("rect", (0, 1, 0, 2), axis=2, index=1)
    drawn = _lies(ctrl._rois[roi])

    def on_the_disk():
        _poll(ctrl)
        kept = {r["id"]: r for r in _document(tmp_path)["rois"]}
        assert kept[roi]["geometry"] == [0, 1, 0, 2] and (kept[roi]["axis"], kept[roi]["index"]) == (2, 1)
        assert np.allclose(kept[roi]["grid"]["affine"], corrected)
        assert kept[shown]["geometry"] == [1, 2, 0, 3] and np.allclose(kept[shown]["grid"]["affine"], A2)

    def waits():
        assert roi in ctrl._roi_waiting and roi not in ctrl._rois and _lies(ctrl._roi_waiting[roi]) == drawn
        on_the_disk()

    on_the_disk()
    ctrl.close_derived()
    waits()
    assert _lies(ctrl._rois[shown]) == lies  # the file's own one is still the file's
    cover()
    assert _lies(ctrl._rois[roi]) == drawn and shown in ctrl._rois
    ctrl.close_derived()
    ctrl.close_external()
    ctrl.nifti_show(tmp_path / "a.nii.gz")  # corrected again, by way of its own header
    waits()
    assert _lies(ctrl._rois[shown]) == lies
    ctrl.nifti_reorient_apply_view(np.eye(4))
    waits()
    ctrl._keep_leave(closing=True)
    again = make()  # the next session, without the correction
    _open_study(again, tmp_path)
    again.nifti_show(tmp_path / "a.nii.gz")
    assert shown in again._rois and roi in again._roi_waiting


def test_the_dialog_does_not_open_while_work_is_still_being_saved(make, tmp_path, monkeypatch):
    from brkraw_viewer.app.controller import keeping

    ctrl = make()
    _study_with_work(ctrl, tmp_path, PREVIEWS[1])
    opened, go = [], threading.Event()

    def opener(controller):
        controller.nifti_reorient_begin()
        opened.append(True)

    ctrl._view.open_reorient_dialog = opener
    said = []
    monkeypatch.setattr(ctrl, "_say", said.append)
    monkeypatch.setattr(keeping, "_CLOSE_TIMEOUT", 0.05)
    ctrl._keep_save(ctrl._keep, leaving=True)
    store, real = ctrl._keep.store, ctrl._keep.store._save
    monkeypatch.setattr(store, "_save", lambda *a: (go.wait(30), real(*a))[1])
    ctrl.set_roi("rect", (0, 1, 1, 2), axis=2, index=0)
    try:
        ctrl.on_nifti_reorient()
        assert not opened and ctrl._nifti_start is None
        assert said == ["Reorient: your work is still being saved, try again in a moment"]
    finally:
        go.set()
    assert ctrl._keep.saver.flush(30)
    ctrl.on_nifti_reorient()
    assert opened and ctrl._nifti_start is not None
    ctrl.nifti_reorient_cancel()

    def full(*_a):
        raise OSError(errno.ENOSPC, "x")

    monkeypatch.setattr(store, "_save", full)  # a save that failed is over: nothing is written any more
    ctrl.set_roi("rect", (0, 1, 1, 2), axis=2, index=1)
    monkeypatch.setattr(keeping, "_CLOSE_TIMEOUT", 30.0)
    ctrl.on_nifti_reorient()
    assert len(opened) == 2
    ctrl.nifti_reorient_cancel()


def test_a_roi_drawn_during_the_dialog_is_written_after_it(make, tmp_path):
    ctrl = make()
    _study_with_work(ctrl, tmp_path, PREVIEWS[1])
    ctrl.nifti_reorient_begin()
    before = _document(tmp_path)
    ctrl.nifti_reorient_preview(LAS)
    x, y, z = (int(v) for v in np.argwhere(ctrl._viewer_volume == 100.0)[0])
    roi = ctrl.set_roi("rect", (x, x, y, y), axis=2, index=z)
    _poll(ctrl)
    assert _document(tmp_path) == before
    ctrl.nifti_reorient_apply_view(LAS)
    _poll(ctrl)
    now = {r["id"]: r for r in _document(tmp_path)["rois"]}
    assert now[roi]["geometry"] == [1, 1, 2, 2] and now[roi]["index"] == 3  # where the header puts it
    for old in before["rois"]:
        assert {**now[old["id"]], "active": None} == {**old, "active": None}  # the new one is the active one


# ---- window ----


def _position_widgets(section):
    return [*section._space_radios.values(), section._subject_type_combo, section._pose_primary_combo,
            section._pose_secondary_combo, *section._flip_checks, section._reset_button]


def _states(section):
    return {str(w.cget("state")) for w in _position_widgets(section)}


def _shown(gui, tmp_path, **kw):
    kw.setdefault("shape", (6, 6, 4))
    _save(tmp_path / "t.nii.gz", **kw)
    _open(gui.ctrl, tmp_path / "t.nii.gz")
    gui.root.update()
    return tmp_path / "t.nii.gz"


def test_position_is_off_and_reorient_on_only_while_a_file_is_the_image(gui, monkeypatch, tmp_path):
    section = gui.win.orientation
    monkeypatch.setattr(gui.ctrl.dataset, "reco_entries", lambda sid: [(1, "")])  # the scan can be loaded again
    buttons = [*section._space_radios.values(), *section._flip_checks, section._reset_button]
    assert str(section.reorient_button.cget("state")) == "disabled"
    assert {str(w.cget("state")) for w in buttons} == {"normal"}
    _shown(gui, tmp_path)
    for _ in range(2):
        assert _states(section) == {"disabled"} and str(section.reorient_button.cget("state")) == "normal"
        section.set_controls_enabled(True)  # what a new image does
        section.set_subject_enabled(True)
    text = "A NIfTI's orientation comes from its header. Use Reorient... to correct it."
    assert section.orient_lock_tip == text and {t.text for t in section._position_tips} == {text}
    section.set_controls_enabled(False)
    assert str(section.reorient_button.cget("state")) == "disabled"
    section.set_controls_enabled(True)
    gui.ctrl.close_external()
    assert gui.pump(lambda: gui.ctrl._viewer_volume is not None)
    gui.root.update()
    assert {str(w.cget("state")) for w in buttons} == {"normal"}
    assert str(section.reorient_button.cget("state")) == "disabled" and not section.orient_lock_tip


def test_a_nifti_layer_on_a_scan_leaves_the_position_free(gui, tmp_path):
    section = gui.win.orientation
    _save(tmp_path / "over.nii.gz", affine=np.eye(4))
    gui.ctrl.on_nifti_add_image(str(tmp_path / "over.nii.gz"))
    assert gui.pump(lambda: len(gui.ctrl._layers.ids()) == 2)
    for widget in _position_widgets(section)[2:]:
        assert str(widget.cget("state")) != "disabled", widget
    assert str(section.reorient_button.cget("state")) == "disabled"


def test_reorient_is_gray_over_a_derived_image(gui, tmp_path):
    _shown(gui, tmp_path)
    section, plain = gui.win.orientation, np.array(gui.ctrl._viewer_volume)

    def cover():
        gui.ctrl.show_derived(np.ones((3, 4, 5)), np.diag([3.0, 3.0, 3.0, 1.0]), name="map")
        gui.root.update()

    cover()
    for _ in range(2):
        assert _states(section) == {"disabled"} == {str(section.reorient_button.cget("state"))}
        assert "The image map is shown over" in section._reorient_tip.text
        assert "Reorient" not in section.orient_lock_tip
        section.set_controls_enabled(True)
    gui.ctrl.close_derived()
    assert str(section.reorient_button.cget("state")) == "normal" and "Correct" in section._reorient_tip.text
    dlg = _dialog(gui)
    dlg.act_p1.set("Foot")
    dlg.update()
    assert not np.array_equal(gui.ctrl._viewer_volume, plain)
    cover()  # an extension shows its image while the dialog is open: as Cancel
    assert not dlg.winfo_exists() and gui.ctrl._derived_name == "map" and gui.ctrl._nifti_start is None
    gui.ctrl.close_derived()
    assert np.array_equal(gui.ctrl._viewer_volume, plain)


def _dialog(gui):
    gui.win.orientation.reorient_button.invoke()
    gui.root.update()
    return gui.win.reorient_dialog


def test_reorient_dialog_previews_and_cancel_restores(gui, tmp_path):
    _shown(gui, tmp_path)
    base_vol = np.array(gui.ctrl._viewer_volume)
    dlg = _dialog(gui)
    assert str(dlg.file_label.cget("text")) == "File: t.nii.gz"
    assert dlg.message.get() == ro.NO_CHANGE_TEXT
    assert not hasattr(dlg, "notes_label")
    assert dlg._save_tip.widget is dlg.save_button and "original" in dlg._save_tip.text
    dlg.tabs.select(1)
    gui.root.update()
    assert dlg.code.get() == "RAS" and np.array_equal(gui.ctrl._viewer_volume, base_vol)
    dlg.code.set("LAS")
    dlg.update()
    assert dlg.message.get() == "mirror: left and right swap"
    assert np.allclose(np.diag(dlg.matrix)[:3], [-1, 1, 1])
    assert np.array_equal(np.array(gui.ctrl._viewer_volume), base_vol[::-1])
    dlg.code.set("RLS")
    dlg.update()
    assert dlg.matrix is None and str(dlg.save_button.cget("state")) == "disabled"
    dlg.on_cancel()
    assert np.array_equal(np.array(gui.ctrl._viewer_volume), base_vol) and not dlg.winfo_exists()


def test_the_dialog_goes_when_its_study_does_and_when_it_cannot_open(gui, monkeypatch, tmp_path):
    _shown(gui, tmp_path)
    plain = np.array(gui.ctrl._viewer_volume)
    dlg = _dialog(gui)
    dlg.tabs.select(1)
    dlg.code.set("LAS")
    gui.root.update()
    assert not np.array_equal(gui.ctrl._viewer_volume, plain)
    gui.ctrl._nifti_reorient_stop()
    assert not dlg.winfo_exists() and np.array_equal(gui.ctrl._viewer_volume, plain)
    monkeypatch.setattr(gui.ctrl, "nifti_reorient_notes", lambda: 1 / 0)
    gui.ctrl.on_nifti_reorient()
    assert gui.ctrl._nifti_start is None and gui.win.reorient_dialog is None


def test_dialog_names_what_lies_on_the_file(gui, tmp_path):
    _shown(gui, tmp_path)
    grid = gui.ctrl._display_grid()
    gui.ctrl._add_array_layer(np.ones(grid.shape, np.uint8), grid.affine, name="lesion", kind="label")
    gui.ctrl.overlays_api.set_param("my-extension", "xy", np.zeros((6, 6)))
    dlg = _dialog(gui)
    text = str(dlg.notes_label.cget("text"))
    assert text == "\n".join(gui.ctrl.nifti_reorient_notes())
    assert "Goes with it: lesion" in text and "removed: what my-extension drew" in text
    before = _all_of(gui.ctrl)
    dlg.tabs.select(1)
    for code in ("LAS", "ASR", "RAS", "LPS"):
        dlg.code.set(code)
        gui.root.update()
    assert gui.ctrl.overlays_api.owners() == []
    dlg.top.tk.call(dlg.top.protocol("WM_DELETE_WINDOW"))  # closing the window is Cancel
    assert not dlg.winfo_exists() and gui.ctrl.overlays_api.owners() == ["my-extension"]
    _same(_all_of(gui.ctrl), before)


def test_dialog_opens_with_the_applied_correction_and_goes_with_its_file(gui, tmp_path):
    path = _shown(gui, tmp_path)
    base_vol = np.array(gui.ctrl._viewer_volume)
    dlg = _dialog(gui)
    dlg.act_p1.set("Foot")
    dlg.update()
    corrected = np.array(gui.ctrl._viewer_volume)
    assert not np.array_equal(corrected, base_vol)
    dlg.on_apply_view()
    dlg = _dialog(gui)
    assert dlg.act_p1.get() == "Foot" and np.array_equal(gui.ctrl._viewer_volume, corrected)
    dlg.act_p1.set("Head")
    dlg.update()
    _save(tmp_path / "other.nii.gz", shape=(5, 5, 3))
    gui.ctrl.nifti_show(tmp_path / "other.nii.gz")
    assert not dlg.winfo_exists()
    gui.ctrl.nifti_show(path)
    assert np.array_equal(gui.ctrl._viewer_volume, corrected)


def test_save_as_refuses_a_taken_name_and_tells_a_failure(gui, monkeypatch, tmp_path):
    from brkraw_viewer.ui.windows import reorient_dialog as rd

    src = _shown(gui, tmp_path, shape=(6, 6, 4, 3))
    before = _sha(src)
    dlg = _dialog(gui)
    dlg.act_p2.set("Supine")
    dlg.update()
    choice = [str(src)]
    monkeypatch.setattr(rd.filedialog, "asksaveasfilename", lambda **kw: choice[0])
    dlg.on_save()
    assert "original file" in dlg.message.get() and dlg.winfo_exists()
    taken = tmp_path / "taken.nii.gz"
    taken.write_bytes(b"x")
    ro.sidecar_of(taken).write_text("y")
    choice[0] = str(tmp_path / "taken")  # a name without its ending
    dlg.on_save()
    assert dlg.message.get() == ("taken.nii.gz and taken.json are already there, and Save as... replaces nothing. "
                                 "Choose another name.")
    assert taken.read_bytes() == b"x" and ro.sidecar_of(taken).read_text() == "y"
    out = tmp_path / "new.nii.gz"
    choice[0] = str(out)
    real = ro.os.fsync

    def full(_fd):
        raise OSError(errno.ENOSPC, "x")

    monkeypatch.setattr(ro.os, "fsync", full)
    dlg.on_save()
    assert "is full" in dlg.message.get() and not out.exists() and not ro.sidecar_of(out).exists()
    assert str(dlg.save_button.cget("state")) == "normal"
    monkeypatch.setattr(ro.os, "fsync", real)
    dlg.on_save()
    gui.root.update()
    assert not dlg.winfo_exists() and gui.ctrl.nifti_shown_path() == str(out) and _sha(src) == before
    assert json.loads(ro.sidecar_of(out).read_text())["ActualPose"] == "Head_Supine"
    assert gui.win.nifti_nav.selected_path() == str(out)
    assert not list(tmp_path.glob("reorient-unfinished-*"))


@pytest.mark.parametrize("name", ["new.nii.gz", "new.json"])
@pytest.mark.parametrize("kind", ["file", "folder", "link to a file", "link to the original", "link without a target",
                                  "link to itself"])
def test_whatever_stands_at_one_of_the_two_names_is_refused(tmp_path, name, kind):
    src, path = tmp_path / "t.nii.gz", tmp_path / name
    _save(src)
    (tmp_path / "target").write_bytes(b"target")
    if kind == "file":
        path.write_bytes(b"earlier")
    elif kind == "folder":
        path.mkdir()
    else:
        path.symlink_to({"link to a file": "target", "link to the original": src.name,
                         "link without a target": "gone", "link to itself": name}[kind])
    before = _everything(tmp_path)
    with pytest.raises(ValueError, match="Choose another name.") as err:
        ro.save_reoriented(src, tmp_path / "new.nii.gz", LAS)
    assert name in str(err.value) and _everything(tmp_path) == before


@pytest.fixture(params=(1.0, 2.0), ids=("100", "200"))
def scaled_gui(request, monkeypatch, tmp_path, gui_gate):
    from test_frame_row_fits_gui import _scaled_tk
    from test_paint_tool_gui import _destroy_root, _open_window, _setup_window

    stores = _setup_window(monkeypatch, tmp_path)
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(tk, "Tk", _scaled_tk(request.param))
    g = _open_window(tmp_path)
    try:
        yield g
    finally:
        _destroy_root(g.root)
        for store in stores:
            store.clear()


def _whole(widget, frame):
    """Every mapped widget below ``widget`` has the size it asks for and lies inside ``frame``."""
    right, bottom = frame.winfo_rootx() + frame.winfo_width(), frame.winfo_rooty() + frame.winfo_height()
    for child in widget.winfo_children():
        if not child.winfo_ismapped() or isinstance(child, tk.Toplevel):
            continue
        assert child.winfo_width() >= child.winfo_reqwidth() and child.winfo_height() >= child.winfo_reqheight(), child
        assert child.winfo_rootx() + child.winfo_width() <= right, child
        assert child.winfo_rooty() + child.winfo_height() <= bottom, child
        _whole(child, frame)


def test_section_and_dialog_are_whole(scaled_gui, tmp_path):
    gui, folder = scaled_gui, tmp_path / ("a_long_folder_name_" * 4)
    folder.mkdir()
    path = folder / ("sub-01_ses-02_task-rest_acq-highres_run-01_desc-preproc_" + "x" * 60 + ".nii.gz")
    _save(path)
    gui.ctrl.nifti_show(path)
    gui.root.update()
    width, wanted = gui.win.sidebar_width(), gui.win._left.winfo_reqwidth()
    section = gui.win.orientation
    section.set_expanded(True)
    for _ in range(6):
        gui.root.update()
    assert gui.win.sidebar_width() == width and gui.win._left.winfo_reqwidth() <= wanted
    _whole(section.frame, section)
    dlg = _dialog(gui)
    for tab in (0, 1):
        dlg.tabs.select(tab)
        for _ in range(4):
            gui.root.update()
        _whole(dlg.top, dlg.top)
    assert dlg.file_label.winfo_height() < 2 * dlg.save_button.winfo_height()  # one line
    assert dlg.top.winfo_rootx() + dlg.top.winfo_width() <= gui.root.winfo_screenwidth()
    dlg.on_cancel()


#: flips, exchanges of axes and a turn made of both, as axis codes read from the RAS file
CORRECTIONS = ("LAS", "RPS", "RAI", "ARS", "SAR", "RSA", "PSL")


def _measured(ctrl, roi_id):
    """The voxels of the file a ROI measures, by their values (each voxel of the file has its own)."""
    roi = ctrl._rois[roi_id]
    first, last = ctrl._roi_range(roi)
    found: set = set()
    for index in range(first, last + 1):
        values = np.take(ctrl._viewer_volume, index, roi["axis"])[roi["mask"]].tolist()
        found.update(values)
    assert roi["n"] == len(found)
    return found


def _draw_on(ctrl, folder, source, shape, axis):
    """A ROI of ``shape`` across ``axis``, drawn on the file, on an underlay twice as fine whose voxel centers
    fall between the file's (voxel i of the file lies at pixel 2i + 0.5), or on a mosaic tile over it."""
    geometry = (1.0, 2.0, 1.0, 2.0) if shape == "rect" else (1.5, 1.5, 1.5, 1.5)
    if source != "file":
        fine = np.diag([1.0, 1.0, 1.0, 1.0])
        fine[:3, 3] = -0.5
        _save(folder / "fine.nii.gz", arr=np.zeros((12, 14, 10), np.float32), affine=fine)
        ctrl.set_underlay_file(folder / "fine.nii.gz")
        ctrl._render_viewer_views()
    if source == "file":
        return ctrl.set_roi(shape, geometry, axis=axis, index=1, thickness=3)
    if source == "underlay":
        ctrl.on_viewer_jump(3, 3, 3)
        ctrl.on_viewer_roi_set(shape, geometry, axis)
    else:
        ctrl.on_viewer_tile_roi_set(shape, geometry, axis, 1)
    return ctrl._active_roi_id


@pytest.mark.parametrize("code", CORRECTIONS)
@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("source", ["file", "underlay", "tile"])
@pytest.mark.parametrize("shape", ["rect", "ellipse"])
def test_a_correction_never_changes_which_voxels_a_roi_measures(env, tmp_path, shape, source, axis, code):
    ctrl = env
    ctrl._view = _Spy()
    values = np.arange(6 * 7 * 5, dtype=np.float32).reshape(6, 7, 5)
    _save(tmp_path / "a.nii.gz", arr=values)
    _save(tmp_path / "b.nii.gz", arr=values)
    _open(ctrl, tmp_path / "a.nii.gz")
    roi = _draw_on(ctrl, tmp_path, source, shape, axis)
    want = _measured(ctrl, roi)
    assert len(want) >= 4
    matrix = ro.axes_matrix(A2, code)

    def same():
        assert _measured(ctrl, roi) == want

    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(matrix)
    same()
    ctrl.nifti_reorient_preview(ro.axes_matrix(A2, "SAR"))
    same()
    ctrl.nifti_reorient_preview(matrix)
    same()
    ctrl.nifti_reorient_cancel()
    same()
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_apply_view(matrix)
    same()
    ctrl.viewer_api.rois.selected = roi
    if ctrl._rois[roi]["view"] is None:  # a change of the thickness alone keeps the voxels too
        thickness = ctrl._rois[roi]["thickness"]
        ctrl.viewer_api.rois.update(roi, thickness=thickness)
        same()
    ctrl.nifti_show(tmp_path / "b.nii.gz")  # the file goes, and comes back with its correction
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    same()
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_save(matrix, tmp_path / "new.nii.gz", {})
    same()


@pytest.mark.parametrize("source", ["underlay", "tile"])
@pytest.mark.parametrize("end", ["apply", "save", "cancel"])
def test_the_kept_roi_measures_the_same_voxels_after_opening_again(make, tmp_path, end, source):
    ctrl, matrix = make(), ro.axes_matrix(A2, "PSL")
    _open_study(ctrl, tmp_path)
    _save(tmp_path / "a.nii.gz", arr=np.arange(6 * 7 * 5, dtype=np.float32).reshape(6, 7, 5))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    roi = _draw_on(ctrl, tmp_path, source, "rect", 1)
    want = _measured(ctrl, roi)
    ctrl.nifti_reorient_begin()
    ctrl.nifti_reorient_preview(matrix)
    if end == "apply":
        ctrl.nifti_reorient_apply_view(matrix)
    elif end == "save":
        ctrl.nifti_reorient_save(matrix, tmp_path / "new.nii.gz", {})
    else:
        ctrl.nifti_reorient_cancel()
    assert _measured(ctrl, roi) == want
    ctrl._keep_leave(closing=True)
    if ctrl._keep is not None:
        _poll(ctrl)
    again = make()
    _open_study(again, tmp_path)
    again.nifti_show(tmp_path / ("new.nii.gz" if end == "save" else "a.nii.gz"))
    again._render_viewer_views()
    assert _measured(again, roi) == want
