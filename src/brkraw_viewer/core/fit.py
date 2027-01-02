"""Fit a drawing to image edges in a physical distance band (numpy or _accel)."""

from __future__ import annotations

from itertools import product
from numbers import Real

import numpy as np

from .brainmask import _components

try:
    from .. import _accel
except Exception:  # Optional binary, including an incompatible wheel.
    _accel = None


def _box(mask, margin):
    bounds = []
    for axis, size in enumerate(mask.shape):
        occupied = np.flatnonzero(mask.any(axis=tuple(i for i in range(3) if i != axis)))
        pad = int(min(size, margin[axis]))
        bounds.append(slice(max(0, occupied[0] - pad), min(size, occupied[-1] + pad + 1)))
    return tuple(bounds)


def _distance(seeds, spacing, nearest=False):
    """Squared Euclidean distance and optional flat index of the closest seed.

    Along each axis the answer is the lower envelope of equal-curvature
    parabolas. Keep a stack of their centers and crossings per line, working
    on all parallel lines together. Ties go to the earlier center.
    """
    d = np.where(seeds, 0.0, np.inf)
    labels = np.arange(d.size).reshape(d.shape) if nearest else None
    for axis, step in enumerate(spacing):
        n = d.shape[axis]
        if n == 1:
            continue
        lines = np.moveaxis(d, axis, 0).reshape(n, -1)
        centers = np.zeros(lines.shape, dtype=np.intp)
        starts = np.full_like(lines, np.inf)
        top = np.full(lines.shape[1], -1, dtype=np.intp)
        for q in range(n):
            cols = np.flatnonzero(np.isfinite(lines[q]))
            while cols.size:
                level = top[cols]
                first = level < 0
                p = centers[level, cols]
                cross = np.full(cols.size, -np.inf)
                active = ~first
                prev = p[active]
                rows = cols[active]
                cross[active] = ((lines[q, rows] - lines[prev, rows]) /
                                 (2 * step * step * (q - prev)) + (q + prev) * 0.5)
                keep = first | (cross > starts[level, cols])
                dest = cols[keep]
                top[dest] += 1
                centers[top[dest], dest] = q
                starts[top[dest], dest] = cross[keep]
                cols = cols[~keep]
                top[cols] -= 1

        out = np.full_like(lines, np.inf)
        if nearest:
            old = np.moveaxis(labels, axis, 0).reshape(n, -1)
            new = np.zeros_like(old)
        cols = np.flatnonzero(top >= 0)
        level = np.zeros(cols.size, dtype=np.intp)
        for q in range(n):
            while True:
                advance = (level < top[cols]) & (starts[np.minimum(level + 1, n - 1), cols] < q)
                if not advance.any():
                    break
                level[advance] += 1
            p = centers[level, cols]
            out[q, cols] = lines[p, cols] + ((q - p) * step) ** 2
            if nearest:
                new[q, cols] = old[p, cols]
        shape = (n,) + d.shape[:axis] + d.shape[axis + 1:]
        d = np.moveaxis(out.reshape(shape), 0, axis)
        if nearest:
            labels = np.moveaxis(new.reshape(shape), 0, axis)
    return d, labels


def _blur(values, sigmas):
    """Separable Gaussian with half-sample reflection at the box faces."""
    for axis, sigma in enumerate(sigmas):
        radius = int(4 * sigma + 0.5)
        if radius == 0 or values.shape[axis] == 1:
            continue
        x = np.arange(-radius, radius + 1) / sigma
        kernel = np.exp(-0.5 * x * x)
        kernel /= kernel.sum()
        pad = [(0, 0)] * values.ndim
        pad[axis] = (radius, radius)
        lines = np.moveaxis(np.pad(values, pad, mode="symmetric"), axis, 0)
        result = np.zeros_like(np.moveaxis(values, axis, 0))
        for i, weight in enumerate(kernel):
            result += weight * lines[i:i + len(result)]
        values = np.moveaxis(result, 0, axis)
    return values


