"""The axis guide of the 3D view (no Tk): its six ends, the camera of each end, and the turn between two cameras.

An end is ``(axis, sign)``: an array axis of the grid drawn in 3D (0, 1, 2) and the side of it (+1 high
index, -1 low). The camera of an end looks at the volume from that side, with the same up direction as the
slice view of that plane (``direction_labels``: the top edge is the high row index).
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from brkraw_viewer.core.render3d import Camera

End = Tuple[int, int]
Box = Tuple[float, float, float, float]  # (left, top, right, bottom)
Point = Tuple[float, float]

ENDS: Tuple[End, ...] = ((0, 1), (0, -1), (1, 1), (1, -1), (2, 1), (2, -1))
#: The array axis that points up in the view along axis 0, 1 and 2 (the row axis of that slice view).
UP_AXIS = (1, 2, 1)
#: Within this angle an end counts as facing the viewer.
FACING_DEGREES = 1.0
_NEGATIVE_NAMES = ("L", "P", "I", "x-", "y-", "z-")

# (smallest short pane side, arm length, press radius of an end, font pixels)
_SIZES = ((300, 30, 9, 12), (150, 25, 7, 10))
MARGIN = 6
#: Clear pixels kept between a line and the box (measured width, text line height) of a drawn name.
GAP = 2
#: Height of the drawn characters of a name as a share of the font pixels (Tk gives no ink box).
NAME_HEIGHT = 0.75
#: Clear pixels between the characters of two drawn names.
NAME_GAP = 1


def direction(end: End) -> np.ndarray:
    axis, sign = end
    out = np.zeros(3)
    out[axis] = float(sign)
    return out


def opposite(end: End) -> End:
    return (end[0], -end[1])


def end_camera(camera: Camera, end: End) -> Camera:
    """``camera`` turned so that ``end`` faces the viewer; zoom and pan stay."""
    toward = direction(end)
    up = direction((UP_AXIS[end[0]], 1))
    rot = np.array([np.cross(up, toward), -up, -toward]) + 0.0
    return Camera(rot, camera.zoom, camera.pan)


def faces_viewer(camera: Camera, end: End) -> bool:
    toward = -np.asarray(camera.rot, dtype=float)[2]
    return float(toward @ direction(end)) >= float(np.cos(np.deg2rad(FACING_DEGREES)))


def press_target(camera: Camera, end: End) -> Camera:
    """Where a press on ``end`` goes: to that end, or to the opposite one when it already faces the viewer."""
    return end_camera(camera, opposite(end) if faces_viewer(camera, end) else end)


def turn_rotation(start: np.ndarray, target: np.ndarray, t: float) -> np.ndarray:
    """The rotation at the fraction ``t`` of the shortest turn from ``start`` to ``target``."""
    start = np.asarray(start, dtype=float)
    delta = np.asarray(target, dtype=float) @ start.T
    angle = float(np.arccos(np.clip((np.trace(delta) - 1.0) / 2.0, -1.0, 1.0)))
    if angle < 1e-9:
        return np.asarray(target, dtype=float).copy()
    skew = np.array([delta[2, 1] - delta[1, 2], delta[0, 2] - delta[2, 0], delta[1, 0] - delta[0, 1]])
    if angle > np.pi - 1e-3:  # a half turn: the skew part vanishes, the axis is in delta + I = 2 a a^T
        outer = (delta + delta.T) / 2.0 + np.eye(3)
        axis = outer[:, int(np.argmax(np.diag(outer)))]
        if float(axis @ skew) < 0:
            axis = -axis
    else:
        axis = skew
    x, y, z = axis / np.linalg.norm(axis)
    k = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    a = angle * float(t)
    return (np.eye(3) + np.sin(a) * k + (1.0 - np.cos(a)) * (k @ k)) @ start


def end_names(axis_labels: Optional[Sequence[Tuple[str, str]]]) -> Dict[End, Tuple[str, bool]]:
    """``{end: (name, positive)}``; ``axis_labels`` as ``direction_labels.axis_direction_labels`` returns it.

    ``positive`` marks the world-positive end (R, A, S or x+, y+, z+), drawn in the full color. Without labels the
    ends carry the array axes.
    """
    out: Dict[End, Tuple[str, bool]] = {}
    for axis, letter in enumerate("xyz"):
        for sign in (1, -1):
            if axis_labels is None:
                out[(axis, sign)] = (letter if sign > 0 else "-" + letter, sign > 0)
            else:
                name = axis_labels[axis][1 if sign > 0 else 0]
                out[(axis, sign)] = (name, name not in _NEGATIVE_NAMES)
    return out


def projected_ends(camera: Camera, center: Tuple[float, float], arm: float) -> List[Tuple[End, float, float, float]]:
    """``[(end, x, y, depth)]`` of the guide on screen, the farthest end first."""
    rot = np.asarray(camera.rot, dtype=float)
    out = []
    for end in ENDS:
        right, down, depth = rot @ direction(end)
        out.append((end, center[0] + arm * float(right), center[1] + arm * float(down), float(depth)))
    out.sort(key=lambda item: -item[3])
    return out


def centered_end(items: Sequence[Tuple[End, float, float, float]], center: Point, radius: float) -> Optional[End]:
    """The end of ``projected_ends`` that points at the viewer: nearer, and within ``radius`` of the center."""
    for end, x, y, depth in items:
        if depth < 0 and (x - center[0]) ** 2 + (y - center[1]) ** 2 < radius * radius:
            return end
    return None


def name_box(x: float, y: float, size: Tuple[float, float], gap: float = 0) -> Box:
    """The box of a name of ``size`` (width, height) centered on ``(x, y)``, grown by ``gap``."""
    half_w, half_h = size[0] / 2.0 + gap, size[1] / 2.0 + gap
    return (x - half_w, y - half_h, x + half_w, y + half_h)


def shown_names(items: Sequence[Tuple[End, float, float, float]], sizes: Dict[End, Tuple[float, float]],
                centered: Optional[End]) -> Dict[End, Box]:
    """``{end: box}`` of the names to draw; ``items`` as ``projected_ends`` returns them (farthest first).

    ``sizes`` are those of the drawn characters (measured width, ``NAME_HEIGHT`` of the font pixels), not of the
    text line. A name is left out when its box, grown by ``NAME_GAP``, overlaps the box of a nearer drawn name.
    While an end is ``centered``, the name of the opposite end is left out too.
    """
    shown: Dict[End, Box] = {}
    for end, x, y, _depth in reversed(items):
        if centered is not None and end == opposite(centered):
            continue
        left, top, right, bottom = name_box(x, y, sizes[end], NAME_GAP)
        if not any(left < x1 and x0 < right and top < y1 and y0 < bottom for x0, y0, x1, y1 in shown.values()):
            shown[end] = name_box(x, y, sizes[end])
    return shown


def _inside(start: Point, unit: Point, length: float, box: Box) -> Optional[Tuple[float, float]]:
    """The distances from ``start`` between which the line runs inside ``box``, within ``0..length``."""
    enter, leave = 0.0, length
    for origin, step, low, high in ((start[0], unit[0], box[0], box[2]), (start[1], unit[1], box[1], box[3])):
        if abs(step) < 1e-12:
            if not low < origin < high:
                return None
            continue
        a, b = (low - origin) / step, (high - origin) / step
        enter, leave = max(enter, min(a, b)), min(leave, max(a, b))
    return (enter, leave) if leave > enter else None


def cut_line(center: Point, point: Point, short: float, boxes: Sequence[Box]) -> Optional[Tuple[Point, Point]]:
    """The part of the line from ``center`` toward ``point`` to draw, or None when less than a pixel is left.

    The line ends ``short`` before ``point`` at the latest and enters none of the ``boxes`` grown by ``GAP``.
    A box over its far end shortens it; of a line that crosses a box the outer part is kept.
    """
    dx, dy = point[0] - center[0], point[1] - center[1]
    length = float(np.hypot(dx, dy))
    stop = length - short
    if stop < 1.0:
        return None
    unit = (dx / length, dy / length)
    grown = [(x0 - GAP, y0 - GAP, x1 + GAP, y1 + GAP) for x0, y0, x1, y1 in boxes]
    spans = [span for span in (_inside(center, unit, stop, box) for box in grown) if span is not None]
    spans.sort(key=lambda span: -span[1])
    start = 0.0
    for enter, leave in spans:  # from the far end inwards
        if leave >= stop - 1e-9:
            stop = min(stop, enter)
        else:
            start = max(start, min(leave, stop))
    if stop - start < 1.0:
        return None
    first, last = ((center[0] + unit[0] * t, center[1] + unit[1] * t) for t in (start, stop))
    return first, last


def guide_size(width: int, height: int, taken: int = 0) -> Optional[Tuple[int, int, int, bool]]:
    """``(arm, end radius, font pixels, below)`` for a pane of this size, or None under the smallest side.

    ``taken`` is the width the icons at the top right use; ``below`` says that no size fits beside them, so the
    guide stands under their row.
    """
    sizes = [(arm, radius, font) for smallest, arm, radius, font in _SIZES if min(width, height) >= smallest]
    for arm, radius, font in sizes:
        if 2 * (arm + radius + MARGIN) <= width - taken:
            return arm, radius, font, False
    return (*sizes[0], True) if sizes else None
