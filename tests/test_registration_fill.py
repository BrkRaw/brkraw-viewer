"""Registration by hand: the zone under the pointer is filled with a transparent color (WI-0877).

In a turn drag the fill is in the pixels of the view's picture, with opaque shapes beside the image.

The first part needs no window (``core.registration`` and the picture); the others use a real window (Xvfb,
``BRKRAW_VIEWER_SMOKE=1``). The speed tests time the painting on a canvas of 1000 x 1000, with and without
the fill.
"""
from __future__ import annotations

import math
import statistics
import time
import tkinter as tk
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageTk

from brkraw_viewer.core import registration as reg
from brkraw_viewer.ui.tabs.viewer.registration_box import FILL_RGBA, RegistrationHandles, fill_picture, tinted
from conftest import REPORT_LINES
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_registration_gui import _add, _enter, _places
from tk_close import close_root

ALPHA = FILL_RGBA[3]


def _frame(center, a, b):
    return reg.Frame(np.array(center, float), np.array(a, float), np.array(b, float), (0, 1))


def _alpha(fill):
    """The alpha of a fill's picture, as a function of canvas pixels."""
    picture = np.array(fill_picture(fill))

    def at(x, y):
        col, row = int(round(x)) - fill.at[0], int(round(y)) - fill.at[1]
        if not (0 <= row < picture.shape[0] and 0 <= col < picture.shape[1]):
            return 0
        return int(picture[row, col, 3])

    return at


# ----- no window -----


def test_about_15_percent_of_the_frame_color():
    assert FILL_RGBA[:3] == (255, 204, 0) and 0.12 <= ALPHA / 255 <= 0.18


def test_the_circle_is_filled_in_the_move_zone():
    frame = _frame((200, 150), (100, 0), (0, -80))
    circle = reg.move_circle(frame, (400, 300))
    fill = reg.zone_fill("move", frame, circle, (400, 300))
    at, r = _alpha(fill), circle.radius
    assert fill.size == (2 * r + 1, 2 * r + 1)
    assert at(200, 150) == at(200 + r - 2, 150) == ALPHA
    assert at(200 + r + 2, 150) == at(200 + r - 2, 150 + r - 2) == 0


def test_the_frame_without_the_circle_is_filled_in_the_turn_zone():
    turn = math.radians(30)
    a = 100 * np.array([math.cos(turn), math.sin(turn)])
    b = 80 * np.array([math.sin(turn), -math.cos(turn)])
    frame = _frame((200, 150), a, b)
    circle = reg.move_circle(frame, (400, 300))
    at = _alpha(reg.zone_fill("turn", frame, circle, (400, 300)))
    for u, v in ((0.9, 0.9), (-0.9, 0.9), (0.9, -0.9), (-0.9, -0.9)):
        assert at(*(frame.center + u * a + v * b)) == ALPHA
    assert at(200, 150) == 0 and at(200 + circle.radius - 2, 150) == 0
    assert at(*(frame.center + 1.1 * a + b)) == 0


@pytest.mark.parametrize("zone", [None, "a+", "b-", "++", "-+"])
def test_no_fill_for_a_square_or_no_zone(zone):
    frame = _frame((200, 150), (100, 0), (0, -80))
    assert reg.zone_fill(zone, frame, reg.move_circle(frame, (400, 300)), (400, 300)) is None


def test_a_frame_that_moves_keeps_its_picture():
    shapes = {"move": set(), "turn": set()}
    for dx, dy in ((0.0, 0.0), (7.0, -3.0), (20.0, 11.0)):
        frame = _frame((200.3 + dx, 150.7 + dy), (90.2, 20.1), (15.3, -70.4))
        circle = reg.move_circle(frame, (600, 500))
        for zone, found in shapes.items():
            found.add(reg.zone_fill(zone, frame, circle, (600, 500)).shape)
    assert len(shapes["move"]) == len(shapes["turn"]) == 1


@pytest.mark.parametrize("center,a,b,size", [
    ((200, 150), (100, 0), (50, 0), (400, 300)),  # seen as a line
    ((200, 150), (0, 0), (0, 0), (400, 300)),
    ((200, 150), (5000, 100), (100, -4000), (400, 300)),  # larger than the canvas
    ((200, 150), (1e12, 0), (0, -1e12), (400, 300)),
    ((-500, -500), (40, 0), (0, -40), (400, 300)),  # outside the canvas
    ((900, 150), (600, 0), (0, -40), (400, 300)),  # center outside, part inside
    ((200, 150), (100, 0), (0, -80), (1, 1)),
])
def test_odd_frames_and_canvases(center, a, b, size):
    frame = _frame(center, a, b)
    circle = reg.move_circle(frame, size)
    for zone in ("move", "turn"):
        fill = reg.zone_fill(zone, frame, circle, size)
        if fill is None:
            continue
        x, y = fill.at
        w, h = fill.size
        assert x >= 0 and y >= 0 and w >= 1 and h >= 1 and x + w <= size[0] and y + h <= size[1]
        assert fill_picture(fill).size == fill.size


