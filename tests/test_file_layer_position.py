"""A NIfTI file on the grid of a scan of the study lies on that scan and goes with the position (controller, no Tk).

The study is made on disk and read by brkraw, so every affine is one brkraw writes; it records Quadruped,
Head_Supine. Each voxel of a scan has its own value, so "lies on the scan" is checked voxel by voxel in the
world. Scan 1 (6 x 5 x 4) is shown, scan 2 has another grid, scan 3 (4 x 4 x 4) lies centered in the magnet.
"""
from __future__ import annotations

import dataclasses
import json
import shutil
import struct
import time
from pathlib import Path
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.nifti_mode import _pose_link
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest
from synth_study import make_study

SCANS = {  # matrix, field of view (mm), slice distance, center of the first voxel
    1: ((6, 5, 4), (12.0, 15.0), 1.5, (-7.0, 3.0, 11.0)),
    2: ((5, 4, 3), (10.0, 10.0), 2.0, (-3.0, -9.0, 4.0)),
    3: ((4, 4, 4), (8.0, 8.0), 2.0, (-3.0, -3.0, -3.0)),
}
SPACES = ("raw", "scanner", "recorded", "now")
KINDS = ("image", "label", "underlay")
POSES = tuple(f"{end}_{side}" for end in ("Head", "Foot") for side in ("Supine", "Prone", "Left", "Right"))
SAID = "On the grid of scan 1: follows the position."


def _set(path: Path, name: str, value: str) -> None:
    """Replace one parameter of a parameter file."""
    head, found, tail = path.read_text(encoding="utf-8").partition(f"##${name}=")
    assert found, name
    path.write_text(f"{head}{found}{value}{tail[tail.index(chr(10) + '##'):]}", encoding="utf-8")


def _study(root: Path, scans=None) -> Path:
    scans = SCANS if scans is None else scans
    make_study(root, {sid: ("FLASH", 1) for sid in scans})
    for sid, ((nx, ny, nz), fov, step, first) in scans.items():
        visu, method = root / str(sid) / "pdata" / "1" / "visu_pars", root / str(sid) / "method"
        _set(visu, "VisuCoreSize", f"( 2 )\n{nx} {ny}")
        _set(visu, "VisuCoreExtent", f"( 2 )\n{fov[0]} {fov[1]}")
        _set(visu, "VisuCoreFrameCount", str(nz))
        _set(visu, "VisuCoreFrameType", f"( {nz} )\n" + " ".join(["MAGNITUDE_IMAGE"] * nz))
        _set(visu, "VisuCoreOrientation", f"( {nz}, 9 )\n" + " ".join(["1 0 0 0 1 0 0 0 1"] * nz))
        _set(visu, "VisuCorePosition", f"( {nz}, 3 )\n" + " ".join(
            f"{first[0]} {first[1]} {first[2] + k * step}" for k in range(nz)))
        visu.write_text(visu.read_text(encoding="utf-8").replace("##END=", (
            f"##$VisuFGOrderDescDim=1\n##$VisuFGOrderDesc=( 1 )\n({nz}, <FG_SLICE>, <>, 0, 0)\n##END=")),
            encoding="utf-8")
        _set(method, "PVM_Matrix", f"( 2 )\n{nx} {ny}")
        _set(method, "PVM_SPackArrNSlices", f"( 1 )\n{nz}")
        _set(method, "PVM_SPackArrSliceDistance", f"( 1 )\n{step}")
        _set(method, "PVM_SliceThick", str(step))
        count = nx * ny * nz
        (root / str(sid) / "pdata" / "1" / "2dseq").write_bytes(struct.pack(f"<{count}h", *range(count)))
    return root


class _View:
    def __init__(self):
        self.said = []

    def set_status(self, text):
        self.said.append(text)

    def status_text(self):
        return self.said[-1] if self.said else ""

    def __getattr__(self, name):
        return lambda *a, **k: None


def _clear():
    for store in (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans):
        store.clear()


def _controller(asked=None) -> ViewerController:
    """A controller whose worker answers at once; ``asked`` collects the requests. With a list in ``ctrl.waiting``
    the requests wait there for ``_arrive``."""
    ctrl = ViewerController()
    ctrl.waiting = None

    def submit(req):
        if asked is not None:
            asked.append(req)
        if ctrl.waiting is not None:
            ctrl.waiting.append(req)
        elif isinstance(req, LoadVolumeRequest):
            out = []
            convert_worker._process_load_volume(req, SimpleNamespace(put=out.append))
            answer = {"viewer-load": ctrl._on_volume_result, "scanlayer": ctrl._on_scan_layer_result,
                      "underlay": ctrl._on_underlay_result}
            next((f for name, f in answer.items() if req.job_id.startswith(name)), ctrl._on_volume_result)(out[0])

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
    ctrl._view = _View()
    ctrl.start_keeping_work()
    return ctrl


def _arrive(ctrl):
    """The worker answers what waited, and at once from then on."""
    waiting, ctrl.waiting = ctrl.waiting, None
    for req in waiting:
        ctrl._worker.submit(req)


def _open(ctrl, path):
    assert ctrl.action_open_dataset(path)
    if ctrl.state.dataset.selected_scan_id is None:
        ctrl.action_select_scan(1)
    if ctrl.state.viewer.space != "subject_ras":
        ctrl.on_viewer_space_change("subject_ras")
    assert ctrl._viewer_raw_volume is not None
    return ctrl


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    config = viewer_config.default_viewer_config()
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: config)
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: loader.get_scan(sid))
    _study(tmp_path / "study")
    made = []

    def go(asked=None, study="study"):
        _clear()
        made.append(_controller(asked))
        return _open(made[-1], tmp_path / study)

    yield go
    for ctrl in made:
        ctrl._keep_leave()
    _clear()


def _pose(ctrl, pose):
    ctrl.on_viewer_subject_change("Quadruped", *pose.split("_"))


def _written(ctrl, space, scan=1, pose="Head_Prone"):
    """The affine brkraw writes for a scan; "now": subject_ras by ``pose``."""
    kw = {"space": "subject_ras" if space in ("recorded", "now") else space}
    if space == "now":
        kw.update(override_subject_type="Quadruped", override_subject_pose=pose)
    return np.array(ctrl.dataset.get_scan(scan).get_affine(1, **kw), dtype=float)


def _values(scan=1):
    shape = SCANS[scan][0]
    return np.arange(int(np.prod(shape)), dtype=np.int16).reshape(shape, order="F")


def _save(path, data, affine):
    image = nib.Nifti1Image(data, affine)
    image.header.set_sform(affine, code=1)
    nib.save(image, str(path))
    return path


