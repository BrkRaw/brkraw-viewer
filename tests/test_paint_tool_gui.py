"""GUI test of the label paint tool in a real Tk window.

Same set-up as tests/test_checklist_gui.py (a real ``MainWindow``, a synthetic 4D
phantom loaded through the faked worker, mouse input by ``event_generate`` on the view canvases).
Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb, docs/dev/gui.md).

- the Drawing mode is available only while the selected layer is an editable label layer;
- press / motion / release changes the layer data and the rendered plane; Ctrl+Z reverts;
- Esc cancels a stroke in progress; the right button erases (writes 0);
- Selection and Drawing are mutually exclusive, and the release of a stroke moves the crosshair;
- New label layer (in the Layers box) adds and selects a layer;
- Save writes a .nii.gz (file dialog patched); removing a dirty layer asks (question patched);
- the Tk root is destroyed in teardown.
"""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from types import SimpleNamespace

import numpy as np
import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import memory_limit, viewer_config
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, TimecourseRequest
from brkraw_viewer.ui.main import MainWindow
from brkraw_viewer.ui.windows import unsaved_labels
from tk_close import close_root as _destroy_root

GB = 1024 * 1024 * 1024
N = 3
SHAPE = (32, 28, 6, N)
PHANTOM = np.random.default_rng(0).random(SHAPE).astype(np.float32) * 100.0


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _Scan:
    image_info = {1: {"num_cycles": N, "dataobj": None}}

    def __init__(self):
        self.avail = {1: SimpleNamespace(file_visu_pars={})}

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        if frames is None:
            return PHANTOM.copy()
        start, stop = frames.split(":")
        return PHANTOM[..., int(start) : int(stop or N)].copy()


class Gui:
    def __init__(self, root, win, ctrl):
        self.root, self.win, self.ctrl = root, win, ctrl
        tab = win.tabs.get_tab("Viewer")._tab_instance
        self.right = tab.right
        self.paint = tab.right._paint
        self.box = tab.right._tool_box
        self.layers = tab.top.layers_box
        self.tree_time = 0
        self.btn = 1  # the mouse button the helpers press: 1 paints, 3 erases
        self.views = {"xz": self.right._xz, "xy": self.right._xy, "zy": self.right._zy}

    def pump(self, cond=lambda: True, limit=3.0) -> bool:
        end = time.monotonic() + limit
        while True:
            self.root.update()
            if cond():
                return True
            if time.monotonic() > end:
                return False

    def button(self, text):
        found = []

        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, ttk.Button) and str(c.cget("text")) == text:
                    found.append(c)
                walk(c)

        walk(self.box)
        walk(self.box.segment)  # the Segment tool section: Save label...
        walk(self.layers)
        assert len(found) == 1, f"button {text!r}: found {len(found)}"
        return found[0]

    def mode(self, mode):
        """"paint" / "erase": Drawing mode, pressing the left / right button; "off": Crosshair."""
        if mode == "off":
            self.box.all_tool_buttons["crosshair"].invoke()  # any non-paint tool turns painting off
        else:
            self.box.set_tool("brush")  # a press on the pressed button would end the tool
            self.btn = 1 if mode == "paint" else 3  # the right button erases
        self.root.update()

    def radio_state(self, mode):
        return "normal" if self.ctrl.viewer_paint_state()["enabled"] else "disabled"  # a paint target exists

    def roi(self, text):
        self.box.set_tool(text.lower())  # never toggles the tool off (a button press on a pressed ROI toggle does)
        self.root.update()

    def xy_of(self, plane, row, col):
        img_h, img_w, ox, oy, tw, th = self.views[plane]._render_state
        return (int(ox + (col + 0.5) * tw / img_w), int(oy + (img_h - 1 - row + 0.5) * th / img_h))

    def gen(self, plane, seq, row, col, **kw):
        x, y = self.xy_of(plane, row, col)
        self.views[plane]._canvas.event_generate(seq, x=x, y=y, **kw)
        self.root.update()

    def press(self, row, col):
        self.gen("xy", f"<ButtonPress-{self.btn}>", row, col)

    def motion(self, row, col):
        self.gen("xy", f"<B{self.btn}-Motion>", row, col, state=0x100 if self.btn == 1 else 0x400)

    def release(self, row, col):
        self.gen("xy", f"<ButtonRelease-{self.btn}>", row, col)

    def stroke(self, start, end):
        self.press(*start)
        for i in range(1, 5):
            self.motion(int(round(start[0] + (end[0] - start[0]) * i / 4)), int(round(start[1] + (end[1] - start[1]) * i / 4)))
        self.release(*end)

    def key(self, seq):
        canvas = self.views["xy"]._canvas
        self.root.focus_force()
        canvas.focus_force()
        self.root.update()
        canvas.event_generate(seq)
        self.root.update()

    def idx(self):
        st = self.ctrl.state.viewer
        return (st.x_index, st.y_index, st.z_index)

    def plane_alpha(self, layer_pos=0):
        """Alpha of the xy plane of a non-base layer as rendered by the controller, shape (y, x)."""
        ctrl = self.ctrl
        planes = ctrl._layer_planes(ctrl._display_grid(), self.idx(), ctrl.state.viewer.frame_index)
        return planes["xy"][layer_pos][1]


