"""Tk-free 3D engine of the viewer: orthographic ray casting in pure numpy.

One pass of front-to-back ray marching composites every 3D layer in depth order, so an object inside
a glass shell shows or hides correctly from every angle. Layer modes:

- ``mip``: image maximum intensity projection; it enters the depth order at the depth of each ray's maximum.
- ``composite``: image alpha compositing along the ray with an opacity transfer function (``tf``).
- ``surface``: mask surface (``volume > 0``), shaded with gradient normals; ``glass=True`` draws a
  translucent shell with edge emphasis (entry and exit surfaces both show).
- ``atlas``: per-label surfaces (integer label volume), label colors, a chosen label subset.

Conventions: volumes are 3D arrays in one common grid (``shape`` identical for all layers); voxel
centers sit on integer indices; the identity camera looks along +axis 2, image columns follow axis 0 and
image rows follow axis 1, so ``image[row, col]`` shows ``volume[col, row, :]`` (a transposed projection).
That identity camera has axis 1 pointing down the image, i.e. upside down against the viewer's 2D X-Y slice
view (which draws ``(y, x)`` with y increasing upward). The viewer therefore starts and resets on
:func:`default_camera` (``rot = diag(1, -1, -1)``: axis 0 to the right, axis 1 up, looking along -axis 2 from
the +axis 2 side), whose image is the 2D X-Y view with the same up direction and left-right.
``Camera.rot`` maps world offsets from the volume center (spacing applied) to view coordinates
``(right, down, depth)``.

The engine sits behind :class:`Renderer`; :func:`set_renderer` replaces the engine behind the same
:func:`render` call. The Rust engine is one compiled file inside this package (``brkraw_viewer._accel``);
the general wheel and a plain install from source do not have it. It is used when it imports
(``BRKRAW_VIEWER_3D=numpy`` forces numpy); numpy is the fallback, also on any error. The separate package
``brkraw-viewer-accel`` of viewer 0.6.0 is never used, also when it is still installed.
"""
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import colormaps

MODES = ("mip", "composite", "surface", "atlas")
QUALITIES = ("fast", "full")
#: Cut-away that removes nothing: ``(lo, hi)`` of each volume axis as fractions of its length.
FULL_CLIP = ((0.0, 1.0), (0.0, 1.0), (0.0, 1.0))


@dataclass
class Layer3D:
    """One layer drawn in 3D. ``volume`` is in the common grid; ``mode`` is one of :data:`MODES`.

    ``tf`` is a piecewise-linear opacity transfer function, control points ``(x, opacity)`` with ``x`` the
    value position in ``[vmin, vmax]`` scaled to ``[0, 1]``; outside the span of the points a sample is fully
    transparent. ``labels`` (atlas) selects the drawn labels (None = all non-zero). ``color`` colors a
    mask surface (default: the top of ``lut``); ``label_colors`` is an ``(n, 3)`` uint8 table (default: the
    viewer's label palette).
    """

    volume: Any
    mode: str = "mip"
    lut: Any = None
    vmin: float = 0.0
    vmax: float = 1.0
    opacity: float = 1.0
    tf: Optional[Sequence[Tuple[float, float]]] = None
    glass: bool = False
    glass_alpha: float = 0.12
    labels: Optional[Sequence[int]] = None
    label_colors: Any = None
    color: Optional[Tuple[int, int, int]] = None
    name: str = ""

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode: got {self.mode!r}, expected one of {MODES}")
        vol = np.asarray(self.volume)
        if vol.ndim != 3:
            raise ValueError(f"volume: got {vol.ndim} dimensions, expected 3")
        self.volume = vol
        if self.lut is None:
            self.lut = colormaps.lut("gray")
        self.lut = np.asarray(self.lut, dtype=np.uint8)
        if self.lut.shape != (256, 3):
            raise ValueError(f"lut: got shape {self.lut.shape}, expected (256, 3)")
        if not 0.0 <= float(self.opacity) <= 1.0:
            raise ValueError(f"opacity: got {self.opacity!r}, expected a value between 0.0 and 1.0")
        if self.tf is None:
            self.tf = ((0.0, 0.0), (1.0, 1.0))
        pts = sorted((float(x), float(a)) for x, a in self.tf)
        if len(pts) < 2:
            raise ValueError("tf: got fewer than 2 control points, expected at least 2")
        self.tf = tuple(pts)


@dataclass
class Settings3D:
    """Global 3D settings: ``step`` in voxels (full quality), headlight ``light`` (view space, toward the
    light), ``ambient`` share, ``background`` color and the early-ray-termination ``early_stop`` opacity."""

    step: float = 1.0
    light: Tuple[float, float, float] = (0.3, -0.4, -1.0)
    ambient: float = 0.35
    background: Tuple[int, int, int] = (0, 0, 0)
    early_stop: float = 0.98