def _field(image, region, spacing, engine):
    """Three fuzzy tissue classes and a shared cubic multiplicative field."""
    points = np.flatnonzero(region)
    if points.size < 64:
        return None
    # Estimate shading from at most 16384 voxels evenly spaced in array order.
    if points.size > 16384:
        points = points[np.linspace(0, points.size - 1, 16384, dtype=np.intp)]
    y = image.ravel()[points]
    scale = np.percentile(y, 99)
    if scale <= 0 or y.min() == y.max():
        return None
    y = y / scale
    tissue = np.percentile(y, [15, 50, 85])
    box = _box(region, (0, 0, 0))
    axes = []
    for n, bounds in zip(image.shape, box):
        length = bounds.stop - bounds.start
        x = 2 * (np.arange(n) - bounds.start) / max(length - 1, 1) - 1
        axes.append(np.polynomial.legendre.legvander(x, 3).T)
    powers = [p for p in product(range(4), repeat=3) if sum(p) <= 3]
    i, j, k = np.unravel_index(points, image.shape)
    a, b, c = axes
    basis = np.stack([a[u, i] * b[v, j] * c[w, k] for u, v, w in powers])
    field = np.ones_like(y)
    try:
        with np.errstate(divide="raise", invalid="raise", over="raise"):
            for _ in range(30):
                membership = 1 / ((y - tissue[:, None] * field) ** 2 + 1e-8)
                membership /= membership.sum(axis=0)
                weights = membership ** 2
                tissue = (weights * (field * y)).sum(axis=1) / (weights * field ** 2).sum(axis=1)
                first = (weights * tissue[:, None]).sum(axis=0)
                second = (weights * tissue[:, None] ** 2).sum(axis=0)
                # einsum avoids starting a BLAS worker pool for short products.
                matrix = np.einsum("ik,jk->ij", basis * second, basis)
                matrix.flat[::len(powers) + 1] += 1e-5 * second.sum()
                rhs = np.einsum("ik,k->i", basis, first * y)
                coeff = np.linalg.solve(matrix, rhs)
                field = np.maximum(np.einsum("i,ik->k", coeff, basis), 0.05)
    except (np.linalg.LinAlgError, FloatingPointError):
        return None
    if not np.isfinite(coeff).all():
        return None

    # Evaluate the polynomial by contracting one axis at a time.
    table = np.zeros((4, 4, 4))
    table[tuple(zip(*powers))] = coeff
    raw = np.einsum("uvw,ui,vj,wk->ijk", table, a, b, c, optimize=True)
    np.maximum(raw, 0.05, out=raw)
    if not region.all():
        _, nearest = engine.distance(region, spacing, True)
        raw = raw.ravel()[nearest]
    field = engine.blur(raw, 1.0 / spacing)
    median = np.median(field[region])
    if not np.isfinite(median) or median <= 0:
        return None
    return np.clip(field / median, 0.05, 20.0)


def _seeds(mask, inside, spacing, distance, engine):
    core = inside > distance ** 2
    thin = mask & ~core
    if core.any():
        thin &= engine.distance(core, spacing)[0] > (2.5 * distance) ** 2
    if thin.any():
        # Local maxima of the inside distance (including diagonals).
        middle = np.sqrt(inside)
        for axis in range(3):
            lo, hi = _pairs(axis)
            expanded = middle.copy()
            np.maximum(middle[lo], middle[hi], out=expanded[lo])
            np.maximum(expanded[hi], middle[lo], out=expanded[hi])
            middle = expanded
        core |= thin & (np.sqrt(inside) >= middle - 1e-6)
    return core


def _pairs(axis):
    left = [slice(None)] * 3
    right = left.copy()
    left[axis] = slice(None, -1)
    right[axis] = slice(1, None)
    return tuple(left), tuple(right)