def _load(ctrl, path, kind):
    """The file as a layer or the underlay; returns the layer id (None: the underlay)."""
    if kind == "underlay":
        ctrl.set_underlay_file(path)
        return None
    return ctrl.add_nifti_layer(path) if kind == "image" else ctrl.add_nifti_label_layer(path)


def _drawn(ctrl, lid):
    if lid is None:
        return ctrl._underlay["data"], ctrl._underlay["affine"]
    return ctrl._layer_data[lid], ctrl._layers.get(lid).placed_affine


def _places(data, affine):
    """World position of every voxel, in the order of the values (each value is there once)."""
    index = np.array(np.unravel_index(np.argsort(np.asarray(data).ravel()), np.shape(data)))
    return (np.asarray(affine) @ np.vstack([index, np.ones(index.shape[1])]))[:3].T


def _scan_places(ctrl):
    return _places(ctrl._viewer_raw_volume, ctrl._viewer_raw_affine)


def _assert_on_scan(ctrl, lid):
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(_scan_places(ctrl), abs=1e-3)


def _reordered(data, affine):
    """The same picture with its voxels in another order, as another program saves it."""
    turn = np.array([[1, 1], [2, -1], [0, 1]], dtype=float)
    return nib.orientations.apply_orientation(data, turn), affine @ nib.orientations.inv_ornt_aff(turn, data.shape)


# ----- P1, P5 -----


def test_the_scan_is_what_was_written(make):
    ctrl = make()
    assert np.array_equal(ctrl._viewer_raw_volume, _values())
    assert ctrl._viewer_raw_affine == pytest.approx(_written(ctrl, "recorded"))
    grids = [_written(ctrl, space) for space in SPACES]
    assert not any(np.allclose(a, b) for i, a in enumerate(grids) for b in grids[:i])


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("space", SPACES)
def test_a_file_of_the_scan_lies_on_it_in_the_position_now_set(make, tmp_path, space, kind):
    ctrl = make()
    _pose(ctrl, "Head_Prone")
    path = _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, space))
    before = path.read_bytes()
    lid = _load(ctrl, path, kind)
    _assert_on_scan(ctrl, lid)
    said = ctrl._view.said[-1]
    assert (said == SAID) if space != "now" else ("On the grid" not in said)
    data = _drawn(ctrl, lid)[0]
    assert np.array_equal(np.unique(data), np.arange(120)) and path.read_bytes() == before


def test_a_file_converted_by_brkraw(make, tmp_path):
    ctrl = make()
    _pose(ctrl, "Head_Prone")
    image = ctrl.dataset.get_scan(1).convert(1, space="scanner")
    nib.save(image, str(tmp_path / "converted.nii.gz"))
    _assert_on_scan(ctrl, ctrl.add_nifti_layer(tmp_path / "converted.nii.gz"))


def test_a_file_of_another_scan_lies_on_that_scan(make, tmp_path):
    ctrl = make()
    lid = ctrl.add_nifti_layer(_save(tmp_path / "b.nii.gz", _values(2), _written(ctrl, "scanner", 2)))
    assert "On the grid of scan 2: follows the position." in ctrl._view.said[-1]
    _pose(ctrl, "Foot_Left")
    ctrl.on_viewer_flip_change("y", True)
    where = _places(*_drawn(ctrl, lid))
    ctrl.action_select_scan(2)
    assert where == pytest.approx(_scan_places(ctrl), abs=1e-3)


def test_it_is_said_also_when_the_space_changes_with_the_loading(make, tmp_path):
    ctrl = make()
    path = _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "raw"))
    ctrl.on_viewer_space_change("scanner")
    ctrl.on_viewer_layer_add_nifti(path)
    assert ctrl.state.viewer.space == "subject_ras" and ctrl._view.said[-1] == SAID
    _assert_on_scan(ctrl, ctrl._layers.ids()[-1])
    ctrl.action_select_scan(2)
    assert "On the grid" not in ctrl._view.said[-1]


# ----- P2 -----


@pytest.mark.parametrize("kind", KINDS)
def test_voxels_in_another_order_count(make, tmp_path, kind):
    ctrl = make()
    _pose(ctrl, "Head_Prone")
    data, affine = _reordered(_values(), _written(ctrl, "scanner"))
    assert data.shape != _values().shape
    lid = _load(ctrl, _save(tmp_path / "r.nii.gz", data, affine), kind)
    _assert_on_scan(ctrl, lid)
    _pose(ctrl, "Foot_Right")
    _assert_on_scan(ctrl, lid)


@pytest.mark.parametrize("kind", KINDS)
def test_two_placements_that_fit_leave_the_file_where_it_is(make, tmp_path, kind):
    ctrl = make()
    ctrl.action_select_scan(3)  # centered: a half turn gives the same grid
    data, affine = _reordered(_values(3), _written(ctrl, "recorded", 3))
    lid = _load(ctrl, _save(tmp_path / "c.nii.gz", data, affine), kind)
    where = _places(data, affine)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(where, abs=1e-3)
    _pose(ctrl, "Head_Prone")
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(where, abs=1e-3)
    # in the order of the scan it is the scan's own
    lid = _load(ctrl, _save(tmp_path / "d.nii.gz", _values(3), _written(ctrl, "recorded", 3)), kind)
    _assert_on_scan(ctrl, lid)


# ----- P3 -----


@pytest.mark.parametrize("kind", KINDS)
def test_it_goes_with_every_change_and_comes_back_exactly(make, tmp_path, kind):
    ctrl = make()
    lid = _load(ctrl, _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "scanner")), kind)
    first = np.array(_drawn(ctrl, lid)[1])
    for step in (lambda: _pose(ctrl, "Head_Prone"), lambda: ctrl.on_viewer_flip_change("x", True),
                 lambda: ctrl.on_viewer_subject_change("Biped", "Foot", "Left"),
                 lambda: ctrl.on_viewer_flip_change("z", True), lambda: ctrl.on_viewer_flip_change("x", False),
                 lambda: ctrl.on_viewer_flip_change("z", False), ctrl.on_viewer_subject_reset):
        step()
        _assert_on_scan(ctrl, lid)
    assert _drawn(ctrl, lid)[1] == pytest.approx(first, abs=1e-9)


@pytest.mark.parametrize("kind", KINDS)
def test_behind_a_shown_file_it_goes_with_the_scan(make, tmp_path, kind):
    ctrl = make()
    lid = _load(ctrl, _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "raw")), kind)
    ctrl.nifti_show(_save(tmp_path / "other.nii.gz", np.ones((3, 3, 3), np.int16), np.eye(4)))
    _pose(ctrl, "Head_Prone")
    ctrl.on_viewer_flip_change("y", True)
    ctrl.action_select_scan(1)
    _assert_on_scan(ctrl, lid)


