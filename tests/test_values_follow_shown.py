"""Headless regressions for values that depend on the shown frame, grid or layer lifetime."""
from __future__ import annotations

from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

from brkraw_viewer.app.controller import style_panel
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.core import brainmask, colormaps
from brkraw_viewer.ui.tabs.viewer import layers_box
from test_5d_frame_groups import _make
from test_addons_tab_helpers import _Var
from test_core_layers_in_viewer import ctrl, load  # noqa: F401
from test_label_index_table import _Win
from test_layer_safety import _nifti
from test_random_colors import _map
from test_roi_timecourse import env  # noqa: F401
from test_saved_colormaps import home  # noqa: F401


@pytest.fixture
def scan(ctrl):
    ctrl._viewer_frames = 2
    x = np.indices((7, 6, 5), dtype=np.float32)[0]
    load(ctrl, np.stack([x, x + 10], axis=-1), np.eye(4))
    return ctrl


def _popup(monkeypatch, ctl, lid):
    # Keep the real checklist selection and callback methods, replacing only Tk.
    checklist = layers_box.LabelChecklist

    def init(win, parent, items, selected, on_change, title):
        win._items = items
        win._checked = {v for v, _ in items} if selected is None else set(selected)
        win._on_change = on_change
        win._fill = Mock()
        win.alive = True
        win.winfo_exists = lambda: win.alive
        win.destroy = lambda: setattr(win, "alive", False)

    monkeypatch.setattr(checklist, "__init__", init)
    box = layers_box.LayersBox.__new__(layers_box.LayersBox)
    box._callbacks = ctl
    box._selected = lid
    box._rows = ctl.viewer_layer_rows()
    box._labels_win = box._labels_owner = box._on_changed = box.rows_sink = None
    box.tree = Mock()
    box.tree.get_children.return_value = ()
    box.img_base = box.img_on = box.img_off = None
    box.moved_note = Mock()
    for method in ("_display_name", "_fit_value_column", "_refit", "_refresh_buttons", "_refresh_style", "_refresh_3d"):
        setattr(box, method, Mock())
    return box, box.open_labels()


def test_open_checklist_follows_frames_edits_and_removal(scan, monkeypatch):
    data = np.ones(scan._viewer_volume.shape, np.uint8)
    data[0, ..., 0] = 2
    data[0, ..., 1] = 3
    api = scan.layers_api
    affine = scan._display_grid().affine
    lid = api.add_overlay(data, affine, name="atlas", kind="label", copy=False, keep=False)
    scan.on_viewer_layer_3d(lid, mode="Surfaces", labels=[1])
    box, win = _popup(monkeypatch, scan, lid)
    assert win.checked == [1]
    scan.state.viewer.frame_index = 1
    box.refresh()
    assert [v for v, _ in win._items] == [1, 3]
    assert win.checked == [1]
    win.toggle(3)
    assert scan.viewer_layer_3d(lid)["labels"] is None
    data[0, ..., 1] = 4
    api.set_overlay(lid)
    box.refresh()
    assert win.checked == [1, 4]
    api.remove_overlay(lid)
    assert api.add_overlay(data, affine, name="new", kind="label", layer_id=lid, keep=False) == lid
    box.refresh()
    assert not win.winfo_exists()
    win._on_change([4])
    assert scan.viewer_layer_3d(lid)["labels"] is None


def test_checklist_and_rows_survive_underlay_and_space_changes(env, monkeypatch, tmp_path):
    # The phantom has the same affine in each Space, so its crosshair values stay comparable.
    monkeypatch.setattr(env.dataset, "get_scan", lambda sid: object())
    grid = env._display_grid()
    data = np.ones(grid.shape, np.uint8)
    data[0] = 2
    lid = env.layers_api.add_overlay(data, grid.affine, name="atlas", kind="label", keep=False)
    env.on_viewer_layer_3d(lid, mode="Surfaces", labels=[1])
    box, win = _popup(monkeypatch, env, lid)
    win.search_var = _Var("1")

    def check_open():
        box.refresh()
        assert box._labels_win is win and win.winfo_exists()
        assert win.checked == [1]
        assert win.search_var.get() == "1"

    before = env.viewer_layer_rows()
    under = _nifti(tmp_path / "under.nii.gz", np.ones(grid.shape, np.float32), grid.affine)
    env.set_underlay_file(under)
    assert UNDERLAY_ROW_ID in [r["id"] for r in env.viewer_layer_rows()]
    check_open()
    env.clear_underlay()
    check_open()
    assert env.viewer_layer_rows() == before
    env.on_viewer_space_change("raw")
    assert env._layers.get(lid).space == "raw"
    check_open()


