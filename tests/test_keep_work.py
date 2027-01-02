"""ROIs, layers and the underlay stay while one study is open (controller, no Tk window).

Scans 1 and 2 have the same grid and different data, scan 3 lies elsewhere in the scanner.
"""
from __future__ import annotations

import gc
import weakref
from tkinter import filedialog
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.core.roi import roi_mask
from brkraw_viewer.ui.windows import unsaved_labels
from test_layer_safety import AFFINES, _nifti
from test_roi_timecourse import N, PHANTOM, _Scan, _View, _Win, env  # noqa: F401  (controller on a 4D phantom)

SCALE = {1: 1.0, 2: 3.0, 3: 5.0}
SHIFT = {1: 0.0, 2: 0.0, 3: 7.0}  # mm along x


class _StudyScan(_Scan):
    def __init__(self, sid):
        super().__init__()
        self.sid = sid

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        return super().get_dataobj(reco_id, axis=axis, frames=frames, **kwargs) * SCALE[self.sid]


def _affine(scan, *, space, **_kw):
    out = AFFINES[space].copy()
    out[0, 3] += SHIFT[scan.sid] + (9.0 if _kw.get("flip_x") else 0.0)  # a flip moves the grid here
    return out


class _Rec(_View):
    def __init__(self):
        self.status, self.back, self.waiting = [], (None, ""), ""

    def set_status(self, text):
        self.status.append(text)

    def set_nifti_back(self, label, tooltip):
        self.back = (label, tooltip)

    def set_viewer_roi_waiting(self, text):
        self.waiting = text


@pytest.fixture
def ctrl(env, monkeypatch):
    scans = {sid: _StudyScan(sid) for sid in SCALE}
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scans[sid])
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", _affine)
    monkeypatch.setattr(env.dataset, "get_scan", lambda sid: scans[sid])
    monkeypatch.setattr(env.dataset, "reco_entries", lambda sid: [(1, "")])
    for store in (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans):
        store.clear()
    env._view = _Rec()
    env.state.viewer.space = "scanner"
    env.action_select_scan(1)
    return env


@pytest.fixture
def files(tmp_path):
    folder = tmp_path / "nii"
    folder.mkdir()
    for name in ("a.nii.gz", "b.nii.gz"):
        _nifti(folder / name, np.ones((10, 8, 4), np.float32), np.eye(4))
    return folder


def _expected(sid, geometry, z):
    mask = roi_mask("rect", PHANTOM.shape[:2], geometry)
    return [float((SCALE[sid] * PHANTOM[:, :, z, f])[mask].mean()) for f in range(N)]


def _facts(c):
    return [(r["id"], r["shape"], r["geometry"], r["axis"], r["index"], r["thickness"], r["color"], r["active"])
            for r in c.rois()]


def _two_rois(c):
    c.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    c.set_roi("rect", (3, 5, 2, 4), axis=2, index=2, thickness=3)
    c.on_viewer_roi_color("R2", "#112233")
    c.on_viewer_roi_select("R1")
    return _facts(c)


def _events(c):
    seen = []
    for name in ("roi_added", "roi_removed", "roi_selected"):
        c.viewer_api.events.subscribe(name, lambda n=name, **kw: seen.append((n, kw.get("id"))))
    return seen


def test_another_scan_on_the_same_grid_shows_the_rois_with_its_own_numbers(ctrl):
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    before = _facts(ctrl)
    assert ctrl.roi_timecourse()["values"] == pytest.approx(_expected(1, (0, 2, 0, 1), 1))
    seen = _events(ctrl)
    ctrl.action_select_scan(2)
    assert _facts(ctrl) == before and ctrl._view.waiting == ""
    assert ctrl.roi_timecourse()["values"] == pytest.approx(_expected(2, (0, 2, 0, 1), 1))
    assert not [n for n, _ in seen if n != "roi_selected"]  # nothing added or removed


def test_the_old_numbers_are_never_shown_under_the_new_scan(ctrl):
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    ctrl.deferred = True
    ctrl.action_select_scan(2)
    assert ctrl.roi_timecourse() is None and ctrl._rois["R1"]["series"] is None
    ctrl._on_timecourse_result(ctrl.answer(ctrl.waiting[-1]))
    assert ctrl.roi_timecourse()["values"] == pytest.approx(_expected(2, (0, 2, 0, 1), 1))