def test_an_edited_label_file_still_goes_with_the_scan(make, tmp_path):
    ctrl = make()
    lid = ctrl.add_nifti_label_layer(_save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "scanner")))
    ctrl._keep_changed_in_place(lid)  # it is not what the file holds any more
    _pose(ctrl, "Head_Prone")
    _assert_on_scan(ctrl, lid)


# ----- P4 -----


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("what", ["template", "shifted", "cropped", "shifted in another pose"])
def test_a_file_of_no_scan_stays_where_its_affine_puts_it(make, tmp_path, what, kind):
    ctrl = make()
    data, affine = _values(), _written(ctrl, "recorded")
    if what == "template":
        affine = np.diag([2.0, 3.0, 1.5, 1.0])
    elif what == "shifted":
        affine[0, 3] += 0.01
    elif what == "cropped":
        data = data[:, :, :3]
    else:
        affine = _written(ctrl, "now", pose="Foot_Left")
        affine[1, 3] += 0.01
    lid = _load(ctrl, _save(tmp_path / "scan1.nii.gz", data, affine), kind)
    where = _places(data, affine)
    assert "On the grid" not in ctrl._view.said[-1]
    for change in (lambda: None, lambda: _pose(ctrl, "Head_Prone"), lambda: ctrl.on_viewer_flip_change("x", True)):
        change()
        assert _places(*_drawn(ctrl, lid)) == pytest.approx(where, abs=1e-3)


# ----- while the next image is loading -----


def _second_reco(root):
    """Reco 2 of scan 1: another matrix at another place, 4 x 3 x 4."""
    folder = root / "1" / "pdata" / "2"
    shutil.copytree(root / "1" / "pdata" / "1", folder)
    _set(folder / "visu_pars", "VisuCoreSize", "( 2 )\n4 3")
    _set(folder / "visu_pars", "VisuCoreExtent", "( 2 )\n12.0 12.0")
    places = " ".join(f"-5.0 -8.0 {6 + 1.5 * k}" for k in range(4))
    _set(folder / "visu_pars", "VisuCorePosition", f"( 4, 3 )\n{places}")
    (folder / "2dseq").write_bytes(struct.pack("<48h", *range(48)))


def _reco_affine(ctrl, at, space):
    return np.array(ctrl.dataset.get_scan(at[0]).get_affine(at[1], space=space), dtype=float)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("to, shape", [((2, 1), (5, 4, 3)), ((1, 2), (4, 3, 4))])
def test_a_file_opened_while_the_next_image_loads(make, tmp_path, to, shape, kind):
    """Of a scan the image of the reco before is held until then: its shape is not that of the selected one."""
    _second_reco(tmp_path / "study")
    for own_shape, space in (((6, 5, 4), "scanner"), (shape, "scanner"), (shape, "raw")):
        ctrl = make()
        ctrl.waiting = []
        if to[0] != 1:
            ctrl.action_select_scan(to[0])
        else:
            ctrl.action_select_reco(to[1])
        assert ctrl.waiting
        if to[0] == 1:  # another scan clears the picture, another reco leaves it until the new one is there
            assert ctrl._viewer_raw_volume.shape[:3] == (6, 5, 4)
        assert (ctrl.state.dataset.selected_scan_id, ctrl.state.dataset.selected_reco_id) == to
        data = np.arange(int(np.prod(own_shape)), dtype=np.int16).reshape(own_shape, order="F")
        affine = _reco_affine(ctrl, to, space)
        lid = _load(ctrl, _save(tmp_path / "a.nii.gz", data, affine), kind)
        mine = own_shape == shape
        there = _places(data, _reco_affine(ctrl, to, "subject_ras") if mine else affine)
        assert not np.allclose(_places(data, affine), _places(data, _reco_affine(ctrl, to, "subject_ras")), atol=0.5)
        assert any("On the grid" in line for line in ctrl._view.said) is mine
        assert _places(*_drawn(ctrl, lid)) == pytest.approx(there, abs=1e-3)
        _arrive(ctrl)
        assert ctrl._viewer_raw_volume.shape[:3] == shape
        assert _places(*_drawn(ctrl, lid)) == pytest.approx(there, abs=1e-3)
        _pose(ctrl, "Head_Prone")
        if mine:
            _assert_on_scan(ctrl, lid)
        else:
            assert _places(*_drawn(ctrl, lid)) == pytest.approx(there, abs=1e-3)
        if lid is None:
            ctrl.clear_underlay()
        else:
            ctrl._remove_layer(lid)
        ctrl.on_viewer_subject_reset()
        ctrl.action_close_dataset()


@pytest.mark.parametrize("kind", KINDS)
def test_the_shape_of_a_derived_image_is_not_that_of_the_scan(make, tmp_path, kind):
    ctrl = make()
    data, affine = np.arange(27, dtype=np.int16).reshape(3, 3, 3), _written(ctrl, "scanner")
    ctrl.show_derived(np.ones((3, 3, 3), np.float32), np.eye(4), name="mean")
    ctrl.waiting = []
    ctrl.action_select_reco(1)
    assert ctrl.derived_name is None and ctrl._viewer_raw_volume.shape == (3, 3, 3)
    lid = _load(ctrl, _save(tmp_path / "a.nii.gz", data, affine), kind)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(_places(data, affine), abs=1e-3)
    _arrive(ctrl)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(_places(data, affine), abs=1e-3)


def _two_packs(root):
    """Scan 1 with two slice packs, 6 x 5 x 4 and 6 x 5 x 3, at different places."""
    visu, method = root / "1" / "pdata" / "1" / "visu_pars", root / "1" / "method"
    places = [(-7.0, 3.0, 11.0 + 1.5 * k) for k in range(4)] + [(-4.0, -9.0, -20.0 + 1.5 * k) for k in range(3)]
    _set(visu, "VisuCoreFrameCount", "7")
    _set(visu, "VisuCoreFrameType", "( 7 )\n" + " ".join(["MAGNITUDE_IMAGE"] * 7))
    _set(visu, "VisuCoreOrientation", "( 7, 9 )\n" + " ".join(["1 0 0 0 1 0 0 0 1"] * 7))
    _set(visu, "VisuCorePosition", "( 7, 3 )\n" + " ".join(f"{x} {y} {z}" for x, y, z in places))
    _set(visu, "VisuFGOrderDesc", "( 1 )\n(7, <FG_SLICE>, <>, 0, 0)")
    _set(method, "PVM_NSPacks", "2")
    _set(method, "PVM_SPackArrNSlices", "( 2 )\n4 3")
    _set(method, "PVM_SPackArrSliceOrient", "( 2 )\naxial axial")
    _set(method, "PVM_SPackArrSliceDistance", "( 2 )\n1.5 1.5")
    _set(method, "PVM_SPackArrSliceGap", "( 2 )\n0 0")
    (root / "1" / "pdata" / "1" / "2dseq").write_bytes(struct.pack("<210h", *range(210)))


