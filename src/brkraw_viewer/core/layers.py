"""Ordered layer list with change events."""

from dataclasses import dataclass, field, replace
from typing import Tuple, Optional, Dict, Any, List, Callable
import numpy as np

KINDS = ("image", "label", "rgb")
RGB_CHANNELS = (3, 4)
RGB_IGNORED_FIELDS = ("cmap", "window", "transparency", "negative", "neg_cmap", "neg_window")
SOURCES = ("scan", "array", "file")
FRAME_POLICIES = ("linked", "fixed")
INTERPOLATIONS = ("linear", "nearest")
TRANSPARENCY_KEYS = ("zero", "below", "abs_below", "range", "values")
EVENTS = ("layer_added", "layer_removed", "layer_changed", "order_changed", "cursor_moved", "frame_changed")
EDITABLE_FIELDS = ("name", "visible", "alpha", "cmap", "window", "transparency", "interpolation", "frame_policy", "fixed_frame", "negative", "neg_cmap", "neg_window", "fill", "borders", "border_color", "threshold", "below", "threshold_layer", "outline")
#: Fields of label layers only: whether the regions are filled, whether their border lines are drawn, and
#: the color of those lines.
LABEL_FIELDS = ("fill", "borders", "border_color")
#: Fields of image layers above the base only: ``threshold`` (None: off; else a number >= 0 compared with
#: the absolute value), ``below`` (what a value under the threshold looks like: "fade", the layer's opacity
#: times (|value| / threshold) squared, or "hide"), ``threshold_layer`` (None, or the id of another image
#: layer whose absolute values are compared instead) and ``outline`` (a line one pixel wide around what is
#: at or above the threshold, in ``border_color``, black when that is None).
THRESHOLD_FIELDS = ("threshold", "below", "threshold_layer", "outline")
BELOW = ("fade", "hide")

class LayerError(ValueError):
    pass

STYLE_FIELDS = ("cmap", "window", "alpha", "interpolation", "negative", "neg_cmap", "neg_window")
#: The negative map a layer starts with.
DEFAULT_NEG_CMAP = "blues-w"


def check_cmap(cmap):
    if not isinstance(cmap, str) or not cmap:
        raise LayerError(f"cmap: got {cmap!r}, expected a colormap name (a non-empty str)")
    return cmap


def check_alpha(alpha):
    try:
        a = float(alpha)
    except (TypeError, ValueError):
        raise LayerError(f"alpha: got {alpha!r}, expected 0.0..1.0") from None
    if not 0.0 <= a <= 1.0:  # NaN fails here too
        raise LayerError(f"alpha: got {alpha!r}, expected 0.0..1.0")
    return a


def check_window(window):
    """None (Auto) or a finite (lo, hi) pair with hi > lo, as floats."""
    if window is None:
        return None
    try:
        lo, hi = float(window[0]), float(window[1])
    except Exception:
        raise LayerError(f"window: got {window!r}, expected None or (min, max) numbers") from None
    if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
        raise LayerError(f"window: got {window!r}, expected finite (min, max) with max > min")
    return (lo, hi)


def check_negative(negative):
    if not isinstance(negative, (bool, np.bool_)):
        raise LayerError(f"negative: got {negative!r}, expected True or False")
    return bool(negative)


def check_neg_cmap(cmap):
    if not isinstance(cmap, str) or not cmap:
        raise LayerError(f"neg_cmap: got {cmap!r}, expected a colormap name (a non-empty str)")
    return cmap


def check_neg_window(window):
    """None (mirrors the positive range) or magnitudes (low, high) with 0 <= low < high."""
    if window is None:
        return None
    try:
        lo, hi = float(window[0]), float(window[1])
    except Exception:
        raise LayerError(f"neg_window: got {window!r}, expected None or (low, high) numbers") from None
    if not (np.isfinite(lo) and np.isfinite(hi)) or lo < 0 or hi <= lo:
        raise LayerError(f"neg_window: got {window!r}, expected finite (low, high) with 0 <= low < high")
    return (lo, hi)


def check_interpolation(interpolation):
    if interpolation not in INTERPOLATIONS:
        raise LayerError(f"interpolation: got {interpolation!r}, expected one of {sorted(INTERPOLATIONS)}")
    return interpolation


def check_fill(fill):
    if not isinstance(fill, (bool, np.bool_)):
        raise LayerError(f"fill: got {fill!r}, expected True or False")
    return bool(fill)