def test_a_frame_around_the_canvas_fills_it():
    frame = _frame((200, 150), (5000, 100), (100, -4000))
    fill = reg.zone_fill("turn", frame, reg.move_circle(frame, (400, 300)), (400, 300))
    assert fill.at == (0, 0) and fill.size == (400, 300)
    at = _alpha(fill)
    assert at(0, 0) == at(399, 299) == ALPHA and at(200, 150) == 0


def test_the_tint_is_the_picture_over_the_pixels():
    frame = _frame((200, 150), (150, 40), (30, -120))
    fill = reg.zone_fill("turn", frame, reg.move_circle(frame, (400, 300)), (400, 300))
    picture = Image.fromarray((np.arange(200 * 260 * 3) % 251).astype(np.uint8).reshape(200, 260, 3), "RGB")
    before = np.array(picture)
    for offset in ((0, 0), (70, 50), (-30, -20)):
        over = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
        over.paste(fill_picture(fill), fill.at)
        wanted = picture.convert("RGBA")
        wanted.alpha_composite(over.crop((offset[0], offset[1], offset[0] + 260, offset[1] + 200)))
        got = np.array(tinted(picture, fill, offset)).astype(int)
        assert np.abs(got - np.array(wanted.convert("RGB")).astype(int)).max() <= 1
        assert not np.array_equal(got, before)
    assert np.array_equal(np.array(picture), before)  # the picture given stays
    assert tinted(picture, fill, (1000, 1000)) is picture


# ----- in a window -----


def _ready(gui):  # noqa: F811
    lid = _add(gui)
    _enter(gui, lid)
    return lid


def _event(gui, sequence, x, y, *, state=0, plane="xy"):
    gui.views[plane]._canvas.event_generate(sequence, x=int(round(x)), y=int(round(y)), state=state)
    gui.root.update()


def _at(gui, point, *, state=0):
    _event(gui, "<Motion>", *point, state=state)


def _fills(gui, plane="xy"):
    return gui.views[plane]._canvas.find_withtag("reghandles:fill")


def _picture(gui, plane="xy"):
    kept = getattr(gui.views[plane]._canvas, "registration_fill", None)
    return None if kept is None else kept[1]


def _under(gui, plane="xy"):
    return gui.views[plane]._canvas.find_withtag("reghandles:under")


def _points(gui):
    """The frame and one canvas point per zone (``turn``: outside the frame; ``inside``: turn in the frame)."""
    _view, frame, places = _places(gui)
    circle = reg.move_circle(frame, gui.views["xy"].get_canvas_size())
    c = frame.center
    inside = next(p for p in (c + k * (frame.a + frame.b) for k in (0.5, 0.6, 0.7, 0.8, 0.4))
                  if reg.hit(frame, places, *p, circle) == "turn")
    return frame, {"move": tuple(c), "turn": tuple(c + 1.3 * (frame.a + frame.b)), "inside": tuple(inside),
                   "a+": places["a+"], "++": places["++"]}


def test_fill_of_each_zone_and_where_there_is_none(gui):  # noqa: F811
    _ready(gui)
    _frame_, at = _points(gui)
    assert not _fills(gui) and _picture(gui) is None
    for zone in ("move", "turn", "inside"):
        _at(gui, at[zone])
        assert len(_fills(gui)) == 1 and not _fills(gui, "xz") and not _fills(gui, "zy")
    for zone in ("a+", "++"):
        _at(gui, at[zone])
        assert not _fills(gui)
    _at(gui, at["move"], state=0x4)  # Control held
    assert not _fills(gui)
    _at(gui, at["move"])
    assert _fills(gui)
    _event(gui, "<Leave>", -5, -5)
    assert not _fills(gui)
    _at(gui, at["move"])
    _event(gui, "<ButtonPress-1>", *at["move"], state=0x4)  # Control+press: the crosshair has the button
    assert not _fills(gui)
    _event(gui, "<ButtonRelease-1>", *at["move"], state=0x4)