def test_another_grid_has_its_own_rois_and_coming_back_brings_the_first_ones(ctrl):
    first = _two_rois(ctrl)
    seen = _events(ctrl)
    ctrl.action_select_scan(3)
    assert ctrl.rois() == [] and ctrl.viewer_api.rois.list() == []
    assert ctrl._view.waiting == "2 ROIs wait on scan 1"
    with pytest.raises(ValueError):
        ctrl.viewer_api.rois.remove("R1")  # a waiting ROI is not handed out
    assert ctrl.set_roi("rect", (0, 1, 0, 1), axis=2, index=1) == "R3"  # ids stay unique
    ctrl.action_select_scan(1)
    assert _facts(ctrl) == first and ctrl._view.waiting == "1 ROI waits on scan 3"
    assert ctrl.roi_timecourse()["values"] == pytest.approx(_expected(1, (0, 2, 0, 1), 1))
    assert not [n for n, _ in seen if n == "roi_removed"] and seen.count(("roi_added", "R3")) == 1
    assert ("roi_selected", None) in seen and seen[-1] == ("roi_selected", "R1")


def test_a_slice_pack_or_hook_change_keeps_the_rois_of_the_same_grid(ctrl):
    before = _two_rois(ctrl)
    ctrl.on_viewer_slicepack_change(0)
    assert _facts(ctrl) == before and ctrl.roi_timecourse() is not None
    ctrl.on_viewer_hook_args_change({"a": 1})  # no hook on: nothing is read again
    assert _facts(ctrl) == before


def test_a_flip_to_another_grid_sets_the_rois_aside_until_it_is_undone(ctrl):
    before = _two_rois(ctrl)
    ctrl.on_viewer_flip_change("x", True)
    assert ctrl.rois() == [] and ctrl._view.waiting == "2 ROIs wait on scan 1"
    ctrl.on_viewer_flip_change("x", False)
    assert _facts(ctrl) == before and ctrl._view.waiting == ""


def test_shown_files_with_one_grid_share_their_rois(ctrl, files):
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    before = _facts(ctrl)
    ctrl.nifti_show(files / "b.nii.gz")
    assert _facts(ctrl) == before


def test_a_change_of_space_and_back_keeps_the_rois(ctrl):
    before = _two_rois(ctrl)
    ctrl.on_viewer_space_change("subject_ras")  # the axes are swapped there: the ROIs may wait
    ctrl.on_viewer_space_change("scanner")
    assert _facts(ctrl) == before


def _paint(c, name="painted"):
    grid = c._display_grid()
    lid = c._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name=name, kind="label", editable=True)
    c.select_layer(lid)
    assert c.on_viewer_paint_press("xy", 2, 7, "paint", 3)
    c.on_viewer_paint_release()
    assert c._layer_data[lid].any() and lid in c._layer_dirty
    return lid


def _study(c):
    """A painted layer, an image layer, an underlay and a ROI on scan 1."""
    grid = c._display_grid()
    image = c._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="map", kind="image")
    c.on_viewer_layer_alpha(image, 0.25)
    c.on_viewer_layer_visible(image, False)
    painted = _paint(c)
    c._ul_choice = (2, 1)
    c._install_underlay(np.full(grid.shape, 5.0, np.float32), grid.affine)
    c.set_display_style("underlay", alpha=0.3)
    c.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    return image, painted


def _layers(c):
    return [(x.id, x.name, x.visible, x.alpha, x.cmap) for x in list(c._layers)[1:]]


def test_show_as_image_parks_the_work_of_the_scan_without_a_question_and_brings_it_back(ctrl, files):
    image, painted = _study(ctrl)
    ctrl.on_viewer_jump(1, 2, 3)
    ctrl.on_viewer_frame_change(4, immediate=True)
    ctrl.state.viewer.zoom = 2.0
    layers, rois, data = _layers(ctrl), _facts(ctrl), ctrl._layer_data[painted].copy()
    ctrl.open_nifti_folder(files)
    ctrl.nifti_show(files / "a.nii.gz")  # the dialog blocker would raise on a question
    assert ctrl._layers.ids() == ["base"] and ctrl.rois() == [] and ctrl.underlay_data() is None
    assert ctrl._ul_choice is None and not ctrl._layer_data and not ctrl._layer_dirty
    assert ctrl.viewer_api.rois.list() == []
    assert "Scan 1 waits with 2 layers, 1 ROI and the underlay" in ctrl._view.status[-1]
    assert ctrl._view.back[0] == "Back to scan 1" and "scan 1" in ctrl._view.back[1]
    ctrl.nifti_show(files / "b.nii.gz")  # one file after the other loses nothing
    ctrl.state.viewer.zoom = 1.0
    ctrl.on_nifti_back()
    st = ctrl.state.viewer
    assert not ctrl.external_mode and ctrl.state.dataset.selected_scan_id == 1 and ctrl._view.back == (None, "")
    assert _layers(ctrl) == layers and _facts(ctrl) == rois
    assert ctrl._selected_layer_id == painted and painted in ctrl._layer_dirty
    assert np.array_equal(ctrl._layer_data[painted], data)
    assert ctrl._ul_choice == (2, 1) and ctrl._ul_style.alpha == pytest.approx(0.3)
    assert ctrl.underlay_data() is not None
    assert (st.space, st.frame_index, st.zoom) == ("scanner", 4, 2.0)
    assert (st.x_index, st.y_index, st.z_index) == (1, 2, 3)
    assert ctrl.on_viewer_paint_undo() and not ctrl._layer_data[painted].any()