def check_borders(borders):
    if not isinstance(borders, (bool, np.bool_)):
        raise LayerError(f"borders: got {borders!r}, expected True or False")
    return bool(borders)


def check_border_color(color):
    """None (each label's own color) or one color, ``"#rrggbb"`` or (r, g, b) in 0..255; returns ``"#rrggbb"``."""
    if color is None:
        return None
    rgb = None
    if isinstance(color, str):
        if len(color) == 7 and color[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in color[1:]):
            return color.lower()
    elif isinstance(color, (tuple, list)) and len(color) == 3:
        if all(isinstance(c, (int, np.integer)) and not isinstance(c, bool) and 0 <= c <= 255 for c in color):
            rgb = tuple(int(c) for c in color)
    if rgb is None:
        raise LayerError(f"border_color: got {color!r}, expected None, '#rrggbb' or three integers in 0..255")
    return "#%02x%02x%02x" % rgb


def check_threshold(threshold):
    """None (off) or a finite number >= 0, as a float."""
    if threshold is None:
        return None
    value = None
    if not isinstance(threshold, (bool, np.bool_, str)):
        try:
            value = float(threshold)
        except (TypeError, ValueError):
            pass
    if value is None or not np.isfinite(value) or value < 0:
        raise LayerError(f"threshold: got {threshold!r}, expected None or a number >= 0")
    return value


def check_below(below):
    if not isinstance(below, str) or below not in BELOW:
        raise LayerError(f"below: got {below!r}, expected one of {list(BELOW)}")
    return below


def check_threshold_layer(layer_id):
    if layer_id is not None and (not isinstance(layer_id, str) or not layer_id):
        raise LayerError(f"threshold_layer: got {layer_id!r}, expected None or a layer id (a non-empty str)")
    return layer_id


def check_outline(outline):
    if not isinstance(outline, (bool, np.bool_)):
        raise LayerError(f"outline: got {outline!r}, expected True or False")
    return bool(outline)


STYLE_CHECKS = {"threshold": check_threshold, "below": check_below, "threshold_layer": check_threshold_layer,
                "outline": check_outline, "fill": check_fill, "borders": check_borders, "border_color": check_border_color, "cmap": check_cmap, "window": check_window, "alpha": check_alpha, "interpolation": check_interpolation,
                "negative": check_negative, "neg_cmap": check_neg_cmap, "neg_window": check_neg_window}


