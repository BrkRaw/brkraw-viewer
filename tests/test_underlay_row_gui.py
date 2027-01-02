"""Spec G: the underlay is a row of the Layers list, the Window bar is gone, the "+" button is a menu.

Same set-up as tests/test_layers_box_gui.py (a real ``MainWindow`` on a synthetic phantom). Runs only with a
display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb).
"""

from __future__ import annotations

from tkinter import ttk
from types import SimpleNamespace

import numpy as np
import pytest

from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

OPTIONS = [
    {"scan_id": 1, "reco_id": 1, "label": "S1 R1 PhantomA"},
    {"scan_id": 2, "reco_id": 1, "label": "S2 R1 PhantomB"},
]


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


def _entries(menu):
    last = menu.index("end")
    out = []
    for i in range(0 if last is None else last + 1):
        if menu.type(i) in ("command", "cascade"):
            out.append((i, menu.type(i), menu.entrycget(i, "label")))
    return out


def _submenu(menu, label):
    for i, kind, text in _entries(menu):
        if kind == "cascade" and text == label:
            return menu.nametowidget(menu.entrycget(i, "menu"))
    raise AssertionError(f"no cascade {label!r}")


def _invoke(menu, label):
    for i, kind, text in _entries(menu):
        if text == label:
            menu.invoke(i)
            return
    raise AssertionError(f"no entry {label!r} in {_entries(menu)}")


def _install_underlay(gui, value=42.0):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(np.full(grid.shape, value, np.float32), grid.affine)
    gui.root.update()


def test_window_bar_and_underlay_popup_are_gone(gui):
    box = gui.layers
    assert not hasattr(box, "underlay_button") and not hasattr(box, "underlay_dialog")
    right = gui.right
    assert not hasattr(right, "_win_min_entry") and not hasattr(right, "_win_preset_var")
    labels = [str(w.cget("text")) for w in _walk(right) if isinstance(w, ttk.Label)]
    assert "Window" not in labels
    texts = [str(w.cget("text")) for w in _walk(gui.win) if isinstance(w, ttk.Button)]
    assert "Underlay..." not in texts and not any(t.startswith("Underlay:") for t in texts)


def test_canvas_window_reset_and_drag_still_work(gui):
    ctrl = gui.ctrl
    ctrl.set_viewer_window((10.0, 50.0))
    gui.root.update()
    assert ctrl.state.viewer.window == (10.0, 50.0)
    gui.right._on_window_reset("xy", 3)
    gui.root.update()
    assert ctrl.state.viewer.window is None
    gui.right._window_press(SimpleNamespace(x=10, y=10))
    gui.right._window_move(SimpleNamespace(x=40, y=20))
    gui.root.update()
    assert ctrl.state.viewer.window is not None
    gui.right._win_drag = None
    ctrl.on_viewer_window_reset()  # the controller wrappers (viewer_api) keep working
    assert ctrl.state.viewer.window is None


def test_add_menu_structure(gui, monkeypatch):
    monkeypatch.setattr(gui.ctrl, "underlay_options", lambda: list(OPTIONS))
    menu = gui.layers.build_add_menu()
    assert [(k, t) for _i, k, t in _entries(menu)] == [
        ("command", "New label layer"), ("cascade", "Label layer"), ("cascade", "Underlay"),
        ("cascade", "Image layer"),
    ]
    assert [t for _i, _k, t in _entries(_submenu(menu, "Label layer"))] == ["NIfTI file..."]
    for name in ("Underlay", "Image layer"):
        sub = _submenu(menu, name)
        labels = [t for _i, _k, t in _entries(sub)]
        assert labels == [o["label"] for o in OPTIONS] + ["NIfTI file..."]


def test_add_menu_new_label_layer(gui):
    before = list(gui.ctrl._layers.ids())
    _invoke(gui.layers.build_add_menu(), "New label layer")
    gui.root.update()
    added = [i for i in gui.ctrl._layers.ids() if i not in before]
    assert len(added) == 1 and gui.ctrl._layers.get(added[0]).kind == "label"


