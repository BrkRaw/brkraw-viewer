"""Registration maths (``core.registration``) and the layer's transform (``core.layers``): no Tk.

Acceptance A3 to A6 of the registration mode: handles, numbers, undo, Fit, the files and the one resampling.
"""
from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.core import registration as reg
from brkraw_viewer.core.layers import Layer, LayerError, LayerStack

SHAPE = (10, 8, 6)
AFFINE = np.array([[0.5, 0, 0, -2.0], [0, 0.5, 0, 1.0], [0, 0, 1.0, 3.0], [0, 0, 0, 1.0]])
BOX = reg.world_box(SHAPE, AFFINE)
# an xy view: 10 pixels per mm, x to the right, y up, world (0, 0) at canvas (200, 200)
VIEW = reg.ViewMap(np.array([-20.0, 20.0, 3.0]), np.array([0.1, 0, 0]), np.array([0, -0.1, 0]))
CANVAS = (400, 400)


def _frame(matrix=np.eye(4)):
    frame = reg.view_frame(matrix, BOX, VIEW)
    return frame, reg.handles(frame, CANVAS)


def _hit(frame, places, x, y):
    return reg.hit(frame, places, x, y, reg.move_circle(frame, CANVAS))


def test_world_box_counts_whole_voxels():
    center, half = BOX
    assert np.allclose(center, (0.25, 2.75, 5.5)) and np.allclose(half, (2.5, 2.0, 3.0))


@pytest.mark.parametrize("turn", [(0, 0, 0), (10, -20, 30), (0, 90, 0), (-170, 45, 120)])
def test_numbers_and_matrix_agree_about_the_center(turn):
    center = BOX[0]
    matrix = reg.with_numbers(np.eye(4), center, move=(1, -2, 3), turn=turn, size=(110, 90, 200))
    got = reg.numbers(matrix, center)
    assert np.allclose(got["move"], (1, -2, 3)) and np.allclose(got["size"], (110, 90, 200))
    again = reg.with_numbers(np.eye(4), center, **got)
    assert np.allclose(again, matrix)
    assert np.allclose(matrix[:3, :3] @ center + matrix[:3, 3], center + (1, -2, 3))  # about the center


def test_shear_and_mirror_of_a_loaded_matrix_are_kept():
    center = BOX[0]
    matrix = np.eye(4)
    matrix[:3, :3] = [[-1.0, 0.3, 0.0], [0.0, 1.2, 0.1], [0.0, 0.0, 0.8]]
    same = reg.with_numbers(matrix, center, **reg.numbers(matrix, center))
    assert np.allclose(same, matrix)


def test_a_size_of_zero_is_refused():
    with pytest.raises(ValueError, match="size"):
        reg.with_numbers(np.eye(4), BOX[0], size=(100, 0, 100))


def test_each_handle_is_hit_where_it_is():
    frame, places = _frame()
    for name, (x, y) in places.items():
        assert _hit(frame, places, x, y) == name
    assert _hit(frame, places, *frame.center) == "move"
    assert _hit(frame, places, frame.center[0] + 100, frame.center[1]) == "turn"


def test_handles_stay_on_the_canvas_for_a_layer_larger_than_the_view():
    frame = reg.view_frame(reg.with_numbers(np.eye(4), BOX[0], size=(5000, 5000, 100)), BOX, VIEW)
    places = reg.handles(frame, CANVAS)
    assert all(0 <= x <= 400 and 0 <= y <= 400 for x, y in places.values())


def test_drag_inside_moves_in_the_plane_and_shift_is_finer():
    frame, _ = _frame()
    start = tuple(frame.center)
    end = (start[0] + 30, start[1] + 10)
    matrix = reg.drag("move", np.eye(4), BOX, VIEW, start, end)
    assert np.allclose(reg.numbers(matrix, BOX[0])["move"], (3.0, -1.0, 0.0))
    fine = reg.drag("move", np.eye(4), BOX, VIEW, start, end, fine=True)
    assert np.allclose(reg.numbers(fine, BOX[0])["move"], (0.3, -0.1, 0.0))


def test_side_handle_stretches_one_direction_and_corner_both():
    frame, places = _frame()
    x, y = places["a+"]
    half = x - frame.center[0]
    matrix = reg.drag("a+", np.eye(4), BOX, VIEW, (x, y), (x + half, y + 7))
    assert np.allclose(reg.numbers(matrix, BOX[0])["size"], (200, 100, 100))
    assert np.allclose(reg.numbers(matrix, BOX[0])["move"], 0)  # about the center
    x, y = places["++"]
    dx, dy = x - frame.center[0], y - frame.center[1]
    both = reg.drag("++", np.eye(4), BOX, VIEW, (x, y), (x + dx * 0.5, y - dy * 0.5))
    assert np.allclose(reg.numbers(both, BOX[0])["size"], (150, 50, 100))


def test_a_drag_outside_turns_in_the_plane():
    frame, places = _frame()
    cx, cy = frame.center
    radius = 60.0
    top = (cx, cy - radius)
    assert _hit(frame, places, *top) == "turn"
    matrix = reg.drag("turn", np.eye(4), BOX, VIEW, top, (cx + radius, cy))  # a quarter, clockwise
    got = reg.numbers(matrix, BOX[0])
    assert np.allclose(got["turn"], (0, 0, -90), atol=1e-6) and np.allclose(got["move"], 0, atol=1e-9)
    fine = reg.drag("turn", np.eye(4), BOX, VIEW, top, (cx + radius, cy), fine=True)
    assert np.allclose(reg.numbers(fine, BOX[0])["turn"], (0, 0, -9))
    a_little = reg.drag("turn", np.eye(4), BOX, VIEW, top, (cx + radius / 2, cy - radius * 0.866))
    assert reg.numbers(a_little, BOX[0])["turn"][2] == pytest.approx(-30, abs=0.1)