@pytest.fixture
def hook(monkeypatch):
    """A converter hook whose image has the matrix of scan ``hook["scan"]``, at the place its options give."""
    answers = {"scan": 3, "error": None}
    real = convert_worker._process_load_volume

    def process(req, queue):
        if answers["error"]:
            queue.put(convert_worker.LoadVolumeResult(job_id=req.job_id, shm_name=None, shape=(), dtype="",
                                                      error=answers["error"]))
            return
        if req.hook_name is None:
            real(req, queue)
            return
        out = []
        real(dataclasses.replace(req, scan_id=answers["scan"], hook_name=None, hook_args=None),
             SimpleNamespace(put=out.append))
        affine = convert_worker._resolve_affine_for_space(
            convert_worker._get_loader(req.path).get_scan(req.scan_id), reco_id=req.reco_id, space=req.space,
            subject_type=req.subject_type, subject_pose=req.subject_pose, flip_x=req.flip_x, flip_y=req.flip_y,
            flip_z=req.flip_z, hook_args=dict(req.hook_args or {}))
        queue.put(dataclasses.replace(out[0], affine=affine))

    monkeypatch.setattr(convert_worker, "_process_load_volume", process)
    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", lambda name: {})
    return answers


def _hook_on(ctrl, turn=0.5):
    ctrl.on_viewer_hook_toggle(False, "matrix")
    ctrl.on_viewer_hook_args_change({"rad_z": turn})
    ctrl.on_viewer_hook_toggle(True, "matrix")
    assert ctrl._viewer_raw_volume.shape[:3] == (4, 4, 4)


ASKS_AGAIN = {  # a change that asks for the image again: is the hook on before it, the change
    "reco": (False, lambda ctrl: ctrl.action_select_reco(2)),
    "slice pack": (False, lambda ctrl: ctrl.on_viewer_slicepack_change(1)),
    "space": (True, lambda ctrl: ctrl.on_viewer_space_change("subject_ras")),
    "position": (True, lambda ctrl: _pose(ctrl, "Head_Prone")),
    "hook on": (False, lambda ctrl: ctrl.on_viewer_hook_toggle(True, "matrix")),
    "hook off": (True, lambda ctrl: ctrl.on_viewer_hook_toggle(False, "matrix")),
    "hook options": (True, lambda ctrl: ctrl.on_hook_options_apply("matrix", {"rad_z": 0.3})),
    "hook arguments": (True, lambda ctrl: ctrl.on_viewer_hook_args_change({"rad_z": 0.3})),
    "reload": (True, lambda ctrl: ctrl.on_refresh()),
}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("space", ["scanner", "subject_ras"])
@pytest.mark.parametrize("what", ASKS_AGAIN)
def test_the_shape_of_the_image_before_is_not_paired_with_the_new_place(make, hook, tmp_path, what, space, kind):
    """Until the request is answered the image before is held: a file of its shape at the place of what is
    selected now has the grid of no scan."""
    if what == "slice pack":
        _two_packs(tmp_path / "study")
    else:
        _second_reco(tmp_path / "study")
    ctrl = make()
    hooked, change = ASKS_AGAIN[what]
    if hooked:
        _hook_on(ctrl)
    elif what == "hook on":
        ctrl.on_viewer_hook_toggle(False, "matrix")
        ctrl.on_viewer_hook_args_change({"rad_z": 0.5})
    if what == "space":
        ctrl.on_viewer_space_change("scanner")
    old = ctrl._viewer_raw_volume.shape[:3]
    hook["scan"] = 2  # the next image of the hook has another matrix again
    ctrl.waiting = []
    change(ctrl)
    assert [req for req in ctrl.waiting if isinstance(req, LoadVolumeRequest)]
    data = np.arange(int(np.prod(old)), dtype=np.int16).reshape(old, order="F")
    affine = ctrl._read_affine(space, ctrl._orientation(), ctrl._selected_at())
    lid = _load(ctrl, _save(tmp_path / "a.nii.gz", data, affine), kind)
    where = pytest.approx(_places(data, affine), abs=1e-3)
    if lid != "":  # "": in another Space a layer waits for the image
        assert _places(*_drawn(ctrl, lid)) == where
    _arrive(ctrl)
    new = ctrl._viewer_raw_volume.shape[:3]
    assert new != old
    lid = lid if lid != "" else ctrl._layers.ids()[-1]
    assert _places(*_drawn(ctrl, lid)) == where
    assert not any("On the grid" in line for line in ctrl._view.said)
    # the answered image counts again
    assert ctrl._lay_on_scan(new, affine, ctrl._orientation())[1] == ctrl._selected_at()
    _pose(ctrl, "Foot_Left")
    assert _places(*_drawn(ctrl, lid)) == where


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("how", ["failed", "declined"])
def test_an_image_that_did_not_come_leaves_the_one_before_unused(make, hook, tmp_path, how, kind):
    ctrl = make()
    _hook_on(ctrl)
    if how == "failed":
        hook["error"] = "no memory"
    else:
        ctrl._memory_declined.add(ctrl._memory_choice_key())
    _pose(ctrl, "Head_Prone")
    assert ctrl._viewer_raw_volume.shape[:3] == (4, 4, 4)
    data, affine = _values(3), ctrl._read_affine("scanner", ctrl._orientation(), (1, 1, 0))
    lid = _load(ctrl, _save(tmp_path / "a.nii.gz", data, affine), kind)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(_places(data, affine), abs=1e-3)
    assert not any("On the grid" in line for line in ctrl._view.said)


# ----- P6 -----


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("space", [*SPACES, "reordered", "centered"])
def test_file_first_or_position_first_is_the_same_place(make, tmp_path, space, kind):
    found = []
    for first in ("file", "position"):
        ctrl = make()
        ctrl.on_viewer_subject_reset()
        if space == "centered":
            ctrl.action_select_scan(3)
            data, affine = _values(3), _written(ctrl, "now", 3)
        else:
            data, affine = _values(), _written(ctrl, "recorded" if space == "reordered" else space)
            if space == "reordered":
                data, affine = _reordered(data, affine)
        path = _save(tmp_path / f"{first}.nii.gz", data, affine)
        if first == "position":
            _pose(ctrl, "Head_Prone")
        lid = _load(ctrl, path, kind)
        _pose(ctrl, "Head_Prone")
        found.append(_places(*_drawn(ctrl, lid)))
        if lid is None:
            ctrl.clear_underlay()
        else:
            ctrl._remove_layer(lid)
        ctrl.action_close_dataset()
    assert found[0] == pytest.approx(found[1], abs=1e-3)