def test_shared_underlay_stays_fixed_during_reorient_and_can_be_replaced(ctrl, files):
    ctrl.on_viewer_space_change("subject_ras")
    ctrl.dataset.scan_entries = lambda: [(1, ""), (2, ""), (3, "")]
    ctrl.set_underlay(2)
    original = weakref.ref(ctrl._underlay["data"])
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.nifti_reorient_begin()
    assert "the underlay" not in " ".join(ctrl.nifti_reorient_notes())
    ctrl.nifti_reorient_preview(np.diag([-1., 1., 1., 1.]))
    assert ctrl._underlay["data"] is original()
    ctrl.nifti_reorient_cancel()
    ctrl.set_underlay(3)
    gc.collect()
    assert original() is None
    ctrl.set_display_style("underlay", cmap="hot", alpha=0.4)
    ctrl.on_nifti_back()
    assert ctrl.underlay_choice == {"scan_id": 3, "reco_id": 1}
    assert (ctrl._ul_cmap, ctrl._ul_alpha) == ("hot", 0.4)


def test_a_file_on_the_grid_of_the_scan_does_not_show_the_rois_of_the_scan(ctrl, tmp_path):
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    same = tmp_path / "same.nii.gz"
    _nifti(same, np.ones((10, 8, 4), np.float32), ctrl._display_grid().affine)
    ctrl.nifti_show(same)
    assert ctrl.rois() == [] and ctrl._view.waiting == "1 ROI waits on scan 1"
    assert ctrl.set_roi("rect", (0, 1, 0, 1)) == "R2"
    ctrl.action_select_scan(1)
    assert [r["id"] for r in ctrl.rois()] == ["R1"] and ctrl._view.waiting == "1 ROI waits on same.nii.gz"


def test_another_scan_from_a_shown_file_keeps_the_layers_as_between_scans(ctrl, files):
    painted = _paint(ctrl)
    ctrl.action_select_scan(2)
    assert painted in ctrl._layers.ids()  # between scans: as before
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.action_select_scan(1)
    assert painted in ctrl._layers.ids() and painted in ctrl._layer_dirty


def _leave(c, step, tmp_path, monkeypatch):
    if step == "window":
        return c.on_confirm_close
    if step == "close":
        return c.action_close_dataset
    monkeypatch.setattr(c.dataset, "open_dataset", lambda p: SimpleNamespace(path=p))
    return lambda: c.action_open_dataset(tmp_path / "other")


@pytest.mark.parametrize("answer", ["save", "discard", "cancel"])
@pytest.mark.parametrize("step", ["window", "close", "open"])
def test_dropping_a_waiting_painted_layer_asks_and_names_it(ctrl, files, tmp_path, monkeypatch, step, answer):
    painted = _paint(ctrl)
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    ctrl.nifti_show(files / "a.nii.gz")
    out = tmp_path / "saved.nii.gz"
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels",
                        lambda parent, names: asked.append(list(names)) or answer)
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(out))
    seen = _events(ctrl)
    result = _leave(ctrl, step, tmp_path, monkeypatch)()
    assert asked == [["painted"]] and out.is_file() == (answer == "save")
    removed = [i for n, i in seen if n == "roi_removed"]
    if answer == "cancel":
        assert removed == [] and ctrl.external_mode
        ctrl.action_select_scan(1)
        assert painted in ctrl._layers.ids() and painted in ctrl._layer_dirty and ctrl._layer_data[painted].any()
        assert [r["id"] for r in ctrl.rois()] == ["R1"]
    elif step == "window":
        assert result is True and painted not in ctrl._layer_dirty
    else:
        assert removed == ["R1"] and ctrl._park is None and not ctrl._roi_waiting
        assert painted not in ctrl._layer_data and not ctrl._layers.reserved and ctrl._view.back == (None, "")


def test_labels_painted_on_the_shown_file_are_asked_about_when_it_is_left(ctrl, files, monkeypatch):
    ctrl.nifti_show(files / "a.nii.gz")
    _paint(ctrl, name="on file")
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels",
                        lambda parent, names: asked.append(list(names)) or "discard")
    ctrl.nifti_show(files / "b.nii.gz")
    assert asked == [["on file"]]


def test_a_scan_on_the_grid_of_a_file_does_not_show_the_rois_of_the_file(ctrl, tmp_path):
    same = tmp_path / "same.nii.gz"
    _nifti(same, np.ones((10, 8, 4), np.float32), ctrl._display_grid().affine)
    ctrl.nifti_show(same)
    assert ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1) == "R1"
    ctrl.action_select_scan(1)
    assert ctrl.rois() == [] and ctrl._view.waiting == "1 ROI waits on same.nii.gz"


