# Viewer

The default Viewer tab provides **visual QC and orientation checks** without
committing to a conversion. The Viewer application also hosts specialized
visualization panels supplied by optional extensions.

This fits the brkraw philosophy by keeping the viewer lightweight while leaning
on the same BrkRaw loaders and orientation logic used by the CLI.

## Loading data

Use the Load menu to open:

- Study folders
- Zip archives
- PvDatasets packages
- NIfTI folders and files (see [NIfTI mode](#nifti-mode))

The scan tree on the left controls what is shown in the viewport. Each scan is a row
(the ID is in the tree column) and its reconstructions fold under it as child rows; the
first scan is selected when a dataset opens. The **Protocol** and **Method** columns are
always shown; right-click the list header to switch the optional columns **Frames**,
**Matrix**, **TR** and **Acq. time** on or off. **Frames** is the real frame count, the product of the Shape
dimensions beyond the first three (1 for a 3D shape). The columns fill the width of the list. Column widths and the chosen columns are kept in the viewer
settings. Hover a method to see its full name. Right-click a scan or reco row and choose **Use as
underlay** to use it as the [underlay](#underlay). The Reco column (reco ids) shows which reconstructions a scan has. A scan with one reco opens directly and has no
arrow. A click on a scan, reco or NIfTI file row highlights it at once and shows a busy cursor, then opens it; if you click
several rows quickly, only the last one is opened. Selecting a scan with two or more recos opens its first reco and the reco block opens in place under the scan row at once: a heading row (Reco, Type) across the full width, then one line per reco. The scans below move down and move back when the block closes, and the block scrolls with the tree. The row has an arrow, and clicking the arrow also opens or closes the block.
Click a reco in the block to open it; press Esc or click another row to close the block. Right-click a reco
in the block and choose **Use as underlay** to use it as the underlay. In a folder dataset, a scan without
reconstructed data is listed as a grey row that cannot be opened; its tooltip is "No reconstructed data".
Below the tree, the **Status panel** lists name/value rows for the
shown image (Space, Hook, Zoom, Crosshair, Slicepack, RGB when the data qualifies, Matrix, Frames and TR); a row that
needs attention, for example frames lost while loading, is drawn in a warning colour. The TR row shows the
source of the value in brackets. **Refresh** re-reads
the settings, reopens the current dataset and selects the same scan and
reconstruction again. The **Study Info** button in the top bar opens the study parameters.
The **Hook** controls are in the same top bar (see [Controls](#controls)).

The left panel (the scan list, or the NIfTI file navigator) folds with a strip at its inner edge, as the right panel does; folded, the
views get the room. Open or folded and the width are remembered in the viewer settings. Opening data unfolds it.

For a shared or external registry file, launch with:

`brkraw viewer --registry /path/to/registry.jsonl`

Before it reads a scan, the viewer estimates the size of the data and asks first
when it is larger than `viewer.cache.memory_limit_mb`; see
[Config](config.md#memory-notice).

## Last session and presets

The viewer remembers how it looked. When you close the window it saves the settings below, and the next start applies
them again. It does not reopen a dataset or a file, and layers and ROIs are not saved.

- the window size;
- the layout, the view picked in the single layout and **Direction labels**;
- the left panel and the side panel (folded or open, width), the height of the Layers box, which boxes are folded;
- the Timecourse panel (folded or open, height);
- **Space** and **Flip**, the crosshair and its style, the playback speed (fps);
- colour map, range, opacity and interpolation of the shown scan and of the underlay, with the negative map and its
  range, and the [colour bar](#colour-maps) switch;
- the style that new image layers start with (colour map, range, opacity, interpolation, negative map) and the opacity
  that new label layers start with;
- the 3D choice of the shown scan (mode, opacity curve, glass) and **Fast / Full**;
- the [background](#background) (Black or White).

The 3D [cut-away](#cut-away) and the Hook **Apply** state are not saved. A remembered range is used only when it
overlaps the data, so that no image turns blank.

**Presets** keep the same settings under a name. The **Presets** menu in the top bar has:

- **Save current as...**: asks for a name (1 to 64 letters, digits, blanks or `- _ . ( ) +`, not starting with a dot)
  and asks before it replaces a preset of that name;
- the saved presets: click one to apply it;
- **Delete**: pick a preset to delete (the viewer asks first);
- **Reset to defaults**: back to the settings of a first start; negative maps of image layers are switched off.

The files are in the BrkRaw config folder (`~/.brkraw`, or `BRKRAW_CONFIG_HOME`): `viewer/last_session.json` for the
last session and `viewer/presets/<name>.json`, one file per preset. Copy a preset file to use it on another computer.
A file that cannot be read is ignored, and a setting that names a colour map this computer does not have gets the
default map; both are logged.

While a NIfTI image is part of the view, the saved **Space** and **Flip** are not applied, see [NIfTI mode](#nifti-mode).

## Preview and Full load

Opening a scan shows its **first volume** (frame 0) at once. While only that frame is held, the
Viewer tab shows a **Preview 1/N** badge (N is the frame count) next to a **Full load** button. A scan
with a single frame has no preview and opens as before.

In a preview, every control that needs all frames is off and its tooltip says "needs Full load":

- the **Frame** slider, its entry and its arrows, and the frame-group sliders (**Dim 5**, **Dim 6**, ...);
- on the **Frame** playback axis, **Play**, **Stop**, **fps** and **Save movie**;
- in the **Save movie** dialog, the **Frame** choice of **Axis**.

Playback and **Save movie** on the slice axes (**X**, **Y**, **Z**) work in a preview, and **Save movie** never starts a Full load.
The ROI series, the label plot and tSNR also need every frame and show **Full load needed** (or wait). Drawing an ROI on a
preview is the exception: it starts the Full load by itself and the [ROI timecourse](#roi-timecourse) appears when the load
ends. A scan with a single volume has no preview, so nothing is off.

The badge and the **Full load** button stand on the Frame line, to the left of the **Frame** label. The Frame slider
gets shorter (from 160 down to 70 px) to make room; when even that is not enough, for example in a narrow window or with a
slicepack or extra-dimension slider on the same line, the box moves to its own line below. While a load runs, a progress bar
and **Cancel** take its place. Among the preview controls, only drawing an ROI (see [ROI timecourse](#roi-timecourse))
starts a Full load by itself; **Play** and **Save movie** do not. A converter hook without a preview is the other automatic
case, described below.

Press **Full load**, or right-click a scan row in the scan tree and choose **Full load** (the scan is
opened first when it is not the shown one). A progress bar and a **Cancel** button replace the Full load
button while it runs, and the status line shows the percentage. Cancel stops at the next block; the scan
stays in preview and no partial file is left. When the load ends the badge goes away and the features
above work on the whole series. If a hook reconstruction would pass the memory limits, the viewer asks
before it goes on; answering no leaves the scan in preview.

**Reopening.** When the cache holds a valid entry for the scan (same source file size and time, same
shape and, for a hook, the same hook name, version and options), opening the scan shows it fully loaded
at once, without the preview.

**Where the data lives.**

- A scan in a plain folder: the `2dseq` file is memory-mapped in place. Nothing is copied and no
  space is used in the cache.
- A scan from a zip archive or a `.PvDatasets` package, a copy from a network file system, and
  converter hook results: stored under `<cache>/viewer/scans`. The folder is bounded by
  `viewer.cache.max_gb` (default 20 GB, `0` = no bound); the least recently used entries are removed first
  when a new one would pass the bound. See [Config](config.md#viewer-settings).

**Converter hooks.** A hook that declares `frame_range` opens with a preview (frames 0:1) and
reconstructs the whole series on Full load. Any other hook has no preview: the viewer starts the
whole reconstruction at once as a cancellable Full load and shows the notice "This hook has no
preview: the whole series is reconstructed"; the first frame appears when it ends.

**Scans without a preview.** Only a plain scan with a 4D shape, frames on the last axis and more than
one frame is served by the cache. A scan with several slice packs, frames not on the last axis, a
truncated `2dseq` (fewer complete frames than the header says), complex data or no raw layout keeps the
earlier behaviour: it is read in full when opened, and Full load is not offered for it.

### Displayed values

The viewer shows **slope/offset-scaled** values, per frame where Bruker gives per-frame values, and
the same values in preview and after Full load. Earlier versions showed the stored `2dseq` integers, so
intensities, the brightness range and ROI statistics of a scan can differ from those versions.

## Layouts

Four small icon toggles at the right end of the slice-slider row switch the layout. The choice is kept in
the viewer settings (`viewer.ui.viewport`) and restored at the next start; a layout saved earlier is kept.

Icons, in this order: **1x3** (default), **2x2**, **single**, **mosaic**. In the single layout the view picker **Y Z X 3D**
stands beside the icons and shows the chosen view alone.

- **1x3** (default): the three orthogonal slice views in one row, with no 3D cell. It leaves the most room for the views when the
  [Timecourse panel](#roi-timecourse) is open. Turning 3D on for a layer in 1x3 switches to 2x2, which has the 3D cell; single and
  mosaic stay as they are.
- **2x2**: the three orthogonal slice views and the [3D view](#3d-view) in the fourth cell. The
  cell shows a hint ("3D view") until a layer is drawn in 3D.
- **Single**: one view fills the area. Click **Y**, **Z**, **X** or **3D** in the view picker beside the layout icons
  to pick it; only that view's slider stays in the row.
- **Mosaic**: a grid of slices of one orientation (see [Mosaic](#mosaic)).

Resizing the window keeps the views square-ish and the crosshair in sync across views. Every change of view (another layout,
another single view, a resized window) fits the image to the width or height of its pane; zoom 1x is that fit.

![The 1x3 layout: the three slice views in one row](img/layout-1x3.png)

*Figure: the 1x3 layout (default), the three slice views in one row.*

![The 2x2 layout: three orthogonal slice views and the 3D view](img/layout-2x2.png)

*Figure: the 2x2 layout with the 3D view in the fourth cell. The direction labels (x+, x-, y+, y-, z+, z-, scanner space) sit at the edges of each view; the four layout icons are at the right end of the slider row.*

![The single layout showing one view](img/layout-single.png)

*Figure: the single layout showing the Z view; the view picker Y Z X 3D stands beside the layout icons.*

## Mosaic

In the mosaic layout the slider row shows **Orientation** (Axial, Coronal, Sagittal), **Start**, **Step** and
**Columns** instead of the three sliders; leaving mosaic restores them.

- The tiles stand edge to edge, without lines or gaps; unused cells are black. Tiles draw the same layers, colormaps and opacity as
  the slice views.
- The crosshair is drawn only on the tile of the selected slice.
- **Click** a tile to move the crosshair to that slice. The drawing tools (ROI, brush, eraser, fill, lasso) work directly on a
  tile, and a stroke stays on its slice.
- **Wheel**: the plain wheel moves the selected slice; **Shift** + wheel zooms all tiles together.
- One screenshot button at the top right of the mosaic saves the whole mosaic as one PNG picture: all tiles with their layers,
  edge to edge without gaps, as drawn on the screen.
- A movie of the mosaic shows the crosshair on the selected slice only.
- The defaults come from the volume size: Start 0, a Step that gives at most about 20 tiles, and a Columns
  value near the square root of the tile count (at most 12). Values are clamped to the volume (Start 0 to
  n-1, Step 1 to n). At most 64 tiles are drawn; move Start to see the rest.
- Start, Step and Columns you change are kept when you open another volume; a new orientation starts from
  the defaults again.

![The mosaic layout, a grid of axial slices](img/mosaic.png)

*Figure: the mosaic layout with Orientation, Start, Step and Columns in the slider row. The tiles carry their slice numbers, unused cells at the end are black, and the screenshot button is at the top right of the mosaic.*

## 3D view

The 3D view is the fourth cell of the 2x2 layout, or the **3D** choice in the single layout. It needs no extra
dependency: it is rendered with numpy.

![3D view as a maximum intensity projection](img/3d-mip.png)

*Figure: the 3D view as a maximum intensity projection.*

![3D view as a composite rendering](img/3d-composite.png)

*Figure: the 3D view as a composite rendering.*

### Faster 3D (optional)

With `brkraw-viewer[accel]` installed, the viewer renders the 3D view with a Rust kernel. Full-quality renders are about 6x to
11x faster on 8 threads (a 128^3 volume drops from about 0.7 s to under 0.1 s); fast quality gains less. If the
accelerator is not installed, the numpy path is used with identical output. Set `BRKRAW_VIEWER_3D=numpy` to
force numpy. The accelerator is the Rust engine: install it with `pip install "brkraw-viewer[accel]"`. The
[Windows](../install-windows.md) and [macOS](../install-macos.md) installers include it.

Mouse (in the 3D view only):

- **Left-drag** rotates; **right-drag** or **Shift + left-drag** pans; the **wheel** zooms.
- **Double-click** resets the view.

Corner icons: **Reset** (reset view), **Fast / Full** (quality), **PNG** (snapshot) and a **...** menu with
the **Glass brain** preset. While you drag, a reduced-resolution image is drawn; the full image follows on
release (in Fast quality only the reduced path is used). Rendering runs off the Tk thread, and a newer
request cancels an older one.

Per-layer options: in the Layer frame of the selected layer, the **3D** row under Opacity chooses how the
layer is drawn. All layers drawn in 3D are rendered together in depth order, so a map inside a glass mask
shows or hides correctly from every angle. A layer drawn in 3D shows a small cube mark after its name in the
Layers list.

| Layer kind | Choices |
| --- | --- |
| Image | Off, **MIP** (maximum intensity), **Composite** (front-to-back alpha compositing) |
| Mask | Off, **Surface** (shaded) |
| Atlas / label | Off, **Surfaces** (one per label, in the label colours) plus a **Labels...** checklist with All / None and search |

- **Composite** adds an opacity curve to the Range histogram: drag control points, double-click to add one,
  right-click to remove one. Values outside the bands are fully transparent. The preset menu offers
  **Linear**, **Tissue** and **Bright structures**.
- **Glass** style (low opacity, edge emphasis) is available for mask and atlas surfaces; the **Glass brain**
  preset in the corner menu applies it.
- Global 3D settings are in the Config tab under **Viewer > 3D view**: ray step (`viewer.view3d.step`),
  ambient light (`viewer.view3d.ambient`) and background (`viewer.view3d.background`: black, gray, white). The
  configured background applies while the Control box [background](#background) is Black; White there wins.

### Turn on 3D

While no layer is drawn in 3D, the 3D pane shows a **Turn on 3D** button. It switches 3D on for the first layer that
can be drawn in 3D (visible layers first, from the shown scan up; a hidden layer is made visible). The **3D** row of
the Layers box still chooses the mode of each layer.

### Cut-away

The **Cut** icon of the 3D view opens a panel at the bottom of the view:

- **X**, **Y** and **Z**: a range slider per axis; only the part inside the range is drawn. A reduced image is drawn
  while you drag.
- **Brain mask**: hides what lies outside a rough brain mask, made from the shown scan (a brightness threshold, the
  largest connected part, holes filled). It is a viewing aid, not a segmentation.
- **Reset cut**: the full volume again, mask off.

Click **Cut** again to close the panel. The cut applies to the 3D view only and is not saved.

For developers: the engine is `brkraw_viewer.core.render3d` (no Tk) behind one small interface, so the
accelerator can be added later with numpy staying the fallback.

## Views

The Viewer tab shows three orthogonal views of the volume: X-Z, X-Y and Z-Y (see [Layouts](#layouts) for the
other arrangements).

- **Click** a view to move the X/Y/Z position (the crosshair).
- **Mouse wheel** over a view steps through the slices of that view.
- **Shift + mouse wheel** zooms, and moves the position to the voxel under the pointer.
- The **X, Y, Z** boxes and sliders set the position directly.
- **Frame** appears when the data has more than one frame, **Slicepack** when the
  scan has more than one slicepack, and **Dim 5, Dim 6, ...** for data with more
  than four dimensions.
- The camera button at the lower right of a view offers to save that view as a
  PNG file in the Convert tab's output folder (the current working folder until
  you set one), with the scan layout name plus the position and plane in the file
  name.

The views are scaled for display between the 1st and 99th percentile of the whole
frame (from at most one million evenly spaced voxels), computed once when the frame is
loaded. All three views and every slice of a frame use the same brightness range, so
moving to another slice does not change how bright a value looks. To change the range
select the base (scan) row in the [Layers box](#layers-box) and use its **Layer** frame: the
**Range** histogram with two handles, the **Min** / **Max** entries, the presets (Auto 1-99 %, 0.5-99.5 %
and Full range) and the **Auto** button. The range is kept when you change slice or frame and is reset
when you select another scan. PNG capture uses the current range. There is no separate Window bar.

## Controls

- **Space**: raw, scanner, or subject RAS. While a NIfTI image is part of the view the choice is
  fixed to subject RAS (see [NIfTI mode](#nifti-mode)).
- **Subject type / pose**: manual orientation selection, available when viewing
  subject RAS; **RESET** returns to the values taken from the scan
- **Direction labels**: a checkbox in the Control box, below the crosshair settings, that writes the direction at the four edges of every slice view. In
  subject RAS the labels are **L R**, **A P** and **S I**; in the scanner space and in the raw space they are **x+ x- y+ y- z+ z-**
  (the raw space has no L/R/A/P/S/I names, so its labels name the x, y and z axes of the drawn grid). Each label follows the
  grid that is drawn (its affine), so a flipped or rotated scan shows the labels at the right edges. A small background keeps the
  crosshair from running through a label. The choice is kept in the viewer settings.
- **Flip**: per-axis visual flip for quick inspection; **RESET** on the same row returns the orientation to
  the values taken from the scan
- **Crosshair**: toggle the crosshair; its colour, line style (solid, dashed or dotted), width (1 to 3) and **Gap** are set beside it.
  Gap is greyed out while Crosshair is off
- **RGB**: show data whose fourth axis has three channels as colour; the indicator is on only for data the
  scan declares as colour, and it is off for other data
- **Zoom**: scale the view from 1x to 4x
- **Background**: Black or White, see [Background](#background).
- **Value**: the value at the crosshair is listed in the [Layers box](#layers-box). For multi-frame data the time series
  of the crosshair voxel is the **Voxel** tab of the [Timecourse panel](#roi-timecourse); clicking the plot moves to that frame.
- **Slider arrows**: every index slider (X, Y, Z, Frame and the extra-dimension sliders of 5-D data) has a left and a right arrow button.
  A click steps one index; holding the button repeats until you release it or the end of the range is reached (no wrap). The
  arrows are disabled while the slider has one value.
- **Play**, **Stop** and **Save movie** buttons (with the fps and axis fields): next to the Frame slider's arrows. See [Playback and movie export](#playback-and-movie-export).
- **Extensions** (top bar, right of the Hook controls): a menu that lists the installed viewer extensions. Picking one opens it in its own
  window on top of the viewer; every extension has its own window, and picking one that is already open raises its window. The viewer has no
  separate tab for extensions. See [Extensions](#extensions).
- **Hook** (top bar, next to Study Date and Study Info): shows the name of the converter hook the rules select for the
  scan; **Apply** is a play-icon toggle button (tooltip "Apply hook") between the name and the gear; when on, it displays the data as that hook returns it. It starts
  off for every scan you open; set [`viewer.hook.auto_apply`](config.md#viewer-settings) to `true` to have it on when the scan has a usable hook. The
  gear button opens a menu with **Hook options...** (edits the hook
  options; disabled when the scan has no hook) and **Install hooks...** (opens the Plugin manager on hook
  packages). This is the converter hook of the scan, not a viewer extension. The apply state and the options are
  one state shared with the Convert tab (kept once per scan and hook): **Apply** in either tab
  changes them for both, and an open Hook Options window in the other tab shows the new
  values. If the options window cannot open (the scan has no hook, the hook cannot be
  loaded, or it has no options), a message says which.
  The Hook is a slot of its own, separated from Study Date, with a fixed width kept for a later hook list; a long hook
  name ends in an ellipsis and the full name is shown as a tooltip.

The control boxes (Control, Orientation, ROI tool, Segment tool, Layers) are framed cards in a side panel on the
right of the views. Click a box title to fold or unfold it (Control, ROI tool and Layers start
open; Orientation and Segment tool start folded), and click the narrow handle at the panel's left edge
to fold the whole panel into a thin strip so the views take the full width. At the start the panel is as wide as its contents need, so no horizontal scroll bar shows when the window has room; the bar appears only when you drag the panel narrower (that width is remembered) or the window is small. The panel's width is yours to set: drag the vertical sash between the views and the panel (double-click it to reset the width to the default); the width is remembered in the viewer settings for the next start. A second, horizontal sash separates the scrolling tools area (top) from the Layers box (bottom); drag it to give Layers more or less height. When the boxes are taller
than the window, the panel scrolls with the mouse wheel. Which boxes are folded is remembered for the next start (see [Last session and presets](#last-session-and-presets)).

The **Control** box is the first box of the panel, above Orientation. Its lines are:

- **Crosshair**: the on/off toggle with colour, line style, width and Gap.
- **Direction labels** (and **RGB** for RGB data).
- **Zoom**, with its number at the right end.
- **Background**: **Black** or **White**.

At the first start the window opens at about 1350 px (later at its last size), and its minimum width is the side panel plus a minimum view width. The window never opens larger than the usable screen area
(taskbar, menu bar and dock excluded) and is placed fully inside it; on a smaller screen the
views shrink first, and the status bar at the bottom of the window stays visible. On Linux (X11) with a tall default font (for
example DejaVu Sans 10) the panel uses a compact layout, so boxes are not cut and the slider arrows stay visible.

The status line under the views shows space, hook, zoom and slicepack (the same values as the Status panel).
Tabs can be detached into their own window and re-attached from the right-click menu on
the tab title. The icon at the right of the main status bar opens the [Log window](#log-window).

## Background

**Background: Black | White** in the Control box switches the slice views, the mosaic and the 3D view at once; PNG
pictures and movies use the same background. On White, the area outside the data is white, the texts are dark, and a
light crosshair colour is drawn dark. A grey image for which you did not pick a colour map is drawn with `gray_r`
(dark on light) and turns back to `gray` on Black; a colour map you picked stays, also when it is `gray`. The choice is
part of the [last session and of presets](#last-session-and-presets).

## ROI tool box

The [ROI timecourse screenshot](#roi-timecourse) shows the ROI tool box (top right of the side panel) with two ROIs in its list.

The **ROI tool** box sits in the side panel below **Orientation**. Its tools are icon toggle buttons
that decide what the mouse does on the three views; exactly one tool owns the mouse at a time. The same group
holds the paint tools of the [Segment tool](#label-painting) box, so exactly one of crosshair, ROI, brush, eraser,
fill and lasso is pressed.

- **Crosshair** (default): a click moves the crosshair, as before.
- **ROI**: the one ROI tool, a square. The button carries the word ROI and stays pressed while the tool is on. While it is on, a drag on any slice view draws (or redraws) the selected ROI; the first drag
  draws ROI1. A drag with a ROI selected redraws that ROI; with no ROI selected (the Voxel tab) a drag adds a new ROI and never
  overwrites one. The toggle stays on until you press it again, choose another tool or press **Esc**. There is no circle tool and no
  Shape row. See [ROI timecourse](#roi-timecourse).
- **+ Add ROI**: adds the next ROI (ROI2, ROI3, ...) and selects it; the next drag draws it.
- **±1 slice** (checkbox right of **+ Add ROI**, in the same row): off by default. When on, an ROI also covers the slice before and after the drawn one,
  three slices in all (fewer at the edge of the volume). It follows the selected ROI and changes it at once; with no ROI
  selected it sets the thickness of the next drawing. The choice is remembered. The voxel count, the statistics, the timecourse and
  the CSV cover all slices of the ROI; the CSV names them in its `# slices:` line.
- **Delete ROI** (right end of the row) removes the selected ROI. There is no Plot button: selecting an ROI row or its tab shows its
  timecourse (the Voxel tab shows the crosshair voxel). Below the row the ROI list names every ROI with its shape, voxel count and the whole **Mean** value (not cut to a few digits).
- **Brush**, **Eraser**, **Fill**, **Lasso** (Segment tool box): paint tools; the left button paints and the right button erases voxels of the
  selected label layer (on macOS, where the right button is Button-2, that button erases). See
  [Label painting](#label-painting). Pressing a paint tool when there is no editable label layer makes a new one.

Switching to another tool ends the stroke in progress or drops a drag in progress.

## Layers box

The **Layers** box sits in the side panel, below the tools area. It lists the layers in draw order:
the top row is drawn last (on top) and the base layer, the shown scan, is the last row, marked
"(base)". In the side panel, the Layers row and the paint and ROI tools are icon buttons with tooltips, and the panel opens at a compact default width. Each row has the visibility box in its own column (narrow, first) and the name in a separate Name column: click the box to show or hide the layer, click the name to select the row. The row also has the
kind (image, label or rgb) and a **Value** column.

- **Value** shows the value of each layer at the crosshair, read from that layer's own grid. The underlay
  is the bottom row (see [Underlay](#underlay)) with its value as well; clicking its check box hides or shows the underlay.
  The check box of the base (scan) row is disabled: the base image is always drawn.
- One row of icon buttons sits under the list: the **+** menu, **Up**, **Down** and **Delete**
  (minus). Hover a button for its tooltip. The **+** menu offers **New label layer**, **Underlay** (a scan/reco of the
  open dataset or a NIfTI file) and **Image layer** (a scan/reco of the open dataset or a NIfTI file).

![The Layers box listing the base layer and the underlay](img/layers-box.png)

*Figure: the Layers box.*
- Selecting an editable label layer makes it the layer the paint tool acts on, so **Drawing** is
  enabled in the ROI tool box. Selecting any other row (an image, rgb or read-only label layer, or
  the base) clears that target and **Drawing** is disabled.
- **New label layer** (in the + menu) adds an empty editable label layer ("Label 1", "Label 2", ...) on the shown
  scan's grid and selects it. It needs a loaded scan.
- **Up** and **Down** change the draw order of the selected layer by one step. They are disabled
  for the base layer and at the ends of the list.
- **Delete** removes the selected layer; a label layer with unsaved paint edits asks first. The
  base layer cannot be deleted.
- The style of the selected row is set in the **Layer** frame under the list (titled `Layer: <name>`). It is one
  style for the base scan, the underlay and image layers: colormap, display range and opacity.
  - **Colormap**: a drop-down of the built-in maps with a preview strip below it. For a label layer the frame shows the
    colour source instead and **Load table...** reads a colour look-up table (ITK-SNAP `.txt`, FreeSurfer ColorLUT,
    BIDS `dseg.tsv`, 3D Slicer `.ctbl`, or the viewer's `.json`); see [Label painting](#label-painting).
  - **Volume** / **Scan** (beside the Range label): what the Range histogram and its span come from. **Volume** (the default)
    is the shown volume; **Scan** is all frames of the scan, computed once and then kept ("computing..." shows while it runs).
    The window you set is kept. In a preview **Scan** is off (its tooltip says "needs Full load"); it is also off for a layer
    or underlay of which only the first volume is loaded.
  - **Range**: a histogram of the layer's values with two draggable handles, **Min** / **Max** entries, a preset
    drop-down (Auto 1-99 %, 0.5-99.5 %, Full range) and **Auto**, which keeps the automatic window. A **Min** that is not below
    **Max**, or text that is not a number, shows a message and changes nothing.
  - **Opacity**: a slider for the selected row (any kind except an rgb base), with a value field you can type in; the field is
    greyed out while no layer is selected. For the underlay row it is
    labelled **Scan opacity** (see [Underlay](#underlay)).
  - **Source**: for the underlay row, a drop-down to choose another scan/reco or **none**.
  The controls are disabled for rgb layers. They also act on the base (scan) row.

The list follows layers added or removed in the GUI, through the
[Python layers API](../dev/hooks.md) (provisional) and on a scan reload.

## Colour maps

The **Colormap** card in the **Layer** frame sets the maps of an image row: the shown scan or an image layer. It is
open at first; the **Card** button beside the **Colormap** drop-down folds and opens it. Label, RGB and underlay rows
have no card. While an underlay is shown, the card of the base row acts on the shown scan drawn over it.

- **Positive**: the colour map, with its range in **Low** and **High**.
- **Negative**: tick it to draw negative values with a second map. Values at or above the positive **Low** take the
  positive map. Values at or below minus the negative **Low** take the negative map. Everything between is transparent.
- The negative **Low** and **High** are magnitudes (0 or more): with Low 2 and High 8, the values -2 to -8 run through
  the map. With **Negative** on, the positive **Low** is 0 or more too.
- **Copy range + to -** and **- to +** copy one range to the other side.
- The strip below shows the result; the checkered part is transparent.
- **Colour bar on the main window**: shows a colour bar with ticks right of the views, for the selected layer (the
  shown scan when no row is selected).

Press Return or leave a field to apply a typed range. When you switch **Negative** on for the first time, both sides
start with the same range, with Low above 0.

With **Negative** off, one map covers Low to High. In an added image layer, values below zero are not drawn while Low
is 0 or above. The shown scan keeps all its values.

The 3D view draws both sides too. The built-in maps include `reds-w`, `blues-w`, `greens-w`, `grays-w`, `purples-w`
and `hot-w`, which start at white, and `cool`, `spring`, `summer`, `autumn`, `winter`, `copper` and `bone`.

### Colour map editor

**Edit colour maps...** on the card opens the colour map editor. It saves a new map; it does not change a built-in one.

1. **Start from**: the map to copy. **Name**: the name of your map (1 to 64 letters, digits, blanks or
   `- _ . ( ) +`, not starting with a dot, not ending in `.pair`, and not the name of a built-in map).
2. **Stops**: each stop has a position from 0 (Low) to 1 (High) and a colour (click the colour square to change it).
   **+ Add stop**, **Remove** and **Reverse** edit the list; a map has 2 to 32 stops.
3. **At Low**: **Map colour** (the colour of the map), **White** or **Transparent**.
4. **Steps**: **Smooth**, or **Steps** with a number from 2 to 64 for that many equal bands of one colour each.
5. **Save** saves the map under **Name**. **Save as pair...** saves two maps, `<name>-pos` (the map in the window) and
   `<name>-neg` (made from the map you choose under **Negative side from**), for the two sides of a signed layer. A
   built-in map chosen for the negative side takes the **At Low** and **Steps** of the window.

The editor asks before it replaces a saved map. Saved maps are listed after the built-in maps in the **Colormap**
drop-down and in the card; pick the map there to use it. They are kept in the BrkRaw config folder under
`viewer/colormaps/`, one `<name>.json` file per map (a pair adds `<name>.pair.json`). Copy a file to use the map on
another computer; the viewer reads the folder at start.

## Underlay

An underlay shows another image as the background, for example an anatomical scan below a functional one.
Choose it from the **+** menu of the **Layers** box (**Underlay**, then a scan/reco of the dataset or **NIfTI file...**),
from the **Source** drop-down of the underlay row, or with **Use as underlay** on a row of the scan tree or the NIfTI file navigator. The underlay is one row at the bottom of the
layer list with its value at the crosshair; its check box hides or shows it, and there is no separate dialog or Window bar.

- Each image is drawn at its own resolution.
- The shown scan is drawn over the underlay as a coloured overlay; set its colormap and opacity in the Layer frame of the
  base row. On the underlay row, the opacity slider is labelled **Scan opacity**: it is the opacity of the shown scan
  drawn over the underlay, so 0 shows only the underlay.
- Values stay on the shown scan: the crosshair value, timecourse, ROI statistics and extension calls do not use the underlay.
- A warning shows when the two images do not overlap.
- Limits: painting and extension overlays are off while an underlay is shown, and a scan that is not 3D cannot be used as underlay.

Extensions can set it through `viewer_api.set_underlay`; see [Viewer API](../dev/viewer-api.md).

## NIfTI mode

The Load menu has **Folder (NIfTI)...** and **File (NIfTI: .nii, .nii.gz)...**. The viewer then shows NIfTI files
instead of a Bruker dataset (an open dataset is closed first).

- A folder opens a **file navigator** in place of the scan tree: a tree of the NIfTI files in the folder and its
  subfolders with the columns **Name** and **Dims**, read from the headers only, and the Status panel below it.
  Right-click the list header to switch the optional columns **Frames** (on by default), **Voxel** and **TR** on or off;
  the chosen columns and their widths are kept.
  Opening a single file opens its folder with that file selected and shown.
- Selecting a file shows it as the image. Right-click a file for **Open**, **Add as image layer**, **Add as label layer**
  and **Use as underlay**. The **+** menu of the Layers box also takes **NIfTI file...** as image layer or underlay.
- Alignment is in world space (RAS, mm): a NIfTI is placed by its own affine (the sform when its code is above 0, else the qform) and a Bruker
  scan by its subject RAS affine. Each image is read at the world position of the crosshair; nothing is resampled and the values do not change.
- While a NIfTI is part of the view the **Space** choice is fixed to subject RAS (the radio buttons for raw and scanner are
  disabled, with a tooltip saying so); a scan shown at the time is reloaded in subject RAS.
- A NIfTI file locks **Space** only. The session and presets then leave **Space** and **Flip** alone: a preset does
  not change them, and closing the viewer keeps the values saved earlier.
- When a NIfTI file is opened, the view settings stay as they are (background, layout, panels, crosshair, colour map,
  negative map, opacity). The range starts at Auto for the new image; a range restored from the last session is applied
  to the first image shown, when it overlaps the data. Layers and ROIs of the image shown before are not kept.
- A label NIfTI with a `*_dseg.nii.gz` name takes its names and colours from the `dseg.tsv` beside it, otherwise from the viewer's label sidecar.
  A warning shows when an added image and the scan do not overlap in world space.
- The status rows describe the NIfTI (dimensions, frames) instead of the scan.

The ROI list keeps its column headings when it holds no ROIs. An empty ROI list and an empty Segment table keep a white body with the hint shown inside it.

## ROI timecourse

The **Timecourse** panel sits directly under the views of the Viewer tab, in a resizable split (drag the sash between them). A strip over
its whole width at its top edge folds and unfolds it, like the handle of the right side panel; folded, only the strip stays and the views
take the height. It is folded until the first ROI is drawn and then unfolds by itself. It replaces the
per-ROI plot windows of earlier versions: there is no popup for an ROI any more.

Tabs at the top of the panel (real tabs; the ROI colour and the close mark are inside the tab):

- **Voxel**: the timecourse of the voxel under the crosshair.
- **ROI1, ROI2, ...**: one tab per ROI, with the ROI colour in the tab and a close mark (**x**) in the same tab that deletes that ROI. Closing a tab falls back to the Voxel tab. With many ROIs, when the tabs do not fit, a button at the right end of the strip shows how many are hidden and opens a list of all of them; the mouse wheel over the strip steps through the tabs.
- **Labels**: the mean timecourse of each label, see [Labels tab](#labels-tab). It stands after **Voxel** while there
  is a label layer.
- **+** (the last tab): adds the next ROI, the same as **+ Add ROI** in the ROI tool box.

Drawing an ROI:

1. Press the **ROI** toggle in the [ROI tool box](#roi-tool-box). While it is on, clicking a view does not move the crosshair.
2. Press in a view and drag: a square is drawn between the two corners of the drag.
3. Release the button: the ROI is set on the slice shown in that view and its tab shows the mean of the voxels inside it for each frame.
   The plot shows the mean and a shaded band of the standard error ("mean ± SEM" stands at the lower right of the plot while the band is
   drawn) and a marker for lost frames. The plot takes the whole height of the panel. One column at its right holds the statistics as
   a table (voxel count n, temporal mean and SD, min and max of the mean, tSNR; the names have tooltips), the **Y axis** choice
   (**Auto**, or **Manual** with min and max: Return or leaving the field applies it; there is no Apply button) and **Export CSV**.
   In a low panel the table uses two pairs of columns; what does not fit is in its tooltip. The Y labels no longer overlap and the frame axis shows whole frames only.
   The status line then says how many voxels the ROI has (for example "ROI2 drawn: 77 voxels in 1 slice.").
   For 3D data (no frames) the tab shows the statistics read-out instead of a line.
4. Drag again: the drag redraws the selected ROI (ROI1 at first) and the panel updates at once. With no ROI selected (the Voxel
   tab) a drag adds a new ROI instead. To draw another ROI press **+** (or **+ Add ROI**), then drag.
   With **±1 slice** on, the ROI covers three slices and its numbers and CSV count all of them.
5. **Esc** returns to the crosshair tool.

**Export CSV** in the column writes the shown timecourse as CSV, and the capture button saves the plot as PNG. Clicking the plot moves to that frame.

Limits: ROIs are squares drawn on one slice of one view (three slices with **±1 slice** on) and are never saved. Values that are not finite are left out of the mean.
Python access is described under [Viewer hooks](../dev/hooks.md) (provisional). The plot windows of
extensions (`viewer_api`) are separate windows.

### Labels tab

The **Labels** tab shows the label layer selected for painting; otherwise the one shown last, or the top label layer.
**Plot** in the Segment tool box unfolds the panel and selects the tab.

- Left: one row per label with a checkbox, its colour and its voxel count. Unticking hides it from the plot, the table
  and the export; the labels on the image are not changed.
- Middle: **Overlay** (all labels in one plot) or **Stack** (one plot per label), the y axis control and the plot with
  a band of mean +/- 1 SEM.
- Right: a table (label, n, mean, SD, tSNR) and **Export CSV** of the ticked labels.

Data with a single volume show the table only. In a [preview](#preview-and-full-load) the tab shows
**Full load needed**.

![The Timecourse panel under the views, showing the mean of ROI1 with its statistics and Export CSV beside the plot](img/roi-timecourse.png)

*Figure: the Timecourse panel with the ROI1 tab (strip at the top edge, tabs below it). The plot is tall; the statistics table (Voxels, Mean, SD, Min, Max, tSNR), the Y axis choice and Export CSV form one column at its right, and "mean ± SEM" stands at the lower right of the plot. The ROI tool box at the top right has the ROI button, the ±1 slice checkbox and the ROI list with the whole mean value; the status line says how many voxels in how many slices ("77 voxels in 1 slice").*

![The Timecourse panel with ROI1 and ROI2 tabs after the second ROI was added](img/roi-timecourse-add-roi.png)

*Figure: after **+ Add ROI** and a second drag, the panel has a tab per ROI, each with its colour and close mark, and the status line reports the voxel count.*

![The Viewer tab with the Timecourse panel folded to one strip under the views](img/viewer-timecourse-folded.png)

*Figure: the panel folded: only the thin strip over the full width is left and the views take the height.*

## Playback and movie export

The **Play**, **Stop** and **Save movie** buttons, with the fps and axis fields, live next to the Frame slider's arrows. Playback steps one axis, chosen with the axis box next to the fps field:
**Frame** (default), **X**, **Y** or **Z**. It runs at the chosen fps (1 to 60, default 10), wraps at the end of the range, and does
nothing while the chosen axis has only one value. In a [preview](#preview-and-full-load), **Play**, **Stop**, **fps** and
**Save movie** are off on the **Frame** axis (tooltip "needs Full load"); pick X, Y or Z, or run a Full load.

**Play** turns into **Pause** while it runs; both react to every click. Pause stops where the slider is and Play goes on from there. **Stop** (right of Play) ends the playback and goes back to the index where it began. Picking another axis, moving the played slider by hand or opening another scan ends the playback where it is.

The save button opens the **Save movie** dialog with these fields:

- **View**: the view to render.
- **Axis**: Frame, X, Y or Z. The range and fps apply to that axis.
- **Range**: first and last index on the axis.
- **fps**: 1 to 60.
- **Format**: APNG (lossless, default) or GIF. GIF keeps up to 256 colours and the dialog warns when it reduces them. There is no MP4.
- **Scale**: whole-number enlargement. Frames are rendered at the data's native pixel grid and enlarged by whole-pixel replication only;
  there is no interpolation and the smooth display option does not apply.

**Save...** asks for a file name and exports with progress; **Cancel** stops it.

![The Save movie dialog with View, Axis, Range, fps, Format and Scale](img/save-movie-dialog.png)

*Figure: the Save movie dialog.*

In a preview (only frame 0 held) the dialog leaves **Frame** out of the **Axis** list (tooltip "needs Full load"), and movies on
X, Y and Z can be saved. **Save movie** never starts a Full load: press **Full load** first for a Frame movie.

## Extensions

The **Extensions** menu in the top bar, right of the Hook controls, lists the installed viewer extensions. Picking one opens it in
its own window; picking an extension whose window is open raises that window. Disabled entries are greyed out in the menu.
Install or remove extensions with the [Plugin manager](plugins.md). Extension authors: see [Viewer API](../dev/viewer-api.md).

![The Extensions menu open, with Install extensions... and Reload](img/extensions-menu.png)

*Figure: the Extensions menu; with no extension installed it shows "No extensions installed", Install extensions... and Reload.*

Screenshots on this page use the BOLD-EPI scan of PV5.1 data from
[BrkRaw/brkraw-dataset](https://github.com/BrkRaw/brkraw-dataset), CC BY 4.0, UNC CAMRI.

## Label painting

The **Segment tool** box of the side panel paints voxels of a label layer in the three views. It holds the tool
buttons **Brush**, **Eraser**, **Fill** and **Lasso** (and **Undo** on the same row), the **Brush** shape (disc or square) with the
**Colour** button, the **Size** slider and entry (1 to 99 voxels), the switches **3D brush** and **Threshold**, the label index table
with its buttons (**Add**, **Remove**, **Rename**), **Plot**, **Save label...** and **Import labels...**.
The brush options (shape, size, 3D brush, threshold and its range) are saved in the viewer settings (`viewer.ui.paint`) and restored at the next start.
The tools share the one mouse-tool group with the ROI tool box: pressing one releases the others.

1. Press a paint tool. When no editable label layer is selected, a new one is made ("Label 1", "Label 2", ...) on the
   shown scan's grid (it needs a loaded scan); **New label layer** in the + menu of the Layers box does the same.
2. While a paint tool is on, clicking a view does not move the crosshair. Press in a view and drag: the left button
   writes the selected label and the right button writes 0.
   Points outside the volume are ignored.
   - **Brush**: a disc (or square) of the set size in the slice shown in that view; with **3D brush** a ball (or cube) of voxels.
   - **Eraser**: writes 0.
   - **Fill**: 2D flood fill at the clicked voxel, in one undo step (the right button fills with 0).
   - **Lasso**: click points to draw a polygon outline and double-click to close it; the inside of the outline on that view's plane is filled.
   - **Threshold**: with the switch on, painting changes only voxels whose value of the source image lies between **Low** and **High**
     (inclusive); **Pick** copies the source's value at the crosshair into Low and High, and the source drop-down names the image
     the values come from (the scan or an image layer).
   - The brush size also changes with the `[` and `]` keys with focus on a view.
3. Release the button: the stroke is one undo step.

Undo and cancel:

- **Undo** (or **Ctrl+Z** with focus on a view; a press in a view gives it focus) reverts the last
  finished stroke. The undo history is kept in memory up to 64 MiB; the oldest steps drop first.
- **Esc** (with focus on a view) cancels the stroke in progress and restores the voxels it changed.
  It is not an undo step.

Saving: **Save label...** asks for a file name and writes the layer as `.nii.gz` (the extension is
added when missing) with the layer's affine; the data type is uint8, or uint16 when a label is
above 255. The layer stays editable. A painted layer lives in memory only until you save it; there is
no autosave. When a layer with unsaved edits is removed through the controller, a confirmation
asks first ("... has unsaved edits. Remove it anyway?"); Delete in the Layers box
asks the same question before it removes a layer with unsaved edits.

Label descriptions (ITK-SNAP): **Save label...** also writes an ITK-SNAP label description next to the image,
named `<stem>_itksnap.txt` (for `seg.nii.gz` it is `seg_itksnap.txt`), with the label values, names and colours.
**Import labels...** (next to **Save label...** in the Segment tool) asks for an ITK-SNAP label description file
and loads its names and colours onto the selected label layer; a file that cannot be read shows an error message and changes
nothing. **Load table...** in the Layer frame of a label layer also reads FreeSurfer ColorLUT, BIDS `dseg.tsv`,
3D Slicer `.ctbl` and the viewer's `.json` tables.
The label index table holds more than one label per layer: each row has a value, a name and a colour, and **Plot** shows the mean timecourse of each label
in the [Labels tab](#labels-tab).

## Log window

The icon at the right of the main status bar opens the Log window; pressing it again lifts the open window
(there is one instance). It lists worker messages and the lines that extensions write with `viewer_api.log`, each as
`HH:MM:SS [LEVEL] source: text`. Lines written while the window is closed are kept (up to 5000) and shown when it opens.
Extension authors: see [Viewer API](../dev/viewer-api.md#log).

## Debug log

For a problem report, start the viewer with the debug log on:

```bash
brkraw viewer --debug
```

or set `BRKRAW_VIEWER_DEBUG=1` before the viewer starts (also for an installed app). The log is off by default. It is
printed to the terminal and written to `viewer/logs/viewer-debug.log` in the BrkRaw config folder (`~/.brkraw`, or
`BRKRAW_CONFIG_HOME`); the file is rotated at 2 MB and two older files are kept.

The log holds versions, screen size, layout changes, renders and load times, with scan and reco numbers. It holds no
image data and no subject or study names, and an error is written by its type without its message. File paths are
written as `<path>`, except Python source files of the installed libraries and the log file's own path in the first
line. Read the file before you attach it to a report.

## Registry

Open the registry window from the toolbar to browse registered datasets, add or
remove entries, and load directly into the viewer. Use **Current session** in the
`+` menu to add whatever is currently loaded; it is disabled until a dataset is
open. The `+` menu can also add a study folder or an archive file.

## Known limitations

- One image volume is shown at a time. The layer core (grids, resampling, layer
  composition, ROI statistics) exists in `brkraw_viewer.core`. The Viewer tab has the
  Layers box, the temporary 2D ROI timecourse above and [Label painting](#label-painting).
  A fast diagonal drag on an oblique layer grid can leave gaps (no gap filling there).
- Brightness is one range per frame unless you change it in the Layer frame of the [Layers box](#layers-box).
- NIfTI images are placed by their affine only: nothing is resampled, and the Space is fixed to subject RAS while one is shown.
- Extensions add layers, ROIs and plots to the Viewer tab through `viewer_api`; see [the viewer API](../dev/viewer-api.md). An extension that has a panel opens it from the Extensions menu, in its own window.

## Config output preview

In the **Config** tab, the **Output** section shows a preview line above the fields: the file name that the Output layout
entries give for the scan selected in the viewer. It updates as the entries change and is empty when no scan is selected.
