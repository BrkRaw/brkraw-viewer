"""In a narrow window every slice slider stands over its viewport, the other controls on the line above.

Real ``MainWindow`` on a 4D phantom; runs only with a display and BRKRAW_VIEWER_SMOKE=1.
The numbers of the tests are the cases of the item (1 to 9).
"""

from __future__ import annotations

import tkinter as tk

import pytest

from brkraw_viewer.ui.tabs.viewer import right_panel
from test_color_bar_gui import _bar_on
from test_paint_tool_gui import SHAPE, _destroy_root, _open_window, _setup_window, gui  # noqa: F401
from test_window_fits_gui import _sized_tk

AXES = "yzx"  # from left to right
NEAR = 3  # pixels an edge may be off
FLOOR = 24
WIDTHS = (420, 528, 700, 900, 1400)


@pytest.fixture
def big_gui(monkeypatch, tmp_path, gui_gate):
    """The window with 13 point fonts and the compact layout."""
    stores = _setup_window(monkeypatch, tmp_path)
    monkeypatch.setattr(tk, "Tk", _sized_tk(13))
    monkeypatch.setattr(right_panel, "compact", lambda widget: True)
    g = _open_window(tmp_path)
    try:
        yield g
    finally:
        _destroy_root(g.root)
        for store in stores:
            store.clear()


def _settle(gui):
    for _ in range(6):
        gui.root.update_idletasks()
        gui.root.update()


def _panel_width(gui, width):
    """Give the right panel exactly ``width`` pixels."""
    root = gui.root
    root.minsize(1, 1)
    for _ in range(5):
        off = width - gui.right.winfo_width()
        if off == 0:
            break
        root.geometry(f"{root.winfo_width() + off}x900")
        _settle(gui)
    assert gui.right.winfo_width() == width


def _layout(gui, name):
    gui.right.viewport_layout().set_layout(name)
    _settle(gui)


def _choose(gui, text):
    box = gui.right._position_box
    box.var.set(text)
    box._chosen()
    _settle(gui)


def _left(w):
    return w.winfo_rootx()


def _right(w):
    return w.winfo_rootx() + w.winfo_width()


def _bottom(w):
    return w.winfo_rooty() + w.winfo_height()


def _tcl_errors(gui):
    """The list of errors Tk meets in its own key bindings (a user would get them, Python never raises them)."""
    errors = []
    gui.root.tk.createcommand("bgerror", errors.append)
    return errors


def _type(gui, entry, *keys, clear=True):
    """Type into ``entry`` as a user does: BackSpace until it is empty, then ``keys``."""
    entry.focus_force()
    assert gui.pump(lambda: gui.root.focus_get() is entry)
    entry.icursor("end")
    for key in ("BackSpace",) * (len(entry.get()) if clear else 0) + keys:
        entry.event_generate(f"<KeyPress-{key}>")
        gui.root.update()
    _settle(gui)


def _bar(gui):
    return gui.right._position_box.master


def _narrow(gui):
    """True for two lines; every shown slider must be on the same one."""
    box, toggles = gui.right._position_box, gui.right._layout.toggles
    above = {gui.right._axis_boxes[a].winfo_rooty() >= max(_bottom(box), _bottom(toggles)) for a in AXES}
    assert len(above) == 1, "the sliders are on different lines"
    return above.pop()


def _parts(gui, axis):
    right = gui.right
    label, entry, less, more = right._axis_fixed[axis]
    return [label, entry, less, right._axis_scales[axis], more]