def test_closing_a_shown_file_without_a_dataset_deletes_its_rois(ctrl, files):
    ctrl.action_close_dataset()
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    seen = _events(ctrl)
    ctrl.close_external()
    assert [i for n, i in seen if n == "roi_removed"] == ["R1"]
    assert not ctrl._roi_waiting and ctrl._view.waiting == ""
    ctrl.nifti_show(files / "a.nii.gz")
    assert ctrl.rois() == []


def test_showing_the_next_file_without_a_dataset_keeps_the_rois(ctrl, files):
    ctrl.action_close_dataset()
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    before = _facts(ctrl)
    seen = _events(ctrl)
    ctrl.nifti_show(files / "b.nii.gz")
    assert _facts(ctrl) == before and not [n for n, _ in seen if n == "roi_removed"]


def test_opening_the_first_dataset_over_a_shown_file_makes_its_rois_wait(ctrl, files, tmp_path, monkeypatch):
    ctrl.action_close_dataset()
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    before = _facts(ctrl)
    seen = _events(ctrl)
    _leave(ctrl, "open", tmp_path, monkeypatch)()
    assert not ctrl.external_mode and ctrl.rois() == [] and ctrl._view.waiting == "1 ROI waits on a.nii.gz"
    assert not [n for n, _ in seen if n == "roi_removed"]
    ctrl.nifti_show(files / "a.nii.gz")
    assert _facts(ctrl) == before


def _removed(seen):
    return [i for n, i in seen if n == "roi_removed"]


def test_a_derived_image_on_the_grid_of_the_scan_shows_the_rois_of_the_scan(ctrl):
    before = _two_rois(ctrl)
    grid = ctrl._display_grid()
    volume, affine = PHANTOM.astype(np.float32), np.array(grid.affine)  # 4D: a time series to plot
    assert volume.shape[:3] == grid.shape
    seen = _events(ctrl)
    ctrl.viewer_api.show_derived(volume * 7.0, affine, name="same grid")
    assert _facts(ctrl) == before and ctrl._view.waiting == "" and _removed(seen) == []
    values = ctrl.roi_timecourse()["values"]  # computed from the derived data
    assert values == pytest.approx([7.0 * v for v in _expected(1, (0, 2, 0, 1), 1)])
    ctrl.viewer_api.close_derived()
    assert _facts(ctrl) == before
    assert ctrl.roi_timecourse()["values"] == pytest.approx(_expected(1, (0, 2, 0, 1), 1))
    moved = affine.copy()
    moved[0, 3] += 4.0
    ctrl.viewer_api.show_derived(volume, moved, name="elsewhere")
    assert ctrl.rois() == [] and ctrl._view.waiting == "2 ROIs wait on scan 1"
    ctrl.viewer_api.close_derived()
    assert _facts(ctrl) == before and _removed(seen) == []


def test_a_change_of_space_that_fits_keeps_the_rois_where_they_are_in_the_image(ctrl):
    before = _two_rois(ctrl)
    ctrl.on_viewer_space_change("raw")  # same matrix and axes, another affine
    assert ctrl.state.viewer.space == "raw"
    assert _facts(ctrl) == before and ctrl._view.waiting == ""


def test_a_roi_that_does_not_fit_the_new_space_waits_and_comes_back(ctrl):
    before = _two_rois(ctrl)
    shape = ctrl._viewer_volume.shape[:3]
    seen = _events(ctrl)
    ctrl.on_viewer_space_change("subject_ras")  # the axes are swapped there
    assert ctrl.state.viewer.space == "subject_ras"
    assert ctrl._viewer_volume.shape[:2] != shape[:2]  # the drawn planes do not fit
    assert ctrl.rois() == [] and ctrl.viewer_api.rois.list() == []
    assert ctrl._view.waiting == "2 ROIs wait on scan 1" and sorted(ctrl._roi_waiting) == ["R1", "R2"]
    assert ctrl.roi_timecourse() is None and _removed(seen) == []
    ctrl.on_viewer_space_change("scanner")
    assert _facts(ctrl) == before and ctrl._view.waiting == "" and not ctrl._roi_waiting
    assert ctrl.roi_timecourse()["values"] == pytest.approx(_expected(1, (0, 2, 0, 1), 1))
    assert _removed(seen) == []