def _setup_window(monkeypatch, tmp_path):
    """The stubs of the 4D phantom; returns the stores to clear."""
    cfg = viewer_config.default_viewer_config()
    cfg.setdefault("ui", {}).setdefault("viewport", {})["layout"] = "2x2"  # these tests assume the 2x2 grid
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    monkeypatch.setattr(memory_limit, "installed_memory", lambda: (64 * GB, False))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", lambda name: {})
    stores = (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans,
              convert_worker._held_hook_keys, convert_worker._held_hook_data)
    for store in stores:
        store.clear()
    scan = _Scan()
    monkeypatch.setattr(convert_worker, "_get_loader", lambda path: object())
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scan)
    monkeypatch.setattr(convert_worker, "_frame_axis_number", lambda s, r: 3)
    monkeypatch.setattr(convert_worker, "_resolve_affine_for_space", lambda s, **kw: np.eye(4))
    return stores


def _open_window(tmp_path, before_load=None):
    """A new window on the phantom (needs ``_setup_window``); ``before_load(ctrl)`` runs as at program start."""
    from brkraw_viewer.ui import assets as _assets

    _assets._load_icon_cached.cache_clear()
    root = tk.Tk()
    try:
        root.geometry("1310x900+0+0")  # 1280 plus the fold strip of the left panel
        ctrl = ViewerController()

        def submit(req):
            out = _Queue()
            if isinstance(req, LoadVolumeRequest):
                convert_worker._process_load_volume(req, out)
                ctrl._on_volume_result(out.items[0])
            elif isinstance(req, TimecourseRequest):
                convert_worker._process_timecourse(req, out)
                ctrl._on_timecourse_result(out.items[0])

        ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
        ctrl.state.dataset.path = tmp_path / "study"
        ctrl.state.dataset.selected_scan_id = 1
        ctrl.state.dataset.selected_reco_id = 1
        ctrl._resolve_cycle_frames = lambda: N
        win = MainWindow(root, ctrl)
        if before_load is not None:
            before_load(ctrl)
        win.tabs.select_tab("Viewer")
        root.update()
        ctrl._request_viewer_volume()
        g = Gui(root, win, ctrl)
        assert g.pump(lambda: all(v._render_state is not None for v in g.views.values()), 5.0)
    except BaseException:
        _destroy_root(root)
        raise
    return g


@pytest.fixture
def gui(monkeypatch, tmp_path, gui_gate):
    stores = _setup_window(monkeypatch, tmp_path)
    g = _open_window(tmp_path)
    try:
        yield g
    finally:
        _destroy_root(g.root)
    for store in stores:
        store.clear()


