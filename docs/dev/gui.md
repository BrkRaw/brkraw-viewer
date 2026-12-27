# GUI Best Practices

When embedding GUI components into BrkRaw Viewer, prefer stability over
aggressive rendering.

## Recommendations

- Defer heavy rendering with `after_idle` to avoid 1x1 canvas issues.
- Clear state on failures to prevent stale data from reappearing.
- Avoid direct access to internal widgets unless the API provides a method.
- Check scan compatibility yourself when the panel is built (the host does not
  call a `can_handle` method) and display a clear message when unsupported.
- Keep callbacks defensive; the viewer may be detached and reattached.

## Overlays in your own viewport

To draw on the Viewer tab, use `viewer_api` (plane overlays and layers, see [viewer-api.md](viewer-api.md)). If your
panel draws overlays in its own
viewport (for example a `ViewportCanvas`, see `howto.md`):

- Keep the coordinates of the image you display and map clicks back through that
  image, not through the Viewer tab.
- Clamp indices to the image bounds.
- Clear overlays when switching scans or failing to load data.

## Code layout

- `brkraw_viewer/app/controller/` contains the application controller (`viewer.py`), the dataset
  controller (`dataset.py`), and mixins of `ViewerController`: `underlay.py` (underlay and image layers),
  `nifti_mode.py` (NIfTI mode), `waiting.py` (ROIs of other grids, and the layers and underlay of a scan behind a shown
  file), `pvsession.py` (Load > ParaVision session), the style panel path and `viewer_api.py` /
  `layers_api.py` (the extension APIs).
- `brkraw_viewer/core/` has the display-independent parts: `layers.py` (`Layer`, `LayerStack` and
  `DisplayStyle`, the one style model: `cmap`, `window`, `alpha`, `interpolation`), `resample.py`, `underlay.py`,
  `niftiinfo.py`, `labelio.py`, `labeltable.py`, `lutfiles.py`, `crosshair.py`, `histogram.py`, `colormaps.py`,
  `colorbar.py` (colors and ticks of the color bar), `colorbar_png.py` (the color bar as a PNG picture),
  `randomcolors.py` (lists of N colors), `axisguide.py` (the 3D axis guide) and `pvsession.py` (the ParaVision query).
- `brkraw_viewer/app/services/` and `app/workers/` contain integration services
  (config, registry, hook discovery, worker manager) and the background worker
  with its request/result types and shared-memory helpers.
- `brkraw_viewer/ui/main/` and `ui/tabs/` contain the Tk window and tab UI: `main/sidebar.py` (scan tree),
  `main/orientation.py` (the Orientation section of the left panel), `main/status_panel.py`, `main/nifti_navigator.py` (file navigator of the tab NIfTI), `main/subject_bar.py` (top bar with the hook
  controls), and in `tabs/viewer/` the side panel (`top_panel.py`, `roi_tool_box.py`, `segment_tool_box.py`, `paint_tool.py`,
  `layers_box.py`, `colormap_card.py` for the Colormap section), the 3D pane `view3d.py` and its `axis_guide.py`. `tabs/config/settings_form.py` is the Config tab form; `tabs/extensions/` holds `ExtensionWindows`, which
  opens each extension from the Extensions menu (`main/subject_bar.py`) in its own window.
  `ui/windows/` has the registry, study info, hook options, worker log, colormap editor (`colormap_editor.py`) and
  ParaVision dataset choice (`pv_session.py`), "Save color bar" (`color_bar_save.py`) windows and the plugin manager
  (`plugin_manager.py`, opened with `open_plugin_manager`).
- `brkraw_viewer/ui/components/` has the reusable viewport and plot widgets, the histogram range, the popup helper and the color
  bar (`color_bar.py`).
  It also contains `label_painter.py`, a standalone helper that no tab uses yet.

## Style, settings and NIfTI mode

