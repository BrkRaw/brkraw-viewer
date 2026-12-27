# Viewer Hook Development How-To

This page describes how to develop hooks and extensions for `brkraw-viewer`, in particular how to add
visualization controls such as overlays and colormaps to a viewport.

Given the current structure, the two most important points are:

1. To read and drive the core Viewer tab (crosshair, ROIs, layers, plane overlays, events), use the supported
   `app.viewer_api` (version 1.4): see section 6 and [viewer-api.md](viewer-api.md).
2. To draw a view of your own, create a `ViewportCanvas` inside your extension window.

## 1) What a hook can do

### Loading

The viewer finds hooks in the `brkraw.viewer.hook` entry point group. For each entry point it loads the object
and, when that object is callable (for example a class), calls it without arguments. An entry point that fails to
load or to create is logged as a warning and skipped. A hook without a callable `build_tab` is not listed. The
listed name is `name`, else `tab_title`, else `"Extension"`; give each hook its own name, because hooks with the
same name replace each other.

The list is read when the main window is built, and again by **Extensions > Reload** and after the plugin manager
installs, updates or removes a package. The Config tab loads the hooks separately to read their `settings_schema`,
so keep the constructor cheap.

### The Extensions menu and windows

Installed extensions are listed, sorted by name, in the **Extensions** menu of the header. Picking one opens it in
its own window and calls `build_tab(parent, app)`, where `parent` is that window. `build_tab` returns a Tk widget,
which the viewer places in the window, or `None`; any other value, or an exception, is logged and no window stays
open. Picking an open extension raises its window without calling `build_tab` again; after the window was closed,
the next pick calls `build_tab` again on the same hook object (a reload creates new hook objects).

An extension needs an open dataset (or external image) unless the hook sets `needs_data = False`: without one, its
menu entry is disabled and an open window is closed. A reload closes the windows of extensions that are gone.

### The `app` object

`app` is the `ViewerController` instance at runtime. The main members to integrate with are:

- `app.viewer_api`: the supported, versioned API (section 6)
- `app.on_viewer_jump(x, y, z)`: move the core Viewer position
- `app.on_viewer_space_change(value)`: change the space
- `app.register_viewer_space_listener(cb)`: subscribe to space changes
- `app.state.dataset.selected_scan_id`, `app.state.dataset.selected_reco_id`: the current selection
- `app.dataset.get_scan(scan_id)`: access a scan

Related files:

- `brkraw-viewer/src/brkraw_viewer/app/services/hooks.py`
- `brkraw-viewer/src/brkraw_viewer/ui/tabs/extensions/window.py`
- `brkraw-viewer/src/brkraw_viewer/app/controller/viewer.py`
- `brkraw-viewer/src/brkraw_viewer/app/controller/viewer_api.py`

## 2) Recommended pattern: own viewport in the extension window

To handle overlays, colormaps and colorbars reliably, use `ViewportCanvas` directly inside the extension UI.

```python
import tkinter as tk
from tkinter import ttk
import numpy as np

from brkraw_viewer.ui.components.viewport import ViewportCanvas, OverlaySpec


def _make_lut_red_yellow() -> np.ndarray:
    lut = np.zeros((256, 3), dtype=np.uint8)
    lut[:, 0] = 255
    lut[:, 1] = np.arange(256, dtype=np.uint8)
    return lut


class MyExtensionPanel(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self._app = app

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self._vp = ViewportCanvas(self)
        self._vp.grid(row=0, column=0, sticky="nsew")

    def render_demo(self):
        base = np.random.randn(128, 128).astype(np.float32)
        overlay_map = np.random.rand(128, 128).astype(np.float32)
        mask = overlay_map > 0.6

        ov = OverlaySpec(
            data=overlay_map,
            lut=_make_lut_red_yellow(),
            alpha=0.65,
            vmin=0.0,
            vmax=1.0,
            mask=mask,
        )

        self._vp.set_view(
            base=base,
            overlay=ov,
            title="My Overlay",
            show_colorbar=True,
            colorbar_ticks=[(0.0, "0"), (0.5, "0.5"), (1.0, "1.0")],
            colorbar_label="Activation",
        )
```

