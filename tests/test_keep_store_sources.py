"""Layers read from a scan or a file, and the underlay, are there again when a study is opened again.

The studies, the controller and the helpers are those of tests/test_keep_store_rois.py; the kept work goes to
a temporary ``BRKRAW_CONFIG_HOME``. The last test uses a real window (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb).
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import time

import numpy as np
import pytest

from brkraw_viewer.app.controller import keeping
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.app.services import work_store
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest
from test_keep_store_rois import _document, _draw, _open, _poll, _work, make  # noqa: F401  (fixture)
from test_layer_safety import _nifti
from test_paint_tool_gui import _open_window, _setup_window
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)
from tk_close import close_root

MATRIX = np.array([[1.0, 0, 0, 2.0], [0, 1.0, 0, -1.0], [0, 0, 1.0, 0.5], [0, 0, 0, 1.0]])


@pytest.fixture(autouse=True)
def folders(tmp_path):
    (tmp_path / "one").mkdir()


def _settle(ctrl, timeout=10.0):
    """Until every source that can be read has arrived."""
    end = time.monotonic() + timeout
    while True:
        ctrl._keep_sources_step()
        study = ctrl._keep
        if study is None or (study.loading is None and not study.waiting and not study.inbox):
            break
        assert time.monotonic() < end, "a source did not arrive"
        time.sleep(0.005)
    ctrl._keep_say()


def _again(make, tmp_path, name="one", **kw):
    ctrl = _open(make(**kw), tmp_path, name)
    _settle(ctrl)
    return ctrl


def _new(ctrl, act):
    before = set(ctrl._layers.ids())
    act()
    (lid,) = [i for i in ctrl._layers.ids() if i not in before]
    return lid


def _file(path, ctrl, value=1, dtype=np.float32):
    """A NIfTI file on the shown grid."""
    grid = ctrl._display_grid()
    data = np.zeros(grid.shape, dtype)
    data[1:4, 1:4, 1:3] = value
    return _nifti(path, data, grid.affine)


def _files(ctrl, folder):
    """One layer of each source; the first one switches the Space to subject_ras."""
    _file(folder / "image.nii.gz", ctrl)
    image = ctrl.add_nifti_layer(folder / "image.nii.gz")
    image = image or ctrl._layers.ids()[-1]
    _file(folder / "atlas.nii.gz", ctrl, 2, np.uint8)
    atlas = _new(ctrl, lambda: ctrl.add_nifti_label_layer(folder / "atlas.nii.gz"))
    _file(folder / "over.nii.gz", ctrl, 3, np.uint8)
    over = _new(ctrl, lambda: ctrl.viewer_api.layers.load_overlay(folder / "over.nii.gz"))
    scan = _new(ctrl, lambda: ctrl.add_scan_layer(2, 1))
    return image, atlas, over, scan


def _facts(ctrl, lid):
    layer = ctrl._layers.get(lid)
    source = layer.threshold_layer
    return (
        layer.name, layer.kind, layer.source, layer.space, np.round(layer.affine, 6).tolist(), layer.shape,
        layer.visible, layer.alpha, layer.cmap, layer.window, layer.interpolation, layer.negative,
        layer.neg_cmap, layer.neg_window, layer.threshold, layer.below,
        None if source is None else ctrl._layers.get(source).name, layer.outline, layer.fill, layer.borders,
        layer.border_color, layer.transparency, layer.frame_policy, layer.fixed_frame,
        None if layer.transform is None else layer.transform.tolist(), ctrl._layer_data[lid].tolist(),
        ctrl._layer_label_names.get(lid), ctrl._layer_custom_colors.get(lid),
        ctrl._layer_extra_indices.get(lid), ctrl._layer_active_index.get(lid),
        ctrl.__dict__.get("_layer_lut_source", {}).get(lid), ctrl.__dict__.get("_layer_3d", {}).get(lid),
        ctrl._selected_layer_id == lid, lid in ctrl._nifti_ids(),
    )


def _names(ctrl):
    return [lay.name for lay in ctrl._layers][1:]


def _entries(tmp_path, **kw):
    return _document(tmp_path, **kw).get("layers", [])


def test_every_kind_and_field_is_there_again(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    image, atlas, over, scan = _files(ctrl, tmp_path)
    ctrl._layers.update(image, alpha=0.4, cmap="hot", window=(0.5, 2.0), interpolation="nearest",
                        negative=True, neg_cmap="gray", neg_window=(0.1, 1.0), threshold=0.5, below="hide",
                        threshold_layer=scan, outline=True, border_color="#102030", name="map")
    ctrl._layers.set_transform(image, MATRIX)
    ctrl.set_label_name(atlas, 2, "cortex")
    ctrl.set_label_color(atlas, 2, (10, 20, 30))
    added = ctrl.add_label_index(atlas)
    ctrl.set_label_visible(atlas, 2, False)
    ctrl._layers.update(atlas, fill=False, borders=True, border_color="#112233", visible=False)
    ctrl.__dict__.setdefault("_layer_lut_source", {})[atlas] = "table.lut"
    ctrl.__dict__.setdefault("_layer_3d", {})[scan] = {"mode": "mip", "glass": 0.5}
    ctrl._layers.move(scan, 1)
    ctrl.select_layer(atlas)
    assert added
    order = _names(ctrl)
    ids = (image, atlas, over, scan)
    before = {ctrl._layers.get(i).name: _facts(ctrl, i) for i in ids}
    ctrl.action_close_dataset()

    entries = _entries(tmp_path)
    assert [e["name"] for e in entries] == order and all("from" in e and "shape" not in e for e in entries)
    stored = {e["name"]: e for e in entries}
    assert stored["map"]["threshold_layer"] == stored[order[0]]["key"]
    assert stored["map"]["from"]["relative"] is None  # outside the study folder
    assert not list(_work(tmp_path).glob("*.npy")) and _document(tmp_path)["shown"]["space"] == "subject_ras"

    again = make()
    told = []
    again._layers.subscribe(lambda event, lid, detail: told.append(lid) if event == "layer_added" else None)
    _open(again, tmp_path)
    _settle(again)
    assert _names(again) == order and set(told) >= set(ids)
    assert {again._layers.get(i).name: _facts(again, i) for i in ids} == before
    assert again._view.notes[-1].endswith(": 4 layers") and not again._layer_dirty
    again.action_close_dataset()
    assert _entries(tmp_path) == entries


def test_mixed_layers_keep_their_order_whatever_arrives_first(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    scan = _new(ctrl, lambda: ctrl.add_scan_layer(2, 1))
    painted = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_data[painted][1, 1, 1] = 1
    ctrl._layer_dirty.add(painted)
    ctrl._keep_voxels_changed(painted)
    _file(tmp_path / "image.nii.gz", ctrl)
    ctrl.add_nifti_layer(tmp_path / "image.nii.gz")
    order = _names(ctrl)
    assert ctrl._layers.ids()[1] == scan and len(order) == 3
    ctrl._layer_dirty.discard(painted)  # saved by the person: still editable, kept with its voxels
    ctrl.action_close_dataset()
    entries = _entries(tmp_path)

    again = make()
    step, again._keep_sources_step = again._keep_sources_step, lambda: None
    _open(again, tmp_path)
    assert _names(again) == [order[1]]  # the voxels came with the first image, the sources are not read
    again._keep.waiting.reverse()
    assert again._keep_collect(again._keep)[0]["layers"] == entries  # at their places while they load
    again._keep_sources_step = step
    _settle(again)
    assert _names(again) == order


def test_the_threshold_finds_its_layer_under_a_new_id(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    first = _new(ctrl, lambda: ctrl.add_scan_layer(2, 1))
    second = _new(ctrl, lambda: ctrl.add_scan_layer(3, 1))
    ctrl._layers.update(first, threshold=2.0, threshold_layer=second)
    ctrl.action_close_dataset()
    path = _work(tmp_path) / "work.json"
    document = json.loads(path.read_text())
    document["layers"][1]["id"] = "renumbered"
    path.write_text(json.dumps(document))
    again = _again(make, tmp_path)
    layer = again._layers.get(first)
    assert (layer.threshold, layer.threshold_layer) == (2.0, "renumbered")


@pytest.mark.parametrize("what", ["gone", "changed"])
def test_a_file_that_is_gone_or_changed(make, tmp_path, what):
    ctrl = _open(make(), tmp_path)
    _file(tmp_path / "atlas.nii.gz", ctrl)
    ctrl.add_nifti_layer(tmp_path / "atlas.nii.gz")
    ctrl.action_close_dataset()
    entries = _entries(tmp_path)
    if what == "gone":
        (tmp_path / "atlas.nii.gz").unlink()
        why = "the file is not there"
    else:
        os.utime(tmp_path / "atlas.nii.gz", ns=(1, 1))
        why = "the file has changed"
    again = _again(make, tmp_path)
    assert _names(again) == [] and again._view.notes[-1].endswith(f": atlas: {why}")
    _draw(again)
    again.action_close_dataset()
    assert _entries(tmp_path) == entries


def test_a_file_that_moved_with_the_study(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _file(tmp_path / "one" / "atlas.nii.gz", ctrl)
    ctrl.add_nifti_layer(tmp_path / "one" / "atlas.nii.gz")
    ctrl.action_close_dataset()
    assert _entries(tmp_path)[0]["from"]["relative"] == "atlas.nii.gz"
    shutil.move(str(tmp_path / "one"), str(tmp_path / "moved"))
    again = _again(make, tmp_path, "moved")
    assert _names(again) == ["atlas"]
    again.action_close_dataset()
    stored = _entries(tmp_path, name="moved")[0]["from"]
    assert stored["path"] == str(tmp_path / "moved" / "atlas.nii.gz")


def test_a_scan_that_is_not_there(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.add_scan_layer(2, 1)
    ctrl.add_scan_layer(3, 1)
    ctrl.action_close_dataset()
    entries = _entries(tmp_path)
    again = _again(make, tmp_path, scan_ids=(1, 3))
    assert len(_names(again)) == 1
    assert again._view.notes[-1].endswith(": 1 layer; S2 R1: not in this study")
    again.action_close_dataset()
    assert _entries(tmp_path) == entries


def test_more_than_two_reasons_are_counted(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    for name in ("a", "b", "c"):
        _file(tmp_path / f"{name}.nii.gz", ctrl)
        ctrl.add_nifti_layer(tmp_path / f"{name}.nii.gz")
    ctrl.action_close_dataset()
    for name in ("a", "b", "c"):
        (tmp_path / f"{name}.nii.gz").unlink()
    again = _again(make, tmp_path)
    assert again._view.notes[-1].endswith(
        ": a: the file is not there; b: the file is not there; and 1 more")


def test_closing_before_the_sources_arrived_and_after(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _files(ctrl, tmp_path)
    ctrl.action_close_dataset()
    entries = _entries(tmp_path)

    early = make()
    held, submit = [], early._worker.submit
    early._worker.submit = lambda req: (held.append(req) if str(getattr(req, "job_id", "")).startswith("keeplayer-")
                                        else submit(req))
    _open(early, tmp_path)
    _settle_until(early, lambda: held)
    early.action_close_dataset()
    assert _entries(tmp_path) == entries
    submit(held[0])  # the answer for a study that is gone
    early._keep_sources_step()
    assert early._layers.ids() == []

    late = _again(make, tmp_path)
    assert len(_names(late)) == 4
    late.action_close_dataset()
    assert _entries(tmp_path) == entries


def _settle_until(ctrl, ready, timeout=10.0):
    end = time.monotonic() + timeout
    while not ready():
        ctrl._keep_sources_step()
        assert time.monotonic() < end
        time.sleep(0.005)


def test_a_label_from_a_file_that_is_then_edited(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _file(tmp_path / "atlas.nii.gz", ctrl, 2, np.uint8)
    ctrl.add_nifti_label_layer(tmp_path / "atlas.nii.gz")
    ctrl.action_close_dataset()
    again = _again(make, tmp_path)
    lid = again._layers.ids()[1]
    data = again._layer_data[lid] = again._layer_data[lid].copy()
    data[0, 0, 0] = 5
    again._layers.get(lid).editable = True
    again._keep_voxels_changed(lid)
    again.action_close_dataset()
    (entry,) = _entries(tmp_path)
    assert "from" not in entry and entry["shape"]
    third = _again(make, tmp_path)
    assert third._layer_data[third._layers.ids()[1]][0, 0, 0] == 5 and len(_names(third)) == 1


def test_an_extension_image_is_named_in_the_note(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    grid = ctrl._display_grid()
    for name in ("first", "second", "third"):
        ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name=name, kind="image")
    ctrl.action_close_dataset()
    assert _document(tmp_path)["left_out"] == ["first", "second", "third"]
    again = _again(make, tmp_path)
    assert again._view.notes[-1].endswith(": 1 ROI; not kept: first, second and 1 more")


@pytest.mark.parametrize("kind", ["image", "label"])
def test_an_extension_layer_alone_is_named_in_the_note(make, tmp_path, kind):
    ctrl = _open(make(), tmp_path)
    grid = ctrl._display_grid()
    data = np.ones(grid.shape, np.float32 if kind == "image" else np.uint8)
    ctrl.viewer_api.layers.add_overlay(data, grid.affine, name="map", kind=kind)
    ctrl.action_close_dataset()
    assert _document(tmp_path)["left_out"] == ["map"] and not _entries(tmp_path)
    again = _again(make, tmp_path)
    assert again._view.notes[-1].startswith("Restored work of ")
    assert again._view.notes[-1].endswith(": not kept: map")


def test_an_empty_paint_layer_alone_makes_no_folder(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.on_viewer_paint_new_layer()
    ctrl.action_close_dataset()
    assert not _work(tmp_path).exists()


def test_a_file_layer_changed_in_place_is_not_read_from_its_file_again(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _file(tmp_path / "image.nii.gz", ctrl)
    image = _new(ctrl, lambda: ctrl.add_nifti_layer(tmp_path / "image.nii.gz"))
    _file(tmp_path / "atlas.nii.gz", ctrl, 2, np.uint8)
    atlas = _new(ctrl, lambda: ctrl.add_nifti_label_layer(tmp_path / "atlas.nii.gz"))
    _file(tmp_path / "over.nii.gz", ctrl, 3, np.uint8)
    layers = ctrl.viewer_api.layers
    over = _new(ctrl, lambda: layers.load_overlay(tmp_path / "over.nii.gz", editable=True))
    names = [ctrl._layers.get(i).name for i in (image, atlas, over)]
    ctrl._keep_save(ctrl._keep)  # kept as they were read
    assert ctrl._keep.saver.flush(10.0)
    assert ["from" in e for e in _entries(tmp_path)] == [True, True, False]
    for lid in (image, atlas, over):
        data = ctrl._layer_data[lid] = np.array(ctrl._layer_data[lid], copy=True)
        data[0, 0, 0] = 9
        layers.set_overlay(lid)
    ctrl.action_close_dataset()

    (entry,) = _entries(tmp_path)
    assert entry["name"] == names[2] and "from" not in entry and entry["shape"]
    assert _document(tmp_path)["left_out"] == names[:2]
    again = _again(make, tmp_path)
    assert _names(again) == names[2:]
    assert again._layer_data[again._layers.ids()[1]][0, 0, 0] == 9
    assert again._view.notes[-1].endswith(f": 1 layer; not kept: {names[0]}, {names[1]}")


def _requests(ctrl):
    seen, submit = [], ctrl._worker.submit

    def record(req):
        if isinstance(req, LoadVolumeRequest):
            seen.append((str(req.job_id).split("-")[0], req.scan_id, req.space))
        submit(req)

    ctrl._worker.submit = record
    return seen


def _work_without_drawn_on(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.set_underlay(3, 1)  # scan 3 has a different grid
    ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_data[lid][1, 2, 1] = 1
    ctrl._paint_refresh(lid)
    ctrl.clear_underlay()
    ctrl.action_close_dataset()
    document = _document(tmp_path)
    (entry,) = document["layers"]
    assert entry.pop("drawn_on") == UNDERLAY_ROW_ID
    (_work(tmp_path) / "work.json").write_text(json.dumps(document))
    return lid


def test_old_label_waits_for_the_first_image_of_its_grid(make, tmp_path):
    lid = _work_without_drawn_on(make, tmp_path)
    again = _again(make, tmp_path)
    assert lid in again._label_image_unknown and lid not in again._label_images
    again.set_underlay(2, 1)  # still on the grid of scan 1
    assert lid in again._label_image_unknown
    again.set_underlay(3, 1)
    assert again._label_images[lid] == UNDERLAY_ROW_ID and lid not in again._label_image_unknown
    again.clear_underlay()
    again.on_viewer_layer_alpha(lid, 0.25)
    again.action_close_dataset()
    assert _entries(tmp_path)[0]["drawn_on"] == UNDERLAY_ROW_ID


def test_parked_label_images_leave_with_the_study_even_when_ids_are_reused(make, tmp_path):
    waiting = _work_without_drawn_on(make, tmp_path)
    ctrl = _again(make, tmp_path)
    ctrl.select_layer(None)
    ctrl.on_viewer_paint_draw_on("base")
    known = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_data[known][1, 2, 1] = 1
    ctrl._paint_refresh(known)
    assert ctrl._label_images[known] == "base" and waiting in ctrl._label_image_unknown
    path = _file(tmp_path / "shown.nii.gz", ctrl)
    ctrl.nifti_show(path)
    assert known not in ctrl._label_images and waiting not in ctrl._label_image_unknown
    parked = {e["id"]: e for e in ctrl._keep_collect(ctrl._keep)[0]["layers"]}
    assert parked[known]["drawn_on"] == "base" and "drawn_on" not in parked[waiting]
    ctrl.action_close_dataset()
    assert ctrl._park is None
    grid = ctrl._display_grid()
    for lid in (known, waiting):
        new = ctrl._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name="new",
                                    kind="label", editable=True, layer_id=lid)
        assert new == lid
        assert lid not in ctrl._label_images and lid not in ctrl._label_image_unknown


def test_restoring_work_and_removing_the_underlay_restores_the_scan_alpha(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.set_display_style("base", alpha=0.85)
    ctrl.set_underlay(2, 1)
    ctrl.set_display_style("base", alpha=0.25)
    ctrl.set_display_style("underlay", alpha=0.45, cmap="viridis")
    ctrl.action_close_dataset()

    again = _again(make, tmp_path)
    assert again.state.viewer.style.alpha == 0.25
    assert (again._ul_alpha, again._ul_cmap) == (0.45, "viridis")
    again.nifti_show(_file(tmp_path / "shown.nii.gz", again))
    kept = again._keep_collect(again._keep)[0]["shown"]["underlay"]
    assert (kept["scan_alpha_before"], kept["scan_alpha"]) == (0.85, 0.25)
    again.on_nifti_back()
    assert again.state.viewer.style.alpha == 0.25
    again.clear_underlay()
    assert again.state.viewer.style.alpha == 0.85


def test_old_work_with_one_style_keeps_the_underlay_window(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.set_underlay(2, 1)
    ctrl.action_close_dataset()
    path = _work(tmp_path) / "work.json"
    document = _document(tmp_path)
    kept = document["shown"]["underlay"]
    kept.pop("scan_alpha")
    kept.pop("scan_alpha_before")
    kept["style"] = {"alpha": 1.0, "cmap": "hot", "window": [1.0, 9.0], "interpolation": "linear"}
    path.write_text(json.dumps(document))

    again = _again(make, tmp_path)
    assert (again._ul_cmap, again._ul_alpha, again._ul_window) == ("gray", 1.0, (1.0, 9.0))
    assert again.state.viewer.style.alpha == 0.6
    again.clear_underlay()
    assert again.state.viewer.style.alpha == 1.0


def test_the_underlay_of_a_scan(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.set_underlay(2, 1)
    ctrl.set_display_style("underlay", cmap="hot", alpha=0.3, interpolation="linear")
    ctrl.set_underlay_window((1.0, 9.0))
    ctrl.on_viewer_layer_visible("__underlay__", False)
    ctrl.action_close_dataset()
    kept = _document(tmp_path)["shown"]["underlay"]
    assert kept["from"]["scan"] == 2 and kept["from"]["shape"] == [10, 8, 4] and not kept["visible"]

    again = make()
    seen = _requests(again)
    _again_open = _open(again, tmp_path)
    assert [s for s in seen if s[0] == "viewer"] == [("viewer", 1, "scanner")]
    assert [s[1] for s in seen if s[0] == "underlay"] == [2]
    assert _again_open.underlay_choice == {"scan_id": 2, "reco_id": 1} and again._underlay is not None
    assert (again._ul_cmap, again._ul_alpha, again._ul_smooth, again._ul_window, again._ul_visible) == (
        "hot", 0.3, True, (1.0, 9.0), False)
    again.action_close_dataset()
    assert _document(tmp_path)["shown"]["underlay"] == kept


def test_the_underlay_of_a_file(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.set_underlay_file(_file(tmp_path / "t2.nii.gz", _nifti_space(ctrl)))
    ctrl.action_close_dataset()
    assert _document(tmp_path)["shown"]["space"] == "subject_ras"

    again = make()
    seen = _requests(again)
    _open(again, tmp_path)
    _settle(again)
    assert seen == [("viewer", 1, "subject_ras")]
    assert again._underlay is not None and again.underlay_choice["path"] == str(tmp_path / "t2.nii.gz")
    again.action_close_dataset()

    (tmp_path / "t2.nii.gz").unlink()
    third = _again(make, tmp_path)
    assert third.underlay_choice is None and third._view.notes[-1].endswith("; t2: the file is not there")
    third.action_close_dataset()
    assert _document(tmp_path)["shown"]["underlay"]["from"]["path"] == str(tmp_path / "t2.nii.gz")


def _nifti_space(ctrl):
    ctrl.on_viewer_space_change("subject_ras")
    return ctrl


def test_the_underlay_of_a_scan_that_has_changed(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.set_underlay(2, 1)
    ctrl.action_close_dataset()
    path = _work(tmp_path) / "work.json"
    document = json.loads(path.read_text())
    document["shown"]["underlay"]["from"]["shape"] = [3, 3, 3]
    path.write_text(json.dumps(document))
    again = _again(make, tmp_path)
    assert again.underlay_choice is None and again._view.notes[-1].endswith("; S2 R1: the scan has changed")
    again.action_close_dataset()
    assert _document(tmp_path)["shown"]["underlay"]["from"]["shape"] == [3, 3, 3]


def test_an_underlay_alone_makes_no_folder(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.set_underlay(2, 1)
    _poll(ctrl)
    ctrl.action_close_dataset()
    assert not work_store.work_root().exists()


def test_removing_a_restored_layer(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.add_scan_layer(2, 1)
    ctrl.add_scan_layer(3, 1)
    ctrl.action_close_dataset()
    again = _again(make, tmp_path)
    assert again.on_viewer_layer_delete(again._layers.ids()[1])
    again.action_close_dataset()
    assert [e["from"]["scan"] for e in _entries(tmp_path)] == [3]


def test_two_controllers_on_one_study(make, tmp_path):
    first = _open(make(), tmp_path)
    first.add_scan_layer(2, 1)
    _poll(first)
    second = _again(make, tmp_path)
    assert len(_names(second)) == 1
    assert second._view.notes[-1] == (
        "This study is open in another window: its work is shown, changes here are not kept")
    second.add_scan_layer(3, 1)
    _poll(second)
    assert len(_entries(tmp_path)) == 1


def test_work_without_from_and_unknown_fields(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    _draw(ctrl)
    ctrl.add_scan_layer(2, 1)
    ctrl.action_close_dataset()
    path = _work(tmp_path) / "work.json"
    document = json.loads(path.read_text())
    document["layers"][0]["later"] = {"a": 1}
    document["layers"][0]["from"]["more"] = 2
    document["layers"].append({"key": "odd", "from": {"type": "cloud"}})
    path.write_text(json.dumps(document))
    again = _again(make, tmp_path)
    assert len(_names(again)) == 1 and "1 could not be read" in again._view.notes[-1]
    again.action_close_dataset()
    first, odd = _entries(tmp_path)
    assert first["later"] == {"a": 1} and first["from"]["more"] == 2 and odd == document["layers"][1]


def _collect_twenty_layers(make, tmp_path, monkeypatch):
    """Collect the work of 20 file layers 20 times and save once; returns the time of each collection."""
    ctrl = _open(make(), tmp_path)
    _file(tmp_path / "image.nii.gz", ctrl)
    for _ in range(20):
        ctrl.add_nifti_layer(tmp_path / "image.nii.gz")
    study = ctrl._keep
    ctrl._keep_save(study)
    study.saver.flush(10.0)

    def no(*_a, **_kw):
        raise AssertionError("saving reads no source")

    monkeypatch.setattr(ctrl, "_load_nifti_volume", no)
    monkeypatch.setattr(ctrl, "_keep_file_note", no)
    monkeypatch.setattr(keeping, "load_label_nifti", no)
    monkeypatch.setattr(keeping, "_file_of", no)
    seen = _requests(ctrl)
    times = []
    for _ in range(20):
        start = time.perf_counter()
        document = ctrl._keep_collect(study)[0]
        times.append(time.perf_counter() - start)
    ctrl._layers.update(ctrl._layers.ids()[1], alpha=0.2)
    assert study.changed
    ctrl._keep_save(study)
    assert len(document["layers"]) == 20 and not seen
    return times


def test_nothing_is_read_while_collecting(make, tmp_path, monkeypatch):
    _collect_twenty_layers(make, tmp_path, monkeypatch)


@pytest.mark.speed
def test_speed_of_collecting(make, tmp_path, monkeypatch):
    times = _collect_twenty_layers(make, tmp_path, monkeypatch)
    assert statistics.median(times) < 0.005


def test_a_change_of_the_underlay_marks_the_work(make, tmp_path):
    ctrl = _open(make(), tmp_path)
    ctrl.set_underlay(2, 1)
    for change in (lambda: ctrl.set_display_style("underlay", alpha=0.2), lambda: ctrl.set_underlay_window((0.0, 5.0)),
                   lambda: ctrl.on_viewer_layer_visible("__underlay__", False), ctrl.clear_underlay):
        ctrl._keep.changed = False
        change()
        assert ctrl._keep.changed


def test_layers_are_there_in_a_new_window(monkeypatch, tmp_path, gui_gate):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    _setup_window(monkeypatch, tmp_path)

    def opening(ctrl):
        monkeypatch.setattr(ctrl.dataset, "scan_entries", lambda: [(1, "")])
        monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "")])
        monkeypatch.setattr(ctrl, "_keep_study_uid", lambda: None)
        ctrl.start_keeping_work()
        ctrl._keep_opening = True  # as inside action_open_dataset
        ctrl._keep_open(ctrl.state.dataset.path)
        ctrl._keep_opening = False

    def names(g):
        g.ctrl._keep_sources_step()
        return [lay.name for lay in g.ctrl._layers][1:]

    first = _open_window(tmp_path, before_load=opening)
    try:
        _file(tmp_path / "image.nii.gz", first.ctrl)
        first.ctrl.add_nifti_layer(tmp_path / "image.nii.gz")
        first.ctrl.add_scan_layer(1, 1)
        assert first.pump(lambda: len(names(first)) == 2)
        order = names(first)
        first.ctrl._keep_leave()
    finally:
        close_root(first.root)
    second = _open_window(tmp_path, before_load=opening)
    try:
        assert second.pump(lambda: names(second) == order)
        second.ctrl._keep_leave()
    finally:
        close_root(second.root)