@dataclass
class Scene:
    layers: List[Layer3D]
    spacing: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    settings: Settings3D = field(default_factory=Settings3D)
    #: Cut-away: ``(lo, hi)`` per volume axis (fractions, see :data:`FULL_CLIP`); voxels outside are not drawn.
    clip: Optional[Tuple[Tuple[float, float], ...]] = None
    #: Boolean volume in the common grid; only voxels inside it are drawn.
    mask: Any = None

    @property
    def shape(self) -> Tuple[int, int, int]:
        if not self.layers:
            raise ValueError("layers: got none, expected at least one 3D layer")
        shape = tuple(self.layers[0].volume.shape)
        for lay in self.layers:
            if tuple(lay.volume.shape) != shape:
                raise ValueError(f"volume: got shape {lay.volume.shape}, expected {shape} (common grid)")
        return shape  # type: ignore[return-value]


def clip_slices(shape: Sequence[int], clip: Sequence[Tuple[float, float]]) -> Tuple[slice, ...]:
    """The voxel index range each axis keeps for the fractions ``clip``."""
    out = []
    for n, (lo, hi) in zip(shape, clip):
        a = int(round(min(max(float(lo), 0.0), 1.0) * n))
        b = int(round(min(max(float(hi), 0.0), 1.0) * n))
        out.append(slice(a, max(a, b)))
    return tuple(out)


def keep_voxels(scene: "Scene") -> Optional[np.ndarray]:
    """The voxels the cut-away (``scene.clip`` and ``scene.mask``) leaves; None when nothing is cut.

    Both engines apply it to the arrays they march, so the accelerator needs no knowledge of the cut.
    """
    shape = scene.shape
    keep = None
    if scene.clip is not None and tuple(tuple(p) for p in scene.clip) != FULL_CLIP:
        keep = np.zeros(shape, dtype=bool)
        keep[clip_slices(shape, scene.clip)] = True
    if scene.mask is not None:
        mask = np.asarray(scene.mask, dtype=bool)
        if mask.shape != shape:
            raise ValueError(f"mask: got shape {mask.shape}, expected {shape} (common grid)")
        keep = mask if keep is None else keep & mask
    return keep


def rotation_matrix(axis: str, degrees: float) -> np.ndarray:
    """Rotation about the view axis ``'x'``, ``'y'`` or ``'z'`` (right-handed, view ``(right, down, depth)``)."""
    a = np.deg2rad(float(degrees))
    c, s = np.cos(a), np.sin(a)
    if axis == "x":
        m = [[1, 0, 0], [0, c, -s], [0, s, c]]
    elif axis == "y":
        m = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    elif axis == "z":
        m = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    else:
        raise ValueError(f"axis: got {axis!r}, expected 'x', 'y' or 'z'")
    return np.asarray(m, dtype=np.float64)


@dataclass
class Camera:
    """``rot`` world to view; ``zoom`` 1 fits the volume diagonal into the short image side; ``pan`` is
    ``(right, down)`` as a fraction of the short image side."""

    rot: np.ndarray = field(default_factory=lambda: np.eye(3))
    zoom: float = 1.0
    pan: Tuple[float, float] = (0.0, 0.0)

    def rotated(self, axis: str, degrees: float) -> "Camera":
        """A new camera turned about a view axis."""
        return Camera(rotation_matrix(axis, degrees) @ np.asarray(self.rot), self.zoom, self.pan)

    def dragged(self, dx: float, dy: float, degrees_per_unit: float = 0.5) -> "Camera":
        """Rotate by a mouse drag: ``dx`` turns about the view's vertical axis, ``dy`` about the horizontal one."""
        m = rotation_matrix("x", -dy * degrees_per_unit) @ rotation_matrix("y", -dx * degrees_per_unit)
        return Camera(m @ np.asarray(self.rot), self.zoom, self.pan)

    def zoomed(self, factor: float) -> "Camera":
        return Camera(self.rot, float(np.clip(self.zoom * float(factor), 0.05, 50.0)), self.pan)

    def panned(self, dx: float, dy: float) -> "Camera":
        return Camera(self.rot, self.zoom, (self.pan[0] + dx, self.pan[1] + dy))


def default_camera() -> Camera:
    """The viewer's upright starting camera: same up and left-right as the 2D X-Y slice view."""
    return Camera(rot=np.diag([1.0, -1.0, -1.0]))


def pixels_per_unit(scene: Scene, camera: Camera, size: Tuple[int, int]) -> float:
    """Image pixels per world unit (voxel * spacing) for ``size = (width, height)``."""
    shape = np.asarray(scene.shape, dtype=np.float64) * np.asarray(scene.spacing, dtype=np.float64)
    return float(min(size) / np.linalg.norm(shape) * camera.zoom)


