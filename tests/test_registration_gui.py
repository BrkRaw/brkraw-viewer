"""Registration mode in a real window (Xvfb, ``BRKRAW_VIEWER_SMOKE=1``): acceptance A0 to A5, A7 and A9.

The window on the 4D phantom of tests/test_paint_tool_gui.py (32 x 28 x 6, identity affine); the moved
layer is a label block smaller than the scan, so that its frame and handles lie inside the views.
"""
from __future__ import annotations

from types import SimpleNamespace
from tkinter import messagebox

import numpy as np
import pytest
from PIL import ImageTk

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.ui.tabs.viewer.layers_box import LayersBox
from brkraw_viewer.ui.tabs.viewer.layout import MIN_PANEL_WIDTH
from test_layers_box_gui import _add_image, _add_label, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_underlay_row_gui import _install_underlay
from test_window_fits_gui import sized_gui  # noqa: F401  (fixture: the window at font sizes 9, 10 and 13)


def _add(gui, *, editable=False):
    data = np.ones((12, 10, 6), np.uint8)
    affine = np.eye(4)
    affine[:3, 3] = (10, 9, 0)
    lid = gui.ctrl._add_array_layer(data, affine, name="atlas", kind="label", editable=editable)
    gui.root.update()
    return lid


def _enter(gui, lid):
    gui.ctrl.enter_registration(lid)
    for _ in range(3):
        gui.root.update()


def _places(gui, plane="xy"):
    return gui.right._registration.geometry(plane)


def _drag(gui, start, end, *, shift=False, plane="xy"):
    canvas = gui.views[plane]._canvas
    mod = 0x1 if shift else 0
    canvas.event_generate("<ButtonPress-1>", x=int(round(start[0])), y=int(round(start[1])), state=mod)
    gui.root.update()
    canvas.event_generate("<B1-Motion>", x=int(round(end[0])), y=int(round(end[1])), state=0x100 | mod)
    gui.root.update()
    canvas.event_generate("<ButtonRelease-1>", x=int(round(end[0])), y=int(round(end[1])), state=0x100 | mod)
    gui.root.update()


def _numbers(gui):
    return gui.ctrl.registration_state()["numbers"]


