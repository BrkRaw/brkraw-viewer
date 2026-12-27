"""Registration of a layer by hand: the transform, its numbers, its history, its frame and its handles.

A transform is a 4x4 matrix that maps the world of a layer to the world of the shown scan. The layer's file
and array are never changed: the layer is drawn with ``transform @ affine``. Numbers are about the center of
the layer: ``T(x) = A (x - center) + center + move`` with ``A = R(turn) K S(size)`` (``K`` is the shear a
loaded matrix may hold; the fields and the handles never add one). numpy only; no Tk.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from .resample import sample_slice

FILE_FORMAT = "brkraw-viewer layer transform"
FILE_DIRECTION = "layer world to scan world"
#: Shift: a drag moves, turns and stretches by this fraction of the pointer.
FINE = 0.1
#: The smallest and largest factor one drag stretches by.
FACTOR_RANGE = (0.02, 50.0)
#: Pixels: how near the pointer has to be to a handle, and how far a handle stays from the canvas edge.
HIT_PX = 8.0
EDGE_PX = 6.0
#: Pixels: the radius of the circle that moves (smallest, largest; smallest for a small frame) and the dead
#: spot of a turn.
CIRCLE_PX = (24.0, 90.0)
CIRCLE_SMALL_PX = 12.0
NO_TURN_PX = 4.0
#: Pixels from the pointer to the hint.
HINT_GAP_PX = 16.0

Box = Tuple[np.ndarray, np.ndarray]  # (center, half size) in world mm


def check_matrix(matrix) -> np.ndarray:
    """``matrix`` as a finite, invertible 4x4 float affine (a new array)."""
    try:
        m = np.array(matrix, dtype=np.float64)
    except (TypeError, ValueError):
        raise ValueError(f"transform: got {matrix!r}, expected a 4x4 array of numbers") from None
    if m.shape != (4, 4) or not np.all(np.isfinite(m)):
        raise ValueError(f"transform: got {matrix!r}, expected a finite 4x4 array")
    if not np.allclose(m[3], (0.0, 0.0, 0.0, 1.0)):
        raise ValueError(f"transform: got last row {m[3].tolist()}, expected [0, 0, 0, 1]")
    if abs(np.linalg.det(m[:3, :3])) < 1e-9:
        raise ValueError("transform: got a singular matrix, expected one that can be inverted")
    m[3] = (0.0, 0.0, 0.0, 1.0)
    return m


def is_identity(matrix) -> bool:
    return matrix is None or bool(np.allclose(matrix, np.eye(4), rtol=0.0, atol=1e-9))


def _box_of(lo: np.ndarray, hi: np.ndarray, affine) -> Box:
    """The world box around the voxels ``lo`` to ``hi`` (voxel edges, so a voxel counts whole)."""
    a = np.asarray(affine, dtype=np.float64)
    ends = [(lo[d] - 0.5, hi[d] + 0.5) for d in range(3)]
    corners = np.array([(i, j, k) for i in ends[0] for j in ends[1] for k in ends[2]], dtype=np.float64)
    world = corners @ a[:3, :3].T + a[:3, 3]
    low, high = world.min(axis=0), world.max(axis=0)
    return (low + high) / 2.0, (high - low) / 2.0


def world_box(shape: Sequence[int], affine) -> Box:
    n = np.asarray([int(v) for v in shape[:3]], dtype=np.float64)
    return _box_of(np.zeros(3), n - 1.0, affine)


def content_box(volume: np.ndarray, affine) -> Optional[Box]:
    """The box of the voxels that are not 0 (NaN counts as 0); None when there is none."""
    vol = np.asarray(volume)
    while vol.ndim > 3:
        vol = vol.any(axis=-1)
    mask = np.nan_to_num(vol) != 0
    if not mask.any():
        return None
    lo, hi = [], []
    for d in range(3):
        hit = np.flatnonzero(mask.any(axis=tuple(a for a in range(3) if a != d)))
        lo.append(hit[0])
        hi.append(hit[-1])
    return _box_of(np.array(lo, float), np.array(hi, float), affine)


def matrix_of(linear: np.ndarray, center: np.ndarray, image: np.ndarray) -> np.ndarray:
    """The transform with the linear part ``linear`` that takes ``center`` to ``image``."""
    out = np.eye(4)
    out[:3, :3] = linear
    out[:3, 3] = np.asarray(image) - linear @ np.asarray(center)
    return out


def split(matrix: np.ndarray, center: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """``(linear part, where the center goes)``."""
    m = np.asarray(matrix, dtype=np.float64)
    return m[:3, :3].copy(), m[:3, :3] @ np.asarray(center) + m[:3, 3]


def rotation(turn_deg: Sequence[float]) -> np.ndarray:
    """``Rz Ry Rx`` of angles in degrees about x, y and z."""
    x, y, z = (math.radians(float(v)) for v in turn_deg)
    rx = np.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]])
    ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    rz = np.array([[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]])
    return rz @ ry @ rx


def axis_rotation(axis: np.ndarray, angle: float) -> np.ndarray:
    """Rotation by ``angle`` (radians) about the direction ``axis``."""
    x, y, z = np.asarray(axis, dtype=np.float64) / np.linalg.norm(axis)
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + math.sin(angle) * cross + (1.0 - math.cos(angle)) * (cross @ cross)


def decompose(linear: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(turn in degrees, size in percent, shear)`` with ``linear = R K S``. A mirrored matrix has a
    negative x size."""
    q, u = np.linalg.qr(np.asarray(linear, dtype=np.float64))
    sign = np.sign(np.diag(u))
    sign[sign == 0] = 1.0
    q, u = q * sign, u * sign[:, np.newaxis]
    if np.linalg.det(q) < 0:
        q[:, 0] *= -1.0
        u[0, :] *= -1.0
    scale = np.diag(u).copy()
    shear = u / scale[np.newaxis, :]
    y = math.asin(max(-1.0, min(1.0, -q[2, 0])))
    if abs(q[2, 0]) < 1.0 - 1e-9:
        x, z = math.atan2(q[2, 1], q[2, 2]), math.atan2(q[1, 0], q[0, 0])
    else:  # y at +-90 degrees: only x -+ z counts
        x, z = math.atan2(-q[1, 2], q[1, 1]), 0.0
    return np.degrees([x, y, z]), scale * 100.0, shear


