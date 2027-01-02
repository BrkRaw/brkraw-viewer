"""The mosaic starts with 16 evenly spaced slices in 4 columns and keeps what the user set (G-0018).

The numbers of the test names are the cases of the requirements; case 1, the table of the default, is in
``test_mosaic.py``. The window tests need a display and ``BRKRAW_VIEWER_SMOKE=1``.
"""
from __future__ import annotations

import json
import logging

import numpy as np
import pytest

from brkraw_viewer.app.services import look_store
from brkraw_viewer.ui.tabs.viewer import mosaic as mo
from test_look_session import home  # noqa: F401  (fixture: the config folder is a temporary one)
from test_mosaic import _setup
from test_mosaic_underlay_gui import _affine, _numbers, _orientation, _scan, _settle, _show, _underlay
from test_paint_tool_gui import _destroy_root, _open_window, _setup_window, gui  # noqa: F401  (window on a 4D phantom)

SCAN = (24, 20, 30)  # slices: 24 sagittal, 20 coronal, 30 axial
AXIAL, CORONAL = (2, 26, 2, 4), (2, 17, 1, 4)  # the defaults
NOTHING = {name: None for name in mo.ORIENTATIONS}


def _open(gui, shape=SCAN):  # noqa: F811
    _show(gui, _scan(shape))
    _setup(gui)
    return gui.right._mosaic_controls


def _set(gui, **values):  # noqa: F811
    """Type the values into their fields, one after the other."""
    controls = gui.right._mosaic_controls
    for key, value in values.items():
        controls.spins[key].delete(0, "end")
        controls.spins[key].insert(0, str(value))
        controls._edited()
        _settle(gui)


def _shown(gui):  # noqa: F811
    return [index for index, _tile in gui.right._mosaic.shown]


def _auto_on(gui):  # noqa: F811
    return str(gui.right._mosaic_controls.auto_button.cget("state")) == "normal"


def _entry(**changes):
    return {"n": 30, "start": 3, "end": 20, "step": 2, "columns": 5, "by_hand": True, **changes}


# ----- 2: only the slice count goes into the default -----


def test_case_2_an_underlay_changes_nothing(gui):  # noqa: F811
    _open(gui)
    for axis, want in (("z", AXIAL), ("y", CORONAL)):
        _orientation(gui, axis)
        assert _numbers(gui) == want and _shown(gui) == list(range(want[0], want[1] + 1, want[2]))
        _underlay(gui, np.ones((48, 40, 240), np.float32), _affine((0.5, 0.5, 0.125)))  # chosen
        assert _numbers(gui) == want and not _auto_on(gui)
        _underlay(gui, np.ones((12, 10, 7), np.float32), _affine((2.0, 2.0, 5.0)))  # changed
        assert _numbers(gui) == want
        gui.ctrl._reset_underlay(render=True)  # removed
        _settle(gui)
        assert _numbers(gui) == want and not _auto_on(gui)


# ----- 3: what is set by hand is kept -----


def test_case_3_values_set_by_hand_come_back(gui):  # noqa: F811
    controls = _open(gui)
    _set(gui, start=5, end=21, step=4, columns=3)
    assert _numbers(gui) == (5, 21, 4, 3) and _shown(gui) == [5, 9, 13, 17, 21]
    for layout in ("1x3", "mosaic"):
        gui.right._layout.set_layout(layout)
        _settle(gui)
    assert _numbers(gui) == (5, 21, 4, 3)
    _orientation(gui, "y")  # an orientation has its own values
    assert _numbers(gui) == CORONAL and not _auto_on(gui)
    _set(gui, columns=6)
    _orientation(gui, "z")
    assert _numbers(gui) == (5, 21, 4, 3) and _auto_on(gui)
    _show(gui, _scan((20, 18, 30)))  # another scan with as many slices
    assert _numbers(gui) == (5, 21, 4, 3)
    _show(gui, _scan((24, 20, 40)))  # with another number: its default
    assert controls.n == 40 and _numbers(gui) == mo.defaults_for(40) and not _auto_on(gui)
    _show(gui, _scan(SCAN))  # and back
    assert _numbers(gui) == (5, 21, 4, 3) and _auto_on(gui)
    _orientation(gui, "y")
    assert _numbers(gui) == (2, 17, 1, 6)


def test_case_3_a_second_slice_count_replaces_the_set_of_the_orientation(gui):  # noqa: F811
    controls = _open(gui)
    _set(gui, start=5, end=21, step=4, columns=3)
    _show(gui, _scan((24, 20, 40)))
    _set(gui, columns=6)
    second = (*mo.defaults_for(40)[:3], 6)
    assert _numbers(gui) == second and controls.kept["Axial"]["n"] == 40
    _show(gui, _scan(SCAN))  # the first set is gone
    assert _numbers(gui) == AXIAL and not _auto_on(gui)
    _show(gui, _scan((24, 20, 40)))
    assert _numbers(gui) == second and _auto_on(gui)