def _panel(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top.registration_panel


def test_mode_holds_the_2x2_layout_and_gives_everything_back(gui):  # noqa: F811
    ctrl, right = gui.ctrl, gui.right
    ctrl.set_viewport_layout(layout="1x3")
    lid = _add(gui)
    before = gui.idx()
    _enter(gui, lid)
    layout = right.viewport_layout()
    assert layout.layout == "2x2" and layout.held and not layout.toggles.enabled
    layout.toggles.buttons["mosaic"].event_generate("<Button-1>")
    layout.set_layout("single")
    assert layout.layout == "2x2"
    bar = right.registration_bar
    assert bar.winfo_ismapped() and bar.label.cget("text") == "Registration: atlas to scan 1"
    assert str(bar.apply_button.cget("text")) == "Apply" and str(bar.cancel_button.cget("text")) == "Cancel"
    ctrl.on_viewer_jump(1, 2, 3)
    ctrl.on_viewer_zoom_change(2.0)
    bar.cancel_button.invoke()
    gui.root.update()
    assert layout.layout == "1x3" and not layout.held and layout.toggles.enabled
    assert gui.idx() == before and ctrl.state.viewer.zoom == 1.0
    assert not bar.winfo_ismapped() and ctrl.registration_layer() is None


def test_layer_menu_enters_and_the_panel_replaces_the_tools(gui):  # noqa: F811
    lid = _add(gui)
    base = gui.ctrl._layers.ids()[0]
    menu = gui.layers.build_layer_menu(base)
    assert str(menu.entrycget(0, "state")) == "disabled" and "scan stays" in menu.entrycget(0, "label")
    menu = gui.layers.build_layer_menu(lid)
    assert menu.entrycget(0, "label") == "Register to the scan..."
    menu.invoke(0)
    for _ in range(3):
        gui.root.update()
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    panel = _panel(gui)
    assert gui.ctrl.registration_layer() == lid and panel.winfo_ismapped()
    assert not top.sections["ROI tool"].winfo_ismapped() and not top.sections["Segment tool"].winfo_ismapped()
    assert panel.winfo_reqwidth() <= top._canvas.winfo_width()  # nothing cut
    gui.ctrl.apply_registration()
    gui.root.update()
    assert not panel.winfo_ismapped() and top.sections["ROI tool"].winfo_ismapped()


def test_handles_move_stretch_and_turn(gui):  # noqa: F811
    lid = _add(gui)
    _enter(gui, lid)
    crosshair = gui.idx()
    _view, frame, places = _places(gui)
    cx, cy = frame.center
    img_h, img_w, _ox, _oy, tw, _th = gui.views["xy"]._render_state
    pixel = tw / img_w  # canvas pixels per mm
    _drag(gui, (cx, cy), (cx + 4 * pixel, cy))
    assert _numbers(gui)["move"][0] == pytest.approx(4, abs=0.3)
    assert gui.idx() == crosshair  # the handles own the mouse
    assert gui.ctrl.registration_undo()
    gui.root.update()
    _drag(gui, (cx, cy), (cx + 4 * pixel, cy), shift=True)
    assert _numbers(gui)["move"][0] == pytest.approx(0.4, abs=0.1)
    gui.ctrl.registration_reset()
    gui.root.update()
    _view, frame, places = _places(gui)
    x, y = places["a+"]
    _drag(gui, (x, y), (x + (x - frame.center[0]) * 0.5, y))
    size = _numbers(gui)["size"]
    assert size[0] == pytest.approx(150, abs=8) and size[1:] == pytest.approx((100, 100))
    gui.ctrl.registration_reset()
    gui.root.update()
    _view, frame, places = _places(gui)
    x, y = places["++"]
    cx, cy = frame.center
    _drag(gui, (x, y), (cx + (x - cx) * 1.4, cy + (y - cy) * 0.6))
    size = _numbers(gui)["size"]
    assert size[0] == pytest.approx(140, abs=8) and size[1] == pytest.approx(60, abs=8)
    gui.ctrl.registration_reset()
    gui.root.update()
    _view, frame, places = _places(gui)
    cx, cy = frame.center
    radius = float(np.linalg.norm(frame.b)) + 18.0  # outside the frame: a press there turns
    _drag(gui, (cx, cy - radius), (cx + radius, cy))
    assert _numbers(gui)["turn"][2] == pytest.approx(-90, abs=4)
    assert gui.views["xy"]._canvas.find_withtag("reghandles")


def test_fields_and_frame_agree(gui):  # noqa: F811
    lid = _add(gui)
    _enter(gui, lid)
    panel = _panel(gui)
    at = _places(gui)[1].center[0]
    panel.vars["move"][0].set("5")
    panel.entries["move"][0].event_generate("<FocusOut>")
    gui.root.update()
    img_h, img_w, _ox, _oy, tw, _th = gui.views["xy"]._render_state
    assert _places(gui)[1].center[0] - at == pytest.approx(5 * tw / img_w, abs=1.5)
    assert panel.vars["move"][0].get() == "5.00"
    panel.vars["size"][1].set("zero")
    panel.entries["size"][1].event_generate("<FocusOut>")
    assert panel.vars["size"][1].get() == "100.00"


def test_crosshair_with_a_key_wheel_and_escape(gui, monkeypatch):  # noqa: F811
    lid = _add(gui)
    _enter(gui, lid)
    view = gui.views["xy"]
    x, y = gui.xy_of("xy", 3, 4)
    view._canvas.event_generate("<ButtonPress-1>", x=x, y=y, state=0x4)  # Control held
    view._canvas.event_generate("<ButtonRelease-1>", x=x, y=y, state=0x4)
    gui.root.update()
    assert gui.idx()[:2] == (4, 3) and gui.ctrl.layer_transform(lid) is None
    z = gui.idx()[2]
    view._canvas.event_generate("<Button-4>", x=x, y=y)
    gui.root.update()
    assert gui.idx()[2] != z
    asked = []
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: asked.append(a) or False)
    gui.ctrl.on_viewer_registration_numbers("move", (2, 0, 0))
    gui.key("<Escape>")
    assert asked and gui.ctrl.registration_layer() == lid
    gui.key("<Control-z>")
    assert gui.ctrl.layer_transform(lid) is None
    asked.clear()
    gui.key("<Escape>")  # no changes: leaves without a question
    assert not asked and gui.ctrl.registration_layer() is None