@pytest.mark.parametrize("order", ["own", "reordered"])
@pytest.mark.parametrize("written", ["raw", "scanner", *POSES])
def test_every_position_written_and_set_with_flips_gives_one_place(make, tmp_path, written, order):
    """The scan is recorded Head_Supine and its grid has an offset, so one placement fits over all positions."""
    ctrl = make()
    ctrl._render_viewer_views = lambda *a, **k: None  # nothing is looked at: only the places count
    affine = _written(ctrl, "now", pose=written) if written in POSES else _written(ctrl, written)
    data = _values()
    if order == "reordered":
        data, affine = _reordered(data, affine)
    path = _save(tmp_path / "a.nii.gz", data, affine)
    first = []

    def turn(pose, flips):
        _pose(ctrl, pose)
        for axis in "xyz":
            ctrl.on_viewer_flip_change(axis, axis in flips)

    for kind in KINDS:
        first.append(_load(ctrl, path, kind))  # the file first: it goes through every position below
        _assert_on_scan(ctrl, first[-1])
    for pose in POSES:
        for flips in ("", "x", "yz"):
            turn(pose, flips)
            for lid in first:
                _assert_on_scan(ctrl, lid)
            for kind in ("image", "label"):  # the position first
                lid = _load(ctrl, path, kind)
                _assert_on_scan(ctrl, lid)
                ctrl._remove_layer(lid)
            _load(ctrl, path, "underlay")  # the next position finds it as "the file first"
            _assert_on_scan(ctrl, None)


@pytest.mark.parametrize("kind", KINDS)
def test_a_centered_file_of_another_position_stays_unless_that_is_set(make, tmp_path, kind):
    """Several placements fit: only the scan's own order in the recorded position or the one now set decides."""
    ctrl = make()
    ctrl.action_select_scan(3)
    affine = _written(ctrl, "now", 3, "Foot_Left")
    where = _places(_values(3), affine)
    path = _save(tmp_path / "c.nii.gz", _values(3), affine)
    lid = _load(ctrl, path, kind)
    assert "On the grid" not in ctrl._view.said[-1]
    for pose in ("Head_Supine", "Head_Prone"):
        _pose(ctrl, pose)
        assert _places(*_drawn(ctrl, lid)) == pytest.approx(where, abs=1e-3)
    _pose(ctrl, "Foot_Left")
    lid = _load(ctrl, path, kind)
    _assert_on_scan(ctrl, lid)
    _pose(ctrl, "Head_Prone")
    _assert_on_scan(ctrl, lid)


@pytest.mark.parametrize("flip", ["", "x", "y", "z"])
@pytest.mark.parametrize("kind", KINDS)
def test_the_flips_now_set_are_no_second_placement(make, tmp_path, kind, flip):
    """A grid centered along x only is the same grid with one flip set; over the positions one placement fits."""
    _study(tmp_path / "side", {1: ((6, 5, 4), (12.0, 15.0), 1.5, (-5.0, 3.0, 11.0))})
    ctrl = make(study="side")
    data, affine = _reordered(_values(), _written(ctrl, "now", pose="Foot_Left"))
    _pose(ctrl, "Foot_Left")
    if flip:
        ctrl.on_viewer_flip_change(flip, True)
    _assert_on_scan(ctrl, _load(ctrl, _save(tmp_path / "s.nii.gz", data, affine), kind))


def _document(tmp_path):
    (path,) = (tmp_path / "config").rglob("work.json")
    return path, json.loads(path.read_text(encoding="utf-8"))


def _settle(ctrl):
    end = time.monotonic() + 10.0
    while True:
        ctrl._keep_sources_step()
        study = ctrl._keep
        if study.loading is None and not study.waiting and not study.inbox:
            return
        assert time.monotonic() < end, "a source did not arrive"
        time.sleep(0.005)


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("kind", KINDS)
def test_kept_work_comes_back_on_the_scan_and_follows(make, tmp_path, kind, flip):
    ctrl = make()
    _load(ctrl, _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "raw")), kind)
    _pose(ctrl, "Head_Prone")
    if flip:
        ctrl.on_viewer_flip_change("x", True)
    ctrl.action_close_dataset()
    again = make()  # its flips are off: they are not kept
    _settle(again)
    assert again.state.viewer.subject_pose == "Head_Prone"
    lid = None if kind == "underlay" else again._layers.ids()[-1]
    _assert_on_scan(again, lid)
    _pose(again, "Foot_Supine")
    _assert_on_scan(again, lid)


@pytest.mark.parametrize("pose", ["Head_Supine", "Head_Prone"])
@pytest.mark.parametrize("kind", KINDS)
def test_work_kept_before_this_change_comes_back_where_it_was(make, tmp_path, kind, pose):
    """Then a file lay by its own affine; where that is on the scan it follows from now on."""
    ctrl = make()
    own = _written(ctrl, "recorded")
    _load(ctrl, _save(tmp_path / "a.nii.gz", _values(), own), kind)
    _pose(ctrl, pose)
    ctrl.action_close_dataset()
    path, document = _document(tmp_path)
    if kind == "underlay":
        del document["shown"]["underlay"]["from"]["affine"]
    else:
        (entry,) = document["layers"]
        del entry["on_scan"]
        entry.update(affine=own.tolist(), carried=False)
    path.write_text(json.dumps(document), encoding="utf-8")
    again = make()
    _settle(again)
    lid = None if kind == "underlay" else again._layers.ids()[-1]
    where = _places(_values(), own)
    assert again.state.viewer.subject_pose == pose
    assert _places(*_drawn(again, lid)) == pytest.approx(where, abs=1e-3)
    _pose(again, "Foot_Left")
    if pose == "Head_Supine":
        _assert_on_scan(again, lid)
    else:
        assert _places(*_drawn(again, lid)) == pytest.approx(where, abs=1e-3)


@pytest.mark.parametrize("flip", [False, True])
def test_the_kept_underlay_has_its_place_and_no_mark_of_its_reading(make, tmp_path, flip):
    ctrl = make()
    ctrl.set_underlay_file(_save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "raw")))
    _pose(ctrl, "Head_Prone")  # an underlay alone makes no folder: the pose set by hand does
    ctrl.action_close_dataset()
    again = make()
    _settle(again)
    _assert_on_scan(again, None)
    if flip:
        again.on_viewer_flip_change("x", True)
        _assert_on_scan(again, None)
    where = _scan_places(again)
    again.action_close_dataset()
    note = _document(tmp_path)[1]["shown"]["underlay"]["from"]
    assert "restored" not in note and np.shape(note["affine"]) == (4, 4)
    assert _places(_values(), note["affine"]) == pytest.approx(where, abs=1e-3)
    third = make()
    _settle(third)
    _assert_on_scan(third, None)