def test_leaving_a_field_without_a_change_keeps_nothing(gui):  # noqa: F811
    controls = _open(gui)
    for text in ("2", "", "word"):
        controls.spins["start"].delete(0, "end")
        controls.spins["start"].insert(0, text)
        controls._edited()
        assert _numbers(gui) == AXIAL and controls.start_var.get() == 2
    assert controls.kept == NOTHING and not _auto_on(gui)


# ----- 4: also after a restart -----


@pytest.mark.parametrize("layout", ["2x2", "mosaic"])
def test_case_4_the_saved_look_brings_them_back_in_a_new_window(home, gui, monkeypatch, tmp_path, layout):  # noqa: F811
    gui.ctrl.restore_session()
    _open(gui)
    _set(gui, end=20)  # End alone
    _orientation(gui, "y")
    _set(gui, start=1, end=13, step=3, columns=2)
    gui.right._layout.set_layout(layout)
    gui.ctrl.on_save_session()
    _destroy_root(gui.root)

    _setup_window(monkeypatch, tmp_path)  # the settings file keeps the layout too: back to 2x2
    # the set-up of the window waits for the slice views: a mosaic is restored after it, else before the scan is there
    second = _open_window(tmp_path, before_load=None if layout == "mosaic" else lambda ctrl: ctrl.restore_session())
    try:
        if layout == "mosaic":
            second.ctrl.restore_session()
            _settle(second)
            assert second.right._mosaic_controls.orientation == "Coronal"
        controls = _open(second)
        assert controls.orientation == "Coronal" and _numbers(second) == (1, 13, 3, 2)
        assert _shown(second) == [1, 4, 7, 10, 13] and _auto_on(second)
        _orientation(second, "z")
        assert _numbers(second) == (2, 20, 2, 4)
        assert controls.kept["Axial"]["by_hand"] is False  # Step was not set by hand: that is remembered too
        _set(second, start=0, end=29)
        assert _numbers(second) == (0, 29, 2, 4)
        _set(second, step=1)
        _orientation(second, "x")
        assert _numbers(second) == mo.defaults_for(SCAN[0])
        second.ctrl.reset_viewer_look()
        _settle(second)
        assert controls.kept == NOTHING and controls.orientation == "Axial"
    finally:
        _destroy_root(second.root)


# ----- 5: earlier and broken looks -----


def test_the_store_and_the_row_agree():
    assert look_store.MOSAIC_ORIENTATIONS == tuple(mo.ORIENTATIONS)
    assert look_store.MOSAIC_MAX_COLUMNS == mo.MAX_COLUMNS
    look = look_store.default_look()
    look["mosaic_range"]["kept"]["Sagittal"] = _entry()
    assert look_store.sanitize(look) == look


BROKEN = [
    "text", 3, [], {}, _entry(start="3"), _entry(start=-1), _entry(end=2), _entry(end=30), _entry(n=0),
    _entry(n=0, start=0, end=0), _entry(n=-30), _entry(step=0), _entry(step=31), _entry(columns=0),
    _entry(columns=13), _entry(columns=True), _entry(end=20.5), _entry(end=None), _entry(end=float("nan")),
    _entry(by_hand="yes"), {key: value for key, value in _entry().items() if key != "n"},
]


@pytest.mark.parametrize("broken", BROKEN, ids=str)
def test_case_5_a_broken_entry_is_dropped_alone(broken):
    saved = {"orientation": "Coronal", "kept": {"Axial": broken, "Coronal": _entry()}}
    assert look_store.sanitize({"mosaic_range": saved})["mosaic_range"] == {
        "orientation": "Coronal", "kept": {"Coronal": _entry()}}


@pytest.mark.parametrize("saved", [
    None, "text", [], {}, {"orientation": "Oblique"}, {"orientation": ["Axial"], "kept": "text"},
    {"kept": {"Axial": _entry(start=-3)}}, {"kept": {"Axial": _entry(end=1)}}, {"kept": {"Axial": _entry(n=0)}},
], ids=str)
def test_case_5_an_earlier_or_broken_look_gives_the_default(home, gui, caplog, saved):  # noqa: F811
    controls = _open(gui)
    look = gui.ctrl.capture_look()
    del look["mosaic_range"]
    if saved is not None:  # None: a look of an earlier version
        look["mosaic_range"] = saved
    path = look_store.preset_path("earlier")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": look_store.VERSION, "look": look}), encoding="utf-8")
    _set(gui, start=7, columns=2)
    with caplog.at_level(logging.WARNING, logger="brkraw.viewer"):
        assert gui.ctrl.apply_viewer_preset("earlier") is True
    _settle(gui)
    assert controls.orientation == "Axial" and _numbers(gui) == AXIAL and not _auto_on(gui)
    assert "Could not apply" not in caplog.text and (saved is not None or "mosaic_range" not in caplog.text)