def _new_layer(gui):
    gui.layers.build_add_menu().invoke(0)  # Add (+) menu > New label layer
    gui.root.update()
    lid = gui.ctrl._selected_layer_id
    assert lid is not None
    return lid, gui.ctrl._layer_data[lid]


def test_drawing_enabled_only_for_an_editable_label_layer(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    assert gui.radio_state("paint") == gui.radio_state("erase") == "disabled"  # no layer selected
    img = ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="img")
    lab = ctrl._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name="lab", kind="label")
    for lid in (img, lab):  # an image layer and a read-only label layer
        ctrl.select_layer(lid)
        gui.root.update()
        assert gui.radio_state("paint") == gui.radio_state("erase") == "disabled", lid
    new_id, _ = _new_layer(gui)  # editable label layer: selected by the button
    assert gui.radio_state("paint") == gui.radio_state("erase") == "normal"
    assert str(gui.button("Save label...").cget("state")) == "normal"
    gui.mode("paint")
    assert gui.paint.active
    ctrl.select_layer(img)  # leaving the editable layer turns the tool off
    gui.root.update()
    assert gui.paint.mode == "off" and gui.radio_state("paint") == "disabled"
    assert gui.box.mode == "crosshair"
    ctrl.select_layer(new_id)
    assert gui.radio_state("paint") == "normal"


def test_stroke_changes_data_and_plane_and_ctrl_z_reverts(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    z = gui.idx()[2]
    crosshair = gui.idx()
    assert not data.any() and not gui.plane_alpha().any()

    gui.stroke((5, 4), (12, 14))  # rows = y, cols = x of the axial view
    assert gui.idx() == (14, 12, crosshair[2])  # the release moved the crosshair inside the slice
    assert data[4, 5, z] == 1 and data[14, 12, z] == 1  # both ends, data[x, y, z]
    painted = int((data != 0).sum())
    assert painted >= 11  # a gap-free line of brush size 1
    assert set(np.unique(data)) == {0, 1}
    assert np.flatnonzero(data[:, :, z].T.ravel()).size == painted  # only the shown slice
    alpha = gui.plane_alpha()
    assert alpha.shape == (SHAPE[1], SHAPE[0])
    assert int((alpha > 0).sum()) == painted  # the rendered plane shows exactly the painted voxels
    assert lid in ctrl._layer_dirty
    assert gui.paint._undo_btn.instate(["!disabled"])

    gui.key("<Control-z>")
    assert not data.any() and not gui.plane_alpha().any()
    gui.key("<Control-z>")  # nothing left to undo: no error
    assert not data.any()


def test_erase_and_escape_cancel(gui):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    z = gui.idx()[2]
    gui.stroke((5, 4), (5, 14))
    assert data[4:15, 5, z].tolist() == [1] * 11
    gui.mode("erase")
    gui.stroke((5, 8), (5, 10))
    assert data[4:15, 5, z].tolist() == [1] * 4 + [0] * 3 + [1] * 4
    gui.key("<Control-z>")  # the erase stroke is one undo step
    assert data[4:15, 5, z].tolist() == [1] * 11

    gui.mode("paint")  # Esc drops a stroke in progress
    gui.press(10, 10)
    gui.motion(12, 12)
    assert data[10, 10, z] == 1 and data[12, 12, z] == 1
    gui.key("<Escape>")
    assert data[10, 10, z] == 0 and data[12, 12, z] == 0
    gui.release(12, 12)  # the release after the cancel is harmless
    assert data[4:15, 5, z].tolist() == [1] * 11
    gui.key("<Control-z>")
    assert not data.any()


def test_selection_and_drawing_are_exclusive(gui):
    ctrl = gui.ctrl
    _new_layer(gui)
    gui.mode("paint")
    assert gui.paint.mode == "paint" and gui.right._roi_tool_var.get() == "off"
    gui.roi("Square")
    assert gui.right._roi_tool_var.get() == "square" and gui.paint.mode == "off"
    assert gui.right._roi_drag.tool == "square"
    gui.mode("erase")  # choosing Drawing switches the ROI tool off
    assert gui.paint.mode == "paint" and gui.right._roi_tool_var.get() == "off"
    assert gui.right._roi_drag.tool == "off"
    data = ctrl._layer_data[ctrl._selected_layer_id]
    gui.mode("paint")
    gui.stroke((5, 4), (12, 14))  # a paint drag sets no ROI
    assert ctrl._roi is None and data.any()
    gui.mode("off")
    before = gui.idx()
    gui.press(9, 9)  # Off: a click moves the crosshair again
    gui.release(9, 9)
    assert gui.idx() != before and gui.idx()[:2] == (9, 9)
    assert int(data.sum()) > 0  # and paints nothing


def test_save_writes_nii_gz_and_clears_dirty(gui, monkeypatch, tmp_path):
    import nibabel as nib

    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(2)
    gui.mode("paint")
    gui.stroke((5, 4), (12, 14))
    assert lid in ctrl._layer_dirty
    target = tmp_path / "painted"  # no suffix: the tool adds .nii.gz
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(target))
    gui.button("Save label...").invoke()
    out = tmp_path / "painted.nii.gz"
    assert out.is_file()
    img = nib.load(str(out))
    assert np.array_equal(np.asarray(img.dataobj), data)
    assert np.allclose(img.affine, ctrl._layers.get(lid).affine)
    assert img.get_data_dtype() == np.uint8
    assert lid not in ctrl._layer_dirty
    assert ctrl._layers.get(lid).editable  # still editable after saving

    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: "")  # cancelled dialog
    other = tmp_path / "cancelled.nii.gz"
    gui.button("Save label...").invoke()
    assert not other.exists()


