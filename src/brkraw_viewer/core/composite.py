"""Layer transparency rules and straight-alpha compositing."""

from typing import Any, Dict, List, Tuple, Optional, Union, Sequence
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
    """Colour and alpha with a positive map and an optional negative map (both one-direction).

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
    rgb = np.zeros((h, w, 3), dtype=np.float32)
    
    # For each (k, c) in colors.items() with k != 0 set rgb[lab == k] = c
    for k, c in colors.items():
        if k != 0:
            rgb[lab == k] = c
            
    # a = alpha * (1.0 if visible else 0.0) where:
    # pixel's label is in colors, is not 0, and is not in hidden_labels
    vis_val = alpha * (1.0 if visible else 0.0)
    
    # Condition: (lab in colors) AND (lab != 0) AND (lab not in hidden_labels)
    # We can use np.isin for the set checks
    color_keys = list(colors.keys())
    in_colors = np.isin(lab, color_keys)
    not_zero = (lab != 0)
    
    if hidden_labels is not None:
        not_hidden = ~np.isin(lab, list(hidden_labels))
    else:
        not_hidden = np.ones_like(lab, dtype=bool)
        
    mask = in_colors & not_zero & not_hidden
    a = np.where(mask, vis_val, 0.0).astype(np.float32)
    
    return rgb, a


def rgb_rgba(
    values: Any, *, alpha: float = 1.0, visible: bool = True
) -> Tuple[np.ndarray, np.ndarray]:
    """Colour and alpha of a sampled RGB(A) plane (h, w, 3 or 4) with values 0..255.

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
