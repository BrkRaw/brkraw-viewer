"""Spec section I, GUI: Load menu entries, the file navigator in place of the scan tree, the Space lock.

Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb).
"""
from __future__ import annotations

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.core import niftiinfo
from brkraw_viewer.ui.main.nifti_navigator import MENU_LABELS, NiftiNavigator

from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

A2 = np.diag([2.0, 2.0, 2.0, 1.0])


def _save(path, shape=(6, 5, 4)):
    arr = np.arange(int(np.prod(shape)), dtype=np.float32).reshape(shape)
    nib.save(nib.Nifti1Image(arr, A2), str(path))


def _tree(tmp_path):
    (tmp_path / "sub-01" / "anat").mkdir(parents=True)
    _save(tmp_path / "sub-01" / "anat" / "sub-01_T1w.nii.gz")
    _save(tmp_path / "sub-01" / "bold.nii.gz", shape=(4, 4, 4, 7))
    _save(tmp_path / "top.nii")
    return niftiinfo.scan_folder(tmp_path)


def _names(nav):
    out = []

    def walk(parent, depth):
        for iid in nav.tree.get_children(parent):
            out.append((depth, nav.tree.item(iid, "text")))
            walk(iid, depth + 1)

    walk("", 0)
    return out


def test_navigator_lists_folders_files_dims_and_frames(tk_roots, tmp_path):
    root = tk_roots()
    root.deiconify()
    picked = []
    nav = NiftiNavigator(root, on_select=picked.append)
    nav.pack(fill="both", expand=True)
    nav.set_tree(_tree(tmp_path), select=str(tmp_path / "top.nii"))
    root.update()
    assert _names(nav) == [(0, "sub-01"), (1, "anat"), (2, "sub-01_T1w.nii.gz"), (1, "bold.nii.gz"), (0, "top.nii")]
    bold = nav.iid_of(str(tmp_path / "sub-01" / "bold.nii.gz"))
    assert nav.tree.set(bold, "dims") == "4 x 4 x 4" and nav.tree.set(bold, "frames") == "7"
    t1 = nav.iid_of(str(tmp_path / "sub-01" / "anat" / "sub-01_T1w.nii.gz"))
    assert nav.tree.set(t1, "frames") == "1"
    assert picked == []  # the initial selection does not call back
    assert nav.selected_path() == str(tmp_path / "top.nii")
    nav.select_path(str(tmp_path / "sub-01" / "bold.nii.gz"))
    root.update()
    assert picked == [str(tmp_path / "sub-01" / "bold.nii.gz")]
    assert [str(nav.tree.heading(c, "text")) for c in ("#0", "dims", "frames")] == ["Name", "Dims", "Frames"]


def test_navigator_context_menu_entries_reach_their_handlers(tk_roots, tmp_path):
    root = tk_roots()
    root.deiconify()
    calls = []
    nav = NiftiNavigator(
        root,
        on_select=lambda p: calls.append(("select", p)),
        on_open=lambda p: calls.append(("open", p)),
        on_add_image=lambda p: calls.append(("image", p)),
        on_add_label=lambda p: calls.append(("label", p)),
        on_use_underlay=lambda p: calls.append(("underlay", p)),
    )
    nav.pack(fill="both", expand=True)
    nav.set_tree(_tree(tmp_path))
    root.update()
    labels = [nav.menu.entrycget(i, "label") for i in range(4)]
    assert labels == list(MENU_LABELS) == ["Show as image", "Add as image layer", "Add as label layer", "Use as underlay"]
    nav._target = str(tmp_path / "top.nii")
    for i in range(4):
        nav.menu.invoke(i)
    assert calls == [("open", nav._target), ("image", nav._target), ("label", nav._target), ("underlay", nav._target)]


def test_navigator_status_panel_and_column_widths_persist(tk_roots, tmp_path):
    root = tk_roots()
    root.deiconify()
    saved = []
    nav = NiftiNavigator(root, on_select=lambda p: None, get_prefs=lambda: {"widths": {"dims": 140}},
                         on_prefs_change=saved.append)
    nav.pack(fill="both", expand=True)
    nav.set_status_rows([("Dims", "6 x 5 x 4"), ("TR", "-", False)])
    root.update()
    assert nav.status_panel.value_of("Dims") == "6 x 5 x 4"
    assert int(nav.tree.column("dims", "width")) == 140
    assert nav.prefs()["widths"]["dims"] == 140


def test_load_menu_has_the_nifti_entries(gui):
    menu = gui.win.top.load_menu
    labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) == "command"]
    assert "Folder (NIfTI)..." in labels and "File (NIfTI: .nii, .nii.gz)..." in labels


def test_open_nifti_file_replaces_the_scan_tree_and_locks_the_space(gui, monkeypatch, tmp_path):
    ctrl, win = gui.ctrl, gui.win
    _tree(tmp_path)
    monkeypatch.setattr(win, "prompt_open_nifti_file", lambda: tmp_path / "top.nii")
    ctrl.on_open_nifti_file()
    ctrl.on_nifti_select(str(tmp_path / "top.nii"))  # a scan is shown: "Show as image"
    gui.root.update()
    assert win.nifti_navigator_active() and ctrl.nifti_mode and ctrl.external_mode
    assert win.nifti_nav.winfo_manager() == "grid" and win.sidebar.winfo_manager() == ""
    assert win.nifti_nav.selected_path() == str(tmp_path / "top.nii")
    panel = win.nifti_nav.status_panel
    assert panel.value_of("Matrix") == "6 x 5 x 4" and panel.tooltip_of("Space") == "Affine: sform"
    assert panel.value_of("Voxel") == "2 mm"
    top = win.orientation
    assert str(top._space_radios["raw"].cget("state")) == "disabled"
    assert str(top._space_radios["scanner"].cget("state")) == "disabled"
    assert str(top._space_radios["subject_ras"].cget("state")) == "disabled"  # the whole position is off
    assert top._space_var.get() == "subject_ras" and top.space_lock_tip