def test_closing_the_last_file_deletes_the_rois_of_every_file_shown_before(ctrl, tmp_path):
    ctrl.action_close_dataset()
    paths = []
    for n, name in enumerate(("a.nii.gz", "b.nii.gz", "c.nii.gz")):
        affine = np.eye(4)
        affine[0, 3] = 10.0 * n  # three grids
        paths.append(tmp_path / name)
        _nifti(paths[-1], np.ones((10, 8, 4), np.float32), affine)
    seen = _events(ctrl)
    for path in paths:
        ctrl.nifti_show(path)
        assert ctrl.rois() == []
        ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    assert sorted(ctrl._roi_waiting) == ["R1", "R2"] and [r["id"] for r in ctrl.rois()] == ["R3"]
    assert _removed(seen) == []
    ctrl.close_external()
    assert sorted(_removed(seen)) == ["R1", "R2", "R3"]  # one each
    assert not ctrl._roi_waiting and ctrl.rois() == [] and ctrl._view.waiting == ""
    for path in paths:
        ctrl.nifti_show(path)
        assert ctrl.rois() == []


def test_the_colors_of_the_layers_come_back(ctrl, files):
    image, painted = _study(ctrl)
    ctrl.viewer_api.layers.set_style(image, cmap="hot")
    ctrl.set_label_color(painted, 1, (10, 20, 30))
    ctrl.set_display_style("underlay", cmap="hot")

    def colors():
        return ([(x.id, x.cmap, x.neg_cmap, x.border_color) for x in ctrl._layers],
                {i: v["rgb"] for i, v in ctrl.label_table(painted).items()}, ctrl._ul_style.cmap)

    before = colors()
    assert before[0][1][1] == "hot" and before[1][1] == (10, 20, 30) and before[2] == "hot"
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.on_nifti_back()
    assert colors() == before


def test_waiting_layers_and_rois_are_not_handed_out_to_extensions(ctrl, files):
    image, painted = _study(ctrl)
    listed = [x.id for x in ctrl.viewer_api.layers.list_layers()]
    seen = _events(ctrl)
    ctrl.nifti_show(files / "a.nii.gz")
    assert [x.id for x in ctrl.viewer_api.layers.list_layers()] == ["base"]
    for lid in (image, painted):
        with pytest.raises((KeyError, ValueError)):
            ctrl.viewer_api.layers.get_overlay_array(lid)
    assert ctrl.viewer_api.rois.list() == []
    with pytest.raises(ValueError):
        ctrl.viewer_api.rois.remove("R1")
    ctrl.on_nifti_back()
    assert [x.id for x in ctrl.viewer_api.layers.list_layers()] == listed
    assert [r["id"] for r in ctrl.viewer_api.rois.list()] == ["R1"]
    assert _removed(seen) == [] and "roi_added" not in [n for n, _ in seen]


@pytest.mark.parametrize("step", ["close", "open"])
def test_the_memory_of_what_waits_is_released_with_the_dataset(ctrl, files, tmp_path, monkeypatch, step):
    image, painted = _study(ctrl)
    refs = [weakref.ref(ctrl._layer_data[image]), weakref.ref(ctrl._layer_data[painted]),
            weakref.ref(ctrl._underlay["data"])]
    ctrl.nifti_show(files / "a.nii.gz")
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "discard")
    _leave(ctrl, step, tmp_path, monkeypatch)()
    gc.collect()
    assert ctrl._park is None and [r() for r in refs] == [None, None, None]


def test_the_underlay_stays_at_another_scan(ctrl):
    grid = ctrl._display_grid()
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(np.full(grid.shape, 5.0, np.float32), grid.affine)
    ctrl.action_select_scan(2)
    assert ctrl._ul_choice == (2, 1) and ctrl.underlay_data() is not None


def test_another_reco_on_the_same_grid_shows_the_rois_with_its_own_numbers(ctrl, monkeypatch):
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, ""), (2, "")])
    scan = ctrl.dataset.get_scan(1)
    scan.avail = {r: SimpleNamespace(file_visu_pars={}) for r in (1, 2)}
    scan.image_info = {r: {"num_cycles": N, "dataobj": None} for r in (1, 2)}
    plain = scan.get_dataobj
    scan.get_dataobj = lambda reco_id, **kw: plain(reco_id, **kw) * (11.0 if reco_id == 2 else 1.0)
    before = _two_rois(ctrl)
    ctrl.action_select_reco(2)
    assert _facts(ctrl) == before
    assert ctrl.roi_timecourse()["values"] == pytest.approx([11.0 * v for v in _expected(1, (0, 2, 0, 1), 1)])


def test_back_from_a_file_restores_the_reco_and_the_space(ctrl, files, monkeypatch):
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, ""), (2, "")])
    scan = ctrl.dataset.get_scan(1)
    scan.avail = {r: SimpleNamespace(file_visu_pars={}) for r in (1, 2)}
    scan.image_info = {r: {"num_cycles": N, "dataobj": None} for r in (1, 2)}
    ctrl.action_select_reco(2)
    ctrl.on_viewer_space_change("raw")
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    before = _facts(ctrl)
    ctrl.nifti_show(files / "a.nii.gz")
    ctrl.on_nifti_back()
    assert (ctrl.state.dataset.selected_scan_id, ctrl.state.dataset.selected_reco_id) == (1, 2)
    assert ctrl.state.viewer.space == "raw" and _facts(ctrl) == before


