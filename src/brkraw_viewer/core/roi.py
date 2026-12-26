"""ROI masks and statistics on one display slice."""

import math
from typing import Tuple, Dict, Any, Optional, Sequence
import numpy as np


ROI_SHAPES = ("rect", "ellipse")


def drag_geometry(tool: str, start_uv: Tuple[float, float], end_uv: Tuple[float, float]) -> Tuple[str, Tuple[float, ...]]:
    """Turn a drag operation into an ROI shape and geometry.

    Parameters
    ----------
    tool : str
        'square' or 'circle'.
    start_uv : (u, v)
        Start point of the drag in pixels.
    end_uv : (u, v)
        End point of the drag in pixels.

    Returns
    -------
    (shape, geometry)
        For 'square': ('rect', (u0, u1, v0, v1)) where u0, u1 are min/max of u, etc.
        For 'circle': ('ellipse', (cu, cv, r, r)) where (cu, cv) is the center and r is
        half the distance between start and end.

    Raises
    ------
    ValueError
        If tool is not 'square' or 'circle', or if start and end points are identical.
    """
    u0, v0 = start_uv
    u1, v1 = end_uv

    if u0 == u1 and v0 == v1:
        raise ValueError("drag start and end points must be different")

    if tool == "square":
        return "rect", (min(u0, u1), max(u0, u1), min(v0, v1), max(v0, v1))
    if tool == "circle":
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        r = math.sqrt((u1 - u0)**2 + (v1 - v0)**2) / 2
        return "ellipse", (cu, cv, r, r)

    raise ValueError(f"unknown tool {tool!r}; expected 'square' or 'circle'")


def roi_mask(shape: str, slice_shape: Tuple[int, int], geometry: Sequence[float]) -> np.ndarray:
    """Boolean mask of a temporary ROI on one display slice, clipped to the slice.

    Parameters
    ----------
    shape : str
        "rect" or "ellipse".
    slice_shape : (int, int)
        Size (nu, nv) of the display slice in pixels.
    geometry : sequence of float
        For "rect": (u0, u1, v0, v1), inclusive pixel bounds; the corners may be given in either order.
        For "ellipse": (cu, cv, ru, rv), center and radii in pixels.

    Returns
    -------
    numpy.ndarray
        Bool array of shape ``slice_shape``. A ROI that extends past the slice keeps only the inside
        part; a ROI fully outside the slice gives an all-False mask.

    Raises
    ------
    ValueError
        If ``shape`` is unknown, ``geometry`` has the wrong length or is not finite, or the
        slice or radii are invalid (raised by ``rect_mask`` / ``ellipse_mask``).
    """
    if shape not in ROI_SHAPES:
        raise ValueError(f"unknown ROI shape {shape!r}; expected 'rect' or 'ellipse'")
    if len(slice_shape) != 2:
        raise ValueError("slice_shape must be (nu, nv)")
    nu, nv = int(slice_shape[0]), int(slice_shape[1])

    if len(geometry) != 4:
        raise ValueError(f"geometry for {shape!r} must have 4 values")
    g = [float(x) for x in geometry]
    if not all(math.isfinite(x) for x in g):
        raise ValueError("geometry values must be finite")

    if shape == "rect":
        return rect_mask((nu, nv), g[0], g[1], g[2], g[3])
    return ellipse_mask((nu, nv), g[0], g[1], g[2], g[3])


def rect_mask(shape: Tuple[int, int], u0: float, u1: float, v0: float, v1: float) -> np.ndarray:
    nu, nv = shape
    if nu < 1 or nv < 1:
        raise ValueError("shape must be >= 1")

    ulo, uhi = min(u0, u1), max(u0, u1)
    vlo, vhi = min(v0, v1), max(v0, v1)

    u = np.arange(nu)[:, None]
    v = np.arange(nv)[None, :]

    return (u >= ulo) & (u <= uhi) & (v >= vlo) & (v <= vhi)


def ellipse_mask(shape: Tuple[int, int], cu: float, cv: float, ru: float, rv: float) -> np.ndarray:
    nu, nv = shape
    if nu < 1 or nv < 1:
        raise ValueError("shape must be >= 1")
    if ru <= 0 or rv <= 0:
        raise ValueError("radius must be > 0")

    u = np.arange(nu)[:, None]
    v = np.arange(nv)[None, :]

    return ((u - cu) / ru) ** 2 + ((v - cv) / rv) ** 2 <= 1.0