def test_style_rebuild_keeps_checklist_and_plot_key_until_id_reuse(scan, monkeypatch):
    grid = scan._display_grid()
    data = np.ones(grid.shape, np.uint8)
    data[0] = 2
    api = scan.layers_api
    lid = api.add_overlay(data, grid.affine, name="atlas", kind="label", copy=False, keep=False)
    scan.on_viewer_layer_3d(lid, mode="Surfaces", labels=[1])
    box, win = _popup(monkeypatch, scan, lid)
    win.search_var = _Var("2")
    key = scan._labels_state_key(scan._labels_layer())
    api.set_style(lid, alpha=0.3)
    # Rebuild the same overlay in the stack without dropping its data, as for a grid change.
    layer = scan._layers.remove(lid, release=False)
    scan._layers.add(replace(layer))
    box.refresh()
    assert box._labels_win is win and win.winfo_exists()
    assert win.checked == [1] and win.search_var.get() == "2"
    assert scan._labels_state_key(scan._labels_layer()) == key
    win.toggle(1)
    assert scan.viewer_layer_3d(lid)["labels"] == []

    api.remove_overlay(lid)
    reused = api.add_overlay(data, grid.affine, name="atlas", kind="label", layer_id=lid, copy=False, keep=False)
    assert reused == lid
    row = next(r for r in scan.viewer_layer_rows() if r["id"] == lid)
    assert row["_owner3d"] == box._labels_owner[1] + 1
    assert scan._labels_state_key(scan._labels_layer()) != key
    win._on_change([2])  # queued before the box refreshes
    assert scan.viewer_layer_3d(lid)["labels"] is None
    box.refresh()
    assert not win.winfo_exists()


def test_reused_array_and_id_drop_registered_mask_and_volume_histogram(scan):
    grid = scan._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    api = scan.layers_api
    shift = np.eye(4)
    shift[0, 3] = 1
    for x in (1, 3):
        data.fill(0)
        data[x, 2, 1] = 1
        lid = api.add_overlay(data, grid.affine, name="mask", kind="label", layer_id="same", copy=False, keep=False)
        scan.set_layer_transform(lid, shift)
        assert scan.viewer_api.layers.roi_timecourse(layer=lid)[1] == [x + 1, x + 11]
        api.remove_overlay(lid)

    image = data.astype(np.float32)
    for high in (5, 11):
        image[0, 0, 0] = high
        lid = api.add_overlay(image, grid.affine, name="image", layer_id="same", copy=False, keep=False)
        assert scan.viewer_style_histogram(lid)["hi"] == high
        api.remove_overlay(lid)


@pytest.mark.parametrize("full", [True, False], ids=["memmap", "preview"])
def test_series_keeps_scan_group_pack_and_affine_behind_derived(monkeypatch, tmp_path, full):
    study = _make(monkeypatch, tmp_path, ("SLICE", "ECHO", "CYCLE"), packs=(2, 2))
    ctl = study.ctrl
    ctl.on_viewer_slicepack_change(1)
    if full:
        assert ctl.start_full_load()
    else:
        # Serve the worker's whole ND answer without changing the preview.
        raw_affine = ctl._viewer_raw_affine
        groups = {"shape": study.sizes, "order": study.flat_order}

        def submit(req):
            start = 2 * req.slicepack_index
            pack = study.truth[:, :, start:start + 2]
            ctl._series_jobs[req.job_id] = ("ok", pack, raw_affine, groups)

        monkeypatch.setattr(ctl._worker, "submit", submit)
    ctl.state.viewer.extra_indices = [2]
    before, affine = ctl.get_series(timeout=1)
    expected = np.asarray(before).copy()
    ctl.show_derived(np.zeros((4, 5, 6), np.float32), np.diag([-3., 2., 1., 1.]), name="summary")
    during, grid = ctl.get_series(timeout=1)
    np.testing.assert_allclose(np.asarray(during), expected)
    np.testing.assert_allclose(grid, affine)
    ctl.close_derived()
    after, grid = ctl.get_series(timeout=1)
    np.testing.assert_allclose(np.asarray(after), expected)
    np.testing.assert_allclose(grid, affine)


def _draw_plot(ctl):
    ctl._label_win = _Win()
    ctl._label_win.shown = True
    ctl._update_label_plot()


