# Viewer Hooks

Viewer hooks are discovered through the `brkraw.viewer.hook` entry point group.
Each hook can provide a panel UI. The current host only calls `build_tab` when
the extension is opened from the Extensions menu; the panel is shown in its own
window.

Hooks keep modality-specific visualization in extension packages while the
Viewer owns common display behavior. Viewer hooks can coexist with
converter hooks and CLI hooks, so UI features can build on the same conversion
logic without patching the viewer itself.

## Entry point

Add an entry point in your `pyproject.toml`:

```toml
[project.entry-points."brkraw.viewer.hook"]
brkraw-mrs = "brkraw_mrs.viewer_hook:MRSViewerHook"
```

## Hook interface

The host currently uses `name` (falling back to `tab_title`, then `"Extension"`)
and `build_tab(parent, app)`. `build_tab` must return a Tk widget or `None`;
any other return value is refused with a warning. An exception raised by
`build_tab` is logged as a warning and does not stop the viewer, and an entry
point that fails to import is skipped with a warning. An entry point that is a
class is instantiated without arguments; if that raises, the host logs a warning
with the hook name and the reason, skips that hook only, and still loads the others
and the Extensions menu. Other attributes, for example `priority`,
are not read, except `needs_data` (default true: the menu entry is disabled
while no dataset is open), and hooks are listed in the Extensions menu sorted by
name.

```python
class MyHook:
    name = "my-extension"
    def build_tab(self, parent, app):
        ...
```

`app` is the viewer's controller object. These members exist today and are used
by extensions; they are not a versioned API:

- `app.on_viewer_jump(x, y, z)`: move the Viewer tab position
- `app.on_viewer_space_change(value)` and `app.register_viewer_space_listener(cb)`:
  change or follow the Space selection
- `app.state.dataset.selected_scan_id` and `app.state.dataset.selected_reco_id`:
  the current selection
