# Viewer API for extensions (`viewer_api`, version 1.4)

`viewer_api` is the supported way for an extension or hook to read and drive the core Viewer tab.
It replaces the private-field route of [howto.md](howto.md) section 3-2 and implements the draft of
howto section 6. Code: `src/brkraw_viewer/app/controller/viewer_api.py`.

## Entry point and versioning

```python
api = getattr(app, "viewer_api", None)
if api is None:
    ...  # older viewer: fall back to your own viewport
```

- `app.viewer_api` (also `ViewerController.viewer_api`) returns one `ViewerAPI`; it is created on first use.
- `api.api_version` is the string `"1.4"`. Additive changes keep the major number; a breaking change bumps it.
  Test the version before using calls newer than 1.0. Version 1.1 first shipped with brkraw-viewer 0.6.0b3;
  an extension that needs it checks `api.api_version` (the viewer 0.6.0b2 has 1.0). Version 1.2 adds signed colormaps
  to the layer style and first ships with brkraw-viewer 0.6.0b4.
  Version 1.3 spells the key `color` in `rois.list()` and `plots.show` and first ships with brkraw-viewer 0.6.0rc1:
  `rois.list()` gives `color` (it was `"colour"` up to 1.2, so an extension that reads it changes the key);
  `plots.show` takes `color` in markers and entries. The old key `"colour"` is still read there, with a
  `DeprecationWarning`; with both keys `color` counts. Version 1.4 (see [New in 1.4](#new-in-14)) first ships with
  brkraw-viewer 0.6.1.
- `api.layers`, `api.rois`, `api.view`, `api.timecourse`, `api.loading`, `api.movie`, `api.registration`,
  `api.events` and `api.overlays` are the sub-APIs below (`api.timecourse`, `api.loading` and `api.movie` are new in
  1.1, `api.registration` in 1.4).

## New in 1.4

- [`api.view`](#apiview): `position`, `crosshair_in(form)`, `center`, `set_center(x, y, z)` and `clear_center()`.
- [`api.registration`](#apiregistration-14): `get_transform`, `set_transform`, `clear_transform`, `active`, `enter`,
  `apply`, `cancel`, `add_step` and `remove_step`.
- [Events](#apievents) `registration_action` and `registration_finished`.
- [Layer style fields](#apilayers) `threshold`, `below`, `threshold_layer`, `outline` (image layers), `fill`,
  `borders` (label layers) and `border_color` (both).
- [Plane overlays](#apioverlays-plane-overlays) are drawn over an underlay, and a mosaic tile shows only those of its own
  slice.

## Threading rule and error policy

- Every call is main-thread only (the Tk thread, same guard as `LayersAPI`). A call from another thread
  raises `RuntimeError`. From a worker thread, schedule the call with `after` on the Tk root.
- Bad input raises `ValueError` with the message `name: got X, expected Y`. Values are never clamped silently.
- `TimeoutError` is raised only by `rois.timecourse(..., wait=True, timeout=...)` and `loading.full_load(wait=True, timeout=...)`.

## `api.layers`

The existing `LayersAPI` (LayerHandle surface). `ViewerController.layers_api` still returns the same object.

By default, `api.layers.add_overlay` includes the layer in the study's kept work (`keep=True`).
With `add_overlay(..., keep=False)`, the viewer leaves the layer and anything painted on it out of the kept work
and never asks to save that layer when you remove it or close the study.
To check for support, test `"layers.add_overlay.keep" in api.features` (use `getattr(api, "features", ())`
on older viewers).

Added in 1.2:

| Call | Result |
|---|---|
| `list_colormaps()` | tuple of the colormap names a layer takes: the built-in ones, then the maps saved in the colormap editor |
| `get_style(layer_id)` | `{cmap, window, alpha, interpolation, negative, neg_cmap, neg_window}` of a layer; `"base"` is the shown scan |
| `set_style(layer_id, **fields)` | changes any of these fields; a bad field raises `ValueError` and changes nothing |

Added in 1.4 (display only: values, saved files and statistics do not change):

| Field | Layer | Meaning |
|---|---|---|
| `threshold` | image, above the base | `None` (off, the default) or a finite number >= 0, compared with the absolute value |
| `below` | image | `"fade"` (the default: opacity times `(abs(value) / threshold) ** 2`) or `"hide"`; NaN stays transparent |
| `threshold_layer` | image | `None`, or the id of another image layer above the base whose absolute values are compared instead (its grid may differ); a layer naming itself or a cycle is refused. Removing that layer sets this and `threshold` to `None` |
| `outline` | image | `True` draws a one-pixel line around what reaches the threshold (needs a `threshold`) |
| `border_color` | image, label | color of the outline (image; `None` = black) or of the region borders (label; `None` = each label's color): `"#rrggbb"` or `(r, g, b)` in 0..255 |
| `fill` | label | `True` (default): the regions are filled with the layer's `alpha` |
| `borders` | label | `False` (default): opaque lines where the label number changes, above all layers |

`get_style` of an image layer above the base also returns `threshold`, `below`, `threshold_layer`, `outline` and
`border_color`, and `set_style` takes them. It does not return `fill` or `borders`, and `set_style` refuses those two:
set them with `add_overlay(..., fill=..., borders=...)` or `set_overlay(layer_id, fill=..., borders=...)`. These two
calls take all the fields above. `LayerInfo` does not carry the fields of this table.

The `LayerInfo` entries of `list_layers()` also carry `window`, `negative`, `neg_cmap` and `neg_window`; for the shown
scan read `get_style("base")`.

Signed styles: `negative` (bool) switches the negative map `neg_cmap` on. Then values at or above the low end of
`window` (at least 0) take `cmap`, values at or below `-low` of `neg_window` take `neg_cmap`, and what lies between is
transparent. `neg_window` holds magnitudes `(low, high)` with `0 <= low < high`; `None` mirrors the positive range.

```python
api.layers.set_style(layer_id, cmap="reds-w", window=(2.0, 10.0),
                     negative=True, neg_cmap="blues-w", neg_window=(2.0, 8.0))
```

## `api.rois`

Temporary ROIs of the shown image. A ROI belongs to the grid it was drawn on. ROIs of other grids wait: `list()` does not
give them, `selected`, `update`, `remove` and `timecourse` do not take their ids, `clear()` leaves them, and `add` does
not reuse their ids (see [the user guide](../user/viewer.md#looking-at-something-else-and-coming-back)).

| Call | Result |
|---|---|
| `list()` | list of `{id, shape, geometry, axis, index, thickness, n, color}`; `geometry` is a list of floats in the same form `add` takes (rect `(u0, u1, v0, v1)`, inclusive pixels); `thickness` (1.1) is the number of slices the ROI covers; `n` counts the voxels of all its slices |
| `add(shape, geometry, axis=2, index=None, thickness=1)` | new ROI id (string). `thickness` (1.1) is odd, 1 or more: the number of slices along `axis` the ROI covers (3 is the "±1 slice" checkbox: the drawn slice and one on each side, fewer at the edge of the volume) |
| `selected` (1.1) | read: the id of the selected ROI, or `None` (the Voxel tab). Set an id or `None` like clicking that ROI tab; an unknown id raises `ValueError` |
| `update(roi_id, *, geometry=None, axis=None, index=None, thickness=None)` (1.1) | redraws the ROI in place (id, color and tab stay); an argument left `None` keeps its value. Fires `roi_changed` for the redraw and again when the new timecourse is in. `ValueError` (nothing changes) for an unknown id, a ROI without a drawing yet (use `add`), an ROI drawn in a slice view with the underlay visible, or bad geometry, axis, index or thickness |
| `remove(roi_id)` | removes one ROI; unknown id raises `ValueError` |
| `clear()` | removes all ROIs |
| `timecourse(roi_id, *, wait=False, timeout=None)` | `{mean, sd, sem, n}` lists, one value per frame; `None` while the answer is pending unless `wait=True` |
| `label_timecourse(layer, label=None)` | `{label: values}` of a label layer, as `roi_timecourse(layer=, label=)` |

## `api.view`

| Property or call | Notes |
|---|---|
| `crosshair` | read or set `(x, y, z)` voxel indices |
| `frame` | read or set the frame index |
| `extra_indices` | read or set the list of indices of dimensions beyond 4; the length must match |
| `scan_id`, `reco_id` | read only |
| `show(scan_id, reco_id=None)` | show a scan (and reco, else the first) |
| `space` | read or set one of `"raw"`, `"scanner"`, `"subject_ras"`; the Space buttons in Orientation follow a change made here (0.6.0b3) |
| `window` | read or set the `(vmin, vmax)` the base image is shown with; set `None` for Auto; reading gives a tuple of floats or `None`. Setting goes through `set_display_style("base", window=...)` (see [Display style](#display-style)) |

Setters check ranges and raise `ValueError` (also when no scan is loaded); they never clamp.

Added in 1.4 (the position choice and the zero point; see [Position](../user/viewer.md#position)):

| Property or call | Notes |
|---|---|
| `position` | read or set how every view writes the position: `"number"`, `"scanner"` (mm; a NIfTI's world) or `"zero"` (mm from the zero point). Setting `"zero"` without a zero point sets it at the crosshair; anything else raises `ValueError` |
| `crosshair_in(form)` | the crosshair as `(x, y, z)` in `"number"` (voxel indices), `"scanner"` or `"zero"` (mm), whatever is shown. `ValueError` without an image, for `"zero"` without a zero point, or when the scan has no scanner frame |
| `center` | the zero point as `(x, y, z)` in world mm of the shown space, or `None` (read only) |
| `set_center(x, y, z)` | sets the zero point, in world mm of the shown space (not voxel indices); `position` turns to `"zero"`. `ValueError` for a value that is not a finite number or without a loaded image |
| `clear_center()` | removes the zero point; `position` `"zero"` turns to `"number"` |

A flip mirrors the world coordinates of the scan: `center` and positions from the zero point change with it, while
`crosshair_in("scanner")` of a voxel does not.

Added in 1.1 (the layout of the viewports; the layout icons, the view picker and the Control checkbox follow):

| Property or call | Notes |
|---|---|
| `layout` | read or set `"1x3"` (the default), `"2x2"`, `"single"` or `"mosaic"`; anything else raises `ValueError` |
| `single_view` | read or set the view the single layout shows: `"x"`, `"y"`, `"z"` or `"3d"`; anything else raises `ValueError` |
| `fit()` | zoom 1x: the image fits the width or height of its pane |
| `direction_labels` | read or set (`True` or `False`, else `ValueError`) the direction labels of the Control box; the choice is saved in the viewer settings |

Without a window, `layout`, `single_view` and `direction_labels` read and set the saved choice; `fit()` has nothing to fit.

## `api.timecourse` (1.1)

The Timecourse panel under the viewports.

| Property | Notes |
|---|---|
| `is_open` | `True` while the panel is unfolded; set `True` to unfold, `False` to fold (any other value raises `ValueError`). Without a window it reads `False`, and setting it raises `ValueError` |
| `selected` | the shown tab, `"voxel"`, `"labels"` (1.2: while there is a label layer, with a window) or a ROI id; set it like clicking that tab (`ValueError` for any other key). Without a window it reads and sets the selected ROI |

## `api.loading` (1.1)

Preview and Full load of the shown scan.

| Property or call | Notes |
|---|---|
| `state` | `{"mode", "frames", "percent"}`; `mode` is `"none"` (all frames loaded), `"preview"` or `"loading"`; `percent` is a float only while loading, else `None` |
| `full_load(*, wait=False, timeout=None)` | starts a Full load like the button. Returns `True` when all frames are loaded already or the load started (`wait=False`) or finished (`wait=True`; the Tk loop keeps running); `False` when a load cannot start (no dataset or scan). With `wait=True`: `TimeoutError` after `timeout` seconds, `ValueError` when the load ends without the frames (cancelled or failed) |
| `cancel()` | cancels a running Full load; no-op when none runs |

## `api.movie` (1.1)

`export(path, *, view, axis, start=None, stop=None, step=1, fps=None, scale=1, fmt=None) -> int` writes a movie as the Save movie dialog does and returns the number of frames.

- `view`: `"xy"`, `"xz"`, `"zy"`, `"mosaic"` (mosaic layout) or `"3d"`. `axis`: the axis that steps: `"frame"`, `"x"`, `"y"` or `"z"`.
- `start` is the first index (0-based, default 0), `stop` the end (exclusive, default the axis length), `step` the stride.
- `fps` defaults to the playback speed of the Frame row (1 to 60); `scale` is a whole-pixel enlargement, 1 to 8; `fmt` is `"apng"` or `"gif"` (default: from the suffix of `path`, else apng). A missing suffix is added. The viewer is put back where it was.
- `ValueError` for bad input, for no loaded scan, for a call without a window (it needs the Viewer tab), and for a Frame movie from a preview: run `loading.full_load(wait=True)` first.

## `api.registration` (1.4)

The transform of an image or label layer above the base and the [registration mode](../user/viewer.md#registration). A
transform is a 4x4 matrix from the world of the layer to the world of the scan; the layer is drawn with
`transform @ affine`, and its array and affine never change (`list_layers()` still gives the affine of the file).

| Property or call | Notes |
|---|---|
| `get_transform(layer_id)` | a copy of the matrix, or `None` when the layer has none |
| `set_transform(layer_id, matrix)` | sets it (finite, invertible, last row `0 0 0 1`); for the layer in the mode this is one action that Undo takes back. `None` raises `ValueError` |
| `clear_transform(layer_id)` | removes it |
| `active` | the id of the layer in the mode, or `None` (read only) |
| `enter(layer_id)` | starts the mode; `ValueError` when it is already on, no scan is loaded or the layer cannot be moved |
| `apply()` / `cancel()` | keeps the transform, or puts back the one from before, and leaves the mode; `ValueError` when the mode is off |
| `add_step(label, callback) -> int` | adds a button to the mode; `callback(layer_id, transform)` runs on the Tk thread and returns the new matrix (one action) or `None`. A long step returns `None` and calls `set_transform` later. A callback that raises is logged and shown in the status bar |
| `remove_step(token)` | removes that button; an unknown token raises `ValueError` |

The calls that take a layer raise `ValueError` for the base layer, the underlay, an rgb layer or an unknown id. While
the mode is on, `view.layout` and `view.single_view` cannot be set (`ValueError`). A layer with a transform cannot be
painted; label statistics and `label_timecourse` use the labels where they are drawn.

## `api.events`

`subscribe(name, callback)` returns an integer token; `unsubscribe(token)` removes it (an unknown token
raises `ValueError`). Callbacks are called with keyword arguments on the Tk main thread. An exception in a
callback is logged (logger `brkraw_viewer.viewer_api`) and never stops the viewer or other callbacks.

| Event | Keyword arguments |
|---|---|
| `crosshair_changed` | `x, y, z` |
| `frame_changed` | `frame` |
| `scan_changed` | `scan_id, reco_id` (`reco_id` is `None` when only the scan changed) |
| `roi_added`, `roi_removed`, `roi_changed` | `id` |
| `viewer_ready` | `scan_id` and further keyword arguments; accept `**kwargs` |
| `window_changed` | `vmin, vmax` (the base image brightness range changed) |
| `underlay_changed` | `scan_id, reco_id` for a scan. Both are `None` for a file (with `path`) or when cleared (without `path`). |
| `derived_shown` | `name` (a derived image is shown) |
| `derived_closed` | none (the scan image is back) |
| `external_opened` | `name` (an external image is shown) |
| `external_closed` | `name` (external mode ended) |
| `roi_selected` (1.1) | `id` (the selected ROI id, or `None` for the Voxel tab) |
| `load_changed` (1.1) | `mode, frames` (as `loading.state`: the load mode or the number of loaded frames changed) |
| `layout_changed` (1.1) | `layout, single_view` |
| `registration_action` (1.4) | `layer_id, transform` (the 4x4 matrix), after every finished action of the mode: a drag, a field, Fit, Reset, Undo, Redo, a step or `set_transform`. Setting a transform outside the mode sends no event |
| `registration_finished` (1.4) | `layer_id, applied, transform` (the matrix, or `None` when the layer has none) when the mode ends |
| `viewer_invalidated` | none; fires first when the scan or grid changes, while the old grid is still known |

Write callbacks with `**kwargs` so added arguments do not break them.

Events when a ROI, layer or underlay waits and comes back:

- A ROI that waits sends no `roi_removed`, and a ROI that returns sends no `roi_added`. `roi_selected` fires when the
  selection changes with it (`id` is `None`, or the returning ROI). `roi_changed` fires when its new timecourse is in.
- `roi_removed` is sent once for each ROI that is deleted, waiting ones included: when the dataset is closed or a
  dataset is opened in its place (also the same one), and when the last shown file or external image is closed with no
  dataset open. ROIs shown on a NIfTI file that stays on screen when the dataset is closed are not deleted.
- There are no layer events. `api.layers` does not hand out waiting layers, and nothing is sent when a layer waits,
  returns or is deleted with its dataset.
- Showing a NIfTI file in the same space keeps the underlay and sends no `underlay_changed` event.
  In a different space the underlay waits. The event fires with both IDs set to `None`, then again with
  the underlay's IDs or `path` when the scan returns.

## `api.overlays` (plane overlays)

```python
api.overlays.set_param(owner, plane, array2d, cmap, alpha, vmin, vmax, zindex=0)
api.overlays.set_rgba(owner, plane, rgba2d, zindex=0)
api.overlays.clear(owner, plane=None)
```

- `plane` is one of `"xy"`, `"xz"`, `"zy"`; `owner` is a string naming your extension.
- Overlays are keyed by `(owner, plane)` and composited above the image and layers by `zindex`.
  Two owners never overwrite each other.
- They survive tab detach/attach and are cleared when the scan or grid changes (`viewer_invalidated` fires first,
  so re-draw after `scan_changed`/`viewer_ready`).
- An array whose shape does not match the shown plane raises `ValueError`; a failing overlay never stops rendering.

Since 0.6.1 overlays are drawn while an [underlay](#underlay) is shown too. The array stays in the plane of the shown
scan's grid; the viewer samples it onto the plane drawn (linear only for finite arrays with no hard transparency in a
continuous map, else nearest), and it is transparent outside the scan. There it is drawn only on the slice it was set
for: the slice the crosshair was on at the `set_param` / `set_rgba` call. The same holds for a mosaic tile without an
underlay, which shows only the overlays of its own slice. In the slice views without an underlay an overlay stays until
you replace or clear it, also when you move to another slice, so set it again on `crosshair_changed`.

## Output helpers

Two module-level helpers on `viewer_api` let an extension write next to where the Convert tab would write.

`viewer_api.output_base(scan_id=None, reco_id=None, *, subdir=None) -> Path`

- Returns the base path the Convert tab would use: the output folder plus the rendered layout name, without a file extension. Sub-folders in the layout (for example `sub-01/func/...`) are kept, as in `brkraw convert`.
- `subdir`: a relative path is joined to the output folder; an absolute path is used as is.
- A layout name that is absolute or contains `..` is not used as folders: it is flattened into one file name (`/` becomes `_`, runs of dots are removed) and a warning is logged; no error is raised.
- Returns the first planned output path with a trailing `.nii.gz` removed; if no path is planned it falls back to `scan###_reco###` in the output folder. Without a shown scan, `scan_id` is required (`ValueError`).

`viewer_api.output_options() -> dict`

- Returns the Convert tab options as a dict with keys `sidecar` (write a JSON sidecar), `sidecar_format` (sidecar file format) and `compress` (compress the NIfTI output).

## Series and repetition time

- `viewer_api.get_series(*, timeout=None) -> (array, affine)`: the whole series of the shown scan and reco as a float array `(x, y, z, t)` with a 4x4 affine, on the same display grid and orientation as `layers.get_image()` (current slice pack and hook state). All frames are loaded by the worker while the Tk loop keeps running (status "Loading series..."). The viewer keeps nothing: the caller owns the result. A 3D scan gives `t=1`; in external image mode the held array is returned. Raises `ValueError` when no scan is shown or the load fails, also ("ask again") when the dataset is changed, closed or reloaded while it waits, and `TimeoutError` after `timeout` seconds.
- `viewer_api.repetition_time`: the volume TR in seconds (the time from one volume to the next), or None. The first source that applies wins:
  1. The `tr` of a derived image, when one is shown. If that `tr` is None, the result is None.
  2. The `tr` of an external image, when one is shown. If that `tr` is None, the result is None.
  3. SORDINO and ZTE scans (the method name contains "sordino" or "zte"): NPro x PVM_RepetitionTime from the method file. Old scans without PVM_RepetitionTime: NPro x RepetitionTime.
  4. VisuAcqScanTime / cycles (as in brkraw convert), only for more than one cycle.
  5. VisuAcqRepetitionTime. It is never used for SORDINO and ZTE scans, where it is the TR of one spoke, or for segmented EPI (`NSegments > 1`), where it is the TR of one shot. For segmented EPI, the result is None unless the scan has more than one recorded cycle. When the method file cannot be read, VisuAcqRepetitionTime is not used and only the value from the recorded cycles can apply.

  If no derived or external image is shown, the result is None when no scan or reco is selected or no source gives a positive volume TR.

## `api.plots`

`viewer_api.plots.show(title, x, entries, *, x_label="time (s)", y_label="signal", window="extension") -> str` draws curves in a plot window (one window per `window` key) and returns the key.

- `x`: sequence of numbers. `entries`: sequence of dicts with `value` (integer label value) and `mean` (numbers, same length as `x`) required, and `name` (str), `color` ((r, g, b), 0-255; default from the label palette) and `sem` (same length as `x`; the band is mean -/+ sem) optional.
- Showing an existing `window` key replaces its data. The window offers a CSV export of the visible curves.
- Raises `ValueError` on bad input (non-numeric values, length mismatch, bad color) or when no display is available.

`viewer_api.plots.close(key)` closes the window of `key`; it is a no-op when none is open.

Both calls must run on the main thread.

## External image mode

Module-level calls on `viewer_api`, used by an extension that shows its own 3D or 4D array (for example a NIfTI it produced) in the Viewer tab.

- `viewer_api.open_external(data, affine, *, name, tr=None)`: shows `data` (3D `x, y, z` or 4D `x, y, z, t`, numeric) with the 4x4 `affine`, read-only. `name` is a non-empty label; `tr` is None or a positive number in seconds. Bad input raises `ValueError`. A loaded dataset is unloaded, which drops its ROIs, layers and underlay (unsaved labels are asked about first; Cancel keeps everything). Without a dataset, the layers of a shown image are removed and its ROIs wait for an image on their grid. The Viewer tab is selected. Addons, Params and Convert are disabled. Fires `viewer_ready` then `external_opened` (`name`).
- `viewer_api.close_external()`: leaves the mode, clears the image and its layers and re-enables the tabs; fires `external_closed` (`name`). Without a dataset the ROIs of all external images and files are deleted. No-op outside the mode.
- `viewer_api.external_mode`: True while an external image is shown.
- While the mode is on, saving and convert are refused: `save_overlay` and `output_base` raise `ValueError` (close the external image first); exports from the UI show a refusal in the status bar. Opening a dataset or another external image closes the current one first.

## Derived images

Module-level calls on `viewer_api`, used by an extension that shows an image computed from the scan while the dataset stays loaded.

- `viewer_api.show_derived(data, affine, *, name, tr=None)`: shows `data` (3D `x, y, z` or 4D `x, y, z, t`, numeric) with the finite 4x4 `affine` instead of the scan image. The dataset, the selected scan and reco and the crosshair stay. ROIs are shown when the derived image has the grid they were drawn on, with timecourses from the derived data; otherwise they wait and return with `close_derived`. The frame slider follows the derived image's `t`. The status reads `<name> (derived)`. Saving and Convert keep working on the scan. A second call replaces the derived image. Bad input raises `ValueError`. It also works on top of an external image. Fires `derived_shown` (`name`).
- `viewer_api.close_derived()`: back to the scan image (same scan and reco, crosshair kept); fires `derived_closed`.
- `viewer_api.derived_name`: the name of the shown derived image, or None.
- Selecting another scan, Refresh or opening a dataset closes the derived image.
- `get_series()` never returns a derived image; it always returns the scan's series.

## Cache folder and scan identity

- `viewer_api.cache_dir(name) -> Path`: the sub-folder `name` of the viewer cache folder (`viewer.cache.path`), created on demand. `name` must match `[A-Za-z0-9_-]+`, else `ValueError`. The exit prompt that offers to clear the cache folder covers it.
- `viewer_api.scan_identity() -> dict | None`: the identity of the shown scan and reco, for cache keys. Keys: `dataset_path`, `scan_id`, `reco_id`, `visu_uid` (the reco's `VisuUid`) and `study_uid` (its `VisuStudyUid`); the two UIDs are None when the parameter is missing. Returns None when no scan is shown. For an external image it returns `{"external": name, "path": path or None}`.

Both calls must run on the main thread.

## Aliases

The earlier provisional controller calls keep working and are aliases: `set_roi` (= `rois.add`), `clear_roi`
(= `rois.clear`), `roi_timecourse`, `rois` (= `rois.list`, with the controller's own field names) and `layers_api`
(= `viewer_api.layers`). New code should use `viewer_api`.

## Minimal extension example

```python
import numpy as np


class MyExtension:
    def __init__(self, app):
        self.api = getattr(app, "viewer_api", None)
        if self.api is None:
            return  # older viewer: nothing to do
        self.tokens = [
            self.api.events.subscribe("crosshair_changed", self.on_crosshair),
            self.api.events.subscribe("viewer_invalidated", self.on_invalidated),
        ]

    def on_crosshair(self, x, y, z, **kwargs):
        if len(self.api.rois.list()) == 0:
            self.api.rois.add("circle", (x, y, 3), axis=2, index=z)
        overlays = getattr(self.api, "overlays", None)
        if overlays is not None:
            plane = np.zeros((64, 64), dtype=float)  # must match the shown xy plane
            plane[y, x] = 1.0
            try:
                overlays.set_param("my-ext", "xy", plane, "viridis", 0.6, 0.0, 1.0)
            except ValueError as exc:
                print(f"overlay skipped: {exc}")

    def on_invalidated(self, **kwargs):
        pass  # drop cached arrays; the viewer clears overlays itself

    def close(self):
        for t in self.tokens:
            self.api.events.unsubscribe(t)
```

### Example for 1.1: Full load, an ROI of three slices, its timecourse, a movie

```python
api = app.viewer_api
if api.api_version != "1.0":   # 1.1 or newer: brkraw-viewer 0.6.0b3 and later
    api.loading.full_load(wait=True, timeout=300)          # all frames, Tk keeps running
    rid = api.rois.add("rect", (10, 20, 10, 20), axis=2, index=5, thickness=3)
    tc = api.rois.timecourse(rid, wait=True, timeout=60)   # {mean, sd, sem, n}
    print(len(tc["mean"]), "frames, n =", tc["n"][0], "voxels in 3 slices")
    api.view.layout = "single"
    api.view.single_view = "z"
    frames = api.movie.export("roi_movie.gif", view="xy", axis="frame", start=0, stop=20, fps=10)
    print(frames, "movie frames")
```

The ROI `geometry` layout depends on `shape`; see `ViewerController.set_roi` for the accepted shapes.

## Display style

One style model, `brkraw_viewer.core.layers.DisplayStyle`, holds the style fields every drawn image shares (the base scan, the underlay and image layers):

| Field | Meaning |
|---|---|
| `cmap` | colormap name, a non-empty str |
| `window` | `None` (Auto) or a finite `(lo, hi)` pair with `hi > lo`, as floats |
| `alpha` | opacity, 0.0 to 1.0 |
| `interpolation` | `"linear"` or `"nearest"` (`DisplayStyle.smooth` is `interpolation == "linear"`) |
| `negative` | `True` or `False`: the negative map is on (default `False`) |
| `neg_cmap` | colormap name of the negative side, a non-empty str (default `"blues-w"`) |
| `neg_window` | `None` (mirrors the positive range) or magnitudes `(low, high)` with `0 <= low < high` |

`DisplayStyle.update(**fields)` checks every field with the shared `check_cmap`, `check_window`, `check_alpha` and `check_interpolation` rules before it changes any, and raises `LayerError` (named by the field, form `name: got X, expected Y`) for an unknown field or a bad value. `Layer` and `LayerStack` use the same rules.

`ViewerController.set_display_style(target, **fields)` updates one image and redraws the views. The **Layer**
frame and `api.view.window` use this method. Set `target` to `"base"` for the shown scan, `"underlay"` for the
underlay or the ID of an added image, label or RGB layer. The scan and underlay each have their own `cmap`,
`window`, `alpha` and `interpolation`.

The controller checks all fields before applying any changes. A bad value raises `ValueError` (`LayerError`
for a layer) naming the field. An unknown field or the base layer ID passed as a layer also raises `ValueError`.
Extensions use `api.view.window` for the base window and `api.layers.get_style` and `api.layers.set_style` for
layer styles. The controller method is outside `viewer_api`.

## Settings schema (Config tab)

An extension, a converter hook or a CLI plugin adds fields to the Config tab by giving its object a `settings_schema` attribute: a list of field mappings, or a callable returning one. A mapping with `{"section": "Name", "fields": [...]}` names the section; otherwise the section is the object's `name` (or `tab_title`). The Config tab collects the schemas of installed viewer extensions (entry point group `brkraw.viewer.hook`); a schema that raises is logged and skipped, and an entry without a string `key` is ignored.

```python
class MyHook:
    name = "My extension"
    settings_schema = [
        {"key": "viewer.my_ext.threshold", "type": "float", "description": "Cut-off.",
         "default": 0.5, "range": [0, 1]},
        {"key": "viewer.my_ext.mode", "type": "choice", "choices": ["fast", "exact"], "default": "fast"},
    ]
```

| Field key | Meaning |
|---|---|
| `key` | required; dotted path in `config.yaml` |
| `type` | `bool`, `int`, `float`, `str`, `choice` or `table`; default `str` |
| `description` | text shown with the field |
| `default` | default value |
| `range` | `[min, max]`, for `int` and `float` |
| `choices` | list of values, for `choice` |
| `columns` | column names, for `table` |
| `section` | optional, overrides the section for this field |

Code: `src/brkraw_viewer/ui/tabs/config/settings_form.py` (`fields_from_schema`, `collect_schema_fields`).

## Plugin manager window

`brkraw_viewer.ui.windows.plugin_manager.open_plugin_manager(parent, on_changed=None, kinds=None, runner=...)` opens the one Plugin manager window and returns the `tk.Toplevel`. `kinds` filters the plugins by kind (**Install extensions...** in the Extensions menu passes `["viewer-extension"]`, **Install hooks...** in the Hook gear menu passes `["hook"]`, and the Config tab's **Manage packages...** passes `["cli"]`); `on_changed(action, message)` is called after an install, update or remove. The main window has no tab of its own for it: open the window from one of these entries. See [Plugin manager](../user/plugins.md).

## Underlay

The viewer draws one underlay below the shown scan. ROIs, voxel timecourses and ROI statistics use the scan.
Call these methods on the main thread.

- `viewer_api.underlay` returns a dict with `scan_id` and `reco_id` or `None` if no underlay is set.
  For a NIfTI underlay, both IDs are `None` and `path` gives the file name and location.
- `viewer_api.set_underlay(scan_id, reco_id=1)` shows the first 3D volume of the chosen scan and reco.
  It raises `ValueError` if either is missing from the open dataset. A scan without 3D data fails to load.
- `viewer_api.clear_underlay()`: removes it.
- `viewer_api.get_underlay()`: returns `(data, affine)`, copies of the current underlay at its native resolution in the display (RAS) orientation; the affine is the one used to draw the underlay. Returns None when no underlay is set or it is still loading. Main thread only.

```python
under = viewer_api.get_underlay()
if under is not None:
    u_data, u_affine = under
    # voxel of the underlay for a world point: inv(u_affine) @ [x, y, z, 1]
    # combine with the affine of the shown scan to resample between the two grids
```
- See [events](#apievents) for the `underlay_changed` arguments.

Users can [paint labels](../user/viewer.md#draw-on) on the scan or the underlay while both are visible.
Extension [plane overlays](#apioverlays-plane-overlays) are drawn over the underlay.

## Markers in `plots.show`

`plots.show(..., markers=None)` accepts a list of dicts: `start` (x units, required), `end` (None draws a dashed vertical line at `start`; a number greater than `start` draws a light band), `label` (str or None) and `color` ((r, g, b) 0-255 or None; default one color per label). A legend lists the labels. Display only: the CSV export is unchanged. Bad input raises `ValueError`.

```python
viewer_api.plots.show("Task", x, entries, markers=[
    {"start": 10.0, "end": 20.0, "label": "stim"},
    {"start": 40.0, "label": "cue"},
])
```

## Log

Extensions write to the viewer's shared Log window instead of printing to a console.

- `viewer_api.log(text, level="INFO", source=None)`: queues one line, shown as `HH:MM:SS [LEVEL] source: text` (local time). Safe from any thread. `level` is a name such as INFO, WARNING or ERROR (case is ignored); `source` defaults to the top-level package name of the calling module, so an extension's lines carry its own name. `text` must be a string and `level` a non-empty string, else `ValueError`. Lines written while the Log window is closed are kept (at most 5000, the oldest are dropped) and shown when it opens.
- `viewer_api.open_log()`: opens the Log window, or lifts it when it is already open (one instance). Main thread only.

```python
viewer_api.log("loaded 12 scans")                       # source = your package name
viewer_api.log("fit did not converge", level="WARNING")
viewer_api.open_log()                                    # e.g. from a "Show log" button
```

See also [Log window](../user/viewer.md#log-window).