def test_removing_a_dirty_layer_asks(gui, monkeypatch):
    ctrl = gui.ctrl
    lid, data = _new_layer(gui)
    asked = []
    answers = ["cancel", "discard"]

    def fake_ask(parent, names):
        asked.append(list(names))
        return answers.pop(0)

    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", fake_ask)
    clean = ctrl._add_array_layer(np.zeros(data.shape, np.uint8), ctrl._display_grid().affine, name="clean", kind="label")
    assert ctrl._remove_layer(clean) is True and not asked  # a clean layer goes without asking

    gui.paint.brush_var.set(1)
    gui.mode("paint")
    gui.stroke((5, 4), (12, 14))
    assert lid in ctrl._layer_dirty
    assert ctrl._remove_layer(lid) is False  # answer: Cancel
    assert asked == [[ctrl._layers.get(lid).name]]
    assert lid in ctrl._layers.ids() and lid in ctrl._layer_data and data.any()
    assert ctrl._remove_layer(lid) is True  # answer: Discard
    assert len(asked) == 2
    assert lid not in ctrl._layers.ids() and lid not in ctrl._layer_data
    assert lid not in ctrl._layer_dirty and lid not in ctrl._layer_editors
    gui.root.update()
    assert gui.paint.mode == "off" and gui.radio_state("paint") == "disabled"