def _assert_whole(gui):
    """S4: label, entry, both arrows whole and in order; the scale at least 24 px; the entry at least 3 wide."""
    right = gui.right
    bar = _bar(gui)
    tops = {right._axis_boxes[a].winfo_rooty() for a in AXES}
    assert len(tops) == 1, tops
    for axis in AXES:
        box, parts = right._axis_boxes[axis], _parts(gui, axis)
        assert box.winfo_ismapped() and all(w.winfo_ismapped() for w in parts), axis
        assert _left(bar) <= _left(box) and _right(box) <= _right(bar) and _bottom(box) <= _bottom(bar), axis
        assert box.winfo_height() >= box.winfo_reqheight(), axis
        for one, two in zip(parts, parts[1:]):
            assert _right(one) <= _left(two), axis
        assert _left(box) <= _left(parts[0]) and _right(parts[-1]) <= _right(box), axis
        scale = right._axis_scales[axis]
        for w in parts:
            assert w is scale or w.winfo_width() >= w.winfo_reqwidth(), (axis, w)
        assert scale.winfo_width() >= FLOOR, (axis, scale.winfo_width())
        chars = int(right._axis_entries[axis].cget("width"))
        assert 3 <= chars <= right._full_entry_chars(), axis
        if chars < right._full_entry_chars():  # narrowed only where the scale would be under 24 px
            assert scale.winfo_width() < FLOOR + 2 * right._entry_char_px, axis


def _assert_upper_row(gui):
    box, toggles, bar = gui.right._position_box, gui.right._layout.toggles, _bar(gui)
    assert _right(box) <= _left(toggles) and _right(bar) - _right(toggles) <= 12  # at the right


def _assert_over_views(gui):
    """S1: two rows, and each slider box as wide as the view below it, at the same place."""
    right = gui.right
    assert _narrow(gui)
    _assert_upper_row(gui)
    for axis, view in zip(AXES, (right._xz, right._xy, right._zy)):
        box = right._axis_boxes[axis]
        assert abs(_left(box) - _left(view)) <= NEAR, (axis, _left(box), _left(view))
        assert abs(_right(box) - _right(view)) <= NEAR, (axis, _right(box), _right(view))
    _assert_whole(gui)


def _picture(gui):
    right = gui.right
    widgets = [right._position_box, right._layout.toggles, *(w for a in AXES for w in _parts(gui, a))]
    origin = right.winfo_rootx(), right.winfo_rooty()
    return [(w.winfo_rootx() - origin[0], w.winfo_rooty() - origin[1], w.winfo_width(), w.winfo_height())
            for w in widgets]


def test_1_the_width_of_the_report(gui):  # noqa: F811
    _layout(gui, "1x3")
    _panel_width(gui, 528)
    _assert_over_views(gui)


def test_2_widths_up_and_down_give_the_same_answer(gui):  # noqa: F811
    _layout(gui, "1x3")
    seen = {}
    for width in WIDTHS + WIDTHS[::-1]:
        _panel_width(gui, width)
        if _narrow(gui):
            _assert_over_views(gui)
        else:
            _assert_whole(gui)
            assert all(int(e.cget("width")) == gui.right._full_entry_chars() for e in gui.right._axis_entries.values())
            assert _right(gui.right._axis_boxes["x"]) <= _left(gui.right._position_box)
        picture = _picture(gui)
        _settle(gui)
        assert _picture(gui) == picture and gui.right._refit._job is None  # at rest
        assert seen.setdefault(width, picture) == picture, width
        last = gui.right._axis_place
        gui.right.set_indices(x=SHAPE[0] - 1, y=0, z=SHAPE[2] - 1, frame=0, slicepack=0)
        _settle(gui)
        assert gui.right._axis_place == last and _picture(gui) == picture  # never by the numbers
        if width in (420, 1400):
            assert _narrow(gui) is (width == 420)


def test_2_the_change_is_at_one_width(gui):  # noqa: F811
    _layout(gui, "1x3")
    low, high = 420, 1400
    while high - low > 1:
        middle = (low + high) // 2
        _panel_width(gui, middle)
        low, high = (middle, high) if _narrow(gui) else (low, middle)
    for width, narrow in ((low, True), (high, False), (low, True)):
        _panel_width(gui, width)
        assert _narrow(gui) is narrow
    _panel_width(gui, high)
    scales = [s.winfo_width() for s in gui.right._axis_scales.values()]
    assert min(scales) >= right_panel.AXIS_SLIDER_MIN - 1, scales  # the rule of before


def test_3_color_bar_on_and_off(gui):  # noqa: F811
    _layout(gui, "1x3")
    _panel_width(gui, 528)
    _bar_on(gui)
    assert gui.right.color_bar.winfo_ismapped()
    with_bar = gui.right.view_host.winfo_width()
    _assert_over_views(gui)
    for width in (600, 528):
        _panel_width(gui, width)
        _assert_over_views(gui)
    gui.layers.colormap_card.bar_check.invoke()
    _settle(gui)
    assert not gui.right.color_bar.winfo_ismapped() and gui.right.view_host.winfo_width() > with_bar
    _assert_over_views(gui)