def test_single_frame_statistics_are_of_the_shown_image(ctrl, tmp_path):
    first, second = tmp_path / "one.nii.gz", tmp_path / "two.nii.gz"
    _nifti(first, np.full((10, 8, 4), 2.0, np.float32), np.eye(4))
    _nifti(second, np.full((10, 8, 4), 9.0, np.float32), np.eye(4))
    ctrl.nifti_show(first)
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    assert ctrl.roi_statistics("R1")["mean"] == pytest.approx(2.0)
    ctrl.nifti_show(second)
    assert ctrl.roi_statistics("R1")["mean"] == pytest.approx(9.0)


def test_the_plot_window_of_a_waiting_roi_is_closed(ctrl):
    ctrl.set_roi("rect", (0, 2, 0, 1), axis=2, index=1)
    win = ctrl._rois["R1"]["win"] = _Win()
    ctrl.action_select_scan(3)
    assert win.destroyed and ctrl._roi_waiting["R1"]["series"] is None


@pytest.mark.parametrize("change", ["slicepack", "hook"])
def test_a_slice_pack_or_hook_change_to_another_grid_sets_the_rois_aside(ctrl, monkeypatch, change):
    before = _two_rois(ctrl)
    if change == "hook":
        ctrl._viewer_hook_enabled, ctrl._viewer_hook_name, ctrl._viewer_hook_args = True, "x", {}

    def act(value):
        monkeypatch.setitem(SHIFT, 1, 4.0 * value)  # the grid of what is read now
        convert_worker._meta_cache.clear()
        ctrl._roi_link_cache = {}
        if change == "slicepack":
            ctrl.on_viewer_slicepack_change(value)
        else:
            ctrl.on_viewer_hook_args_change({"a": value})

    act(1)
    assert ctrl.rois() == [] and ctrl._view.waiting == "2 ROIs wait on scan 1"
    act(0)
    assert _facts(ctrl) == before and ctrl._view.waiting == ""


# ----- the listed layers go with their study -----


def _listed(c):
    return [x.id for x in c.viewer_api.layers.list_layers()]


def _all_layers(c):
    """Image, painted label, scan and NIfTI file layers on scan 1; ``(ids, weak references to the arrays)``."""
    image, painted = _study(c)
    grid = c._display_grid()
    other = c._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="S2 R1", kind="image")
    from_file = c._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="over.nii.gz", kind="image")
    c._nifti_ids().add(from_file)
    ids = [image, painted, other, from_file]
    assert _listed(c) == ["base", *ids]
    return ids, [weakref.ref(c._layer_data[i]) for i in ids]


def _removals(c):
    removed = []
    c._layers.subscribe(lambda event, lid, detail: removed.append(lid) if event == "layer_removed" else None)
    return removed


def _other_study(c, monkeypatch):
    monkeypatch.setattr(c.dataset, "open_dataset", lambda p: SimpleNamespace(path=p))
    monkeypatch.setattr(c.dataset, "scan_entries", lambda: [(1, "")])


def _temporary_mask(ctrl):
    grid = ctrl._display_grid()
    lid = ctrl.viewer_api.layers.add_overlay(
        np.zeros(grid.shape, np.uint8), grid.affine, name="edit copy", kind="label", editable=True, keep=False,
    )
    ctrl.select_layer(lid)
    assert ctrl.on_viewer_paint_press("xy", 2, 7, "paint", 3)
    ctrl.on_viewer_paint_release()
    assert ctrl._layer_data[lid].any() and not ctrl.viewer_paint_state()["dirty"]
    return lid


