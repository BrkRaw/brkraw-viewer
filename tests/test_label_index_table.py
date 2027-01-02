"""Multi-index label layers (notes/specs/segment-labels.md S1-S8); headless, fake view, no Tk window."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import viewer_config
from brkraw_viewer.core import labeltable
from brkraw_viewer.core.labelio import load_label_nifti, save_label_nifti
from brkraw_viewer.core.labelstats import labels_csv_text
from brkraw_viewer.core.painter import LabelEditor

from test_core_layers_in_viewer import _View, load, raw_volume


@pytest.fixture
def ctrl(monkeypatch, tmp_path):
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: viewer_config.default_viewer_config())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    c = ViewerController()
    c._view = _View()
    load(c, raw_volume())
    return c


def _paint(ctrl, row, col):
    assert ctrl.on_viewer_paint_press("xy", row, col, "paint", 1)
    ctrl.on_viewer_paint_release()


def _two_index_layer(ctrl):
    lid = ctrl.on_viewer_paint_new_layer()
    assert ctrl.on_viewer_label_add() == 1
    _paint(ctrl, 1, 1)
    assert ctrl.on_viewer_label_add() == 2
    _paint(ctrl, 3, 2)
    return lid, ctrl._layer_data[lid]


def _bad(exc, field):
    assert f"{field}: got" in str(exc.value) and "expected" in str(exc.value)


# ---- S1, S4: the brush writes the active index, erase writes 0, undo covers both ----

def test_paint_two_indices_erase_and_undo(ctrl):
    lid, data = _two_index_layer(ctrl)
    assert set(np.unique(data)) == {0, 1, 2}  # S1: nothing but 0 and the indices
    assert ctrl.active_label_index(lid) == 2
    table = ctrl.label_table(lid)
    assert table[1]["voxels"] == 1 and table[2]["voxels"] == 1
    assert ctrl.on_viewer_paint_press("xy", 3, 2, "erase", 1)
    ctrl.on_viewer_paint_release()
    assert set(np.unique(data)) == {0, 1}
    assert ctrl.on_viewer_paint_undo()  # undoes the erase
    assert set(np.unique(data)) == {0, 1, 2}
    assert ctrl.on_viewer_paint_undo()  # undoes the paint of index 2
    assert set(np.unique(data)) == {0, 1}


def test_painting_never_writes_another_value(ctrl):
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl.add_label_index(lid)
    ctrl.set_active_label_index(lid, 1)
    ctrl.on_viewer_paint_press("xy", 1, 1, "paint", 3)
    ctrl.on_viewer_paint_move("xy", 3, 3)
    ctrl.on_viewer_paint_release()
    assert set(np.unique(ctrl._layer_data[lid])) == {0, 1}


# ---- S2, S3: table rows and actions ----

def test_rows_show_present_indices_and_added_ones(ctrl):
    lid = ctrl.on_viewer_paint_new_layer()
    data = ctrl._layer_data[lid]
    data[0, 0, 0] = 4
    data[1, 1, 1] = 4
    table = ctrl.label_table(lid)
    assert list(table) == [4] and table[4]["voxels"] == 2 and table[4]["name"] == ""
    assert table[4]["rgb"] == labeltable.palette_color(4)
    assert ctrl.add_label_index(lid) == 1  # the next free integer
    assert ctrl.add_label_index(lid) == 2
    rows = ctrl.viewer_label_rows()
    assert [r["index"] for r in rows] == [1, 2, 4]
    assert [r["active"] for r in rows] == [False, True, False]
    assert set(rows[0]) == {"index", "rgb", "name", "voxels", "visible", "active"}


def test_select_makes_the_index_active_and_unknown_is_refused(ctrl):
    lid, _data = _two_index_layer(ctrl)
    ctrl.on_viewer_label_select(1)
    assert ctrl.active_label_index(lid) == 1
    with pytest.raises(ValueError) as e:
        ctrl.on_viewer_label_select(9)
    _bad(e, "index")


def test_recolor_changes_the_image_overlay_per_index(ctrl):
    lid, data = _two_index_layer(ctrl)
    ctrl.on_viewer_label_color(1, (1, 2, 3))
    ctrl.on_viewer_label_color(2, [9, 8, 7])
    colors = ctrl._label_colors(ctrl._layers.get(lid), data)
    assert colors[1] == (1, 2, 3) and colors[2] == (9, 8, 7)
    assert ctrl.label_table(lid)[1]["rgb"] == (1, 2, 3)
    ctrl.on_viewer_label_select(1)
    assert ctrl.viewer_paint_color() == (1, 2, 3)
    assert ctrl.on_viewer_paint_color((5, 5, 5))  # the color button recolors the active index
    assert ctrl.label_table(lid)[1]["rgb"] == (5, 5, 5) and ctrl.label_table(lid)[2]["rgb"] == (9, 8, 7)


def test_rename_and_validation(ctrl):
    lid, _data = _two_index_layer(ctrl)
    ctrl.on_viewer_label_rename(2, "  tumour ")
    assert ctrl.label_table(lid)[2]["name"] == "tumour"
    ctrl.on_viewer_label_rename(2, "")
    assert ctrl.label_table(lid)[2]["name"] == ""
    for bad in (5, None, "a\nb"):
        with pytest.raises(ValueError) as e:
            ctrl.set_label_name(lid, 2, bad)
        _bad(e, "name")
    for bad in ((1, 2), (1, 2, 256), (1, 2, -1), (1.5, 2, 3), "red", (True, 0, 0)):
        with pytest.raises(ValueError) as e:
            ctrl.set_label_color(lid, 1, bad)
        _bad(e, "rgb")
    for bad in (0, -1, True, 1.5, "1", 99):
        with pytest.raises(ValueError) as e:
            ctrl.set_label_name(lid, bad, "x")
        assert "index: got" in str(e.value)


def test_hidden_index_is_not_drawn_but_stays_in_the_data(ctrl):
    lid, data = _two_index_layer(ctrl)
    before = data.copy()
    layer = ctrl._layers.get(lid)
    ctrl.on_viewer_label_visible(1, False)
    assert layer.transparency["values"] == [1]
    assert not ctrl.label_table(lid)[1]["visible"] and ctrl.label_table(lid)[2]["visible"]
    ctrl._render_viewer_views()
    planes = ctrl._layer_planes(ctrl._display_grid(), (0, 0, 0), 0)["xy"]
    assert planes  # the layer still renders its other index
    np.testing.assert_array_equal(data, before)
    ctrl.on_viewer_label_visible(1, True)
    assert "values" not in layer.transparency


def test_remove_without_confirm_keeps_everything(ctrl):
    lid, data = _two_index_layer(ctrl)
    before = data.copy()
    assert ctrl.remove_label_index(lid, 1, confirm=False) is False
    np.testing.assert_array_equal(data, before)
    assert 1 in ctrl.label_table(lid)


def test_remove_with_confirm_clears_voxels_and_is_undoable(ctrl, monkeypatch):
    lid, data = _two_index_layer(ctrl)
    ctrl.set_label_name(lid, 1, "gm")
    ctrl.set_label_color(lid, 1, (1, 1, 1))
    asked = []
    import tkinter.messagebox as mb

    monkeypatch.setattr(mb, "askyesno", lambda *a, **k: asked.append(a) or True)
    assert ctrl.on_viewer_label_remove(1) is True  # no explicit confirm: the dialog is asked
    assert asked and "index 1" in asked[0][1]
    assert set(np.unique(data)) == {0, 2}
    assert 1 not in ctrl.label_table(lid) and lid in ctrl._layer_dirty
    assert ctrl.active_label_index(lid) == 2
    assert ctrl.on_viewer_paint_undo()
    assert set(np.unique(data)) == {0, 1, 2}
    assert ctrl.label_table(lid)[1]["name"] == ""  # the name and color went with the index
    assert ctrl.label_table(lid)[1]["rgb"] == labeltable.palette_color(1)


def test_remove_an_index_without_voxels_drops_the_row(ctrl):
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl.add_label_index(lid)
    assert ctrl.remove_label_index(lid, 1, confirm=True)
    assert ctrl.label_table(lid) == {}


def test_add_refuses_when_the_dtype_is_full(ctrl):
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_data[lid][...] = 1
    ctrl._layer_extra_indices[lid] = set(range(2, 256))
    with pytest.raises(ValueError) as e:
        ctrl.add_label_index(lid)
    _bad(e, "index")


# ---- S6: save and load ----

def test_save_load_round_trip_with_sidecar(ctrl, tmp_path):
    lid, data = _two_index_layer(ctrl)
    ctrl.set_label_name(lid, 1, "gm")
    ctrl.set_label_color(lid, 2, (10, 20, 30))
    ctrl.add_label_index(lid)  # index 3 without voxels is kept by the sidecar
    out = ctrl.on_viewer_paint_save(tmp_path / "seg.nii.gz")
    side = tmp_path / "seg.labels.json"
    assert side.is_file()
    body = json.loads(side.read_text())
    assert body["1"]["name"] == "gm" and body["2"]["rgb"] == [10, 20, 30] and "3" in body
    saved, _aff = load_label_nifti(out)
    np.testing.assert_array_equal(saved, data)  # voxel values unchanged
    lid2 = ctrl.layers_api.load_overlay(out, editable=True, name="again")
    t = ctrl.layers_api.label_table(lid2)
    assert t[1]["name"] == "gm" and t[2]["rgb"] == (10, 20, 30) and t[3]["voxels"] == 0
    assert t[1]["voxels"] == 1
    np.testing.assert_array_equal(ctrl._layer_data[lid2], data)


def test_load_without_sidecar_uses_palette_and_empty_names(ctrl, tmp_path):
    grid = ctrl._display_grid()
    arr = np.zeros(grid.shape, dtype=np.uint8)
    arr[0, 0, 0], arr[1, 1, 1], arr[2, 2, 2] = 2, 2, 5
    path = save_label_nifti(arr, grid.affine, tmp_path / "plain.nii.gz")
    assert not (tmp_path / "plain.labels.json").exists()
    lid = ctrl.layers_api.load_overlay(path)
    t = ctrl.layers_api.label_table(lid)
    assert list(t) == [2, 5]
    assert t[2] == {"name": "", "rgb": labeltable.palette_color(2), "voxels": 2}
    assert t[5]["rgb"] == labeltable.palette_color(5)


def test_save_overlay_api_writes_sidecar_and_malformed_sidecar_is_refused(ctrl, tmp_path):
    grid = ctrl._display_grid()
    arr = np.zeros(grid.shape, dtype=np.uint8)
    arr[0, 0, 0] = 1
    lid = ctrl.layers_api.add_overlay(arr, grid.affine, name="a", kind="label", editable=True)
    ctrl.layers_api.set_label_name(lid, 1, "roi")
    out = ctrl.layers_api.save_overlay(lid, tmp_path / "a.nii.gz")
    assert json.loads((tmp_path / "a.labels.json").read_text())["1"]["name"] == "roi"
    (tmp_path / "a.labels.json").write_text("[1, 2]")
    n = len(ctrl._layers.ids())
    with pytest.raises(ValueError) as e:
        ctrl.layers_api.load_overlay(out)
    _bad(e, "sidecar")
    assert len(ctrl._layers.ids()) == n


def test_sidecar_path_and_reader():
    assert labeltable.sidecar_path("/x/seg.nii.gz") == Path("/x/seg.labels.json")
    assert labeltable.sidecar_path("/x/seg.nii") == Path("/x/seg.labels.json")


# ---- S7: API getters and setters ----

def test_api_getters_and_setters(ctrl):
    lid, _data = _two_index_layer(ctrl)
    t = ctrl.layers_api.label_table(lid)
    assert set(t[1]) == {"name", "rgb", "voxels"}
    t[1]["name"] = "changed"  # read-only: a copy
    assert ctrl.layers_api.label_table(lid)[1]["name"] == ""
    ctrl.layers_api.set_label_name(lid, 1, "gm")
    ctrl.layers_api.set_label_color(lid, 1, (3, 4, 5))
    assert ctrl.layers_api.label_table(lid)[1] == {"name": "gm", "rgb": (3, 4, 5), "voxels": 1}
    with pytest.raises(ValueError):
        ctrl.layers_api.set_label_color(lid, 1, (1, 2))
    with pytest.raises(ValueError):
        ctrl.layers_api.set_label_name(lid, 7, "x")
    with pytest.raises(ValueError) as e:
        ctrl.layers_api.label_table("base")
    _bad(e, "layer_id")


def test_viewer_api_exposes_the_table(ctrl):
    from brkraw_viewer.app.controller.viewer_api import ViewerAPI

    lid, _data = _two_index_layer(ctrl)
    api = ViewerAPI(ctrl)
    api.set_label_name(lid, 2, "wm")
    api.set_label_color(lid, 2, (7, 7, 7))
    assert api.label_table(lid)[2] == {"name": "wm", "rgb": (7, 7, 7), "voxels": 1}


# ---- S5: colors and names reach the label plot, statistics and CSV ----

class _Win:
    def __init__(self):
        self.entries = None

    def exists(self):
        return True

    def set_message(self, text):
        self.entries = None

    def set_data(self, entries, x, *, single_frame):
        self.entries = entries

    def visible_values(self):
        return [e["value"] for e in self.entries or []]


def test_label_plot_has_one_entry_per_index_with_its_color_and_name(ctrl):
    lid, _data = _two_index_layer(ctrl)
    ctrl.set_label_color(lid, 1, (1, 2, 3))
    ctrl.set_label_name(lid, 2, "wm")
    ctrl._single_frame = lambda: True
    ctrl._label_win = win = _Win()
    ctrl._update_label_plot()
    by_value = {e["value"]: e for e in win.entries}
    assert sorted(by_value) == [1, 2]
    assert by_value[1]["color"] == "#010203" and by_value[1]["name"] == ""
    assert by_value[2]["color"] == "#%02x%02x%02x" % labeltable.palette_color(2) and by_value[2]["name"] == "wm"
    ctrl._label_series = {v: {"n_voxels": np.array([1]), "mean": np.array([1.0]), "sd": np.array([0.0]),
                              "sem": np.array([0.0]), "n": np.array([1])} for v in (1, 2)}
    text = ctrl.labels_csv()
    assert "mean_1," in text and "mean_2_wm," in text and "# label 2 (wm): n voxels 1" in text


def test_csv_columns_are_named_by_index_and_name():
    s = {v: {"n_voxels": np.array([2]), "mean": np.array([1.0]), "sd": np.array([0.5]),
             "sem": np.array([0.3]), "n": np.array([2])} for v in (1, 2)}
    text = labels_csv_text(layer="L", scan=1, reco=1, values=[1, 2], series=s, names={2: "gray matter/left"})
    header = [ln for ln in text.splitlines() if ln.startswith("frame")][0]
    assert header == "frame,mean_1,sd_1,sem_1,n_1,mean_2_gray_matter_left,sd_2_gray_matter_left,sem_2_gray_matter_left,n_2_gray_matter_left"
    plain = labels_csv_text(layer="L", scan=1, reco=1, values=[1], series=s)
    assert "frame,mean_1,sd_1,sem_1,n_1" in plain


# ---- core ----

def test_editor_clear_value_is_one_undo_step():
    data = np.zeros((4, 4, 4), dtype=np.uint8)
    data[0, 0, 0] = 2
    data[1, 1, 1] = 2
    data[2, 2, 2] = 3
    ed = LabelEditor(data)
    assert ed.clear_value(2) == 2
    assert set(np.unique(data)) == {0, 3}
    assert ed.clear_value(2) == 0 and ed.can_undo()
    assert ed.undo()
    assert int(data[0, 0, 0]) == 2 and int(data[1, 1, 1]) == 2
    with pytest.raises(ValueError):
        ed.clear_value(0)


# ---- many labels in one call, drawn once ----

def _count(ctrl, monkeypatch, name):
    calls = []
    real = getattr(ctrl, name)
    monkeypatch.setattr(ctrl, name, lambda *a, **k: calls.append(a) or real(*a, **k))
    return calls


def _many_layer(ctrl, n=500):
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl._layer_extra_indices[lid] = set(range(1, n + 1))
    return lid


def _state(ctrl, lid):
    return (ctrl.label_table(lid), dict(ctrl._layer_label_names.get(lid, {})),
            dict(ctrl._layer_custom_colors.get(lid, {})), ctrl._layers.get(lid).transparency)


def test_set_label_table_equals_the_single_calls(ctrl):
    from brkraw_viewer.app.controller.viewer_api import ViewerAPI

    one, _data = _two_index_layer(ctrl)
    ctrl.add_label_index(one)
    ctrl.set_label_name(one, 2, "old")
    ctrl.set_label_name(one, 1, "kept")
    ctrl.set_label_name(one, 2, "")
    ctrl.set_label_color(one, 2, [9, 8, 7])
    ctrl.set_label_name(one, 3, " wm ")
    ctrl.set_label_color(one, 3, (1, 2, 3))
    expected = (ctrl.label_table(one), dict(ctrl._layer_label_names[one]), dict(ctrl._layer_custom_colors[one]))
    ctrl._layer_label_names[one] = {1: "kept", 2: "old"}
    ctrl._layer_custom_colors[one] = {}
    ctrl._layer_label_colors.pop(one, None)
    ViewerAPI(ctrl).set_label_table(one, {2: {"name": "", "rgb": [9, 8, 7]}, 3: {"name": " wm ", "rgb": (1, 2, 3)}})
    assert (ctrl.label_table(one), ctrl._layer_label_names[one], ctrl._layer_custom_colors[one]) == expected
    assert ctrl._label_colors(ctrl._layers.get(one), ctrl._layer_data[one])[2] == (9, 8, 7)
    ctrl.layers_api.set_label_table(one, {1: {"rgb": (4, 4, 4)}, 3: {"name": "gm"}})  # a missing key stays
    t = ctrl.label_table(one)
    assert (t[1]["name"], t[1]["rgb"], t[3]["name"], t[3]["rgb"]) == ("kept", (4, 4, 4), "gm", (1, 2, 3))


def test_set_label_table_draws_and_computes_once_for_500_labels(ctrl, monkeypatch):
    lid = _many_layer(ctrl)
    draws = _count(ctrl, monkeypatch, "_render_viewer_views")
    lists = _count(ctrl, monkeypatch, "_refresh_layer_list")
    plots = _count(ctrl, monkeypatch, "_schedule_label_plot")
    tables = _count(ctrl, monkeypatch, "label_table")
    ctrl.layers_api.set_label_table(lid, {i: {"name": f"r{i}", "rgb": (i % 256, 0, 0)} for i in range(1, 501)})
    assert (len(draws), len(lists), len(plots), len(tables)) == (1, 1, 1, 1)
    assert ctrl._layer_label_names[lid][500] == "r500" and ctrl._layer_custom_colors[lid][300] == (44, 0, 0)


@pytest.mark.parametrize("bad", [
    {99: {"name": "x"}}, {0: {"name": "x"}}, {"2": {"name": "x"}}, {2: {"name": "a\nb"}},
    {2: {"name": None}}, {2: {"rgb": (1, 2)}}, {2: {"rgb": (1, 2, 256)}}, {2: "x"},
])
def test_set_label_table_bad_entry_changes_nothing(ctrl, monkeypatch, bad):
    lid, _data = _two_index_layer(ctrl)
    before = _state(ctrl, lid)
    draws = _count(ctrl, monkeypatch, "_render_viewer_views")
    with pytest.raises(ValueError):
        ctrl.layers_api.set_label_table(lid, {1: {"name": "good", "rgb": (1, 1, 1)}, **bad})
    assert _state(ctrl, lid) == before and not draws


def test_set_label_table_empty_draws_nothing(ctrl, monkeypatch):
    lid, _data = _two_index_layer(ctrl)
    before = _state(ctrl, lid)
    calls = [_count(ctrl, monkeypatch, n) for n in ("_render_viewer_views", "_refresh_layer_list", "_keep_mark")]
    ctrl.layers_api.set_label_table(lid, {})
    assert _state(ctrl, lid) == before and not any(calls)
    with pytest.raises(ValueError):
        ctrl.layers_api.set_label_table("base", {})


def test_import_of_a_label_table_draws_once(ctrl, monkeypatch, tmp_path):
    lid, _data = _two_index_layer(ctrl)
    assert ctrl.on_viewer_label_add() == 3
    ctrl.set_label_name(lid, 2, "kept")
    ctrl.on_viewer_label_visible(3, False)
    path = tmp_path / "labels.txt"
    path.write_text('1 10 20 30 1 0 0 "gm"\n2 40 50 60 1 1 0 ""\n3 70 80 90 1 1 0 "wm"\n9 1 1 1 1 1 0 "no"\n')
    draws = _count(ctrl, monkeypatch, "_render_viewer_views")
    assert ctrl.on_viewer_label_import(path) == 3
    assert len(draws) == 1
    t = ctrl.label_table(lid)
    assert [(t[i]["name"], t[i]["rgb"], t[i]["visible"]) for i in (1, 2, 3)] == [
        ("gm", (10, 20, 30), False), ("kept", (40, 50, 60), True), ("wm", (70, 80, 90), True)]
    assert ctrl._layers.get(lid).transparency["values"] == [1]