def numbers(matrix: np.ndarray, center: np.ndarray) -> Dict[str, Tuple[float, float, float]]:
    """``{"move": mm, "turn": degrees, "size": percent}`` about ``center``."""
    linear, image = split(matrix, center)
    turn, size, _shear = decompose(linear)
    return {"move": tuple(float(v) for v in image - center), "turn": tuple(float(v) for v in turn),
            "size": tuple(float(v) for v in size)}


def with_numbers(matrix: np.ndarray, center: np.ndarray, *, move=None, turn=None, size=None) -> np.ndarray:
    """``matrix`` with the given numbers replaced; the others and the shear stay."""
    linear, image = split(matrix, center)
    if turn is not None or size is not None:
        old_turn, old_size, shear = decompose(linear)
        new_size = np.asarray(old_size if size is None else size, dtype=np.float64)
        if not np.all(np.isfinite(new_size)) or np.any(np.abs(new_size) < 0.1):
            raise ValueError(f"size: got {tuple(new_size)}, expected percents away from 0 (0.1 or more)")
        linear = rotation(old_turn if turn is None else turn) @ shear @ np.diag(new_size / 100.0)
    if move is not None:
        image = np.asarray(center) + np.asarray(move, dtype=np.float64)
    return check_matrix(matrix_of(linear, center, image))


def fit(source: Box, target: Box, center: np.ndarray) -> np.ndarray:
    """No turn; the sizes and the center of the box ``source`` become those of ``target``."""
    (sc, sh), (tc, th) = source, target
    linear = np.diag(np.asarray(th, dtype=np.float64) / np.asarray(sh, dtype=np.float64))
    return check_matrix(matrix_of(linear, center, tc + linear @ (np.asarray(center) - sc)))


class History:
    """One transform per action, with undo and redo."""

    def __init__(self, start: np.ndarray) -> None:
        self._items: List[np.ndarray] = [np.array(start, dtype=np.float64)]
        self._at = 0

    @property
    def current(self) -> np.ndarray:
        return self._items[self._at].copy()

    @property
    def can_undo(self) -> bool:
        return self._at > 0

    @property
    def can_redo(self) -> bool:
        return self._at < len(self._items) - 1

    def push(self, matrix: np.ndarray) -> bool:
        """A new action; False when it changes nothing."""
        if np.allclose(matrix, self._items[self._at], rtol=0.0, atol=1e-9):
            return False
        del self._items[self._at + 1:]
        self._items.append(np.array(matrix, dtype=np.float64))
        self._at += 1
        return True

    def undo(self) -> Optional[np.ndarray]:
        if not self.can_undo:
            return None
        self._at -= 1
        return self.current

    def redo(self) -> Optional[np.ndarray]:
        if not self.can_redo:
            return None
        self._at += 1
        return self.current


