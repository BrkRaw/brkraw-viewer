"""Registration by hand: inside the circle a drag moves, outside it turns, and the view says so (WI-0876).

The first part needs no window (``core.registration``); the second uses a real window (Xvfb,
``BRKRAW_VIEWER_SMOKE=1``) on the phantom of tests/test_registration_gui.py.
"""
from __future__ import annotations

import math
import tkinter as tk

import numpy as np
import pytest

from brkraw_viewer.core import registration as reg
from brkraw_viewer.ui.tabs.viewer.layout import MIN_PANEL_WIDTH
from brkraw_viewer.ui.tabs.viewer.registration_box import HELP_TEXT
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_registration_gui import _add, _enter, _numbers, _panel, _places
from test_window_fits_gui import sized_gui  # noqa: F401  (fixture: the window at font sizes 9, 10 and 13)

BOX = reg.world_box((10, 8, 6), np.array([[0.5, 0, 0, -2.0], [0, 0.5, 0, 1.0], [0, 0, 1.0, 3.0], [0, 0, 0, 1.0]]))
# 10 pixels per mm, x to the right, y up
VIEW = reg.ViewMap(np.array([-20.0, 20.0, 3.0]), np.array([0.1, 0, 0]), np.array([0, -0.1, 0]))
CANVAS = (400, 400)


def _geometry(**numbers):
    matrix = reg.with_numbers(np.eye(4), BOX[0], **numbers)
    frame = reg.view_frame(matrix, BOX, VIEW)
    return frame, reg.handles(frame, CANVAS), reg.move_circle(frame, CANVAS)


# ----- no window -----


@pytest.mark.parametrize("turn", [0, 30])
@pytest.mark.parametrize("size,radius", [(400, 40), (2000, 90), (260, 26), (200, 24)])
def test_circle_and_what_a_press_takes(turn, size, radius):
    frame, places, circle = _geometry(size=(size, size, 100), turn=(0, 0, turn))
    assert circle.at_center and (circle.x, circle.y) == pytest.approx(tuple(frame.center))
    assert circle.radius == pytest.approx(radius, abs=2.5)
    assert "turn" not in places
    cx, cy = frame.center
    assert reg.hit(frame, places, cx, cy, circle) == "move"
    assert reg.hit(frame, places, cx + circle.radius - 1, cy, circle) == "move"
    assert reg.hit(frame, places, cx + circle.radius + 1, cy, circle) == "turn"
    assert reg.hit(frame, places, 60.0, 60.0, circle) == "turn"  # anywhere else in the view
    if size < 1000:  # squares on the canvas
        for name, (x, y) in places.items():
            assert reg.hit(frame, places, x + 5, y + 5, circle) == name


@pytest.mark.parametrize("size", [(100, 100, 100), (20, 20, 100)])
def test_circle_of_a_small_frame_leaves_the_side_squares(size):
    frame, places, circle = _geometry(size=size)
    assert circle.radius == pytest.approx(12)
    assert reg.hit(frame, places, frame.center[0], frame.center[1] - 13, circle) != "move"


def test_partly_outside_the_canvas():
    frame, places, circle = _geometry(size=(400, 400, 100), move=(-18, 0, 0))  # center inside
    assert circle.at_center and circle.x < circle.radius
    frame, places, circle = _geometry(size=(400, 400, 100), move=(-25, 0, 0))  # center outside
    assert not circle.at_center and frame.center[0] < 0
    assert (circle.x, circle.y) == pytest.approx((circle.radius, frame.center[1]))
    assert reg.hit(frame, places, circle.x + 10, circle.y - 10, circle) == "move"
    assert reg.hit(frame, places, 300, 100, circle) == "turn"
    turned = reg.drag("turn", reg.with_numbers(np.eye(4), BOX[0], move=(-25, 0, 0)), BOX, VIEW, (300, 100),
                      (300, 300))
    assert np.allclose(reg.numbers(turned, BOX[0])["move"], (-25, 0, 0))  # about the true center


def test_next_to_the_center_nothing_turns():
    frame, places, circle = _geometry(size=(400, 400, 100))
    away = reg.Circle(300.0, 300.0, 20.0, False)
    x, y = frame.center
    assert reg.hit(frame, places, x + 3, y, away) is None
    assert reg.hit(frame, places, x + 5, y, away) == "turn"


