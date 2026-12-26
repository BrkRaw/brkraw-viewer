"""Viewer 0.6.0b3 polish: Full load on the Frame line (D1), direction labels above the crosshair (D2).

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1.
"""

from __future__ import annotations

import numpy as np

from test_paint_tool_gui import gui  # noqa: F401  (fixture)


def _on_frame_line(right):
    return right._load_box.winfo_manager() == "pack" and not right._load_wrapped


def test_load_box_is_left_of_frame_in_the_main_window_without_slider(gui):
    gui.root.geometry("1310x900+0+0")  # 1280 plus the fold strip
    right = gui.right
    right.set_ranges(x=8, y=8, z=4, frames=900, slicepacks=1)
    right.set_extra_dims([], [])
    right.set_load_state({"mode": "preview", "frames": 900})
    gui.root.update()
    assert _on_frame_line(right)
    assert right._load_box.winfo_rootx() < right._frame_name_label.winfo_rootx()
    length = int(right._frame_scale.cget("length"))
    assert 70 <= length <= 160
    bar = right._bottom_bar
    button = right.save_movie_button
    assert button.winfo_rootx() + button.winfo_width() <= bar.winfo_rootx() + bar.winfo_width()
    right.set_load_state({"mode": "none"})
    gui.root.update()
    assert int(right._frame_scale.cget("length")) == 160


def _vp(gui):
    vp = gui.views["xy"]
    vp.set_direction_labels({"left": "L", "right": "R", "top": "A", "bottom": "P"})
    vp.set_view(base=np.random.rand(16, 16).astype(np.float32), show_crosshair=True, crosshair=(8, 8))
    gui.root.update()
    return vp


def _check_stack(vp):
    canvas = vp._canvas
    order = {i: n for n, i in enumerate(canvas.find_all())}
    lines = [i for i in order if canvas.type(i) == "line"]
    assert lines
    rects = [i for i in order if canvas.type(i) == "rectangle" and "dirlabel" in canvas.gettags(i)]
    texts = vp.direction_label_items()
    assert len(rects) == len(texts) == 4
    for t in texts.values():
        bx = canvas.bbox(t)
        mine = [
            r for r in rects
            if canvas.coords(r)[0] <= bx[0] and canvas.coords(r)[2] >= bx[2]
            and canvas.coords(r)[1] <= bx[1] and canvas.coords(r)[3] >= bx[3]
        ]
        assert mine
        assert all(order[r] > order[ln] for r in mine for ln in lines)
        assert order[t] > max(order[r] for r in mine)


def test_direction_label_boxes_are_above_the_crosshair_also_after_a_move(gui):
    vp = _vp(gui)
    _check_stack(vp)
    vp.set_view(base=np.random.rand(16, 16).astype(np.float32), show_crosshair=True, crosshair=(3, 12))
    gui.root.update()
    _check_stack(vp)
    assert set(vp.direction_label_texts()) == {"left", "right", "top", "bottom"}


def test_direction_labels_off_removes_text_and_rectangle(gui):
    vp = _vp(gui)
    vp.set_direction_labels(None)
    vp.set_view(base=np.random.rand(16, 16).astype(np.float32), show_crosshair=True, crosshair=(8, 8))
    gui.root.update()
    assert vp.direction_label_items() == {}
    assert not vp._canvas.find_withtag("dirlabel")