def _likelihood(image, core, shell, free, sigmas, engine):
    """The brightness term puts the edge at half height between nearby inside and outside."""
    # Smooth fields need few samples: keep two or more per sigma.
    steps = np.maximum(np.asarray(sigmas) // 2, 1).astype(int)
    grid = tuple(slice(None, None, step) for step in steps)
    values = image[grid]
    at = tuple(np.minimum((axis + step // 2) // step, size - 1)
               for axis, step, size in zip(np.nonzero(free), steps, values.shape))

    def near(selection):
        chosen = selection[grid]
        weight = engine.blur(chosen.astype(float), sigmas / steps)[at]
        total = engine.blur(np.where(chosen, values, 0.0), sigmas / steps)[at]
        return total / np.maximum(weight, 1e-9), weight

    inside, a = near(core)
    outside, b = near(shell)
    gap = inside - outside
    safe = np.where(np.abs(gap) < 0.1, np.where(gap < 0, -0.1, 0.1), gap)
    chance = np.clip(0.5 + (image[free] - 0.5 * (inside + outside)) / safe, 0, 1)
    sure = np.clip((np.abs(gap) - 0.1) / 0.15, 0, 1) * (a > 1e-6) * (b > 1e-6)
    return 0.5 + (chance - 0.5) * sure


def _walk(image, mask, core, free, spacing, chance, smoothness):
    """Solve the free rows of the walker with Jacobi-preconditioned CG."""
    count = chance.size
    index = np.full(mask.shape, -1, dtype=np.int32)
    index[free] = np.arange(count, dtype=np.int32)
    edges = []
    variances = []
    for axis, step in enumerate(spacing):
        a, b = _pairs(axis)
        near = free[a] | free[b]
        if not near.any():
            continue
        jump = (image[a][near] - image[b][near]) ** 2
        variances.append(jump.mean())
        edges.append((index[a][near], index[b][near], core[a][near], core[b][near],
                      jump, (spacing.min() / step) ** 2))
    if not edges:
        return mask
    variance = max(np.mean(variances), 1e-12)
    diagonal = np.zeros(count)
    rhs = np.zeros(count)
    links = []
    for i, j, left, right, jump, scale in edges:
        weight = (np.exp(-jump / variance) + 1e-4) * scale
        for row, seed in ((i, right), (j, left)):
            take = row >= 0
            diagonal[row[take]] += weight[take]
            rhs[row[take]] += weight[take] * seed[take]
        both = (i >= 0) & (j >= 0)
        links.append((i[both], j[both], weight[both]))

    drawn = mask[free].astype(float)
    unit = np.median(diagonal)
    # Increase the strength of neighbor agreement relative to both unary terms.
    penalty = unit / smoothness
    diagonal += 0.11 * penalty
    rhs += penalty * (0.01 * drawn + 0.1 * chance)

    def multiply(x):
        result = diagonal * x
        for i, j, weight in links:
            result[i] -= weight * x[j]
            result[j] -= weight * x[i]
        return result

    def dot(a, b):
        return np.einsum("i,i->", a, b)

    x = drawn.copy()
    residual = rhs - multiply(x)
    search = residual / diagonal
    rho = dot(residual, search)
    tolerance = 1e-6 * dot(rhs, rhs)
    for _ in range(500):
        if dot(residual, residual) <= tolerance:
            break
        applied = multiply(search)
        alpha = rho / dot(search, applied)
        x += alpha * search
        residual -= alpha * applied
        z = residual / diagonal
        next_rho = dot(residual, z)
        search = z + (next_rho / rho) * search
        rho = next_rho
    out = core.copy()
    out[free] = x > 0.5
    return out


class _Numpy:
    distance = staticmethod(_distance)
    blur = staticmethod(_blur)
    walk = staticmethod(_walk)


class _Rust:
    @staticmethod
    def distance(seeds, spacing, nearest=False):
        return _accel.fit_distance(np.ascontiguousarray(seeds), tuple(spacing), nearest)

    @staticmethod
    def blur(values, sigmas):
        return _accel.fit_blur(np.ascontiguousarray(values), tuple(sigmas))

    @staticmethod
    def walk(image, mask, core, free, spacing, chance, smoothness):
        return _accel.fit_mask(np.ascontiguousarray(image), mask, core, free,
                               tuple(spacing), chance, smoothness)


def _clean(mask, result, fixed):
    """Keep foreground attached to a drawing and background attached to old
    background or a box face. Restore any completely covered drawn cavity.
    """
    if np.array_equal(mask, result):
        return result
    def restore(parts, anchors, value, background=False):
        runs, ids = _components(parts)
        missing = set(ids)
        for (i, j, a, b), component in zip(runs, ids):
            if component not in missing:
                continue
            face = (i in (0, mask.shape[0] - 1) or j in (0, mask.shape[1] - 1)
                    or (mask.shape[2] > 1 and (a == 0 or b == mask.shape[2])))
            if (background and face) or anchors[i, j, a:b].any():
                missing.remove(component)
                if not missing:
                    return
        for (i, j, a, b), component in zip(runs, ids):
            if component in missing:
                result[i, j, a:b] = value

    if (result & ~mask).any():
        restore(result, mask, False)
    if (mask & ~result).any():
        restore(~result, ~mask | fixed, True, background=True)
        # A small part close to another core can miss the thin-part seeds.
        restore(mask, result, True)
    if (result & ~mask).any():
        restore(~mask, ~result, False, background=True)
    return result


def _fit_box(mask, image, spacing, distance, direction, smoothness, blocked, even_out, engine):
    finite = np.isfinite(image)
    valid = finite & mask
    if not valid.any():
        return mask
    if np.min(image, where=finite, initial=np.inf) == np.max(image, where=finite, initial=-np.inf):
        return mask
    outside, _ = engine.distance(mask, spacing)
    if even_out:
        field = _field(image, (outside <= distance ** 2) & finite, spacing, engine)
        if field is not None:
            image = image / field
    scale = np.percentile(image[valid], 99.5)
    if scale <= 0:
        return mask
    image = np.clip(np.where(finite, image, 0.0) / scale, 0.0, 1.5)
    inside, _ = engine.distance(~mask, spacing)
    core = _seeds(mask, inside, spacing, distance, engine)
    del inside
    off = outside > distance ** 2
    shell = off & (outside < (4 * distance) ** 2) & finite
    if not shell.any():
        shell = ~mask & finite
    if not shell.any():
        return mask
    del outside
    fixed = ~finite | blocked
    core |= mask & fixed
    off |= ~mask & fixed
    free = ~(core | off)
    if not free.any() or not (core & finite).any():
        return mask
    sigmas = 1.5 * distance / spacing
    chance = _likelihood(image, core & finite, shell, free, sigmas, engine)
    result = engine.walk(image, mask, core, free, spacing, chance, smoothness)
    if result.shape != mask.shape or result.dtype != bool:
        raise ValueError("Unexpected fit result from the accelerator")
    if direction == "grow":
        result = result | mask
    elif direction == "shrink":
        result = result & mask
    return _clean(mask, result, ~free)


def _number(value, name):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real)
            or not np.isfinite(float(value))):
        raise ValueError(name + " must be a finite number")
    return float(value)


def fit_mask(mask, image, voxel_size, *, distance, direction="both", smoothness=3.0,
             three_d=True, blocked=None, even_out=True) -> np.ndarray:
    """Return a new boolean drawing fitted to a 3D image, in array axis order.

    Voxel sizes and the nonnegative distance from the current rim are in mm.
    Smoothness ranges from 0.1 to 10 and defaults to 3.0. At 1 the drawing and
    brightness terms weigh 0.01 and 0.1 times the median sum of edge weights.
    Larger values favor a smoother boundary. With three_d=False each last-axis
    slice has its own seeds, shading estimate and fit. Nonfinite and blocked
    voxels keep their drawn state. Set even_out=False to skip coil field estimation.
    """
    mask = np.asarray(mask)
    image = np.asarray(image)
    if mask.ndim != 3 or image.shape != mask.shape:
        raise ValueError("Mask and image must have the same three-dimensional shape")
    if mask.dtype != bool or image.dtype.kind not in "iuf":
        raise ValueError("Use a boolean mask and a numeric image")
    if blocked is not None:
        blocked = np.asarray(blocked)
        if blocked.shape != mask.shape or blocked.dtype != bool:
            raise ValueError("Blocked must be a boolean array with the mask shape")
    if not isinstance(direction, str) or direction not in ("both", "grow", "shrink"):
        raise ValueError("Direction must be both, grow or shrink")
    if not all(isinstance(x, (bool, np.bool_)) for x in (three_d, even_out)):
        raise ValueError("three_d and even_out must be true or false")
    spacing = np.asarray(voxel_size)
    if (spacing.shape != (3,) or spacing.dtype.kind not in "iuf"
            or not np.isfinite(spacing).all() or (spacing <= 0).any()):
        raise ValueError("Voxel size must have three positive finite lengths in mm")
    spacing = spacing.astype(float)
    distance = _number(distance, "Distance")
    smoothness = _number(smoothness, "Smoothness")
    if distance < 0:
        raise ValueError("Distance must be nonnegative")
    if not 0.1 <= smoothness <= 10:
        raise ValueError("Smoothness must be between 0.1 and 10")

    result = mask.copy()
    if not mask.size or distance < spacing.min():
        return result
    # Allow room for the outer shell, neighboring faces and field estimation.
    margin = np.maximum(np.ceil(4 * distance / spacing) + 3,
                        np.ceil((distance + 4) / spacing) + 1)
    slices = [slice(None)] if three_d else (slice(i, i + 1) for i in range(mask.shape[2]))
    for slab in slices:
        drawing = mask[:, :, slab]
        if not drawing.any() or drawing.all():
            continue
        box = _box(drawing, margin)
        box = box[:2] + (slab,) if not three_d else box
        drawn = np.ascontiguousarray(mask[box])
        values = np.ascontiguousarray(image[box], dtype=float)
        locked = np.zeros_like(drawn) if blocked is None else blocked[box]
        args = drawn, values, spacing, distance, direction, smoothness, locked, even_out
        if _accel is not None and hasattr(_accel, "fit_mask"):
            try:
                result[box] = _fit_box(*args, _Rust)
                continue
            except Exception:
                pass  # Retry the entire box, including the field, in numpy.
        result[box] = _fit_box(*args, _Numpy)
    return result
