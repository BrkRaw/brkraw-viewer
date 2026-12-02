# Release v0.5.0b7

Date: 2026-12-02

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b6

Summary

- New `viewer_api.get_underlay()`: extensions can read the underlay data and affine.
- New "jet" colour map for layers.

New features

- `viewer_api.get_underlay()` (WI-0198): returns `(data, affine)` copies of the current underlay at its native resolution in the display (RAS) orientation, the affine being the one used to draw it; None when no underlay is set or it is still loading. Main thread only. See docs/dev/viewer-api.md.
- "jet" colour map (WI-0200): layer colour maps are now gray, hot, jet, red, green, blue, also in the Layers box and the underlay overlay colour map list. See docs/user/viewer.md.

Fixes

- plots.show markers (WI-0203): markers are now drawn when a plot is shown again (the redraw is scheduled with after_idle). The GUI tests now expect the jet colour map.

# Release v0.5.0b6

Date: 2026-12-02

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b5

Summary

- New underlay: show any scan/reco of the dataset as the background of the shown scan.
- New Plugin manager in the Extensions tab: install, update and remove viewer plugins.
- New `viewer_api.plots.show(markers=...)`: onset lines and duration bands in extension plots.

New features

- Underlay from another scan (WI-0181), in the Layers box: any scan/reco of the dataset is drawn as the background, each image at its own resolution (nearest neighbour; optional smoothing), and the shown scan is drawn over it as a coloured overlay (colormap, opacity). Data (crosshair value, timecourse, ROI statistics, extension calls) stays on the shown scan. A warning shows when the images do not overlap. Limits: painting and extension overlays are off while an underlay is shown; a scan that is not 3D fails to load as underlay. API: `viewer_api.underlay`, `set_underlay`, `clear_underlay` and event `underlay_changed`. See docs/user/viewer.md and docs/dev/viewer-api.md.
- Plugin manager (WI-0182, WI-0184, WI-0185), in the Extensions tab ("Plugins..."): lists installed plugins and a catalog (brkraw-fmri, brkraw-backup, brkraw-dti, brkraw-mrs, brkraw-bids). Install, update, remove, or install by name, through uv or pip into the running environment; the command is shown before it runs. Restart the viewer to load a new extension. See docs/user/plugins.md.
- `viewer_api.plots.show(markers=...)` (WI-0189): onset lines and duration bands with a legend in extension plots. See docs/dev/viewer-api.md.

Fixes

- None.

# Release v0.5.0b5

Date: 2026-12-01

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b4

Summary

- New brightness/contrast (window/level) control for the base image.
- New extension API `viewer_api.show_derived(...)`, `close_derived()` and `derived_name`.
- New extension API `viewer_api.cache_dir(name)`, `viewer_api.scan_identity()`, `view.window` and event `window_changed`.
- The Layers list visibility checkbox now shows on Linux systems whose Tk font has no check-box glyph.

New features

- Brightness/contrast (window/level) for the base image (WI-0173): min/max entries and sliders, presets (Auto 1-99 %, 0.5-99.5 %, Full range) and an Auto button. Right-button drag changes the window (x) and level (y); a double right-click resets. The setting is kept across slices and frames and reset on another scan. PNG capture uses it. See docs/user/viewer.md.
- Extension API `viewer_api.show_derived(data, affine, *, name, tr=None)`, `close_derived()` and `derived_name` (WI-0165): show an image computed from the scan without unloading the dataset. Events `derived_shown` and `derived_closed` (payload `name`). See docs/dev/viewer-api.md.
- Extension API `viewer_api.cache_dir(name)` (WI-0171): a sub-folder of the viewer cache folder.
- Extension API `viewer_api.scan_identity()` (WI-0175): dataset path, scan/reco, VisuUid and VisuStudyUid, for cache keys.
- Extension API `view.window` property and event `window_changed` (WI-0173). See docs/dev/viewer-api.md.

Fixes

- The Layers list visibility checkbox is drawn as an image, so it shows on Linux systems whose Tk font has no check-box glyph (CentOS showed a code instead) (WI-0167).

# Release v0.5.0b4

Date: 2026-12-01

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b3