- **Display style.** Every change of colormap, range, opacity or interpolation goes through
  `ViewerController.set_display_style(target, **fields)` with `target` `"base"`, `"underlay"` or a layer id; the fields
  are validated by the `DisplayStyle` rules before any applies. Do not set these on the layers directly. See
  [Viewer API](viewer-api.md#display-style).
- **Settings form.** The Config tab builds its fields from `builtin_fields()` and from `settings_schema` of extensions,
  hooks and CLI plugins (format in [Viewer API](viewer-api.md#settings-schema-config-tab)); keys with no definition
  are shown under "Not documented". Save keeps the comments and unknown keys of `config.yaml`; **Edit as YAML...** is under the "..." menu.
- **Plugin manager.** `open_plugin_manager(parent, on_changed, kinds)` opens the one Plugin manager window; the main window has no tab of its own for it.
  The Extensions menu opens it with `kinds=["viewer-extension"]` and the Config tab's Packages section with `["cli"]`.
- **NIfTI mode.** `NiftiModeMixin` (`app/controller/nifti_mode.py`): `open_nifti_folder`, `open_nifti_file`, `nifti_show`,
  `add_nifti_layer` and `add_nifti_label_layer`; `nifti_mode` is true while a folder is open. World space is RAS mm: a NIfTI
  maps to world by its sform (when `sform_code > 0`, else the qform) and a scan by its `subject_ras` affine; nothing is resampled.
  While a NIfTI is part of the view `space_locked()` is true and the Space is fixed to `subject_ras`. The view protocol
  (`app/protocols.py`) carries `prompt_open_nifti_folder`, `prompt_open_nifti_file`, `show_nifti_navigator`, `hide_nifti_navigator`, `set_nifti_back` and `set_viewer_roi_waiting`.

Keep shared visualization behavior in the Viewer and modality-specific panels
in optional Viewer hooks. Protect behavior with tests before splitting a large
controller into smaller components.

## Tests

`uv run --locked --extra dev pytest` runs the synthetic tests (no Tk window and
no real dataset); it deselects the real-data tests (marker `realdata`; see the
[rule](../STYLE.md#tests)). It also leaves out the limits on time (marker `speed`):
`uv run --locked --extra dev pytest -m speed` runs them; run them alone and on a quiet computer. The GUI smoke test runs only with `BRKRAW_VIEWER_SMOKE=1` and a
display, and the installed-ecosystem test only with `BRKRAW_ECOSYSTEM_CONTRACT=1`.

### Running the GUI tests

The Tk tests are skipped unless `BRKRAW_VIEWER_SMOKE=1` is set and a display exists
(`DISPLAY` or `WAYLAND_DISPLAY`).

- With a display: `BRKRAW_VIEWER_SMOKE=1 uv run --locked --extra dev pytest tests/test_checklist_gui.py`.
- Headless: wrap the same command in `xvfb-run -a ...`, or start `Xvfb -displayfd <fd>` yourself
  and export the printed display number as `DISPLAY`.
- `tests/test_checklist_gui.py` drives the real Tk windows (checklist sections,
  including the ROI tool box and zoom).
- `tests/test_roi_tool_box_gui.py` drives the ROI tool box (placement, modes, mouse buttons,
  color).
- `tests/test_layers_box_gui.py` drives the Layers box (placement, list order, selection and
  Drawing, New label layer, Up/Down, Delete, colormap and range, the Python layers API).
- With the Tk 9 wheel, send `<MouseWheel>` events (not Button-4/5) when simulating scrolling.
- Always destroy the Tk root at the end of a test (fixture with try/finally), or later tests
  hang or fail on a leaked root.
- Run these through the scheduler, not in an interactive session.

### Running the real-data tests

Two test files run on a real Bruker dataset in a real Tk window:
`tests/test_realdata_gui.py` (ROI tool and timecourse, scan 11) and
`tests/test_realdata_layers_gui.py` (layers API, scan 11).

- Dataset: the public ParaVision 5.1 in vivo rat BOLD-EPI dataset `PV5.1/UNC_PV5.1_BOLD-EPI_TurboRARE.zip`
  from <https://github.com/BrkRaw/brkraw-dataset> (Git LFS object, CC BY 4.0); the tests name it
  `BrkRaw/brkraw-dataset PV5.1 BOLD-EPI` (`tests/test_realdata_gui.py:3`) and the source is
  listed in [Public Bruker 4D datasets](../references/public-bruker-4d-datasets.md). Unpack the zip first.
- `BRKRAW_VIEWER_REALDATA` must be the path of the unpacked PV5.1 BOLD-EPI study folder; it must exist
  (`tests/test_realdata_gui.py:44-50`). The layers test reuses this check
  (`tests/test_realdata_layers_gui.py:46`).
- `BRKRAW_VIEWER_SMOKE=1` and a display (`DISPLAY` or `WAYLAND_DISPLAY`, except on Windows and macOS) are
  also required (`tests/test_realdata_gui.py:165-171`,
  `tests/test_realdata_layers_gui.py:46-52`).
- With a display: `BRKRAW_VIEWER_REALDATA=<study folder> BRKRAW_VIEWER_SMOKE=1 uv run --locked --extra dev pytest -m realdata tests/test_realdata_gui.py tests/test_realdata_layers_gui.py`.
- Headless: `BRKRAW_VIEWER_REALDATA=<study folder> BRKRAW_VIEWER_SMOKE=1 xvfb-run -a uv run --locked --extra dev pytest -m realdata tests/test_realdata_gui.py tests/test_realdata_layers_gui.py`.
- These tests carry the `realdata` marker; see the rule in [STYLE.md](../STYLE.md#tests).

### Manual look: ROI tool

The Tk parts of the ROI tool are covered by the GUI checklist test above
(`tests/test_checklist_gui.py`); the drag logic, plane mapping and controller wiring
also have synthetic tests (`tests/test_roi_tool.py`). Check by hand with a 4D scan:

- The side panel (right of the views) stacks foldable sections, top to bottom: Control, Colormap, ROI tool,
  Segment tool, and Layers (`ui/components/collapsible.py`; the panel is `ViewerTopPanel`, also named
  `ViewerSidePanel`). Orientation is at the top of the left panel. Crosshair is the default tool; the ROI button and
  the paint buttons (brush, eraser, fill, lasso) form one exclusive group.
- With the ROI tool, dragging draws the outline in that view only; on release the ROI is set, the Timecourse panel
  shows its tab and the crosshair goes to the release point. The tool stays on.
- Press the ROI button again or Esc to return to Crosshair; the outline stays.
- Scroll the slice of that view: the outline is hidden on other slices. Other views keep their slice.
- Check all three views (X-Z, X-Y, Z-Y) and a mosaic tile: the voxels counted match the outlined pixels.