def test_4_three_equal_parts_in_2x2(gui):  # noqa: F811
    _layout(gui, "2x2")
    for width in (420, 528):
        _panel_width(gui, width)
        assert _narrow(gui)
        _assert_upper_row(gui)
        _assert_whole(gui)
        boxes = [gui.right._axis_boxes[a] for a in AXES]
        widths = [b.winfo_width() for b in boxes]
        assert max(widths) - min(widths) <= NEAR, widths
        host = gui.right.view_host
        assert abs(_left(boxes[0]) - _left(host)) <= NEAR and abs(_right(boxes[2]) - _right(host)) <= NEAR
        assert all(0 <= _left(b) - _right(a) <= 8 for a, b in zip(boxes, boxes[1:]))


def test_5_mm_fields(gui):  # noqa: F811
    _layout(gui, "1x3")
    for width in (528, 420):
        _panel_width(gui, width)
        _choose(gui, "Scan")
        assert gui.right._position_fields()
        _assert_over_views(gui)
        _choose(gui, "No.")
        _assert_over_views(gui)
    _choose(gui, "Scan")
    _panel_width(gui, 1400)  # wide again: the fields have their full width again
    assert all(int(e.cget("width")) == right_panel.POSITION_CHARS for e in gui.right._axis_entries.values())


def test_6_large_fonts(big_gui):
    gui = big_gui  # noqa: F811
    assert gui.right._dense
    _layout(gui, "1x3")
    for width in (528, 420):
        _panel_width(gui, width)
        for mode in ("Scan", "No."):
            _choose(gui, mode)
            _assert_over_views(gui)


def test_7_single_and_mosaic_as_before_then_back(gui):  # noqa: F811
    right = gui.right
    _layout(gui, "1x3")
    _panel_width(gui, 420)
    _choose(gui, "Scan")  # the entries are narrowed here
    _assert_over_views(gui)
    _layout(gui, "single")
    axis = right.viewport_layout().single
    box = right._axis_boxes[axis]
    assert [a for a in AXES if right._axis_boxes[a].winfo_ismapped()] == [axis]
    assert not right._axis_row.winfo_ismapped()
    info = box.grid_info()
    assert (info["in"], int(info["row"]), int(info["columnspan"])) == (_bar(gui), 0, 3)
    assert int(right._axis_entries[axis].cget("width")) == right_panel.POSITION_CHARS
    assert right._axis_scales[axis].winfo_width() >= right_panel.AXIS_SLIDER_MIN
    assert int(right._axis_scales[axis].cget("sliderlength")) == right._axis_knob
    _layout(gui, "mosaic")
    assert not any(right._axis_boxes[a].winfo_ismapped() for a in AXES) and not right._axis_row.winfo_ismapped()
    assert right._mosaic_controls.winfo_ismapped()
    _layout(gui, "1x3")
    _assert_over_views(gui)


@pytest.mark.parametrize("mode", ["No.", "Scan"])
def test_8_scale_arrow_and_entry_move_the_slice(gui, mode):  # noqa: F811
    right = gui.right
    _layout(gui, "1x3")
    _panel_width(gui, 420)
    _choose(gui, mode)
    state = gui.ctrl.state.viewer
    errors = _tcl_errors(gui)
    for axis in AXES:
        count = SHAPE["xyz".index(axis)]
        scale, entry = right._axis_scales[axis], right._axis_entries[axis]
        _label, _entry, less, more = right._axis_fixed[axis]

        def index():
            return getattr(state, f"{axis}_index")

        def drag(to):
            x, y = scale.coords()
            scale.event_generate("<Enter>", x=x, y=y)
            scale.event_generate("<ButtonPress-1>", x=x, y=y)
            scale.event_generate("<B1-Motion>", x=to, y=y, state=0x100)
            scale.event_generate("<ButtonRelease-1>", x=to, y=y, state=0x100)
            _settle(gui)

        drag(scale.winfo_width() + 40)
        assert index() == count - 1, axis
        drag(-40)
        assert index() == 0, axis
        more.invoke()
        more.invoke()
        _settle(gui)
        assert index() == 2, axis
        less.invoke()
        _settle(gui)
        assert index() == 1, axis
        _type(gui, entry, "3", "Return")  # the affine of the phantom is the identity: 3 mm is slice 3
        assert index() == 3 and float(entry.get()) == 3.0 and int(scale.get()) == 3, axis
        assert errors == [], axis
        _assert_over_views(gui)