def test_paint_and_roi_are_off_in_the_mode(gui):  # noqa: F811
    lid = _add(gui)
    gui.roi("square")
    _enter(gui, lid)
    assert gui.box.mode == "crosshair"
    assert not any(v._click_enabled for v in gui.views.values())
    gui.ctrl.apply_registration()
    gui.root.update()
    assert all(v._click_enabled for v in gui.views.values())


def test_dragging_draws_only_the_slices_and_release_draws_all(gui, monkeypatch):  # noqa: F811
    lid = _add(gui)
    _enter(gui, lid)
    pushed, listed = [], []
    monkeypatch.setattr(gui.ctrl, "_push_3d", lambda *a, **k: pushed.append(1))
    monkeypatch.setattr(gui.layers, "refresh", lambda *a, **k: listed.append(1))
    before = np.array(ImageTk.getimage(gui.views["xy"]._tk_img))
    matrix = np.eye(4)
    matrix[0, 3] = 5.0
    gui.ctrl.registration_drag_begin()
    gui.ctrl.registration_drag(matrix)
    assert not pushed and not listed
    assert not np.array_equal(np.array(ImageTk.getimage(gui.views["xy"]._tk_img)), before)  # the picture follows
    gui.ctrl.registration_drag_end(matrix)
    assert pushed and listed


def test_applied_transform_shows_in_every_view(gui):  # noqa: F811
    ctrl = gui.ctrl
    lid = _add(gui)
    ctrl.on_viewer_jump(16, 14, 3)
    moved = np.eye(4)
    moved[0, 3] = 8.0
    _enter(gui, lid)
    ctrl.set_layer_transform(lid, moved)
    ctrl.apply_registration()
    want = np.arange(18, 30)
    for layout in ("1x3", "single", "2x2"):
        ctrl.set_viewport_layout(layout=layout)
        gui.root.update()
        alpha = gui.views["xy"]._last_layers[0][1]
        assert np.array_equal(np.flatnonzero(alpha.any(axis=0)), want)
    tile = ctrl.viewer_mosaic_tiles("z", [3])[0]
    assert np.array_equal(np.flatnonzero(tile["layers"][0][1].any(axis=0)), want)
    frame = np.asarray(ctrl.viewer_movie_plane("xy")).astype(int)

    def screenshot():
        return np.asarray(gui.views["xy"].snapshot_image(crosshair=False, title=False).convert("RGB")).astype(int)

    saved = screenshot()
    ctrl.set_layer_transform(lid, None)
    gui.root.update()
    assert not np.array_equal(saved, screenshot())
    assert not np.array_equal(frame, np.asarray(ctrl.viewer_movie_plane("xy")).astype(int))


