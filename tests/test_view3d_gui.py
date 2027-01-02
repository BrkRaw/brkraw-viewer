"""The 3D pane and the per-layer 3D options in a real Tk window (Xvfb, BRKRAW_VIEWER_SMOKE=1).

Set-up of tests/test_paint_tool_gui.py (``gui``: real window on a phantom). Covers the "3D" row of the
Layers box, the cube mark, the Labels popup, the Composite opacity curve, the mouse in the 3D pane,
the corner icons and the Config tab's 3D settings.
"""

from __future__ import annotations

import types
import numpy as np
import pytest

from brkraw_viewer.core import render3d as r3
from brkraw_viewer.ui.tabs.config import settings_form
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def _pane(gui):
    gui.root.update()
    return gui.right.pane3d


def _wait_render(gui, pane, count=1, limit=15.0):
    assert gui.pump(lambda: pane.wait_idle(5.0) and pane.rendered >= count and pane._resize_job is None, limit)


def _base_id(gui):
    return next(r["id"] for r in gui.ctrl.viewer_layer_rows() if r["base"])


def _layers(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    shape = grid.shape
    mask = np.zeros(shape, np.uint8)
    mask[8:20, 6:18, 1:5] = 1
    atlas = np.zeros(shape, np.uint8)
    atlas[4:10, 4:10, 1:4] = 1
    atlas[14:20, 10:16, 1:4] = 2
    atlas[22:28, 4:10, 1:4] = 3
    m = ctrl._add_array_layer(mask, grid.affine, name="mask", kind="label")
    a = ctrl._add_array_layer(atlas, grid.affine, name="atlas", kind="label")
    return m, a


def test_the_pane_shows_the_hint_until_a_layer_is_drawn_in_3d(gui):
    pane = _pane(gui)
    assert pane.winfo_children()[0].cget("text") == "3D view"
    assert pane.rendered == 0


def test_base_layer_mip_renders_in_the_pane(gui):
    pane = _pane(gui)
    base = _base_id(gui)
    row = next(r for r in gui.ctrl.viewer_layer_rows() if r["id"] == base)
    assert row["choices3d"] == ("Off", "MIP", "Composite") and row["mode3d"] == "Off"
    gui.ctrl.on_viewer_layer_3d(base, mode="MIP")
    _wait_render(gui, pane)
    assert pane.rendered >= 1 and pane._canvas.winfo_manager() == "place"
    assert pane.last_quality in ("full", "fast")


def test_fixed_overlay_frame_replaces_the_scene(gui):
    ctrl = gui.ctrl
    pane = _pane(gui)
    grid = ctrl._display_grid()
    ramp = np.indices(grid.shape, dtype=np.float32)[0]
    data = np.stack((ramp, ramp + 100), axis=3)
    lid = ctrl._add_array_layer(data, grid.affine, name="two frames")
    ctrl.on_viewer_layer_3d(lid, mode="MIP")
    assert pane._scene_now().layers[0].volume[2, 2, 1] == 2
    ctrl._layers.update(lid, frame_policy="fixed", fixed_frame=1)
    ctrl._push_3d()
    assert pane._scene_now().layers[0].volume[2, 2, 1] == 102


@pytest.mark.parametrize("grouped", [False, True])
def test_extra_index_replaces_the_held_5d_scene(gui, monkeypatch, grouped):
    ctrl = gui.ctrl
    pane = _pane(gui)
    ctrl.on_viewer_layer_3d(_base_id(gui), mode="MIP")
    scan = np.asarray(ctrl._viewer_volume, dtype=np.float32)
    ctrl._viewer_volume = np.stack((scan, scan + 100), axis=4)
    ctrl._fg = {"shape": ctrl._viewer_volume.shape[3:]} if grouped else None
    ctrl.state.viewer.flatten_frame_groups = False
    ctrl.state.viewer.extra_indices = [0]
    if grouped:
        # A finer grid also exercises the cache of resampled base frames.
        from brkraw_viewer.core.resample import Grid

        grid = ctrl._display_grid()
        affine = grid.affine.copy()
        affine[:3, :3] *= 0.5
        finer = Grid(grid.shape, affine, grid.space)
        monkeypatch.setattr(ctrl, "_3d_grid", lambda: finer)
    ctrl._push_3d()
    first = pane._scene_now().layers[0].volume.copy()
    ctrl.state.viewer.extra_indices = [1]
    ctrl._push_3d()
    np.testing.assert_allclose(pane._scene_now().layers[0].volume, first + 100, atol=1e-4)


def test_overlay_interpolation_resamples_the_shifted_ramp(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    ramp = np.indices(grid.shape, dtype=np.float32)[0]
    shifted = grid.affine.copy()
    shifted[:3, 3] += 0.25 * grid.affine[:3, 0]
    lid = ctrl._add_array_layer(ramp, shifted, name="ramp", interpolation="linear")
    ctrl.on_viewer_layer_3d(lid, mode="MIP")
    linear = ctrl.viewer_3d_scene().layers[0].volume
    ctrl.set_display_style(lid, interpolation="nearest")
    nearest = ctrl.viewer_3d_scene().layers[0].volume
    assert linear[2, 2, 1] == pytest.approx(1.75)
    assert nearest[2, 2, 1] == 2.0


def test_3d_row_in_the_layer_frame_and_cube_mark(gui):
    ctrl, box = gui.ctrl, gui.layers
    base = _base_id(gui)
    ctrl.select_layer(base)
    gui.root.update()
    assert box.row3d.winfo_manager() == "grid"
    assert tuple(box.mode3d_combo.cget("values")) == ("Off", "MIP", "Composite")
    assert box.mode3d_var.get() == "Off"
    assert "[3D]" not in box.tree.item(base, "values")[0]
    box.mode3d_var.set("MIP")
    box.mode3d_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert ctrl.viewer_layer_3d(base)["mode"] == "MIP"
    whole = box._display_name(box._row(base))
    shown = box.tree.item(base, "values")[0]
    assert whole.endswith("[3D]")  # the mark follows the name
    name, dots, marks = shown.partition("...")  # when too long only the name is cut, before the marks
    assert shown == whole or (dots and whole.startswith(name) and whole.endswith(marks) and marks.endswith("[3D]"))
    box.mode3d_var.set("Off")
    box.mode3d_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert "[3D]" not in box.tree.item(base, "values")[0]


def test_choices_follow_the_layer_kind(gui):
    ctrl = gui.ctrl
    mask, atlas = _layers(gui)
    assert ctrl.viewer_3d_choices(mask) == ("Off", "Surface")
    assert ctrl.viewer_3d_choices(atlas) == ("Off", "Surfaces")
    with pytest.raises(ValueError):
        ctrl.on_viewer_layer_3d(mask, mode="MIP")
    with pytest.raises(ValueError):
        ctrl.on_viewer_layer_3d(mask, bogus=1)
    ctrl.select_layer(atlas)
    gui.root.update()
    gui.layers.mode3d_var.set("Surfaces")
    gui.layers.mode3d_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert gui.layers.labels_button.winfo_manager() == "grid"
    assert gui.layers.glass_check.winfo_manager() == "grid"


def test_labels_popup_all_none_and_search(gui):
    ctrl = gui.ctrl
    _mask, atlas = _layers(gui)
    ctrl.on_viewer_layer_3d(atlas, mode="Surfaces")
    ctrl.select_layer(atlas)
    gui.root.update()
    win = gui.layers.open_labels()
    assert win is not None
    assert sorted(win.tree.get_children()) == ["1", "2", "3"]
    win.select_none()
    assert ctrl.viewer_layer_3d(atlas)["labels"] == []
    win.toggle(2)
    assert ctrl.viewer_layer_3d(atlas)["labels"] == [2]
    win.search_var.set("3")
    assert win.tree.get_children() == ("3",)
    win.select_all()
    assert ctrl.viewer_layer_3d(atlas)["labels"] is None
    win.destroy()


def test_composite_shows_the_opacity_curve_and_presets(gui):
    ctrl, box = gui.ctrl, gui.layers
    base = _base_id(gui)
    ctrl.select_layer(base)
    ctrl.on_viewer_layer_3d(base, mode="Composite")
    gui.root.update()
    assert box.curve_frame.winfo_manager() == "grid"
    assert tuple(box.tf_preset_combo.cget("values")) == ("Linear", "Tissue", "Bright structures")
    box.tf_preset_var.set("Bright structures")
    box.tf_preset_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert ctrl.viewer_layer_3d(base)["tf"] == r3.TF_PRESETS["Bright structures"]
    assert box.curve.points == r3.TF_PRESETS["Bright structures"]
    ctrl.on_viewer_layer_3d(base, mode="MIP")
    gui.root.update()
    assert box.curve_frame.winfo_manager() == ""


def test_curve_double_click_adds_and_right_click_removes(gui):
    ctrl, box = gui.ctrl, gui.layers
    base = _base_id(gui)
    ctrl.select_layer(base)
    ctrl.on_viewer_layer_3d(base, mode="Composite")
    gui.root.update()
    curve = box.curve
    n = len(curve.points)
    px, py = curve.to_xy(0.5, 0.9)
    curve._double(types.SimpleNamespace(x=int(px), y=int(py)))
    gui.root.update()
    assert len(ctrl.viewer_layer_3d(base)["tf"]) == n + 1
    curve = box.curve
    added = [pt for pt in curve.points if abs(pt[0] - 0.5) < 0.1 and pt[1] > 0.8][0]
    px, py = curve.to_xy(*added)
    curve._right(types.SimpleNamespace(x=int(px), y=int(py)))
    gui.root.update()
    assert len(ctrl.viewer_layer_3d(base)["tf"]) == n


def test_mouse_rotate_pan_zoom_reset(gui):
    pane = _pane(gui)
    base = _base_id(gui)
    gui.ctrl.on_viewer_layer_3d(base, mode="MIP")
    _wait_render(gui, pane)
    cv = pane._canvas
    rot0 = pane.camera.rot.copy()
    cv.event_generate("<ButtonPress-1>", x=150, y=150)
    cv.event_generate("<B1-Motion>", x=190, y=170, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=190, y=170)
    gui.root.update()
    assert not np.allclose(pane.camera.rot, rot0)
    assert pane.camera.pan == (0.0, 0.0)
    cv.event_generate("<ButtonPress-3>", x=50, y=50)
    cv.event_generate("<B3-Motion>", x=80, y=50, state=0x400)
    cv.event_generate("<ButtonRelease-3>", x=80, y=50)
    gui.root.update()
    assert pane.camera.pan[0] > 0
    zoom0 = pane.camera.zoom
    cv.event_generate("<Button-4>", x=50, y=50)
    gui.root.update()
    assert pane.camera.zoom > zoom0
    pane.reset_view()
    gui.root.update()
    assert np.allclose(pane.camera.rot, r3.default_camera().rot) and pane.camera.zoom == 1.0 and pane.camera.pan == (0.0, 0.0)


def test_shift_left_drag_pans(gui):
    pane = _pane(gui)
    gui.ctrl.on_viewer_layer_3d(_base_id(gui), mode="MIP")
    _wait_render(gui, pane)
    cv = pane._canvas
    cv.event_generate("<ButtonPress-1>", x=50, y=50, state=0x1)
    cv.event_generate("<B1-Motion>", x=80, y=50, state=0x101)
    cv.event_generate("<ButtonRelease-1>", x=80, y=50)
    gui.root.update()
    assert pane.camera.pan[0] > 0 and np.allclose(pane.camera.rot, r3.default_camera().rot)


def test_drag_mode_helper():
    from brkraw_viewer.ui.tabs.viewer.view3d import drag_mode

    assert drag_mode(1, False) == "rotate"
    assert drag_mode(1, True) == "pan" and drag_mode(3, False) == "pan" and drag_mode(2, False) == "pan"


def test_corner_icons_quality_reset_and_snapshot(gui, tmp_path):
    pane = _pane(gui)
    gui.ctrl.on_viewer_layer_3d(_base_id(gui), mode="MIP")
    _wait_render(gui, pane)
    assert set(pane.buttons) == {"reset", "quality", "snapshot", "cut", "menu"}
    pane.buttons["quality"].event_generate("<Button-1>")
    assert pane.quality == "fast"
    _wait_render(gui, pane, count=pane.rendered + 1)
    assert pane.last_quality == "fast"
    pane.toggle_quality()
    assert pane.quality == "full"
    pane.camera = pane.camera.zoomed(2.0)
    pane.buttons["reset"].event_generate("<Button-1>")
    assert pane.camera.zoom == 1.0
    out = tmp_path / "shot.png"
    assert pane.snapshot(str(out)) == str(out)
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_glass_brain_preset_sets_glass_surfaces(gui):
    ctrl = gui.ctrl
    mask, atlas = _layers(gui)
    ctrl.on_viewer_3d_preset("Glass brain")
    for lid, mode in ((mask, "Surface"), (atlas, "Surfaces")):
        o = ctrl.viewer_layer_3d(lid)
        assert o["mode"] == mode and o["glass"] is True
    with pytest.raises(ValueError):
        ctrl.on_viewer_3d_preset("nope")


def test_scene_holds_the_visible_3d_layers_in_the_display_grid(gui):
    ctrl = gui.ctrl
    mask, atlas = _layers(gui)
    ctrl.on_viewer_layer_3d(mask, mode="Surface")
    ctrl.on_viewer_layer_3d(atlas, mode="Surfaces", labels=[2])
    scene = ctrl.viewer_3d_scene()
    assert [l.mode for l in scene.layers] == ["surface", "atlas"]
    assert all(tuple(l.volume.shape) == tuple(ctrl._display_grid().shape) for l in scene.layers)
    assert scene.layers[1].labels == [2]
    ctrl._layers.get(mask).visible = False
    assert [l.mode for l in ctrl.viewer_3d_scene().layers] == ["atlas"]
    ctrl.on_viewer_layer_3d(atlas, mode="Off")
    assert ctrl.viewer_3d_scene() is None


def test_turn_on_button_turns_3d_on_and_comes_back_when_off(gui):
    ctrl = gui.ctrl
    ctrl.set_viewport_layout(layout="2x2")
    pane = _pane(gui)
    button = pane.turn_on_button
    assert button.cget("text") == "Turn on 3D" and button.winfo_manager() == "place"
    button.invoke()
    base = _base_id(gui)
    assert ctrl.viewer_layer_3d(base)["mode"] == "MIP"
    _wait_render(gui, pane)
    assert button.winfo_manager() == "" and pane._canvas.winfo_manager() == "place"
    ctrl.on_viewer_layer_3d(base, mode="Off")
    gui.root.update()
    assert button.winfo_manager() == "place"


def test_cut_panel_clips_the_scene_and_resets(gui):
    ctrl = gui.ctrl
    ctrl.on_viewer_layer_3d(_base_id(gui), mode="MIP")
    pane = _pane(gui)
    _wait_render(gui, pane)
    pane.buttons["cut"].event_generate("<Button-1>")
    gui.root.update()
    assert pane.cut_panel.winfo_manager() == "place"
    key = ctrl.viewer_3d_key()
    pane.set_clip("x", 0.0, 0.5)
    assert ctrl.viewer_3d_key() != key
    assert ctrl.viewer_3d_scene().clip == ((0.0, 0.5), (0.0, 1.0), (0.0, 1.0))
    pane.mask_check.invoke()
    assert ctrl.viewer_3d_cut()["mask"] is True
    mask = ctrl.viewer_3d_scene().mask
    assert mask is not None and mask.shape == ctrl._display_grid().shape
    pane.reset_cut()
    scene = ctrl.viewer_3d_scene()
    assert scene.clip is None and scene.mask is None and pane.mask_var.get() is False
    with pytest.raises(ValueError):
        ctrl.on_viewer_3d_clip("w", 0.0, 1.0)


def test_config_tab_has_the_3d_settings():
    keys = {f.key for f in settings_form.builtin_fields()}
    assert {"viewer.view3d.step", "viewer.view3d.ambient", "viewer.view3d.background"} <= keys
    assert "Viewer > 3D view" in settings_form.SECTIONS
    assert settings_form.section_for("viewer.view3d.step") == "Viewer > 3D view"


def test_global_settings_reach_the_scene(gui, monkeypatch):
    from brkraw_viewer.app.controller import viewer as viewer_module

    cfg = {"view3d": {"step": 2.0, "ambient": 0.6, "background": "white"}}
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
    import brkraw_viewer.app.services.viewer_config as vc

    monkeypatch.setattr(vc, "load_viewer_config", lambda root=None: cfg)
    gui.ctrl.__dict__.pop("_3d_settings_cache", None)
    st = gui.ctrl.viewer_3d_settings()
    assert st.step == 2.0 and st.ambient == 0.6 and st.background == (255, 255, 255)


def test_open_checklist_title_follows_a_rename(gui):
    ctrl = gui.ctrl
    _mask, atlas = _layers(gui)
    ctrl.on_viewer_layer_3d(atlas, mode="Surfaces")
    ctrl.select_layer(atlas)
    gui.root.update()
    win = gui.layers.open_labels()
    old = ctrl._layers.get(atlas).name
    win.search_var.set("2")
    win.toggle(2)
    listed, checked = win.tree.get_children(), win.checked
    ctrl.layers_api.set_overlay(atlas, name="renamed atlas")
    gui.root.update()
    assert win.title() == "3D labels: renamed atlas"
    assert win.search_var.get() == "2" and win.tree.get_children() == listed and win.checked == checked
    grid = ctrl._display_grid()
    other = ctrl._add_array_layer(ctrl._layer_data[atlas].copy(), grid.affine, name=old, kind="label")
    gui.root.update()
    assert gui.layers._labels_win is win and win.title() == "3D labels: renamed atlas"
    win.select_none()
    assert ctrl.viewer_layer_3d(atlas)["labels"] == []
    assert ctrl.viewer_layer_3d(other)["labels"] is None
    win.destroy()