def test_picture_is_transparent_and_lies_under_the_marks(gui):  # noqa: F811
    _ready(gui)
    _frame_, at = _points(gui)
    canvas = gui.views["xy"]._canvas
    for zone in ("move", "turn"):
        _at(gui, at[zone])
        picture = np.array(ImageTk.getimage(_picture(gui)))
        assert set(np.unique(picture[..., 3])) == {0, ALPHA}
        middle = picture[picture.shape[0] // 2, picture.shape[1] // 2, 3]
        assert middle == (ALPHA if zone == "move" else 0)
        order = list(canvas.find_all())
        fill = order.index(_fills(gui)[0])
        marks = set(canvas.find_withtag("reghandles")) - set(_fills(gui))
        assert marks and all(order.index(item) > fill for item in marks)
        assert order.index(gui.views["xy"]._img_id) < fill
        # the crosshair and the ROI outlines are older than the fill
        others = [i for i in order if canvas.type(i) == "line" and i not in marks]
        assert all(order.index(item) < fill for item in others)


def test_fill_follows_a_drag_and_a_hover_keeps_the_picture(gui):  # noqa: F811
    lid = _ready(gui)
    frame, at = _points(gui)
    canvas = gui.views["xy"]._canvas
    _at(gui, at["move"])
    picture, item = _picture(gui), _fills(gui)[0]
    x, y = (int(round(v)) for v in at["move"])
    _at(gui, (x + 3, y + 2))
    assert _picture(gui) is picture and _fills(gui)[0] == item
    _event(gui, "<ButtonPress-1>", x, y)
    before = canvas.coords(_fills(gui)[0])
    _event(gui, "<B1-Motion>", x + 30, y, state=0x100)
    after = canvas.coords(_fills(gui)[0])
    assert after[0] - before[0] == pytest.approx(30, abs=2) and after[1] == pytest.approx(before[1], abs=1)
    assert _picture(gui) is picture
    _event(gui, "<ButtonRelease-1>", x + 30, y, state=0x100)
    assert gui.ctrl.registration_undo()
    gui.root.update()

    _at(gui, at["turn"])
    picture = _picture(gui)
    tx, ty = at["turn"]
    _at(gui, (tx - 4, ty - 3))
    assert _picture(gui) is picture
    _event(gui, "<ButtonPress-1>", tx, ty)
    assert not _fills(gui) and _under(gui)  # no transparent picture in a turn drag
    assert gui.views["xy"].picture_tint is not None
    assert gui.views["xz"].picture_tint is None and not _under(gui, "xz")
    before = canvas.coords(_under(gui)[0])
    c = frame.center
    radius = math.hypot(tx - c[0], ty - c[1])
    start = math.atan2(ty - c[1], tx - c[0])
    end = (c[0] + radius * math.cos(start + 0.5), c[1] + radius * math.sin(start + 0.5))
    _event(gui, "<B1-Motion>", *end, state=0x100)
    assert not _fills(gui) and canvas.coords(_under(gui)[0]) != before  # turned with the layer
    order = list(canvas.find_all())
    assert all(order.index(item) < order.index(gui.views["xy"]._img_id) for item in _under(gui))
    assert gui.ctrl.layer_transform(lid) is not None
    gui.key("<Escape>")
    _event(gui, "<ButtonRelease-1>", *end)


def _rgb(canvas, color):
    return np.array([v // 257 for v in canvas.winfo_rgb(color)])


def _seen(gui, point):
    """The color at a canvas point: the image (or what is below it) and the transparent picture over it."""
    view = gui.views["xy"]
    canvas = view._canvas
    x, y = point
    _h, _w, ox, oy, tw, th = view._render_state
    if ox <= x < ox + tw and oy <= y < oy + th:
        color = np.array(ImageTk.getimage(view._tk_img).convert("RGB"))[y - oy, x - ox].astype(int)
    else:
        under = [i for i in canvas.find_overlapping(x, y, x, y) if i in _under(gui)]
        color = _rgb(canvas, canvas.itemcget(under[-1], "fill") if under else canvas.cget("background"))
    for item in _fills(gui):
        left, top = (int(v) for v in canvas.coords(item))
        r, g, b, alpha = np.array(ImageTk.getimage(_picture(gui)))[y - top, x - left].astype(int)
        color = (color * (255 - alpha) + np.array([r, g, b]) * alpha) // 255
    return color


@pytest.mark.parametrize("white", [False, True])
def test_the_color_is_the_same_in_hover_and_in_a_turn_drag(gui, monkeypatch, white):  # noqa: F811
    affine = np.eye(4)
    affine[:3, 3] = (-100, -100, -3)
    lid = gui.ctrl._add_array_layer(np.ones((220, 220, 12), np.uint8), affine, name="big", kind="label")
    gui.ctrl.on_viewer_background_change("white" if white else "black")
    gui.root.update()
    _enter(gui, lid)
    view = gui.views["xy"]
    # the image two thirds of its size, so that the canvas has room beside it
    scale = 1.5 * float(view._last_base.shape[1]) * view._last_res[1] / view._render_state[4]
    render = view._render_now

    def smaller():
        view._lock_mm_per_px = scale
        render()

    monkeypatch.setattr(view, "_render_now", smaller)
    gui.ctrl._render_viewer_views()
    gui.root.update()
    _h, _w, ox, oy, tw, th = view._render_state
    assert ox > 4 or oy > 4
    assert bool((_rgb(view._canvas, view._canvas.cget("background")) == 255).all()) == white
    _view, frame, places = _places(gui)
    width, height = view.get_canvas_size()
    circle = reg.move_circle(frame, (width, height))

    def farthest(points):  # from the circle: a point there is in the turn zone
        return max(points, key=lambda p: math.hypot(p[0] - circle.x, p[1] - circle.y))

    # a pixel of the image (near a corner of it) and a point of the canvas beside the image
    on = farthest([(x, y) for x in (ox + 3, ox + tw - 4) for y in (oy + 3, oy + th - 4)])
    if oy > 4:
        beside = farthest([(width // 4, 2), (3 * width // 4, 2)])
    else:
        beside = farthest([(2, height // 4), (2, 3 * height // 4)])
    assert [reg.hit(frame, places, *p, circle) for p in (on, beside)] == ["turn", "turn"]
    _at(gui, on)
    assert _fills(gui)
    hover = [_seen(gui, p) for p in (on, beside)]

    _event(gui, "<ButtonPress-1>", *on)

    def same():
        assert not _fills(gui) and _under(gui)
        for point, wanted in zip((on, beside), hover):
            assert np.abs(_seen(gui, point) - wanted).max() <= 2

    same()  # at the press
    _event(gui, "<B1-Motion>", *on, state=0x100)  # a turn of 0 degrees: the draft drawing
    same()
    gui.ctrl._render_viewer_views()  # the full drawing during the drag
    gui.root.update()
    same()
    _event(gui, "<ButtonRelease-1>", *on, state=0x100)
    assert view.picture_tint is None and _fills(gui) and not _under(gui)
    for point, wanted in zip((on, beside), hover):
        assert np.abs(_seen(gui, point) - wanted).max() <= 2


@pytest.mark.parametrize("end", ["release", "escape", "cancel"])
def test_the_tint_hook_goes_with_the_drag(gui, end):  # noqa: F811
    _ready(gui)
    _frame_, at = _points(gui)
    view = gui.views["xy"]
    _at(gui, at["turn"])
    plain = np.array(ImageTk.getimage(view._tk_img))
    _event(gui, "<ButtonPress-1>", *at["turn"])
    assert view.picture_tint is not None
    assert not np.array_equal(np.array(ImageTk.getimage(view._tk_img)), plain)
    if end == "release":
        _event(gui, "<ButtonRelease-1>", *at["turn"], state=0x100)
    elif end == "escape":
        gui.key("<Escape>")
    else:
        gui.ctrl.cancel_registration()
    gui.root.update()
    assert all(v.picture_tint is None for v in gui.views.values())
    assert np.array_equal(np.array(ImageTk.getimage(view._tk_img)), plain) or end == "cancel"


@pytest.mark.parametrize("end", ["apply_registration", "cancel_registration"])
def test_the_picture_goes_with_the_mode(gui, end):  # noqa: F811
    gui.ctrl.set_viewport_layout(layout="1x3")  # the mode holds 2x2 and gives 1x3 back
    _ready(gui)
    _frame_, at = _points(gui)
    _at(gui, at["move"])
    assert _fills(gui) and _picture(gui) is not None
    getattr(gui.ctrl, end)()
    for _ in range(3):
        gui.root.update()
    for plane in gui.views:
        assert not _fills(gui, plane) and _picture(gui, plane) is None


# ----- speed: a canvas of 1000 x 1000 -----

SIDE, HALF, STEPS = 1000, 300.0, 40


class _Stage:
    """One view of 1000 x 1000 (1 mm a pixel) with a frame of 600 x 600 pixels, and the real painting."""

    def __init__(self, root):
        self.root = root
        root.geometry(f"{SIDE}x{SIDE}+0+0")
        self.canvas = tk.Canvas(root, width=SIDE, height=SIDE, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, width=SIDE, height=SIDE)
        self.pictures = [Image.new("RGB", (SIDE, SIDE), (v, v, v)) for v in (60, 70)]
        self.image = ImageTk.PhotoImage(self.pictures[0], master=self.canvas)
        self.canvas.create_image(0, 0, anchor="nw", image=self.image)
        self.picture = self.pictures[0]
        self.matrix = np.eye(4)
        self.draws = 0
        view = self.view = SimpleNamespace(
            _canvas=self.canvas, _render_state=(SIDE, SIDE, 0, 0, SIDE, SIDE), get_canvas_size=lambda: (SIDE, SIDE),
            _raise_direction_labels=lambda: None, picture_tint=None, repaint_picture=self._repaint)
        panel = SimpleNamespace(_views={"xy": view}, tk=root.tk, after_idle=root.after_idle,
                                after_cancel=root.after_cancel)
        callbacks = SimpleNamespace(
            registration_plane_geometry=lambda _p: ((0, 0, 0), (0, 1, 0), (1, 0, 0)),
            registration_matrix=lambda: self.matrix.copy(),
            registration_box=lambda: (np.array([500.0, 500.0, 0.0]), np.array([HALF, HALF, 1.0])),
            registration_drag_begin=lambda: None, registration_drag=self._drag)
        self.handles = RegistrationHandles(panel, callbacks)
        self.handles.on = True
        root.update()
        self.handles.paint("xy")
        root.update()

    def _repaint(self):  # as the viewport
        tint = self.view.picture_tint
        self.image.paste(self.picture if tint is None else tint(self.picture))

    def _drag(self, matrix):  # as the viewer: a new picture, then the marks
        self.matrix = matrix
        self.draws += 1
        self.picture = self.pictures[self.draws % 2]
        self._repaint()
        self.handles.paint("xy")

    def timed(self, action, x, y, state=0):
        began = time.perf_counter()
        action("xy", SimpleNamespace(x=x, y=y, state=state))
        self.root.update()
        return time.perf_counter() - began

    def hovers(self, center):
        self.timed(self.handles.hover, center[0], center[1])
        return statistics.median(self.timed(self.handles.hover, center[0] + i % 20, center[1] + i % 7)
                                 for i in range(STEPS))

    def turn(self):
        def point(i):
            angle = math.radians(2 * i)
            return int(500 + 420 * math.cos(angle)), int(500 + 420 * math.sin(angle))

        self.matrix = np.eye(4)
        self.handles.press("xy", SimpleNamespace(x=point(0)[0], y=point(0)[1], state=0))
        self.root.update()
        assert self.handles._drag["kind"] == "turn"
        times = [self.timed(self.handles.motion, *point(i), state=0x100) for i in range(1, STEPS + 1)]
        self.handles._stop()
        return statistics.median(times)


@pytest.fixture
def stage(gui_gate):
    root = tk.Tk()
    try:
        yield _Stage(root)
    finally:
        close_root(root)


def _on_top(monkeypatch, measure):
    """Seconds the fill adds: the median with it less the median without it."""
    with monkeypatch.context() as patch:
        patch.setattr(reg, "zone_fill", lambda *args: None)
        without = measure()
    return measure() - without, without


def test_the_speed_stage_paints_the_fill(stage):
    stage.hovers((500, 500))
    assert stage.canvas.find_withtag("reghandles:fill")
    stage.turn()
    assert stage.draws and stage.canvas.find_withtag("reghandles:under")
    assert stage.view.picture_tint is None


def test_the_picture_goes_with_the_view(stage):
    stage.handles._bind_views()
    stage.hovers((500, 500))
    assert stage.canvas.registration_fill
    stage.canvas.destroy()
    stage.root.update()
    assert not hasattr(stage.canvas, "registration_fill")


@pytest.mark.speed
@pytest.mark.parametrize("zone,center", [("move", (500, 500)), ("turn", (60, 60))])
def test_speed_of_a_hover_step(stage, monkeypatch, zone, center):
    more, base = _on_top(monkeypatch, lambda: stage.hovers(center))
    numbers = f"F5 hover ({zone}) 1000x1000: {base * 1000:.1f} ms without fill, {more * 1000:+.1f} ms with"
    REPORT_LINES.append(numbers)
    assert more <= 0.005, numbers


@pytest.mark.speed
def test_speed_of_a_turn_drag(stage, monkeypatch):
    more, base = _on_top(monkeypatch, stage.turn)
    numbers = f"F5 turn drag 1000x1000: {base * 1000:.1f} ms without fill, {more * 1000:+.1f} ms with"
    REPORT_LINES.append(numbers)
    assert more <= 0.015, numbers