@dataclass(eq=False)  # identity equality: a generated __eq__ would compare the affine arrays
class Layer:
    id: str
    name: str
    kind: str
    source: str
    space: str
    shape: Tuple[int, ...]
    affine: np.ndarray
    dtype: str
    frames: int = 1
    frame_policy: str = "linked"
    fixed_frame: int = 0
    visible: bool = True
    alpha: float = 1.0
    cmap: str = "gray"
    window: Optional[Tuple[float, float]] = None
    transparency: Dict[str, Any] = field(default_factory=dict)
    interpolation: str = "linear"
    editable: bool = False
    nbytes: int = 0
    channels: int = 1
    negative: bool = False
    neg_cmap: str = DEFAULT_NEG_CMAP
    neg_window: Optional[Tuple[float, float]] = None
    fill: bool = True
    borders: bool = False
    border_color: Optional[str] = None
    threshold: Optional[float] = None
    below: str = "fade"
    threshold_layer: Optional[str] = None
    outline: bool = False
    #: world of the layer -> world of the scan (registration); None: the layer lies where its affine says.
    transform: Optional[np.ndarray] = None

    @property
    def placed_affine(self) -> np.ndarray:
        """Voxel index -> world of the scan: what every drawing uses. ``affine`` stays the file's."""
        return self.affine if self.transform is None else self.transform @ self.affine

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id:
            raise LayerError(f"id: got {self.id!r}, expected a non-empty str")
        
        if self.kind not in KINDS:
            raise LayerError(f"kind: got {self.kind!r}, expected one of {sorted(KINDS)}")
        if self.source not in SOURCES:
            raise LayerError(f"source: got {self.source!r}, expected one of {sorted(SOURCES)}")
        if self.frame_policy not in FRAME_POLICIES:
            raise LayerError(f"frame_policy: got {self.frame_policy!r}, expected one of {sorted(FRAME_POLICIES)}")
        check_interpolation(self.interpolation)
        check_cmap(self.cmap)

        try:
            self.shape = tuple(int(n) for n in self.shape)
        except (TypeError, ValueError):
            raise LayerError(f"shape: got {self.shape!r}, expected a sequence of integers")
        if len(self.shape) < 3 or any(n < 1 for n in self.shape):
            raise LayerError(f"shape: got {self.shape!r}, expected at least 3 dimensions, each >= 1")
            
        try:
            self.affine = np.array(self.affine, dtype=np.float64)
        except (TypeError, ValueError):
            raise LayerError(f"affine: got {self.affine!r}, expected a numeric 4x4 matrix")
        if self.affine.shape != (4, 4):
            raise LayerError(f"affine: got shape {self.affine.shape}, expected (4, 4)")
            
        if self.kind == "rgb":
            if self.source != "array":
                raise LayerError(f"source: got {self.source!r}, expected 'array' for kind 'rgb'")
            # the last axis holds color channels, never frames
            if len(self.shape) != 4 or self.shape[3] not in RGB_CHANNELS:
                raise LayerError(f"shape: got {self.shape}, expected (X, Y, Z, 3) or (X, Y, Z, 4) for kind 'rgb'")
            if str(self.dtype) != "uint8":
                raise LayerError(f"dtype: got {str(self.dtype)!r}, expected 'uint8' for kind 'rgb'")
            self.channels = self.shape[3]
            self.frames = 1
        else:
            try:
                ch = int(self.channels)
            except (TypeError, ValueError):
                ch = -1
            if ch != 1:
                raise LayerError(f"channels: got {self.channels!r}, expected 1 for kind {self.kind!r}")

        try:
            self.frames = int(self.frames)
        except (TypeError, ValueError):
            raise LayerError(f"frames: got {self.frames!r}, expected an integer")
        if self.frames < 1:
            raise LayerError(f"frames: got {self.frames!r}, expected an integer >= 1")
            
        try:
            self.fixed_frame = int(self.fixed_frame)
        except (TypeError, ValueError):
            raise LayerError(f"fixed_frame: got {self.fixed_frame!r}, expected an integer")
        if not (0 <= self.fixed_frame < self.frames):
            raise LayerError(f"fixed_frame: got {self.fixed_frame!r}, expected an integer in [0, {self.frames})")
            
        # Field rules: the shared style rules (check_*)
        self.alpha = check_alpha(self.alpha)
        self.window = check_window(self.window)
        self.negative = check_negative(self.negative)
        check_neg_cmap(self.neg_cmap)
        self.neg_window = check_neg_window(self.neg_window)
        self.fill = check_fill(self.fill)
        self.borders = check_borders(self.borders)
        self.border_color = check_border_color(self.border_color)
        if self.kind != "label" and (not self.fill or self.borders):
            raise LayerError(f"fill and borders: got {self.fill!r} and {self.borders!r}, "
                             f"expected them for kind 'label' only (kind is {self.kind!r})")
        if self.kind not in ("label", "image") and self.border_color is not None:
            raise LayerError(f"border_color: got {self.border_color!r}, expected it for kind 'label' or 'image' "
                             f"only (kind is {self.kind!r})")
        self.threshold = check_threshold(self.threshold)
        self.below = check_below(self.below)
        self.threshold_layer = check_threshold_layer(self.threshold_layer)
        self.outline = check_outline(self.outline)
        if self.kind != "image" and self._threshold_set():
            raise LayerError(f"{', '.join(THRESHOLD_FIELDS)}: expected them for kind 'image' only "
                             f"(kind is {self.kind!r})")

        if not isinstance(self.transparency, dict):
            raise LayerError(f"transparency: got {self.transparency!r}, expected a dict")
        if any(k not in TRANSPARENCY_KEYS for k in self.transparency):
            raise LayerError(f"transparency: got {sorted(map(str, self.transparency))}, expected keys within {sorted(TRANSPARENCY_KEYS)}")
        self.transparency = dict(self.transparency)
        
        if self.kind == "label":
            self.interpolation = "nearest"
        elif self.kind == "image" and self.editable:
            raise LayerError("editable: got True, expected False for kind 'image'")
        elif self.kind == "rgb" and self.editable:
            raise LayerError("editable: got True, expected False for kind 'rgb'")
            
        try:
            self.nbytes = int(self.nbytes)
        except (TypeError, ValueError):
            raise LayerError(f"nbytes: got {self.nbytes!r}, expected an integer")
        if self.nbytes < 0:
            raise LayerError(f"nbytes: got {self.nbytes!r}, expected an integer >= 0")

    def _threshold_set(self) -> bool:
        return (self.threshold is not None or self.below != "fade" or self.threshold_layer is not None
                or self.outline)

