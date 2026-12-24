"""The ROI tool on mosaic tiles, End beside Start and the Order of the slices (WI-0720, E1 to E11).

The pure tests run anywhere; the GUI tests use real events on the tiles (Xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import ImageColor

from brkraw_viewer.app.services import look_store
from brkraw_viewer.core.direction_labels import axis_direction_labels
from brkraw_viewer.ui.tabs.viewer import mosaic as mo
from test_mosaic import _setup, _tgen, _tile, _wheel, wait_tiles_settled, wait_views_settled
from test_paint_tool_gui import SHAPE, gui  # noqa: F401  (fixture: window on a 4D phantom)

# ----- the range and the order (no Tk) -----


def test_tile_indices_end_is_included():
    assert mo.tile_indices(100, 20, 5, 60) == list(range(20, 61, 5))
    assert mo.tile_indices(10, 2, 3) == [2, 5, 8]  # no End: up to the last slice
    assert mo.tile_indices(10, 2, 3, 99) == [2, 5, 8]
    assert mo.tile_indices(10, 4, 1, 4) == [4]
    assert len(mo.tile_indices(500, 0, 1, 400)) == mo.MAX_TILES


def test_order_on_a_ras_grid():
    labels = axis_direction_labels(np.eye(4), "subject_ras")[1]
    assert mo.order_choices(labels) == ("P to A", "A to P")
    assert not mo.order_reversed(None, labels)  # the first start: low index first
    assert not mo.order_reversed("+", labels) and mo.order_reversed("-", labels)


def test_order_on_a_grid_whose_index_runs_from_a_to_p():
    aff = np.diag([1.0, -1.0, 1.0, 1.0])
    labels = axis_direction_labels(aff, "subject_ras")[1]
    assert labels == ("A", "P")
    assert mo.order_choices(labels) == ("P to A", "A to P")
    assert not mo.order_reversed(None, labels)  # still low index first: A to P here
    assert mo.order_direction(None, labels) == "-"
    assert not mo.order_reversed("-", labels) and mo.order_reversed("+", labels)


def test_order_names_of_the_other_axes_and_without_an_affine():
    aff = np.eye(4)
    assert mo.order_choices(axis_direction_labels(aff, "subject_ras")[2]) == ("I to S", "S to I")
    assert mo.order_choices(axis_direction_labels(aff, "subject_ras")[0]) == ("L to R", "R to L")
    assert mo.order_choices(axis_direction_labels(aff, "scanner")[1]) == ("y- to y+", "y+ to y-")
    assert mo.order_choices(None) == ("low to high", "high to low")
    assert not mo.order_reversed("+", None) and mo.order_reversed("-", None)


def test_saved_order_loads_and_older_looks_are_unchanged():
    look = look_store.default_look()
    assert look_store.sanitize(look) == look
    look["mosaic_order"]["Coronal"] = "-"
    assert look_store.sanitize(look)["mosaic_order"] == {"Axial": None, "Coronal": "-", "Sagittal": None}
    assert look_store.sanitize({"mosaic_order": {"Axial": "up"}})["mosaic_order"] == {}
    old = {k: v for k, v in look_store.default_look().items() if k != "mosaic_order"}
    assert "mosaic_order" not in look_store.sanitize(old)


# ----- GUI -----


def _roi_on(gui):
    right = _setup(gui)
    gui.roi("square")
    assert wait_tiles_settled(gui, right)
    return right


def _drag(gui, tile, start, end, release=True):
    _tgen(gui, tile, "<ButtonPress-1>", *start)
    _tgen(gui, tile, "<B1-Motion>", *end, state=0x100)
    if release:
        _tgen(gui, tile, "<ButtonRelease-1>", *end)


def _same(a, b):
    return all(a[k] == b[k] for k in ("shape", "geometry", "axis", "index", "n_mask", "thickness"))


def test_roi_on_a_tile_equals_the_slice_view(gui):
    right = _roi_on(gui)
    index = right._mosaic.shown[3][0]
    _drag(gui, _tile(right, 3), (5, 4), (12, 14))
    assert gui.idx()[2] == index  # the press selected the tile's slice
    (made,) = gui.ctrl.rois()
    assert made["axis"] == 2 and made["index"] == index
    answer = gui.ctrl.roi_timecourse(wait=True, timeout=5)
    assert answer["n_mask"] == made["n_mask"]
    assert gui.box.mode == "selection"  # the tool stays on
    gui.ctrl.clear_roi()
    right._layout.set_layout("2x2")
    assert wait_views_settled(gui)
    assert gui.idx()[2] == index
    gui.stroke((5, 4), (12, 14))
    (ref,) = gui.ctrl.rois()
    assert _same(made, ref)
    again = gui.ctrl.roi_timecourse(wait=True, timeout=5)
    assert again["n_mask"] == answer["n_mask"]
    assert np.allclose(answer["values"], again["values"])


def test_roi_on_a_zoomed_tile(gui):
    right = _roi_on(gui)
    _wheel(gui, _tile(right, 3), 10, 12, 120)
    assert gui.ctrl.state.viewer.zoom > 1.0
    index = right._mosaic.shown[3][0]
    _drag(gui, _tile(right, 3), (10, 12), (12, 14))
    (made,) = gui.ctrl.rois()
    gui.ctrl.clear_roi()
    right._layout.set_layout("2x2")
    assert wait_views_settled(gui)
    gui.stroke((10, 12), (12, 14))
    (ref,) = gui.ctrl.rois()
    assert made["index"] == index and _same(made, ref)


def test_preview_click_redraw_new_and_three_slices(gui):
    right = _roi_on(gui)
    tile, other = _tile(right, 2), _tile(right, 3)
    _tgen(gui, tile, "<ButtonPress-1>", 5, 5)
    _tgen(gui, tile, "<ButtonRelease-1>", 5, 5)
    assert gui.ctrl.rois() == []  # a click leaves nothing
    _drag(gui, tile, (4, 4), (10, 10), release=False)
    assert tile._preview_shape is not None
    assert other._preview_shape is None and all(v._preview_shape is None for v in gui.views.values())
    _tgen(gui, tile, "<ButtonRelease-1>", 10, 10)
    assert tile._preview_shape is None and len(gui.ctrl.rois()) == 1
    _drag(gui, tile, (2, 2), (6, 6))  # the selected ROI is redrawn
    assert [r["id"] for r in gui.ctrl.rois()] == ["R1"]
    gui.ctrl.on_viewer_roi_select(None)
    gui.ctrl.on_viewer_roi_thickness(True)
    _drag(gui, other, (4, 4), (10, 10))
    rois = gui.ctrl.rois()
    assert [r["id"] for r in rois] == ["R1", "R2"] and rois[1]["thickness"] == 3


def test_drag_stays_on_its_tile_and_is_dropped(gui):
    right = _roi_on(gui)
    tile = _tile(right, 1)
    index = right._mosaic.shown[1][0]
    _drag(gui, tile, (4, 4), (8, 8), release=False)
    tile._canvas.event_generate("<B1-Motion>", x=tile.winfo_width() + 40, y=10, state=0x100)
    gui.root.update()
    assert right._roi_drag.dragging
    _tgen(gui, tile, "<B1-Motion>", 10, 10, state=0x100)  # back on the tile it goes on
    _tgen(gui, tile, "<ButtonRelease-1>", 10, 10)
    (made,) = gui.ctrl.rois()
    assert made["index"] == index
    gui.ctrl.clear_roi()

    controls = right._mosaic_controls

    def change(var, value):
        var.set(value)
        controls._edited()

    def orientation():
        controls.orientation_var.set("Coronal")
        controls._orientation_changed()

    def order():
        controls.order_var.set(controls.order_box.cget("values")[1])
        controls._order_chosen()

    actions = [
        lambda: _tile(right, 1)._canvas.event_generate("<Escape>"),
        lambda: gui.box.set_tool("crosshair"),
        lambda: change(controls.start_var, 1),
        lambda: change(controls.end_var, 4),
        lambda: change(controls.step_var, 2),
        lambda: change(controls.columns_var, 1),
        order,
        orientation,
        lambda: right._layout.set_layout("2x2"),
    ]
    for action in actions:
        gui.roi("square")
        assert wait_tiles_settled(gui, right)
        tile = _tile(right, 1)
        _drag(gui, tile, (2, 2), (4, 4), release=False)
        assert right._roi_drag.dragging
        tile._canvas.focus_force()
        gui.root.update()
        action()
        gui.root.update()
        assert not right._roi_drag.dragging and tile._preview_shape is None
        tile._canvas.event_generate("<ButtonRelease-1>", x=20, y=20)
        gui.root.update()
        assert gui.ctrl.rois() == []


def _outlined(right):
    return {i: [o[6] for o in t.roi_outlines()] for i, t in right._mosaic.shown if t.roi_outlines()}


def test_tiles_show_the_rois_of_their_slice_and_the_png_has_them(gui, tmp_path, monkeypatch):
    right = _roi_on(gui)
    index = right._mosaic.shown[2][0]
    _drag(gui, _tile(right, 2), (4, 4), (12, 12))
    assert _outlined(right) == {index: ["R1"]}
    color = gui.ctrl.rois()[0]["color"]
    assert _tile(right, 2).roi_outlines()[0][5] == color
    gui.ctrl.on_viewer_roi_thickness(True)
    gui.root.update()
    assert _outlined(right) == {i: ["R1"] for i in (index - 1, index, index + 1)}
    pic = np.asarray(right._mosaic.snapshot_image())
    assert (pic == np.array(ImageColor.getrgb(color))).all(axis=2).any()
    # the wheel moves the selected slice; the tiles keep their own ROIs
    _wheel(gui, _tile(right, 0), 5, 5, -120, shift=False)
    assert sorted(_outlined(right)) == [index - 1, index, index + 1]
    gui.ctrl.clear_roi()
    gui.root.update()
    assert _outlined(right) == {}


def test_end_beside_start(gui):
    right = _setup(gui)
    controls, view = right._mosaic_controls, right._mosaic
    n = SHAPE[2]
    assert controls.end == n - 1 and controls.end_var.get() == n - 1

    def edit(var, value):
        var.set(value)
        controls._edited()
        gui.root.update()

    edit(controls.end_var, 3)
    assert [i for i, _t in view.shown] == [0, 1, 2, 3]
    assert controls.settings()[2] == mo.defaults_for(4)[2]  # the default Columns follow the range
    edit(controls.start_var, 5)  # Start wins: End moves
    assert controls.settings()[0] == controls.end == 5
    edit(controls.end_var, 2)  # End wins: Start moves
    assert controls.settings()[0] == controls.end == 2
    edit(controls.start_var, 0)
    # other volumes: the extent is set by hand, so no redraw may set the phantom's extent again
    refresh, controls._on_change = controls._on_change, lambda: None

    def type_in(var, value):
        var.set(value)
        controls._edited()

    controls.set_extent(100)
    assert controls.end == 2  # a chosen End is kept
    type_in(controls.end_var, 99)
    controls.set_extent(40)
    assert controls.end == 39  # left at the last slice: stays the last slice
    controls.set_extent(200)
    assert controls.end == 199
    type_in(controls.step_var, 1)
    type_in(controls.end_var, 150)
    assert controls._cap_group.winfo_manager() == "pack" and len(controls.indices()) == mo.MAX_TILES
    type_in(controls.end_var, 10)
    assert controls._cap_group.winfo_manager() == ""
    controls._on_change = refresh
    controls.orientation_var.set("Coronal")
    controls._orientation_changed()
    gui.root.update()
    assert controls.settings()[0] == 0 and controls.end == SHAPE[1] - 1


def test_order_turns_the_tiles_round(gui, monkeypatch):
    right = _setup(gui)
    controls, view = right._mosaic_controls, right._mosaic
    values = list(controls.order_box.cget("values"))
    labels = gui.ctrl.viewer_axis_directions()[2]
    assert values == list(mo.order_choices(labels)) and controls.order_var.get() == values[0]
    before = [i for i, _t in view.shown]

    def choose(k):
        controls.order_var.set(controls.order_box.cget("values")[k])
        controls.order_box.event_generate("<<ComboboxSelected>>")
        gui.root.update()
        assert wait_tiles_settled(gui, right)

    choose(1)
    assert [i for i, _t in view.shown] == before[::-1]
    assert [t._last_title for _i, t in view.shown] == [str(i) for i in before[::-1]]
    gui.mode("off")
    _tgen(gui, _tile(right, 0), "<ButtonPress-1>", 5, 5)
    _tgen(gui, _tile(right, 0), "<ButtonRelease-1>", 5, 5)
    assert gui.idx()[2] == before[-1]  # the click acts on the slice the tile shows
    # per orientation
    controls.orientation_var.set("Coronal")
    controls._orientation_changed()
    gui.root.update()
    assert controls.order_var.get() == controls.order_box.cget("values")[0]
    controls.orientation_var.set("Axial")
    controls._orientation_changed()
    gui.root.update()
    assert controls.order_var.get() == values[1]
    # kept as a direction: on a scan whose index runs the other way the same text stays, the index turns
    chosen = controls.order_var.get()
    flipped = axis_direction_labels(np.diag([1.0, 1.0, -1.0, 1.0]), gui.ctrl._display_grid().space)
    monkeypatch.setattr(gui.ctrl, "viewer_axis_directions", lambda: flipped)
    right._refresh_mosaic()
    gui.root.update()
    assert controls.order_var.get() == chosen
    assert [i for i, _t in view.shown] == before


def test_order_is_part_of_the_saved_look(gui):
    right = _setup(gui)
    controls = right._mosaic_controls
    assert gui.ctrl.capture_look()["mosaic_order"] == {"Axial": None, "Coronal": None, "Sagittal": None}
    controls.order_var.set(controls.order_box.cget("values")[1])
    controls._order_chosen()
    saved = gui.ctrl.capture_look()
    assert saved["mosaic_order"]["Axial"] == "-"
    gui.ctrl.reset_viewer_look()
    assert right.mosaic_order()["Axial"] is None
    gui.ctrl.apply_look(saved)
    gui.root.update()
    assert right.mosaic_order()["Axial"] == "-"
    gui.ctrl.apply_look({k: v for k, v in saved.items() if k != "mosaic_order"})  # a look of 0.6.0b4
    assert right.mosaic_order()["Axial"] == "-"


@pytest.mark.parametrize("smallest", [False, True])
def test_the_mosaic_row_is_not_cut(gui, smallest):
    right = _setup(gui)
    controls = right._mosaic_controls
    width, height = gui.root.minsize() if smallest else (1440, 940)
    gui.root.geometry(f"{width}x{height}")
    gui.root.update()
    assert wait_tiles_settled(gui, right)
    bar = controls.master
    edge = bar.winfo_rootx() + bar.winfo_width()
    toggles = right._layout.toggles
    widgets = [controls.orientation_box, controls.order_box, *controls.spins.values()]
    for widget in widgets:
        assert widget.winfo_ismapped() and widget.winfo_width() >= widget.winfo_reqwidth()
        assert widget.winfo_rootx() + widget.winfo_width() <= min(edge, toggles.winfo_rootx())