def test_labels_of_the_places():
    assert [reg.zone_label(k) for k in ("move", "turn", "a+", "b-", "++", "-+")] == [
        "Move", "Turn", "Stretch", "Stretch", "Stretch both", "Stretch both"]


def _values(kind, start, end, **kw):
    after = reg.drag(kind, np.eye(4), BOX, VIEW, start, end, **kw)
    return reg.drag_values(kind, np.eye(4), after, BOX, VIEW, fine=kw.get("fine", False),
                           swept=reg.sweep(0.0, np.eye(4), BOX, VIEW, start, end)), after


def test_values_of_known_drags():
    frame, places, _circle = _geometry()
    cx, cy = frame.center
    values, _ = _values("move", (cx, cy), (cx + 12, cy + 4))
    assert values == pytest.approx((1.2, -0.4))
    assert reg.drag_text("move", values) == "Move +1.20, -0.40 mm"
    values, _ = _values("move", (cx, cy), (cx + 12, cy + 4), fine=True)
    assert reg.drag_text("move", values, fine=True) == "Move +0.12, -0.04 mm fine"
    assert reg.drag_text("move", (-1e-9, 0.0)) == "Move +0.00, +0.00 mm"
    values, _ = _values("turn", (cx + 50, cy), (cx, cy - 50))  # a quarter, counterclockwise
    assert reg.drag_text("turn", values) == "Turn +90.0 deg"
    values, _ = _values("turn", (cx + 50, cy), (cx, cy + 50), fine=True)
    assert reg.drag_text("turn", values, fine=True) == "Turn -9.0 deg fine"
    x, y = places["a+"]
    values, _ = _values("a+", (x, y), (x + (x - cx) * 0.04, y))
    assert reg.drag_text("a+", values) == "Stretch 104 %"
    x, y = places["++"]
    values, _ = _values("++", (x, y), (x + (x - cx) * 0.04, y + (y - cy) * -0.02))
    assert reg.drag_text("++", values) == "Stretch 104 %, 98 %"


@pytest.mark.parametrize("fine", [False, True])
def test_a_turn_of_270_degrees_goes_on(fine):
    frame = _geometry()[0]
    cx, cy = frame.center
    points = [(cx + 50 * math.cos(math.radians(d)), cy - 50 * math.sin(math.radians(d))) for d in range(0, 271, 30)]
    swept, shown = 0.0, []
    for before, now in zip(points, points[1:]):
        swept = reg.sweep(swept, np.eye(4), BOX, VIEW, before, now)
        after = reg.drag("turn", np.eye(4), BOX, VIEW, points[0], now, fine=fine, swept=swept)
        shown.append(reg.drag_values("turn", np.eye(4), after, BOX, VIEW, fine=fine, swept=swept)[0])
    step = 0.1 if fine else 1.0
    assert shown == pytest.approx([d * step for d in range(30, 271, 30)])
    assert np.allclose(after[:3, :3], reg.rotation((0, 0, 270 * step)))


def test_the_hint_stays_inside_and_off_the_pointer():
    canvas, plate = (300.0, 200.0), (150.0, 20.0)
    for x in range(0, 301, 10):
        for y in range(0, 201, 10):
            left, top = reg.hint_place((x, y), plate, canvas)
            assert 0 <= left <= canvas[0] - plate[0] and 0 <= top <= canvas[1] - plate[1]
            assert not (left <= x <= left + plate[0] and top <= y <= top + plate[1]), (x, y)


def test_help_text():
    assert HELP_TEXT == ("Inside the circle: move. Outside it: turn. Squares: stretch. Shift: finer. "
                         "Ctrl+click: crosshair.")


# ----- in a window -----


def _ready(gui):  # noqa: F811
    lid = _add(gui)
    _enter(gui, lid)
    return lid


def _at(gui, x, y, *, state=0, plane="xy"):
    gui.views[plane]._canvas.event_generate("<Motion>", x=int(round(x)), y=int(round(y)), state=state)
    gui.root.update()


def _event(gui, sequence, x, y, *, state=0):
    gui.views["xy"]._canvas.event_generate(sequence, x=int(round(x)), y=int(round(y)), state=state)
    gui.root.update()


