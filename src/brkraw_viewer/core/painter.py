"""Label painter core, pure numpy and Tk-free.

The stamp footprint and the Bresenham line are ported from
ui/components/label_painter.py (_apply_brush, _iter_line_rc).
"""

import itertools
from typing import Callable, List, Optional, Sequence, Tuple

import numpy as np

BRUSH_MODES = ("paint", "erase")
BRUSH_SHAPES = ("disc", "square")

BBox = Tuple[int, int, int, int]

_STEPS = itertools.count(1)  # orders the undo steps of all editors


def _union(a: Optional[BBox], b: Optional[BBox]) -> Optional[BBox]:
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def iter_line_rc(r0: int, c0: int, r1: int, c1: int):
    """Yield (row, col) along a line in index space (Bresenham)."""
    r0, c0, r1, c1 = int(r0), int(c0), int(r1), int(c1)
    dr = abs(r1 - r0)
    dc = abs(c1 - c0)
    sr = 1 if r0 < r1 else -1
    sc = 1 if c0 < c1 else -1
    err = dr - dc
    r, c = r0, c0
    while True:
        yield r, c
        if r == r1 and c == c1:
            break
        e2 = 2 * err
        if e2 > -dc:
            err -= dc
            r += sr
        if e2 < dr:
            err += dr
            c += sc


def local_range(volume: np.ndarray, index: Sequence[int], radius: int = 1) -> Optional[Tuple[float, float]]:
    """(smallest, largest) finite value of the box of ``radius`` voxels around ``index``.

    The box is 3 x 3 x 3 for radius 1, cut at the edge of ``volume``. None when ``index`` is outside the
    volume or the box holds no finite value.
    """
    idx = [int(i) for i in index]
    if any(not 0 <= i < n for i, n in zip(idx, volume.shape)):
        return None
    box = volume[tuple(slice(max(0, i - radius), i + radius + 1) for i in idx)]
    values = np.asarray(box, dtype=np.float64)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return None
    return float(values.min()), float(values.max())


