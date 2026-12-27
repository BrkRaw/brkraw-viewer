"""Label layers are never lost without a question; a change of Space keeps the layers; Label layer > NIfTI file.

Controller tests (no window) on an oblique scan whose three spaces differ by a known rotation with an axis
swap, plus real-window tests (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb).
"""

from __future__ import annotations

import math
from pathlib import Path
from tkinter import filedialog
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest
from brkraw_viewer.ui.windows import unsaved_labels
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (window on a 4D phantom)
from test_roi_timecourse import env  # noqa: F401  (controller on a 4D phantom)


def _rot(axis, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    m = np.eye(4)
    i, j = [(1, 2), (0, 2), (0, 1)][axis]
    m[i, i], m[i, j], m[j, i], m[j, j] = c, -s, s, c
    return m


SCANNER = _rot(2, 20) @ _rot(0, 10) @ np.diag([0.5, 0.4, 1.0, 1.0])
SCANNER[:3, 3] = [3.0, -2.0, 5.0]
SWAP = np.array([[0.0, 0.0, 1.0, 1.0], [1.0, 0.0, 0.0, -4.0], [0.0, 1.0, 0.0, 2.0], [0, 0, 0, 1]])
AFFINES = {"scanner": SCANNER, "subject_ras": SWAP @ SCANNER, "raw": np.diag([0.5, 0.4, 1.0, 1.0])}


def _oblique(ctrl, monkeypatch):
    """Give the loaded scan an affine per space, and load it again."""
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: AFFINES[kw["space"]].copy())
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: SimpleNamespace(avail={}, image_info={}))
    for store in (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans):
        store.clear()
    ctrl._clear_frame_cache()
    ctrl._request_viewer_volume()


@pytest.fixture
def ctrl(env, monkeypatch):
    _oblique(env, monkeypatch)
    return env