Summary

- New extension API `viewer_api.get_series()` and `viewer_api.repetition_time`.
- New extension API `viewer_api.plots.show(...)` and `plots.close(...)`: extensions draw curves in the label plot window.

New features

- Extension API `viewer_api.get_series()` and `viewer_api.repetition_time` (WI-0148): the whole 4D series of the shown scan on the display grid, and its repetition time. See docs/dev/viewer-api.md.
- Extension API `viewer_api.plots.show(title, x, entries, *, x_label, y_label, window)` and `plots.close(...)` (WI-0151): extensions draw curves (mean and SEM per label) in the label plot window. See docs/dev/viewer-api.md.

# Release v0.5.0b3

Date: 2026-12-01

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b2

Summary

- Viewer outputs keep layout sub-folders like `brkraw convert`.
- Loading a scan on Windows no longer fails with WinError 2.
- New extension API `viewer_api.output_base(...)` and `output_options()`.
- New extension API `viewer_api.open_external/close_external/external_mode` (external image mode) and `geometry` in `rois.list()` rows.
- Windows and macOS installers, with install guides.

New features

- Extension API `viewer_api.output_base(...)` and `viewer_api.output_options()` (WI-0129): the base output path the Convert tab would use, and its sidecar and compression options. See docs/dev/viewer-api.md.
- Extension API `viewer_api.open_external(data, affine, *, name, tr=None)`, `close_external()` and `external_mode`: an extension shows a 3D or 4D array (for example a NIfTI) in the Viewer tab. The dataset is unloaded; Addons, Params and Convert are disabled; saving and convert are refused. Events `external_opened` and `external_closed` (payload `name`). See docs/dev/viewer-api.md.
- Extension API `rois.list()` rows now carry `geometry` (list of floats, as passed to `rois.add`). See docs/dev/viewer-api.md.
- Windows installer (BrkRaw-Setup .exe: per-user, bundled uv, Python 3.12, desktop shortcut) and macOS installers (.dmg for Apple silicon and Intel; not notarized), built by CI and attachable to a release. Install guides: docs/install-windows.md and docs/install-macos.md.

Fixes

- Viewer outputs keep layout sub-folders like `brkraw convert`: a context map layout_template such as `sub-01/func/...` was flattened to `sub-01_func_...`. A layout name that is absolute or contains `..` is not used as folders but flattened into one file name, with a warning logged (WI-0129).
- Loading a scan on Windows failed with WinError 2 because the shared memory block was closed before the main process mapped it; the worker now keeps the block until the main process releases it (WI-0113).
- Refresh now also reloads the dataset in the background worker, so scans added after the dataset was opened load (they failed with 'Load failed') and a scan still being acquired shows its new frames (WI-0143).

CI

- windows-latest shared memory test job.
- Installer workflows build the viewer from source on branch pushes.

# Release v0.5.0b2

Date: 2026-12-01

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.4.2 (the last PyPI release; 0.5.0b1 was tagged but never published, so this beta carries its changes too)

Summary

- Layers: RGB layer kind, label painter with NIfTI save, temporary ROI tool with timecourse plot, and a layers API (app.layers_api); details under v0.5.0b1 below.
- New in this beta: roi_timecourse(layer=None, label=None, wait=False, timeout=None) for per-label timecourses.
- Release tooling brought to the BrkRaw release standard (scripts/release_prep.py, workflows).

New features

- `roi_timecourse(layer=None, label=None, wait=False, timeout=None)` on the controller and `app.layers_api`: with no argument the drawn ROI, with `layer` the per-label mean timecourses of a label layer (`label` narrows to one). It is computed on the main thread; labels with no voxels are not reported.

Fixes

- Test files renamed to test_<topic>.py.

# Release v0.5.0b1 (beta)

Date: 2026-10-23
Changes since 0.4.2

This is a beta for the lab's own testing (tagged v0.5.0b1; no GitHub release).

New features