def roi_stats(values: np.ndarray, mask: np.ndarray, affine: np.ndarray) -> Dict[str, Any]:
    x = np.asarray(values, dtype=np.float64)
    m = np.asarray(mask, dtype=bool)
    if x.shape != m.shape:
        raise ValueError("shape of values and mask must match")

    aff = np.asarray(affine, dtype=np.float64)
    voxel_mm3 = abs(float(np.linalg.det(aff[:3, :3])))

    sel = x[m]
    n_mask = int(sel.size)
    good = sel[np.isfinite(sel)]
    n = int(good.size)
    n_nan = n_mask - n

    res = {
        "n_mask": n_mask,
        "n": n,
        "n_nan": n_nan,
        "mean": float(np.mean(good)) if n > 0 else math.nan,
        "std": float(np.std(good, ddof=1)) if n >= 2 else math.nan,
        "min": float(np.min(good)) if n > 0 else math.nan,
        "max": float(np.max(good)) if n > 0 else math.nan,
        "median": float(np.median(good)) if n > 0 else math.nan,
        "volume_mm3": float(n * voxel_mm3),
        "mask_mm3": float(n_mask * voxel_mm3),
    }
    return res


# View plane -> slice axis. The base images are xy = (y, x), xz = (z, x), zy = (y, z) as
# (row, col); the ROI plane is laid out like volume.take(index, axis), so u, v are the two
# remaining axes in order.
_PLANE_AXIS = {"xy": 2, "xz": 1, "zy": 0}
ROI_TOOLS = ("off", "square", "circle")

# With the "±1 slice" toggle on, a ROI drawn with the mouse also covers one slice on each side along the slice axis.
DRAWN_THICKNESS = 3


def check_thickness(thickness: int) -> int:
    """Validate a ROI thickness (odd, 1 or more) and return it as int; ValueError otherwise."""
    try:
        t = int(thickness)
    except (TypeError, ValueError):
        raise ValueError(f"thickness must be an odd integer >= 1, got {thickness!r}") from None
    if t != thickness or t < 1 or t % 2 == 0:
        raise ValueError(f"thickness must be an odd integer >= 1, got {thickness!r}")
    return t


def roi_slice_range(index: int, thickness: int, n_axis: int) -> Tuple[int, int]:
    """Slices a ROI covers along its slice axis as ``(first, last)``, both inclusive.

    ``thickness`` slices are centered on ``index`` and clipped to ``0..n_axis - 1`` (never wrapped), so a
    ROI at an end of the volume keeps the slices that exist. ValueError for an even or zero thickness,
    an empty axis, or an index outside the axis.
    """
    t = check_thickness(thickness)
    n = int(n_axis)
    i = int(index)
    if n < 1:
        raise ValueError("axis length must be >= 1")
    if not 0 <= i < n:
        raise ValueError(f"index {i} is outside the axis (0..{n - 1})")
    half = t // 2
    return max(0, i - half), min(n - 1, i + half)


def plane_axis(plane: str) -> int:
    """Slice axis (0, 1, 2) shown by a view plane ('xy', 'xz' or 'zy')."""
    try:
        return _PLANE_AXIS[plane]
    except KeyError:
        raise ValueError(f"unknown plane {plane!r}; expected 'xy', 'xz' or 'zy'") from None


def rc_to_uv(plane: str, row: float, col: float) -> Tuple[float, float]:
    """Image (row, col) of a view plane to ROI slice pixels (u, v)."""
    plane_axis(plane)
    # xy and xz images are transposed (row = v, col = u); zy is stored as (u, v).
    return (float(row), float(col)) if plane == "zy" else (float(col), float(row))


def uv_to_rc(plane: str, u: float, v: float) -> Tuple[float, float]:
    """ROI slice pixels (u, v) back to image (row, col) of a view plane."""
    plane_axis(plane)
    return (float(u), float(v)) if plane == "zy" else (float(v), float(u))


def roi_extent(plane: str, shape: str, geometry: Sequence[float]) -> Tuple[float, float, float, float]:
    """Pixel-edge extent (row0, row1, col0, col1) of a ROI in a view plane, for drawing.

    Edges are in image index space (pixel i spans i to i + 1).
    """
    if shape not in ROI_SHAPES:
        raise ValueError(f"unknown ROI shape {shape!r}; expected 'rect' or 'ellipse'")
    if len(geometry) != 4:
        raise ValueError(f"geometry for {shape!r} must have 4 values")
    g = [float(x) for x in geometry]
    if shape == "rect":
        u0, u1 = min(g[0], g[1]), max(g[0], g[1]) + 1.0
        v0, v1 = min(g[2], g[3]), max(g[2], g[3]) + 1.0
    else:
        u0, u1 = g[0] - g[2] + 0.5, g[0] + g[2] + 0.5
        v0, v1 = g[1] - g[3] + 0.5, g[1] + g[3] + 0.5
    ra, ca = uv_to_rc(plane, u0, v0)
    rb, cb = uv_to_rc(plane, u1, v1)
    return min(ra, rb), max(ra, rb), min(ca, cb), max(ca, cb)