def _painted(c, name="painted"):
    """A label layer on the shown grid with one painted dab, unsaved."""
    grid = c._display_grid()
    lid = c._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name=name, kind="label", editable=True)
    c.select_layer(lid)
    editor = c._paint_editor(lid, c._layer_data[lid])
    editor.set_brush(3)
    nx, ny, nz = grid.shape  # inside any phantom's grid, off center so a wrong transform shows
    assert editor.stamp(2, nz // 2, nx // 4, 3 * ny // 4) is not None
    c._layer_dirty.add(lid)
    assert c._layer_data[lid].any()
    return lid


def _raw_voxels(c, lid):
    """Where the painted voxels lie in the scan: raw voxel indices found through world mm."""
    layer = c._layers.get(lid)
    ijk = np.argwhere(c._layer_data[lid] > 0)
    world = layer.affine[:3, :3] @ ijk.T + layer.affine[:3, 3:]
    inv = np.linalg.inv(AFFINES[layer.space])
    raw = inv[:3, :3] @ world + inv[:3, 3:]
    return sorted(map(tuple, np.round(raw.T).astype(int).tolist()))


def _nifti(path, arr, affine=None):
    img = nib.Nifti1Image(arr, AFFINES["subject_ras"] if affine is None else affine)
    img.header.set_sform(img.affine, code=1)
    nib.save(img, str(path))
    return path


def test_a_painted_label_survives_space_changes_underlay_and_nifti_layer(ctrl, tmp_path):
    lid = _painted(ctrl)
    other = ctrl._add_array_layer(np.ones(ctrl._display_grid().shape, np.float32), ctrl._display_grid().affine,
                                  name="img")
    ctrl.select_layer(lid)
    ctrl.set_label_name(lid, 1, "lesion")
    ctrl._layers.update(lid, alpha=0.3, visible=False)
    data = ctrl._layer_data[lid]
    before, voxels = _raw_voxels(ctrl, lid), data.copy()
    for space in ("subject_ras", "raw", "scanner"):
        ctrl.on_viewer_space_change(space)
        ctrl._render_viewer_views()
        layer = ctrl._layers.get(lid)
        assert layer.space == space and ctrl._layers.ids() == ["base", lid, other]
        assert ctrl._layer_data[lid] is data and np.array_equal(data, voxels)
        assert _raw_voxels(ctrl, lid) == before
        assert (layer.name, layer.alpha, layer.visible) == ("painted", 0.3, False)
        assert ctrl.label_table(lid)[1]["name"] == "lesion"
        assert lid in ctrl._layer_dirty and ctrl._selected_layer_id == lid
    shape = ctrl._display_grid().shape
    under = _nifti(tmp_path / "under.nii.gz", np.ones(shape, np.float32))
    ctrl.set_underlay_file(under)
    assert ctrl.state.viewer.space == "subject_ras" and _raw_voxels(ctrl, lid) == before
    ctrl.clear_underlay()
    ctrl.on_viewer_space_change("scanner")
    ctrl.add_nifti_layer(under)
    assert ctrl.state.viewer.space == "subject_ras" and lid in ctrl._layer_dirty
    assert ctrl._layers.get(lid).space == "subject_ras" and _raw_voxels(ctrl, lid) == before


def test_statistics_and_undo_of_a_carried_layer_use_the_right_voxels(ctrl):
    lid = _painted(ctrl)
    expected = ctrl._label_timecourse(lid, None)
    ctrl.on_viewer_space_change("subject_ras")
    assert ctrl._layers.get(lid).space == "subject_ras"
    carried = ctrl._label_timecourse(lid, None)
    assert carried.keys() == expected.keys()
    assert np.allclose(carried[1], expected[1])
    # undo writes the voxels it painted, in the layer's own array
    editor = ctrl._layer_editors[lid]
    nx, ny, nz = ctrl._layer_data[lid].shape
    assert editor.stamp(2, nz // 2 + 1, 3 * nx // 4, ny // 4) is not None
    assert ctrl._layer_data[lid][..., 3].any()
    assert ctrl.on_viewer_paint_undo() is True
    assert not ctrl._layer_data[lid][..., 3].any() and ctrl._layer_data[lid][..., 2].any()


def test_until_the_new_space_arrives_the_layers_stay_with_the_shown_volume(ctrl, monkeypatch):
    lid = _painted(ctrl)
    held = []
    monkeypatch.setattr(ctrl._worker, "submit", held.append)
    ctrl.on_viewer_space_change("subject_ras")
    ctrl._render_viewer_views()
    assert ctrl._display_grid().space == "scanner" and ctrl._layers.get(lid).space == "scanner"
    assert any(isinstance(r, LoadVolumeRequest) for r in held)


def test_a_layer_without_a_known_transform(ctrl, monkeypatch):
    lid = _painted(ctrl)
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: None)
    ctrl._layer_dirty.clear()
    ctrl.on_viewer_space_change("subject_ras")  # no edits: no question, dropped with the status line
    ctrl._render_viewer_views()
    assert lid not in ctrl._layers.ids()


@pytest.mark.parametrize("arrives_first", [False, True])
def test_a_scan_switched_before_the_new_space_arrives_keeps_the_layer(ctrl, monkeypatch, arrives_first):
    lid = _painted(ctrl)
    before, voxels = _raw_voxels(ctrl, lid), ctrl._layer_data[lid].copy()
    scan = ctrl.dataset.get_scan(1)
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: scan if sid == 1 else None)  # scan 2: no transform
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "")])
    real, held = ctrl._worker.submit, []
    monkeypatch.setattr(ctrl._worker, "submit", held.append)
    assert ctrl.on_viewer_space_change("subject_ras") is True  # a known transform: no question
    ctrl._render_viewer_views()
    if arrives_first:
        for req in held:
            real(req)
        held.clear()
    ctrl.action_select_scan(2)
    for req in held:
        if isinstance(req, LoadVolumeRequest) and req.scan_id == 2:
            real(req)
    ctrl._render_viewer_views()
    layer = ctrl._layers.get(lid)
    assert ctrl.state.dataset.selected_scan_id == 2 and layer.space == "subject_ras"
    assert lid in ctrl._layer_dirty and np.array_equal(ctrl._layer_data[lid], voxels)
    assert _raw_voxels(ctrl, lid) == before