def _items(gui, tag, plane="xy"):
    return gui.views[plane]._canvas.find_withtag(f"reghandles:{tag}")


def _hint(gui, plane="xy"):
    canvas = gui.views[plane]._canvas
    texts = [i for i in _items(gui, "hint", plane) if canvas.type(i) == "text"]
    return canvas.itemcget(texts[0], "text") if texts else None


def _circle(gui, option):
    return gui.views["xy"]._canvas.itemcget(_items(gui, "circle")[0], option)


def _square(gui, name):
    x0, _y0, x1, _y1 = gui.views["xy"]._canvas.coords(_items(gui, name)[0])
    return x1 - x0


def _points(gui):
    """The frame and one canvas point per zone."""
    _view, frame, places = _places(gui)
    c = frame.center
    return frame, {"move": tuple(c), "turn": tuple(c + 1.3 * (frame.a + frame.b)), "a+": places["a+"],
                   "++": places["++"]}


def test_every_zone_is_shown_and_named_and_goes_on_leaving(gui):  # noqa: F811
    _ready(gui)
    canvas = gui.views["xy"]._canvas
    frame, at = _points(gui)
    assert _items(gui, "circle") and len(_items(gui, "cross")) == 2 and not _items(gui, "turn")
    assert _hint(gui) is None
    shapes = {"move": "fleur", "turn": "exchange", "a+": "sb_h_double_arrow", "++": "sizing"}
    names = {"move": "Move", "turn": "Turn", "a+": "Stretch", "++": "Stretch both"}
    for zone, point in at.items():
        _at(gui, *point)
        assert _hint(gui) == names[zone]
        assert str(canvas.cget("cursor")) == shapes[zone]
        assert float(_circle(gui, "width")) == (3 if zone == "move" else 1)
        assert bool(_circle(gui, "dash")) == (zone == "turn")
        assert bool(_items(gui, "arrow")) == (zone == "turn")
        assert _square(gui, "a+") == (14 if zone == "a+" else 8)
        assert _square(gui, "++") == (14 if zone == "++" else 8)
    width, height = canvas.winfo_width(), canvas.winfo_height()
    for x, y in ((1, 1), (width - 2, 1), (1, height - 2), (width - 2, height - 2)):
        _at(gui, x, y)
        x0, y0, x1, y1 = canvas.coords(_items(gui, "plate")[0])
        assert 0 <= x0 and x1 <= width and 0 <= y0 and y1 <= height
        assert not (x0 <= x <= x1 and y0 <= y <= y1)
    _event(gui, "<Leave>", -5, -5)
    assert _hint(gui) is None and not _items(gui, "arrow") and _items(gui, "circle")
    _at(gui, *at["move"])
    gui.ctrl.apply_registration()
    gui.root.update()
    assert not canvas.find_withtag("reghandles") and str(canvas.cget("cursor")) == ""


def test_no_hint_while_ctrl_is_held(gui):  # noqa: F811
    _ready(gui)
    _frame, at = _points(gui)
    _at(gui, *at["move"], state=0x4)
    assert _hint(gui) is None and float(_circle(gui, "width")) == 1
    _at(gui, *at["move"])
    assert _hint(gui) == "Move"
    canvas = gui.views["xy"]._canvas
    canvas.focus_force()
    gui.root.update()
    canvas.event_generate("<KeyPress-Control_L>")
    gui.root.update()
    assert _hint(gui) is None
    canvas.event_generate("<KeyRelease-Control_L>")
    gui.root.update()
    assert _hint(gui) == "Move"


def test_hovering_draws_no_image(gui, monkeypatch):  # noqa: F811
    _ready(gui)
    _frame, at = _points(gui)
    drawn = []
    monkeypatch.setattr(gui.ctrl, "_render_viewer_views", lambda *a, **k: drawn.append(1))
    monkeypatch.setattr(gui.ctrl, "_layer_planes", lambda *a, **k: drawn.append(1))
    for view in gui.views.values():
        monkeypatch.setattr(view, "_render", lambda: drawn.append(1))
    for point in at.values():
        _at(gui, *point)
    assert not drawn