def test_add_menu_entries_reach_the_controller(gui, monkeypatch, tmp_path):
    ctrl, box = gui.ctrl, gui.layers
    monkeypatch.setattr(ctrl, "underlay_options", lambda: list(OPTIONS))
    calls = []
    monkeypatch.setattr(ctrl, "on_viewer_underlay_select", lambda label: calls.append(("ul", label)))
    monkeypatch.setattr(ctrl, "on_viewer_layer_add_scan", lambda sid, rid=1: calls.append(("img", sid, rid)))
    monkeypatch.setattr(ctrl, "on_viewer_underlay_nifti", lambda path: calls.append(("ulf", path)))
    monkeypatch.setattr(ctrl, "on_viewer_layer_add_nifti", lambda path: calls.append(("imgf", path)))
    monkeypatch.setattr(box, "_ask_nifti", lambda title: str(tmp_path / "x.nii.gz"))
    menu = box.build_add_menu()
    _invoke(_submenu(menu, "Underlay"), "S2 R1 PhantomB")
    _invoke(_submenu(menu, "Image layer"), "S1 R1 PhantomA")
    _invoke(_submenu(menu, "Underlay"), "NIfTI file...")
    _invoke(_submenu(menu, "Image layer"), "NIfTI file...")
    assert calls == [
        ("ul", "S2 R1 PhantomB"), ("img", 1, 1),
        ("ulf", str(tmp_path / "x.nii.gz")), ("imgf", str(tmp_path / "x.nii.gz")),
    ]


def test_nifti_file_dialog_cancel_does_nothing(gui, monkeypatch):
    ctrl, box = gui.ctrl, gui.layers
    calls = []
    monkeypatch.setattr(ctrl, "on_viewer_underlay_nifti", lambda path: calls.append(path))
    monkeypatch.setattr(box, "_ask_nifti", lambda title: "")
    box.add_underlay_nifti()
    assert calls == []


def test_underlay_row_has_no_source_list(gui):
    box = gui.layers
    _install_underlay(gui)
    box.tree.selection_set("__underlay__")
    gui.root.update()
    assert box.selected_layer == "__underlay__"
    assert "Source" not in [str(w.cget("text")) for w in _walk(box._style_parent) if isinstance(w, ttk.Label)]
    for attr in ("source_frame", "underlay_combo", "underlay_var", "_underlay_synced",
                 "_refresh_underlay", "_on_underlay_select"):
        assert not hasattr(box, attr)