def save_transform(path: Union[str, Path], matrix: np.ndarray, *, layer: str = "") -> Path:
    out = Path(path)
    if not out.name.endswith(".json"):
        raise ValueError(f"path: got {out.name!r}, expected a name ending in .json")
    data = {"format": FILE_FORMAT, "version": 1, "direction": FILE_DIRECTION, "layer": str(layer),
            "matrix": check_matrix(matrix).tolist()}
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return out


def load_transform(path: Union[str, Path]) -> np.ndarray:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"path: got {str(path)!r}, expected a transform file ({exc})") from None
    if not isinstance(data, dict) or data.get("format") != FILE_FORMAT or data.get("version") != 1:
        raise ValueError(f"path: got {str(path)!r}, expected a {FILE_FORMAT!r} file of version 1")
    return check_matrix(data.get("matrix"))


def resample_to_grid(data: np.ndarray, matrix: np.ndarray, shape: Sequence[int], interpolation: str) -> np.ndarray:
    """``data`` (3D or more) sampled once on a grid of ``shape``; ``matrix`` maps a grid index to a data
    index. Nearest keeps the dtype, linear gives float32; outside the data is 0."""
    arr = np.asarray(data)
    grid = tuple(int(n) for n in shape[:3])
    extra = arr.shape[3:]
    dtype = arr.dtype if interpolation == "nearest" else np.float32
    out = np.zeros(grid + extra, dtype=dtype)
    for index in np.ndindex(*extra):
        volume = arr[(slice(None),) * 3 + index]
        for k in range(grid[2]):
            out[(slice(None), slice(None), k) + index] = sample_slice(
                volume, matrix, grid, 2, k, interpolation=interpolation, fill=0)
    return out


