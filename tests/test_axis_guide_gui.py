"""The axis guide of the 3D view (notes/G-0018/axis-guide-reqs.md, G1 to G12).

The core tests need no display. The window tests use a real ``MainWindow`` on a phantom (as in
tests/test_paint_tool_gui.py) and run only with a display and BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

import json
import time
import tkinter as tk
from tkinter import font as tkfont

import numpy as np
import pytest

import test_direction_labels as tdl
import test_paint_tool_gui as tpg
from brkraw_viewer.app.services import look_store
from brkraw_viewer.core import axisguide as ag
from brkraw_viewer.core import render3d as r3
from brkraw_viewer.ui.tabs.viewer.axis_guide import COLORS, AxisGuide, shade
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

X, Y, Z = np.eye(3)
# end -> (right, up) of the picture: the slice view of that plane, or its real turn from the other side
VIEWS = {
    (2, 1): (X, Y), (2, -1): (-X, Y),
    (1, -1): (X, Z), (1, 1): (-X, Z),
    (0, -1): (Z, Y), (0, 1): (-Z, Y),
}


# ----- core -----

@pytest.mark.parametrize("end", list(VIEWS))
def test_the_camera_of_each_end(end):
    right, up = VIEWS[end]
    start = r3.Camera(r3.default_camera().dragged(33, -21).rot, 2.0, (0.1, -0.2))
    cam = ag.end_camera(start, end)
    np.testing.assert_allclose(cam.rot[0], right)
    np.testing.assert_allclose(cam.rot[1], -up)
    np.testing.assert_allclose(-cam.rot[2], ag.direction(end))  # the end faces the viewer
    assert np.isclose(np.linalg.det(cam.rot), 1.0)  # a turn, never a mirrored picture
    assert cam.zoom == 2.0 and cam.pan == (0.1, -0.2)


def test_the_z_plus_end_is_the_default_camera_and_a_second_press_turns_over():
    home = r3.default_camera()
    np.testing.assert_allclose(ag.end_camera(home, (2, 1)).rot, home.rot)
    assert ag.faces_viewer(home, (2, 1)) and not ag.faces_viewer(home, (2, -1))
    np.testing.assert_allclose(ag.press_target(home, (2, 1)).rot, ag.end_camera(home, (2, -1)).rot)
    np.testing.assert_allclose(ag.press_target(home, (0, 1)).rot, ag.end_camera(home, (0, 1)).rot)


@pytest.mark.parametrize("end", list(VIEWS))
def test_the_turn_is_a_rotation_all_the_way(end):
    start = r3.default_camera().rot
    target = ag.end_camera(r3.default_camera(), end).rot
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        rot = ag.turn_rotation(start, target, t)
        np.testing.assert_allclose(rot @ rot.T, np.eye(3), atol=1e-9)
        assert np.isclose(np.linalg.det(rot), 1.0)
    np.testing.assert_allclose(ag.turn_rotation(start, target, 0.0), start, atol=1e-9)
    np.testing.assert_allclose(ag.turn_rotation(start, target, 1.0), target, atol=1e-9)


def test_names_and_sizes():
    plain = ag.end_names(None)
    assert plain[(0, 1)] == ("x", True) and plain[(2, -1)] == ("-z", False)
    named = ag.end_names([("L", "R"), ("A", "P"), ("I", "S")])
    assert named[(0, 1)] == ("R", True) and named[(1, -1)] == ("A", True) and named[(1, 1)] == ("P", False)
    large, small = ag.guide_size(500, 500), ag.guide_size(220, 220)
    assert large[0] > small[0] and large[1] > small[1]
    assert ag.guide_size(149, 500) is None and ag.guide_size(500, 149) is None
    assert not large[3] and not small[3]
    # no room left of the icons: under their row, sized by the pane's short side
    assert ag.guide_size(150, 150, taken=170) == (*small[:3], True)
    assert ag.guide_size(226, 249, taken=170) == (*small[:3], True)
    assert ag.guide_size(320, 320, taken=300) == (*large[:3], True)
    assert ag.guide_size(320, 320, taken=240) == (*small[:3], False)


NAME_SETS = {"subject": [("L", "R"), ("P", "A"), ("I", "S")],
             "scanner": [("x-", "x+"), ("y-", "y+"), ("z-", "z+")]}


def _angles():
    """Cameras all around, and many nearly facing each end."""
    home = r3.default_camera()
    for dx in range(-180, 181, 24):
        for dy in range(-180, 181, 24):
            yield home.dragged(dx, dy)
    for end in ag.ENDS:
        facing = ag.end_camera(home, end)
        for dx in range(-40, 41, 4):
            for dy in range(-40, 41, 4):
                yield facing.dragged(dx, dy)


def _enters(line, box):
    """Whether a point of the segment lies inside the box (sampled every quarter pixel)."""
    a, b = np.array(line[0]), np.array(line[1])
    n = int(np.linalg.norm(b - a) * 4) + 2
    p = a + (b - a) * np.linspace(0.0, 1.0, n)[:, None]
    left, top, right, bottom = box
    x, y = p[:, 0], p[:, 1]
    return bool(np.any((x > left + 1e-6) & (x < right - 1e-6) & (y > top + 1e-6) & (y < bottom - 1e-6)))


def _grown(box, gap=2.0):
    return (box[0] - gap, box[1] - gap, box[2] + gap, box[3] + gap)


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@pytest.mark.parametrize("space", list(NAME_SETS))
@pytest.mark.parametrize("arm,radius,font", [(30, 9, 12), (25, 7, 10)])
def test_no_line_enters_a_name_and_no_names_touch_at_any_angle(space, arm, radius, font):
    names = ag.end_names(NAME_SETS[space])
    chars = {end: (0.7 * font * len(names[end][0]), 0.75 * font) for end in ag.ENDS}
    lines = {end: (chars[end][0], 1.35 * font) for end in ag.ENDS}  # the text boxes the lines keep off
    c = (50.0, 50.0)
    drawn = off_center = 0
    for camera in _angles():
        items = ag.projected_ends(camera, c, arm)
        centered = ag.centered_end(items, c, radius)
        shown = ag.shown_names(items, chars, centered)
        assert items[-1][0] in shown  # the nearest name is always there
        if centered is not None:
            assert centered in shown and ag.opposite(centered) not in shown
            off_center += any(e == centered and np.hypot(x - c[0], y - c[1]) > 3 for e, x, y, _d in items)
        order = [end for end, *_ in reversed(items) if end in shown]
        for i, far in enumerate(order):
            assert not any(_overlap(_grown(shown[far], 1.0), shown[near]) for near in order[:i])
        boxes = [ag.name_box(x, y, lines[end]) for end, x, y, _d in items if end in shown]
        for _end, x, y, _depth in items:
            line = ag.cut_line(c, (x, y), radius - 1, boxes)
            if line is None:
                continue
            drawn += 1
            assert np.linalg.norm(np.subtract(*line)) >= 1.0 - 1e-9
            assert not any(_enters(line, _grown(box)) for box in boxes)
    assert drawn and off_center


@pytest.mark.parametrize("space", list(NAME_SETS))
@pytest.mark.parametrize("side", [500, 220])
def test_a_three_quarter_view_shows_all_six_names(space, side):
    arm, radius, font, _below = ag.guide_size(side, side)
    names = ag.end_names(NAME_SETS[space])
    chars = {end: (0.7 * font * len(names[end][0]), ag.NAME_HEIGHT * font) for end in ag.ENDS}
    c = (50.0, 50.0)
    items = ag.projected_ends(r3.default_camera().dragged(90, 70), c, arm)
    assert set(ag.shown_names(items, chars, ag.centered_end(items, c, radius))) == set(ag.ENDS)


def test_a_line_keeps_its_outer_part_and_a_vanished_one_is_not_drawn():
    np.testing.assert_allclose(ag.cut_line((0, 0), (40, 0), 8, []), ((0, 0), (32, 0)))
    np.testing.assert_allclose(ag.cut_line((0, 0), (40, 0), 8, [(10, -5, 16, 5)]), ((18, 0), (32, 0)))
    np.testing.assert_allclose(ag.cut_line((0, 0), (40, 0), 8, [(-5, -5, 5, 5), (30, -5, 50, 5)]), ((7, 0), (28, 0)))
    assert ag.cut_line((0, 0), (20, 0), 6, [(-6, -7, 6, 7), (10, -7, 30, 7)]) is None
    assert ag.cut_line((0, 0), (5, 0), 8, []) is None


# ----- the window -----

@pytest.mark.parametrize("space", list(NAME_SETS))
@pytest.mark.parametrize("side", [500, 220])
def test_a_three_quarter_view_draws_all_six_names_with_the_real_fonts(tk_roots, space, side):
    canvas = tk.Canvas(tk_roots(), width=side, height=side)
    guide = AxisGuide(canvas)  # draw() measures the names with the fonts of this display
    names = ag.end_names(NAME_SETS[space])
    camera = r3.default_camera().dragged(90, 70)
    guide.draw(camera, names, (0, 0, 0), (side, side), (0, 0), None)
    texts = [i for i in canvas.find_withtag("axis_guide") if canvas.type(i) == "text"]
    assert sorted(canvas.itemcget(i, "text") for i in texts) == sorted(name for name, _positive in names.values())
    assert {end for end, *_ in guide.ends} == set(ag.ENDS)
    font = ag.guide_size(side, side)[2]  # the tier of this pane side
    assert {int(canvas.tk.splitlist(canvas.itemcget(i, "font"))[1]) for i in texts} == {-font}


def _show_3d(g):
    base = next(r["id"] for r in g.ctrl.viewer_layer_rows() if r["base"])
    g.ctrl.on_viewer_layer_3d(base, mode="MIP")
    g.root.update()
    pane = g.right.pane3d
    assert g.pump(lambda: pane.wait_idle(5.0) and pane.rendered >= 1 and pane.guide.ends
                  and pane._resize_job is None, 15.0)
    return pane


def _settle(g, pane):
    assert g.pump(lambda: pane._turn is None, 5.0)
    assert g.pump(lambda: pane.wait_idle(5.0) and pane.last_quality == "full" and pane._resize_job is None, 15.0)


def _at(pane, end):
    x, y = next((x, y) for e, x, y, _r in pane.guide.ends if e == end)
    return int(round(x)), int(round(y))


_CLOCK = [1000]


def _click(pane, xy):
    _CLOCK[0] += 5000  # separate clicks, not a double click
    pane._canvas.event_generate("<ButtonPress-1>", x=xy[0], y=xy[1], time=_CLOCK[0])
    pane._canvas.event_generate("<ButtonRelease-1>", x=xy[0], y=xy[1], time=_CLOCK[0] + 10)


def _texts(pane):
    cv = pane._canvas
    return [cv.itemcget(i, "text") for i in cv.find_withtag("axis_guide") if cv.type(i) == "text"]


def _items(pane, end, kind):
    cv = pane._canvas
    tag = f"axis_guide_{end[0]}{'p' if end[1] > 0 else 'n'}"
    return [i for i in cv.find_withtag(tag) if cv.type(i) == kind]


def _letter(pane, end):
    return _items(pane, end, "text")[0]


def _fill(pane, end):
    return pane._canvas.itemcget(_letter(pane, end), "fill")


def _pixels(pane, end):
    return -int(pane._canvas.tk.splitlist(pane._canvas.itemcget(_letter(pane, end), "font"))[1])


def _rgb(color):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def test_the_guide_stands_top_left_only_with_a_picture(gui):
    gui.root.update()
    pane = gui.right.pane3d
    assert not pane._canvas.find_withtag("axis_guide")
    _show_3d(gui)
    cv = pane._canvas
    x0, y0, x1, y1 = cv.bbox("axis_guide")
    assert x0 >= 0 and y0 >= 0 and x1 < pane.winfo_width() / 2 and y1 < pane.winfo_height() / 2
    assert x1 < pane._corner.winfo_x()
    items = cv.find_all()
    assert items.index(pane._canvas_id) < items.index(cv.find_withtag("axis_guide")[0])  # over the picture
    kinds = [cv.type(i) for i in cv.find_withtag("axis_guide")]
    assert set(kinds) == {"line", "text"}  # thin lines and letters: no discs, no rings
    # the default view looks along z: both z lines have no length and the far z letter is behind the near one
    assert kinds.count("line") == 4 and kinds.count("text") == 5
    assert _items(pane, (2, 1), "text") and not _items(pane, (2, -1), "text")
    for axis, color in enumerate(COLORS[:2]):  # negative ends: the dim color, letter and line
        low, high = _fill(pane, (axis, -1)), _fill(pane, (axis, 1))
        assert low == shade(color, (0, 0, 0)) and high == color and sum(_rgb(low)) < sum(_rgb(high))
        for sign in (1, -1):
            line = _items(pane, (axis, sign), "line")[0]
            assert cv.itemcget(line, "fill") == _fill(pane, (axis, sign))
            _sx, _sy, ex, ey = cv.coords(line)
            cx, cy = cv.coords(_letter(pane, (2, 1)))  # the facing end stands on the center
            end_x, end_y = _at(pane, (axis, sign))
            reach = np.hypot(end_x - cx, end_y - cy)
            assert 0.5 * reach < np.hypot(ex - cx, ey - cy) < reach - 4  # stops just before its letter
    assert len({r for _end, _x, _y, r in pane.guide.ends}) == 1  # the press areas are all the same
    x, y = _at(pane, (0, -1))
    r = next(r for end, _x, _y, r in pane.guide.ends if end == (0, -1))
    assert pane.guide.hit(x - r, y) == (0, -1)  # beside the letter, inside the press area
    base = next(r["id"] for r in gui.ctrl.viewer_layer_rows() if r["base"])
    gui.ctrl.on_viewer_layer_3d(base, mode="Off")
    gui.root.update()
    assert not cv.find_withtag("axis_guide") and pane.guide.ends == []


def _name_boxes(pane, characters=False):
    """The boxes of the drawn names, measured from their fonts; of the text line or of the characters alone."""
    cv = pane._canvas
    out = {}
    for item in cv.find_withtag("axis_guide"):
        if cv.type(item) == "text":
            font = tkfont.Font(root=cv, font=cv.itemcget(item, "font"))
            x, y = cv.coords(item)
            pixels = -int(cv.tk.splitlist(cv.itemcget(item, "font"))[1])
            height = ag.NAME_HEIGHT * pixels if characters else font.metrics("linespace")
            size = (font.measure(cv.itemcget(item, "text")), height)
            out[cv.itemcget(item, "text")] = ag.name_box(x, y, size)
    return out


def _lines(pane):
    cv = pane._canvas
    coords = [cv.coords(i) for i in cv.find_withtag("axis_guide") if cv.type(i) == "line"]
    return [((x0, y0), (x1, y1)) for x0, y0, x1, y1 in coords]


def _assert_no_line_enters_a_name(pane):
    for name, box in _name_boxes(pane).items():
        for line in _lines(pane):
            assert not _enters(line, _grown(box, 1.9)), name  # the canvas rounds its coordinates


def _assert_clear(pane):
    _assert_no_line_enters_a_name(pane)
    boxes = list(_name_boxes(pane, characters=True).items())
    for i, (name, box) in enumerate(boxes):
        for other, far in boxes[i + 1:]:
            assert not _overlap(box, far), (name, other)


def test_a_pressed_negative_end_stands_clear_in_the_center(gui):
    pane = _show_3d(gui)
    _click(pane, _at(pane, (0, -1)))
    _settle(gui, pane)
    assert _fill(pane, (0, -1)) == COLORS[0]  # dim elsewhere, full where it faces the viewer
    assert not _items(pane, (0, 1), "text")  # the one behind it
    assert len(_lines(pane)) == 4  # none for the end itself or the one behind it
    _assert_clear(pane)


@pytest.mark.parametrize("space", list(NAME_SETS))
def test_nearly_facing_no_line_and_no_name_runs_into_a_name(gui, monkeypatch, space):
    pane = _show_3d(gui)
    _settle(gui, pane)
    monkeypatch.setattr(pane, "guide_names", lambda: ag.end_names(NAME_SETS[space]))
    for dx, dy in ((0, 0), (6, 4), (14, 8), (-20, 0), (0, 22), (24, -18), (40, 30)):
        pane.camera = r3.default_camera().dragged(dx, dy)
        pane._draw_guide()
        _assert_clear(pane)
    x, y = _at(pane, (0, -1))
    pane._canvas.event_generate("<Motion>", x=x, y=y)  # the larger name under the pointer keeps the lines off too
    _assert_no_line_enters_a_name(pane)


def test_a_narrow_2x2_cell_puts_the_guide_under_the_icons(gui):
    gui.root.geometry("1200x800")
    gui.ctrl.set_viewport_layout(layout="2x2")
    gui.pump(lambda: False, 0.5)  # let the layout settle; the window's minimum width may exceed the asked one
    pane = _show_3d(gui)
    _settle(gui, pane)
    cv, corner = pane._canvas, pane._corner
    assert min(pane.winfo_width(), pane.winfo_height()) >= 150
    beside = 2 * (25 + 7 + ag.MARGIN)  # width the small guide needs left of the icons

    def check():
        x0, y0, x1, y1 = cv.bbox("axis_guide")
        assert len(pane.guide.ends) == len(_texts(pane)) == 5 and x0 >= 0 and y1 < pane.winfo_height()
        icons_bottom = corner.winfo_y() + corner.winfo_height()
        if pane.winfo_width() - corner.winfo_reqwidth() < beside:
            assert y0 >= icons_bottom
        assert x1 < corner.winfo_x() or y0 >= icons_bottom  # no icon is covered
        for end, x, y, _r in pane.guide.ends:  # drawn and pressed at the same place
            for item in _items(pane, end, "text"):
                np.testing.assert_allclose(cv.coords(item), (x, y), atol=1.0)

    check()
    # whatever the fonts of this display: wider icons leave no room beside them
    for spaces in range(30, 600, 30):
        pane.buttons["reset"].configure(text="Reset" + " " * spaces)
        gui.root.update()
        if pane.winfo_width() - corner.winfo_reqwidth() < beside:
            break
    pane.request("full")
    _settle(gui, pane)
    assert pane.winfo_width() - corner.winfo_reqwidth() < beside
    check()
    assert cv.bbox("axis_guide")[1] >= corner.winfo_y() + corner.winfo_height()
    xy = _at(pane, (0, 1))
    target = ag.press_target(pane.camera, pane.guide.hit(*xy))
    _click(pane, xy)
    _settle(gui, pane)
    np.testing.assert_allclose(pane.camera.rot, target.rot, atol=1e-9)


def test_the_guide_turns_with_the_drag_and_nearer_ends_lie_over(gui):
    pane = _show_3d(gui)
    cv = pane._canvas
    before = {end: (x, y) for end, x, y, _r in pane.guide.ends}
    w, h = pane.winfo_width(), pane.winfo_height()
    cv.event_generate("<ButtonPress-1>", x=w // 2, y=h // 2)
    cv.event_generate("<B1-Motion>", x=w // 2 + 90, y=h // 2 + 70, state=0x100)
    assert {end: (x, y) for end, x, y, _r in pane.guide.ends} != before  # at once, before any picture arrived
    cv.event_generate("<ButtonRelease-1>", x=w // 2 + 90, y=h // 2 + 70)
    ends = {end: np.array([x, y]) for end, x, y, _r in pane.guide.ends}
    assert set(ends) == set(ag.ENDS)  # a three-quarter view: all names stand apart
    center = (ends[(0, 1)] + ends[(0, -1)]) / 2.0
    arm = np.linalg.norm(ends[(0, 1)] - center) / np.linalg.norm((pane.camera.rot @ X)[:2])
    for end, xy in ends.items():
        np.testing.assert_allclose(xy - center, arm * (pane.camera.rot @ ag.direction(end))[:2], atol=1e-6)
    items = cv.find_all()
    order = sorted(ag.ENDS, key=lambda e: -(pane.camera.rot @ ag.direction(e))[2])
    drawn = [[items.index(i) for i in cv.find_withtag(f"axis_guide_{a}{'p' if s > 0 else 'n'}")] for a, s in order]
    drawn = [group for group in drawn if group]
    assert all(max(far) < min(near) for far, near in zip(drawn, drawn[1:]))


@pytest.mark.parametrize("space", ["subject_ras", "scanner"])
@pytest.mark.parametrize("affine_name", ["negative_x", "permuted", "oblique"])
def test_the_names_agree_with_the_slice_views(monkeypatch, tmp_path, gui_gate, affine_name, space):
    g, stores = tdl._make_gui(monkeypatch, tmp_path, tdl._Scan(tdl._slab_data(0, 4), tdl.AFFINES[affine_name]), space)
    try:
        pane = _show_3d(g)
        names = pane.guide_names()
        for plane, (col, row) in tdl.PLANE_AXES.items():
            texts = g.views[plane].direction_label_texts()
            assert texts == {"left": names[(col, -1)][0], "right": names[(col, 1)][0],
                             "bottom": names[(row, -1)][0], "top": names[(row, 1)][0]}, plane
        every = {"R", "L", "A", "P", "S", "I"} if space == "subject_ras" else {"x+", "x-", "y+", "y-", "z+", "z-"}
        assert {name for name, _positive in names.values()} == every
        assert set(_texts(pane)) == {names[end][0] for end in ag.ENDS if end != (2, -1)}  # (2, -1) is covered
        g.ctrl._viewer_raw_affine = None  # no usable affine: the array axes
        pane.request("full")
        assert set(_texts(pane)) == {"x", "-x", "y", "-y", "z"}
    finally:
        tpg._destroy_root(g.root)
        for s in stores:
            s.clear()


@pytest.mark.parametrize("end", [(0, 1), (0, -1), (1, 1), (1, -1), (2, -1)])
def test_a_press_on_an_end_turns_there_and_keeps_zoom_and_pan(gui, end):
    pane = _show_3d(gui)
    pane.camera = r3.Camera(r3.default_camera().dragged(90, 70).rot, 1.5, (0.05, 0.02))  # all six names apart
    pane.request("full")
    xy = _at(pane, end)
    pressed = pane.guide.hit(*xy)  # of overlapping ends the nearest one
    target = ag.press_target(pane.camera, pressed)
    _click(pane, xy)
    assert pane._drag is None
    _settle(gui, pane)
    np.testing.assert_allclose(pane.camera.rot, target.rot, atol=1e-9)
    assert pane.camera.zoom == 1.5 and pane.camera.pan == (0.05, 0.02)


def test_the_facing_end_turns_to_the_opposite_side(gui):
    pane = _show_3d(gui)
    center = _at(pane, (2, 1))
    assert pane.guide.hit(*center) == (2, 1)
    _click(pane, center)
    _settle(gui, pane)
    np.testing.assert_allclose(pane.camera.rot, ag.end_camera(pane.camera, (2, -1)).rot, atol=1e-9)
    _click(pane, _at(pane, (2, -1)))
    _settle(gui, pane)
    np.testing.assert_allclose(pane.camera.rot, r3.default_camera().rot, atol=1e-9)


def test_the_turn_is_animated_reduced_and_the_full_picture_follows(gui, monkeypatch):
    pane = _show_3d(gui)
    _settle(gui, pane)
    asked = []
    real = pane.request

    def request(quality):
        asked.append((quality, pane.camera.rot.copy(), pane._turn is not None))
        real(quality)

    monkeypatch.setattr(pane, "request", request)
    began = time.perf_counter()
    _click(pane, _at(pane, (0, 1)))
    assert pane._turn is not None
    assert gui.pump(lambda: pane._turn is None, 5.0)
    assert time.perf_counter() - began >= 0.18
    _settle(gui, pane)
    target = ag.end_camera(pane.camera, (0, 1)).rot
    start = r3.default_camera().rot
    assert all(q == "fast" for q, _rot, turning in asked if turning)
    assert any(not np.allclose(rot, target) and not np.allclose(rot, start) for _q, rot, _t in asked)
    assert asked[-1][0] == "full" and np.allclose(asked[-1][1], target)


@pytest.mark.parametrize("what", ["drag", "wheel", "double", "reset", "scene", "close"])
def test_these_end_a_running_turn_without_an_error(gui, what):
    pane = _show_3d(gui)
    errors = []
    gui.root.report_callback_exception = lambda *exc: errors.append(exc)
    cv = pane._canvas
    w, h = pane.winfo_width(), pane.winfo_height()
    _click(pane, _at(pane, (0, 1)))
    target = pane._turn[1].rot.copy()
    if what == "drag":
        cv.event_generate("<ButtonPress-1>", x=w // 2, y=h // 2, time=90000)
        cv.event_generate("<B1-Motion>", x=w // 2 + 20, y=h // 2, state=0x100)
        cv.event_generate("<ButtonRelease-1>", x=w // 2 + 20, y=h // 2)
    elif what == "wheel":
        cv.event_generate("<Button-4>", x=w // 2, y=h // 2)
    elif what == "double":
        for t in (90000, 90100):
            cv.event_generate("<ButtonPress-1>", x=w // 2, y=h // 2, time=t)
            cv.event_generate("<ButtonRelease-1>", x=w // 2, y=h // 2, time=t + 10)
    elif what == "reset":
        pane.buttons["reset"].event_generate("<Button-1>")
    elif what == "scene":
        pane.set_scene_provider(pane._provider, ("another",))
    else:
        pane.destroy()
    assert pane._turn is None and pane._turn_job is None
    gui.pump(lambda: False, 0.5)
    assert not errors
    if what in ("double", "reset"):
        np.testing.assert_allclose(pane.camera.rot, r3.default_camera().rot)
    if what == "scene":
        np.testing.assert_allclose(pane.camera.rot, target)


def test_a_double_click_on_an_end_does_not_reset_the_view(gui):
    pane = _show_3d(gui)
    cv = pane._canvas
    x, y = _at(pane, (0, 1))
    cv.event_generate("<ButtonPress-1>", x=x, y=y, time=90000)
    target = pane._turn[1].rot.copy()
    cv.event_generate("<ButtonRelease-1>", x=x, y=y, time=90010)
    assert gui.pump(lambda: pane._turn is None, 5.0)  # the end has left the pointer
    under = pane.guide.hit(x, y)  # another end stands there now: the second click is a press on it
    assert under not in (None, (0, 1))
    expect = ag.press_target(pane.camera, under).rot
    cv.event_generate("<ButtonPress-1>", x=x, y=y, time=90100)
    cv.event_generate("<ButtonRelease-1>", x=x, y=y, time=90110)
    _settle(gui, pane)
    np.testing.assert_allclose(pane.camera.rot, expect, atol=1e-9)
    # nothing of the guide under the second click (here: switched off between the two): still no reset
    pane.set_axis_guide(False)
    cv.event_generate("<ButtonPress-1>", x=x, y=y, time=90200)
    np.testing.assert_allclose(pane.camera.rot, expect, atol=1e-9)
    assert not np.allclose(target, expect)


def test_a_drag_from_an_end_does_not_rotate_and_elsewhere_the_mouse_is_as_before(gui):
    pane = _show_3d(gui)
    cv = pane._canvas
    x, y = _at(pane, (0, 1))
    cv.event_generate("<ButtonPress-1>", x=x, y=y, time=90000)
    target = pane._turn[1].rot.copy()
    cv.event_generate("<B1-Motion>", x=x + 60, y=y + 60, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=x + 60, y=y + 60)
    _settle(gui, pane)
    np.testing.assert_allclose(pane.camera.rot, target, atol=1e-9)
    x, y = _at(pane, (1, 1))
    cv.event_generate("<ButtonPress-3>", x=x, y=y)  # the right button pans, also over the guide
    cv.event_generate("<B3-Motion>", x=x + 30, y=y, state=0x400)
    cv.event_generate("<ButtonRelease-3>", x=x + 30, y=y)
    assert pane.camera.pan[0] > 0 and np.allclose(pane.camera.rot, target)


def test_the_pointer_over_an_end_shows_a_hand_and_marks_it(gui):
    pane = _show_3d(gui)
    cv = pane._canvas
    dim, size = _fill(pane, (0, -1)), _pixels(pane, (0, -1))
    assert pane.guide_names()[(0, -1)][0] in _texts(pane) and dim != COLORS[0]
    x, y = _at(pane, (0, -1))
    cv.event_generate("<Motion>", x=x, y=y)
    assert str(cv.cget("cursor")) == "hand2"
    assert _fill(pane, (0, -1)) == COLORS[0] and _pixels(pane, (0, -1)) > size
    assert cv.itemcget(_items(pane, (0, -1), "line")[0], "fill") == COLORS[0]
    cv.event_generate("<Motion>", x=pane.winfo_width() // 2, y=pane.winfo_height() // 2)
    assert str(cv.cget("cursor")) == ""
    assert _fill(pane, (0, -1)) == dim and _pixels(pane, (0, -1)) == size
    cv.event_generate("<Motion>", x=_at(pane, (0, 1))[0], y=_at(pane, (0, 1))[1])
    assert _fill(pane, (0, 1)) == COLORS[0] and _pixels(pane, (0, 1)) > size  # a positive end: larger


def test_the_place_of_a_left_out_name_is_not_a_button(gui, monkeypatch):
    pane = _show_3d(gui)
    _settle(gui, pane)
    cv = pane._canvas
    seen = []  # where the guide puts all six ends, drawn or not
    real = ag.projected_ends

    def projected(*args):
        seen.append(real(*args))
        return seen[-1]

    monkeypatch.setattr(ag, "projected_ends", projected)
    # nearly facing z+: its name covers that of z-, which is left out; find a turn that leaves its place free
    for dx, dy in ((dx, dy) for dx in range(0, 61, 2) for dy in range(0, 61, 2)):
        pane.camera = r3.default_camera().dragged(dx, dy)
        pane._draw_guide()
        ends = {end: np.array([x, y]) for end, x, y, _r in pane.guide.ends}
        if (2, -1) in ends or (2, 1) not in ends:
            continue
        place = next(np.array([x, y]) for end, x, y, _d in seen[-1] if end == (2, -1))
        radius = pane.guide.ends[0][3]
        if all(np.linalg.norm(place - xy) > radius + 2 for xy in ends.values()):  # beyond hit and rounding
            break
    else:
        pytest.fail("no view with the place of the left-out z- clear of every other end")
    x, y = (int(round(v)) for v in place)
    assert pane.guide.hit(x, y) is None
    cv.event_generate("<Motion>", x=x, y=y)
    assert str(cv.cget("cursor")) == ""
    before = pane.camera.rot.copy()
    cv.event_generate("<ButtonPress-1>", x=x, y=y, time=90000)
    assert pane._turn is None and pane._drag is not None  # a normal drag
    cv.event_generate("<B1-Motion>", x=x + 30, y=y + 10, state=0x100)
    assert not np.allclose(pane.camera.rot, before)
    cv.event_generate("<ButtonRelease-1>", x=x + 30, y=y + 10)


def test_the_dim_ends_follow_a_white_background(gui):
    pane = _show_3d(gui)
    gui.ctrl.on_viewer_background_change("white")
    gui.root.update()
    assert gui.pump(lambda: pane.wait_idle(5.0) and pane._scene is not None
                    and pane._scene.settings.background == (255, 255, 255), 15.0)
    fill = _fill(pane, (0, -1))
    assert fill == shade(COLORS[0], (255, 255, 255)) and sum(_rgb(fill)) > sum(_rgb(COLORS[0]))
    assert _fill(pane, (0, 1)) == COLORS[0]


def test_the_menu_item_hides_the_guide_and_the_look_keeps_it(gui, monkeypatch, tmp_path):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "conf"))
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda self, *a, **k: None)
    pane = _show_3d(gui)
    _settle(gui, pane)
    drawn = pane.rendered
    pane.buttons["menu"].event_generate("<Button-1>")
    assert pane.guide_var.get() is True
    pane._menu.invoke("Axis guide")
    assert pane.guide_var.get() is False and not pane._canvas.find_withtag("axis_guide")
    gui.pump(lambda: False, 0.2)
    assert pane.rendered == drawn  # no extra render
    assert gui.ctrl.capture_look()["view3d"]["axis_guide"] is False
    gui.ctrl.save_viewer_preset("no guide")
    pane._menu.invoke("Axis guide")
    assert len(pane.guide.ends) == 5  # the default view: z- is behind z+
    assert gui.ctrl.apply_viewer_preset("no guide") is True
    assert pane.guide_var.get() is False
    gui.ctrl.reset_viewer_look()
    assert pane.guide_var.get() is True


def test_a_look_of_0_6_0b4_loads_without_an_error(gui, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "conf"))
    path = look_store.preset_path("old")
    path.parent.mkdir(parents=True)
    look = {"view3d": {"mode": "MIP", "tf": None, "glass": False, "quality": "full"}}
    path.write_text(json.dumps({"version": 1, "look": look}), encoding="utf-8")
    assert gui.ctrl.apply_viewer_preset("old") is True
    assert gui.right.pane3d.guide_var.get() is True
    assert "Saved viewer look" not in caplog.text and "Ignoring the saved" not in caplog.text


def test_the_snapshot_and_the_movie_have_no_guide(gui, tmp_path):
    pane = _show_3d(gui)
    with_guide = tmp_path / "with.png"
    pane.snapshot(str(with_guide))
    frame = gui.right._movie_3d()()
    pane.set_axis_guide(False)
    without = tmp_path / "without.png"
    pane.snapshot(str(without))
    assert with_guide.read_bytes() == without.read_bytes()
    np.testing.assert_array_equal(frame, gui.right._movie_3d()())