def test_selecting_in_the_navigator_shows_the_file_and_leaving_restores_the_scan_tree(gui, monkeypatch, tmp_path):
    ctrl, win = gui.ctrl, gui.win
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, "")])  # the scan can be loaded again
    _tree(tmp_path)
    ctrl.open_nifti_folder(tmp_path)
    gui.root.update()
    nav = win.nifti_nav
    assert nav is not None and not ctrl.external_mode
    ctrl.on_nifti_select(str(tmp_path / "sub-01" / "bold.nii.gz"))  # "Show as image" over the scan
    gui.root.update()
    assert ctrl.external_mode and ctrl.viewer_api.layers.get_image()[0].shape == (4, 4, 4, 7)
    ctrl.close_external()
    assert gui.pump(lambda: ctrl._viewer_volume is not None)  # the scan is loaded again
    ctrl.close_nifti_folder()
    gui.root.update()
    assert win.nifti_nav is None and win.sidebar.winfo_manager() == "grid"
    top = win.orientation
    assert str(top._space_radios["raw"].cget("state")) != "disabled"
    assert str(top._space_radios["scanner"].cget("state")) != "disabled"


@pytest.mark.parametrize("second_shape", [(12, 10, 4), (16, 14, 6, 2)])
def test_single_click_between_files_keeps_layers_and_paint(gui, monkeypatch, tmp_path, second_shape):
    ctrl, box = gui.ctrl, gui.layers
    first, second = tmp_path / "first.nii", tmp_path / "second.nii"
    _save(first, (16, 14, 6))
    _save(second, second_shape)
    ctrl.open_nifti_folder(tmp_path)
    ctrl.nifti_show(first)
    nav = gui.win.nifti_nav
    image = ctrl.add_nifti_layer(second)
    ctrl.viewer_api.layers.set_overlay(image, cmap="hot", alpha=0.25, visible=False)
    label = ctrl.on_viewer_paint_new_layer()
    gui.root.update()
    gui.mode("paint")
    gui.stroke((3, 4), (6, 8))
    gui.mode("off")
    assert ctrl._layer_data[label].any() and label in ctrl._layer_dirty
    ctrl.set_label_color(label, 1, (20, 80, 160))
    ctrl.on_viewer_layer_alpha(label, 0.75)
    ctrl.set_underlay_file(first)
    gui.root.update()

    asked = []
    monkeypatch.setattr(ctrl, "_ask_unsaved_labels", lambda names: asked.append(names) or "cancel")
    data = {lid: ctrl._layer_data[lid].copy() for lid in (image, label)}
    table = ctrl.label_table(label)
    rows = box.tree.get_children()
    assert rows == (label, image, "base", "__underlay__")

    for path, shape in ((second, second_shape), (first, (16, 14, 6))):
        x, y, _, h = nav.tree.bbox(nav.iid_of(str(path)), "#0")
        for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
            nav.tree.event_generate(event, x=x + 32, y=y + h // 2)
        assert gui.pump(lambda: ctrl.nifti_shown_path() == str(path))
        assert ctrl.viewer_api.layers.get_image()[0].shape == shape
        assert ctrl._layers.base.shape == shape
        assert not asked and box.tree.get_children() == rows
        assert ctrl.underlay_choice["path"] == str(first)
        for lid, original in data.items():
            np.testing.assert_array_equal(ctrl._layer_data[lid], original)
        overlay, painted = ctrl._layers.get(image), ctrl._layers.get(label)
        assert (overlay.cmap, overlay.alpha, overlay.visible) == ("hot", 0.25, False)
        assert (painted.alpha, painted.visible) == (0.75, True)
        assert str(box.tree.item(image, "image")[0]) == str(box.img_off)
        assert str(box.tree.item(label, "image")[0]) == str(box.img_on)
        assert label in ctrl._layer_dirty and ctrl.label_table(label) == table

    # Explicit replacement and closing the folder still ask before dropping the drawing.
    ctrl.open_nifti_file(second)  # a dataset is open, so this only selects the second row
    gui.root.update()
    assert nav.selected_path() == str(second) and ctrl.nifti_shown_path() == str(first)
    monkeypatch.setattr("brkraw_viewer.ui.main.nifti_navigator.post_menu", lambda menu, *, at: menu.invoke(0))
    x, y, _, h = nav.tree.bbox(nav.iid_of(str(second)), "#0")
    nav.tree.event_generate("<Button-3>", x=x + 32, y=y + h // 2)
    assert asked == [[painted.name]] and ctrl.nifti_shown_path() == str(first)
    assert not ctrl.close_nifti_folder()
    assert asked == [[painted.name], [painted.name]] and ctrl.nifti_shown_path() == str(first)