class LabelEditor:
    """Edit an integer 3-D label array in place with a brush and per-stroke undo.

    The slice for ``axis`` is the array with that axis dropped; row and col index
    the two remaining axes in array order.
    """

    def __init__(self, data: np.ndarray, *, max_undo_bytes: int = 64 * 2**20,
                 shape: str = "disc") -> None:
        if not isinstance(data, np.ndarray) or data.ndim != 3:
            got = getattr(data, "shape", type(data).__name__)
            raise ValueError(f"data: got {got}, expected a 3-D numpy array")
        if data.dtype.kind not in "iu":
            raise ValueError(f"data: got dtype {data.dtype}, expected an integer dtype")
        if int(max_undo_bytes) < 0:
            raise ValueError(f"max_undo_bytes: got {max_undo_bytes}, expected >= 0")
        if shape not in BRUSH_SHAPES:
            raise ValueError(f"shape: got {shape!r}, expected one of {list(BRUSH_SHAPES)}")
        self.data = data
        self.max_undo_bytes = int(max_undo_bytes)
        self.shape = shape
        self.brush_size = 1
        self.three_d = False  # the brush also spans neighboring slices (sphere / cube)
        self._threshold: Optional[Tuple[float, float]] = None
        self._threshold_source: Optional[np.ndarray] = None
        self._mode = "paint"
        self._label = 1
        self._undo: List[tuple] = []  # (flat indices, old values), or (None, restore) of push_undo
        self._undo_bytes = 0
        self._stamps: List[int] = []  # one per undo step
        self._active: Optional[List[Tuple[np.ndarray, np.ndarray]]] = None

    # -- settings ---------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    @mode.setter
    def mode(self, value: str) -> None:
        if value not in BRUSH_MODES:
            raise ValueError(f"mode: got {value!r}, expected one of {list(BRUSH_MODES)}")
        self._mode = value

    @property
    def label(self) -> int:
        return self._label

    @label.setter
    def label(self, value: int) -> None:
        try:
            ok = not isinstance(value, bool) and int(value) == value and int(value) > 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise ValueError(f"label: got {value!r}, expected an integer > 0")
        self._label = int(value)

    def set_shape(self, shape: str) -> None:
        if shape not in BRUSH_SHAPES:
            raise ValueError(f"shape: got {shape!r}, expected one of {list(BRUSH_SHAPES)}")
        self.shape = shape

    def set_brush(self, size: int) -> None:
        try:
            ok = not isinstance(size, bool) and int(size) == size and int(size) >= 1
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise ValueError(f"brush_size: got {size!r}, expected an integer >= 1")
        self.brush_size = int(size)

    def set_three_d(self, on: bool) -> None:
        """3-D brush on or off; the size is then a diameter in voxels along every axis."""
        self.three_d = bool(on)

    def set_threshold(self, low: float, high: float, source: np.ndarray) -> None:
        """Paint only voxels whose ``source`` intensity lies in [low, high] (paint mode only).

        It holds for the brush, :meth:`fill` and :meth:`fill_polygon`.

        ``source`` has the shape of the label array (one intensity per label voxel).
        """
        try:
            lo, hi = float(low), float(high)
        except (TypeError, ValueError):
            raise ValueError(f"threshold: got {(low, high)!r}, expected two numbers") from None
        if not (np.isfinite(lo) and np.isfinite(hi)) or lo > hi:
            raise ValueError(f"threshold: got {(low, high)!r}, expected finite low <= high")
        src = np.asarray(source)
        if src.shape != self.data.shape:
            raise ValueError(f"threshold source: got shape {src.shape}, expected {self.data.shape}")
        self._threshold = (lo, hi)
        self._threshold_source = src

    def clear_threshold(self) -> None:
        self._threshold = None
        self._threshold_source = None

    @property
    def threshold(self) -> Optional[Tuple[float, float]]:
        return self._threshold

    def _in_range(self, sel: tuple) -> Optional[np.ndarray]:
        """Which voxels of ``sel`` the threshold lets through; None when it does not apply."""
        if self._threshold is None or self._mode != "paint" or self._threshold_source is None:
            return None
        lo, hi = self._threshold
        src = self._threshold_source[sel]
        return (src >= lo) & (src <= hi)  # NaN fails both

    def outside_range(self, axis: int, index: int, row: float, col: float) -> bool:
        """True when a threshold applies and this voxel of the slice is not in its range."""
        ra, ca = self._slice_dims(axis)
        key = [int(index), int(index), int(index)]
        key[ra], key[ca] = int(round(row)), int(round(col))
        if any(not 0 <= i < n for i, n in zip(key, self.data.shape)):
            return False
        ok = self._in_range(tuple(key))
        return ok is not None and not bool(ok)

    # -- painting ---------------------------------------------------------
    def _value(self) -> int:
        if self._mode == "erase":
            return 0
        info = np.iinfo(self.data.dtype)
        if self._label > info.max:
            raise ValueError(f"label: got {self._label}, expected <= {info.max} for dtype {self.data.dtype}")
        return self._label

    def _slice_dims(self, axis: int) -> Tuple[int, int]:
        if isinstance(axis, bool) or axis not in (0, 1, 2):
            raise ValueError(f"axis: got {axis!r}, expected one of [0, 1, 2]")
        rest = [a for a in range(3) if a != axis]
        return rest[0], rest[1]

    def _dab(self, axis: int, index: int, row: int, col: int, value: int) -> Optional[BBox]:
        ra, ca = self._slice_dims(axis)
        h, w = self.data.shape[ra], self.data.shape[ca]
        n = self.data.shape[axis]
        index = int(index)
        if not (0 <= index < n) or not (0 <= row < h) or not (0 <= col < w):
            return None
        size = self.brush_size
        half_lo = (size - 1) // 2
        half_hi = size // 2
        r0, r1 = max(0, row - half_lo), min(h - 1, row + half_hi)
        c0, c1 = max(0, col - half_lo), min(w - 1, col + half_hi)
        if self.three_d:
            i0, i1 = max(0, index - half_lo), min(n - 1, index + half_hi)
        else:
            i0 = i1 = index
        ii, yy, xx = np.ogrid[i0 : i1 + 1, r0 : r1 + 1, c0 : c1 + 1]
        if self.shape == "square" or size == 1:
            mask = np.ones((i1 - i0 + 1, r1 - r0 + 1, c1 - c0 + 1), dtype=bool)
        else:
            eff_r = min(half_lo, half_hi)
            d2 = (yy - row) ** 2 + (xx - col) ** 2
            if self.three_d:
                d2 = d2 + (ii - index) ** 2
            mask = d2 <= eff_r * eff_r
        order = [axis, ra, ca]  # mask axes are (slice, row, col); the array wants its own axis order
        mask = mask.transpose([order.index(a) for a in range(3)])
        starts = [0, 0, 0]
        starts[axis], starts[ra], starts[ca] = i0, r0, c0
        sel = [slice(0, 0)] * 3
        sel[axis], sel[ra], sel[ca] = slice(i0, i1 + 1), slice(r0, r1 + 1), slice(c0, c1 + 1)
        sel_t = tuple(sel)
        sub = self.data[sel_t]
        ok = self._in_range(sel_t)
        if ok is not None:
            mask = mask & ok
        changed = mask & (sub != value)
        nz = np.nonzero(changed)
        if nz[0].size:
            key = tuple(nz[a] + starts[a] for a in range(3))
            flat = np.ravel_multi_index(key, self.data.shape)
            old = self.data[key].copy()
            self.data[key] = value
            if self._active is not None:
                self._active.append((flat, old))
        return (r0, c0, r1, c1)

    def _run(self, fn):
        own = self._active is None
        if own:
            self.begin_stroke()
        try:
            return fn()
        finally:
            if own:
                self.end_stroke()

    def stamp(self, axis: int, index: int, row: float, col: float) -> Optional[BBox]:
        """One dab; returns the slice bbox (r0, c0, r1, c1), None if outside."""
        value = self._value()
        r, c = int(round(row)), int(round(col))
        return self._run(lambda: self._dab(axis, index, r, c, value))

    def stroke(self, axis: int, index: int, points: Sequence[Tuple[float, float]]) -> Optional[BBox]:
        """Dabs along the segments between successive points, no gaps."""
        value = self._value()
        pts = [(int(round(r)), int(round(c))) for r, c in points]

        def go() -> Optional[BBox]:
            box: Optional[BBox] = None
            if len(pts) == 1:
                return self._dab(axis, index, pts[0][0], pts[0][1], value)
            for (ra, ca), (rb, cb) in zip(pts[:-1], pts[1:]):
                for r, c in iter_line_rc(ra, ca, rb, cb):
                    box = _union(box, self._dab(axis, index, r, c, value))
            return box

        return self._run(go)

    def fill(self, axis: int, index: int, row: float, col: float) -> int:
        """2D flood fill (4-connected) of the region around (row, col) in one slice.

        The region is every voxel connected to the seed that holds the seed's value; it is set to the
        active label (0 in erase mode). With a threshold (paint mode) only the voxels in its range that
        are connected to the seed inside that region are set; a seed outside the range sets nothing.
        One undo step. Returns how many voxels changed (0 when the seed is outside the slice or already
        holds the value).
        """
        value = self._value()
        ra, ca = self._slice_dims(axis)
        r, c = int(round(row)), int(round(col))
        h, w = self.data.shape[ra], self.data.shape[ca]
        index = int(index)
        if not (0 <= index < self.data.shape[axis]) or not (0 <= r < h) or not (0 <= c < w):
            return 0
        sel: List[object] = [index, index, index]
        sel[ra] = slice(None)
        sel[ca] = slice(None)
        plane = self.data[tuple(sel)]
        seed = plane[r, c]
        if seed == value:
            return 0
        same = plane == seed
        ok = self._in_range(tuple(sel))
        if ok is not None:
            same = same & ok
            if not same[r, c]:
                return 0
        region = np.zeros((h, w), dtype=bool)
        stack = [(r, c)]
        while stack:
            y, x = stack.pop()
            if region[y, x] or not same[y, x]:
                continue
            lo = x
            while lo > 0 and same[y, lo - 1] and not region[y, lo - 1]:
                lo -= 1
            hi = x
            while hi < w - 1 and same[y, hi + 1] and not region[y, hi + 1]:
                hi += 1
            region[y, lo : hi + 1] = True
            for ny in (y - 1, y + 1):
                if 0 <= ny < h:
                    open_ = same[ny, lo : hi + 1] & ~region[ny, lo : hi + 1]
                    prev = False
                    for k, flag in enumerate(open_):
                        if flag and not prev:
                            stack.append((ny, lo + k))
                        prev = bool(flag)
        rr, cc = np.nonzero(region)
        coords: List[object] = [index, index, index]
        coords[ra] = rr
        coords[ca] = cc
        key = tuple(coords)

        def go() -> int:
            flat = np.ravel_multi_index(key, self.data.shape)
            old = self.data[key].copy()
            self.data[key] = value
            if self._active is not None:
                self._active.append((flat, old))
            return int(rr.size)

        return self._run(go)

    def fill_polygon(self, axis: int, index: int, points: Sequence[Tuple[float, float]]) -> int:
        """Fill the inside of a closed outline (``points`` as (row, col), at least 3) in one slice.

        Even-odd rule on voxel centers; the outline's own voxels count as inside. The value is the
        active label (0 in erase mode); the brush size and 3-D option do not apply. With a threshold
        (paint mode) only the voxels in its range are set.
        One undo step. Returns how many voxels changed.
        """
        value = self._value()
        ra, ca = self._slice_dims(axis)
        index = int(index)
        if not (0 <= index < self.data.shape[axis]):
            return 0
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        if pts.shape[0] < 3 or not np.all(np.isfinite(pts)):
            raise ValueError(f"points: got {pts.shape[0]} finite point(s), expected at least 3")
        h, w = self.data.shape[ra], self.data.shape[ca]
        r0 = max(0, int(np.floor(pts[:, 0].min())))
        r1 = min(h - 1, int(np.ceil(pts[:, 0].max())))
        c0 = max(0, int(np.floor(pts[:, 1].min())))
        c1 = min(w - 1, int(np.ceil(pts[:, 1].max())))
        if r1 < r0 or c1 < c0:
            return 0
        yy, xx = np.mgrid[r0 : r1 + 1, c0 : c1 + 1]
        inside = np.zeros(yy.shape, dtype=bool)
        nxt = np.roll(pts, -1, axis=0)
        for (ya, xa), (yb, xb) in zip(pts, nxt):
            if ya == yb:
                continue
            cross = (ya > yy) != (yb > yy)
            xcut = (xb - xa) * (yy - ya) / (yb - ya) + xa
            inside ^= cross & (xx < xcut)
        closed = np.vstack([pts, pts[:1]])
        for (ya, xa), (yb, xb) in zip(closed[:-1], closed[1:]):  # the outline itself
            for r, c in iter_line_rc(round(ya), round(xa), round(yb), round(xb)):
                if r0 <= r <= r1 and c0 <= c <= c1:
                    inside[r - r0, c - c0] = True
        sel: List[object] = [index, index, index]
        sel[ra] = slice(r0, r1 + 1)
        sel[ca] = slice(c0, c1 + 1)
        sub = self.data[tuple(sel)]
        ok = self._in_range(tuple(sel))
        if ok is not None:
            inside = inside & ok
        rr, cc = np.nonzero(inside & (sub != value))
        if rr.size == 0:
            return 0
        coords: List[object] = [index, index, index]
        coords[ra] = rr + r0
        coords[ca] = cc + c0
        key = tuple(coords)

        def go() -> int:
            flat = np.ravel_multi_index(key, self.data.shape)
            old = self.data[key].copy()
            self.data[key] = value
            if self._active is not None:
                self._active.append((flat, old))
            return int(rr.size)

        return self._run(go)

    def replace_index(self, index: int, mask: np.ndarray) -> int:
        """Replace one label in background or its own voxels as a single undo step."""
        if self._active is not None:
            self.end_stroke()
        if (isinstance(index, (bool, np.bool_)) or not isinstance(index, (int, np.integer))
                or not 1 <= int(index) <= np.iinfo(self.data.dtype).max):
            raise ValueError(f"index: expected a positive integer that fits {self.data.dtype}")
        if not isinstance(mask, np.ndarray) or mask.dtype != bool or mask.shape != self.data.shape:
            raise ValueError(f"mask: expected a boolean array of shape {self.data.shape}")
        index = int(index)
        changed = ((self.data == index) & ~mask) | ((self.data == 0) & mask)
        flat = np.flatnonzero(changed)
        if not flat.size:
            return 0
        self._active = [(flat, self.data[changed])]
        self.data[changed] = mask[changed].astype(self.data.dtype) * index
        self.end_stroke()
        return int(flat.size)

    def clear_value(self, value: int) -> int:
        """Set every voxel holding ``value`` to 0 as one undo step; returns how many changed."""
        if self._active is not None:
            self.end_stroke()
        if isinstance(value, bool) or int(value) != value or int(value) < 1:
            raise ValueError(f"value: got {value!r}, expected an integer >= 1")
        key = np.nonzero(self.data == int(value))
        flat = np.ravel_multi_index(key, self.data.shape)
        if flat.size == 0:
            return 0
        self._active = [(flat, self.data[key].copy())]
        self.data[key] = 0
        self.end_stroke()
        return int(flat.size)

    # -- undo -------------------------------------------------------------
    def begin_stroke(self) -> None:
        if self._active is None:
            self._active = []

    def end_stroke(self) -> bool:
        """Close the stroke in progress; True when it changed any voxel.

        Keep the latest stroke even when it alone exceeds max_undo_bytes.
        Evict older steps first until the history fits or only that stroke remains.
        """
        parts, self._active = self._active, None
        if not parts:
            return False
        flat = np.concatenate([p[0] for p in parts])
        old = np.concatenate([p[1] for p in parts])
        flat, first = np.unique(flat, return_index=True)  # keep earliest old value per voxel
        if self.data.size - 1 <= np.iinfo(np.int32).max:
            flat = flat.astype(np.int32, copy=False)
        old = old[first]
        self._undo.append((flat, old))
        self._stamps.append(next(_STEPS))
        self._undo_bytes += flat.nbytes + old.nbytes
        while len(self._undo) > 1 and self._undo_bytes > self.max_undo_bytes:
            f, o = self._undo.pop(0)
            self._stamps.pop(0)
            if f is not None:
                self._undo_bytes -= f.nbytes + o.nbytes
        return True

    def cancel_stroke(self) -> bool:
        """Drop the stroke in progress, restoring its voxels from its own record.

        Works whatever max_undo_bytes is; nothing is added to the undo history.
        True when the stroke had changed any voxel.
        """
        parts, self._active = self._active, None
        if not parts:
            return False
        for flat, old in reversed(parts):
            self.data[np.unravel_index(flat, self.data.shape)] = old
        return True

    def undo(self) -> bool:
        if self._active is not None:
            self.end_stroke()
        if not self._undo:
            return False
        flat, old = self._undo.pop()
        self._stamps.pop()
        if flat is None:
            old()
            return True
        self._undo_bytes -= flat.nbytes + old.nbytes
        self.data[np.unravel_index(flat, self.data.shape)] = old
        return True

    def push_undo(self, restore: Callable[[], None]) -> None:
        """One undo step for a change that is not one of voxels: :meth:`undo` calls ``restore``."""
        if self._active is not None:
            self.end_stroke()
        self._undo.append((None, restore))
        self._stamps.append(next(_STEPS))

    def next_undo_is_voxels(self) -> bool:
        return self._active is not None or bool(self._undo and self._undo[-1][0] is not None)

    def can_undo(self) -> bool:
        return bool(self._undo)

    def last_step(self) -> int:
        """Order of the step :meth:`undo` takes back, comparable across editors; 0 without one."""
        return self._stamps[-1] if self._stamps else 0