- `app.dataset.get_scan(scan_id)`: the BrkRaw scan object
- Temporary ROIs (**provisional**, may change; the stage-4 handle is separate):
  - `app.set_roi(shape, geometry, axis=2, index=None)`: `shape` is `"rect"`
    (`geometry = (u0, u1, v0, v1)`, inclusive pixels) or `"ellipse"`
    (`(cu, cv, ru, rv)`: center and radii). Pixels are those of display slice
    `index` (default: the shown one) on `axis` (0, 1 or 2 of the RAS-reoriented
    grid), laid out like `volume.take(index, axis)`. A ROI past the slice edge is
    clipped. Raises `ValueError` for a bad shape, geometry or index, or with no
    image loaded. Every call adds a ROI, makes it the active one and returns its id
    (`app.rois()` lists them). The ROI mean per frame is requested from the worker
    and shown in the ROI's tab of the Timecourse panel.
  - `app.clear_roi()`: delete the active ROI; the last remaining ROI becomes active.
  - `app.roi_timecourse()`: `None` until the answer is in; then a dict with
    `values` (mean of the finite voxels per frame, NaN for a frame with none),
    `n_mask`, `n_per_frame`, `shape`, `axis`, `index`.
  - `app.roi_timecourse(wait=True, timeout=5.0)`: blocks until the answer for the current ROI
    is in and returns the same dict. Safe in a button callback: Tk events (and the worker's
    result) are still processed while it waits. Raises `TimeoutError` after `timeout` seconds
    (`None` waits without limit) and `ValueError` without a ROI. If the ROI is replaced while
    waiting it returns the new ROI's answer; if it is cleared it raises `ValueError`.

  The Viewer tab's **ROI** toggle (a square, see the user guide) sets its ROIs through the same
  path; a drag gives `"rect"` `(u0, u1, v0, v1)` and redraws the selected ROI. There is no circle
  tool; `"ellipse"` is available from Python only. **Esc** returns to the crosshair tool and keeps
  the ROIs. The overlay follows the controller, so a ROI set from Python is drawn on the view of
  its axis too.

  ROIs are kept with the study (see [Kept work](#kept-work-of-a-study)). A ROI belongs to the grid it was drawn on (matrix size and position in
  the scanner; ROIs of scans and of external images or NIfTI files are kept apart). On another scan
  or reco with that grid it is shown and computed again from the new data. While another grid is
  shown (also after a change of flip, slicepack, converter hook or Space) it waits: `app.rois()`
  does not list it. All ROIs leave the session when the dataset is closed or a dataset is opened in its place, also the same one (on close,
  the ROIs shown on a NIfTI file that stays on screen remain; kept ROIs come back when the study is opened again; see
  [the user guide](../user/viewer.md#looking-at-something-else-and-coming-back)); an answer for an
  earlier ROI or state is dropped.
- Layers (**provisional**; may change until its tests have run in real use):
  - `app.layers_api.list_layers()`: list of read-only `LayerInfo` (`id`, `name`, `kind`,
    `source`, `space`, `shape`, `affine`, `dtype`, `frames`, `visible`, `alpha`, `cmap`),
    the base layer first. No voxel data.
  - `app.layers_api.get_image(copy=True)`: `(array, affine)` of the shown scan. With
    `copy=False` the array is a read-only view.
  - `app.layers_api.add_overlay(data, affine, *, name, kind="image", editable=False, layer_id=None, copy=True, space=None, **fields)`:
    adds an overlay and returns its id (`str`). `kind` is one of the handle kinds
    (for example `"image"` or `"label"`); `editable=True` needs `kind="label"`; `space=None`
    means the shown scan's space; `**fields` are display fields such as `alpha`, `cmap`,
    `visible`, `window`.
  - `app.layers_api.set_overlay(layer_id, **fields)`: change display fields; returns `None`.
    With no fields it refreshes the view after you mutated a `copy=False` array.
  - `app.layers_api.get_overlay_array(layer_id, copy=True)`: the overlay's voxel array
    (`numpy.ndarray`); `copy=False` gives a read-only view.
  - `app.layers_api.remove_overlay(layer_id)`: remove an overlay; returns `None`.
  - `app.layers_api.roi_timecourse(layer=None, label=None, wait=False, timeout=None)`: one call for the drawn ROI and label layers (the same call is on `app`). With no `layer` it is the drawn ROI's timecourse (the `app.roi_timecourse` form above). With `layer` (a label layer id) it returns `{label: values}`: the mean per frame of the shown scan over each label value > 0, computed on the main thread from the data in memory; `label` narrows it to one label. A label with no voxels is not reported. A missing scan or a non-label layer raises `ValueError` in the `<field>: got ..., expected ...` form.
  - `app.call_on_main(fn, timeout=5.0)`: run `fn()` on the Tk main thread and return its
    result. On the main thread it runs at once; from another thread it is queued, `fn`'s
    exception is re-raised to the caller, and `TimeoutError` follows if no answer comes
    within `timeout` seconds (the call is then cancelled).

  Rules:
  - `app.layers_api.save_overlay(layer_id, path, *, overwrite=False)`: write a label overlay as `.nii.gz` and return the path. An existing file is refused unless `overwrite=True`; a non-label layer or a name not ending in `.nii.gz` raises `ValueError` in the `<field>: got ..., expected ...` form. A saved layer is no longer unsaved.
  - `app.layers_api.load_overlay(path, *, name=None, editable=False, layer_id=None, **fields)`: read a label NIfTI and add it as a label overlay; returns the layer id. A file in another space or grid (shape or affine differing from the shown scan) is refused with the same message form as `add_overlay`; nothing is resampled.
  - Main thread only: every `layers_api` method raises `RuntimeError` from another thread.
    From a worker thread wrap the call in `call_on_main`.
  - Copies: `copy=True` means the handle owns its own copy. `copy=False` holds the caller's
    array (a `numpy.ndarray`); mutate it on the main thread, then call `set_overlay(layer_id)`
    with no fields to refresh. Views are read-only.
  - An overlay must match the shown scan's space, shape and affine; otherwise `ValueError`.
    Nothing is resampled.
  - Lifecycle: overlays in the same space are kept when the scan or display grid changes. A change
    of Space carries an overlay into the new space when the viewer knows the transform; without
    one, an overlay with unsaved edits is kept hidden and any other is dropped, and its id is then
    unknown. While a NIfTI file of the tab **NIfTI** is shown in place of a scan, the scan's
    overlays wait: they are not listed, `get_overlay_array` raises for their ids, a new overlay
    does not take such an id, and they return with the scan. Closing the dataset or opening another one removes all
    listed and waiting overlays (a NIfTI file that stays on screen at close keeps its own); opening the same
    dataset again keeps the listed ones. Which of them come back when the study is opened again is under
    [Kept work](#kept-work-of-a-study).
  - Out of scope: registration or resampling, and voxel editing through the handle.
  - Errors read `<field>: got ..., expected ...` (for example `shape: got ..., expected ...`).

```python
# example: layers_api
img, affine = app.layers_api.get_image()
mask = (img > img.mean()).astype(np.uint8)
layer_id = app.layers_api.add_overlay(mask, affine, name="mask", kind="label")
names = [info.name for info in app.layers_api.list_layers()]  # base first, then "mask"
back = app.layers_api.get_overlay_array(layer_id)  # a copy equal to mask
app.layers_api.set_overlay(layer_id, alpha=0.5)
app.layers_api.remove_overlay(layer_id)
```

Timecourse and save/load of a label overlay (`out_dir` is any writable folder):

```python
# example: layers_timecourse_io
img, affine = app.layers_api.get_image()
mask = (img > img.mean()).astype(np.uint8)
layer_id = app.layers_api.add_overlay(mask, affine, name="mask", kind="label")
curves = app.layers_api.roi_timecourse(layer=layer_id)  # {label: mean per frame}
path = app.layers_api.save_overlay(layer_id, out_dir / "mask.nii.gz")
loaded_id = app.layers_api.load_overlay(path, name="mask_again")
app.layers_api.remove_overlay(layer_id)
app.layers_api.remove_overlay(loaded_id)
```

Hooks are loaded when the main window is built and again on **Reload** in the
Extensions menu (and after the plugin manager changes an extension). The panel is
built each time the extension window is opened and destroyed when it is closed;
the window size and position are remembered for the session. A hook gets no call
when a dataset or scan changes:
read the state when you build the panel, or follow Space through
`register_viewer_space_listener`. To draw on the Viewer tab, use `app.viewer_api`:
`overlays.set_param` / `set_rgba` draw on a slice plane and `layers.add_overlay` adds
an image or label layer; see [Viewer API](viewer-api.md). The Viewer tab's **Hook**
box applies the scan's *converter* hook, which is a different mechanism.

Some existing extensions define `on_dataset_loaded`, `on_scan_selected` and
`can_handle`, but the current host does not call them. Do not rely on them
until host dispatch is implemented and covered by tests.

## Kept work of a study

The viewer keeps the work of a study in `viewer/work/<key>/` of the BrkRaw config folder and puts it back when the study
is opened again ([user guide](../user/viewer.md#your-work-comes-back)). Its `work.json` carries a `version` number
(1 now); a viewer that finds a higher one neither shows nor changes that work. The folder is the viewer's own: an
extension does not read or write it. For an extension's layer to be kept, it needs a file or a scan as its source, for
example `app.layers_api.load_overlay(path)`, and the file must stay unchanged; an editable label layer, or one with
unsaved edits, is kept with its voxels instead. Any other layer, such as a computed image added with `add_overlay`, is
not kept, and the viewer names it at the next opening; `set_overlay` with no fields, after you changed the array, also
drops the file or scan as the source.
