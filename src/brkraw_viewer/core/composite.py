"""Layer transparency rules, straight-alpha compositing and label border lines."""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Tuple, Optional, Union, Sequence
import numpy as np


def transparency_mask(values: Any, rules: Optional[Dict[str, Any]] = None) -> np.ndarray:
    v = np.asarray(values, dtype=np.float64)
    mask = np.isnan(v)
    if rules is None or not rules:
        return mask

    for key, val in rules.items():
        if key == "zero":
            if val:
                mask |= (v == 0)
        elif key == "below":
            mask |= (v < val)
        elif key == "abs_below":
            mask |= (np.abs(v) < val)
        elif key == "range":
            lo, hi = val
            if lo > hi:
                raise ValueError(f"range: got {val!r}, expected lo <= hi")
            mask |= (v >= lo) & (v <= hi)
        elif key == "values":
            mask |= np.isin(v, val)
        else:
            raise ValueError(f"rules: got unknown rule {key!r}, expected a known transparency rule")

    return mask


def window_to_index(values: Any, vmin: float, vmax: float) -> np.ndarray:
    v = np.asarray(values, dtype=np.float64)
    vmin = float(vmin)
    vmax = float(vmax)
    if (vmax - vmin) <= 0 or np.isclose(vmin, vmax):
        vmax = vmin + 1.0
    
    norm = np.clip((v - vmin) / (vmax - vmin), 0.0, 1.0)
    norm = np.where(np.isnan(norm), 0.0, norm)
    return np.floor(norm * 255.0).astype(np.uint8)


def layer_rgba(
    values: Any, *, lut: Any, vmin: float, vmax: float, 
    alpha: float = 1.0, visible: bool = True, rules: Optional[Dict[str, Any]] = None
) -> Tuple[np.ndarray, np.ndarray]:
    lut_arr = np.asarray(lut, dtype=np.uint8)
    if lut_arr.shape not in ((256, 3), (256, 4)):  # a fourth column is the alpha of the map
        raise ValueError(f"lut: got shape {lut_arr.shape}, expected shape (256, 3) or (256, 4)")
    
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(f"alpha: got {alpha!r}, expected a value between 0.0 and 1.0")
    
    idx = window_to_index(values, vmin, vmax)
    rgb = lut_arr[idx, :3].astype(np.float32)
    
    hidden = transparency_mask(values, rules)
    
    # a = alpha * (1.0 if visible else 0.0) where not hidden, else 0.0
    vis_val = alpha * (1.0 if visible else 0.0)
    a = np.where(hidden, 0.0, vis_val).astype(np.float32)
    if lut_arr.shape[1] == 4:
        a = a * (lut_arr[idx, 3].astype(np.float32) / 255.0)

    return rgb, a


def effective_ranges(
    window: Tuple[float, float], negative: bool = False, neg_window: Optional[Tuple[float, float]] = None
) -> Tuple[Optional[Tuple[float, float]], Optional[Tuple[float, float]]]:
    """``(positive, negative)`` ranges in use; None for a side that draws nothing.

    Negative off: the positive window as given. Negative on: the positive Low is at least 0 and
    ``neg_window`` holds magnitudes ``(Low, High)`` (None mirrors the positive range): values
    ``v <= -Low`` take the negative map over ``[-High, -Low]``.
    """
    lo, hi = float(window[0]), float(window[1])
    if not negative:
        return (lo, hi), None
    low = max(lo, 0.0)
    pos = (low, hi) if hi > low else None
    neg = neg_window if neg_window is not None else pos
    return pos, None if neg is None else (float(neg[0]), float(neg[1]))