def test_paint_on_a_layer_with_another_grid_orientation(gui):
    """The display pixel maps to the layer voxel through the inverse of the matrix given to sample_slice."""
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    shape = (grid.shape[1], grid.shape[0], grid.shape[2])  # x and y swapped, x flipped
    # layer index l = P d = (y, nx-1-x, z); the layer affine is A_D @ inv(P), so M = inv(A_L) @ A_D = P
    p = np.array([[0, 1, 0, 0], [-1, 0, 0, grid.shape[0] - 1], [0, 0, 1, 0], [0, 0, 0, 1]], float)
    layer_aff = np.array(grid.affine, dtype=float) @ np.linalg.inv(p)
    lid = ctrl._add_array_layer(np.zeros(shape, np.uint8), layer_aff, name="rot", kind="label", editable=True)
    ctrl.select_layer(lid)
    gui.root.update()
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    z = gui.idx()[2]
    gui.press(5, 4)  # display y=5, x=4
    gui.release(5, 4)
    data = ctrl._layer_data[lid]
    assert data[5, grid.shape[0] - 1 - 4, z] == 1 and int(data.sum()) == 1
    assert int((gui.plane_alpha(layer_pos=0) > 0).sum()) == 1  # drawn back on the same display pixel
    assert gui.plane_alpha(layer_pos=0)[5, 4] > 0


def test_drag_keeps_painting_when_the_mapped_slice_changes(gui):
    """Mapping (x,y,z)->(x,y,z+x): dabs follow the point onto each slice it maps to."""
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    nx, ny, nz = grid.shape
    p = np.eye(4)
    p[2, 0] = 1.0
    layer_aff = np.array(grid.affine, dtype=float) @ np.linalg.inv(p)
    lid = ctrl._add_array_layer(np.zeros((nx, ny, nz + nx), np.uint8), layer_aff, name="obl", kind="label", editable=True)
    ctrl.select_layer(lid)
    gui.root.update()
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    z = gui.idx()[2]
    gui.press(3, 1)
    gui.motion(3, 3)
    gui.motion(3, 5)
    gui.release(3, 5)
    data = ctrl._layer_data[lid]
    assert data[1, 3, z + 1] == 1 and data[3, 3, z + 3] == 1 and data[5, 3, z + 5] == 1


def test_scaled_grid_paints_the_displayed_voxel(gui):
    """Half-voxel mapped coordinate 0.5 rounds to voxel 1, as the renderer does."""
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    nx, ny, nz = grid.shape
    p = np.diag([0.5, 1.0, 1.0, 1.0])  # layer index l = d / 2 (coarser layer)
    layer_aff = np.array(grid.affine, dtype=float) @ np.linalg.inv(p)
    lid = ctrl._add_array_layer(np.zeros((nx, ny, nz), np.uint8), layer_aff, name="sc", kind="label", editable=True)
    ctrl.select_layer(lid)
    gui.root.update()
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    z = gui.idx()[2]
    gui.press(2, 1)  # display x=1 -> layer coordinate 0.5 -> voxel 1
    gui.release(2, 1)
    data = ctrl._layer_data[lid]
    assert data[1, 2, z] == 1 and data[0, 2, z] == 0 and int(data.sum()) == 1


def test_escape_restores_a_stroke_larger_than_the_undo_cap(gui):
    lid, data = _new_layer(gui)
    gui.ctrl._paint_editor(lid, data).max_undo_bytes = 0  # every stroke exceeds the cap
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    z = gui.idx()[2]
    gui.press(10, 10)
    gui.motion(12, 12)
    assert data[10, 10, z] == 1 and data[12, 12, z] == 1
    gui.key("<Escape>")
    assert not data.any()
    assert lid not in gui.ctrl._layer_dirty


def test_stroke_larger_than_the_undo_cap_marks_the_layer_unsaved(gui):
    lid, data = _new_layer(gui)
    gui.ctrl._paint_editor(lid, data).max_undo_bytes = 0
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    gui.stroke((5, 4), (12, 14))
    assert data.any()
    assert lid in gui.ctrl._layer_dirty


def _show_fine_underlay(gui):
    ctrl = gui.ctrl
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Segment tool"].set_expanded(True)
    shape = tuple(n * 2 for n in SHAPE[:3])
    affine = np.diag([0.5, 0.5, 0.5, 1.0])
    affine[:3, 3] = -0.25
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(np.arange(np.prod(shape), dtype=np.float32).reshape(shape), affine)
    gui.root.update()
    return shape, affine


