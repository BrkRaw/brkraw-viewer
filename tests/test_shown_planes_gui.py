"""Only what the layout shows is made: slice planes, mosaic tiles and the brightness range per frame.

Needs a display and ``BRKRAW_VIEWER_SMOKE=1``.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import ImageTk

import brkraw_viewer.app.controller.viewer as viewer_module
from brkraw_viewer.app.controller.overlays_api import plane_shape
from brkraw_viewer.app.workers import convert_worker
from test_mosaic_underlay_gui import SCAN, _affine, _scan, _settle, _show, _underlay
from test_paint_tool_gui import N, PHANTOM, _Scan, gui  # noqa: F401  (fixture: window on a 4D phantom)

PLANES = ("xy", "xz", "zy")
AXIS = {"xy": "z", "xz": "y", "zy": "x"}  # a single view is named by its slice axis
RED = (255, 0, 0)


def _layout(gui, layout, single=None):  # noqa: F811
    gui.ctrl.set_viewport_layout(layout=layout, single_view=single)
    _settle(gui)


def _move(gui, axis, value):  # noqa: F811
    gui.ctrl.on_viewer_axis_change(axis, value)
    _settle(gui)


def _scene(gui, under):  # noqa: F811
    """A scan, with or without an underlay, one added layer and an extension overlay on every plane."""
    _show(gui, _scan())
    if under:
        _underlay(gui, _scan()[::-1].copy(), _affine((1.0, 1.0, 1.0)))
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    ctrl._add_array_layer((_scan() % 13.0).astype(np.float32), grid.affine, name="added", alpha=0.5)
    for plane in PLANES:
        rgba = np.zeros(plane_shape(grid.shape, plane) + (4,), np.uint8)
        rgba[2:6, 2:6] = (255, 0, 0, 255)
        ctrl.overlays_api.set_rgba("test", plane, rgba)
    _settle(gui)


def _counted(gui, monkeypatch):  # noqa: F811
    """What a move makes: the planes drawn, sampled of layers, asked of extensions and of the underlay."""
    made: dict = {"drawn": [], "layers": [], "overlays": [], "under": 0}
    for plane, view in gui.views.items():
        real = view._screen_picture

        def picture(*args, _plane=plane, _real=real):
            made["drawn"].append(_plane)
            return _real(*args)

        monkeypatch.setattr(view, "_screen_picture", picture)
    ctrl = gui.ctrl
    layer_planes, overlay_planes = ctrl._layer_planes, ctrl.overlays_api.planes
    under_plane = ctrl._styled_underlay_plane

    def layers(*args, **kwargs):
        out = layer_planes(*args, **kwargs)
        made["layers"] += [p for p, v in out.items() if v]
        return out

    def overlays(*args, **kwargs):
        out = overlay_planes(*args, **kwargs)
        made["overlays"] += [p for p, v in out.items() if v]
        return out

    def underlay(*args, **kwargs):
        made["under"] += 1
        return under_plane(*args, **kwargs)

    monkeypatch.setattr(ctrl, "_layer_planes", layers)
    monkeypatch.setattr(ctrl.overlays_api, "planes", overlays)
    monkeypatch.setattr(ctrl, "_styled_underlay_plane", underlay)
    return made


@pytest.mark.parametrize("under", [False, True], ids=["scan", "underlay"])
@pytest.mark.parametrize("layout, single, planes", [
    ("single", "z", ("xy",)), ("single", "y", ("xz",)), ("1x3", None, PLANES), ("mosaic", None, ()),
])
def test_a_move_makes_only_the_planes_of_the_layout(gui, monkeypatch, under, layout, single, planes):  # noqa: F811
    _scene(gui, under)
    _layout(gui, layout, single)
    made = _counted(gui, monkeypatch)
    _move(gui, "x", 11)
    assert sorted(made["drawn"]) == sorted(planes)
    if layout == "mosaic":
        return  # the tiles are sampled, one plane each (test_a_mosaic_move_draws_only_the_tiles_that_change)
    assert sorted(made["layers"]) == sorted(planes)
    # over an underlay an overlay shows on the slice it was set for only: the move along x leaves the zy one
    assert set(made["overlays"]) == set(planes) - ({"zy"} if under else set())
    assert made["under"] == (len(planes) if under else 0)


def _pictures(gui):  # noqa: F811
    layout = gui.right.viewport_layout()
    if layout.layout == "mosaic":
        return [np.asarray(gui.right._mosaic.snapshot_image())]
    planes = [p for p in PLANES if layout.layout != "single" or AXIS[p] == layout.single]
    return [np.asarray(ImageTk.getimage(gui.views[p]._tk_img)).copy() for p in planes]


@pytest.mark.parametrize("under", [False, True], ids=["scan", "underlay"])
@pytest.mark.parametrize("layout, single", [
    ("1x3", None), ("2x2", None), ("single", "y"), ("single", "x"), ("mosaic", None),
])
def test_another_layout_shows_the_present_position(gui, under, layout, single):  # noqa: F811
    _scene(gui, under)
    moves = (("x", 5), ("y", 7), ("z", 11))
    back = (("x", SCAN[0] // 2), ("y", SCAN[1] // 2), ("z", SCAN[2] // 2))
    _layout(gui, layout, single)
    for axis, value in moves:
        _move(gui, axis, value)
    wanted = _pictures(gui)
    for axis, value in back:
        _move(gui, axis, value)
    _layout(gui, "single", "z")
    for axis, value in moves:
        _move(gui, axis, value)
    _layout(gui, layout, single)
    got = _pictures(gui)
    assert len(got) == len(wanted)
    for now, want in zip(got, wanted):
        np.testing.assert_array_equal(now, want)


def test_an_overlay_appears_with_its_plane_and_a_movie_gets_every_plane(gui, monkeypatch):  # noqa: F811
    _show(gui, _scan())
    _layout(gui, "single", "z")
    made = _counted(gui, monkeypatch)
    grid = gui.ctrl._display_grid()
    rgba = np.zeros(plane_shape(grid.shape, "xz") + (4,), np.uint8)
    rgba[...] = (255, 0, 0, 255)
    gui.ctrl.overlays_api.set_rgba("test", "xz", rgba)
    _settle(gui)
    assert made["overlays"] == [] and "xz" not in made["drawn"]
    assert gui.views["xz"]._tk_img is None  # no older picture waits there
    movie = gui.ctrl.viewer_movie_plane("xz")
    assert movie is not None and (np.asarray(movie)[..., :3] == RED).all(axis=-1).any()
    _layout(gui, "single", "y")
    picture = np.asarray(ImageTk.getimage(gui.views["xz"]._tk_img).convert("RGB"))
    assert (picture == RED).all(axis=-1).mean() > 0.5


def test_a_mosaic_move_draws_only_the_tiles_that_change(gui, monkeypatch):  # noqa: F811
    _show(gui, _scan())
    gui.ctrl.state.viewer.show_crosshair = True
    _layout(gui, "mosaic")
    shown = [int(index) for index, _tile in gui.right._mosaic.shown]
    _move(gui, "z", shown[0])
    drawn: list = []
    for index, tile in gui.right._mosaic.shown:
        real = tile._render_now

        def render(_index=int(index), _real=real):
            drawn.append(_index)
            _real()

        monkeypatch.setattr(tile, "_render_now", render)
    _move(gui, "x", 3)  # the crosshair moves within the selected slice
    assert drawn == [shown[0]]
    drawn.clear()
    _move(gui, "z", shown[1])  # the selection goes to the next tile
    assert sorted(drawn) == sorted(shown[:2])
    drawn.clear()
    gui.ctrl.state.viewer.show_crosshair = False
    gui.ctrl._render_viewer_views()
    _settle(gui)
    assert drawn == [shown[1]]
    drawn.clear()
    _move(gui, "x", 4)
    assert drawn == []


def test_the_brightness_range_is_computed_once_per_frame(gui, monkeypatch):  # noqa: F811
    ctrl = gui.ctrl
    _show(gui, _scan())
    calls: list = []
    real = viewer_module.data_range
    monkeypatch.setattr(viewer_module, "data_range", lambda frame: calls.append(1) or real(frame))

    def render():
        calls.clear()
        ctrl._render_viewer_views()
        _settle(gui)
        return len(calls)

    frames = np.stack([_scan(), 2.0 * _scan()], axis=3)
    ctrl._viewer_volume = frames  # another volume: a scan, reconstruction or slice pack arrives so
    ctrl._viewer_frames = 2
    assert render() == 1 and ctrl._window_span == real(frames[..., 0])
    for value in (3, 4, 5):
        calls.clear()
        _move(gui, "z", value)
        assert calls == []
    ctrl.state.viewer.frame_index = 1
    assert render() == 1 and ctrl._window_span == real(frames[..., 1])
    ctrl.state.viewer.frame_index = 0
    assert render() == 0 and ctrl._window_span == real(frames[..., 0])
    ctrl._viewer_volume = frames * 3.0
    assert render() == 1 and ctrl._window_span == real(frames[..., 0] * 3.0)
    ctrl._viewer_volume[0, 0, 0, 0] = 1.0e6  # edited in place, and said so
    ctrl._tiles_changed(ctrl._layers.base.id)
    assert render() == 1 and ctrl._window_span[1] == 1.0e6
    _layout(gui, "mosaic")
    ctrl._viewer_volume = frames * 5.0
    assert render() == 1  # once for the views and the tiles together
    calls.clear()
    _move(gui, "x", 2)
    assert calls == []


def _rest(gui):  # noqa: F811
    """Let a panel that unfolds or a layout hold finish its refit."""
    gui.pump(lambda: False, limit=0.4)
    _settle(gui)


def _used(gui, layer_id, shown):  # noqa: F811
    """One run of events: moves with their value display, an ROI drawn on the axial view, a registration."""
    ctrl = gui.ctrl
    for axis, value in (("x", 16), ("y", 14), ("z", 3)):
        _move(gui, axis, value)
    out: dict = {"values": []}
    for axis, value in (("x", 11), ("y", 7), ("z", 2)):
        _move(gui, axis, value)
        out["values"].append(shown[-1])

    gui.roi("Square")
    gui.press(5.25, 4.25)  # off the voxel centers: a screen pixel more or less does not change the mask
    gui.motion(12.25, 14.25)
    gui.release(12.25, 14.25)
    assert gui.pump(lambda: ctrl.roi_timecourse() is not None, limit=10.0)
    _rest(gui)
    roi_id = ctrl._active_roi_id
    roi = ctrl._rois[roi_id]
    answer = ctrl.roi_timecourse()
    out["roi"] = (roi["axis"], roi["index"], int(roi["n"]))  # its voxels ("n_mask" in rois())
    out["mask"] = np.array(roi["mask"], copy=True)
    out["timecourse"] = np.array(answer["values"], dtype=float)
    ctrl.on_viewer_roi_delete(roi_id)
    gui.mode("off")
    _rest(gui)

    ctrl.enter_registration(layer_id)
    _rest(gui)
    state = ctrl.registration_state()
    out["registration"] = repr({key: value for key, value in state.items() if key != "steps"})
    out["pictures"] = [np.asarray(ImageTk.getimage(gui.views[p]._tk_img)).copy() for p in PLANES]
    ctrl.cancel_registration()
    _rest(gui)
    return out


@pytest.mark.parametrize("under", [False, True], ids=["scan", "underlay"])
def test_values_roi_and_registration_in_single_view_are_those_of_1x3(gui, monkeypatch, under):  # noqa: F811
    ctrl = gui.ctrl
    if under:
        _underlay(gui, PHANTOM[::-1, :, :, 0].copy(), _affine((1.0, 1.0, 1.0)))
    grid = ctrl._display_grid()
    added = (PHANTOM[..., 0] % 13.0).astype(np.float32)
    layer_id = ctrl._add_array_layer(added, grid.affine, name="added", alpha=0.5)
    shown: list = []
    real = ctrl._view.set_viewer_value_display

    def display(value_text, *, plot_enabled):
        shown.append((value_text, plot_enabled))
        real(value_text, plot_enabled=plot_enabled)

    monkeypatch.setattr(ctrl._view, "set_viewer_value_display", display)
    _layout(gui, "1x3")
    wanted = _used(gui, layer_id, shown)
    _layout(gui, "single", "z")
    got = _used(gui, layer_id, shown)
    assert gui.right.viewport_layout().layout == "single"
    assert wanted["roi"][2] > 0 and len(wanted["timecourse"]) == N
    assert got["values"] == wanted["values"]
    assert got["roi"] == wanted["roi"]
    np.testing.assert_array_equal(got["mask"], wanted["mask"])
    np.testing.assert_allclose(got["timecourse"], wanted["timecourse"])
    assert got["registration"] == wanted["registration"]
    for now, want in zip(got["pictures"], wanted["pictures"]):
        np.testing.assert_array_equal(now, want)


class _Packs(_Scan):
    """Two recos of two slice packs each; every scan, reco and pack has its own brightness."""

    def __init__(self, sid):
        super().__init__()
        self.sid = sid
        self.image_info = {reco: {"num_cycles": N, "dataobj": None} for reco in (1, 2)}
        self.avail = {reco: self.avail[1] for reco in (1, 2)}

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        start, stop = (0, N) if frames is None else (int(n or N) for n in frames.split(":"))
        return tuple(PHANTOM[..., start:stop] * _factor(self.sid, reco_id, pack) for pack in (0, 1))


def _factor(sid, reco, pack):
    return float(10 * sid + reco) + 0.5 * pack


def test_a_change_through_the_controller_computes_the_range_once(gui, monkeypatch):  # noqa: F811
    ctrl = gui.ctrl
    scans = {sid: _Packs(sid) for sid in (1, 2)}
    monkeypatch.setattr(convert_worker, "_ensure_hook_state", lambda loader, sid, enable_hook: scans[sid])
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda sid: scans[sid])
    monkeypatch.setattr(ctrl.dataset, "reco_entries", lambda sid: [(1, ""), (2, "")])
    calls: list = []
    real = viewer_module.data_range
    monkeypatch.setattr(viewer_module, "data_range", lambda frame: calls.append(1) or real(frame))

    def after(event, factor, frame):
        calls.clear()
        event()
        _settle(gui)
        assert len(calls) == 1
        assert ctrl._window_span == pytest.approx(real(PHANTOM[..., frame] * factor))
        calls.clear()
        for axis, value in (("z", 1), ("z", 4), ("x", 3), ("y", 5)):
            _move(gui, axis, value)
        assert calls == []

    after(lambda: ctrl.action_select_scan(2), _factor(2, 1, 0), 0)
    after(lambda: ctrl.action_select_reco(2), _factor(2, 2, 0), 0)
    after(lambda: ctrl.on_viewer_slicepack_change(1), _factor(2, 2, 1), 0)
    after(lambda: ctrl.on_viewer_frame_change(1, immediate=True), _factor(2, 2, 1), 1)
    after(lambda: ctrl.show_derived(PHANTOM * 100.0, np.eye(4), name="derived"), 100.0, 1)  # another volume
