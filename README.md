<h1 align="left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brkraw-viewer-logo-dark.svg">
    <img alt="BrkRaw Viewer" src="docs/assets/brkraw-viewer-logo-light.svg" width="410">
  </picture>
</h1>

BrkRaw Viewer is an interactive dataset viewer implemented as a
separate CLI plugin for the `brkraw` command.

The viewer is intentionally maintained outside the BrkRaw core to
enable independent development and community contributions around
user-facing interfaces.

---

## Scope and intent

BrkRaw Viewer is the application plugin responsible for visualization of
Bruker Paravision datasets across the BrkRaw ecosystem. Its default interface
focuses on quick exploration and validation; specialized visualization is
provided by optional Viewer hooks.

The goal is to provide practical, researcher-focused features that are
useful in everyday workflows, such as quick dataset triage, metadata
checks, and lightweight visual QC.

Typical use cases include:

- Browsing studies, scans, and reconstructions
- Verifying scan and reconstruction IDs
- Inspecting acquisition metadata before conversion
- Lightweight visual sanity checks

The Convert tab invokes BrkRaw conversion APIs. The conversion engine and
reproducible workflow logic are owned by the BrkRaw core and its converter
hooks.

---

## Why these features exist

**Viewer**
The Viewer tab makes it easy to confirm the right scan and orientation before
running a larger workflow.

**Registry**
The Registry reduces repeated filesystem navigation. It keeps a list of
datasets (a JSONL file) that you can open again from one window, and you can
add the dataset that is currently open from its `+` menu.

**Extensions/hooks**
Extensions allow modality-specific panels (MRS, BIDS, etc.) to live outside the
core viewer so the default install stays lightweight.

---

## Design goal: shared extensibility

brkraw-viewer keeps the BrkRaw design philosophy: extend the ecosystem
without changing core logic. The viewer uses the same rules/spec/layout
system as the CLI and Python API, and it exposes UI extensions via the
`brkraw.viewer.hook` entry point so new panels can be added with standalone
packages. Viewer hooks can coexist with converter hooks and CLI hooks,
so modality-specific logic can flow from conversion into UI without
patching the viewer itself.

---

## UI direction

The default viewer targets a **tkinter-based** implementation.

This choice is intentional: we want a lightweight tool that can be
used directly on scanner consoles or constrained environments with
minimal dependencies.

More modern GUI frameworks are welcome, but should be developed as
separate CLI extensions to keep the default viewer small and easy to
install.

---

## Viewer hooks

Viewer extensions are implemented as hooks discovered through
`brkraw.viewer.hook`. Each hook can provide a panel, opened from the Extensions
menu in its own window, so feature panels live outside the Viewer host while
staying compatible with BrkRaw rules, specs, and converter hooks. The current
host calls `build_tab` when the panel is opened; see `docs/dev/hooks.md` for the
implemented interface and entry point setup.

Hooks can also read and drive the Viewer tab through the extension API
`viewer_api` (layers, ROIs, view, events, overlays, output helpers,
`get_series` and `repetition_time`, `plots.show` for curves in a plot
window, and an external image mode through `open_external`); see
`docs/dev/viewer-api.md`. An example extension is `brkraw-fmri` (an fMRI tab
with GLM, clusters and averages): `pip install "brkraw-fmri[viewer]"`.
Plugins can also be installed from the viewer; see [Plugin manager](docs/user/plugins.md).

---

## Installation

- **From the index**: `pip install brkraw-viewer`, nothing else to do. On Windows (64-bit Intel/AMD), macOS and
  Linux (x86_64, aarch64) with CPython 3.10 or newer the Rust engine of the 3D view is inside; anywhere else the
  numpy version runs, with the same results.
- **From the source, without Rust**: `pip install .` in a checkout, or pip with a git URL. It runs with numpy.
- **From the source, with Rust**: `python scripts/build_accel.py` in the checkout, then `pip install -e .`. The
  script needs Rust, maturin and Python 3.10 or newer, and says what is missing.
- **Which one runs**: `python -c "from brkraw_viewer.core import render3d; print(render3d.engine())"`
  prints `accel` (Rust) or `numpy`.