def draft_slice(volume: np.ndarray, matrix: np.ndarray, shape: Sequence[int], axis: int, index: int, step: int,
                fill: float = 0) -> np.ndarray:
    """A fast nearest slice for the picture of a drag: one voxel of the display slice in ``step`` x ``step``.

    ``matrix`` maps a display index to a data index, as for ``resample.sample_slice``. The plane has
    ``ceil(n / step)`` pixels per axis; a NaN ``fill`` gives float32, else the dtype of the data is kept."""
    others = [d for d in range(3) if d != axis]
    u, v = (np.arange((int(shape[d]) + step - 1) // step) * step + (step - 1) / 2.0 for d in others)
    indices = []
    valid = np.ones((u.size, v.size), dtype=bool)
    for d in range(3):
        at = (matrix[d, 3] + matrix[d, axis] * index + 0.5
              + matrix[d, others[0]] * u[:, np.newaxis] + matrix[d, others[1]] * v[np.newaxis, :])
        found = np.floor(at, out=at).astype(np.int32)
        valid &= (found >= 0) & (found < volume.shape[d])
        indices.append(np.clip(found, 0, volume.shape[d] - 1, out=found))
    out = volume[tuple(indices)]
    if np.isnan(fill):
        out = out.astype(np.float32)
    out[~valid] = fill
    return out


# ----- the frame and its handles in one slice view -----


@dataclass(frozen=True)
class ViewMap:
    """Canvas pixels of one slice view and the world: ``world(x, y) = origin + x * right + y * down``."""

    origin: np.ndarray
    right: np.ndarray
    down: np.ndarray

    @classmethod
    def from_plane(cls, origin, per_row, per_col, render_state: Sequence[int]) -> "ViewMap":
        """``origin``: world of the pixel (row 0, column 0) of the slice; ``per_row``, ``per_col``: world steps
        of one image row and column; ``render_state``: ``(img_h, img_w, ox, oy, shown_w, shown_h)`` with the
        image's row 0 at the bottom."""
        img_h, img_w, ox, oy, tw, th = render_state
        per_row = np.asarray(per_row, dtype=np.float64)
        per_col = np.asarray(per_col, dtype=np.float64)
        right = per_col * (img_w / tw)
        down = -per_row * (img_h / th)
        zero = (np.asarray(origin, dtype=np.float64) + per_col * (-ox * img_w / tw - 0.5)
                + per_row * (img_h + oy * img_h / th - 0.5))
        return cls(zero, right, down)

    def world(self, x: float, y: float) -> np.ndarray:
        return self.origin + x * self.right + y * self.down

    def screen(self, world) -> np.ndarray:
        """Canvas (x, y) of a world point, projected onto the slice."""
        basis = np.stack([self.right, self.down], axis=1)
        return np.linalg.pinv(basis) @ (np.asarray(world, dtype=np.float64) - self.origin)

    @property
    def normal(self) -> np.ndarray:
        n = np.cross(self.right, self.down)
        return n / np.linalg.norm(n)


@dataclass(frozen=True)
class Frame:
    """The layer's box in one view: its center and the half sides ``a``, ``b`` in canvas pixels, along the
    layer axes ``axes`` (the two that lie most along the view's horizontal and vertical)."""

    center: np.ndarray
    a: np.ndarray
    b: np.ndarray
    axes: Tuple[int, int]

    def local(self, x: float, y: float) -> Optional[np.ndarray]:
        """The point as ``center + u a + v b``; None for a frame seen as a line."""
        basis = np.stack([self.a, self.b], axis=1)
        if abs(np.linalg.det(basis)) < 1e-6:
            return None
        return np.linalg.solve(basis, np.array([x, y], dtype=np.float64) - self.center)


def view_axes(linear: np.ndarray, view: ViewMap) -> Tuple[int, int]:
    columns = linear / np.linalg.norm(linear, axis=0)
    across = np.abs(view.right @ columns)
    j = int(np.argmax(across))
    along = np.abs(view.down @ columns)
    along[j] = -1.0
    return j, int(np.argmax(along))


def view_frame(matrix: np.ndarray, box: Box, view: ViewMap) -> Frame:
    center, half = box
    linear, image = split(matrix, center)
    j, k = view_axes(linear, view)
    mid = view.screen(image)
    a = view.screen(image + linear[:, j] * half[j]) - mid
    b = view.screen(image + linear[:, k] * half[k]) - mid
    if a[0] < 0:
        a = -a
    if b[1] > 0:
        b = -b  # b points up on the screen
    return Frame(mid, a, b, (j, k))


def handles(frame: Frame, size: Tuple[int, int]) -> Dict[str, Tuple[float, float]]:
    """Canvas places of the handles, kept inside a canvas of ``size`` (width, height): corners ``"++"`` ...,
    sides ``"a+"``, ``"a-"``, ``"b+"``, ``"b-"``."""
    width, height = size
    c, a, b = frame.center, frame.a, frame.b

    def inside(p) -> Tuple[float, float]:
        return (float(min(max(p[0], EDGE_PX), max(width - EDGE_PX, EDGE_PX))),
                float(min(max(p[1], EDGE_PX), max(height - EDGE_PX, EDGE_PX))))

    return {"a+": inside(c + a), "a-": inside(c - a), "b+": inside(c + b), "b-": inside(c - b),
            "++": inside(c + a + b), "+-": inside(c + a - b), "-+": inside(c - a + b), "--": inside(c - a - b)}


@dataclass(frozen=True)
class Circle:
    """The circle of one view inside which a press moves; ``at_center``: it is around the turning point."""

    x: float
    y: float
    radius: float
    at_center: bool


def move_circle(frame: Frame, size: Tuple[int, int]) -> Circle:
    """Half of the shorter half side of the frame, within ``CIRCLE_PX``; smaller (at least ``CIRCLE_SMALL_PX``)
    when it would reach the side squares. A center outside a canvas of ``size``: the circle is drawn at the
    nearest place where it is whole."""
    short = float(min(np.linalg.norm(frame.a), np.linalg.norm(frame.b)))
    radius = min(max(short / 2.0, CIRCLE_PX[0]), CIRCLE_PX[1])
    if radius > short - HIT_PX:
        radius = max(short - HIT_PX, CIRCLE_SMALL_PX)
    x, y = float(frame.center[0]), float(frame.center[1])
    if 0.0 <= x <= size[0] and 0.0 <= y <= size[1]:
        return Circle(x, y, radius, True)
    x, y = (min(max(v, radius), max(n - radius, radius)) for v, n in zip((x, y), size))
    return Circle(x, y, radius, False)


def hit(frame: Frame, places: Dict[str, Tuple[float, float]], x: float, y: float,
        circle: Circle) -> Optional[str]:
    """What a press at (x, y) takes: a square's name, ``"move"`` inside the circle, ``"turn"`` anywhere else;
    None next to a turning point that the circle does not surround. A frame seen as a line cannot be
    stretched, so its squares take nothing."""
    if frame.local(x, y) is not None:
        for name in ("++", "+-", "-+", "--", "a+", "a-", "b+", "b-"):
            px, py = places[name]
            if math.hypot(x - px, y - py) <= HIT_PX:
                return name
    if math.hypot(x - circle.x, y - circle.y) <= circle.radius:
        return "move"
    if math.hypot(x - frame.center[0], y - frame.center[1]) < NO_TURN_PX:
        return None
    return "turn"


def pointer_angle(matrix: np.ndarray, box: Box, view: ViewMap, point: Tuple[float, float]) -> float:
    """Radians of the canvas point about the turning point, in the slice (+ is clockwise on the screen)."""
    image = split(matrix, box[0])[1]
    u = view.right / np.linalg.norm(view.right)
    v = np.cross(view.normal, u)
    rel = view.world(*point) - image
    return math.atan2(float(rel @ v), float(rel @ u))


def sweep(total: float, matrix: np.ndarray, box: Box, view: ViewMap, before: Tuple[float, float],
          now: Tuple[float, float]) -> float:
    """``total`` plus the angle the pointer went from ``before`` to ``now``: it does not wrap at 180 degrees."""
    step = pointer_angle(matrix, box, view, now) - pointer_angle(matrix, box, view, before)
    return total + math.remainder(step, 2.0 * math.pi)


def drag(kind: str, matrix: np.ndarray, box: Box, view: ViewMap, start: Tuple[float, float],
         now: Tuple[float, float], *, fine: bool = False, swept: Optional[float] = None) -> np.ndarray:
    """The transform after the pointer went from ``start`` to ``now`` with the handle ``kind`` taken,
    from the transform ``matrix`` at the press. ``swept``: for a turn, the angle of ``sweep`` over the whole
    drag (without it the shorter way from ``start`` to ``now``)."""
    center = box[0]
    linear, image = split(matrix, center)
    step = FINE if fine else 1.0
    s = np.asarray(start, dtype=np.float64)
    p = np.asarray(now, dtype=np.float64)
    if kind == "move":
        d = (p - s) * step
        return matrix_of(linear, center, image + d[0] * view.right + d[1] * view.down)
    if kind == "turn":
        if swept is None:
            swept = sweep(0.0, matrix, box, view, start, now)
        turned = swept * step
        return matrix_of(axis_rotation(view.normal, turned) @ linear, center, image)
    frame = view_frame(matrix, box, view)
    first = frame.local(*s)
    then = frame.local(*(s + (p - s) * step))
    if first is None or then is None:
        return np.array(matrix, dtype=np.float64)
    factors = np.ones(3)
    wanted = [0] if kind.startswith("a") else [1] if kind.startswith("b") else [0, 1]
    for i in wanted:
        if abs(first[i]) > 1e-6:
            factors[frame.axes[i]] = min(max(abs(then[i] / first[i]), FACTOR_RANGE[0]), FACTOR_RANGE[1])
    return matrix_of(linear @ np.diag(factors), center, image)


# ----- the shape filled under the pointer -----


@dataclass(frozen=True)
class Fill:
    """A picture of ``size`` pixels with its top left corner at ``at`` on the canvas.

    ``corners`` (a polygon) and ``disc`` (x, y, radius) are pixels of the picture. Without corners the disc is
    filled; with corners the polygon is filled and the disc is left out of it."""

    at: Tuple[int, int]
    size: Tuple[int, int]
    corners: Tuple[Tuple[int, int], ...]
    disc: Tuple[int, int, int]

    @property
    def shape(self) -> tuple:
        """What the picture depends on: not where it lies."""
        return (self.size, self.corners, self.disc)


def _clip(points: List[Tuple[float, float]], width: float, height: float) -> List[Tuple[float, float]]:
    """The part of a convex polygon inside ``0..width`` x ``0..height``."""
    for axis, limit, sign in ((0, 0.0, 1.0), (0, width, -1.0), (1, 0.0, 1.0), (1, height, -1.0)):
        out: List[Tuple[float, float]] = []
        for i, now in enumerate(points):
            before = points[i - 1]
            d0, d1 = sign * (before[axis] - limit), sign * (now[axis] - limit)
            if (d0 < 0.0) != (d1 < 0.0):
                t = d0 / (d0 - d1)
                out.append((before[0] + t * (now[0] - before[0]), before[1] + t * (now[1] - before[1])))
            if d1 >= 0.0:
                out.append(now)
        points = out
    return points


def zone_fill(zone: Optional[str], frame: Frame, circle: Circle, canvas: Tuple[int, int]) -> Optional[Fill]:
    """What is filled for the zone ``zone`` of ``hit`` on a canvas of size ``canvas``: the circle for
    ``"move"``, the frame without the circle for ``"turn"``. None for a square, for no zone, for a frame seen
    as a line and for a shape outside the canvas."""
    if zone not in ("move", "turn"):
        return None
    width, height = canvas
    r = int(round(circle.radius))
    x, y = int(round(circle.x)), int(round(circle.y))
    if zone == "move":
        corners: List[Tuple[int, int]] = []
        xs, ys = [x - r, x + r], [y - r, y + r]
    else:
        if frame.local(*frame.center) is None:
            return None
        cx, cy = (int(round(float(v))) for v in frame.center)
        # offsets from the rounded center, so that a frame that only moves keeps its shape
        first, second = np.rint(frame.a + frame.b), np.rint(frame.a - frame.b)
        inside = _clip([(cx + float(v[0]), cy + float(v[1])) for v in (first, second, -first, -second)],
                       float(width), float(height))
        if not inside:
            return None
        corners = [(int(round(px)), int(round(py))) for px, py in inside]
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]
    left, top = max(min(xs), 0), max(min(ys), 0)
    right, bottom = min(max(xs) + 1, width), min(max(ys) + 1, height)
    if right <= left or bottom <= top:
        return None
    return Fill((left, top), (right - left, bottom - top), tuple((px - left, py - top) for px, py in corners),
                (x - left, y - top, r))


# ----- the hint beside the pointer -----


def zone_label(kind: str) -> str:
    """The hint of a place: what a press there takes."""
    if kind in ("move", "turn"):
        return kind.capitalize()
    return "Stretch" if kind[0] in "ab" else "Stretch both"


def drag_values(kind: str, before: np.ndarray, after: np.ndarray, box: Box, view: ViewMap, *,
                fine: bool = False, swept: float = 0.0) -> Tuple[float, ...]:
    """What one drag did, read from the transforms at the press (``before``) and as drawn (``after``).

    move: mm to the right and up in this view. turn: degrees, + counterclockwise as seen in the view; ``swept``
    (of ``sweep``) says which whole turns are meant. A side: its percent; a corner: both percents."""
    center = box[0]
    first, at = split(before, center)
    then, to = split(after, center)
    if kind == "move":
        d = to - at
        return (float(d @ view.right / np.linalg.norm(view.right)),
                float(-(d @ view.down) / np.linalg.norm(view.down)))
    if kind == "turn":
        u = view.right / np.linalg.norm(view.right)
        v = np.cross(view.normal, u)
        turned = then @ np.linalg.inv(first) @ u
        angle = math.atan2(float(turned @ v), float(turned @ u))
        meant = swept * (FINE if fine else 1.0)
        return (-math.degrees(meant + math.remainder(angle - meant, 2.0 * math.pi)),)
    factors = np.diag(np.linalg.solve(first, then)) * 100.0
    axes = view_frame(before, box, view).axes
    wanted = [0] if kind.startswith("a") else [1] if kind.startswith("b") else [0, 1]
    return tuple(float(factors[axes[i]]) for i in wanted)


def drag_text(kind: str, values: Sequence[float], *, fine: bool = False) -> str:
    """The hint of a drag, of the numbers of ``drag_values``."""
    def signed(value: float, digits: int) -> str:
        return f"{round(float(value), digits) + 0.0:+.{digits}f}"  # + 0.0: no "-0.00"

    if kind == "move":
        text = f"Move {signed(values[0], 2)}, {signed(values[1], 2)} mm"
    elif kind == "turn":
        text = f"Turn {signed(values[0], 1)} deg"
    else:
        text = "Stretch " + ", ".join(f"{v:.0f} %" for v in values)
    return f"{text} fine" if fine else text


def hint_place(pointer: Tuple[float, float], plate: Tuple[float, float],
               canvas: Tuple[float, float]) -> Tuple[float, float]:
    """Top left corner of a plate of size ``plate`` beside the pointer: below and right of it, else on the
    other side; always inside the canvas."""
    out = []
    for at, length, room in zip(pointer, plate, canvas):
        start = at + HINT_GAP_PX
        if start + length > room:
            start = at - HINT_GAP_PX - length
        out.append(float(min(max(start, 0.0), max(room - length, 0.0))))
    return out[0], out[1]