def test_drag_values_in_the_hint_and_one_undo(gui):  # noqa: F811
    lid = _ready(gui)
    _frame, at = _points(gui)
    img_h, img_w, _ox, _oy, tw, _th = gui.views["xy"]._render_state
    pixel = tw / img_w
    x, y = (int(round(v)) for v in at["move"])
    _at(gui, x, y)
    _event(gui, "<ButtonPress-1>", x, y)
    assert _hint(gui) == "Move +0.00, +0.00 mm"
    _event(gui, "<B1-Motion>", x + 4 * pixel, y - 2 * pixel, state=0x100)
    words = _hint(gui).split()
    assert words[0] == "Move" and words[3] == "mm"
    assert float(words[1].rstrip(",")) == pytest.approx(4, abs=0.3)
    assert float(words[2]) == pytest.approx(2, abs=0.3)
    _event(gui, "<B1-Motion>", x + 4 * pixel, y, state=0x101)
    assert _hint(gui).endswith(" mm fine")
    _event(gui, "<ButtonRelease-1>", x + 4 * pixel, y, state=0x100)
    assert _hint(gui) is not None and not _hint(gui).endswith("mm")
    assert gui.ctrl.registration_undo()
    gui.root.update()
    assert gui.ctrl.layer_transform(lid) is None and not gui.ctrl.registration_state()["can_undo"]
    _event(gui, "<ButtonPress-1>", x, y)
    _event(gui, "<B1-Motion>", x + 30, y, state=0x100)
    assert gui.ctrl.layer_transform(lid) is not None
    gui.key("<Escape>")
    assert gui.ctrl.layer_transform(lid) is None and gui.ctrl.registration_layer() == lid


def test_a_turn_of_270_degrees_in_one_drag(gui):  # noqa: F811
    lid = _ready(gui)
    frame = _places(gui)[1]
    cx, cy = frame.center
    radius = 1.3 * float(np.linalg.norm(frame.a + frame.b))
    radius = min(radius, cx - 3, cy - 3)
    points = [(cx + radius * math.cos(math.radians(d)), cy - radius * math.sin(math.radians(d)))
              for d in range(20, 291, 30)]
    _event(gui, "<ButtonPress-1>", *points[0])
    for point in points[1:]:
        _event(gui, "<B1-Motion>", *point, state=0x100)
    assert _items(gui, "ray") and _items(gui, "arrow")
    words = _hint(gui).split()
    assert words[0] == "Turn" and words[2] == "deg"
    assert float(words[1]) == pytest.approx(270, abs=3)
    _event(gui, "<ButtonRelease-1>", *points[-1], state=0x100)
    assert not _items(gui, "ray")
    assert _numbers(gui)["turn"][2] == pytest.approx(-90, abs=3)  # 270 counterclockwise on the screen
    assert gui.ctrl.registration_undo()
    gui.root.update()
    assert gui.ctrl.layer_transform(lid) is None


def test_a_system_without_a_pointer_shape(gui, monkeypatch):  # noqa: F811
    _ready(gui)
    _frame, at = _points(gui)
    canvas = gui.views["xy"]._canvas
    real = canvas.configure
    lacking = {"exchange"}

    def configure(*args, **kwargs):
        if kwargs.get("cursor") in lacking:
            raise tk.TclError("bad cursor spec")
        return real(*args, **kwargs)

    monkeypatch.setattr(canvas, "configure", configure)
    for missing, expected in (((), "circle"), (("circle",), "hand2"), (("hand2",), "")):
        lacking.update(missing)
        _at(gui, *at["turn"])
        assert str(canvas.cget("cursor")) == expected


def test_help_line_wraps_in_the_narrowest_panel(sized_gui):  # noqa: F811
    gui = sized_gui
    _ready(gui)
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    label = _panel(gui).help_label
    top.set_panel_width(MIN_PANEL_WIDTH, save=False)
    for _ in range(5):
        gui.root.update()
    assert str(label.cget("text")) == HELP_TEXT
    assert int(str(label.cget("wraplength"))) <= label.winfo_width()
    assert label.winfo_reqheight() <= label.winfo_height()  # every line has its room
    right = label.winfo_rootx() + int(str(label.cget("wraplength")))
    assert right <= top._canvas.winfo_rootx() + top._canvas.winfo_width()
