# Viewer

![The viewer window with the three orthogonal views and the side panel](img/viewer-window.png)
*The viewer window showing a BOLD-EPI scan. Example data: BrkRaw/brkraw-dataset, PV5.1 BOLD-EPI, CC BY 4.0, UNC CAMRI.*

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

The scan and reconstruction lists on the left control what is shown in the
viewport; the first scan is selected when a dataset opens. **Refresh** re-reads
the settings, reopens the current dataset and selects the same scan and
reconstruction again. The **Study Info** button opens the study parameters.

For a shared or external registry file, launch with:

`brkraw viewer --registry /path/to/registry.jsonl`

Before it reads a scan, the viewer estimates the size of the data and asks first
when it is larger than `viewer.cache.memory_limit_mb`; see
[Config](config.md#memory-notice).

## Views

The Viewer tab shows three orthogonal views of the volume: X-Z, X-Y and Z-Y.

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
moving to another slice does not change how bright a value looks. The Window controls
(below) change this range.

### Window controls

- **Min / Max** entries and sliders set the displayed value range of the base image.
- **Presets**: Auto (1-99 %), 0.5-99.5 %, and Full range. The **Auto** button returns to the default range.
- **Mouse**: drag with the right button to change the window (x) and the level (y); double right-click resets.
- The range is kept when you change slice or frame and is reset when you select another scan. PNG capture uses the current range.

## Controls

- **Space**: raw, scanner, or subject RAS
- **Subject type / pose**: manual orientation selection, available when viewing
  subject RAS; **RESET** returns to the values taken from the scan
- **Flip**: per-axis visual flip for quick inspection
- **Crosshair**: toggle the crosshair
- **RGB**: show data whose fourth axis has three channels as colour; disabled for
  other data
- **Zoom**: scale the view from 1x to 4x
- **Value**: the value at the crosshair. For multi-frame data the button opens a
  **Timecourse** window with the voxel's time series; clicking the plot moves to
  that frame, and its capture button saves the plot as PNG.
- **Hook**: when a converter hook is selected for the scan by the rules, **Apply**
  displays the data as that hook returns it, and **Hook Options** edits the hook
  options. This is the converter hook of the scan, not a viewer extension. The options are
  shared with the Convert tab's hook options (kept once per hook): **Apply** in either tab
  changes them for both, and an open Hook Options window in the other tab shows the new
  values. If the options window cannot open (the scan has no hook, the hook cannot be
  loaded, or it has no options), a message says which.

The control boxes (Orientation, ROI tool, Hook, Value, Control, Layers) are framed cards in a side panel on the
right of the views. Click a box title to fold or unfold it (Orientation, ROI tool and Layers start
open; Hook, Value and Control start folded), and click the narrow handle at the panel's left edge
to fold the whole panel into a thin strip so the views take the full width. The panel's width is yours to set: drag the vertical sash between the views and the panel (double-click it to reset the width to the default); the width is remembered in the viewer settings for the next start. A second, horizontal sash separates the scrolling tools area (top) from the Layers box (bottom); drag it to give Layers more or less height. When the boxes are taller
than the window, the panel scrolls with the mouse wheel. Fold state lasts for the session only.

The window opens at about 1350 px, and its minimum width is the side panel plus a minimum view width. The window never opens larger than the usable screen area
(taskbar, menu bar and dock excluded) and is placed fully inside it; on a smaller screen the
views shrink first, and the status bar at the bottom of the window stays visible.

The status line under the views shows space, hook, zoom, RGB, crosshair and slicepack.
Tabs can be detached into their own window and re-attached from the right-click menu on
the tab title. The icon at the right of the main status bar opens the [Log window](#log-window).

## ROI tool box

![The ROI tool box in Drawing mode](img/roi-tool-box.png)

The **ROI tool** box sits in the side panel between **Orientation** and **Hook**. Its mode decides
what the mouse does on the three views; exactly one tool owns the mouse at a time.

- **Crosshair** (default): a click moves the crosshair, as before.
- **Selection**: a one-shot ROI tool. A second row, **Shape** (**Square** or **Circle**, Square by
  default), is shown only in this mode. Drag with the left button; when you release, the ROI is
  set and the mode returns to Crosshair. See [ROI timecourse](#roi-timecourse).
- **Drawing**: the left button paints and the right button erases voxels of the selected label
  layer (on macOS, where the right button is Button-2, that button erases). Drawing needs an
  editable label layer; **Drawing** is disabled until one is selected. See
  [Label painting](#label-painting).

The box also holds the paint widgets: **Brush** size, **Colour**, **Undo** and **Save label...**
(**New label layer** is in the [Layers box](#layers-box)). The **Colour** button shows the colour of the label value being painted
(label 1) on the selected label layer; click it to pick another colour with the system colour
dialog. Cancel changes nothing. Switching away from Drawing ends the stroke in progress;
switching away from Selection drops a drag in progress.

## Layers box

![The Layers box listing the base scan and its value at the crosshair](img/layers-box.png)
*The Layers box with the base layer and the Value column.*

The **Layers** box sits in the side panel, below the tools area. It lists the layers in draw order:
the top row is drawn last (on top) and the base layer, the shown scan, is the last row, marked
"(base)". In the side panel, the Layers row and the paint and ROI tools are icon buttons with tooltips, and the panel opens at a compact default width. Each row has a check box column (click the box to show or hide the layer), the name, the
kind (image, label or rgb) and a **Value** column.

- **Value** shows the value of each layer at the crosshair, read from that layer's own grid. The underlay
  has its own row (see [Underlay](#underlay)) with its value as well; clicking its check box hides or shows the underlay. The check box of the base (scan) row is disabled: the base image is always drawn, and its opacity is set in the Underlay dialog.
- One row of icon buttons sits under the list: **New label layer** (plus), **Up**, **Down** and **Delete**
  (minus), with the **Underlay...** button at the right. Hover a button for its tooltip.
- Selecting an editable label layer makes it the layer the paint tool acts on, so **Drawing** is
  enabled in the ROI tool box. Selecting any other row (an image, rgb or read-only label layer, or
  the base) clears that target and **Drawing** is disabled.
- **New label layer** adds an empty editable label layer ("Label 1", "Label 2", ...) on the shown
  scan's grid and selects it. It needs a loaded scan.
- **Up** and **Down** change the draw order of the selected layer by one step. They are disabled
  for the base layer and at the ends of the list.
- **Delete** removes the selected layer; a label layer with unsaved paint edits asks first. The
  base layer cannot be deleted.
- **Underlay...** opens the Underlay dialog (see [Underlay](#underlay)). Once an underlay is chosen the button reads
  `Underlay: <name>` (long names are cut to 16 characters). The button stays enabled so the dialog always opens.
- The **Control** box has a per-layer **Opacity** slider for the selected layer.
- The colour map and range of the selected layer are set in the **Control** box, in its **Layer** frame
  (titled `Layer: <name>`): **Colormap** (gray, hot, jet, red, green or blue) and
  **Min** / **Max** for an image layer that is not the base. **Apply** (or Enter in an entry) applies them; empty
  **Min** and **Max** return to the automatic range. A **Min** that is not below **Max**, or text
  that is not a number, shows a message and changes nothing. The controls are disabled
  for label layers, rgb layers and the base layer.

The list follows layers added or removed in the GUI, through the
[Python layers API](../dev/hooks.md) (provisional) and on a scan reload.

## Underlay

![The three grayscale slice views with a TurboRARE scan loaded as underlay](img/underlay.png)
*The three slice views in grayscale with a TurboRARE scan loaded as the underlay; no coloured overlay is shown here.*

The **Underlay...** button of the **Layers** box opens a dialog (next to the main window) that shows another scan of the dataset as the background (underlay), for example an anatomical scan below a functional one. The underlay also appears as its own row in the layer list, with its value at the crosshair; its check box hides or shows it.

- Choose any scan/reco of the open dataset as the underlay. Each image is drawn at its own resolution (nearest neighbour; optionally smoothed).
- The shown scan is drawn over the underlay as a coloured overlay; set its colormap (gray, hot, jet, red, green or blue) and opacity in the dialog. The opacity control is labelled **Scan opacity**: it is the opacity of the shown scan drawn over the underlay, so 0 shows only the underlay.
- Values stay on the shown scan: the crosshair value, timecourse, ROI statistics and extension calls do not use the underlay.
- A warning shows when the two images do not overlap.
- Limits: painting and extension overlays are off while an underlay is shown, and a scan that is not 3D cannot be used as underlay.

Extensions can set it through `viewer_api.set_underlay`; see [Viewer API](../dev/viewer-api.md).

## ROI timecourse

![The ROI timecourse plot window with mean and SEM band, statistics and Export CSV](img/roi-timecourse.png)
*The timecourse plot window: the mean as a line with a +/- SEM band, the ROI statistics and the **Export CSV** button. The ROI itself is not shown on a view in this image.*

The **Selection** mode of the ROI tool box draws a temporary region of interest on one view and
plots its mean timecourse.

1. Choose **Selection**, then **Square** or **Circle**. While Selection is on, clicking a view
   does not move the crosshair.
2. Press in a view and drag: the shape is drawn as you move. A square spans the two corners
   of the drag; a circle has the drag as its diameter.
3. Release the button: the ROI is set on the slice shown in that view, the mode returns to
   Crosshair, and the Timecourse
   window (open it with the **Value** button) shows the mean of the voxels inside the ROI for
   each frame. The title gives the shape and the voxel count.
4. **Esc** (with the pointer or focus on a view) removes the ROI; the plot returns to the voxel
   timecourse. The ROI stays shown until the next selection or Esc. In Crosshair mode, clicking
   works as before.

Limits: one ROI at a time, in 2D on one slice of one view, never saved. It is cleared when you
change the slice on its axis (scrolling, the sliders, a click in another view), the scan,
reconstruction, hook or hook options, slicepack or flip. Changing the frame does not clear it.
A drag that is only a click sets nothing. Values that are not finite are left out of the mean.
Python access is described under [Viewer hooks](../dev/hooks.md) (provisional).

## Label painting

The **Drawing** mode of the ROI tool box paints voxels of a label layer in the three views.
**Drawing** and **Brush** are enabled only when an editable label layer is selected;
**Undo** and **Save** follow their own state; **New label layer** (in the Layers box) is enabled once a scan is loaded.

1. Press **New label layer** in the Layers box. It adds an empty label layer ("Label 1", "Label 2", ...) on the
   shown scan's grid and selects it. It needs a loaded scan.
2. Choose **Drawing** (**Crosshair** is the default). While Drawing is on, clicking a view
   does not move the crosshair, and the ROI selection is off (one tool at a time; choosing
   **Selection** switches drawing off).
3. Set the **Brush** size (1 to 99): it is the diameter in voxels of a disc, in the slice shown
   in that view. Press in a view and drag: the left button writes label 1 and the right button writes 0.
   Points outside the volume are ignored.
4. Release the button: the stroke is one undo step.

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
nothing.

## Log window

The icon at the right of the main status bar opens the Log window; pressing it again lifts the open window
(there is one instance). It lists worker messages and the lines that extensions write with `viewer_api.log`, each as
`HH:MM:SS [LEVEL] source: text`. Lines written while the window is closed are kept (up to 5000) and shown when it opens.
Extension authors: see [Viewer API](../dev/viewer-api.md#log).

## Registry

Open the registry window from the toolbar to browse registered datasets, add or
remove entries, and load directly into the viewer. Use **Current session** in the
`+` menu to add whatever is currently loaded; it is disabled until a dataset is
open. The `+` menu can also add a study folder or an archive file.

## Known limitations

- One image volume is shown at a time. The layer core (grids, resampling, layer
  composition, ROI statistics) exists in `brkraw_viewer.core`. The Viewer tab has the
  Layers box, the temporary 2D ROI timecourse above and [Label painting](#label-painting).
  A layer carries a single label value (painting always uses label id 1), there is no
  underlay colormap yet, and a fast diagonal drag on an oblique layer grid can leave gaps (no
  gap filling there).
- Brightness is one range per frame unless you change it with the [Window controls](#window-controls).
- Extensions add layers, ROIs and plots to the Viewer tab through `viewer_api`; see [the viewer API](../dev/viewer-api.md). They can still add a panel in the Extensions tab.