def test_a_transform_is_kept_as_for_a_layer_read_from_a_scan(make, tmp_path):
    ctrl = make()
    file = ctrl.add_nifti_layer(_save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "scanner")))
    before = set(ctrl._layers.ids())
    ctrl.add_scan_layer(1, 1)
    (scan,) = set(ctrl._layers.ids()) - before
    shift = np.eye(4)
    shift[:3, 3] = (1.0, 2.0, 3.0)
    for lid in (file, scan):
        ctrl.set_layer_transform(lid, shift)
    away = _places(*_drawn(ctrl, file))
    assert not np.allclose(away, _scan_places(ctrl), atol=0.5)
    assert away == pytest.approx(_places(*_drawn(ctrl, scan)), abs=1e-3)
    _pose(ctrl, "Head_Prone")
    where = _places(*_drawn(ctrl, file))
    assert not np.allclose(where, away, atol=0.5)
    assert where == pytest.approx(_places(*_drawn(ctrl, scan)), abs=1e-3)
    ctrl.action_close_dataset()
    again = make()
    _settle(again)
    kept = again._layers.ids()[1:]
    assert len(kept) == 2
    for lid in kept:
        assert _places(*_drawn(again, lid)) == pytest.approx(where, abs=1e-3)


# ----- a scan whose place cannot be had -----


def _fail(ctrl, monkeypatch, how, scan=1):
    """brkraw itself gives no affine of one scan of the study: ``how`` is a space, "all spaces", or what comes
    instead of a matrix."""
    loader = ctrl.dataset.get_scan(scan)
    real = loader.get_affine

    def get_affine(reco_id=None, *, space="subject_ras", **kwargs):
        if how in (space, "all spaces"):
            raise ValueError("no affine")
        if how in ("nan", "shape", "none"):
            return {"nan": np.full((4, 4), np.nan), "shape": np.eye(3), "none": None}[how]
        return real(reco_id, space=space, **kwargs)

    monkeypatch.setattr(loader, "get_affine", get_affine)


FAILURES = ("raw", "scanner", "subject_ras", "all spaces", "nan", "shape", "none")


@pytest.mark.parametrize("how", FAILURES)
def test_a_later_scan_of_the_same_geometry_takes_the_file(make, monkeypatch, tmp_path, how):
    _study(tmp_path / "twins", {1: SCANS[1], 4: SCANS[1]})
    ctrl = make(study="twins")
    path = _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "scanner"))
    _fail(ctrl, monkeypatch, how)
    lid = ctrl.add_nifti_layer(path)
    assert ctrl._view.said[-1] == "On the grid of scan 4: follows the position."
    _assert_on_scan(ctrl, lid)


@pytest.mark.parametrize("how", FAILURES)
def test_with_no_other_scan_the_file_stays_without_an_error(make, monkeypatch, tmp_path, how):
    _study(tmp_path / "one", {1: SCANS[1]})
    ctrl = make(study="one")
    affine = _written(ctrl, "scanner")
    path = _save(tmp_path / "a.nii.gz", _values(), affine)
    _fail(ctrl, monkeypatch, how)
    assert ctrl._lay_on_scan((6, 5, 4), affine, ctrl._orientation()) is None
    lid = ctrl.add_nifti_layer(path)
    assert not any("On the grid" in line or "failed" in line for line in ctrl._view.said)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(_places(_values(), affine), abs=1e-3)


@pytest.mark.parametrize("pose", POSES)
def test_no_grid_is_made_up_from_another_space(make, monkeypatch, tmp_path, pose):
    """Without the scanner affine of scan 1, the raw one turned by a pose is a grid of no scan: a file there
    stays, and a file of the good scan 2 is still found."""
    ctrl = make()
    made_up = _pose_link("Quadruped", pose) @ _written(ctrl, "raw")
    assert ctrl._lay_on_scan((6, 5, 4), made_up, ctrl._orientation()) is None  # no grid of the study
    good = _written(ctrl, "scanner", 2)
    _fail(ctrl, monkeypatch, "scanner")
    lid = ctrl.add_nifti_layer(_save(tmp_path / "a.nii.gz", _values(), made_up))
    assert not any("On the grid" in line or "failed" in line for line in ctrl._view.said)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(_places(_values(), made_up), abs=1e-3)
    ctrl.add_nifti_layer(_save(tmp_path / "b.nii.gz", _values(2), good))
    assert "On the grid of scan 2: follows the position." in ctrl._view.said[-1]


def test_a_scan_whose_recos_cannot_be_listed_is_left_out_alone(make, monkeypatch, tmp_path):
    ctrl = make()
    affine = _written(ctrl, "scanner", 2)
    real = ctrl.dataset.reco_entries

    def entries(sid):
        if int(sid) == 1:
            raise ValueError("no recos")
        return real(sid)

    monkeypatch.setattr(ctrl.dataset, "reco_entries", entries)
    assert ctrl._lay_on_scan((5, 4, 3), affine, ctrl._orientation())[1] == (2, 1, 0)


# ----- P7 -----


def test_no_scan_is_loaded_and_the_look_is_quick_in_a_large_study(make, tmp_path):
    """Sixty scans of the shown grid: no request, less than 0.5 s for the first look (it reads
    the parameters) and less than 0.1 s from then on."""
    _study(tmp_path / "many", {sid: SCANS[1] for sid in range(1, 61)})
    asked = []
    ctrl = make(asked, "many")
    own = _written(ctrl, "scanner")
    data, turned = _reordered(_values(), own)
    now = ctrl._orientation()
    other = _written(ctrl, "now", pose="Foot_Left")
    ctrl.__dict__.pop("_geometry_facts", None)
    del asked[:]
    start = time.perf_counter()
    assert ctrl._lay_on_scan((6, 5, 4), other, now) is not None
    assert time.perf_counter() - start < 0.5
    for shape, affine, laid in (((6, 5, 4), own, True), (data.shape, turned, True),
                                ((6, 5, 4), np.diag([2.0, 3.0, 1.5, 1.0]), False)):
        times = []
        for _ in range(3):
            start = time.perf_counter()
            found = ctrl._lay_on_scan(shape, affine, now)
            times.append(time.perf_counter() - start)
            assert (found is not None) is laid
        assert min(times) < 0.1, times
    assert asked == []


