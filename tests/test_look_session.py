"""Last session and named presets (notes/G-beta/b4-reqs.md, section A).

The store and controller tests need no display. The window tests use the paint tool set-up (a real
``MainWindow`` on a 4D phantom) and run only with a display and BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

import json
import logging
from tkinter import messagebox, simpledialog

import numpy as np
import pytest

from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import look_store, viewer_config
from brkraw_viewer.core import colormaps
from brkraw_viewer.core import render3d as r3d
from test_paint_tool_gui import _destroy_root, _open_window, gui  # noqa: F401  (window on a 4D phantom)


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "conf"))
    return tmp_path / "conf"


def _change(ctrl):
    ctrl.set_display_style("base", cmap="hot", alpha=0.5)
    ctrl.set_display_style("underlay", cmap="viridis")
    ctrl.state.viewer.show_crosshair = False
    ctrl.on_viewer_direction_labels_change(False)
    ctrl.on_viewer_playback_fps_change(23)
    ctrl.set_viewport_layout("single", "y")
    ctrl.apply_look({"view3d": {"mode": "MIP", "glass": True}, "background": "white"})


def _assert_changed(look):
    assert look["display"]["base"]["cmap"] == "hot"
    assert look["display"]["base"]["alpha"] == pytest.approx(0.5)
    assert look["display"]["underlay"]["cmap"] == "viridis"
    assert look["crosshair"]["show"] is False
    assert look["layout"] == {"layout": "single", "single": "y", "labels": False}
    assert look["fps"] == 23
    assert look["view3d"]["mode"] == "MIP" and look["view3d"]["glass"] is True
    assert look["background"] == "white"


def test_defaults_pass_the_checks(home):
    look = look_store.default_look()
    assert look_store.sanitize(look) == look


def test_session_round_trip_has_no_dataset_path(home, tmp_path):
    first = ViewerController()
    first.restore_session()  # no file yet: from now on the session is kept
    _change(first)
    first.state.dataset.path = tmp_path / "secret_study"
    first.on_save_session()
    text = look_store.session_path().read_text(encoding="utf-8")
    assert "secret_study" not in text
    assert look_store.session_path().parent == home / "viewer"

    second = ViewerController()
    assert second.restore_session() is True
    _assert_changed(second.capture_look())
    assert second.state.dataset.path is None


def test_saving_under_a_nifti_lock_keeps_the_earlier_orientation(home):
    first = ViewerController()
    first.restore_session()
    first.on_viewer_space_change("scanner")
    first.on_viewer_flip_change("x", True)
    first.on_save_session()

    locked = ViewerController()
    assert locked.restore_session() is True
    locked._nifti_current = object()  # a NIfTI is the shown image: the space is locked
    assert locked.space_locked()
    locked.state.viewer.space = "subject_ras"
    locked.state.viewer.flip_x = False
    locked.on_viewer_playback_fps_change(23)
    locked.on_save_session()

    after = ViewerController()
    assert after.restore_session() is True
    assert after.state.viewer.space == "scanner"
    assert after.state.viewer.flip_x is True
    assert after.viewer_playback_fps() == 23  # the rest of the locked session is saved


def test_saving_under_a_nifti_lock_without_an_earlier_file_stores_no_orientation(home):
    ctrl = ViewerController()
    ctrl.restore_session()
    ctrl._nifti_current = object()
    ctrl.on_save_session()
    assert "orientation" not in look_store.read_look(look_store.session_path())


def test_a_session_that_was_never_started_is_not_written(home):
    ViewerController().on_save_session()
    assert not look_store.session_path().exists()


@pytest.mark.parametrize("content", [
    "{not json",
    "[1, 2]",
    json.dumps({"version": 0, "look": {"fps": 5}}),
    json.dumps({"look": {"fps": 5}}),
])
def test_a_broken_or_old_state_file_is_ignored_with_a_log_line(home, caplog, content):
    path = look_store.session_path()
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        assert ViewerController().restore_session() is False
    assert "Ignoring the saved viewer look" in caplog.text


def test_an_unusable_value_is_dropped_and_the_rest_applies(home, caplog):
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        look = look_store.sanitize({"fps": "fast", "background": "white",
                                    "display": {"base": {"cmap": "nope", "alpha": 0.25}}})
    assert look == {"background": "white", "display": {"base": {"alpha": 0.25}}}
    assert "look.fps ignored" in caplog.text


def test_preset_save_apply_reset_delete(home):
    ctrl = ViewerController()
    _change(ctrl)
    ctrl.save_viewer_preset(" mine ")
    assert ctrl.viewer_preset_names() == ["mine"]
    assert look_store.preset_path("mine").is_file()

    ctrl.reset_viewer_look()
    look = ctrl.capture_look()
    assert look["display"]["base"]["cmap"] == "gray" and look["fps"] == look_store.default_look()["fps"]
    assert look["layout"] == {"layout": "1x3", "single": "z", "labels": True}
    assert look["view3d"]["mode"] == "Off" and look["background"] == "black"

    assert ctrl.apply_viewer_preset("mine") is True
    _assert_changed(ctrl.capture_look())

    ctrl.delete_viewer_preset("mine")
    assert ctrl.viewer_preset_names() == []
    assert ctrl.apply_viewer_preset("mine") is False


@pytest.mark.parametrize("name", ["", "  ", "../x", "a/b", "a\\b", ".hidden", "x" * 65])
def test_preset_names_cannot_leave_the_folder(home, name):
    with pytest.raises(ValueError):
        ViewerController().save_viewer_preset(name)


def test_a_restored_window_applies_only_where_it_fits_the_data(home):
    data = np.linspace(0.0, 100.0, 64, dtype=np.float32).reshape(4, 4, 4)
    for window, kept in (((10.0, 50.0), True), ((5000.0, 6000.0), False)):
        ctrl = ViewerController()
        ctrl.apply_look({"display": {"base": {"window": list(window)}}})
        assert ctrl.capture_look()["display"]["base"]["window"] == list(window)  # kept while nothing is shown
        used = ctrl._frame_window(data, data, (0,))
        assert (used == window) is kept
        assert (ctrl.state.viewer.window == window) is kept


def test_remembered_layer_style_goes_to_new_layers_only_where_not_given(home):
    ctrl = ViewerController()
    ctrl.apply_look({"display": {"image": {"cmap": "hot", "window": [1000.0, 2000.0], "alpha": 0.3}}})
    data = np.arange(8, dtype=np.float32).reshape(2, 2, 2)
    assert ctrl._look_layer_fields("image", data, {}) == {"cmap": "hot", "alpha": 0.3}  # window does not fit
    assert ctrl._look_layer_fields("image", data, {"cmap": "jet"}) == {"cmap": "jet", "alpha": 0.3}
    assert ctrl._look_layer_fields("label", data, {}) == {}


@pytest.mark.parametrize("alone", [0.0, 0.85, 1.0])
def test_session_and_preset_keep_both_scan_opacities(home, alone):
    first = ViewerController()
    first.restore_session()
    first.set_display_style("base", alpha=alone)
    first._ul_choice = (2, 1)
    first.set_display_style("base", alpha=0.35)
    first.set_display_style("underlay", cmap="viridis", alpha=0.8)
    first.on_save_session()
    first.save_viewer_preset("paired")

    second = ViewerController()
    assert second.restore_session()
    assert second.state.viewer.style.alpha == alone
    second._ul_choice = (2, 1)
    assert second.state.viewer.style.alpha == 0.35
    assert (second._ul_cmap, second._ul_alpha) == ("viridis", 0.8)
    second._ul_choice = None
    assert second.state.viewer.style.alpha == alone

    second.set_display_style("base", alpha=0.75)
    second._ul_choice = (1, 1)
    second.set_display_style("base", alpha=0.1)
    assert second.apply_viewer_preset("paired")
    assert second.state.viewer.style.alpha == 0.35
    second._ul_choice = None
    assert second.state.viewer.style.alpha == alone


def test_old_session_keeps_only_the_underlay_window_for_the_bottom_image(home):
    old = {"display": {"base": {"alpha": 1.0},
                       "underlay": {"alpha": 1.0, "cmap": "hot", "chosen": True, "window": [10.0, 50.0]}}}
    look_store.write_look(look_store.session_path(), old)
    ctrl = ViewerController()
    assert ctrl.restore_session()
    assert ctrl.state.viewer.style.alpha == 1.0
    ctrl._ul_choice = (2, 1)
    ctrl._take_pending_underlay_window(np.arange(64).reshape(4, 4, 4))
    assert (ctrl._ul_cmap, ctrl._ul_alpha, ctrl._ul_window) == ("gray", 1.0, (10.0, 50.0))
    assert ctrl.state.viewer.style.alpha == 0.6
    ctrl._ul_choice = None
    assert ctrl.state.viewer.style.alpha == 1.0


def test_a_restored_underlay_window_waits_for_the_underlay(home):
    data = np.linspace(0.0, 100.0, 64, dtype=np.float32).reshape(4, 4, 4)
    ctrl = ViewerController()
    ctrl.apply_look({"display": {"underlay": {"window": [10.0, 50.0]}}})
    assert ctrl.capture_look()["display"]["underlay"]["window"] == [10.0, 50.0]
    ctrl._take_pending_underlay_window(data)
    assert ctrl._ul_style.window == (10.0, 50.0)


def test_background_has_one_store_and_an_unchosen_map_is_saved_as_its_black_default(home):
    first = ViewerController()
    first.restore_session()
    first.on_viewer_background_change("white")
    assert first.state.viewer.style.cmap == "gray_r"
    look = first.capture_look()
    assert look["background"] == "white"
    for key in ("base", "underlay"):
        assert look["display"][key]["cmap"] == "gray" and look["display"][key]["chosen"] is False
    assert "background" not in viewer_config.load_viewer_config().get("ui", {})
    first.on_save_session()

    second = ViewerController()
    assert second.viewer_background() == "black"  # nothing but the session holds it
    second.restore_session()
    assert second.viewer_background() == "white"
    assert second.state.viewer.style.cmap == "gray_r" and second._ul_style.cmap == "gray_r"
    second.on_viewer_background_change("black")
    assert second.state.viewer.style.cmap == "gray" and second._ul_style.cmap == "gray"


def test_a_chosen_colormap_stays_chosen_and_reset_forgets_it(home):
    ctrl = ViewerController()
    ctrl.__dict__["_cmap_chosen"] = {"base"}
    ctrl.on_viewer_background_change("white")
    ctrl.save_viewer_preset("chosen")
    ctrl.reset_viewer_look()
    assert ctrl.viewer_background() == "black" and ctrl.capture_look()["display"]["base"]["chosen"] is False
    ctrl.apply_viewer_preset("chosen")
    assert ctrl.viewer_background() == "white" and ctrl.state.viewer.style.cmap == "gray"
    assert ctrl.capture_look()["display"]["base"]["chosen"] is True
    assert ctrl._ul_style.cmap == "gray_r"  # not chosen: follows the background


# ----- window (GUI) -----

def _settle(gui, n=8):
    for _ in range(n):
        gui.root.update_idletasks()
        gui.root.update()


def _parts(gui):
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    return tab.top, tab.right


def test_window_panels_and_sizes_round_trip(home, gui):
    top, right = _parts(gui)
    _settle(gui)
    gui.win.set_left_panel_open(False)
    gui.win.orientation.set_expanded(True)
    top.sections["ROI tool"].set_expanded(False)
    top.set_panel_width(top.default_width() + 40)
    right.timecourse.unfold()
    gui.ctrl.on_viewer_flip_change("x", True)
    _settle(gui)
    gui.ctrl.save_viewer_preset("panels")
    saved = gui.ctrl.capture_look()
    assert saved["left_panel"]["open"] is False and saved["timecourse"]["folded"] is False
    assert saved["orientation"]["flip"] == [True, False, False]

    gui.ctrl.reset_viewer_look()
    _settle(gui)
    assert gui.win.left_panel_open() and right.timecourse.folded
    assert not gui.win.orientation.expanded and top.sections["ROI tool"].expanded
    assert top.chosen_width is None and gui.ctrl.state.viewer.flip_x is False
    assert gui.win.orientation._flip_x_var.get() is False

    gui.ctrl.apply_viewer_preset("panels")
    _settle(gui)
    assert not gui.win.left_panel_open() and not right.timecourse.folded
    assert gui.win.orientation.expanded and not top.sections["ROI tool"].expanded
    assert top.chosen_width == saved["side_panel"]["width"]
    assert gui.win.orientation._flip_x_var.get() is True


def test_closing_the_window_saves_the_session(home, gui, monkeypatch):
    gui.ctrl.restore_session()
    gui.ctrl.on_viewer_playback_fps_change(17)
    _settle(gui)
    with monkeypatch.context() as patch:
        patch.setattr(gui.ctrl, "on_close", lambda: None)
        patch.setattr(gui.root, "destroy", lambda: None)  # the fixture destroys it
        gui.win._on_close()
    look = look_store.read_look(look_store.session_path())
    assert look["fps"] == 17 and look["window"]["width"] > 800


def test_presets_menu_saves_applies_and_deletes(home, gui, monkeypatch):
    button = gui.win.top.preset_button
    _settle(gui)
    assert button.winfo_ismapped()
    monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: "from menu")
    button.save()
    button.refresh()
    labels = [button.menu.entrycget(i, "label") for i in range(button.menu.index("end") + 1)
              if button.menu.type(i) != "separator"]
    assert labels == ["Save current as...", "from menu", "Delete", "Reset to defaults"]
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    button.apply("from menu")
    button.delete("from menu")
    assert look_store.preset_names() == []


def _assert_shows(gui, background, cmap):
    """The toggle, the 2D views and the 3D view all show ``background`` with the base map ``cmap``."""
    top, _ = _parts(gui)
    color = (255, 255, 255) if background == "white" else (0, 0, 0)
    assert gui.ctrl.viewer_background() == background
    assert top._background_var.get() == background
    for view in gui.views.values():
        assert (str(view._canvas.cget("background")) == "#ffffff") is (background == "white")
        assert (view._last_base.ndim == 3) is (cmap != "gray")  # gray raw values, else drawn colors
    assert gui.ctrl.state.viewer.style.cmap == cmap
    scene = gui.ctrl.viewer_3d_scene()
    assert scene.settings.background == color
    assert np.array_equal(scene.layers[0].lut, colormaps.lut(cmap))
    assert tuple(r3d.render(scene, r3d.default_camera(), (64, 64), "fast")[0, 0, :3]) == color


def _toggle(gui, name):
    _parts(gui)[0].background_radios[name].invoke()
    _settle(gui)


def test_exit_on_white_and_start_again_gives_white(home, gui, monkeypatch, tmp_path):
    gui.ctrl.restore_session()
    gui.ctrl.on_viewer_layer_3d(gui.ctrl._layers.ids()[0], mode="MIP")
    _toggle(gui, "white")
    _assert_shows(gui, "white", "gray_r")
    with monkeypatch.context() as patch:
        patch.setattr(gui.ctrl, "on_close", lambda: None)
        patch.setattr(gui.root, "destroy", lambda: None)
        gui.win._on_close()
    _destroy_root(gui.root)

    second = _open_window(tmp_path, before_load=lambda ctrl: ctrl.restore_session())
    try:
        _settle(second)
        _assert_shows(second, "white", "gray_r")
        _toggle(second, "black")
        _assert_shows(second, "black", "gray")
    finally:
        _destroy_root(second.root)


def test_a_preset_saved_on_white_applies_on_black_and_reset_gives_black(home, gui):
    base = gui.ctrl._layers.ids()[0]
    gui.ctrl.on_viewer_layer_3d(base, mode="MIP")
    _toggle(gui, "white")
    gui.ctrl.save_viewer_preset("white")
    _toggle(gui, "black")
    _assert_shows(gui, "black", "gray")
    gui.ctrl.apply_viewer_preset("white")
    _settle(gui)
    _assert_shows(gui, "white", "gray_r")
    gui.ctrl.reset_viewer_look()
    gui.ctrl.on_viewer_layer_3d(base, mode="MIP")  # reset turns 3D off
    _settle(gui)
    _assert_shows(gui, "black", "gray")