@pytest.mark.parametrize("mode", ["No.", "Scan"])
def test_8_empty_field_wrong_word_and_number_out_of_range(gui, mode):  # noqa: F811
    right = gui.right
    _layout(gui, "1x3")
    _panel_width(gui, 420)
    _choose(gui, mode)
    state = gui.ctrl.state.viewer
    errors = _tcl_errors(gui)
    for axis in AXES:
        last = SHAPE["xyz".index(axis)] - 1
        entry, scale = right._axis_entries[axis], right._axis_scales[axis]

        def shows(index):
            where = getattr(state, f"{axis}_index"), int(scale.get()), float(entry.get())
            assert where == (index, index, index) and errors == [], (axis, where, errors)

        def leave():
            right._xy._canvas.focus_force()
            assert gui.pump(lambda: gui.root.focus_get() is not entry)
            _settle(gui)

        _type(gui, entry, "2", "Return")
        shows(2)
        _type(gui, entry)
        assert entry.get() == "" and errors == [], axis  # stays empty while the user types
        assert getattr(state, f"{axis}_index") == int(scale.get()) == 2, axis
        _type(gui, entry, "Return")
        shows(2)
        _type(gui, entry)
        leave()
        shows(2)
        _type(gui, entry, "a", "b", "Return")
        shows(2)
        _type(gui, entry, "a", "Return", clear=False)
        shows(2)
        _type(gui, entry, "3")
        leave()
        shows(3)
        for _ in range(2):  # the second time the slice is there already
            _type(gui, entry, "9", "9", "Return")
            shows(last)
        for _ in range(2):
            _type(gui, entry, "minus", "5", "Return")
            shows(0)


def test_8_arrow_after_a_half_typed_number(gui):  # noqa: F811
    """The field follows the slice again, and leaving it does not bring the typed text back."""
    right = gui.right
    _layout(gui, "1x3")
    _panel_width(gui, 420)
    _choose(gui, "No.")
    entry = right._axis_entries["y"]
    _type(gui, entry, "2", "Return")
    _type(gui, entry, "1", "5")
    right._axis_fixed["y"][3].invoke()
    _settle(gui)
    assert gui.ctrl.state.viewer.y_index == 3 and entry.get() == "3"
    right._xy._canvas.focus_force()
    _settle(gui)
    assert gui.ctrl.state.viewer.y_index == 3 and entry.get() == "3"


@pytest.mark.parametrize("layout", ["1x3", "2x2"])
def test_9_the_bar_is_not_higher_than_two_lines(gui, layout):  # noqa: F811
    right = gui.right
    _layout(gui, layout)
    _panel_width(gui, 1400)
    assert not _narrow(gui)
    # the wide bar is the first line of before (a slider, the position box and the icons) with the frame
    first = _bar(gui).winfo_height()
    line = max(b.winfo_reqheight() for b in right._axis_boxes.values())  # and Z and X were the second one
    for width in (420, 528):
        _panel_width(gui, width)
        assert _narrow(gui)
        assert _bar(gui).winfo_height() <= first + line, (width, _bar(gui).winfo_height(), first, line)


def test_keyboard_order_is_y_z_x(gui):  # noqa: F811
    """S6: Tab goes through the fields from left to right in the narrow bar (Tk skips the scales)."""
    right = gui.right
    _layout(gui, "1x3")
    _panel_width(gui, 420)
    wanted = [right._axis_entries[a] for a in AXES]
    here, got = wanted[0], [wanted[0]]
    for _ in wanted[1:]:
        here = here.tk_focusNext()
        got.append(here)
    assert got == wanted