# ----- P8 -----


def test_the_line_about_the_underlay_goes_with_it(make, tmp_path):
    ctrl = make()
    for space, line in (("recorded", "Underlay loaded."), ("raw", SAID)):
        ctrl.set_underlay_file(_save(tmp_path / f"{space}.nii.gz", _values(), _written(ctrl, space)))
        assert ctrl._view.said[-1] == line
        ctrl.clear_underlay()
        assert ctrl._view.said[-1] == "Underlay removed."
    ctrl.set_underlay_file(tmp_path / "raw.nii.gz")
    ctrl._view.set_status("Saved.")
    ctrl.clear_underlay()
    assert ctrl._view.said[-1] == "Saved."  # a later message stays


# ----- the selection of a scan or reco with another recorded pose (wi0955-turn-table.md) -----

TURN_KINDS = (*KINDS, "transform")  # "transform": an image layer with a registration transform
SELECT = {  # B and back to A: another scan, another reco of the same scan
    "scan": (lambda ctrl: ctrl.action_select_scan(2), lambda ctrl: ctrl.action_select_scan(1)),
    "reco": (lambda ctrl: ctrl.action_select_reco(2), lambda ctrl: ctrl.action_select_reco(1)),
}


def _record(root, pose, scan=1, reco=1):
    _set(root / str(scan) / "pdata" / str(reco) / "visu_pars", "VisuSubjectPosition", pose)


@pytest.mark.parametrize("kind", TURN_KINDS)
@pytest.mark.parametrize("by", SELECT)  # "reco" is T3
@pytest.mark.parametrize("row", ["T1 T2", "T4", "T5"])
def test_the_layers_go_with_the_pose_of_what_is_selected(make, tmp_path, row, by, kind):
    """A (Head_Supine) is shown and a file lies on it; B records Head_Prone."""
    if by == "reco":
        _second_reco(tmp_path / "study")
        _record(tmp_path / "study", "Head_Prone", reco=2)
    else:
        _record(tmp_path / "study", "Head_Prone", scan=2)
    ctrl = make()
    if row == "T4":
        _pose(ctrl, "Foot_Left")
    path = _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "scanner"))
    lid = _load(ctrl, path, "image" if kind == "transform" else kind)
    if kind == "transform":
        shift = np.eye(4)
        shift[:3, 3] = (1.0, 2.0, 3.0)
        ctrl.set_layer_transform(lid, shift)
    first = _places(*_drawn(ctrl, lid))
    # the world of the recorded pose of A to that of B
    turn = _written(ctrl, "now") @ np.linalg.inv(_written(ctrl, "recorded"))
    there = first @ turn[:3, :3].T + turn[:3, 3]
    assert not np.allclose(first, there, atol=0.5)
    select, back = SELECT[by]
    if row == "T5":
        ctrl.waiting = []
        select(ctrl)
        back(ctrl)
        _arrive(ctrl)
        assert ctrl.state.viewer.subject_pose == "Head_Supine"
        assert _places(*_drawn(ctrl, lid)) == pytest.approx(first, abs=1e-9)
        return
    select(ctrl)
    if row == "T4":
        assert ctrl.state.viewer.subject_pose == "Foot_Left"
        assert _places(*_drawn(ctrl, lid)) == pytest.approx(first, abs=1e-9)
        return
    assert ctrl.state.viewer.subject_pose == "Head_Prone"
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(there, abs=1e-3)
    back(ctrl)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(first, abs=1e-9)
    if kind != "transform":  # the same file, loaded after the selection of B (an underlay replaces the first)
        select(ctrl)
        assert _places(*_drawn(ctrl, _load(ctrl, path, kind))) == pytest.approx(there, abs=1e-3)


def _another_study(tmp_path):
    """A study whose scans record Head_Prone."""
    root = _study(tmp_path / "prone")
    _set(root / "subject", "SUBJECT_study_instance_uid", "( 65 )\n<2.16.synth.2>")
    for sid in SCANS:
        _record(root, "Head_Prone", scan=sid)
    return root


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("space", ["subject_ras", "scanner", "raw"])
def test_kept_work_is_not_turned_by_the_study_before(make, tmp_path, space, kind):
    """T6."""
    if kind == "underlay" and space != "subject_ras":
        pytest.skip("an underlay lies in subject_ras only")
    other = _another_study(tmp_path)
    ctrl = make()
    lid = _load(ctrl, _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "scanner")), kind)
    if space != "subject_ras":
        ctrl.on_viewer_space_change(space)
    elif kind == "underlay":
        _pose(ctrl, "Head_Supine")  # an underlay alone makes no folder: the pose set by hand does
    where = _places(*_drawn(ctrl, lid))
    ctrl.action_close_dataset()
    again = make(study=other.name)
    assert again.state.viewer.subject_pose == "Head_Prone"
    assert again.action_open_dataset(tmp_path / "study")
    _settle(again)
    assert again.state.viewer.space == space
    lid = None if kind == "underlay" else again._layers.ids()[-1]
    assert _places(*_drawn(again, lid)) == pytest.approx(where, abs=1e-3)


@pytest.mark.parametrize("closed", [False, True])
def test_a_study_without_kept_work_turns_nothing(make, tmp_path, closed):
    """T7."""
    other = _another_study(tmp_path)
    ctrl = make(study=other.name)
    if closed:
        ctrl.action_close_dataset()
    ctrl.waiting = []
    assert ctrl.action_open_dataset(tmp_path / "study")
    assert ctrl.state.viewer.subject_pose == "Head_Supine" and ctrl._layer_turn_from is None
    _arrive(ctrl)
    _assert_on_scan(ctrl, ctrl.add_nifti_layer(
        _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "recorded"))))


# ----- T8: the same subject_ras grid under two recorded poses -----

# "accepted": a label file taken by load_overlay on the shown grid. "editable", "painted": the same loaded with
# editable=True, the second with one voxel painted; such a layer is kept with its voxels (turn table T9)
SAME_KINDS = (*TURN_KINDS, "accepted", "editable", "painted")
BY_LOAD_OVERLAY = ("accepted", "editable", "painted")


def _same_grid_study(tmp_path, by):
    """B is scan 2 or reco 2 of scan 1 and records Head_Prone, all else as A. brkraw takes the recorded pose out
    and puts it back in, so both have one grid in subject_ras; in scanner their grids differ."""
    root = _study(tmp_path / "same", {1: SCANS[1]} if by == "reco" else {1: SCANS[1], 2: SCANS[1]})
    if by == "reco":
        shutil.copytree(root / "1" / "pdata" / "1", root / "1" / "pdata" / "2")
        _record(root, "Head_Prone", reco=2)
    else:
        _record(root, "Head_Prone", scan=2)
    return root