# ----- 6: Start or End alone -----


def test_case_6_the_step_grows_until_step_or_columns_are_set(gui):  # noqa: F811
    _open(gui, (24, 20, 64))
    assert _numbers(gui) == (9, 54, 3, 4)
    _set(gui, end=40)
    assert _numbers(gui) == (9, 40, 3, 4)  # fewer tiles: the others stay
    _set(gui, end=63)
    assert _numbers(gui) == (9, 63, 4, 4) and len(_shown(gui)) == 14  # step 3 would give 19 tiles
    _set(gui, start=0)
    assert _numbers(gui) == (0, 63, 4, 4) and len(_shown(gui)) == 16
    gui.right._mosaic_controls.auto_button.invoke()
    gui.right._mosaic_controls.spins["end"].event_generate("<<Decrement>>")  # the arrow of the field
    assert _numbers(gui) == (9, 53, 3, 4)
    _set(gui, step=2, end=63)
    assert _numbers(gui) == (9, 63, 2, 4) and len(_shown(gui)) == 28
    _set(gui, step=1, start=0)
    assert _numbers(gui) == (0, 63, 1, 4) and len(_shown(gui)) == mo.MAX_TILES


def test_case_6_columns_by_hand_hold_the_step(gui):  # noqa: F811
    _open(gui, (24, 20, 64))
    _set(gui, columns=5, start=0, end=63)
    assert _numbers(gui) == (0, 63, 3, 5) and len(_shown(gui)) == 22


# ----- 7: Auto -----


def test_case_7_auto_forgets_this_orientation_only(gui):  # noqa: F811
    controls = _open(gui)
    assert controls.auto_button.cget("text") == "Auto" and not _auto_on(gui)
    _set(gui, start=9)
    assert _auto_on(gui)
    _orientation(gui, "y")
    assert not _auto_on(gui)
    _set(gui, step=5)
    _orientation(gui, "z")
    controls.auto_button.invoke()
    _settle(gui)
    assert _numbers(gui) == AXIAL and _shown(gui) == list(range(2, 27, 2)) and not _auto_on(gui)
    look = gui.ctrl.capture_look()["mosaic_range"]
    assert look["orientation"] == "Axial" and look["kept"]["Axial"] is None
    assert look["kept"]["Coronal"] == {"n": 20, "start": 2, "end": 17, "step": 5, "columns": 4, "by_hand": True}
    _orientation(gui, "y")
    assert _numbers(gui) == (2, 17, 5, 4) and _auto_on(gui)
    _orientation(gui, "z")
    _set(gui, start=3)
    _set(gui, start=2)  # back at the default by hand
    assert _numbers(gui) == AXIAL and not _auto_on(gui)


# ----- 8: the row fits -----


@pytest.mark.parametrize("width", [None, 900, 1310, 1700])
def test_case_8_the_row_with_the_button_is_not_cut(gui, width):  # noqa: F811
    controls = _open(gui, (24, 20, 200))
    _set(gui, step=1, start=0, end=199)  # the note about 64 tiles is shown too
    assert controls.cap_label.winfo_ismapped()
    smallest = gui.root.minsize()
    gui.root.geometry(f"{max(width or 0, smallest[0])}x{max(900, smallest[1])}")
    _settle(gui)
    bar = controls.master
    right_edge = min(bar.winfo_rootx() + bar.winfo_width(), gui.right._position_box.winfo_rootx())
    bottom = bar.winfo_rooty() + bar.winfo_height()
    boxes = [controls.orientation_box, *controls.spins.values(), controls.order_box, controls.cap_label,
             controls.auto_button]
    for box in boxes:
        assert box.winfo_ismapped()
        assert box.winfo_width() >= box.winfo_reqwidth() and box.winfo_height() >= box.winfo_reqheight()
        assert box.winfo_rootx() + box.winfo_width() <= right_edge
        assert box.winfo_rooty() + box.winfo_height() <= bottom
    # the button is the last of the row
    last = max(boxes, key=lambda box: (box.master.pack_info()["in"].winfo_rooty(), box.winfo_rootx()))
    assert last is controls.auto_button