def _click_layer_name(gui, lid):
    tree = gui.layers.tree
    tree.see(lid)
    gui.root.update()
    x, y, width, height = tree.bbox(lid, "name")
    x, y = x + width // 2, y + height // 2
    assert tree.identify_row(y) == lid and tree.identify_column(x) == "#1"
    gui.tree_time += 1000  # rows can move into the same cell between two single clicks
    tree.event_generate("<ButtonPress-1>", x=x, y=y, time=gui.tree_time)
    tree.event_generate("<ButtonRelease-1>", x=x, y=y, time=gui.tree_time + 10)
    gui.root.update()


def test_empty_brush_label_can_switch_back_after_hiding_underlay(gui):
    ctrl = gui.ctrl
    _show_fine_underlay(gui)
    gui.box.segment.tool_buttons["brush"].invoke()
    gui.root.update()
    box = gui.paint._draw_on
    box.current(1)
    box.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    ctrl.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    gui.root.update()
    assert box.get() == "Needs matching image (0.5 mm)" and box.instate(["!disabled"])
    assert len(box.cget("values")) == 2 and box.cget("values")[1].startswith("Scan: ")
    box.current(1)
    box.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert gui.paint.active and ctrl._layer_data[ctrl.viewer_selected_layer()].shape == SHAPE[:3]
    gui.mode("off")
    assert not any(layer.kind == "label" for layer in ctrl._layers)


