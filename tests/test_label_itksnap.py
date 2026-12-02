"""ITK-SNAP label description import/export (notes/specs/viewer-itksnap-labels.md)."""
from __future__ import annotations

import json

import pytest

from brkraw_viewer.core import labeltable
from brkraw_viewer.core.labelio import save_label_nifti

from test_label_index_table import _two_index_layer, ctrl  # noqa: F401

ITK_FIXTURE = """################################################
# ITK-SnAP Label Description File
# File format:
# IDX   -R-  -G-  -B-  -A--  VIS MSH  LABEL
# Fields:
#    IDX:   Zero-based index
################################################
    0     0    0    0        0  0  0    "Clear Label"
    1   255    0    0        1  1  1    "Left  Cortex"
    2     0  255    0        1  0  1    "Right"
    4     0    0  255      0.5  1  1    "Odd one"
"""


def test_round_trip_names_with_spaces(tmp_path):
    table = {1: {"name": "left  cortex", "rgb": (1, 2, 3)}, 3: {"name": "", "rgb": (255, 0, 9), "visible": False}}
    out = labeltable.write_itksnap(tmp_path / "x_itksnap.txt", table)
    text = out.read_text()
    assert '0     0    0    0        0  0  0    "Clear Label"' in text and text.startswith("#")
    back = labeltable.read_itksnap(out)
    assert back[1] == {"name": "left  cortex", "rgb": (1, 2, 3), "visible": True}
    assert back[3]["rgb"] == (255, 0, 9) and back[3]["visible"] is False and 0 not in back


def test_read_itksnap_fixture(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(ITK_FIXTURE)
    t = labeltable.read_itksnap(f)
    assert sorted(t) == [1, 2, 4]
    assert t[1]["name"] == "Left  Cortex" and t[2]["visible"] is False and t[4]["rgb"] == (0, 0, 255)


def test_read_itksnap_rejects_garbage(tmp_path):
    f = tmp_path / "g.txt"
    f.write_text("hello\nworld\n")
    with pytest.raises(ValueError):
        labeltable.read_itksnap(f)


def test_save_writes_both_files(ctrl, tmp_path):
    lid, _ = _two_index_layer(ctrl)
    ctrl.set_label_name(lid, 1, "gm matter")
    ctrl.on_viewer_paint_save(tmp_path / "seg.nii.gz")
    assert (tmp_path / "seg.labels.json").is_file()
    t = labeltable.read_itksnap(tmp_path / "seg_itksnap.txt")
    assert t[1]["name"] == "gm matter" and sorted(t) == [1, 2]


def test_load_order_json_then_itksnap_then_palette(ctrl, tmp_path):
    grid = ctrl._display_grid()
    import numpy as np
    arr = np.zeros(grid.shape, dtype=np.uint8)
    arr[0, 0, 0], arr[1, 1, 1] = 1, 2
    path = save_label_nifti(arr, grid.affine, tmp_path / "s.nii.gz")
    (tmp_path / "s_itksnap.txt").write_text(ITK_FIXTURE)
    t = ctrl.layers_api.label_table(ctrl.layers_api.load_overlay(path))
    assert t[1]["name"] == "Left  Cortex" and t[1]["rgb"] == (255, 0, 0) and 4 in t
    (tmp_path / "s.labels.json").write_text(json.dumps({"1": {"name": "j", "rgb": [5, 5, 5]}}))
    t = ctrl.layers_api.label_table(ctrl.layers_api.load_overlay(path))
    assert t[1]["name"] == "j" and 4 not in t
    (tmp_path / "s.labels.json").unlink()
    (tmp_path / "s_itksnap.txt").write_text("not a label file\n")
    t = ctrl.layers_api.label_table(ctrl.layers_api.load_overlay(path))
    assert t[1]["name"] == "" and t[1]["rgb"] == labeltable.palette_color(1)
    (tmp_path / "s_itksnap.txt").unlink()
    (tmp_path / "s.txt").write_text(ITK_FIXTURE)
    t = ctrl.layers_api.label_table(ctrl.layers_api.load_overlay(path))
    assert t[2]["rgb"] == (0, 255, 0)


def test_import_button_handler_applies_to_matching_indices(ctrl, tmp_path):
    lid, _ = _two_index_layer(ctrl)
    f = tmp_path / "d.txt"
    f.write_text(ITK_FIXTURE)
    assert ctrl.on_viewer_label_import(f) == 2  # 1 and 2 match, 4 does not
    t = ctrl.label_table(lid)
    assert t[1]["name"] == "Left  Cortex" and t[1]["rgb"] == (255, 0, 0)
    assert t[2]["rgb"] == (0, 255, 0) and t[2]["visible"] is False and 4 not in t
    ctrl.set_label_color(lid, 1, (9, 9, 9))  # still editable
    assert ctrl.label_table(lid)[1]["rgb"] == (9, 9, 9)