Details: [Rust engine and numpy](docs/user/viewer.md#rust-engine-and-numpy).

On Windows, use the installer wizard; see [Install on Windows](docs/install-windows.md).
On macOS, use the `.dmg` installer (Apple silicon and Intel; the app is not
notarized, so macOS asks you to confirm the first open); see
[Install on macOS](docs/install-macos.md).
On [Linux (x86_64)](docs/install-linux.md), use `.run` without administrator rights or install `.deb` or `.rpm` as an administrator.
The installers for all three platforms include the Rust engine.

The viewer needs Python 3.9 or newer and `brkraw` 0.6.2 or newer, below 0.7 (the
`brkraw` 0.6 API; older `brkraw` releases are not supported by this version).

The repository includes a `uv.lock`; `uv sync --locked --extra dev` creates a
development environment and `uv run --locked --extra dev pytest` runs the tests.

---

## Usage

The [Linux launcher](docs/install-linux.md#start) opens a study with `brkraw-viewer /path/to/study`.
For a `.run` installation, add the `bin` directory in your BrkRaw folder (by default `~/.local/share/BrkRaw/bin`)
to your `PATH` to use this short command.

Launch the viewer via the BrkRaw CLI:

    brkraw viewer /path/to/bruker/study

Optional arguments select the initial scan and reconstruction, or an info spec
for the Addons tab:

    brkraw viewer /path/to/bruker/study \
        --scan 3 \
        --reco 1 \
        --info-spec ./my-info-spec.yaml

When no path, scan or reco is given, the environment variables `BRKRAW_PATH`,
`BRKRAW_SCAN_ID` and `BRKRAW_RECO_ID` are used if they are set.

Use an external registry file (instead of `~/.brkraw/config.yaml` registry path):

    brkraw viewer /path/to/bruker/study --registry ./shared-registry.jsonl

Write registry entries directly to an external JSONL file:

    brkraw viewer-registry add /path/to/bruker/study -t ./shared-registry

`brkraw viewer-registry` also accepts `init`, `rm`, `scan` (find datasets under a
folder), `list` and `clear`. The environment variable
`BRKRAW_VIEWER_REGISTRY_PATH` overrides the registry file as well.

The viewer can also open `.zip` or Paravision-exported `.PvDatasets`
archives using `Load` (folder or archive file).

---

## Current features

- Load a study folder, a `.zip` archive or a Paravision-exported `.PvDatasets`
  archive; browse scans and reconstructions in the left list; open the Study
  Info window.
- Viewer tab: three orthogonal views (X-Z, X-Y, Z-Y) with click-to-set position,
  mouse-wheel slicing, `Shift`+wheel zoom (1x to 4x), optional crosshair, PNG
  capture, `Space` selection (`raw`, `scanner`, `subject_ras`) with subject
  type/pose and per-axis flips, frame, slicepack and extra-dimension sliders
  that appear only when the data has them, an RGB mode for three-channel data,
  and a Timecourse panel under the views with the crosshair voxel's timecourse
  for multi-frame data.
- Hook controls in the top bar: an `Apply` switch for the converter hook that
  the rules select for the scan.
- Addons tab: rule, spec and context map selection (installed or from a file)
  for info, metadata and converter hook, with resolved output.
- Params tab: summary of the selected scan and a searchable table of `acqp`,
  `method`, `reco` and `visu_pars` parameters.
- Convert tab: NIfTI export with the BrkRaw layout engine (GUI template, context
  map or config template), a layout key browser, optional JSON/YAML metadata
  sidecar, converter hook options, and an option to reuse the Viewer
  orientation. Work runs in a separate worker process.
- ROI tool: draw temporary ROIs on a view (square), keep several at
  once in an ROI list, and read statistics for the frame series (mean, SD,
  min, max and tSNR) in the Timecourse panel with a mean +/- 1 SEM band and
  CSV export. The panel's Labels tab plots the timecourse of each label of a
  label layer.
- Layers box and label painting: add image and label layers, select and delete
  layers (extensions can also add rgb layers), paint a label layer with a brush
  (undo, erase) and save it as NIfTI.
- Refresh: re-reads the settings and reopens the dataset, so scans added
  later load.
- Outputs: files written from the viewer keep layout sub-folders, as in
  `brkraw convert`.
- External image mode: an extension can show a 3D or 4D array (for example a
  NIfTI) in the Viewer tab (see `docs/dev/viewer-api.md`).
- Registry window: add the current session, a folder or an archive; remove
  entries; open an entry.
- Extensions menu (right of the Hook controls): open a viewer hook found through
  `brkraw.viewer.hook` in its own window.
- Config tab: edit, back up and reset the BrkRaw `config.yaml` in the app.
- Memory notice: before the Viewer tab loads a scan, the viewer estimates the
  size of its `2dseq` from `visu_pars` and asks first when it is larger than
  `viewer.cache.memory_limit_mb` (default `auto`: 16 % of the installed memory, at least 512 MB). See `docs/user/config.md`.

## Known limitations

- The Viewer tab shows one image volume at a time; other images are added as
  layers or as an underlay. The underlay itself is always drawn in gray (inverted on a
  white background); the scan drawn over it can take any colormap.
- The default brightness range is one per frame (1st to 99th percentile of the whole
  frame), the same on every slice; change it in the Layer frame of the Control box.
- When a whole scan has been read, the worker process keeps that one copy so frames
  and timecourses are fast, and frees it when another scan is selected. It keeps the
  loader of every dataset opened earlier until the viewer is closed.
- Extensions open from the Extensions menu, each in its own window, and use
  `viewer_api` to work with the Viewer tab; `viewer_api` is version 1.4 (0.6.1) and may still change (see
  `docs/dev/viewer-api.md`).

---

## Contributing

We welcome contributions related to:

- New viewer hooks that add modality-specific panels or workflows
- Alternative UI implementations delivered as separate CLI extensions
- fMRI/MRS/BIDS-focused visualization or QC helpers built on hooks
- Multi-dataset session management and registry enhancements
- Performance and memory improvements for large datasets

Contributions should prefer designs where new hooks extend the viewer
implicitly through shared BrkRaw abstractions, and where richer UIs are
provided as optional CLI extensions rather than increasing the default
dependency footprint.

If you are interested in contributing, please start a discussion or
open an issue describing your use case and goals.