def _accept(ctrl, path, kind):
    lid = ctrl.layers_api.load_overlay(path, editable=kind != "accepted")
    if kind == "painted":
        new = ctrl.add_label_index(lid)
        ctrl.select_layer(lid)
        assert ctrl.on_viewer_paint_press("xy", 2, 2, "paint", 1)
        ctrl.on_viewer_paint_release()
        assert np.count_nonzero(ctrl._layer_data[lid] == new) == 1 and lid in ctrl._layer_dirty
    return lid


def _load_on_a(ctrl, tmp_path, kind):
    if kind in BY_LOAD_OVERLAY:  # on the shown grid, in its voxel order
        grid = ctrl._display_grid()
        path = _save(tmp_path / "a.nii.gz", np.asarray(ctrl._viewer_volume).reshape(grid.shape), grid.affine)
        return _accept(ctrl, path, kind), path
    path = _save(tmp_path / "a.nii.gz", _values(), _written(ctrl, "recorded"))  # "that grid": subject_ras
    lid = _load(ctrl, path, "image" if kind == "transform" else kind)
    if kind == "transform":
        ctrl.set_layer_transform(lid, _shift())
    return lid, path


def _shift():
    shift = np.eye(4)
    shift[:3, 3] = (1.0, 2.0, 3.0)
    return shift


@pytest.mark.parametrize("kind", SAME_KINDS)
@pytest.mark.parametrize("by", SELECT)
def test_one_grid_under_two_poses_keeps_the_file_on_it(make, tmp_path, by, kind):
    """T8 with T1 to T3."""
    _same_grid_study(tmp_path, by)
    ctrl = make(study="same")
    lid, path = _load_on_a(ctrl, tmp_path, kind)
    a = _written(ctrl, "recorded")
    first = _places(*_drawn(ctrl, lid))
    turn = _written(ctrl, "now") @ np.linalg.inv(a)  # what carrying the file would do
    assert not np.allclose(first, first @ turn[:3, :3].T + turn[:3, 3], atol=0.5)
    select, back = SELECT[by]
    select(ctrl)
    assert ctrl.state.viewer.subject_pose == "Head_Prone"
    assert ctrl._viewer_raw_affine == pytest.approx(a, abs=1e-6)  # the premise: B has the grid of A
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(first, abs=1e-3)
    back(ctrl)
    assert _places(*_drawn(ctrl, lid)) == pytest.approx(first, abs=1e-9)
    select(ctrl)
    if kind in BY_LOAD_OVERLAY:
        again = _accept(ctrl, path, kind)
    else:
        again = _load(ctrl, path, "image" if kind == "transform" else kind)
        if kind == "transform":
            ctrl.set_layer_transform(again, _shift())
    assert _places(*_drawn(ctrl, again)) == pytest.approx(first, abs=1e-3)


@pytest.mark.parametrize("kind", SAME_KINDS)
@pytest.mark.parametrize("by", SELECT)
def test_one_grid_under_two_poses_is_kept_in_its_place(make, tmp_path, by, kind):
    """T8 with T6: saved with B selected, another study opened, reopened."""
    _same_grid_study(tmp_path, by)
    other = _another_study(tmp_path)
    ctrl = make(study="same")
    lid, path = _load_on_a(ctrl, tmp_path, kind)
    if kind == "underlay":
        ctrl.add_nifti_layer(path)  # an underlay alone makes no folder
    first = _places(*_drawn(ctrl, lid))
    voxels = None if lid is None else np.array(ctrl._layer_data[lid])
    select, back = SELECT[by]
    select(ctrl)
    ctrl._ask_unsaved_labels = lambda names, keep=False: "keep"  # painted: kept for next time
    ctrl.action_close_dataset()
    again = make(study=other.name)
    assert again.action_open_dataset(tmp_path / "same")
    _settle(again)
    assert again.state.viewer.subject_pose == "Head_Prone"  # B is shown, as at the closing
    lid = None if kind == "underlay" else again._layers.ids()[-1]
    if kind in ("editable", "painted"):  # kept with its voxels
        assert np.array_equal(again._layer_data[lid], voxels)
    assert _places(*_drawn(again, lid)) == pytest.approx(first, abs=1e-3)
    back(again)
    assert _places(*_drawn(again, lid)) == pytest.approx(first, abs=1e-3)


# each damages the affine of a note alone; its shape and "accepted" stay valid
DAMAGE = {
    "no note": None,
    "text": lambda affine: "none",
    "last row": lambda affine: [*affine[:3], [0.0, 0.0, 0.0, 0.0]],
    "singular": lambda affine: [affine[0], affine[1], [0.0, 0.0, 0.0, affine[2][3]], affine[3]],
    "not finite": lambda affine: [[*affine[0][:3], float("nan")], *affine[1:]],
}


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize("damage", DAMAGE)
def test_work_kept_without_the_note_of_the_grid_is_carried(make, tmp_path, damage, registered):
    """T9: work of an earlier version (or a damaged note) opens, and a selection carries the layer."""
    _same_grid_study(tmp_path, "scan")
    other = _another_study(tmp_path)
    ctrl = make(study="same")
    lid, _path = _load_on_a(ctrl, tmp_path, "editable")
    if registered:
        ctrl.set_layer_transform(lid, _shift())
    first = _places(*_drawn(ctrl, lid))
    turn = _written(ctrl, "now") @ np.linalg.inv(_written(ctrl, "recorded"))  # from A to B
    select, back = SELECT["scan"]
    select(ctrl)
    folder = ctrl._keep.store.folder
    ctrl.action_close_dataset()
    work = folder / "work.json"
    document = json.loads(work.read_text(encoding="utf-8"))
    (entry,) = document["layers"]
    assert (entry["transform"] is not None) is registered
    note = entry.pop("grid")
    assert note["accepted"] is True
    if DAMAGE[damage] is not None:
        entry["grid"] = {**note, "affine": DAMAGE[damage](note["affine"])}
    work.write_text(json.dumps(document), encoding="utf-8")
    again = make(study=other.name)
    assert again.action_open_dataset(tmp_path / "same")
    _settle(again)
    lid = again._layers.ids()[-1]
    assert _places(*_drawn(again, lid)) == pytest.approx(first, abs=1e-3)
    back(again)
    inverse = np.linalg.inv(turn)
    carried = first @ inverse[:3, :3].T + inverse[:3, 3]
    assert not np.allclose(carried, first, atol=0.5)
    assert _places(*_drawn(again, lid)) == pytest.approx(carried, abs=1e-3)