@pytest.mark.parametrize("kind,borders", [("label", False), ("label", True), ("image", False)])
def test_the_picture_of_a_drag_is_the_picture_after_it(gui, kind, borders):  # noqa: F811
    ctrl = gui.ctrl
    if kind == "label":
        lid = _add(gui)
        ctrl.on_viewer_label_style(lid, borders=borders)
    else:
        affine = np.eye(4)
        affine[:3, 3] = (10, 9, 0)
        data = np.arange(12 * 10 * 6, dtype=np.float32).reshape(12, 10, 6)
        lid = ctrl._add_array_layer(data, affine, name="map", kind="image")
    ctrl.on_viewer_jump(16, 14, 3)
    _enter(gui, lid)

    def shown():
        return {p: np.array(ImageTk.getimage(v._tk_img).convert("RGB")).astype(int) for p, v in gui.views.items()}

    matrix = np.eye(4)
    matrix[:3, 3] = (3, -2, 0)  # whole voxels: nearest and linear read the same values
    ctrl.registration_drag_begin()
    ctrl.registration_drag(matrix)
    gui.root.update()
    draft = shown()
    ctrl.registration_drag_end(matrix)
    gui.root.update()
    full = shown()
    for plane in draft:
        assert draft[plane].shape == full[plane].shape
        differs = (np.abs(draft[plane] - full[plane]).max(axis=2) > 2).mean()
        assert differs < 0.01, f"{plane}: {differs:.1%} of the pixels differ"


# ----- the Register... button of the Layers box -----

READY_TIP = "Move, turn and stretch this layer by hand to fit it to the scan"
NO_ROW_TIP = "Select an added image or label layer first"
BUSY_TIP = "registration is on: Apply or Cancel first"
ADD_TIP = "; add an image or label layer with + and select it"


def _register_state(gui):
    return str(gui.layers.register_button.cget("state")), gui.layers.register_tip.text


def _settle(gui):
    for _ in range(3):
        gui.root.update()


def test_register_button_starts_the_mode_for_the_selected_layer(gui):  # noqa: F811
    lid = _add(gui)
    _select(gui, lid)
    button = gui.layers.register_button
    assert button.cget("text") == "Register..." and not str(button.cget("image"))
    button.event_generate("<Enter>")
    tip = gui.layers.register_tip.text
    assert all(word in tip for word in ("circle", "move", "turn", "stretch", "Shift", "Ctrl+click"))
    button.invoke()
    _settle(gui)
    assert gui.ctrl.registration_layer() == lid and _panel(gui).winfo_ismapped()


def test_register_button_state_and_tip_follow_the_row(gui):  # noqa: F811
    ctrl, box = gui.ctrl, gui.layers
    base = ctrl._layers.ids()[0]
    assert box.selected_layer is None and _register_state(gui) == ("disabled", NO_ROW_TIP)
    label, image = _add(gui), _add_image(gui)
    _install_underlay(gui)
    box.refresh()
    for layer_id in (label, image):
        _select(gui, layer_id)
        assert _register_state(gui) == ("normal", READY_TIP)
        assert str(box.build_layer_menu(layer_id).entrycget(0, "state")) == "normal"
    for layer_id, why in ((base, "the scan stays where it is"), (UNDERLAY_ROW_ID, "the underlay stays where it is")):
        _select(gui, layer_id)
        assert _register_state(gui) == ("disabled", why + ADD_TIP)
        at = 2 if layer_id == UNDERLAY_ROW_ID else 0  # after "Remove underlay" and a separator
        assert str(box.build_layer_menu(layer_id).entrycget(at, "state")) == "disabled"


@pytest.mark.parametrize("leave", ("apply_registration", "cancel_registration"))
def test_register_button_is_off_while_a_registration_is_on(gui, leave):  # noqa: F811
    lid = _add(gui)
    _select(gui, lid)
    _enter(gui, lid)
    gui.layers.register_button.event_generate("<Enter>")
    assert _register_state(gui) == ("disabled", BUSY_TIP)
    assert str(gui.layers.build_layer_menu(lid).entrycget(0, "state")) == "disabled"
    _select(gui, gui.ctrl._layers.ids()[0])
    assert _register_state(gui) == ("disabled", BUSY_TIP)
    _select(gui, lid)
    getattr(gui.ctrl, leave)()
    _settle(gui)
    assert _register_state(gui) == ("normal", READY_TIP)