class Renderer:
    """Interface of a 3D engine; an accelerator implements ``render`` and is installed with :func:`set_renderer`."""

    name = "base"

    def render(self, scene: Scene, camera: Camera, size: Tuple[int, int], quality: str = "full",
               cancel: Optional[Callable[[], bool]] = None) -> Optional[np.ndarray]:
        raise NotImplementedError


def _sample_nearest(flat: np.ndarray, shape, pos: np.ndarray) -> np.ndarray:
    nx, ny, nz = shape
    ix = np.clip(np.floor(pos[:, 0] + 0.5), 0, nx - 1).astype(np.intp)
    iy = np.clip(np.floor(pos[:, 1] + 0.5), 0, ny - 1).astype(np.intp)
    iz = np.clip(np.floor(pos[:, 2] + 0.5), 0, nz - 1).astype(np.intp)
    return flat[(ix * ny + iy) * nz + iz]


def _sample_linear(flat: np.ndarray, shape, pos: np.ndarray) -> np.ndarray:
    nx, ny, nz = shape
    x = np.clip(pos[:, 0], 0, nx - 1)
    y = np.clip(pos[:, 1], 0, ny - 1)
    z = np.clip(pos[:, 2], 0, nz - 1)
    x0 = np.minimum(np.floor(x), max(nx - 2, 0)).astype(np.intp)
    y0 = np.minimum(np.floor(y), max(ny - 2, 0)).astype(np.intp)
    z0 = np.minimum(np.floor(z), max(nz - 2, 0)).astype(np.intp)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    fz = (z - z0).astype(np.float32)
    x1 = np.minimum(x0 + 1, nx - 1)
    y1 = np.minimum(y0 + 1, ny - 1)
    z1 = np.minimum(z0 + 1, nz - 1)
    b00 = (x0 * ny + y0) * nz
    b01 = (x0 * ny + y1) * nz
    b10 = (x1 * ny + y0) * nz
    b11 = (x1 * ny + y1) * nz

    def lerp(a, b, f):
        return a + (b - a) * f

    c00 = lerp(flat[b00 + z0], flat[b00 + z1], fz)
    c01 = lerp(flat[b01 + z0], flat[b01 + z1], fz)
    c10 = lerp(flat[b10 + z0], flat[b10 + z1], fz)
    c11 = lerp(flat[b11 + z0], flat[b11 + z1], fz)
    return lerp(lerp(c00, c01, fy), lerp(c10, c11, fy), fx)


class _Prepared:
    """A layer reduced to what the march needs."""

    def __init__(self, lay: Layer3D, shape, keep: Optional[np.ndarray] = None) -> None:
        self.lay = lay
        self.mode = lay.mode
        self.shape = shape
        self.opacity = float(lay.opacity)
        if lay.mode in ("mip", "composite"):
            vol = np.nan_to_num(np.asarray(lay.volume, dtype=np.float32), nan=float(lay.vmin) - 1.0,
                                posinf=float(lay.vmax), neginf=float(lay.vmin) - 1.0)
            if keep is not None:
                vol[~keep] = float(lay.vmin) - 1.0
            self.flat = np.ascontiguousarray(vol).reshape(-1)
            self.vmin = float(lay.vmin)
            span = float(lay.vmax) - self.vmin
            self.span = span if span > 0 else 1.0
            self.tf_x = np.asarray([p[0] for p in lay.tf], dtype=np.float64)
            self.tf_a = np.asarray([p[1] for p in lay.tf], dtype=np.float64)
        else:
            raw = np.asarray(lay.volume)
            if lay.mode == "surface":
                lab = np.nan_to_num(raw.astype(np.float64), nan=0.0) > 0
                lab = lab.astype(np.int32)
                top = tuple(int(c) for c in (lay.color if lay.color is not None else lay.lut[255]))
                self.sel = np.array([False, True])
                self.colors = np.array([(0, 0, 0), top], dtype=np.float32)
            else:
                lab = np.rint(np.nan_to_num(raw.astype(np.float64), nan=0.0)).astype(np.int64)
                lab = np.where(lab < 0, 0, lab)
                top_label = int(lab.max()) if lab.size else 0
                n = top_label + 1
                self.sel = np.zeros(n, dtype=bool)
                if lay.labels is None:
                    self.sel[1:] = True
                else:
                    for v in lay.labels:
                        if 0 < int(v) < n:
                            self.sel[int(v)] = True
                table = lay.label_colors
                if table is None:
                    table = colormaps.label_color_table(n)
                table = np.asarray(table, dtype=np.float32)
                if len(table) < n:  # extend by cycling
                    table = table[(np.arange(n)) % len(table)]
                self.colors = table[:n]
                lab = lab.astype(np.int32)
            if keep is not None:
                lab = np.where(keep, lab, 0).astype(np.int32)
            self.flat = np.ascontiguousarray(lab).reshape(-1)
            self.state: Optional[np.ndarray] = None
        self.lut_f = np.asarray(lay.lut, dtype=np.float32)

    def norm_index(self, vals: np.ndarray) -> np.ndarray:
        return np.clip((vals - self.vmin) / self.span, 0.0, 1.0)