@pytest.mark.parametrize("new_scan_label,click_scan", [(False, False), (True, False), (False, True)])
def test_crosshair_then_brush_resumes_underlay_unless_scan_clicked(gui, new_scan_label, click_scan):
    ctrl = gui.ctrl
    shape, affine = _show_fine_underlay(gui)
    buttons = gui.box.all_tool_buttons
    buttons["brush"].invoke()
    gui.root.update()
    box = gui.paint._draw_on
    box.current(1)
    box.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    gui.paint.brush_var.set(1)
    first = ctrl.viewer_selected_layer()
    data = ctrl._layer_data[first]
    z = ctrl._ul_cursor[2]
    gui.press(12, 14)
    gui.release(12, 14)
    assert data.shape == shape and data[14, 12, z] == 1

    if new_scan_label:
        # A newer label on the scan is selected, but has never had a stroke.
        _click_layer_name(gui, "base")
        second, scan = _new_layer(gui)
        buttons["brush"].invoke()
        gui.root.update()
        assert ctrl.viewer_selected_layer() == second and scan.shape == SHAPE[:3]
        assert box.get().startswith("Scan: ")

    ids = ctrl._layers.ids()
    buttons["crosshair"].invoke()
    gui.root.update()
    assert gui.layers.selected_layer == "base" and ctrl.viewer_selected_layer() is None
    assert ctrl.viewer_paint_state()["layer"] == first
    if not new_scan_label:
        assert box.get().startswith("Underlay: ")
    if click_scan:
        before = data.copy()
        assert gui.layers.tree.selection() == ("base",)
        _click_layer_name(gui, "base")
        assert box.get().startswith("Scan: ") and ctrl.viewer_paint_state()["draw_on"] == "base"
        buttons["brush"].invoke()
        gui.root.update()
        assert gui.paint.active and box.get().startswith("Scan: ")
        gui.press(10, 12)
        gui.release(10, 12)
        second = ctrl.viewer_selected_layer()
        assert second not in ids and ctrl._layer_data[second].shape == SHAPE[:3]
        assert ctrl._layer_data[second][6, 5, z // 2] == 1
        np.testing.assert_array_equal(ctrl._layers.get(second).affine, ctrl._display_grid().affine)
        np.testing.assert_array_equal(ctrl._layer_data[first], before)
        return
    buttons["brush"].invoke()
    gui.root.update()
    assert gui.paint.active and ctrl.viewer_selected_layer() == first
    assert box.get().startswith("Underlay: ") and len(box.cget("values")) == 1
    gui.press(10, 12)
    gui.release(10, 12)
    assert ctrl._layers.ids() == ids and ctrl._layer_data[first] is data
    np.testing.assert_array_equal(ctrl._layers.get(first).affine, affine)
    assert data[14, 12, z] == data[12, 10, z] == 1 and data.sum() == 2
    if new_scan_label:
        assert not scan.any()
        buttons["crosshair"].invoke()
        gui.root.update()
        assert box.get().startswith("Underlay: ")


@pytest.mark.parametrize("change", ["scan", "loaded", "removed", "hidden"])
@pytest.mark.parametrize("selected", ["A", "B", None])
def test_brush_after_image_change_never_picks_another_label(gui, change, selected):
    ctrl = gui.ctrl
    shape, affine = _show_fine_underlay(gui)
    gui.paint.brush_var.set(1)
    ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    gui.mode("paint")
    a = ctrl.viewer_selected_layer()
    gui.press(12, 14)
    gui.release(12, 14)
    _click_layer_name(gui, "base")
    gui.mode("paint")
    b = ctrl.viewer_selected_layer()
    gui.press(8, 10)
    gui.release(8, 10)
    assert a != b and ctrl._paint_last == b
    if selected == "A":
        _click_layer_name(gui, a)
    elif selected == "B":
        # In both selected cases the other label was painted last.
        _click_layer_name(gui, a)
        gui.press(6, 8)
        gui.release(6, 8)
        _click_layer_name(gui, b)
        assert ctrl._paint_last == a
    else:
        # A cleared selection before the next redraw, while Brush is still active.
        ctrl._selected_layer_id = None
    before = {lid: ctrl._layer_data[lid].copy() for lid in (a, b)}
    assert before[a].shape == shape and before[b].shape == SHAPE[:3]
    assert before[a].any() and before[b].any()
    chosen = {"A": a, "B": b}.get(selected)
    assert gui.paint.active and ctrl.viewer_selected_layer() == chosen
    if change == "scan":
        # The new scan has B's grid and no underlay. Let the scan redraw end Brush.
        ctrl._reset_underlay(render=False)
        ctrl.state.dataset.selected_scan_id = 3
        ctrl._render_viewer_views()
    elif change == "loaded":
        ctrl._reset_underlay(render=False)
        ctrl._ul_choice = (2, 1)
        ctrl._install_underlay(np.ones(shape, np.float32), affine)
    elif change == "removed":
        ctrl.clear_underlay()
    else:
        ctrl.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    gui.root.update()  # includes the idle leave and automatic scan highlight

    expected = chosen if chosen == b or change == "loaded" else None
    if change == "scan":
        assert not gui.paint.active and gui.layers.selected_layer == "base"
    if selected == "A" and change in ("removed", "hidden"):
        # R5 keeps A paused until the user chooses another grid.
        assert not gui.paint.active and ctrl.viewer_selected_layer() == a
        assert "0.5 mm" in gui.box.segment.hint.cget("text")
        _click_layer_name(gui, "base")
    assert ctrl.viewer_paint_state()["layer"] == expected
    if not gui.paint.active:
        gui.box.segment.tool_buttons["brush"].invoke()
        gui.root.update()
    assert gui.paint.active
    gui.press(16, 20)
    gui.release(16, 20)
    painted = ctrl.viewer_selected_layer()
    labels = {layer.id for layer in ctrl._layers if layer.kind == "label"}
    if expected is None:
        assert painted not in before and labels == {a, b, painted}
        assert ctrl._layer_data[painted].shape == SHAPE[:3]
        np.testing.assert_array_equal(ctrl._layers.get(painted).affine, ctrl._display_grid().affine)
        assert ctrl._layer_data[painted].sum() == 1
    else:
        assert painted == expected and labels == {a, b}
        assert ctrl._layer_data[painted].sum() == before[painted].sum() + 1
    for lid, mask in before.items():
        if lid != painted:
            np.testing.assert_array_equal(ctrl._layer_data[lid], mask)


@pytest.mark.parametrize("order", ["brush_first", "image_first", "menu"])
def test_draw_on_underlay_then_select_scan_and_start_a_new_label(gui, order):
    ctrl = gui.ctrl
    shape, affine = _show_fine_underlay(gui)
    box = gui.paint._draw_on
    assert box.current() == 0 and box.get().endswith("(1 mm)")
    if order == "brush_first":
        gui.box.segment.tool_buttons["brush"].invoke()
        gui.root.update()
        initial = ctrl.viewer_selected_layer()
        assert gui.paint.active and initial in ctrl._paint_auto
        assert ctrl._layer_data[initial].shape == SHAPE[:3]
        name = ctrl._layers.get(initial).name
        assert box.current() == 0 and len(box.cget("values")) == 2
    box.current(1)
    box.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert box.get().startswith("Underlay: ") and box.get().endswith("(0.5 mm)")
    if order == "menu":
        _new_layer(gui)
    gui.paint.brush_var.set(1)
    if order != "brush_first":
        gui.mode("paint")
    first = ctrl.viewer_selected_layer()
    assert gui.paint.active and ctrl._layer_data[first].shape == shape
    np.testing.assert_array_equal(ctrl._layers.get(first).affine, affine)
    assert len(box.cget("values")) == (1 if order == "menu" else 2)
    if order == "brush_first":
        assert [layer.id for layer in ctrl._layers if layer.kind == "label"] == [first]
        assert ctrl._layers.get(first).name == name and first in ctrl._paint_auto
        assert not ctrl.viewer_paint_state()["can_undo"] and not ctrl._layer_data[first].any()
    z = ctrl._ul_cursor[2]
    gui.press(12, 14)
    gui.release(12, 14)
    before = ctrl._layer_data[first].copy()
    assert before[14, 12, z] == 1 and before.sum() == 1
    assert len(box.cget("values")) == 1 and box.get().startswith("Underlay: ")
    _click_layer_name(gui, "base")
    assert ctrl.viewer_selected_layer() is None and len(box.cget("values")) == 2 and box.current() == 0
    gui.mode("paint")
    gui.gen("xy", "<Motion>", 10, 12)
    view = gui.views["xy"]
    h, w, _, _, tw, th = view._render_state
    preview = view._brush_preview_tk_img
    assert preview.width() == pytest.approx(2 * tw / w, abs=1)
    assert preview.height() == pytest.approx(2 * th / h, abs=1)
    gui.press(10, 12)
    gui.release(10, 12)
    second = ctrl.viewer_selected_layer()
    assert second != first and ctrl._layer_data[second].shape == SHAPE[:3]
    assert ctrl._layer_data[second][6, 5, z // 2] == 1
    gui.key("<Control-z>")
    assert not ctrl._layer_data[second].any()
    np.testing.assert_array_equal(ctrl._layer_data[first], before)
    _click_layer_name(gui, first)
    assert ctrl.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID and box.get().startswith("Underlay: ")
    ctrl.on_viewer_layer_visible(UNDERLAY_ROW_ID, False)
    gui.root.update()
    assert "0.5 mm" in box.get() and box.instate(["disabled"])
    segment = gui.box.segment
    assert "0.5 mm" in segment.hint.cget("text")
    assert all(button.instate(["disabled"]) for button in segment.tool_buttons.values())
    ctrl.on_viewer_layer_visible(UNDERLAY_ROW_ID, True)
    gui.root.update()
    assert not segment.hint.cget("text") and box.get().startswith("Underlay: ")
    segment.tool_buttons["brush"].invoke()
    gui.root.update()
    assert gui.paint.active and ctrl.viewer_selected_layer() == first
    gui.press(10, 12)
    gui.release(10, 12)
    assert ctrl._layer_data[first].sum() == 2