def test_shifted_underlay_label_measures_scan_voxels_after_fill_and_undo(scan):
    grid = scan._display_grid()
    shifted = grid.affine.copy()
    shifted[0, 3] += 1
    scan._ul_choice = (2, 1)
    scan._ul_visible = True
    scan._install_underlay(np.ones(grid.shape, np.float32), shifted)
    scan.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    lid = scan.on_viewer_paint_new_layer()
    data = scan._layer_data[lid]
    assert scan.on_viewer_label_add() == 1
    data[1:4, 1:4, 1:4] = 1
    data[2, 2, 2] = 0
    scan._paint_refresh(lid)
    _draw_plot(scan)

    def check(count):
        assert scan.layers_api.roi_timecourse(layer=lid)[1] == [3, 13]
        text = scan.labels_csv()
        assert f": n voxels {count}" in text
        assert text.splitlines()[-2].startswith("0,3,")

    check(26)
    target = scan._fit_current()
    scan._fit_apply(target, brainmask.fill_holes(data == 1, three_d=True), "Fill holes")
    check(27)
    assert scan.on_viewer_paint_undo()
    check(26)
    # The scan grid itself takes the direct path.
    native = np.ones(grid.shape, np.uint8)
    own = scan._add_array_layer(native, grid.affine, name="native", kind="label", editable=True)
    scan.select_layer(own)
    assert scan._label_source()[1] is scan._layer_data[own]


def test_shared_label_edit_recomputes_visible_plot_before_csv(scan):
    grid = scan._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    data[1, 1, 1] = 1
    lid = scan.layers_api.add_overlay(data, grid.affine, name="labels", kind="label", copy=False)
    _draw_plot(scan)
    assert scan._label_series[1]["mean"].tolist() == [1, 11]
    data[1, 1, 1] = 0
    data[4, 1, 1] = 1
    scan.layers_api.set_overlay(lid)
    assert scan.labels_csv().splitlines()[-2].startswith("0,4,")
    assert scan._label_series[1]["mean"].tolist() == [4, 14]


@pytest.mark.usefixtures("home")
def test_saved_atlas_slice_list_and_mask_round_the_same_values(scan):
    scan.on_viewer_save_colormap("atlas", _map())
    grid = scan._display_grid()
    data = np.zeros(grid.shape, dtype=np.float32)
    data[:3] = np.array([0, 0.25, 1], np.float32)[:, None, None]
    lid = scan._add_array_layer(data, grid.affine, name="mask", cmap="atlas")
    scan.on_viewer_layer_3d(lid, mode="Surface")
    assert [v for v, _ in scan.viewer_3d_label_choices(lid)] == [1]
    _, alpha = colormaps.saved_labels_rgba("atlas", data, np.array([1]))
    drawn, = scan.viewer_3d_scene().layers
    np.testing.assert_array_equal(drawn.volume > 0, alpha > 0)
    np.testing.assert_array_equal(alpha > 0, data == 1)


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("where", ["base", "overlay", "api"])
def test_float64_labels_beside_half_integers_agree_in_3d(scan, where):
    scan.on_viewer_save_colormap("atlas", _map())
    grid = scan._display_grid()
    line = np.array([0.49999999, 0.50000001, 1.49999999, 1.50000001, 2.49999999, 2.50000001, 0.0])
    expected = np.array([0, 1, 1, 2, 2, 3, 0])
    data = np.broadcast_to(line[:, None, None], grid.shape).copy()
    if where == "base":
        scan._viewer_frames = 1
        load(scan, data, np.eye(4))
        scan.on_viewer_style_change("base", cmap="atlas")
        lid = "base"
    elif where == "overlay":
        lid = scan._add_array_layer(data, grid.affine, name="mask", cmap="atlas")
    else:
        lid = scan.layers_api.add_overlay(data, grid.affine, name="mask", kind="image", cmap="atlas")
        assert scan.layers_api.get_overlay_array(lid).dtype == np.float64
    scan.on_viewer_layer_3d(lid, mode=scan.viewer_3d_choices(lid)[-1])
    assert [v for v, _ in scan.viewer_3d_label_choices(lid)] == [1, 2, 3]
    drawn, = scan.viewer_3d_scene().layers
    np.testing.assert_array_equal(drawn.volume, np.broadcast_to(expected[:, None, None], grid.shape))
    _, alpha = colormaps.saved_labels_rgba("atlas", data, np.array([1, 2, 3]))
    np.testing.assert_array_equal(alpha > 0, drawn.volume > 0)


def test_volume_histogram_distinguishes_frames_even_when_view_id_repeats(scan, monkeypatch):
    # Model the allocator immediately reusing the previous temporary slice's address.
    monkeypatch.setattr(style_panel, "id", lambda view: 17, raising=False)
    grid = scan._display_grid()
    data = np.zeros(grid.shape + (2,), dtype=np.float32)
    data[0, ..., 0] = 5
    data[0, ..., 1] = 9
    lid = scan._add_array_layer(data, grid.affine, name="frames")
    for frame, expected in ((0, 5), (1, 9), (0, 5)):
        scan.state.viewer.frame_index = frame
        assert scan.viewer_style_histogram(lid)["hi"] == expected