def test_the_redraw_itself_never_drops_an_unsaved_layer(ctrl, monkeypatch):
    lid = _painted(ctrl)
    clean = _painted(ctrl, "clean")
    ctrl._layer_dirty.discard(clean)
    voxels, affine = ctrl._layer_data[lid].copy(), ctrl._layers.get(lid).affine.copy()
    scan = ctrl.dataset.get_scan(1)
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: None)
    said = []
    ctrl._view.set_status = said.append
    ctrl.state.viewer.space = "subject_ras"  # a way to the redraw that asked nothing
    ctrl._request_viewer_volume()
    ctrl._render_viewer_views()
    assert lid in ctrl._layers.ids() and clean not in ctrl._layers.ids()
    assert not ctrl._layers.get(lid).visible and lid in ctrl._layer_dirty
    assert any("Hidden, not removed" in s for s in said)
    ctrl.on_viewer_layer_visible(lid, True)
    assert not ctrl._layers.get(lid).visible and ctrl._editable_label(lid) is None
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: asked.append(names) or "cancel")
    assert ctrl.on_confirm_close() is False and asked == [["painted"]]
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: scan)
    ctrl.state.viewer.space = "scanner"
    ctrl._request_viewer_volume()
    ctrl._render_viewer_views()
    layer = ctrl._layers.get(lid)
    assert layer.visible and layer.space == "scanner" and np.allclose(layer.affine, affine)
    assert np.array_equal(ctrl._layer_data[lid], voxels) and lid in ctrl._layer_dirty


# ----- every step that drops a label layer -----


def _state(c):
    return (c.state.dataset.path, c.state.dataset.selected_scan_id, c.state.viewer.space, tuple(c._layers.ids()),
            frozenset(c._layer_dirty), c._external_name, c._nifti_dir)


def _no_link(c, mp):
    mp.setattr(c.dataset, "get_scan", lambda sid: None)


def _step_open_dataset(c, tmp, mp):
    mp.setattr(c, "_action_open_dataset_now", lambda path: None)
    return lambda: c.action_open_dataset(tmp / "other")


def _step_close_dataset(c, tmp, mp):
    return c.action_close_dataset


def _step_external(c, tmp, mp):
    return lambda: c.open_external(np.ones((6, 6, 4), np.float32), np.eye(4), name="x")


def _step_space(c, tmp, mp):
    _no_link(c, mp)
    return lambda: c.on_viewer_space_change("subject_ras")


def _step_underlay(c, tmp, mp):
    _no_link(c, mp)
    path = _nifti(tmp / "u.nii.gz", np.ones((6, 6, 4), np.float32))
    return lambda: c.set_underlay_file(path)


def _step_window(c, tmp, mp):
    return c.on_confirm_close


def _step_delete(c, tmp, mp):
    lid = next(iter(c._layer_dirty))
    return lambda: c.on_viewer_layer_delete(lid)


STEPS = [_step_open_dataset, _step_close_dataset,  # Show as image asks nothing: test_keep_work.py
         _step_external, _step_space, _step_underlay, _step_window, _step_delete]


@pytest.mark.parametrize("answer", ["save", "discard", "cancel", "save canceled", "save failed"])
@pytest.mark.parametrize("step", STEPS)
def test_each_step_asks_once(ctrl, tmp_path, monkeypatch, step, answer):
    lid = _painted(ctrl)
    out = tmp_path / "saved.nii.gz"
    chosen = {"save": str(out), "save canceled": "", "save failed": str(tmp_path / "no" / "dir.nii.gz")}
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels",
                        lambda parent, names: asked.append(list(names)) or answer.split()[0])
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: chosen[answer])
    run = step(ctrl, tmp_path, monkeypatch)
    before = _state(ctrl)
    run()
    assert asked == [["painted"]]
    if answer in ("cancel", "save canceled", "save failed"):
        assert _state(ctrl) == before and ctrl._layer_data[lid].any()
    else:
        assert lid not in ctrl._layer_dirty
        assert out.is_file() == (answer == "save")