class RoiDrag:
    """Tk-free state of the ROI tool on the Viewer tab: tool choice and one drag at a time.

    press / move / release take image (row, col) of one view plane. release returns
    (axis, shape, geometry) for the controller's set_roi, or None when the drag was empty or
    the tool is off. cancel (Esc) drops a drag in progress.
    """

    def __init__(self) -> None:
        self.tool = "off"
        self._plane: Optional[str] = None
        self._start: Optional[Tuple[float, float]] = None
        self._end: Optional[Tuple[float, float]] = None

    @property
    def active(self) -> bool:
        return self.tool != "off"

    @property
    def dragging(self) -> bool:
        return self._start is not None

    def set_tool(self, tool: str) -> None:
        if tool not in ROI_TOOLS:
            raise ValueError(f"unknown ROI tool {tool!r}; expected one of {ROI_TOOLS}")
        self.tool = tool
        self.cancel()

    def cancel(self) -> None:
        self._plane = self._start = self._end = None

    def press(self, plane: str, row: float, col: float) -> bool:
        if not self.active:
            return False
        plane_axis(plane)
        self._plane = plane
        self._start = self._end = rc_to_uv(plane, row, col)
        return True

    def move(self, plane: str, row: float, col: float) -> Optional[Tuple[str, str, Tuple[float, float, float, float]]]:
        """Update the drag; returns (shape, extent) to draw as (plane, shape, extent), or None."""
        if self._start is None or plane != self._plane:
            return None
        self._end = rc_to_uv(plane, row, col)
        if self._end == self._start:
            return None
        shape, geom = drag_geometry(self.tool, self._start, self._end)
        return plane, shape, roi_extent(plane, shape, geom)

    def release(self, plane: str, row: float, col: float) -> Optional[Tuple[int, str, Tuple[float, ...]]]:
        if self._start is None or plane != self._plane:
            self.cancel()
            return None
        start, end = self._start, rc_to_uv(plane, row, col)
        self.cancel()
        if start == end:  # a click without a drag sets nothing
            return None
        shape, geom = drag_geometry(self.tool, start, end)
        return plane_axis(plane), shape, tuple(geom)


def frame_stats(values: np.ndarray) -> Dict[str, Any]:
    """Statistics of the voxel values of one frame inside a ROI.

    ``n_voxels`` counts every value, the others use the finite ones only (``n_finite``). The SD is the
    sample SD (one degree of freedom less) and 0.0 for a single voxel; all four are None without a
    finite voxel.
    """
    vals = np.asarray(values, dtype=float).reshape(-1)
    fin = vals[np.isfinite(vals)]
    out: Dict[str, Any] = {"n_voxels": int(vals.size), "n_finite": int(fin.size)}
    if fin.size == 0:
        out.update(mean=None, sd=None, min=None, max=None)
        return out
    out.update(
        mean=float(fin.mean()),
        sd=float(fin.std(ddof=1)) if fin.size > 1 else 0.0,
        min=float(fin.min()),
        max=float(fin.max()),
    )
    return out


def series_statistics(
    mean: Sequence[float],
    sd: Optional[Sequence[float]] = None,
    n_per_frame: Optional[Sequence[int]] = None,
    n_mask: int = 0,
    frames_expected: Optional[int] = None,
) -> Dict[str, Any]:
    """Statistics of a ROI timecourse (per-frame mean, SD and finite count).

    ``n_voxels`` is the mask size; ``n_finite_min``/``n_finite_max`` the least and most finite voxels in
    a frame (equal when it does not vary). ``mean``/``sd`` are the temporal mean and sample SD (ddof=1)
    of the mean series, ``min``/``max`` its extremes, ``tsnr`` = temporal mean / temporal SD (None when
    the SD is 0 or undefined). Non-finite frames are left out; all None without a finite frame.
    ``frames_expected`` (a truncated scan) is how many frames the scan should have; the statistics use the
    ``n_frames`` available ones and ``n_frames_expected`` says so.
    """
    m = np.asarray(mean, dtype=float).reshape(-1)
    fin = m[np.isfinite(m)]
    counts = [int(c) for c in (np.asarray(n_per_frame).reshape(-1) if n_per_frame is not None else [])]
    out: Dict[str, Any] = {
        "n_voxels": int(n_mask),
        "n_finite_min": min(counts) if counts else None,
        "n_finite_max": max(counts) if counts else None,
        "n_frames": int(m.size),
        "n_frames_expected": int(frames_expected) if frames_expected is not None else int(m.size),
    }
    if fin.size == 0:
        out.update(mean=None, sd=None, min=None, max=None, tsnr=None)
        return out
    t_mean = float(fin.mean())
    t_sd = float(fin.std(ddof=1)) if fin.size > 1 else 0.0
    out.update(
        mean=t_mean,
        sd=t_sd,
        min=float(fin.min()),
        max=float(fin.max()),
        tsnr=(t_mean / t_sd) if t_sd > 0 else None,
    )
    return out