def test_fit_centers_and_box_sizes():
    target = (np.array([10.0, 0.0, -1.0]), np.array([5.0, 1.0, 6.0]))
    matrix = reg.fit(BOX, target, BOX[0])
    corners = np.array([BOX[0] + BOX[1] * s for s in (-1, 1)])
    moved = corners @ matrix[:3, :3].T + matrix[:3, 3]
    assert np.allclose(moved[0], target[0] - target[1]) and np.allclose(moved[1], target[0] + target[1])


def test_content_box_is_the_box_of_the_labeled_voxels():
    mask = np.zeros(SHAPE, np.uint8)
    assert reg.content_box(mask, AFFINE) is None
    mask[2:4, 1:5, 3] = 1
    center, half = reg.content_box(mask, AFFINE)
    assert np.allclose(center, (-0.75, 2.25, 6.0)) and np.allclose(half, (0.5, 1.0, 0.5))


def test_history_undo_and_redo():
    a, b = np.eye(4), np.eye(4)
    b[0, 3] = 1.0
    history = reg.History(a)
    assert not history.can_undo and not history.push(a)
    assert history.push(b) and np.allclose(history.undo(), a) and history.can_redo
    assert np.allclose(history.redo(), b) and history.redo() is None
    history.undo()
    c = b.copy()
    c[1, 3] = 2.0
    history.push(c)
    assert not history.can_redo and np.allclose(history.current, c)


def test_transform_file_round_trip_and_refusals(tmp_path):
    matrix = reg.with_numbers(np.eye(4), BOX[0], move=(1, 2, 3), turn=(0, 0, 15))
    path = reg.save_transform(tmp_path / "t.json", matrix, layer="atlas")
    assert np.allclose(reg.load_transform(path), matrix)
    (tmp_path / "bad.json").write_text('{"matrix": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="path"):
        reg.load_transform(tmp_path / "bad.json")
    with pytest.raises(ValueError, match="singular"):
        reg.check_matrix(np.diag([1.0, 0.0, 1.0, 1.0]))
    with pytest.raises(ValueError, match="json"):
        reg.save_transform(tmp_path / "t.txt", matrix)


def test_resampling_once_on_the_grid():
    labels = np.zeros((4, 4, 2), np.uint16)
    labels[1, 1, 0] = 700
    shift = np.eye(4)
    shift[0, 3] = -1.0  # grid index -> data index
    out = reg.resample_to_grid(labels, shift, (4, 4, 2), "nearest")
    assert out.dtype == np.uint16 and out[2, 1, 0] == 700 and out.sum() == 700
    image = np.arange(8, dtype=np.int16).reshape(2, 2, 2)
    half = np.eye(4)
    half[2, 3] = 0.5
    series = reg.resample_to_grid(np.stack([image, image * 2], axis=-1), half, (2, 2, 1), "linear")
    assert series.dtype == np.float32 and series.shape == (2, 2, 1, 2)
    assert np.allclose(series[..., 0], image[..., :1] + 0.5) and np.allclose(series[..., 1], 2 * series[..., 0])


def _layer(lid, kind="label"):
    return Layer(id=lid, name=lid, kind=kind, source="array", space="scanner", shape=SHAPE, affine=AFFINE,
                 dtype="uint8")


def test_transform_places_the_layer_and_leaves_its_affine():
    stack = LayerStack()
    stack.add(_layer("base", "image"))
    stack.add(_layer("mask"))
    events = []
    stack.subscribe(lambda *a: events.append(a))
    matrix = np.eye(4)
    matrix[0, 3] = 2.0
    stack.set_transform("mask", matrix)
    mask = stack.get("mask")
    assert np.allclose(mask.affine, AFFINE) and np.allclose(mask.placed_affine, matrix @ AFFINE)
    assert events == [("layer_changed", "mask", {"field": "transform"})]
    stack.set_transform("mask", None)
    assert mask.transform is None and mask.placed_affine is mask.affine
    with pytest.raises(LayerError):
        stack.set_transform("base", matrix)
    with pytest.raises(LayerError):
        stack.set_transform("mask", np.zeros((4, 4)))


def test_draft_slice_is_the_nearest_slice_at_every_step():
    from brkraw_viewer.core.resample import sample_slice

    volume = np.arange(7 * 8 * 9, dtype=np.int16).reshape(7, 8, 9)
    matrix = reg.with_numbers(np.eye(4), np.array([3.0, 4.0, 4.0]), move=(0.3, -1.2, 0.7), turn=(5, 8, 13))
    for axis in (0, 1, 2):
        full = sample_slice(volume, matrix, volume.shape, axis, 4, interpolation="nearest", fill=0)
        got = reg.draft_slice(volume, matrix, volume.shape, axis, 4, 1)
        assert got.dtype == volume.dtype and np.array_equal(got, full)
        small = reg.draft_slice(volume, matrix, volume.shape, axis, 4, 2)
        others = [volume.shape[d] for d in range(3) if d != axis]
        assert small.shape == tuple((n + 1) // 2 for n in others)
        outside = reg.draft_slice(volume, matrix, volume.shape, axis, 40, 1, fill=np.nan)
        assert outside.dtype == np.float32 and np.isnan(outside).all()