def _normals(flat: np.ndarray, shape, pos: np.ndarray, lab: np.ndarray) -> np.ndarray:
    """Gradient of the indicator of ``lab`` (Sobel-weighted 3x3x2 neighborhood) at the nearest voxels; this
    points into the object. ``(n, 3)`` float32 in voxel units."""
    nx, ny, nz = shape
    idx = [np.clip(np.floor(pos[:, a] + 0.5), 0, shape[a] - 1).astype(np.intp) for a in range(3)]
    grad = np.zeros((len(lab), 3), dtype=np.float32)
    offs = (-1, 0, 1)
    for ax in range(3):
        o1, o2 = [a for a in range(3) if a != ax]
        for b in offs:
            for c in offs:
                w = float((2 - abs(b)) * (2 - abs(c)))
                for sgn in (1, -1):
                    cur = [idx[0], idx[1], idx[2]]
                    cur[ax] = np.clip(idx[ax] + sgn, 0, shape[ax] - 1)
                    cur[o1] = np.clip(idx[o1] + b, 0, shape[o1] - 1)
                    cur[o2] = np.clip(idx[o2] + c, 0, shape[o2] - 1)
                    ind = flat[(cur[0] * ny + cur[1]) * nz + cur[2]] == lab
                    grad[:, ax] += sgn * w * ind
    return grad


def _quantize(acc_c: np.ndarray, acc_a: np.ndarray, st: Settings3D, width: int, height: int) -> np.ndarray:
    """Composite the accumulators over the background into the ``(height, width, 4)`` uint8 image."""
    bg = np.asarray(st.background, dtype=np.float32)
    out = np.empty((width * height, 4), dtype=np.uint8)
    rgb = acc_c + (1.0 - acc_a)[:, None] * bg[None, :]
    out[:, :3] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    out[:, 3] = np.clip(np.rint(acc_a * 255.0), 0, 255).astype(np.uint8)
    return out.reshape(height, width, 4)