@pytest.mark.parametrize("layer_state", ["live", "parked", "returned"])
@pytest.mark.parametrize("close", [True, False], ids=["study-close", "autosave-only"])
def test_temporary_overlay_is_absent_when_reopened(ctrl, files, tmp_path, monkeypatch, layer_state, close):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(ctrl, "_ask_unsaved_labels", lambda *a, **kw: pytest.fail("unexpected save prompt"))
    _other_study(ctrl, monkeypatch)
    path = tmp_path / "study"
    ctrl.start_keeping_work()
    assert ctrl.action_open_dataset(path)
    grid = ctrl._display_grid()
    mask = np.ones(grid.shape, np.uint8)
    layers = ctrl.viewer_api.layers
    kept = layers.add_overlay(mask, grid.affine, name="original", kind="label", editable=True)
    temporary = _temporary_mask(ctrl)
    layers.add_overlay(mask, grid.affine, name="preview", keep=False)
    if layer_state != "live":
        painted = layers.get_overlay_array(temporary)
        ctrl.nifti_show(files / "a.nii.gz")
        assert temporary in ctrl._layers.reserved
        if layer_state == "returned":
            ctrl.action_select_scan(3)
            assert ctrl._viewer_volume_at[0] == 3
            ctrl.action_select_scan(1)
            assert ctrl._viewer_volume_at[0] == 1
            np.testing.assert_array_equal(layers.get_overlay_array(temporary), painted)
            assert temporary not in ctrl._layer_dirty

    study = ctrl._keep
    study.collected = 0.0
    ctrl._keep_poll()
    assert study.saver.flush(10.0)
    saved = study.store.load()
    assert [entry["id"] for entry in saved.document["layers"]] == [kept]
    assert "left_out" not in saved.document
    assert saved.names == ("layer/" + saved.document["layers"][0]["key"],)
    if close:
        assert ctrl.on_confirm_close()
        ctrl.action_close_dataset()
        assert not ctrl.state.dataset.is_open
    else:
        # Simulate process loss after autosave, with no final collection or close dialog.
        ctrl._keep = None
        study.saver.close()
        study.store.unlock()
        ctrl._drop_study_layers()

    assert ctrl.action_open_dataset(path)
    assert _listed(ctrl) == ["base", kept]
    np.testing.assert_array_equal(layers.get_overlay_array(kept), mask)
    ctrl.action_close_dataset()


def test_temporary_overlay_can_be_removed_and_its_id_reused(ctrl):
    api = ctrl.viewer_api
    assert "layers.add_overlay.keep" in api.features
    lid = _temporary_mask(ctrl)
    api.layers.remove_overlay(lid)
    assert _listed(ctrl) == ["base"]
    grid = ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    with pytest.raises(ValueError, match="keep: got"):
        api.layers.add_overlay(data, grid.affine, name="invalid", keep=0)
    assert api.layers.add_overlay(data, grid.affine, name="new", kind="label", editable=True, layer_id=lid) == lid
    ctrl.select_layer(lid)
    assert ctrl.on_viewer_paint_press("xy", 2, 7, "paint", 3)
    ctrl.on_viewer_paint_release()
    with pytest.raises(ValueError, match="unsaved paint edits"):
        api.layers.remove_overlay(lid)


def test_only_the_persistent_painted_layer_prompts_after_parking(ctrl, files, monkeypatch):
    _paint(ctrl, name="original")
    temporary = _temporary_mask(ctrl)
    ctrl.nifti_show(files / "a.nii.gz")
    asked = []
    monkeypatch.setattr(ctrl, "_ask_unsaved_labels", lambda names, **kw: asked.append(names) or "cancel")
    assert not ctrl.on_confirm_close()
    assert asked == [["original"]]
    ctrl.on_nifti_back()
    ctrl.viewer_api.layers.remove_overlay(temporary)


@pytest.mark.parametrize("step", ["close", "open"])
def test_close_or_another_dataset_removes_every_listed_layer(ctrl, tmp_path, monkeypatch, step):
    ids, refs = _all_layers(ctrl)
    removed = _removals(ctrl)
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "discard")
    if step == "close":
        ctrl.action_close_dataset()
        assert _listed(ctrl) == []
    else:
        _other_study(ctrl, monkeypatch)
        assert ctrl.action_open_dataset(tmp_path / "other")
        assert _listed(ctrl) == ["base"]  # the scan of the new study only
    for lid in ids:
        assert removed.count(lid) == 1 and lid not in ctrl._layer_data
    assert not ctrl._layer_dirty and not ctrl._layer_editors
    gc.collect()
    assert [r() for r in refs] == [None] * len(refs)


@pytest.mark.parametrize("step", ["close", "open"])
def test_cancel_at_the_unsaved_question_keeps_every_layer(ctrl, tmp_path, monkeypatch, step):
    _all_layers(ctrl)
    before = _layers(ctrl)
    removed = _removals(ctrl)
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "cancel")
    _leave(ctrl, step, tmp_path, monkeypatch)()
    assert _layers(ctrl) == before and removed == []
    assert ctrl._ul_choice == (2, 1) and [r["id"] for r in ctrl.rois()] == ["R1"]


def test_closing_behind_a_shown_file_keeps_the_layers_of_the_file(ctrl, files, monkeypatch):
    _study(ctrl)
    ctrl.nifti_show(files / "a.nii.gz")
    on_file = _paint(ctrl, name="on file")
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "discard")
    ctrl.action_close_dataset()
    assert ctrl.external_mode and _listed(ctrl) == ["base", on_file] and ctrl._park is None