@dataclass
class DisplayStyle:
    """The style fields every drawn image shares: base scan, underlay and image layers.

    ``window`` None means Auto. ``update`` validates every given field before it changes any.
    """
    cmap: str = "gray"
    window: Optional[Tuple[float, float]] = None
    alpha: float = 1.0
    interpolation: str = "linear"
    negative: bool = False
    neg_cmap: str = DEFAULT_NEG_CMAP
    neg_window: Optional[Tuple[float, float]] = None

    @property
    def smooth(self) -> bool:
        return self.interpolation == "linear"

    @smooth.setter
    def smooth(self, value) -> None:
        self.interpolation = "linear" if value else "nearest"

    def update(self, **fields) -> "DisplayStyle":
        unknown = [k for k in fields if k not in STYLE_FIELDS]
        if unknown:
            raise LayerError(f"style: got {sorted(unknown)}, expected fields within {sorted(STYLE_FIELDS)}")
        clean = {k: STYLE_CHECKS[k](v) for k, v in fields.items()}
        for k, v in clean.items():
            setattr(self, k, v)
        return self

    @classmethod
    def of(cls, layer: "Layer") -> "DisplayStyle":
        return cls(cmap=layer.cmap, window=layer.window, alpha=layer.alpha, interpolation=layer.interpolation,
                   negative=layer.negative, neg_cmap=layer.neg_cmap, neg_window=layer.neg_window)