def format_series_statistics(st: Dict[str, Any]) -> str:
    """Text of the statistics panel in a ROI plot window."""

    def fmt(v: Any) -> str:
        return "-" if v is None else f"{v:.6g}"

    lo, hi = st.get("n_finite_min"), st.get("n_finite_max")
    lines = [f"n voxels: {st['n_voxels']}"]
    total = st.get("n_frames_expected")
    if total is not None and total != st.get("n_frames"):
        lines.append(f"frames: {st['n_frames']} of {total} available (statistics use the available frames)")
    if lo is not None and hi is not None and lo != hi:
        lines.append(f"n finite per frame: {lo} to {hi}")
    lines += [
        f"temporal mean: {fmt(st['mean'])}",
        f"temporal SD: {fmt(st['sd'])}",
        f"min (of mean): {fmt(st['min'])}",
        f"max (of mean): {fmt(st['max'])}",
        f"tSNR: {fmt(st['tsnr'])}",
    ]
    return "\n".join(lines)


def sem_series(sd: Sequence[float], n: Sequence[float]) -> "np.ndarray":
    """Standard error per frame: SD / sqrt(n finite voxels); NaN where n is 0 or SD is undefined."""
    sd_a = np.asarray(sd, dtype=float)
    n_a = np.asarray(n, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n_a > 0, sd_a / np.sqrt(np.where(n_a > 0, n_a, 1.0)), np.nan)


def sem_band(mean: Sequence[float], sd: Sequence[float], n: Sequence[float]):
    """(low, high) = mean -/+ 1 SEM per frame, or None when the lengths differ."""
    m = np.asarray(mean, dtype=float)
    sem = sem_series(sd, n)
    if sem.shape != m.shape:
        return None
    return m - sem, m + sem


def roi_csv_text(
    *,
    roi_id: str,
    shape: str,
    axis: str,
    index: int,
    n_voxels: int,
    scan: Any,
    reco: Any,
    mean: Sequence[float],
    sd: Sequence[float],
    n: Sequence[int],
    frames_expected: Optional[int] = None,
    slices: Optional[Tuple[int, int]] = None,
) -> str:
    """CSV of a ROI timecourse: ``#`` header lines, then columns frame, mean, sd, sem, n.

    With ``frames_expected`` above the rows available (a truncated scan) a frame never acquired gets a
    row of NaN (never a value) and an ``available`` column (1 or 0) is added.
    """
    partial = frames_expected is not None and int(frames_expected) > len(mean)
    lines = [
        f"# ROI: {roi_id}",
        f"# shape: {shape}",
        f"# axis: {axis}",
        f"# index: {index}",
    ]
    if slices is not None:
        first, last = int(slices[0]), int(slices[1])
        lines.append(f"# slices: {first}" if first == last else f"# slices: {first}-{last}")
    lines += [
        f"# n voxels: {n_voxels}",
        f"# scan: {scan}",
        f"# reco: {reco}",
    ]
    if partial:
        lines.append(f"# frames available: {len(mean)} of {int(frames_expected)}")  # type: ignore[arg-type]
    lines.append("frame,mean,sd,sem,n,available" if partial else "frame,mean,sd,sem,n")
    sem = sem_series(sd, n) if len(n) == len(sd) else np.full(len(sd), np.nan)
    for i, (a, b) in enumerate(zip(mean, sd)):
        cnt = int(n[i]) if i < len(n) else ""
        lines.append(f"{i},{float(a):.10g},{float(b):.10g},{float(sem[i]):.10g},{cnt}" + (",1" if partial else ""))
    if partial:
        for i in range(len(mean), int(frames_expected)):  # type: ignore[arg-type]
            lines.append(f"{i},nan,nan,nan,,0")
    return "\n".join(lines) + "\n"