Key points:

- `OverlaySpec` controls the LUT, alpha, mask and vmin/vmax
- `show_colorbar=True` shows a colorbar on the right
- `set_overlay_rgba(...)` adds an RGBA layer on top, independent of the parametric overlay

Related files:

- `brkraw-viewer/src/brkraw_viewer/ui/components/viewport.py`
- `brkraw-viewer/src/brkraw_viewer/ui/components/label_painter.py`

## 3) When you need to control the core Viewer tab viewport

### 3-1. Practical alternative (recommended)

Leave the core Viewer alone and apply a hook at the data level, then show the result in the Viewer.

- Change what `scan.get_dataobj(...)` returns through the options of the converter hook that fits the scan
  (`hook_args`, the `Hook Options` button of the Hook controls in the header), so the volume values are transformed
  (the header's Hook controls apply a converter hook, not a viewer hook)
- If needed, return RGB data (3 channels on the last axis) and show it in the Viewer's RGB mode

Note:

- This transforms or replaces the image. To add a separate overlay on top of it, use `viewer_api` (section 6).

### 3-2. Internal API access (deprecated, fragile)

**Deprecated.** Use the supported `viewer_api` instead: see [viewer-api.md](viewer-api.md).
The private route below keeps working for now but may be removed; it only gets a deprecation notice.

Walking the internal widget tree as below reaches the core Viewer viewport objects (`_xy`, `_xz`, `_zy`).
It depends on private fields, so it breaks easily when the structure changes.

```python
def get_core_viewport(app, plane: str):
    view = getattr(app, "_view", None)
    if view is None:
        return None

    tab = view.tabs.get_tab("Viewer")
    tab_inst = getattr(tab, "_tab_instance", None)
    right = getattr(tab_inst, "right", None)
    if right is None:
        return None

    plane = plane.lower().strip()
    if plane == "xy":
        return getattr(right, "_xy", None)
    if plane == "xz":
        return getattr(right, "_xz", None)
    if plane == "zy":
        return getattr(right, "_zy", None)
    return None
```

In practice:

- Use it only for research and internal experiments
- Do not use it in a distributed extension, or guard it (`getattr`, `None` checks)

## 4) Extension skeleton (minimal)

```python
from tkinter import ttk


class MyViewerHook:
    name = "my-extension"

    def build_tab(self, parent, app):
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        panel = MyExtensionPanel(frame, app)
        panel.grid(row=0, column=0, sticky="nsew")
        panel.render_demo()
        return frame
```

`pyproject.toml`:

```toml
[project.entry-points."brkraw.viewer.hook"]
my-extension = "my_pkg.viewer_hook:MyViewerHook"
```

## 5) Summary of the guidance

1. Use `app.viewer_api` to control the core Viewer tab (overlays, ROIs, layers, events).
2. For a view of your own, use a `ViewportCanvas` in the extension window.
3. To stay in sync with the core Viewer, subscribe to `app.viewer_api.events`.
4. If you must touch internal fields, state in the code and the docs that it depends on a private API.

## 6) The official API: `viewer_api`

`app.viewer_api` (version 1.4) lets an extension read and drive the core Viewer tab without private fields.
[viewer-api.md](viewer-api.md) is the full reference; this section shows the plane overlays and the lifecycle.
The viewer calls no `on_viewer_ready` or `on_viewer_invalidated` method on a hook: subscribe to the
`viewer_ready` and `viewer_invalidated` events instead.

- `api.api_version` is a string. Version 1.0 has no `api.timecourse`, `api.loading` or `api.movie`; versions before 1.4
  (brkraw-viewer before 0.6.1) have no `api.registration`, position calls, thresholds or borders.
- Calls must run on the Tk main thread (`api.log` is safe from any thread).
- `api.overlays.set_param(owner, plane, array2d, cmap="viridis", alpha=1.0, vmin=None, vmax=None, zindex=0)`,
  `api.overlays.set_rgba(owner, plane, rgba2d, zindex=0)` and `api.overlays.clear(owner, plane=None)`.
- `plane` is `"xy"`, `"xz"` or `"zy"`. For a shown grid of shape `(x, y, z)` the arrays are `(y, x)`, `(z, x)`
  and `(y, z)`; another shape raises `ValueError`.
- Overlays are dropped when the scan or grid changes. Over an underlay (shown since 0.6.1) and on mosaic tiles, an
  overlay is drawn only on the slice it was set for.

The panel below marks the crosshair voxel on the `xy` view. A hook gets no call when its window closes, so the
panel unsubscribes and clears its overlay when it is destroyed. Return it from `build_tab` as in section 4.

```python
from tkinter import ttk

import numpy as np


class CrosshairMarkPanel(ttk.Frame):
    OWNER = "my-extension"

    def __init__(self, parent, app):
        super().__init__(parent)
        self._api = app.viewer_api
        ttk.Button(self, text="Mark crosshair", command=self.mark).pack(padx=12, pady=12)
        self._token = self._api.events.subscribe("crosshair_changed", self._on_crosshair)
        self.bind("<Destroy>", self._on_destroy)

    def mark(self):
        try:
            image, _affine = self._api.layers.get_image(copy=False)
            x, y, _z = self._api.view.crosshair
            plane = np.full((image.shape[1], image.shape[0]), np.nan)  # (y, x); NaN is transparent
            plane[y, x] = 1.0
            self._api.overlays.set_param(self.OWNER, "xy", plane, cmap="viridis", alpha=0.8, vmin=0.0, vmax=1.0)
        except ValueError as exc:
            self._api.log(f"overlay skipped: {exc}", level="WARNING")

    def _on_crosshair(self, **kwargs):
        self.mark()

    def _on_destroy(self, event):
        if event.widget is self:
            self._api.events.unsubscribe(self._token)
            self._api.overlays.clear(self.OWNER)
```

### A map with a threshold and region borders above it (0.6.1)

Layers that an extension adds with `api.layers.add_overlay` must have the grid of the shown scan. The function below
shows a signed map, faded under a threshold and outlined, and the borders of its regions above it. The data are made up
from the shown image. Call it on the Tk main thread while a scan is shown, for example from a button of your panel.

```python
import numpy as np


def show_map(app):
    api = app.viewer_api
    # threshold and borders need brkraw-viewer 0.6.1
    if tuple(int(x) for x in api.api_version.split(".")) < (1, 4):
        return None
    image, affine = api.layers.get_image(copy=False)
    nx, ny, nz = image.shape[:3]
    x = np.linspace(-6.0, 6.0, nx, dtype=np.float32)
    stat = np.broadcast_to(x[:, None, None], (nx, ny, nz)).copy()  # a stand-in for a t map
    regions = np.zeros((nx, ny, nz), dtype=np.uint8)
    regions[nx // 4 : nx // 2, ny // 4 : 3 * ny // 4] = 1
    regions[nx // 2 : 3 * nx // 4, ny // 4 : 3 * ny // 4] = 2

    map_id = api.layers.add_overlay(
        stat, affine, name="t map", kind="image",
        cmap="reds-w", window=(0.0, 6.0), negative=True, neg_cmap="blues-w",
        threshold=3.0, below="fade", outline=True,
    )
    border_id = api.layers.add_overlay(
        regions, affine, name="regions", kind="label",
        fill=False, borders=True, border_color="#00ff00",
    )
    return map_id, border_id
```

Change the threshold later with `api.layers.set_style(map_id, threshold=2.0)`, and remove the layers with
`api.layers.remove_overlay(map_id)` and `api.layers.remove_overlay(border_id)`. Region borders lie above all layers,
whatever their order. The [Viewer API](viewer-api.md#apilayers) lists all fields.