def signed_rgba(
    values: Any, *, lut: Any, vmin: float, vmax: float, negative: bool = False, neg_lut: Any = None,
    neg_window: Optional[Tuple[float, float]] = None, alpha: float = 1.0, visible: bool = True,
    rules: Optional[Dict[str, Any]] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Color and alpha with a positive map and an optional negative map (both one-direction).

    Negative off is :func:`layer_rgba`, except that with Low >= 0 negative values are transparent.
    Negative on: ``v >= +Low`` uses ``lut`` over ``[Low, High]``, ``v <= -Low(neg)`` uses ``neg_lut`` over
    the magnitudes ``[Low(neg), High(neg)]``, everything between is transparent.
    """
    pos_table = np.asarray(lut, dtype=np.uint8)
    # with the negative map on, each side takes its own alpha below
    base = pos_table[:, :3] if negative and pos_table.ndim == 2 else pos_table
    rgb, a = layer_rgba(values, lut=base, vmin=vmin, vmax=vmax, alpha=alpha, visible=visible, rules=rules)
    v = np.asarray(values, dtype=np.float64)
    if not negative:
        if float(vmin) >= 0.0:
            a = np.where(v < 0.0, np.float32(0.0), a).astype(np.float32)
        return rgb, a
    pos, neg = effective_ranges((vmin, vmax), True, neg_window)
    pos_mask = np.zeros(v.shape, dtype=bool)
    if pos is not None:
        idx = window_to_index(v, *pos)
        rgb = pos_table[idx, :3].astype(np.float32)
        pos_mask = v >= pos[0]
        if pos_table.shape[1] == 4:
            a = np.where(pos_mask, a * (pos_table[idx, 3] / np.float32(255.0)), a)
    neg_mask = np.zeros(v.shape, dtype=bool)
    if neg is not None:
        table = np.asarray(neg_lut, dtype=np.uint8)
        if table.shape not in ((256, 3), (256, 4)):
            raise ValueError(f"neg_lut: got shape {table.shape}, expected shape (256, 3) or (256, 4)")
        neg_mask = (v <= -neg[0]) & ~pos_mask
        idx = window_to_index(-v, *neg)
        rgb = np.where(neg_mask[..., np.newaxis], table[idx, :3].astype(np.float32), rgb)
        if table.shape[1] == 4:
            a = np.where(neg_mask, a * (table[idx, 3] / np.float32(255.0)), a)
    a = np.where(pos_mask | neg_mask, a, np.float32(0.0)).astype(np.float32)
    return rgb.astype(np.float32), a


def threshold_alpha(alpha: Any, values: Any, threshold: float, below: str) -> np.ndarray:
    """``alpha`` of a plane cut at ``threshold`` of ``|values|``.

    At and above the threshold ``alpha`` as it is. Below it ``below="fade"`` multiplies with
    ``(|value| / threshold) ** 2`` and ``"hide"`` gives 0. A NaN value is transparent.
    """
    magnitude = np.abs(np.asarray(values, dtype=np.float64))
    if below == "fade" and 0 < threshold < np.inf:
        # at and above the threshold the square is 1 or more, so it is capped; fmax turns NaN into 0
        factor = np.minimum(np.fmax(np.square(magnitude / threshold), 0.0), 1.0)
    else:
        factor = magnitude >= threshold  # False for NaN
    return (np.asarray(alpha, dtype=np.float64) * factor).astype(np.float32)


#: Label numbers spanning less than this are looked up in a table, wider spans by a search.
_TABLE_SPAN = 1 << 20


def _label_codes(lab: np.ndarray, keys: np.ndarray) -> np.ndarray:
    """Position + 1 in ``keys`` (sorted, int64) of every value of ``lab``; 0 for a value that is not listed."""
    n = keys.size
    if not n:
        return np.zeros(lab.shape, dtype=np.int32)
    lo, hi = int(keys[0]), int(keys[-1])
    values = lab.astype(np.int64)
    if hi - lo < _TABLE_SPAN:
        table = np.zeros(hi - lo + 1, dtype=np.int32)
        table[keys - lo] = np.arange(1, n + 1, dtype=np.int32)
        inside = (values >= lo) & (values <= hi)
        return np.where(inside, table[np.clip(values, lo, hi) - lo], 0).astype(np.int32)
    at = np.minimum(np.searchsorted(keys, values), n - 1)
    return np.where(keys[at] == values, at + 1, 0).astype(np.int32)


def _label_keys(colors: Dict[int, Tuple[int, int, int]]) -> np.ndarray:
    return np.array(sorted(int(k) for k in colors if k != 0), dtype=np.int64)


def label_borders(labels: Any) -> np.ndarray:
    """Bool mask of the pixels of ``labels`` (2D, 0 is background) that draw a region border.

    A region pixel next to background (any of the four neighbors) is a border. Between two regions only one
    side is marked (the pixel above or left of the change), so they share one line. The edge of the image is
    no change.
    """
    lab = np.asarray(labels)
    inside = lab != 0
    outside = ~inside
    mask = np.zeros(lab.shape, dtype=bool)
    mask[:-1] |= outside[1:]
    mask[1:] |= outside[:-1]
    mask[:, :-1] |= outside[:, 1:]
    mask[:, 1:] |= outside[:, :-1]
    mask &= inside
    mask[:-1] |= (lab[:-1] != lab[1:]) & inside[:-1] & inside[1:]
    mask[:, :-1] |= (lab[:, :-1] != lab[:, 1:]) & inside[:, :-1] & inside[:, 1:]
    return mask


def screen_borders(labels: Any, size: Tuple[int, int]) -> np.ndarray:
    """Border lines of ``labels`` drawn at ``size`` (height, width), one output pixel wide.

    Returns the label of each border pixel, 0 elsewhere (``labels`` holds no negative value). Along an
    axis that is enlarged, the labels are repeated (nearest pixel) before the borders are found; along an
    axis that shrinks, the borders are found on the labels themselves and each one goes to the output pixel
    it falls in, so none is lost.
    """
    lab = np.asarray(labels)
    h, w = lab.shape
    th, tw = max(int(size[0]), 1), max(int(size[1]), 1)
    gh, gw = max(h, th), max(w, tw)
    if (gh, gw) != (h, w):
        rows = ((np.arange(gh) * 2 + 1) * h) // (2 * gh)
        cols = ((np.arange(gw) * 2 + 1) * w) // (2 * gw)
        lab = lab[rows[:, np.newaxis], cols[np.newaxis, :]]
    out = np.where(label_borders(lab), lab, 0)
    if gh > th:  # the first grid row of every output row (ceil), then the largest label of each block
        out = np.maximum.reduceat(out, (np.arange(th) * gh + th - 1) // th, axis=0)
    if gw > tw:
        out = np.maximum.reduceat(out, (np.arange(tw) * gw + tw - 1) // tw, axis=1)
    return out


def _blocks(source: int, target: int) -> Tuple[np.ndarray, np.ndarray]:
    """The first output pixel of each of ``source`` pixels enlarged to ``target``, and their offsets.

    ``starts`` has ``source + 1`` entries. ``offsets[i]`` counts through the block of pixel ``i``; a block
    shorter than the longest one repeats its last offset.
    """
    starts = np.searchsorted(((np.arange(target) * 2 + 1) * source) // (2 * target), np.arange(source + 1))
    sizes = np.diff(starts)
    return starts, np.minimum(np.arange(sizes.max())[np.newaxis, :], sizes[:, np.newaxis] - 1)


def _draw_enlarged_borders(picture: np.ndarray, lab: np.ndarray, palette: np.ndarray) -> None:
    """The pixels of :func:`screen_borders` drawn on a ``picture`` at least as large as ``lab`` on both axes.

    Every label then covers a block of pixels, and a line can only lie on a side of a block. The sides are
    found on ``lab`` itself and only their pixels are written, so no array of the size of the picture is built.
    """
    h, w = lab.shape
    th, tw = picture.shape[:2]
    rows, down = _blocks(h, th)
    cols, along = _blocks(w, tw)
    inside = lab != 0

    # the same sides as label_borders: toward background before, toward any change after
    top = np.zeros(lab.shape, dtype=bool)
    top[1:] = inside[1:] & ~inside[:-1]
    bottom = np.zeros(lab.shape, dtype=bool)
    bottom[:-1] = inside[:-1] & (lab[:-1] != lab[1:])
    left = np.zeros(lab.shape, dtype=bool)
    left[:, 1:] = inside[:, 1:] & ~inside[:, :-1]
    right = np.zeros(lab.shape, dtype=bool)
    right[:, :-1] = inside[:, :-1] & (lab[:, :-1] != lab[:, 1:])

    # positions of the side pixels in the picture, counted row by row
    r, c = np.divmod(np.flatnonzero(top), w)
    r2, c2 = np.divmod(np.flatnonzero(bottom), w)
    y = np.concatenate((rows[r], rows[r2 + 1] - 1))  # first or last picture row of the block
    r, c = np.concatenate((r, r2)), np.concatenate((c, c2))
    flat = (y * tw + cols[c])[:, np.newaxis] + along[c]
    one_color = palette.shape[0] == 2  # an outline or a single label: every line pixel is palette[1]
    codes = None if one_color else np.repeat(lab[r, c], along.shape[1])
    r, c = np.divmod(np.flatnonzero(left), w)
    r2, c2 = np.divmod(np.flatnonzero(right), w)
    x = np.concatenate((cols[c], cols[c2 + 1] - 1))
    r, c = np.concatenate((r, r2)), np.concatenate((c, c2))
    upright = (rows[r] * tw + x)[:, np.newaxis] + down[r] * tw

    if not one_color:
        codes = np.concatenate((codes, np.repeat(lab[r, c], down.shape[1])))
    flat = np.concatenate((flat.ravel(), upright.ravel()))
    if picture.flags.c_contiguous:  # one item of three bytes per pixel is written, not three channels
        pixels = picture.view("V3").reshape(-1)
        colors = np.ascontiguousarray(palette).view("V3").reshape(-1)
        pixels[flat] = colors[1] if one_color else colors.take(codes)
    else:
        picture[np.divmod(flat, tw)] = palette[1] if one_color else palette[codes]


@dataclass(frozen=True)
class BorderPlane:
    """The border lines of one label layer on one plane, drawn after the plane is scaled to the screen."""

    codes: np.ndarray    # (h, w) int32: 0 background or hidden, else a row of ``palette``
    palette: np.ndarray  # (n + 1, 3) uint8 line color of every code
    under: bool = False  # drawn before the others: region borders lie above these lines


class LayerPlane(tuple):
    """``(rgb, alpha)`` of a layer on a plane that also has border lines (``border``)."""

    border: BorderPlane

    def __new__(cls, rgb: np.ndarray, a: np.ndarray, border: BorderPlane) -> "LayerPlane":
        plane = super().__new__(cls, (rgb, a))
        plane.border = border
        return plane


def border_plane(
    labels: Any, *, colors: Dict[int, Tuple[int, int, int]], hidden_labels: Optional[set] = None,
    hidden: Optional[np.ndarray] = None, color: Optional[str] = None,
) -> BorderPlane:
    """The labels of a plane as :class:`BorderPlane`; hidden labels and pixels count as background.

    ``color`` (``"#rrggbb"``) draws every line in one color, None in the label's own color.
    """
    lab = np.asarray(labels)
    keys = _label_keys(colors)
    codes = _label_codes(lab, keys)
    if hidden_labels:
        codes[np.isin(lab, list(hidden_labels))] = 0
    if hidden is not None:
        codes[hidden] = 0
    palette = np.zeros((keys.size + 1, 3), dtype=np.uint8)
    if color is not None:
        palette[1:] = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    elif keys.size:
        palette[1:] = [colors[int(k)] for k in keys]
    return BorderPlane(codes, palette)


def outline_plane(mask: Any, color: Optional[str] = None) -> BorderPlane:
    """The line around the True pixels of ``mask``, in ``color`` (``"#rrggbb"``, None: black)."""
    palette = np.zeros((2, 3), dtype=np.uint8)
    if color is not None:
        palette[1] = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return BorderPlane(np.asarray(mask, dtype=np.uint8), palette, under=True)


def has_borders(layers: Optional[Iterable[Any]]) -> bool:
    return any(getattr(layer, "border", None) is not None for layer in layers or ())


def draw_borders(picture: np.ndarray, layers: Iterable[Any], shape: Tuple[int, int]) -> np.ndarray:
    """Draw the border lines of ``layers`` on ``picture``, in place, and return it.

    Outlines (``under``) come first, then region borders, each in the order of ``layers``.

    ``picture`` is (H, W, 3) uint8 as shown (top row first), at any size; ``shape`` is the (h, w) of the
    plane it was drawn from. Layers without borders, or of another shape, draw nothing.
    """
    size = picture.shape[:2]
    lines_of = [getattr(layer, "border", None) for layer in layers or ()]
    for border in sorted((b for b in lines_of if b is not None), key=lambda b: not b.under):
        if border.codes.shape != tuple(shape):
            continue
        labels = np.flipud(border.codes)
        h, w = labels.shape
        if 0 < h <= size[0] and 0 < w <= size[1]:
            _draw_enlarged_borders(picture, labels, border.palette)
            continue
        codes = screen_borders(labels, size)
        lines = codes != 0
        picture[lines] = border.palette[codes[lines]]
    return picture


def label_rgba(
    labels: Any, *, colors: Dict[int, Tuple[int, int, int]], 
    alpha: float = 1.0, visible: bool = True, hidden_labels: Optional[set] = None
) -> Tuple[np.ndarray, np.ndarray]:
    lab = np.asarray(labels)
    if lab.dtype.kind not in "iu":
        raise ValueError(f"labels: got dtype {lab.dtype}, expected an integer array")
    
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(f"alpha: got {alpha!r}, expected a value between 0.0 and 1.0")
    
    h, w = lab.shape
    keys = _label_keys(colors)
    codes = _label_codes(lab, keys)
    table = np.zeros((keys.size + 1, 3), dtype=np.float32)
    if keys.size:
        table[1:] = [colors[int(k)] for k in keys]
    rgb = table[codes]
            
    # a = alpha * (1.0 if visible else 0.0) where:
    # pixel's label is in colors, is not 0, and is not in hidden_labels
    vis_val = alpha * (1.0 if visible else 0.0)
    
    mask = codes != 0  # a listed label that is not 0
    if hidden_labels is not None:
        mask &= ~np.isin(lab, list(hidden_labels))
        
    a = np.where(mask, vis_val, 0.0).astype(np.float32)
    
    return rgb, a


def rgb_rgba(
    values: Any, *, alpha: float = 1.0, visible: bool = True
) -> Tuple[np.ndarray, np.ndarray]:
    """Color and alpha of a sampled RGB(A) plane (h, w, 3 or 4) with values 0..255.

    Mirrors label_rgba: returns (rgb float32 (h, w, 3), a float32 (h, w)). A pixel
    with a NaN channel (outside the layer) is transparent; the fourth channel, when
    present, scales the alpha (255 = opaque).
    """
    v = np.asarray(values)
    if v.dtype.kind not in "uif":
        raise ValueError(f"values: got dtype {v.dtype}, expected an unsigned, signed or float array")
    if v.ndim != 3 or v.shape[2] not in (3, 4):
        raise ValueError(f"values: got shape {v.shape}, expected (h, w, 3) or (h, w, 4)")
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(f"alpha: got {alpha!r}, expected a value between 0.0 and 1.0")

    v = v.astype(np.float64)
    missing = np.isnan(v).any(axis=2)
    rgb = np.clip(np.nan_to_num(v[:, :, :3], nan=0.0), 0.0, 255.0).astype(np.float32)
    vis_val = alpha * (1.0 if visible else 0.0)
    if v.shape[2] == 4:
        chan_a = np.clip(np.nan_to_num(v[:, :, 3], nan=0.0), 0.0, 255.0) / 255.0
        a = vis_val * chan_a
    else:
        a = np.full(v.shape[:2], vis_val)
    a = np.where(missing, 0.0, a).astype(np.float32)
    return rgb, a


def composite_over(base_rgb: np.ndarray, layers: List[Tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    out = np.asarray(base_rgb, dtype=np.float64)
    h, w, c = out.shape
    
    for rgb, a in layers:
        rgb_arr = np.asarray(rgb, dtype=np.float64)
        a_arr = np.asarray(a, dtype=np.float64)
        
        if rgb_arr.shape != (h, w, 3) or a_arr.shape != (h, w):
            raise ValueError(f"shape: got {rgb_arr.shape} and {a_arr.shape}, expected (h, w, 3) and (h, w) with (h, w) = {(h, w)}")
            
        a3 = a_arr[:, :, np.newaxis]
        out = a3 * rgb_arr + (1.0 - a3) * out
        
    return np.clip(np.floor(out + 0.5), 0, 255).astype(np.uint8)