class LayerStack:
    def __init__(self):
        self._layers: List[Layer] = []
        self._subscribers: List[Callable] = []
        self._released: Dict[str, List[str]] = {}
        self.reserved: set = set()  # ids of parked layers: a new layer must not take one
        self.cursor = None
        self.frame = 0

    def _emit(self, event: str, layer_id: Optional[str], detail: Dict[str, Any]):
        for callback in self._subscribers:
            callback(event, layer_id, detail)

    def subscribe(self, callback: Callable) -> Callable[[], None]:
        self._subscribers.append(callback)
        def unsubscribe():
            if callback in self._subscribers:
                self._subscribers.remove(callback)
        return unsubscribe

    def __len__(self) -> int:
        return len(self._layers)

    def __iter__(self):
        return iter(self._layers)

    def ids(self) -> List[str]:
        return [l.id for l in self._layers]

    def get(self, layer_id: str) -> Layer:
        for l in self._layers:
            if l.id == layer_id:
                return l
        raise LayerError(f"layer_id: got {layer_id!r}, expected one of {self.ids()} (unknown layer)")

    def index(self, layer_id: str) -> int:
        for i, l in enumerate(self._layers):
            if l.id == layer_id:
                return i
        raise LayerError(f"layer_id: got {layer_id!r}, expected one of {self.ids()} (unknown layer)")

    @property
    def base(self) -> Optional[Layer]:
        return self._layers[0] if self._layers else None

    def _check_source(self, layer_id: str, source: str) -> None:
        """``source`` may give the threshold values of ``layer_id``: another image layer above the base,
        and no chain of ``threshold_layer`` leads back."""
        ids = self.ids()
        if (source == layer_id or source not in ids or ids.index(source) == 0
                or self.get(source).kind != "image"):
            raise LayerError(f"threshold_layer: got {source!r}, expected the id of another image layer above "
                             "the base")
        seen, current = set(), source
        while current is not None and current in ids and current not in seen:
            seen.add(current)
            current = self.get(current).threshold_layer
            if current == layer_id:
                raise LayerError(f"threshold_layer: got {source!r}, expected no cycle (its chain leads back "
                                 f"to {layer_id!r})")

    def add(self, layer: Layer, index: Optional[int] = None, *, check_source: bool = True) -> int:
        """``check_source=False``: the layer is put back with others it may name as ``threshold_layer``."""
        if any(l.id == layer.id for l in self._layers):
            raise LayerError(f"id: got {layer.id!r}, expected an id not already in the stack (duplicate)")
        
        base = self.base
        if base and layer.space != base.space:
            raise LayerError(f"space: got {layer.space!r}, expected {base.space!r} (the base layer's space)")
        if base is None:
            if layer._threshold_set() or (layer.kind == "image" and layer.border_color is not None):
                raise LayerError(f"{', '.join(THRESHOLD_FIELDS)}, border_color: expected them for a layer "
                                 "above the base, not for the base")
        elif check_source and layer.threshold_layer is not None:
            self._check_source(layer.id, layer.threshold_layer)
            
        if not self._layers:
            self._layers.insert(0, layer)
            pos = 0
        else:
            if index is None:
                self._layers.append(layer)
                pos = len(self._layers) - 1
            else:
                if not (1 <= index <= len(self._layers)):
                    raise LayerError(f"index: got {index!r}, expected an integer in [1, {len(self._layers)}]")
                self._layers.insert(index, layer)
                pos = index
                
        self._emit("layer_added", layer.id, {"index": pos})
        return pos

    def remove(self, layer_id: str, *, release: bool = True) -> Layer:
        """Remove a layer. Layers that took their threshold values from it get ``threshold_layer`` and
        ``threshold`` None (:meth:`pop_released` names them), unless ``release`` is False."""
        idx = self.index(layer_id)
        if idx == 0 and len(self._layers) > 1:
            raise LayerError(f"layer_id: got {layer_id!r}, expected a non-base layer (the base layer cannot be removed while others exist)")
        
        layer = self._layers.pop(idx)
        self._emit("layer_removed", layer_id, {"index": idx, "nbytes": layer.nbytes, "source": layer.source})
        if release:
            for other in self._layers:
                if other.threshold_layer != layer_id:
                    continue
                other.threshold_layer = other.threshold = None
                self._released.setdefault(layer_id, []).append(other.name)
                for key in ("threshold_layer", "threshold"):
                    self._emit("layer_changed", other.id, {"field": key})
        return layer

    def pop_released(self, layer_id: str) -> List[str]:
        """Names of the layers that lost their threshold when ``layer_id`` was removed (asked once)."""
        return self._released.pop(layer_id, [])

    def park(self) -> List[Layer]:
        """Take every layer above the base out, to come back later: no event, they are not removed."""
        layers = self._layers[1:]
        del self._layers[1:]
        self.reserved.update(l.id for l in layers)
        return layers

    def unpark(self, layers: List[Layer]) -> None:
        """Put parked layers back on top, in their order (no event)."""
        self._layers.extend(layers)
        self.reserved.difference_update(l.id for l in layers)

    def drop_parked(self, parked: List[Tuple[int, Layer]]) -> None:
        """Parked layers that will not come back, as ``(index it would return to, layer)``: ``layer_removed``
        once for each."""
        for index, layer in parked:
            self.reserved.discard(layer.id)
            self._emit("layer_removed", layer.id, {"index": index, "nbytes": layer.nbytes, "source": layer.source})

    def withdraw(self, layer_id: str) -> None:
        """Park one layer again (no event)."""
        self._layers.pop(self.index(layer_id))
        self.reserved.add(layer_id)

    def move(self, layer_id: str, new_index: int) -> None:
        old_idx = self.index(layer_id)
        if old_idx == 0:
            raise LayerError(f"layer_id: got {layer_id!r}, expected a non-base layer (the base layer cannot be moved)")
        if not (1 <= new_index <= len(self._layers) - 1):
            raise LayerError(f"index: got {new_index!r}, expected an integer in [1, {len(self._layers) - 1}]")
            
        if old_idx == new_index:
            return
            
        layer = self._layers.pop(old_idx)
        self._layers.insert(new_index, layer)
        self._emit("order_changed", None, {"order": self.ids()})

    def update(self, layer_id: str, **fields) -> List[str]:
        layer = self.get(layer_id)
        
        # Validation phase
        normalized = {}
        for key, value in fields.items():
            if key not in EDITABLE_FIELDS:
                raise LayerError(f"field: got {key!r}, expected one of {sorted(EDITABLE_FIELDS)}")
            if layer.kind == "rgb" and key in RGB_IGNORED_FIELDS:
                raise LayerError(f"field: got {key!r}, expected a field other than {sorted(RGB_IGNORED_FIELDS)} for kind 'rgb' (color comes from the channels)")
            image_over = layer.kind == "image" and self.index(layer_id) > 0
            if key in THRESHOLD_FIELDS and not image_over:
                raise LayerError(f"field: got {key!r}, expected it for an image layer above the base only")
            if key in LABEL_FIELDS and layer.kind != "label" and not (key == "border_color" and image_over):
                raise LayerError(f"field: got {key!r}, expected it for kind 'label' only (kind is {layer.kind!r})")
            
            if key in STYLE_CHECKS:
                v = STYLE_CHECKS[key](value)
                if key == "threshold_layer" and v is not None:
                    self._check_source(layer_id, v)
                if key == "interpolation" and layer.kind == "label" and v != "nearest":
                    raise LayerError(f"interpolation: got {value!r}, expected 'nearest' for kind 'label'")
                normalized[key] = v
            elif key == "transparency":
                if not isinstance(value, dict): raise LayerError(f"transparency: got {value!r}, expected a dict")
                if any(k not in TRANSPARENCY_KEYS for k in value): raise LayerError(f"transparency: got {sorted(map(str, value))}, expected keys within {sorted(TRANSPARENCY_KEYS)}")
                normalized[key] = dict(value)
            elif key == "frame_policy":
                if value not in FRAME_POLICIES: raise LayerError(f"frame_policy: got {value!r}, expected one of {sorted(FRAME_POLICIES)}")
                normalized[key] = value
            elif key == "fixed_frame":
                try:
                    v = int(value)
                    if not (0 <= v < layer.frames): raise LayerError(f"fixed_frame: got {value!r}, expected an integer in [0, {layer.frames})")
                    normalized[key] = v
                except (TypeError, ValueError): raise LayerError(f"fixed_frame: got {value!r}, expected an integer in [0, {layer.frames})")
            elif key == "name":
                if not isinstance(value, str):
                    raise LayerError(f"name: got {value!r}, expected a str")
                normalized[key] = value
            elif key == "visible":
                normalized[key] = bool(value)
            else:
                # This part should not be reached due to EDITABLE_FIELDS check
                raise LayerError(f"field: got {key!r}, expected one of {sorted(EDITABLE_FIELDS)}")

        # Application phase
        changed = []
        for key in fields:
            new_val = normalized[key]
            current_val = getattr(layer, key)
            if new_val != current_val:
                setattr(layer, key, new_val)
                changed.append(key)
                self._emit("layer_changed", layer_id, {"field": key})
        
        return changed

    def set_transform(self, layer_id: str, matrix) -> None:
        """Set or (None) clear the transform of an image or label layer above the base."""
        layer = self.get(layer_id)
        if self.index(layer_id) == 0 or layer.kind == "rgb":
            raise LayerError(f"transform: got layer {layer_id!r}, expected an image or label layer above the base")
        if matrix is not None:
            try:
                matrix = np.array(matrix, dtype=np.float64)
            except (TypeError, ValueError):
                matrix = None
                raise LayerError("transform: expected a 4x4 matrix or None") from None
            if matrix.shape != (4, 4) or not np.all(np.isfinite(matrix)) or abs(np.linalg.det(matrix[:3, :3])) < 1e-9:
                raise LayerError(f"transform: got {matrix.tolist()}, expected a finite, invertible 4x4 matrix or None")
        if (matrix is None and layer.transform is None) or (
                matrix is not None and layer.transform is not None and np.array_equal(matrix, layer.transform)):
            return
        layer.transform = matrix
        self._emit("layer_changed", layer_id, {"field": "transform"})

    def set_cursor(self, ijk) -> None:
        try:
            new_cursor = tuple(float(v) for v in ijk)
            if len(new_cursor) != 3:
                raise LayerError(f"cursor: got {ijk!r}, expected three numbers")
        except (TypeError, ValueError):
            raise LayerError(f"cursor: got {ijk!r}, expected three numbers")
            
        if new_cursor != self.cursor:
            self.cursor = new_cursor
            self._emit("cursor_moved", None, {"cursor": self.cursor})

    def set_frame(self, frame) -> None:
        try:
            f = int(frame)
        except (TypeError, ValueError):
            raise LayerError(f"frame: got {frame!r}, expected an integer >= 0")
        if f < 0:
            raise LayerError(f"frame: got {frame!r}, expected an integer >= 0")
            
        if f != self.frame:
            self.frame = f
            self._emit("frame_changed", None, {"frame": self.frame})

    def frame_for(self, layer_id: str, base_frame: Optional[int] = None) -> int:
        layer = self.get(layer_id)
        bf = base_frame if base_frame is not None else self.frame
        
        if layer.frame_policy == "linked" and layer.frames == self.base.frames:
            return min(bf, layer.frames - 1)
        return layer.fixed_frame

    def held_nbytes(self) -> int:
        return sum(l.nbytes for l in self._layers if l.source in ("scan", "file"))

    def total_nbytes(self) -> int:
        return sum(l.nbytes for l in self._layers)