@pytest.mark.parametrize("shown_file", [False, True])
def test_a_dataset_that_cannot_be_opened_leaves_everything(ctrl, files, tmp_path, monkeypatch, shown_file):
    image, painted = _study(ctrl)
    ctrl._layer_dirty.clear()  # nothing to ask about here
    before = (_layers(ctrl), _facts(ctrl))
    if shown_file:
        ctrl.nifti_show(files / "a.nii.gz")
    path = ctrl.state.dataset.path
    removed = _removals(ctrl)

    def refuse(p):
        raise OSError("not a study")

    monkeypatch.setattr(ctrl.dataset, "open_dataset", refuse)
    with pytest.raises(OSError):
        ctrl.action_open_dataset(tmp_path / "broken")
    assert removed == [] and ctrl.state.dataset.path == path and ctrl.external_mode is shown_file
    if shown_file:
        ctrl.action_select_scan(1)
    assert (_layers(ctrl), _facts(ctrl)) == before
    assert _listed(ctrl) == ["base", image, painted] and ctrl._ul_choice == (2, 1) and ctrl.underlay_data() is not None


def test_the_same_dataset_opened_again_keeps_the_layers(ctrl, monkeypatch):
    ids, _refs = _all_layers(ctrl)
    ctrl._layer_dirty.clear()
    removed = _removals(ctrl)
    _other_study(ctrl, monkeypatch)
    assert ctrl.action_open_dataset(ctrl.state.dataset.path)
    assert _listed(ctrl) == ["base", *ids] and all(i in ctrl._layer_data for i in ids)
    assert removed.count("base") <= 1  # the scan's own layer may be made anew


def test_a_scan_layer_still_loading_is_not_added_over_the_next_study(ctrl):
    ctrl._sl_jobs = {"scanlayer-1": (2, 1, "S2 R1")}
    ctrl.action_close_dataset()
    ctrl._on_scan_layer_result(SimpleNamespace(job_id="scanlayer-1", shm_name=None))
    assert _listed(ctrl) == []


def test_a_study_that_fails_while_read_leaves_the_present_one(monkeypatch):
    from brkraw_viewer.app.controller import dataset as dataset_module

    class _Broken:
        subject, avail = {}, {}

        def info(self, **kwargs):
            raise OSError("broken")

    monkeypatch.setattr(dataset_module.brkapi, "BrukerLoader", lambda path, **kwargs: _Broken())
    store = dataset_module.DatasetController()
    present = store._loader = object()
    with pytest.raises(OSError):
        store.open_dataset("broken")
    assert store._loader is present


# ----- layers that wait behind a shown file -----


def _waiting(c, files):
    """The layers of ``_all_layers`` behind a shown NIfTI file: ``(ids, weak references)``."""
    ids, refs = _all_layers(c)
    c.nifti_show(files / "a.nii.gz")
    assert c._layers.ids() == ["base"] and [lay.id for lay in c._park["layers"]] == ids
    return ids, refs


@pytest.mark.parametrize("step", ["close", "open"])
def test_waiting_layers_send_layer_removed_once_when_the_study_goes(ctrl, files, tmp_path, monkeypatch, step):
    ids, refs = _waiting(ctrl, files)
    removed = _removals(ctrl)
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "discard")
    if step == "close":
        ctrl.action_close_dataset()
    else:
        _other_study(ctrl, monkeypatch)
        assert ctrl.action_open_dataset(tmp_path / "other")
    assert [removed.count(lid) for lid in ids] == [1] * len(ids)
    assert not ctrl._layers.reserved and ctrl._park is None
    gc.collect()
    assert [r() for r in refs] == [None] * len(refs)


@pytest.mark.parametrize("step", ["close", "open"])
def test_cancel_sends_nothing_for_the_waiting_layers(ctrl, files, tmp_path, monkeypatch, step):
    ids, _refs = _waiting(ctrl, files)
    removed = _removals(ctrl)
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "cancel")
    _leave(ctrl, step, tmp_path, monkeypatch)()
    assert not set(removed) & set(ids) and [lay.id for lay in ctrl._park["layers"]] == ids


def test_waiting_layers_that_come_back_send_no_layer_removed(ctrl, files):
    ids, _refs = _waiting(ctrl, files)
    removed = _removals(ctrl)
    ctrl.on_nifti_back()
    assert _listed(ctrl) == ["base", *ids] and not set(removed) & set(ids)


def test_a_discarded_waiting_layer_is_reported_once(ctrl, files, monkeypatch):
    ids, _refs = _waiting(ctrl, files)
    assert ids[1] in ctrl._park["state"]["sets"]["_layer_dirty"]  # the painted one is asked about
    removed = _removals(ctrl)
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "discard")
    ctrl.action_close_dataset()
    assert sorted(x for x in removed if x in ids) == sorted(ids)


def test_waiting_layers_lost_by_a_reload_are_reported_too(ctrl, files, monkeypatch):
    ids, _refs = _waiting(ctrl, files)
    removed = _removals(ctrl)
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", lambda parent, names: "discard")
    _other_study(ctrl, monkeypatch)
    assert ctrl.action_open_dataset(ctrl.state.dataset.path)
    assert [removed.count(lid) for lid in ids] == [1] * len(ids) and not ctrl._layers.reserved
