"""Direction labels of the slice views (WI-0660 F2): the pure function, then the drawn views (Xvfb, BRKRAW_VIEWER_SMOKE=1)."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import memory_limit, viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.core.direction_labels import axis_direction_labels, plane_direction_labels
from brkraw_viewer.ui.main import MainWindow
import test_paint_tool_gui as tpg

# ----- the pure function -----

RAS = {"x": ("L", "R"), "y": ("P", "A"), "z": ("I", "S")}
XYZ = {"x": ("x-", "x+"), "y": ("y-", "y+"), "z": ("z-", "z+")}


def _aff(cols, t=(0, 0, 0)):
    a = np.eye(4)
    a[:3, :3] = np.array(cols, dtype=float).T  # cols: the world direction of array axis 0, 1 and 2
    a[:3, 3] = t
    return a


def test_identity_ras_and_scanner():
    assert axis_direction_labels(np.eye(4), "subject_ras") == [("L", "R"), ("P", "A"), ("I", "S")]
    assert axis_direction_labels(np.eye(4), "scanner") == [("x-", "x+"), ("y-", "y+"), ("z-", "z+")]
    assert axis_direction_labels(np.eye(4), "raw") == [("x-", "x+"), ("y-", "y+"), ("z-", "z+")]


def test_negative_x_axis_swaps_that_axis_only():
    aff = _aff([(-2, 0, 0), (0, 2, 0), (0, 0, 3)])
    assert axis_direction_labels(aff, "subject_ras") == [("R", "L"), ("P", "A"), ("I", "S")]
    assert axis_direction_labels(aff, "scanner") == [("x+", "x-"), ("y-", "y+"), ("z-", "z+")]


def test_permuted_axes():
    # array axis 0 runs along world y, axis 1 along -z, axis 2 along x
    aff = _aff([(0, 1, 0), (0, 0, -1), (1, 0, 0)])
    assert axis_direction_labels(aff, "subject_ras") == [("P", "A"), ("S", "I"), ("L", "R")]
    assert axis_direction_labels(aff, "scanner") == [("y-", "y+"), ("z+", "z-"), ("x-", "x+")]


def test_oblique_uses_the_closest_world_axis():
    c, s = np.cos(np.radians(20)), np.sin(np.radians(20))
    aff = _aff([(c, s, 0), (-s, c, 0), (0, 0, -1)])  # 20 degrees about z, z flipped
    assert axis_direction_labels(aff, "subject_ras") == [("L", "R"), ("P", "A"), ("S", "I")]
    assert axis_direction_labels(aff, "scanner") == [("x-", "x+"), ("y-", "y+"), ("z+", "z-")]
    # an oblique permuted one (axis 0 mostly along y, tilted toward x)
    aff = _aff([(s, c, 0), (c, -s, 0), (0, 0, 1)])
    assert axis_direction_labels(aff, "subject_ras") == [("P", "A"), ("L", "R"), ("I", "S")]


def test_plane_labels_follow_the_screen_convention():
    lab = plane_direction_labels(np.eye(4), "subject_ras")
    # columns run left (low index) to right; the top is the HIGH row index
    assert lab["xy"] == {"left": "L", "right": "R", "top": "A", "bottom": "P"}
    assert lab["xz"] == {"left": "L", "right": "R", "top": "S", "bottom": "I"}
    assert lab["zy"] == {"left": "I", "right": "S", "top": "A", "bottom": "P"}
    lab = plane_direction_labels(_aff([(-1, 0, 0), (0, 1, 0), (0, 0, 1)]), "scanner")
    assert lab["xy"]["left"] == "x+" and lab["xy"]["right"] == "x-"


def test_core_no_affine_no_labels():
    assert axis_direction_labels(None, "scanner") is None
    assert plane_direction_labels(None, "scanner") is None
    assert axis_direction_labels(np.full((4, 4), np.nan), "scanner") is None


# ----- the drawn views -----

SHAPE = (32, 28, 6, 3)
CENTER = np.array([(n - 1) / 2.0 for n in SHAPE[:3]])


def _slab_data(axis: int, index: int):
    data = np.zeros(SHAPE, np.float32)
    sl = [slice(None)] * 4
    sl[axis] = index
    data[tuple(sl)] = 100.0
    return data


class _Scan(tpg._Scan):
    def __init__(self, data, affine):
        super().__init__()
        self.data, self.affine = data, np.asarray(affine, float)

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        if frames is None:
            return self.data.copy()
        start, stop = frames.split(":")
        return self.data[..., int(start): int(stop or SHAPE[3])].copy()

    def get_affine(self, reco_id, flip_x=False, flip_y=False, flip_z=False, **kwargs):
        aff = self.affine.copy()
        for axis, on in enumerate((flip_x, flip_y, flip_z)):
            if on:  # mirror that array axis
                m = np.eye(4)
                m[axis, axis] = -1.0
                m[axis, 3] = SHAPE[axis] - 1
                aff = aff @ m
        return aff


def _make_gui(monkeypatch, tmp_path, scan, space):
    cfg = viewer_config.default_viewer_config()
    cfg.setdefault("ui", {}).setdefault("viewport", {})["layout"] = "2x2"  # these tests assume the 2x2 grid
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda c, root=None: None)
    monkeypatch.setattr(memory_limit, "installed_memory", lambda: (64 * tpg.GB, False))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", lambda name: {})
    stores = (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans,
              convert_worker._held_hook_keys, convert_worker._held_hook_data)
    for store in stores:
        store.clear()
    monkeypatch.setattr(convert_worker, "_get_loader", lambda path: object())
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scan)
    monkeypatch.setattr(convert_worker, "_frame_axis_number", lambda s, r: 3)
    monkeypatch.setattr(
        convert_worker, "_resolve_affine_for_space",
        lambda s, **kw: s.get_affine(1, flip_x=kw["flip_x"], flip_y=kw["flip_y"], flip_z=kw["flip_z"]),
    )
    from brkraw_viewer.ui import assets as _assets

    _assets._load_icon_cached.cache_clear()
    root = tk.Tk()
    root.geometry("1280x900+0+0")
    ctrl = ViewerController()

    def submit(req):
        out = tpg._Queue()
        if isinstance(req, tpg.LoadVolumeRequest):
            convert_worker._process_load_volume(req, out)
            ctrl._on_volume_result(out.items[0])
        elif isinstance(req, tpg.TimecourseRequest):
            convert_worker._process_timecourse(req, out)
            ctrl._on_timecourse_result(out.items[0])

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: scan)
    ctrl.state.dataset.path = tmp_path / "study"
    ctrl.state.dataset.selected_scan_id = 1
    ctrl.state.dataset.selected_reco_id = 1
    ctrl.state.viewer.space = space
    ctrl._resolve_cycle_frames = lambda: tpg.N
    win = MainWindow(root, ctrl)
    win.tabs.select_tab("Viewer")
    root.update()
    ctrl._request_viewer_volume()
    g = tpg.Gui(root, win, ctrl)
    assert g.pump(lambda: all(v._render_state is not None for v in g.views.values()), 5.0)
    return g, stores


AFFINES = {
    "identity": np.diag([2.0, 2.0, 3.0, 1.0]),
    "negative_x": np.array([[-2, 0, 0, 30], [0, 2, 0, -20], [0, 0, 3, 5], [0, 0, 0, 1.0]]),
    "permuted": np.array([[0, 2, 0, 1], [2, 0, 0, 2], [0, 0, 3, 3], [0, 0, 0, 1.0]]),
    "oblique": np.array([[1.8, -0.5, 0, 4], [0.7, 1.9, 0, -3], [0, 0, 3, 9], [0, 0, 0, 1.0]]),
}
PLANE_AXES = {"xy": (0, 1), "xz": (0, 2), "zy": (2, 1)}  # (array axis of the columns, of the rows)


def _truth(affine, axis, index, space):
    """The label of the side a slab at ``index`` of raw array ``axis`` should be drawn on, from the raw affine alone."""
    a3 = affine[:3, :3]
    world = lambda ijk: a3 @ np.asarray(ijk, float) + affine[:3, 3]
    ijk = CENTER.copy()
    ijk[axis] = index
    diff = world(ijk) - world(CENTER)
    w = int(np.argmax(np.abs(a3[:, axis])))  # the world axis this array axis follows
    names = RAS if space == "subject_ras" else XYZ
    return names["xyz"[w]][1 if diff[w] > 0 else 0]


def _check_labels(g, affine, space, axis, index):
    """Every plane that shows the slab: the label on the side where the slab is drawn names its world direction."""
    expect = _truth(affine, axis, index, space)
    seen = 0
    for plane, (col_axis, row_axis) in PLANE_AXES.items():
        vp = g.views[plane]
        base = np.asarray(vp._last_base)
        if base.ndim == 3:
            base = base.max(axis=-1)
        if base.max() <= base.min():
            continue  # the slab is not in this plane
        # which array axis of the DISPLAY grid is the slab on? (the display grid is permuted from the raw one)
        texts = vp.direction_label_texts()
        assert set(texts) == {"left", "right", "top", "bottom"}, plane
        cols = base.max(axis=0)
        rows = base.max(axis=1)
        col_is_slab = cols.max() > cols.min() and rows.max() == rows.min()
        row_is_slab = rows.max() > rows.min() and cols.max() == cols.min()
        assert col_is_slab != row_is_slab, plane
        if col_is_slab:
            pos = int(np.argmax(cols))
            side = "left" if pos < (base.shape[1] - 1) / 2.0 else "right"
        else:
            pos = int(np.argmax(rows))
            side = "bottom" if pos < (base.shape[0] - 1) / 2.0 else "top"  # rows are drawn flipped
        assert texts[side] == expect, (plane, side, texts, expect)
        seen += 1
    assert seen >= 1


@pytest.mark.parametrize("space", ["subject_ras", "scanner"])
@pytest.mark.parametrize("affine_name", list(AFFINES))
@pytest.mark.parametrize("axis,index", [(0, 4), (1, 3), (2, 1)])
def test_the_label_where_a_slab_is_drawn_names_its_world_direction(monkeypatch, tmp_path, gui_gate, affine_name, space, axis, index):
    affine = AFFINES[affine_name]
    g, stores = _make_gui(monkeypatch, tmp_path, _Scan(_slab_data(axis, index), affine), space)
    try:
        assert g.ctrl.direction_labels_enabled()
        _check_labels(g, affine, space, axis, index)
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()


@pytest.mark.parametrize("space", ["subject_ras", "scanner"])
@pytest.mark.parametrize("affine_name", ["identity", "negative_x"])
def test_flip_x_keeps_the_labels_true(monkeypatch, tmp_path, gui_gate, affine_name, space):
    affine = AFFINES[affine_name]
    scan = _Scan(_slab_data(0, 4), affine)
    g, stores = _make_gui(monkeypatch, tmp_path, scan, space)
    try:
        g.ctrl.on_viewer_flip_change("x", True)
        g.pump(lambda: False, 0.3)
        flipped = scan.get_affine(1, flip_x=True)
        assert g.ctrl.state.viewer.flip_x
        _check_labels(g, flipped, space, 0, 4)
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()


def test_checkbox_removes_and_restores_labels_and_is_saved(monkeypatch, tmp_path, gui_gate):
    g, stores = _make_gui(monkeypatch, tmp_path, _Scan(_slab_data(0, 4), AFFINES["identity"]), "subject_ras")
    try:
        saved = []
        monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: saved.append(cfg))
        top = g.win.tabs.get_tab("Viewer")._tab_instance.top
        assert top._dir_labels_var.get() is True
        assert top.direction_labels_check.master is top.control_frame  # in Control (WI-0673), not Orientation
        assert g.win.orientation.frame.grid_slaves(row=4) == []
        assert int(top.direction_labels_check.grid_info()["row"]) < int(top._zoom_entry.master.grid_info()["row"])
        assert all(v.direction_label_texts() for v in g.views.values())
        top.direction_labels_check.invoke()
        g.root.update()
        assert top._dir_labels_var.get() is False
        assert all(v.direction_label_texts() == {} for v in g.views.values())
        assert saved[-1]["ui"]["viewport"]["labels"] is False
        top.direction_labels_check.invoke()
        g.root.update()
        assert all(set(v.direction_label_texts()) == {"left", "right", "top", "bottom"} for v in g.views.values())
        assert saved[-1]["ui"]["viewport"]["labels"] is True
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()


def test_saving_the_layout_keeps_labels_and_the_reverse(monkeypatch, tmp_path):
    cfg = viewer_config.default_viewer_config()
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda c, root=None: cfg.update(c))
    ctrl = ViewerController()
    ctrl.on_viewport_layout_change({"labels": False})
    ctrl.on_viewport_layout_change({"layout": "single", "single": "x"})
    assert cfg["ui"]["viewport"] == {"labels": False, "layout": "single", "single": "x"}
    ctrl.on_viewer_direction_labels_change(True)
    assert cfg["ui"]["viewport"] == {"labels": True, "layout": "single", "single": "x"}


def test_the_saved_value_is_read_at_start(monkeypatch, tmp_path, gui_gate):
    monkeypatch.setattr(ViewerController, "viewport_layout_pref", lambda self: {"labels": False})
    g, stores = _make_gui(monkeypatch, tmp_path, _Scan(_slab_data(0, 4), AFFINES["identity"]), "scanner")
    try:
        top = g.win.tabs.get_tab("Viewer")._tab_instance.top
        assert top._dir_labels_var.get() is False and not g.ctrl.direction_labels_enabled()
        assert all(v.direction_label_texts() == {} for v in g.views.values())
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()


def test_labels_sit_at_the_middle_of_each_edge_over_the_image(monkeypatch, tmp_path, gui_gate):
    g, stores = _make_gui(monkeypatch, tmp_path, _Scan(_slab_data(0, 4), AFFINES["identity"]), "scanner")
    try:
        vp = g.views["xy"]
        cw, ch = vp.get_canvas_size()
        items = vp.direction_label_items()
        canvas = vp._canvas
        center = {s: ((canvas.bbox(i)[0] + canvas.bbox(i)[2]) / 2, (canvas.bbox(i)[1] + canvas.bbox(i)[3]) / 2)
                  for s, i in items.items()}
        assert abs(center["top"][0] - cw / 2) <= 2 and abs(center["bottom"][0] - cw / 2) <= 2
        assert abs(center["left"][1] - ch / 2) <= 2 and abs(center["right"][1] - ch / 2) <= 2
        assert center["left"][0] < cw / 4 and center["right"][0] > 3 * cw / 4
        assert center["top"][1] < ch / 4 and center["bottom"][1] > 3 * ch / 4
        # above the image (and the layers): later in the display list than the image item
        order = list(canvas.find_all())
        assert all(order.index(i) > order.index(vp._img_id) for i in items.values())
        assert canvas.itemcget(items["left"], "fill") == canvas.itemcget(vp._title_id, "fill")
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()


def test_no_affine_no_labels(monkeypatch, tmp_path, gui_gate):
    g, stores = _make_gui(monkeypatch, tmp_path, _Scan(_slab_data(0, 4), AFFINES["identity"]), "scanner")
    try:
        g.ctrl._viewer_raw_affine = None
        assert g.ctrl._direction_labels_for(None) is None
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()