def test_no_question_without_edits(ctrl, tmp_path):
    lid = _painted(ctrl)
    ctrl._layer_dirty.clear()
    assert ctrl.on_confirm_close() is True
    ctrl.on_viewer_space_change("subject_ras")
    assert ctrl.on_viewer_layer_delete(lid) is True
    ctrl.open_external(np.ones((6, 6, 4), np.float32), np.eye(4), name="x")  # the blocker would raise


# ----- Label layer > NIfTI file -----


def test_label_file_with_whole_numbers_and_a_sidecar_table(ctrl, tmp_path):
    labels = np.zeros((6, 6, 4), np.float32)
    labels[:3] = 2
    path = _nifti(tmp_path / "sub_dseg.nii.gz", labels)
    (tmp_path / "sub_dseg.tsv").write_text("index\tname\tcolor\n2\tLeft\t#ff0000\n")
    ctrl.on_viewer_layer_add_label_nifti(path)
    lid = ctrl._layers.ids()[-1]
    layer = ctrl._layers.get(lid)
    assert layer.kind == "label" and np.allclose(layer.affine, AFFINES["subject_ras"])
    assert ctrl.label_table(lid)[2]["name"] == "Left" and lid not in ctrl._layer_dirty


def test_label_file_with_decimals_is_refused(ctrl, tmp_path):
    path = _nifti(tmp_path / "d.nii.gz", np.full((6, 6, 4), 0.5, np.float32))
    said = []
    ctrl._view.set_status = said.append
    before = _state(ctrl)
    ctrl.on_viewer_layer_add_label_nifti(path)
    assert _state(ctrl) == before and any("integer" in s for s in said)


# ----- real window -----


def test_window_keeps_a_painted_label_over_a_space_change(gui, monkeypatch):
    ctrl = gui.ctrl
    _oblique(ctrl, monkeypatch)
    gui.root.update()
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    gui.stroke((5, 4), (12, 14))
    before, voxels = _raw_voxels(ctrl, lid), data.copy()
    for space in ("subject_ras", "scanner"):
        ctrl.on_viewer_space_change(space)
        gui.root.update()
        assert ctrl._layers.get(lid).space == space and _raw_voxels(ctrl, lid) == before
        assert np.array_equal(ctrl._layer_data[lid], voxels) and lid in ctrl._layer_dirty
    assert ctrl.on_viewer_paint_undo() is True and not data.any()


def test_window_close_cancel_keeps_the_window(gui, monkeypatch):
    lid, _data = _new_layer(gui)
    gui.ctrl._layer_dirty.add(lid)
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: asked.append(names) or "cancel")
    gui.win._on_close()
    gui.root.update()
    assert len(asked) == 1 and gui.win.winfo_exists() and lid in gui.ctrl._layers.ids()
    gui.ctrl._layer_dirty.clear()


def test_window_dialog_has_the_three_buttons(gui):
    for text, value in (("Save...", "save"), ("Discard", "discard"), ("Cancel", "cancel")):
        top, answer = unsaved_labels.build_dialog(gui.root, ["Label 1"])
        buttons = {str(w.cget("text")): w for row in top.winfo_children() for w in row.winfo_children()}
        buttons[text].invoke()
        assert answer[0] == value


def test_window_add_menu_has_label_layer(gui, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(gui.ctrl, "on_viewer_layer_add_label_nifti", calls.append)
    monkeypatch.setattr(gui.layers, "_ask_nifti", lambda title: str(tmp_path / "x.nii.gz"))
    menu = gui.layers.build_add_menu()
    sub = menu.nametowidget(menu.entrycget("Label layer", "menu"))
    sub.invoke("NIfTI file...")
    assert calls == [str(tmp_path / "x.nii.gz")]


def test_labels_painted_on_a_shown_image_can_be_saved_from_the_question(ctrl, tmp_path, monkeypatch):
    ctrl.open_external(np.ones((32, 28, 6), np.float32), np.eye(4), name="x")
    lid = _painted(ctrl)
    out = tmp_path / "on_image.nii.gz"
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "save")
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(out))
    ctrl.close_external()
    assert out.is_file() and not ctrl.external_mode and lid not in ctrl._layer_dirty