def test_a_registration_on_is_the_reason_for_every_row(gui):  # noqa: F811
    base = gui.ctrl._layers.ids()[0]
    lid = _add(gui)
    _install_underlay(gui)
    gui.layers.refresh()
    _select(gui, lid)
    _enter(gui, lid)
    label = f"Register to the scan... ({BUSY_TIP})"
    for layer_id in (base, UNDERLAY_ROW_ID, lid):  # the first two are refused on their own as well
        _select(gui, layer_id)
        assert gui.layers.selected_layer == layer_id
        assert _register_state(gui) == ("disabled", BUSY_TIP)
        menu = gui.layers.build_layer_menu(layer_id)
        at = 2 if layer_id == UNDERLAY_ROW_ID else 0  # after "Remove underlay" and a separator
        assert (menu.entrycget(at, "label"), str(menu.entrycget(at, "state"))) == (label, "disabled")


def test_register_button_follows_a_removed_layer_and_another_scan(gui):  # noqa: F811
    lid = _add(gui)
    _select(gui, lid)
    gui.ctrl._remove_layer(lid)
    _settle(gui)
    assert _register_state(gui) == ("disabled", NO_ROW_TIP)
    lid = _add(gui)
    _select(gui, lid)
    _enter(gui, lid)
    gui.ctrl.state.dataset.selected_scan_id = 2  # another scan ends the mode at the next drawing
    gui.ctrl._render_viewer_views()
    _settle(gui)
    assert gui.ctrl.registration_layer() is None
    assert _register_state(gui) == ("normal", READY_TIP)


def test_register_button_is_off_without_the_registration_functions(gui):  # noqa: F811
    box = LayersBox(gui.root, callbacks=SimpleNamespace(
        viewer_layer_rows=gui.ctrl.viewer_layer_rows, viewer_selected_layer=lambda: None))
    box.refresh()
    box.select_row(gui.ctrl._layers.ids()[0])
    assert str(box.register_button.cget("state")) == "disabled" and box.register_tip.text == "not available"
    box.destroy()


def test_button_row_is_whole_in_the_narrowest_panel(sized_gui):  # noqa: F811
    gui = sized_gui
    _select(gui, _add_label(gui))
    panel = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    panel.set_panel_width(MIN_PANEL_WIDTH, save=False)
    _settle(gui)
    assert panel.winfo_width() == MIN_PANEL_WIDTH
    box = gui.layers
    row = (box.register_button, box.new_button, box.up_button, box.down_button, box.delete_button)
    parent = box.register_button.master
    right = 0
    for button in row:
        assert button.winfo_ismapped()
        assert button.winfo_width() >= button.winfo_reqwidth(), button.cget("text")
        assert button.winfo_x() >= right, button.cget("text")
        right = button.winfo_x() + button.winfo_width()
    assert right <= parent.winfo_width()
    assert parent.winfo_rootx() + right <= panel.winfo_rootx() + panel.winfo_width()


def test_icon_buttons_are_narrower_only_where_the_row_is_short(gui):  # noqa: F811
    box = gui.layers
    _settle(gui)
    icons = (box.new_button, box.up_button, box.down_button, box.delete_button)

    def widths():  # no update: the request follows at once, and no <Configure> puts the real width back
        return [b.winfo_reqwidth() for b in icons]

    box._fit_button_row(2000)
    usual = widths()
    box._fit_button_row(10)
    assert all(str(b.cget("style")) == "LayerIcon.TButton" for b in icons)
    gain = [wide - narrow for narrow, wide in zip(widths(), usual)]
    assert min(gain) >= 0
    if gui.root.tk.call("tk", "windowingsystem") == "x11":  # the other themes have little padding to give
        assert min(gain) > 0
    box._fit_button_row(2000)
    assert all(str(b.cget("style")) == "TButton" for b in icons) and widths() == usual