class NumpyRenderer(Renderer):
    """The pure numpy ray caster."""

    name = "numpy"

    def render(self, scene: Scene, camera: Camera, size: Tuple[int, int], quality: str = "full",
               cancel: Optional[Callable[[], bool]] = None) -> Optional[np.ndarray]:
        if quality not in QUALITIES:
            raise ValueError(f"quality: got {quality!r}, expected one of {QUALITIES}")
        width, height = int(size[0]), int(size[1])
        if width < 1 or height < 1:
            raise ValueError(f"size: got {size!r}, expected a positive (width, height)")
        shape = scene.shape
        st = scene.settings
        if quality == "fast":
            rw, rh = max(width // 2, 8), max(height // 2, 8)
            step = max(float(st.step), 0.1) * 2.0
            linear = False
        else:
            rw, rh = width, height
            step = max(float(st.step), 0.1)
            linear = True
        acc = self._march_acc(scene, camera, (rw, rh), step, linear, cancel)
        if acc is None:
            return None
        rgba = _quantize(acc[0], acc[1], scene.settings, rw, rh)
        if (rw, rh) != (width, height):
            ys = np.minimum(np.arange(height) * rh // height, rh - 1)
            xs = np.minimum(np.arange(width) * rw // width, rw - 1)
            rgba = rgba[ys][:, xs]
        return rgba

    def _march_acc(self, scene, camera, size, step, linear, cancel):
        """Float accumulators ``(acc_c (n, 3) in 0..255, acc_a (n,) in 0..1)`` of every ray, or None on cancel."""
        shape = scene.shape
        st = scene.settings
        width, height = size
        spacing = np.asarray(scene.spacing, dtype=np.float64)
        rot = np.asarray(camera.rot, dtype=np.float64)
        scale = pixels_per_unit(scene, camera, size)
        m = float(min(width, height))
        cols = (np.arange(width) + 0.5 - width / 2.0 - camera.pan[0] * m) / scale
        rows = (np.arange(height) + 0.5 - height / 2.0 - camera.pan[1] * m) / scale
        uu, vv = np.meshgrid(cols, rows)  # (h, w)
        u = uu.reshape(-1)
        v = vv.reshape(-1)
        center = (np.asarray(shape, dtype=np.float64) - 1.0) / 2.0
        origin = center + (u[:, None] * rot[0][None, :] + v[:, None] * rot[1][None, :]) / spacing
        dvox = rot[2] / spacing  # per world unit of depth (rot[2] is unit length)
        # Slab test against the voxel box [-0.5, n - 0.5] on every axis.
        lo = -0.5 * np.ones(3)
        hi = np.asarray(shape, dtype=np.float64) - 0.5
        safe = np.where(np.abs(dvox) < 1e-12, 1e-12, dvox)
        t1 = (lo - origin) / safe
        t2 = (hi - origin) / safe
        t_in = np.minimum(t1, t2)
        t_out = np.maximum(t1, t2)
        parallel = np.abs(dvox) < 1e-12
        inside = (origin >= lo) & (origin <= hi)
        t_in = np.where(parallel[None, :], np.where(inside, -np.inf, np.inf), t_in)
        t_out = np.where(parallel[None, :], np.where(inside, np.inf, -np.inf), t_out)
        t0 = t_in.max(axis=1)
        t1e = t_out.min(axis=1)
        hit = t1e > t0
        nsteps = np.where(hit, np.ceil((t1e - t0) / step), 0).astype(np.int64)
        nsteps = np.maximum(nsteps, np.where(hit, 1, 0))
        t0 = np.where(hit, t0, 0.0)
        npx = width * height
        acc_c = np.zeros((npx, 3), dtype=np.float32)
        acc_a = np.zeros(npx, dtype=np.float32)
        keep = keep_voxels(scene)
        prepared = [_Prepared(l, shape, keep) for l in scene.layers]
        light = np.asarray(st.light, dtype=np.float64)
        light = light / max(np.linalg.norm(light), 1e-9)
        ambient = float(st.ambient)
        ref = float(np.min(spacing))
        wstep = step * ref  # world length of one step
        sample = _sample_linear if linear else _sample_nearest
        max_steps = int(nsteps.max()) if npx else 0
        base_pix = np.flatnonzero(hit)
        dvox32 = dvox.astype(np.float32)

        def position(act: np.ndarray, s: int) -> np.ndarray:
            t = (t0[act] + (s + 0.5) * step).astype(np.float64)
            return origin[act] + t[:, None] * dvox[None, :]

        # MIP pre-pass: value and step of each ray's maximum.
        mips = [p for p in prepared if p.mode == "mip"]
        for p in mips:
            p.mval = np.full(npx, -np.inf, dtype=np.float32)
            p.mstep = np.full(npx, -1, dtype=np.int64)
            for s in range(max_steps):
                if cancel is not None and cancel():
                    return None
                act = base_pix[nsteps[base_pix] > s]
                if act.size == 0:
                    break
                vals = sample(p.flat, shape, position(act, s))
                better = vals > p.mval[act]
                sel = act[better]
                p.mval[sel] = vals[better]
                p.mstep[sel] = s
            shown = np.isfinite(p.mval) & (p.mval > p.vmin)
            p.mstep = np.where(shown, p.mstep, -1)
            p.mrgb = p.lut_f[(p.norm_index(np.where(shown, p.mval, p.vmin)) * 255.0).astype(np.intp)]
        for p in prepared:
            if p.mode in ("surface", "atlas"):
                p.state = np.zeros(npx, dtype=np.int32)

        def add(pix: np.ndarray, rgb: np.ndarray, a: np.ndarray) -> None:
            w = (1.0 - acc_a[pix]) * a
            acc_c[pix] += w[:, None] * rgb
            acc_a[pix] += w

        def shade(p: _Prepared, pix: np.ndarray, pos: np.ndarray, lab: np.ndarray, rgb: np.ndarray):
            g = _normals(p.flat, shape, pos, lab)
            n = -(g / spacing.astype(np.float32)[None, :])  # outward, world
            nv = n @ rot.T.astype(np.float32)
            ln = np.linalg.norm(nv, axis=1)
            flat_n = ln < 1e-6
            nv = nv / np.where(flat_n, 1.0, ln)[:, None]
            nv[flat_n] = (0.0, 0.0, -1.0)
            nv = np.where((nv[:, 2] > 0)[:, None], -nv, nv)
            lam = np.clip(nv @ light.astype(np.float32), 0.0, 1.0)
            k = ambient + (1.0 - ambient) * lam
            return rgb * k[:, None], np.abs(nv[:, 2])

        for s in range(max_steps):
            if cancel is not None and cancel():
                return None
            live = base_pix[(nsteps[base_pix] > s) & (acc_a[base_pix] < st.early_stop)]
            base_pix = live
            if live.size == 0:
                break
            pos_live = None
            for p in prepared:
                if p.mode == "mip":
                    here = live[p.mstep[live] == s]
                    if here.size:
                        add(here, p.mrgb[here], np.full(here.size, p.opacity, dtype=np.float32))
                    continue
                if pos_live is None:
                    pos_live = position(live, s)
                if p.mode == "composite":
                    vals = sample(p.flat, shape, pos_live)
                    x = np.clip((vals - p.vmin) / p.span, 0.0, 1.0)
                    a0 = np.interp(x, p.tf_x, p.tf_a, left=0.0, right=0.0) * p.opacity
                    keep = a0 > 1e-4
                    if not keep.any():
                        continue
                    pix = live[keep]
                    a1 = (1.0 - (1.0 - np.clip(a0[keep], 0.0, 1.0)) ** (wstep / ref)).astype(np.float32)
                    rgb = p.lut_f[(x[keep] * 255.0).astype(np.intp)]
                    add(pix, rgb, a1)
                else:
                    lab = _sample_nearest(p.flat, shape, pos_live)
                    prev = p.state[live]
                    ev = lab != prev
                    p.state[live] = lab
                    if not ev.any():
                        continue
                    glass = p.lay.glass
                    for which in ("in", "out") if glass else ("in",):
                        if which == "in":
                            mk = ev & p.sel[lab]
                            ids = lab
                        else:
                            mk = ev & p.sel[prev]
                            ids = prev
                        if not mk.any():
                            continue
                        pix = live[mk]
                        rgb, nz = shade(p, pix, pos_live[mk], ids[mk], p.colors[ids[mk]])
                        if glass:
                            a = p.opacity * (p.lay.glass_alpha + (1.0 - p.lay.glass_alpha) * (1.0 - nz) ** 2)
                            a = np.clip(a, 0.0, 1.0).astype(np.float32)
                        else:
                            a = np.full(pix.size, p.opacity, dtype=np.float32)
                        add(pix, rgb, a)
        return acc_c, acc_a


_renderer: Renderer = NumpyRenderer()

ENV_ENGINE = "BRKRAW_VIEWER_3D"
_log = logging.getLogger(__name__)
_warned = False


def _warn_once(message: str) -> None:
    global _warned
    if not _warned:
        _warned = True
        _log.warning("%s", message)


class AccelRenderer(NumpyRenderer):
    """The Rust ray caster (``brkraw_viewer._accel``): same geometry, sampling and compositing as
    :class:`NumpyRenderer`, rays in parallel; any runtime error logs once and falls back to numpy."""

    name = "accel"

    def __init__(self, module: Any) -> None:
        self._mod = module
        self.failed = False

    def _march_acc(self, scene, camera, size, step, linear, cancel):
        if self.failed:
            return NumpyRenderer._march_acc(self, scene, camera, size, step, linear, cancel)
        if cancel is not None and cancel():
            return None
        try:
            return self._accel_acc(scene, camera, size, step, linear)
        except Exception as exc:
            self.failed = True
            _warn_once(f"3D accelerator failed ({exc!r}); using the numpy renderer")
            return NumpyRenderer._march_acc(self, scene, camera, size, step, linear, cancel)

    def _accel_acc(self, scene, camera, size, step, linear):
        shape = scene.shape
        st = scene.settings
        width, height = size
        spacing = np.asarray(scene.spacing, dtype=np.float64)
        rot = np.asarray(camera.rot, dtype=np.float64)
        scale = pixels_per_unit(scene, camera, size)
        m = float(min(width, height))
        cols = (np.arange(width) + 0.5 - width / 2.0 - camera.pan[0] * m) / scale
        rows = (np.arange(height) + 0.5 - height / 2.0 - camera.pan[1] * m) / scale
        center = (np.asarray(shape, dtype=np.float64) - 1.0) / 2.0
        light = np.asarray(st.light, dtype=np.float64)
        light = (light / max(np.linalg.norm(light), 1e-9)).astype(np.float32)
        ref = float(np.min(spacing))
        empty_f = np.zeros(0, dtype=np.float32)
        empty_i = np.zeros(0, dtype=np.int32)
        empty_d = np.zeros(0, dtype=np.float64)
        empty_c = np.zeros((0, 3), dtype=np.float32)
        layers = []
        keep = keep_voxels(scene)
        for lay in scene.layers:
            p = _Prepared(lay, shape, keep)
            if p.mode in ("mip", "composite"):
                layers.append((0 if p.mode == "mip" else 1, p.opacity, p.flat, empty_i, p.vmin, p.span,
                               p.tf_x, p.tf_a, np.ascontiguousarray(p.lut_f), np.zeros(0, dtype=bool),
                               empty_c, False, 0.0))
            else:
                layers.append((2, p.opacity, empty_f, np.ascontiguousarray(p.flat, dtype=np.int32), 0.0, 1.0,
                               empty_d, empty_d, np.ascontiguousarray(p.lut_f),
                               np.ascontiguousarray(p.sel, dtype=bool),
                               np.ascontiguousarray(p.colors, dtype=np.float32), bool(lay.glass),
                               float(lay.glass_alpha)))
        out = self._mod.march(
            tuple(int(n) for n in shape), np.ascontiguousarray(cols), np.ascontiguousarray(rows),
            np.ascontiguousarray(rot.reshape(-1)), np.ascontiguousarray(spacing), np.ascontiguousarray(center),
            float(step), bool(linear), light, float(st.ambient), float(st.early_stop), ref, step * ref, layers)
        out = np.asarray(out)
        if out.shape != (width * height, 4):
            raise RuntimeError(f"unexpected accelerator output shape {out.shape}")
        return np.ascontiguousarray(out[:, :3]), np.ascontiguousarray(out[:, 3])


def default_renderer() -> Renderer:
    """The engine the viewer starts with: the Rust accelerator when ``brkraw_viewer._accel`` imports and
    ``BRKRAW_VIEWER_3D`` is not ``numpy``, else numpy (an unusable binary is logged once)."""
    if os.environ.get(ENV_ENGINE, "").strip().lower() == "numpy":
        return NumpyRenderer()
    try:
        from .. import _accel  # type: ignore[attr-defined]

        if not hasattr(_accel, "march"):
            raise ImportError("brkraw_viewer._accel has no 'march'")
        return AccelRenderer(_accel)
    except ImportError:
        return NumpyRenderer()
    except Exception as exc:  # a broken binary must not break the viewer
        _warn_once(f"3D accelerator unusable ({exc!r}); using the numpy renderer")
        return NumpyRenderer()


_renderer = default_renderer()


def get_renderer() -> Renderer:
    return _renderer


def engine() -> str:
    """Name of the active 3D engine (``"accel"`` or ``"numpy"``; ``"numpy"`` after a runtime fallback)."""
    r = _renderer
    return "numpy" if getattr(r, "failed", False) else r.name


def set_renderer(renderer: Optional[Renderer]) -> Renderer:
    """Install an engine (or ``None`` to restore numpy); returns the active renderer."""
    global _renderer
    _renderer = renderer if renderer is not None else NumpyRenderer()
    return _renderer


def render(scene: Scene, camera: Optional[Camera] = None, size: Tuple[int, int] = (256, 256),
           quality: str = "full", cancel: Optional[Callable[[], bool]] = None) -> Optional[np.ndarray]:
    """Render ``scene``: ``(height, width, 4)`` uint8 (RGB over the background, A = coverage), or None when
    ``cancel()`` returned True. ``quality='fast'`` is the reduced path for interaction."""
    return _renderer.render(scene, camera or Camera(), size, quality, cancel)


# Opacity presets for the composite transfer function (value position, opacity).
TF_PRESETS: Dict[str, Tuple[Tuple[float, float], ...]] = {
    "Linear": ((0.0, 0.0), (1.0, 1.0)),
    "Tissue": ((0.0, 0.0), (0.15, 0.0), (0.3, 0.15), (0.6, 0.35), (1.0, 0.6)),
    "Bright structures": ((0.0, 0.0), (0.6, 0.0), (0.75, 0.4), (1.0, 1.0)),
}


# ----- per-layer 3D options (what the Layers box offers) -----

OFF = "Off"
CHOICE_MODES: Dict[str, str] = {"MIP": "mip", "Composite": "composite", "Surface": "surface", "Surfaces": "atlas"}
BACKGROUNDS: Dict[str, Tuple[int, int, int]] = {"black": (0, 0, 0), "gray": (64, 64, 64), "white": (255, 255, 255)}
GLASS_BRAIN = "Glass brain"
VIEW_PRESETS = (GLASS_BRAIN,)


def is_mask_volume(volume: Any) -> bool:
    """True when a label volume holds only 0 and 1 (a mask); anything else is an atlas."""
    vol = np.asarray(volume)
    if vol.size == 0:
        return True
    vals = np.nan_to_num(vol.astype(np.float64), nan=0.0)
    return bool(vals.max() <= 1.0)


def layer_3d_choices(kind: str, volume: Any = None, mask: Optional[bool] = None) -> Tuple[str, ...]:
    """Choices of the "3D" row for a layer kind: image (Off, MIP, Composite), mask (Off, Surface),
    atlas (Off, Surfaces); other kinds have none. A label layer is a mask unless ``mask`` (or, when it is
    None, ``volume``) says it holds more than 0 and 1."""
    if kind == "image":
        return (OFF, "MIP", "Composite")
    if kind == "label":
        if mask is None:
            mask = True if volume is None else is_mask_volume(volume)
        return (OFF, "Surface") if mask else (OFF, "Surfaces")
    return ()


def tf_add_point(tf: Sequence[Tuple[float, float]], x: float, a: float) -> Tuple[Tuple[float, float], ...]:
    """A transfer function with one more control point (position and opacity clamped to 0..1)."""
    pts = [(float(p[0]), float(p[1])) for p in tf]
    pts.append((min(max(float(x), 0.0), 1.0), min(max(float(a), 0.0), 1.0)))
    return tuple(sorted(pts))


def tf_remove_point(tf: Sequence[Tuple[float, float]], index: int) -> Tuple[Tuple[float, float], ...]:
    """Drop control point ``index``; the last two points stay (a curve needs two)."""
    pts = [(float(p[0]), float(p[1])) for p in tf]
    if len(pts) <= 2 or not 0 <= index < len(pts):
        return tuple(pts)
    del pts[index]
    return tuple(pts)


def tf_move_point(tf: Sequence[Tuple[float, float]], index: int, x: float, a: float) -> Tuple[Tuple[float, float], ...]:
    """Move control point ``index``; it stays between its neighbors so the order never changes."""
    pts = [(float(p[0]), float(p[1])) for p in tf]
    if not 0 <= index < len(pts):
        return tuple(pts)
    lo = pts[index - 1][0] if index > 0 else 0.0
    hi = pts[index + 1][0] if index < len(pts) - 1 else 1.0
    pts[index] = (min(max(float(x), lo), hi), min(max(float(a), 0.0), 1.0))
    return tuple(pts)


def tf_nearest(tf: Sequence[Tuple[float, float]], x: float, a: float, radius: float = 0.05) -> Optional[int]:
    """Index of the control point within ``radius`` of ``(x, a)`` (closest first), else None."""
    best, best_d = None, radius
    for i, (px, pa) in enumerate(tf):
        d = float(np.hypot(px - x, pa - a))
        if d <= best_d:
            best, best_d = i, d
    return best


def settings_from_config(cfg: Optional[Dict[str, Any]]) -> Settings3D:
    """Global 3D settings from the viewer config's ``view3d`` mapping (``step``, ``ambient``,
    ``background``); bad or missing values keep the defaults."""
    out = Settings3D()
    cfg = cfg if isinstance(cfg, dict) else {}
    try:
        step = float(cfg.get("step", out.step))
        if np.isfinite(step) and step > 0:
            out.step = min(max(step, 0.25), 8.0)
    except (TypeError, ValueError):
        pass
    try:
        amb = float(cfg.get("ambient", out.ambient))
        if np.isfinite(amb):
            out.ambient = min(max(amb, 0.0), 1.0)
    except (TypeError, ValueError):
        pass
    bg = cfg.get("background")
    if isinstance(bg, str) and bg.lower() in BACKGROUNDS:
        out.background = BACKGROUNDS[bg.lower()]
    return out


def to_png(rgba: np.ndarray, path: str) -> None:
    """Write a rendered ``(h, w, 4)`` image as a PNG (RGB over the background; the engine's alpha is coverage)."""
    from PIL import Image

    Image.fromarray(np.ascontiguousarray(rgba[:, :, :3]), "RGB").save(path, format="PNG")


def png_bytes(rgba: np.ndarray) -> bytes:
    """PNG bytes of the RGB part of a rendered image (fast compression; for display)."""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(rgba[:, :, :3]), "RGB").save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


class RenderWorker:
    """Renders off the caller's thread; a newer ``submit`` cancels the running render and replaces a waiting one.

    ``poll()`` hands over the newest finished image once: ``(token, quality, image)`` or None.
    """

    def __init__(self) -> None:
        import threading

        self._cv = threading.Condition()
        self._gen = 0
        self._job: Optional[Tuple[int, Any, Camera, Tuple[int, int], str, Any]] = None
        self._done: Optional[Tuple[Any, str, np.ndarray]] = None
        self._busy = False
        self._closed = False
        self._thread = None
        self._threading = threading
        self.error: Optional[BaseException] = None

    def submit(self, scene: Scene, camera: Camera, size: Tuple[int, int], quality: str = "full", token: Any = None) -> None:
        with self._cv:
            self._gen += 1
            self._job = (self._gen, scene, camera, (int(size[0]), int(size[1])), quality, token)
            self._busy = True
            if self._thread is None or not self._thread.is_alive():
                self._thread = self._threading.Thread(target=self._loop, name="viewer-3d-render", daemon=True)
                self._thread.start()
            self._cv.notify_all()

    def _loop(self) -> None:
        while True:
            with self._cv:
                while self._job is None and not self._closed:
                    if not self._cv.wait(timeout=5.0) and self._job is None:
                        self._thread = None
                        return
                if self._closed:
                    return
                gen, scene, camera, size, quality, token = self._job
                self._job = None
            try:
                img = get_renderer().render(scene, camera, size, quality, lambda g=gen: self._gen != g)
                err = None
            except BaseException as exc:  # a bad scene must not kill the worker
                img, err = None, exc
            with self._cv:
                if err is not None:
                    self.error = err
                if img is not None and gen == self._gen:
                    self._done = (token, quality, img)
                if self._job is None:
                    self._busy = False
                self._cv.notify_all()

    def poll(self) -> Optional[Tuple[Any, str, np.ndarray]]:
        with self._cv:
            done, self._done = self._done, None
            return done

    @property
    def busy(self) -> bool:
        with self._cv:
            return self._busy

    def wait(self, timeout: float = 30.0) -> bool:
        """Block until no render is pending or running (tests, snapshots); False on timeout."""
        import time

        end = time.monotonic() + timeout
        with self._cv:
            while self._busy:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(timeout=left)
        return True

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._gen += 1
            self._cv.notify_all()
