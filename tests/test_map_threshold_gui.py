"""Threshold, fading and outline of an image layer in a real window: every place that draws a layer.

A layer cut with ``below="hide"`` must give the same picture as a layer whose values under the threshold
are NaN: each place draws both, one visible at a time. Both maps, nearest sampling. The window of
tests/test_paint_tool_gui.py (32 x 28 x 6 voxels). Needs a display and ``BRKRAW_VIEWER_SMOKE=1``.
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from test_layers_box_gui import _add_image, _add_label, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_position import _choose
from test_underlay_overlays_gui import PLANES, SCAN, _drawn, _save_to, _settle, _underlay
from test_window_fits_gui import sized_gui  # noqa: F401  (fixture: the window at font sizes 9, 10 and 13)

GREEN = (0, 255, 0)
STYLE = dict(cmap="red", window=(0.25, 2.0), negative=True, neg_cmap="blues-w", neg_window=(0.25, 2.0),
             interpolation="nearest")


def _data():
    x, y, _z = np.indices(SCAN)
    data = np.where((x + y) % 2, 0.5, -0.5).astype(np.float32)
    data[8:17, 6:15] = 2.0
    data[17:26, 14:22] = -2.0
    return data


def _layers(gui, source=False):  # noqa: F811
    """``(cut, reference)``: the thresholded layer and the NaN one."""
    ctrl = gui.ctrl
    ctrl.state.viewer.show_crosshair = False
    data = _data()
    affine = ctrl._display_grid().affine
    fields = {}
    if source:
        fields["threshold_layer"] = ctrl._add_array_layer(data.copy(), affine, name="t", visible=False)
    cut = ctrl._add_array_layer(data, affine, name="cut", threshold=1.0, below="hide", **STYLE, **fields)
    reference = ctrl._add_array_layer(np.where(np.abs(data) < 1.0, np.nan, data).astype(np.float32), affine,
                                      name="reference", visible=False, **STYLE)
    return cut, reference


def _only(gui, shown, hidden):  # noqa: F811
    gui.ctrl._layers.update(hidden, visible=False)
    gui.ctrl._layers.update(shown, visible=True)
    gui.ctrl._render_viewer_views()
    _settle(gui)


def _green(picture):
    return (np.asarray(picture)[..., :3] == GREEN).all(axis=-1)


def _same_everywhere(gui, cut, reference, grab):  # noqa: F811
    """``grab()`` gives a list of pictures; returns those of the cut layer with its outline."""
    _only(gui, reference, cut)
    want = [np.asarray(p) for p in grab()]
    _only(gui, cut, reference)
    got = [np.asarray(p) for p in grab()]
    assert len(got) == len(want) > 0
    for one, other in zip(got, want):
        np.testing.assert_array_equal(one, other)
    gui.ctrl._layers.update(cut, threshold=None)  # the threshold does something here
    _only(gui, cut, reference)
    assert any(not np.array_equal(np.asarray(p), w) for p, w in zip(grab(), want))
    gui.ctrl._layers.update(cut, threshold=1.0, outline=True, border_color="#00ff00")
    _only(gui, cut, reference)
    lined = [np.asarray(p) for p in grab()]
    assert any(_green(p).any() for p in lined)
    return lined


def _views(gui, planes):  # noqa: F811
    return [gui.views[p].snapshot_image(crosshair=False, title=False).convert("RGB") for p in planes]


@pytest.mark.parametrize("layout, single", [("2x2", None), ("1x3", None), ("single", "xy"), ("single", "xz"),
                                            ("single", "zy")])
@pytest.mark.parametrize("source", [False, True], ids=["own values", "another layer"])
def test_slice_views(gui, layout, single, source):  # noqa: F811
    cut, reference = _layers(gui, source)
    axis = {None: None, "xy": "z", "xz": "y", "zy": "x"}[single]
    gui.ctrl.set_viewport_layout(layout=layout, single_view=axis)
    _settle(gui)
    planes = (single,) if single else PLANES
    lined = _same_everywhere(gui, cut, reference, lambda: _views(gui, planes))
    for picture in lined:  # lines, not filled regions
        assert _green(picture).sum() < picture.shape[0] * picture.shape[1] // 8


def test_screenshot(gui, monkeypatch, tmp_path):  # noqa: F811
    cut, reference = _layers(gui)

    def grab():
        out = []
        for plane in PLANES:
            path = tmp_path / f"{plane}.png"
            _save_to(gui, monkeypatch, path)
            gui.right._on_view_capture(plane, gui.views[plane])
            out.append(Image.open(path).convert("RGB"))
        return out

    _same_everywhere(gui, cut, reference, grab)


def test_mosaic_and_its_screenshot(gui, monkeypatch, tmp_path):  # noqa: F811
    cut, reference = _layers(gui)
    gui.ctrl.set_viewport_layout(layout="mosaic")
    _settle(gui)

    def grab():
        path = tmp_path / "mosaic.png"
        _save_to(gui, monkeypatch, path)
        gui.right._on_mosaic_capture()
        return [gui.right._mosaic.snapshot_image(), Image.open(path).convert("RGB")]

    _same_everywhere(gui, cut, reference, grab)


def test_movie_frames(gui):  # noqa: F811
    cut, reference = _layers(gui)
    ctrl = gui.ctrl

    def native(frame):
        return frame.at_scale(1) if hasattr(frame, "at_scale") else frame

    def grab():
        planes = [native(ctrl.viewer_movie_plane(p)) for p in PLANES]
        return planes + [native(ctrl.viewer_movie_tile(t)) for t in ctrl.viewer_mosaic_tiles("z", list(range(6)))]

    _same_everywhere(gui, cut, reference, grab)


def test_over_an_underlay(gui):  # noqa: F811
    cut, reference = _layers(gui)
    _underlay(gui)
    _same_everywhere(gui, cut, reference, lambda: _views(gui, PLANES))


def test_with_a_layer_transform(gui):  # noqa: F811
    cut, reference = _layers(gui)
    moved = np.eye(4)
    moved[0, 3] = 3.0
    for lid in (cut, reference):
        gui.ctrl._layers.set_transform(lid, moved)
    _same_everywhere(gui, cut, reference, lambda: _views(gui, PLANES))


def test_registration_mode_while_dragged_and_released(gui):  # noqa: F811
    cut, reference = _layers(gui)
    ctrl = gui.ctrl
    moved = np.eye(4)
    moved[0, 3] = 3.0
    pictures = []
    for layer, other in ((reference, cut), (cut, reference)):
        _only(gui, layer, other)
        ctrl.enter_registration(layer)
        _settle(gui)
        ctrl.registration_drag_begin()
        ctrl.registration_drag(moved)
        gui.root.update()
        draft = [_drawn(gui.views[p]).copy() for p in PLANES]
        ctrl.registration_drag_end(moved)
        _settle(gui)
        pictures.append(draft + [_drawn(gui.views[p]).copy() for p in PLANES])
        ctrl.cancel_registration()
        _settle(gui)
    for want, got in zip(*pictures):
        np.testing.assert_array_equal(got, want)


def test_the_cut_layer_follows_its_source_while_the_source_is_dragged(gui):  # noqa: F811
    cut, _reference = _layers(gui, source=True)
    ctrl = gui.ctrl
    source = ctrl._layers.get(cut).threshold_layer
    ctrl._layers.update(source, visible=True, alpha=0.0)
    ctrl._render_viewer_views()
    ctrl.enter_registration(source)
    _settle(gui)
    moved = np.eye(4)
    moved[0, 3] = 4.0
    ctrl.registration_drag_begin()
    ctrl.registration_drag(np.eye(4))  # a draft too: only the place of the source changes
    gui.root.update()
    before = _drawn(gui.views["xy"]).copy()
    ctrl.registration_drag(moved)
    gui.root.update()
    assert not np.array_equal(_drawn(gui.views["xy"]), before)
    ctrl.cancel_registration()


def test_deleting_the_source_says_so_in_the_status_bar(gui):  # noqa: F811
    cut, _reference = _layers(gui, source=True)
    ctrl = gui.ctrl
    ctrl.on_viewer_layer_delete(ctrl._layers.get(cut).threshold_layer)
    _settle(gui)
    assert "Threshold of cut switched off" in gui.win._status_var.get()
    assert ctrl._layers.get(cut).threshold is None


# ----- H6: the Layers box -----


def test_layer_box_line_of_an_image_layer(gui):  # noqa: F811
    ctrl, box = gui.ctrl, gui.layers
    image, label = _add_image(gui), _add_label(gui)
    base = ctrl._layers.ids()[0]
    for other in (base, label):
        _select(gui, other)
        assert not box.threshold_frame.winfo_ismapped()
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Control"].set_expanded(True)
    _select(gui, image)
    _settle(gui)
    layer = ctrl._layers.get(image)
    assert box.threshold_frame.winfo_ismapped() and box.threshold_var.get() == ""
    assert box.below_var.get() == "fade" and not box.outline_var.get()

    box.threshold_var.set("12.5")
    box.threshold_entry.focus_force()
    gui.root.update()
    box.threshold_entry.event_generate("<Return>")
    _settle(gui)
    assert layer.threshold == 12.5
    box.below_var.set("hide")
    box.below_combo.event_generate("<<ComboboxSelected>>")
    box.outline_check.invoke()
    _settle(gui)
    assert layer.below == "hide" and layer.outline

    box.threshold_var.set("-3")
    box.threshold_entry.event_generate("<Return>")
    _settle(gui)
    assert layer.threshold == 12.5 and box.threshold_var.get() == "12.5" and "Threshold" in box.error_var.get()

    box.threshold_var.set("7")  # typed, then another row chosen: it goes to its own layer
    _select(gui, label)
    assert layer.threshold == 7.0
    _select(gui, image)
    assert box.threshold_var.get() == "7"
    box.threshold_var.set("")
    box.threshold_entry.focus_force()
    gui.root.update()
    box.threshold_entry.event_generate("<Return>")
    _settle(gui)
    assert layer.threshold is None


def test_layer_box_line_is_whole_at_every_font_size(sized_gui):  # noqa: F811
    gui = sized_gui
    panel = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    panel.sections["Control"].set_expanded(True)
    _select(gui, _add_image(gui))
    _settle(gui)
    box = gui.layers
    assert box.threshold_frame.winfo_ismapped()
    assert panel._inner.winfo_reqwidth() <= panel._canvas.winfo_width()
    for widget in box.threshold_frame.winfo_children():
        assert widget.winfo_width() >= widget.winfo_reqwidth(), str(widget)


# ----- the slice row of the single view, with the position box in it -----


@pytest.mark.parametrize("mode", ["Scan", "Zero"])
def test_single_view_slider_stays_usable_with_slice_fields_in_mm(sized_gui, mode):  # noqa: F811
    gui = sized_gui
    right = gui.right
    viewport = right.viewport_layout()
    box = right._position_box
    bar = box.master
    scales = {"x": right._x_scale, "y": right._y_scale, "z": right._z_scale}
    top = gui.win.winfo_toplevel()

    def settle():
        for _ in range(8):
            gui.root.update_idletasks()
            gui.root.update()

    _choose(gui, "Scan")
    if mode == "Zero":
        box.button.invoke()
        settle()
        _choose(gui, "Zero")
    assert gui.ctrl.position_mode() == {"Scan": "scanner", "Zero": "zero"}[mode]
    for size in ("1180x800", "1310x900", "1180x800"):
        top.geometry(f"{size}+0+0")
        viewport.set_layout("single")
        for axis, scale in scales.items():
            viewport.set_single(axis)
            settle()
            assert scale.winfo_ismapped() and scale.winfo_width() >= 70, (size, axis, scale.winfo_width())
            parts = [box.combo, box.button, right._axis_entries[axis], right._layout.toggles]
            parts += list(right._picker_buttons.values())
            for part in parts:
                assert part.winfo_ismapped(), (size, axis, str(part))
                assert part.winfo_width() >= part.winfo_reqwidth(), (size, axis, str(part))
                assert part.winfo_rootx() + part.winfo_width() <= bar.winfo_rootx() + bar.winfo_width()

            def places():
                return (scale.winfo_width(), bar.winfo_height(), box.winfo_y(), right._picker.winfo_y())

            before = places()
            for index in (0, int(scale.cget("to")) // 2, int(scale.cget("to"))):
                scale.set(index)
                settle()
                assert places() == before, (size, axis, index)
        viewport.set_layout("2x2")  # the position box is back on the first line
        settle()
        assert int(box.grid_info()["row"]) == 0 and not right._picker.winfo_ismapped()