def test_scan_right_click_replaces_the_underlay_chosen_by_plus(gui, monkeypatch):
    ctrl, box, sb = gui.ctrl, gui.layers, gui.win.sidebar
    scans = [(1, "A"), (2, "B")]
    monkeypatch.setattr(ctrl.dataset, "scan_entries", lambda: scans)
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "1")])
    sb.set_scan_list(scans)
    before = box.tree.get_children()
    _invoke(_submenu(box.build_add_menu(), "Underlay"), "S1 R1")
    gui.root.update()
    assert ctrl.underlay_choice == {"scan_id": 1, "reco_id": 1}
    assert box.tree.get_children() == before + ("__underlay__",)
    assert box.tree.set("__underlay__", "name") == "S1 R1"

    posted = []
    monkeypatch.setattr("brkraw_viewer.ui.main.sidebar.post_menu", lambda menu, *, at: posted.append(menu))
    x, y, _, h = sb.tree.bbox("s2", "protocol")
    sb.tree.event_generate("<Button-3>", x=x + 5, y=y + h // 2)
    assert posted == [sb._row_menu]
    _invoke(posted[0], "Use as underlay")
    gui.root.update()
    assert ctrl.underlay_choice == {"scan_id": 2, "reco_id": 1}
    assert box.tree.get_children() == before + ("__underlay__",)
    assert box.tree.set("__underlay__", "name") == "S2 R1"


def test_left_click_on_another_scan_keeps_the_underlay_row(gui, monkeypatch):
    ctrl, box, sb = gui.ctrl, gui.layers, gui.win.sidebar
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "1")])
    sb.set_scan_list([(1, "A"), (2, "B"), (3, "C")])
    grid = ctrl._display_grid()
    ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="overlay")
    _install_underlay(gui)
    before = box.tree.get_children()
    name = box.tree.set("__underlay__", "name")

    x, y, _, h = sb.tree.bbox("s3", "protocol")
    sb.tree.event_generate("<ButtonPress-1>", x=x + 5, y=y + h // 2)
    sb.tree.event_generate("<ButtonRelease-1>", x=x + 5, y=y + h // 2)
    gui.root.update()
    assert ctrl.state.dataset.selected_scan_id == 3
    assert ctrl.underlay_choice == {"scan_id": 2, "reco_id": 1}
    assert box.tree.get_children() == before
    assert box.tree.set("__underlay__", "name") == name


def test_nifti_file_underlay_and_image_layer(gui, tmp_path):
    import nibabel as nib

    ctrl, box = gui.ctrl, gui.layers
    grid = ctrl._display_grid()
    arr = (np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape) % 50) + 1.0
    path = tmp_path / "under.nii.gz"
    nib.save(nib.Nifti1Image(arr, np.asarray(grid.affine, dtype=float)), str(path))
    ctrl.set_underlay_file(path)
    gui.root.update()
    choice = ctrl.underlay_choice
    assert choice["path"] == str(path) and choice["scan_id"] is None
    assert ctrl.underlay_data() is not None
    row = [r for r in ctrl.viewer_layer_rows() if r["id"] == "__underlay__"][0]
    assert row["name"] == "File: under.nii.gz"
    ctrl.clear_underlay()
    gui.root.update()
    assert ctrl.underlay_choice is None and "__underlay__" not in box.tree.get_children()
    before = list(ctrl._layers.ids())
    box.add_image_nifti(str(path))
    gui.root.update()
    added = [i for i in ctrl._layers.ids() if i not in before]
    assert len(added) == 1 and ctrl._layers.get(added[0]).kind == "image"
    with pytest.raises(ValueError):
        ctrl.set_underlay_file(tmp_path / "missing.nii.gz")
    with pytest.raises(ValueError):
        ctrl.set_underlay_file(tmp_path / "x.txt")


def test_scan_as_image_layer_loads_through_the_worker(gui, monkeypatch):
    import brkraw_viewer.app.workers.shm as shm

    ctrl = gui.ctrl
    monkeypatch.setattr(ctrl, "underlay_options", lambda: list(OPTIONS))
    sent = []
    ctrl._worker = SimpleNamespace(submit=lambda req: sent.append(req), log_queue=None, check_results=lambda: None)
    ctrl.add_scan_layer(2, 1)
    assert len(sent) == 1 and sent[0].job_id.startswith("scanlayer-") and (sent[0].scan_id, sent[0].reco_id) == (2, 1)
    grid = ctrl._display_grid()
    vol = np.full(grid.shape + (2,), 7.0, np.float32)
    monkeypatch.setattr(shm, "map_shared_array", lambda name, shape, dtype: vol)
    monkeypatch.setattr(ctrl, "_send_release", lambda names: None)
    monkeypatch.setattr("brkraw_viewer.app.controller.underlay.release_shared_array", lambda name: None)
    before = list(ctrl._layers.ids())
    result = SimpleNamespace(
        job_id=sent[0].job_id, error=None, needs_confirm=False, shm_name="x", shape=vol.shape,
        dtype=str(vol.dtype), affine=np.asarray(grid.affine, dtype=float),
    )
    ctrl._on_volume_result(result)
    gui.root.update()
    added = [i for i in ctrl._layers.ids() if i not in before]
    assert len(added) == 1
    layer = ctrl._layers.get(added[0])
    assert layer.kind == "image" and layer.name.startswith("S2 R1")
    assert ctrl._layer_data[added[0]].shape[:3] == tuple(grid.shape)
    with pytest.raises(ValueError):
        ctrl.add_scan_layer(9, 1)


def test_scan_list_right_click_menu_uses_the_scan_as_underlay(gui):
    sb = gui.win.sidebar
    seen = []
    sb._on_use_underlay = lambda sid, rid: seen.append((sid, rid))
    sb.set_scan_list([{"id": 1, "protocol": "A", "recos": [(1, "a"), (2, "b")]}, {"id": 2, "protocol": "B", "recos": [(1, "a")]}])
    assert [text for _, _, text in _entries(sb._row_menu)] == ["Use as underlay", "Full load"]
    assert sb.row_ids("s2") == (2, 1) and sb.row_ids("s1r2") == (1, 2) and sb.row_ids("s1") == (1, 1)
    sb._row_target = sb.row_ids("s1r2")
    sb._row_menu.invoke(0)
    assert seen == [(1, 2)]


def test_use_as_underlay_goes_through_the_controller(gui, monkeypatch):
    ctrl = gui.ctrl
    chosen = []
    monkeypatch.setattr(ctrl, "set_underlay", lambda sid, rid=1: chosen.append((sid, rid)))
    gui.win.sidebar._on_use_underlay(2, 1)
    assert chosen == [(2, 1)]