- Layers: a new RGB layer kind for three-channel data (RGB layer in `brkraw_viewer.core.layers`, composited in `brkraw_viewer.core.composite`).
- Label painter: `LabelEditor` in `brkraw_viewer.core.painter` with brush strokes, undo and erase, a paint tool UI (undo, erase, Esc to cancel a stroke) and NIfTI save of the label layer (`save_label_nifti`).
- Temporary ROI tool: square and circle ROI drawn by dragging on the slice, with a timecourse plot (ROI mean per frame from the worker's held data); ROI geometry in `brkraw_viewer.core.roi`, the per-frame ROI mean in `brkraw_viewer.app.workers.convert_worker`, and the methods `set_roi`, `clear_roi` and `roi_timecourse` on `brkraw_viewer.app.controller.viewer.ViewerController`.
- `roi_timecourse(wait=True, timeout=...)` on `brkraw_viewer.app.controller.viewer.ViewerController` blocks (keeping the Tk event loop running) until the answer for the current ROI is in, and raises `ValueError` without a ROI or `TimeoutError` after the timeout.
- Layers API: `app.layers_api` (`brkraw_viewer.app.controller.layers_api.LayersAPI`) with `list_layers`, `get_image`, `add_overlay`, `set_overlay`, `get_overlay_array` and `remove_overlay`; `get_image` and `get_overlay_array` accept `copy=False` to return a read-only view of the stored array (`docs/dev/hooks.md`).
- `app.call_on_main(fn, timeout)` on `brkraw_viewer.app.controller.viewer.ViewerController` runs a callable on the main (Tk) thread from a worker thread and returns its result.
- Provisional: the ROI API (`set_roi`, `clear_roi`, `roi_timecourse` in `brkraw_viewer.app.controller.viewer`) and the layers API (`brkraw_viewer.app.controller.layers_api`) are provisional and may change until they are tested in real use.

Fixes

- `brkraw_viewer.ui`: Tk variables and `PhotoImage`s are bound to their own Tk root; no implicit root is created, and hook option variables are bound to their window.
- Window icon is loaded from the package assets (`brkraw_viewer/assets`).
- Error messages in `brkraw_viewer.core` (RGB layer, Layer alpha, painter) follow the form `<field>: got ..., expected ...`.
- `brkraw_viewer.app.controller.viewer.ViewerController.call_on_main`: run-or-cancel is decided under the main lock, which fixes an admission race with window close.

Docs

- `docs/user/examples.md`: runnable hook examples for the ROI API and the Layers API (provisional), run as GUI tests; a real-data layers GUI test (`tests/test_realdata_layers_gui.py`) covers the layers API.
- `docs/dev/hooks.md`: ROI timecourse, layers API (provisional) and `call_on_main` entries.
- `docs/STYLE.md`: test file naming, layout, docstring, error style and GUI rules.
- `mkdocs.yml` and `docs/`: `mkdocs build --strict` is clean (all pages are in the nav).

# Release v0.4.2

Date: 2026-02-02
Changes since 0.4.1

- chore: prepare release v0.4.2 (e33682c)
- Track docs/dev in gitignore (a40303b)
- Revamp viewer registry CLI (f5c20e0)
- refactor(ui): comprehensive rearrangement of viewer tab and registry window (ad7b19f)
- fix(ui): apply default sorting on registry window open (fa31212)
- feat(ui): center viewer controls and enforce window minsize (bcda4c4)
- feat(ui): enforce fixed widths for viewer top panel sections (11b6084)
- feat(ui): reduce widget widths for compact layout (741e270)
- feat(ui): reduce orientation section width to 2/3 (30bb30d)
- feat(ui): align space row and fix orientation width (141b987)
- feat(ui): align orientation controls and enforce min width (4fec866)
- feat(ui): refine viewer controls layout (81354ec)
- feat(ui): display 'Disabled' in viewer hook section when unavailable (65b3de2)
- feat(ui): rearrange viewer top panel layout (bb65cc4)
- feat(ui): group viewer orientation controls in a section (0989981)
- chore: ignore dev directory and remove from tracking (33b6770)
- feat(controller): improve parameter search and formatting (f3964d4)
- feat(ui): implement params sorting and fix layout issues (f8573f0)
- feat: add manual release dispatch inputs (16a4604)
- fix: make release workflow robust to multiline messages (5fa4dea)
