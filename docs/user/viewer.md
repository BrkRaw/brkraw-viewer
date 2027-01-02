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
- A dataset open in ParaVision (see [ParaVision session](#paravision-session))
- NIfTI folders and files (see [NIfTI mode](#nifti-mode))

The panel on the left has two tabs, **Scans** and **NIfTI**. The scan tree of the tab **Scans** controls which scan is
shown in the viewport (the tab **NIfTI** lists NIfTI files, see [NIfTI mode](#nifti-mode)). Each scan is a row
(the ID is in the tree column) and its reconstructions fold under it as child rows; the
first scan is selected when a dataset opens. The **Protocol** and **Method** columns are
always shown; right-click the list header to switch the optional columns **Frames**,
**Matrix**, **TR** and **Acq. time** on or off. **Frames** is the real frame count, the product of the Shape
dimensions beyond the first three (1 for a 3D shape). The columns fill the width of the list. Column widths and the chosen columns are kept in the viewer
settings. Hover over a method to see its full name.

Left-click a scan or reco in **Scans** to change the image you see. With an [underlay](#underlay), only the
scan changes. The underlay keeps its name, value and picture, and the crosshair stays at the same place.
If the new scan has no data there, the status line says "The scan does not cover this place." If the scan
has no image, it says so, for example "Scan 3 has no image." To change the underlay, right-click a scan or
reco and choose **Use as underlay**.

The viewer highlights the row and shows a busy cursor. If you click several rows quickly, only the
last one opens. This also applies when you browse [NIfTI files](#nifti-mode).

The **Reco** column lists the reconstruction IDs. A scan with one reco opens directly and has no arrow.
With two or more recos, the first one opens and the list expands below the scan row. The list has a heading
(**Reco**, **Type**) and one line per reco. It scrolls with the tree. Click the arrow to open or close the
list, or click a reco to open it. Press Esc or click another row to close the list. In a folder dataset, a
gray row with the tooltip "No reconstructed data" cannot be opened.

Below the tree, the **Crosshair** card writes the place of the crosshair at its head. For every visible label layer it
then shows two lines: the layer's name above, and below it the color, number and name of the label at the crosshair (a
dash and "no label here" outside every label). Under it, the **Status panel** (headed **Image**) lists name/value rows
for the shown image (Matrix, Frames, Voxel, TR, Space and Zoom, with Hook, Slicepack, RGB and Frame groups when they
apply); a row that needs attention, for example frames lost while loading, is drawn in a warning color.

**Volume TR** is the time from one volume to the next. Point at **TR** in the Status panel to see its source.
For radial scans in the SORDINO and ZTE families, the viewer multiplies the number of spokes per volume
(`NPro`) by the time per spoke (`PVM_RepetitionTime`). Old scans without `PVM_RepetitionTime` use
`NPro x RepetitionTime`. If the viewer cannot calculate this product, it divides scan time by the number
of cycles, provided there are at least two cycles. It uses the same division for segmented EPI. If the
volume TR is unknown for these scans, the **TR** field shows a dash. The viewer omits the time for one spoke or shot.

**Refresh** re-reads the settings, reopens the current dataset and selects the same scan and
reconstruction again. The **Study Info** button in the top bar opens the study parameters.
The **Hook** controls are in the same top bar (see [Controls](#controls)).

The left panel (the tabs **Scans** and **NIfTI** with their lists) folds with a strip at its inner edge, as the right panel does; folded, the
views get the room. The [Orientation](#controls) section stands at the top of this panel. Open or folded and the width are remembered in the viewer settings. Opening data unfolds it.

To reopen a study from a saved list, use the [Datasets window](#datasets-window).

Before it reads a scan, the viewer estimates the size of the data and asks first
when it is larger than `viewer.cache.memory_limit_mb`; see
[Config](config.md#memory-notice).

### Datasets window

To keep a list of Bruker studies or reopen one, click **Datasets** on the toolbar. A registry is a list of studies
saved in a `.jsonl` file. It holds paths and study details. Changing or deleting the list never changes the studies.

**Find and load a study**

1. Choose a list by clicking the name next to **Registry**. The first list starts out as **My datasets**.
   Search **This registry** or choose **All registries** to see the lists together. The extra **Registry** column
   shows which list each row belongs to. A study in two lists appears twice.
2. Type in **Search** (Ctrl+F or Command+F on macOS). Every word must match somewhere in the study name, path
   or study fields, including the subject. Search ignores case, so `rat 07` finds `Rat07`. Clear the search
   to see all rows again.
3. The default columns are **Study**, **State**, **Subject**, **Date** and **Scans**. The newest studies come first.
   Click a heading to sort and click again to reverse the order. Hover over a study name to see its path or
   over clipped text to read it in full. Double-click a column divider to fit the contents. You can also
   [choose other columns](config.md#viewer-settings).
4. To open a study, double-click its row or select it and click **Load**. You can also right-click the row
   and choose **Load**. Press Enter in the list or in **Search** to load the first selected row. Press Down
   in **Search** to move to the list. To close the window without loading, click **Cancel** or press Esc.

**Find a study that moved**

In the **State** column, "not found" means the study is missing from its saved path. If you try to load it,
the window stays open and shows a message such as `Not found: s3_rat.` Check that the drive is connected.
If **State** says "no answer", the viewer could not check the path and **Find it...** is disabled.

1. Select just one row marked "not found". Right-click it or press Shift+F10, choose **Find it...** and
   select the study folder or archive at its new location.
2. If other studies moved with it, the viewer offers to update their paths too. For example, it might ask
   `Also point 2 other studies to /data/moved?` It checks only missing studies in the same registry, including
   rows hidden by **Search**, and offers only those it finds under the new folder.
3. Choose **Yes** to update all those paths, **Only this one** to update just the selected study or **Cancel**
   to leave all paths unchanged. If there are no other matches, the viewer updates the one path without asking.
   It skips paths already in the list and reports the result, for example `Changed 1 study, 1 already listed.`

**Add, copy or remove studies**

To add studies, choose the destination next to **Registry**, even in **All registries**. Open **+ Add**.

- To list the study open in the viewer, choose **Current session**. This choice is disabled until you open a study.
- To add one study from disk, choose **Folder (Study)...** or **Archive File (.zip / .PvDatasets)...**.
- To pick several studies, choose **Folder of studies...**. You can select studies while the viewer reads
  subjects and dates. Check **Size** and **Path** to tell similar studies apart. By default, the viewer
  selects new studies as it finds them until you make your own selection. Rows marked "listed already"
  cannot be added again. A row marked "cannot be read" lacks study details.
  Use **Search** to narrow the list. **Select all** and **Select none** apply to the visible rows.
  Clear the search to see any hidden selections again. The button counts only the visible selections.
  For example, click **Add selected (2)** to add the two selected studies in view, or **Cancel** to add nothing.
- To check a folder for new studies, choose **Read again** and pick a folder you added studies from before.

To copy entries to another list, select the rows, right-click the selection and choose **Copy to**.
Pick a destination or choose **New registry...**. In **All registries**, you can select rows from several
lists at once. Copying leaves the source lists intact and keeps the current registry open. The status line counts
new and duplicate paths, for example `Added 1, 1 already listed.`

To take studies off a list, select their rows and click **Remove from list**. In **All registries**, each
selected row comes out of the registry named on that row.

**Manage registry files**

To start the viewer with a shared list, run `brkraw viewer --registry lab.jsonl`. See
[Registry files](config.md#registry-files) for how the viewer remembers lists. Hover over the registry name
to see its file path. To manage the list named next to **Registry**, open **Registry actions**.

- To start an empty list, choose **New...** and give it a unique name.
- To edit an existing list in place, choose **Open a registry file...** and select the registry file
  (never the viewer's lock file). Changes go straight to that file.
- To work on a copy of the open list, choose **Save as...** and give the copy a new name. The viewer opens
  the copy and leaves the original unchanged.
- To share the open list, choose **Export...**. This always writes a new file and keeps the current list
  open. The viewer refuses an existing name with a message such as `Not saved: lab.jsonl exists. Choose a new name.`
  The file contains study entries, so anyone using it needs access to the study paths.
- To make your own list from a file, choose **Import...**. The viewer leaves the file unchanged and opens
  a new registry named after the file, adding a number if the name is taken. The status line shows the
  number of studies imported, the registry name and any skipped lines before the usual study count.
  For example, `Imported 3 studies as "Copy 2". 2 lines left out.` means three entries had study paths
  and two lines were unreadable or lacked a path.
- To change the name in the menu, choose **Rename...**. The file keeps its name and location.
- To take a list out of the menu, choose **Remove registry...** and check the confirmation. For a list the
  viewer created, it warns "This list is deleted." For a file you opened from elsewhere, "The file of the list stays:"
  precedes the path. You can rename the first registry, but you cannot remove it. If a registry you
  specified at launch still appears by its path, select it in **Registry** before renaming or removing it.

If a registry shows "(cannot be reached)", check the drive and file permissions. If you lose access while the
list is open, its rows stay on screen. The viewer disables **+ Add**, **Remove from list**, **Save as...**,
**Export...**, **Copy to** and **Find it...** until access returns.

**Limits**

If the viewer stops while creating a registry, the new list may be empty, but the source list stays intact.
On a disk without file locking, two viewers creating or opening the same new list at once can rename or lose
that list without changing any studies. On a disk without hard links, another program may read an empty or
partial export during the write, and an interruption can leave the export incomplete.

### ParaVision session

**Load > ParaVision session...** asks ParaVision which datasets it has open. It is meant for the scanner console,
also when the viewer was started from an icon and not from the ParaVision terminal. The window stays usable while
ParaVision is asked.

- One open dataset is loaded at once, with its scan and reco selected.
- Several are listed with study, scan and reco. Double-click a row, press Return or press **Open**; **Esc** or
  **Cancel** closes the list.
- Otherwise a message says which case it is: there is no ParaVision on this computer; ParaVision was found but cannot
  be reached; or ParaVision is running with no dataset open. When it cannot be reached, the message says whether a
  ParaVision of your account is running but does not answer or none runs under your account, names the account of a
  ParaVision that another user runs (when one is seen), and lists under **What was tried** each try with its result.
  Only the ParaVision of the same account can be found. A dataset whose folder cannot be read gives a message with its
  path.

On Linux (0.6.1) the viewer first asks with the whole environment of a running ParaVision process of your account, so
it also works when the viewer was not started from the ParaVision terminal. Then it looks for ParaVision in the folder
named by `XWINNMRHOME`, else in `/opt/PV*` (newest version first), and uses `pvcmd` on `PATH` when neither has it.
The whole query ends within 30 s. It changes nothing in ParaVision or in your own environment, and no value of an
environment variable is shown or logged.

This is new and was tested with a stand-in for ParaVision, not on a console. If it does not work on yours, please
report it on the [issue tracker](https://github.com/brkraw/brkraw-viewer/issues).

## Last session and presets

The viewer remembers how it looked. When you close the window it saves the settings below, and the next start applies
them again. It does not reopen a dataset or a file by itself. ROIs, labels and layers are not part of the last session: they are
kept with each study, see [Your work comes back](#your-work-comes-back).

- the window size;
- the layout, the view picked in the single layout and **Direction labels**;
- the left panel and the side panel (folded or open, width), the height of the Layers box, which boxes are folded;
- the mosaic **Orientation**, for each orientation its **Order** and the **Start**, **End**, **Step** and **Columns** that
  you set (see [Mosaic](#mosaic)), and the **Axis guide** choice of the 3D view;
- the Timecourse panel (folded or open, height);
- **Space** and **Flip**, the crosshair and its style, the playback speed (fps);
- colormap, range, opacity and interpolation of the shown scan and of the underlay, with the negative map and its
  range, and the [color bar](#color-bar) switch;
- the style that new image layers start with (colormap, range, opacity, interpolation, negative map, and since 0.6.1
  the [threshold](#threshold-of-an-image-layer) settings and the outline color; not a threshold taken from another
  layer), and the opacity, **Fill**, **Borders** and line color that new label layers start with;
- the [position](#position) choice (**No.**, **Scan** or **Zero**; not the zero point);
- the 3D choice of the shown scan (mode, opacity curve, glass) and **Fast / Full**;
- the [background](#background) (Black or White).

The 3D [cut-away](#cut-away) and the Hook **Apply** state are not saved. The zero point and
[registration](#registration) transforms are not part of these settings; they are kept with the study (see
[Your work comes back](#your-work-comes-back)). A remembered range is used only when it
overlaps the data, so that no image turns blank.

**Presets** keep the same settings under a name. The **Presets** menu in the top bar has:

- **Save current as...**: asks for a name (1 to 64 letters, digits, blanks or `- _ . ( ) +`, not starting with a dot)
  and asks before it replaces a preset of that name;
- the saved presets: click one to apply it;
- **Delete**: pick a preset to delete (the viewer asks first);
- **Reset to defaults**: back to the settings of a first start; negative maps, thresholds and outlines of image layers
  are switched off, and label layers are filled again without borders.

The files are in the BrkRaw config folder (`~/.brkraw`, or `BRKRAW_CONFIG_HOME`): `viewer/last_session.json` for the
last session and `viewer/presets/<name>.json`, one file per preset. Copy a preset file to use it on another computer.
A file that cannot be read is ignored, and a setting that names a colormap this computer does not have gets the
default map; both are logged.

While a NIfTI image is part of the view, the saved **Space** and **Flip** are not applied, see [NIfTI mode](#nifti-mode).

## Your work comes back

(0.6.1) The viewer keeps the work of each study. Open the study again, also after a crash or a restart of the computer,
and it is there. The viewer does not reopen the study by itself.

**What is kept:**

- the ROIs;
- painted labels, also the ones that you did not save to a file;
- added layers with their look (order, visibility, colors, range, opacity) and their [registration](#registration)
  transform. A layer from a file or a scan is read again from that source; a label layer that you can edit, or that has
  unsaved edits, is kept with its voxels;
- the [underlay](#underlay);
- the [zero point](#position);
- a subject type and pose [chosen by hand](#controls): it comes back as chosen by hand, for all scans of the study;
- the scan and reconstruction shown last.

Nothing is written for a study until there is a ROI, a label, an added layer, a zero point or a pose chosen by hand. An
underlay or the scan shown last alone does not start it.

**When it is written.** About a second after a change (painted voxels at most every two seconds, and not during a
stroke), and again when you close the dataset, open another one or close the window. After a crash you have the last
state that was written whole; the last moments can be missing. While writing fails, the [bar](#your-work-comes-back)
says "Your work is not being saved: ..." with the reason, for example that the disk is full. The viewer tries again by
itself. When the work is saved, the bar says "Your work is saved again."

**The bar.** When a study with kept work opens, a line above the status bar says what was put back, for example
"Restored work of 26 Dec: 2 ROIs, 3 layers, a zero point". It also names what could not be put back and what was not
kept. The **x** button closes the line. Its buttons are:

- **Start fresh**: saves the present state, sets it aside and shows the study as if opened for the first time. The scan
  on screen stays. A type and pose [chosen by hand](#controls) stay too: they correct the record of the animal and are
  no work. The bar then says "Started fresh; the work of before is kept under Earlier work; the pose Quadruped, Head
  Prone stays" (with your type and pose). **RESET** gives the recorded ones. Nothing is deleted.
- **Earlier work...**: opens the window below. It is there when an earlier state is kept.

**Earlier work.** **Earlier work...** on the bar, or **Work of this study...** in the Load menu, opens the window **Work
of this study**. It lists the states that were set aside, newest first, with date and time, the number of ROIs and
layers, the size on disk and a note, and it shows the folder of this study's work. **Go back to this** makes the
selected state the current one and brings that state's own type and pose (the recorded ones when none were chosen by
hand in it). When the present state has something to set aside, it is set aside first, so you can return to it; a pose
chosen by hand alone is set aside only when the selected state does not bring the same one. **Start fresh** works as on
the bar.

**Start fresh** and **Go back to this** are off while a file or an image of an extension is shown (go back to the scan
first), while the study is open in another window and after a failed save. **Start fresh** is also off when there is
nothing to set aside; a type and pose chosen by hand alone are nothing to set aside.

**Two windows.** One window at a time keeps a study. A second window on the same study shows the kept work and says
"This study is open in another window"; what you change there is not kept. To keep changes there, close the first
window and then open the study again in the second. On a disk that cannot lock files, this protection is off.

**Moved or changed files, and a changed study.**

- A study is recognized by its study UID, so a moved or renamed study finds its work, and a copy of a study uses the
  same work. A study without a UID is recognized by its path.
- A file inside the study folder is found when the study has moved. Any other file must stay at its path. A file whose
  size or modification time has changed is not loaded ("the file has changed"); a missing one is "the file is not
  there".
- A scan that is gone is "not in this study"; a scan with another shape is "the scan has changed". ROIs whose grid no
  longer matches [wait](#rois-layers-and-the-underlay-between-scans).
- What cannot be put back stays in the kept work and is tried again at the next opening.
- Work saved by a newer version of the viewer is not shown and not changed.

**What is not kept:** images computed by an extension (the bar names them after "not kept:"), drawings that extensions
put on a slice, the undo history, the 3D [cut-away](#cut-away), the Hook **Apply** state, a registration transform that
you have not applied, and NIfTI files looked at without a dataset, with their layers and ROIs. Layers added to a NIfTI
file that is shown over a scan are not the study's and are not kept either.

**Where the files are.** In the folder `viewer/work/` of the BrkRaw config folder (`~/.brkraw`, or
`BRKRAW_CONFIG_HOME`), one folder per study, for your user account only. The viewer never writes the kept work into the
study: the raw data is never changed by it. The viewer never deletes an earlier state, so they take disk space. To
remove the kept work, close the study and delete its folder (the window **Work of this study** shows it), or delete
`viewer/work/` to remove the work of all studies.

To turn keeping off, set `viewer.work.keep` to no (see [Config](config.md#viewer-settings)). It applies from the next
opening of a study. Files that are already there stay.

### The question about unsaved labels

Before a step that would drop painted labels that are not saved to a file, the box **Unsaved labels** asks. When you
close the dataset, open a dataset or close the window, and the study's work can be kept, it has four buttons:

- **Keep for next time** (the default): the labels are kept with the study and are there again when it is opened again;
- **Save to file...**: writes each label layer to a NIfTI file, then goes on;
- **Discard**: removes these labels;
- **Cancel**: changes nothing.

It has three buttons (**Save...**, **Discard**, **Cancel**) when keeping would not be true or nothing is left behind:
when you delete such a layer, when you close a file and lose its layers, when keeping is off, when the study is
open in another window, or when the kept work cannot be read or saved.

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
earlier behavior: it is read in full when opened, and Full load is not offered for it.

### Displayed values

The viewer shows **slope/offset-scaled** values, per frame where Bruker gives per-frame values, and
the same values in preview and after Full load.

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
  to pick it; only that view's slider stays in the row. In a narrow window the [position](#position) box, and if needed
  the view picker too, move to a second line so that the slider stays usable.
- **Mosaic**: a grid of slices of one orientation (see [Mosaic](#mosaic)).

In a narrow window (0.6.1) the sliders of 1x3 stand on a line of their own, each above its view, and the position box and
the layout icons one line higher. In 2x2 the three sliders share that line in equal parts.

Changing the layout, switching slice views or resizing the window fits the slices to their panes at 1x.
To enlarge the 3D view in **2x2**, choose **Single** and click **3D**. The viewer keeps the 3D viewing
angle, pan and zoom when you switch between these layouts.

![The 1x3 layout: three slice views of the rat EPI over its RARE underlay, the side panel and the Layers list](img/layout-1x3.png)

*Figure: the 1x3 layout (default): the three slice views in one row, the EPI drawn over the anatomical underlay.*

![The 2x2 layout: three slice views and the empty 3D cell with the Turn on 3D button](img/layout-2x2.png)

*Figure: the 2x2 layout; the fourth cell, the 3D view, shows the **Turn on 3D** button because no layer is drawn in 3D yet. The direction labels (L, R, A, P, S, I in subject RAS) sit at the edges of each view; the four layout icons are at the right end of the slider row.*

![The single layout showing the Z view of the rat brain](img/layout-single.png)

*Figure: the single layout showing the Z view; the view picker Y Z X 3D stands beside the layout icons.*

## Position

(0.6.1) The viewer can write the crosshair position as voxel numbers or in mm. The small drop-down left of the layout
icons chooses it for the slice views, the single view and the mosaic together:

| Choice | Meaning | What + means, scanner data | What + means, NIfTI |
| --- | --- | --- | --- |
| **No.** (the default) | Number (voxel): the voxel number of the shown grid, starting at 0 | a higher voxel number | a higher voxel number |
| **Scan** (**World** for a NIfTI) | Scanner (mm): mm in the frame of the scanner, as the converter gives it; for a NIfTI, the world of its affine | along the scanner's own x, y or z axis (no anatomical meaning is claimed, also when **Space** is subject RAS) | toward R (x), A (y), S (z), the NIfTI convention |
| **Zero** | From zero (mm): mm from the zero point, along the axes of the shown space | in subject RAS toward R (x), A (y), S (z); in the scanner and raw spaces the positive x, y or z axis of that space | toward R (x), A (y), S (z) |

In the mm choices:

- The three slider fields show mm, named by the axis each slider runs along. Type a value and press Return (or leave the
  field) to move the crosshair to the nearest voxel. The sliders and arrows still step voxels.
- A slice title shows the position of the slice along its normal, for example "X-Y (z=+1.50 mm)". In a tilted scan the
  planes do not lie along the axes; the title then reads **d**, the distance along the normal, and the fields give the
  three coordinates.
- Values have one decimal for voxels of 1 mm and more and two for smaller voxels.
- The head of the **Crosshair** card reads the three coordinates in mm (with "(off)" when the crosshair is
  hidden).
- Saved slice pictures and movies carry the slice title; mosaic tiles show the position instead of the slice number.

A scan that gives no scanner frame keeps the slider fields as numbers in **Scan**.

**Zero point.** The button beside the drop-down reads **0**: it sets the zero point (for example the AC) at the
crosshair. Once a point is set the button shows a cross, and it clears the point. Choosing **Zero** without a point sets
it at the crosshair and says so in the status bar. Clearing while **Zero** is chosen goes back to **No.** The point
stays at the same place when you show another scan or reco of the dataset, another space, subject type or pose, or flip
an axis. A NIfTI file keeps it only when it was set in subject RAS. Another dataset clears it, as does a change for
which no link between the two images exists; the status bar then says why. The zero point is kept with the
study's [work](#your-work-comes-back) and comes back when the study is opened again, also after a NIfTI file was shown
over the scan. A point set on a scan without scanner coordinates comes back only on that scan, with the same space and
flips. Clearing the point on the scan removes the kept one too. With `viewer.work.keep` off, the point is not kept when
the study goes. To go back to voxel numbers, choose **No.**

**Flip and mm.** A [flip](#controls) mirrors the scan's world coordinates. In **Zero** the position of a voxel therefore
changes its sign along the flipped axis (the zero point stays on its voxel). **Scan** keeps the scanner position of each
voxel.

The position choice changes only what is written: no value, file or conversion changes. Extensions read and set it
through `viewer_api.view` (see [Viewer API](../dev/viewer-api.md#apiview)).

## Mosaic

In the mosaic layout the slider row shows **Orientation** (Axial, Coronal, Sagittal), **Start**, **End**, **Step**,
**Columns**, **Order** and the **Auto** button instead of the three sliders, on further lines when one is too short;
leaving mosaic restores the sliders. The [position](#position) box stays in the row.

The mosaic opens with up to 16 evenly spaced slices in 4 columns, leaving about 10 % of the slices free at each end; a
scan of 16 slices or fewer shows all of them. For example, a scan of 64 slices opens with Start 9, End 54 and Step 3.

**Start**, **End**, **Step** and **Columns** that you set are kept for each orientation and used again for scans with the
same number of slices, also after a restart; **Auto** brings the default back. **Auto** acts on the shown orientation and
is off while the default is in use. For a scan with another number of slices the mosaic opens with the default. Each
orientation keeps one set of values: setting them on a scan with another number of slices replaces the earlier ones.

The numbers follow the scan, not the underlay: choosing, changing or removing an [underlay](#underlay) does not change
them. An underlay is shown on the slices of the scan: behind each tile lies the underlay slice nearest to the center of
that scan slice.

- A tile is titled with its slice number, or in **Scan** and **Zero** with its position in mm, for example "+1.0 mm".
  In **Zero** the slice of the zero point reads "0.0 mm" and the others give their distance from it along the slice
  axis (slice gap included); this does not depend on **Order**. When the zero point lies outside the volume, the tooltip
  of a tile says so. **Start**, **End** and **Step** stay slice numbers.
- The tiles stand edge to edge, without lines or gaps; unused cells are black. Tiles draw the same layers, colormaps and opacity as
  the slice views.
- **Start** and **End** are the first and the last slice (End is included). Start 20, End 60 and Step 5 give the slices
  20, 25, ..., 60. Start is never above End: the value you change moves the other one. A typed value applies on Return
  or when you leave the field.
- **Order** says which slice comes first, by direction: for example **A to P** or **P to A** for coronal slices,
  **I to S** or **S to I** for axial and **L to R** or **R to L** for sagittal ones (**y- to y+** and the like in the
  scanner and raw spaces). The slices and their numbers stay the same; only their sequence turns round. The choice is
  kept for each orientation.
- The crosshair is drawn only on the tile of the selected slice.
- With the **Crosshair** tool, click a tile to move the crosshair to that slice. To paint on a tile, choose the
  scan or the underlay in [**Draw on**](#draw-on). The label uses that image's grid. The **ROI** tool always
  draws on the scan, even with the underlay visible. Each tile shows the outlines and names of the ROIs on its slice.
- **Wheel**: the plain wheel moves the selected slice; **Shift** + wheel zooms all tiles together.
- One screenshot button at the top right of the mosaic saves the whole mosaic as one PNG picture: all tiles with their
  layers and ROI outlines, edge to edge without gaps, as drawn on the screen.
- A movie of the mosaic shows the crosshair on the selected slice only, and every tile carries its title.
- When you have set only **Start** or **End**, **Step** grows so that at most 16 tiles are shown. Once you have set **Step**
  or **Columns**, they stay as you set them.
- At most 64 tiles are drawn. When that cuts tiles before End, the row says **max 64 tiles**: raise Step or Start.

![The mosaic layout: axial slices of the rat EPI in four columns](img/mosaic.png)

*Figure: the mosaic layout with Orientation, Start 0, End 63, Step 4, Columns 4 and Order I to S. The tiles carry their
slice numbers, and the screenshot button is at the top right of the mosaic. This picture was taken before the present
default and the **Auto** button were added.*

![An ROI drawn on a mosaic tile, its time course in the Timecourse panel below](img/mosaic-roi.png)

*Figure: an ROI drawn on the tile of slice 16. The **ROI1** tab of the Timecourse panel shows the mean of its voxels in
every frame. This picture was taken before the position box was added.*

## 3D view

The 3D view is the fourth cell of the 2x2 layout, or the **3D** choice in the single layout. It needs no extra
option: it is drawn by the [Rust engine](#rust-engine-and-numpy) that comes with the viewer, or with numpy where
there is no engine.

![The 3D view of the rat EPI as a maximum intensity projection, with the axis guide at the top left](img/3d-mip.png)

*Figure: the 3D view as a maximum intensity projection, seen from above (S).*

![The 3D view of the rat EPI as a composite rendering, with the opacity curve in the Layer box](img/3d-composite.png)

*Figure: the 3D view as a composite rendering, with its opacity curve in the Layer box.*

### Rust engine and numpy

The 3D view is drawn by a Rust engine or by numpy. The Rust engine is one compiled file inside the package
`brkraw-viewer`; you need no extra package or option.

- **From the index**: `pip install brkraw-viewer`, nothing else to do. On Windows (64-bit Intel/AMD), macOS and Linux
  (x86_64, aarch64) with CPython 3.10 or newer the Rust engine is inside. Anywhere else, for example on Python 3.9, a
  musl-based Linux or a free-threaded CPython, pip installs the general package and numpy draws. The
  [Windows](../install-windows.md) and [macOS](../install-macos.md) installers include the engine.
- **From the source, without Rust**: `pip install .` in a checkout, or pip with a git URL. numpy draws.
- **From the source, with Rust**: in the checkout, run

        python scripts/build_accel.py
        pip install -e .

    The script needs Python 3.10 or newer, Rust ([rustup.rs](https://rustup.rs)) and maturin
    (`python -m pip install maturin`); when one is missing it says so and stops. It builds the engine, puts the compiled
    file into `src/brkraw_viewer` of the checkout and prints "Wrote" with the path of that file. Use the editable install
    (`-e`): a normal `pip install .` leaves the compiled file out and draws with numpy. Run the script again when the
    source of the engine (`src/accel`) has changed.

**Which one runs.** Ask with the Python that has the viewer:

```bash
python -c "from brkraw_viewer.core import render3d; print(render3d.engine())"
```

It prints `accel` for the Rust engine and `numpy` for numpy. To draw with numpy although the engine is there, set
`BRKRAW_VIEWER_3D=numpy`. When the engine fails while it is used, numpy takes over and the log says so once ("3D accelerator
failed" or "3D accelerator unusable"); the command above does not draw, so it cannot see a failure that shows only in drawing.

**Same results.** The tests draw the same scenes with both: a color value (0 to 255) differs by at most 1, and in every mode
except MIP in fewer than 2 % of the values.

**Speed.** Measured for 0.6.0b1 on a 128^3 volume and a picture of 256 x 256 with 8 threads: full quality is 6.2 to 10.7
times faster with the engine (from about 0.7 s to under 0.1 s), fast quality 1.1 to 3.9 times.
`python scripts/bench_render3d.py` in a checkout measures it on your computer.

**Coming from 0.6.0.** The engine was a package of its own there, `brkraw-viewer-accel`. It is no longer used, also when it
is still installed. It may stay, or remove it with `pip uninstall brkraw-viewer-accel`. `brkraw-viewer[accel]` is still
accepted and adds nothing.

Mouse (in the 3D view only):

- **Left-drag** rotates. **Right-drag** or **Shift + left-drag** pans.
- Roll the mouse wheel up over the 3D image to zoom in or down to zoom out. In **2x2**, the **Zoom**
  slider controls the three slice views. In **Single** with **3D** selected, it controls the 3D view
  from 1x to 4x. The wheel can go past either end. The number beside the slider shows the actual zoom.
- To see the whole volume again, double-click the 3D image or click **Reset**. This centers the view
  and restores the starting angle and 1x zoom.

Corner icons: **Reset** (reset view), **Fast / Full** (quality), **PNG** (snapshot), **Cut** (see
[Cut-away](#cut-away)) and a **...** menu with the **Glass brain** preset and the **Axis guide** switch. While you drag, a reduced-resolution image is drawn; the full image follows on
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
| Atlas / label | Off, **Surfaces** (one per label, in the label colors) plus a **Labels...** checklist with All / None and search |

- **Composite** adds an opacity curve to the Range histogram: drag control points, double-click to add one,
  right-click to remove one. Values outside the bands are fully transparent. The preset menu offers
  **Linear**, **Tissue** and **Bright structures**.
- **Glass** style (low opacity, edge emphasis) is available for mask and atlas surfaces; the **Glass brain**
  preset in the corner menu applies it.
- Global 3D settings are in the Config tab under **Viewer > 3D view**: ray step (`viewer.view3d.step`),
  ambient light (`viewer.view3d.ambient`) and background (`viewer.view3d.background`: black, gray, white). The
  configured background applies while the Control box [background](#background) is Black; White there wins.

An image layer (or the shown scan) with a [map of N colors](#n-colors-for-labels) is drawn in 3D the way a label
layer is, with the same color for each value as in the slice views and hard borders between them. MIP and Composite
are not offered for it.

The 3D view draws a layer with its [registration](#registration) transform. Region borders, thresholds and outlines of
layers are not drawn in 3D.

### Axis guide

While a layer is drawn in 3D, a small axis guide stands in the top left corner of the 3D view and turns with the
picture. Its letters name the directions: **R L A P S I** (right, left, anterior, posterior, superior, inferior) in
subject space, and **x+ x- y+ y- z+ z-** in the scanner and raw spaces.

- Press an end of the guide to look at the volume from that side.
- Press the end that already faces you to turn to the opposite side. Zoom and pan stay.
- The L, P and I (or minus) ends are dim; put the pointer on one and its letter shows in the full color.
- A letter hidden behind a nearer one is left out until you turn the view.

**Axis guide** in the **...** menu switches it off. In a small view it is drawn smaller, and in a very small one not at
all. PNG snapshots and movies are saved without it.

![The 3D view turned to a tilted position, with the six-ended axis guide at the top left](img/3d-axis-guide.png)

*Figure: a tilted composite view with the axis guide: A, P, L, R, S and I show how the brain is turned.*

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

For developers: the 3D rendering code is `brkraw_viewer.core.render3d` (no Tk). It uses the Rust engine
(`brkraw_viewer._accel`, built from `src/accel`) when that module imports, and numpy otherwise.

## Views

The Viewer tab shows three orthogonal views of the volume: X-Z, X-Y and Z-Y (see [Layouts](#layouts) for the
other arrangements).

- **Click** a view to move the X/Y/Z position (the crosshair). With the ROI tool or a paint tool on, the crosshair goes
  to the point where you release the button (see [ROI tool box](#roi-tool-box)).
- **Mouse wheel** over a view steps through the slices of that view.
- **Shift + mouse wheel** zooms, and moves the position to the voxel under the pointer.
- The **X, Y, Z** boxes and sliders set the position directly; the boxes show voxel numbers or mm (see
  [Position](#position)).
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
when you select another scan. PNG capture uses the current range.

## Controls

The orientation controls are in the **Orientation** section at the top of the left panel, above the scan list, so they
are at hand on every tab. It is folded at first; its title shows the space in use and marks a pose chosen by hand and a
flip, for example "Orientation: subject_ras, Head Prone by hand" or "Orientation: scanner, flip X".

- **Space**: raw, scanner, or subject RAS. While a NIfTI image is part of the view the choice is
  fixed to subject RAS (see [NIfTI mode](#nifti-mode)).

While a NIfTI file is shown as the image, **Space**, **Type**, **Pose**, **Flip** and **RESET** are off: the file's
header gives its orientation. Use [**Reorient...**](#reorient-a-nifti-file) to correct it.
- **Type / Pose**: the subject type and position, chosen by hand, available when viewing subject RAS. A choice holds
  for all scans of the study until **RESET** or until you open another study, and it is
  [kept with the study](#your-work-comes-back). **RESET** takes the values that the shown scan records and ends the choice.
- **Flip** mirrors the scan along the selected axis. If the [underlay](#underlay) is a scan from the same study,
  both scans flip together. The crosshair stays on the same underlay voxel. Positions in mm from the zero point
  change sign along that axis (see [Position](#position)). Click the flip again to undo it. Files and
  conversions are not changed by it unless the Convert tab is set to use the viewer orientation.

Rodent scans of old ParaVision versions (5.1) record no subject type; the viewer takes such a scan as **Quadruped**,
as brkraw does. For a human scan without a recorded type, choose **Biped** by hand. The recorded position can be wrong
in these old scans, so also choose the Pose by hand there (a wrong pose also swaps left and right). Set the pose first,
then [register](#registration) layers to the scan.

When you change the type, the pose or a flip, or press **RESET**, this is what happens to the layers:

- A layer with a [registration](#registration) transform goes with the image.
- Labels painted on the scan, and layers read from a scan of the study, go with the image.
- A NIfTI file that [lies on a scan](#a-nifti-file-of-the-same-study) goes with that scan.
- Any other layer from a NIfTI file, without a registration transform, stays where its file puts it, so you can correct
  the pose until the scan fits the file, for example an atlas.

A registration that is on is canceled first.

The other controls:

- **Direction labels**: a checkbox in the Control box, below the crosshair settings, that writes the direction at the four edges of every slice view. In
  subject RAS the labels are **L R**, **A P** and **S I**; in the scanner space and in the raw space they are **x+ x- y+ y- z+ z-**
  (the raw space has no L/R/A/P/S/I names, so its labels name the x, y and z axes of the drawn grid). Each label follows the
  grid that is drawn (its affine), so a flipped or rotated scan shows the labels at the right edges. A small background keeps the
  crosshair from running through a label. The choice is kept in the viewer settings.
- **Crosshair**: toggle the crosshair; its color, line style (solid, dashed or dotted), width (1 to 3) and **Gap** are set beside it.
  Gap is grayed out while Crosshair is off
- **RGB**: show data whose fourth axis has three channels as color; the indicator is on only for data the
  scan declares as color, and it is off for other data
- **Zoom**: scale the slice views from 1x to 4x. In **Single** with **3D** selected, it controls the
  [3D view](#3d-view).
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
  packages). The top bar controls the converter hook for both viewing and [conversion](convert.md).
  The **Convert** tab shows whether the hook is applied. The viewer keeps the options for each hook
  and reloads the image when you apply new options to an active hook. If the options window cannot
  open, a message explains why. Point at a shortened hook name to see the full name.

The control boxes (Control, Colormap, ROI tool, Segment tool, Layers) are framed cards in a side panel on the
right of the views. Click a box title to fold or unfold it (Control, ROI tool and Layers start
open; Colormap and Segment tool start folded), and click the narrow handle at the panel's left edge
to fold the whole panel into a thin strip so the views take the full width. At the start the panel is as wide as its contents need, so no horizontal scroll bar shows when the window has room; the bar appears only when you drag the panel narrower (that width is remembered) or the window is small. The panel's width is yours to set: drag the vertical sash between the views and the panel (double-click it to reset the width to the default); the width is remembered in the viewer settings for the next start. A second, horizontal sash separates the scrolling tools area (top) from the Layers box (bottom); drag it to give Layers more or less height. When the boxes are taller
than the window, the panel scrolls with the mouse wheel. Which boxes are folded is remembered for the next start (see [Last session and presets](#last-session-and-presets)).

The **Control** box is the first box of the panel. It holds the view settings and the **Layer** frame of the selected
layer:

- **Crosshair**: the on/off toggle with color, line style, width and Gap.
- **Direction labels** (and **RGB** for RGB data).
- **Zoom**, with its number at the right end.
- **Background**: **Black** or **White**.
- **Layer: <name>**: the colormap, display range, opacity and 3D mode of the selected layer (see
  [Layers box](#layers-box)).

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
light crosshair color is drawn dark. A gray image for which you did not pick a colormap is drawn with `gray_r`
(dark on light) and turns back to `gray` on Black; a colormap you picked stays, also when it is `gray`. The choice is
part of the [last session and of presets](#last-session-and-presets).

![Three slice views on a white background with a red and blue correlation map, the color bar and the Colormap section](img/white-background-colormap-card.png)

*Figure: **Background: White**: the slice views are on white, the color bar keeps the color of the window, and the gray images, for which no colormap was picked, are drawn dark on light. The map is the seed-based correlation (as t values) of the shown EPI with a seed in the primary somatosensory cortex (S1). It was computed outside the viewer.*

## ROI tool box

The pictures under [Layouts](#layouts) show the ROI tool box in the side panel, before any ROI is drawn.

The **ROI tool** box sits in the side panel below **Colormap**. Its tools are icon toggle buttons
that decide what the mouse does on the views; exactly one tool owns the mouse at a time. The same group
holds the paint tools of the [Segment tool](#label-painting) box, so only one of crosshair, ROI, brush, eraser,
fill and lasso is on.

- **Crosshair** (default): a click moves the crosshair.
- **ROI**: the one ROI tool, a square. The button carries the word ROI and stays pressed while the tool is on. While it is on, a drag on a slice view or a mosaic tile draws (or redraws) the selected ROI; the first drag
  draws ROI1. A drag with a ROI selected redraws that ROI; with no ROI selected (the Voxel tab) a drag adds a new ROI and never
  overwrites one. With an underlay visible, you still draw ROIs on the scan only. **Draw on** applies only to
  [label painting](#draw-on). See [ROI timecourse](#roi-timecourse).
- **+ Add ROI**: adds the next ROI (ROI2, ROI3, ...) and selects it; the next drag draws it.
- **±1 slice** (checkbox right of **+ Add ROI**, in the same row): off by default. When on, an ROI also covers the slice before and after the drawn one,
  three slices in all (fewer at the edge of the volume). It follows the selected ROI and changes it at once; with no ROI
  selected it sets the thickness of the next drawing. The choice is remembered. The voxel count, the statistics, the timecourse and
  the CSV cover all slices of the ROI; the CSV names them in its `# slices:` line.
- **Delete ROI** (right end of the row) removes the selected ROI. There is no Plot button: selecting an ROI row or its tab shows its
  timecourse (the Voxel tab shows the crosshair voxel). Below the row the ROI list names every ROI of the shown grid (ROIs
  of other grids [wait](#looking-at-something-else-and-coming-back)) with its shape, voxel count and the whole **Mean** value (not cut to a few digits).
- **Brush**, **Eraser**, **Fill**, **Lasso** (Segment tool box): paint tools; the left button paints and the right button erases voxels of the
  label layer (on macOS, where the right button is Button-2, that button erases). See
  [Label painting](#label-painting).

**Drawing and the crosshair.** While you drag with the ROI tool or a paint tool, the crosshair stays. When you release
the button it goes to the point of release, and the other views and values follow. A release outside the image uses
the last point inside it. A click with the ROI tool moves the crosshair and leaves no ROI.

**Leaving a tool.** Press the active ROI or paint tool's button again or press **Esc**.
Folding the tool's box also ends it. Switching to another tool ends the stroke in progress or drops a drag in progress.
Leaving the ROI tool keeps the selected ROI.

## Layers box

The **Layers** box sits in the side panel, below the tools area. It lists the layers in draw order:
the top row is drawn last (on top). The base layer, the shown scan, is marked "(base)". It is the last row,
or the row above the underlay when one is loaded; it is drawn in the same order, and the underlay lies under
everything. In the side panel, the Layers row and the paint and ROI tools are icon buttons with tooltips, and the panel opens at a compact default width. Each row has the visibility box in its own column (narrow, first) and the name in a separate Name column: click the box to show or hide the layer, click the name to select the row. The row also has the
kind (image, label, rgb or underlay) and a **Value** column. The base row carries its marks after the name, "(base)"
and, when it is drawn in 3D, "[3D]". In a name too long for its column the middle is cut, so that its
start and its end stay, before the marks, for example "Rat_...AS_v2 (base) [3D]". Without room for that the marks stand alone, "(base) [3D]" (in a still narrower column only
"[3D]"). The tooltip of a shortened name gives the whole name.

- **Value** shows the value at the crosshair on each layer's own grid. Uncheck the [underlay](#underlay)
  in the bottom row to see the scan alone. Check it again to show the same underlay at the same place.
  The check box on the base row is disabled.
- One row of buttons sits under the list: **Register...** at its left end, and at its right end the icon buttons
  **+** (a menu), **Up**, **Down** and **Delete** (minus). Hover a button for its tooltip. The **+** menu offers **New label layer**, **Label layer** (a NIfTI file),
  **Underlay** (a scan/reco of the open dataset or a NIfTI file) and **Image layer** (a scan/reco of the open dataset or a
  NIfTI file). A click elsewhere or **Esc** closes the menu, and nothing is added.

![The Layers box: the base row reads (base) [3D] above the underlay row, each with its value at the crosshair](img/layers-box.png)

*Figure: the Layers box with the shown scan (drawn in 3D) and the underlay. There is no room for the name of the base
row, so its marks "(base) [3D]" stand alone.*
- **Register...** (0.6.1) starts [registration by hand](#registration) of the selected layer. It is off when no row
  is selected, when the selected row cannot be registered (the shown scan, the underlay, an rgb layer) and while a
  registration is on. Its tooltip says why, for example "Select an added image or label layer first" or "registration
  is on: Apply or Cancel first".
- Right-click a layer row (0.6.1; on macOS also Control-click) for **Register to the scan...**, **Save transform...**,
  **Load transform...**, **Save layer on the scan's grid...** and **Clear transform**, see [Registration](#registration).
  The menu of the underlay row starts with **Remove underlay**.
- A label layer has its **Fill** and **Borders** switches, and an image layer above the base its **Threshold** line, in
  the Layer frame; see [Region borders](#region-borders-of-label-layers) and
  [Threshold](#threshold-of-an-image-layer).
- To choose a grid for painting, click the name of the scan or the checked underlay. An added image layer
  cannot set [**Draw on**](#draw-on). To keep painting on an earlier label, select its row.
- **New label layer** in the **+** menu adds an empty editable label layer ("Label 1", "Label 2", ...) and
  selects it.
- **Up** and **Down** change the draw order of the selected layer by one step. They are disabled
  for the base layer and at the ends of the list.
- **Delete** removes the selected layer or the underlay; a label layer with unsaved paint edits asks first. The
  base layer cannot be deleted.
- To change how an image looks, select its row and use the **Layer** frame of the **Control** box
  (titled `Layer: <name>`). The scan and the underlay each have their own colormap, range, opacity and
  interpolation. Changes affect only the selected image. RGB layers have their own colors, so **Colormap**
  and **Range** are disabled for those rows.
  - **Colormap**: a drop-down of the built-in and your own maps. For a label layer the frame says
    **Label table** instead (or **Custom** with the file name after loading one), and **Load table...** reads a color look-up table (ITK-SNAP `.txt`, FreeSurfer ColorLUT,
    BIDS `dseg.tsv`, 3D Slicer `.ctbl`, or the viewer's `.json`); see [Label painting](#label-painting).
  - **Volume** / **Scan** (beside the Range label): what the Range histogram and its span come from. **Volume** (the default)
    is the shown volume; **Scan** is all frames of the scan, computed once and then kept ("computing..." shows while it runs).
    The window you set is kept. In a preview **Scan** is off (its tooltip says "needs Full load"); it is also off for a layer
    or underlay of which only the first volume is loaded.
  - **Range**: a histogram of the layer's values with two draggable handles, **Min** / **Max** entries, a preset
    drop-down (Auto 1-99 %, 0.5-99.5 %, Full range) and **Auto**, which keeps the automatic window. **Min** and **Max**
    always show the range in use; with Auto the numbers are gray and follow the scan and the frame. A **Min** that is not below
    **Max**, or text that is not a number, shows a message and changes nothing.
  - **Opacity** has the same name on every row. Drag the slider or type a percentage. To see more of the
    [underlay](#underlay), lower **Opacity** on the scan row. To fade the underlay, lower it on the underlay
    row. The field is disabled when no row is selected. For an RGB base image, you can adjust **Opacity**
    only while an underlay is visible.
  - **3D**: how the layer is drawn in the [3D view](#3d-view). The underlay has no **3D** control.

The list follows layers added or removed in the GUI, through the
[Python layers API](../dev/hooks.md) (provisional) and on a scan reload.

### Region borders of label layers

(0.6.1) With a label layer selected, the Layer frame of the **Control** box has a row **Draw** with two switches:

- **Fill** (on by default): the colored regions, with the layer's opacity.
- **Borders** (off by default): lines where the label number changes, about one screen pixel wide at any zoom. The line
  lies inside the region, two touching regions share one line, and the edge of the image has none. Hidden labels count
  as background.

The switches are independent: switch **Fill** off and **Borders** on to see a map under the region outlines. While
**Borders** is on, the row **Lines** chooses **Label colors** (each label's own color) or **One color**; click the color
square to choose it. The chosen color is kept when you switch **Borders** off and on. Border lines are opaque and lie
above every layer, whatever the order in the list; the crosshair and ROI outlines stay above them. The check box of the
row in the **Layers** box hides them with the layer. They are drawn in the slice views, the mosaic, screenshots and
movies (at the export size), over an underlay too, but not in 3D. To undo, switch **Borders** off and **Fill** on. The
labels, their statistics and saved label files do not change.

### Threshold of an image layer

(0.6.1) With an image layer above the base selected, the Layer frame has one line:

- **Threshold**: a number, 0 or more, compared with the absolute value of the layer, so it acts on both signs of a
  [negative map](#colormaps). Empty (the default) is off. Press Return or leave the field to apply it.
- **fade** or **hide**: what happens below the threshold. **fade** (the default) multiplies the opacity by
  (|value| / threshold) squared; **hide** draws nothing. At and above the threshold the layer has its own opacity.
- **Outline**: a line one screen pixel wide around what is at or above the threshold, black unless an extension set
  another color. It lies above the layer and below region borders.

It shows in the slice views, the mosaic, registration, screenshots and movies, over an underlay too, but not in 3D. An
extension can compare the values of another image layer instead, for example color an effect by its t value (see
[Viewer API](../dev/viewer-api.md#apilayers)); the number you type is then compared with that layer. If that layer is
removed, the threshold is switched off and the status bar says so. To undo, empty the field and clear **Outline**. The
threshold changes the picture only: values at the crosshair, statistics, saved files and conversions stay as they are.

## Colormaps

Each color setting is in one place:

- The **Layer** frame of the **Control** box holds the everyday settings of the selected layer: **Colormap**, **Range**
  (histogram, **Volume** / **Scan**, **Min**, **Max**, the presets and **Auto**), **Opacity** and **3D**.
- The **Colormap** section below Control holds the rest: the negative map, the color strip with its numbers, the color
  bar switch and the colormap editor. It is folded at first, and it follows the selected layer, whose name it shows.
  For a label or RGB row it says why there is no map to set. To use a negative map on the underlay,
  select its row in **Layers** and check **Negative** in **Colormap**.

In the Colormap section:

- **Negative**: tick it to draw negative values with a second map, with its range in **Low** and **High**. The labels of
  the Layer frame then read **Colormap (+)** and **Range (+)**. Values at or above the positive **Min** take the
  positive map. Values at or below minus the negative **Low** take the negative map. Everything between is transparent.
- The negative **Low** and **High** are magnitudes (0 or more): with Low 2 and High 8, the values -2 to -8 run through
  the map. With **Negative** on, the positive range starts at 0 or more too.
- **Copy range + to -** and **- to +** copy one range to the other side.
- The strip shows the result; the checkered part is transparent.
- **Color bar on the main window**: shows the [color bar](#color-bar) right of the views. It works with the section
  folded too.
- **Save color bar...**: saves the color bar as a PNG picture, see [Color bar](#color-bar).

Press Return or leave a field to apply a typed range. When you first switch **Negative** on, both sides start
with the same range unless **Min** is 0. In that case, **Min** stays at 0 and the negative **Low** starts above 0.

With **Negative** off, one map covers Min to Max. In an added image layer, values below zero are not drawn while Min
is 0 or above. The scan and the underlay both keep their negative values. The settings of the base row affect
only the scan.

The 3D view draws both sides too. The built-in maps include `reds-w`, `blues-w`, `greens-w`, `grays-w`, `purples-w`
and `hot-w`, which start at white, and `cool`, `spring`, `summer`, `autumn`, `winter`, `copper` and `bone`.

![A positive and negative correlation map on three slice views, the color bar and the Colormap section](img/colormap-card.png)

*Figure: Seed-based correlation (as t values) of the shown EPI with a seed in the primary somatosensory cortex (S1), drawn over the anatomical underlay. The map was computed from that scan outside the viewer and loaded as a layer; the
viewer shows such maps, it does not compute them. It is one scan with a simple preprocessing, an example of the display
and not a result. The Layer frame holds **Colormap (+)**
`reds-w` and **Range (+)** 5 to 40; the Colormap section holds **Negative** `blues-w` with magnitudes 5 to 12, the strip
with its checkered transparent part and **Color bar on the main window**, so the bar stands right of the views.*

### Color bar

The color bar stands right of the views, with ticks and values, High at the top.

- It is as high as the views. The Timecourse panel takes the full width below it.
- It has the color of the window, also when the views have a white or a black [background](#background).
- The bar follows the selected layer. Select the underlay row in **Layers** to see its color bar. With no row
  selected, the bar shows the scan's colors. Label and RGB rows have no color bar. Neither does an image
  drawn with the `labels` map or a [map of N colors](#n-colors-for-labels).

**Save color bar...** in the Colormap section, or the capture icon at the lower right of the bar, opens a small window.
The button works also when the bar is switched off.

- **Width** and **Height** in pixels, whole numbers from 8 to 10000. At first they are the size of the bar on the
  screen, or 64 x 512 when it is not shown. A picture wider than high has a horizontal bar, with Low at the left.
- **Numbers**: the ticks and their values. Without them the colors alone fill the picture.
- **Background**: **Window color** (default), **White**, **Black** or **Transparent**.
- A preview shows the result. **Save** asks for a file name and writes a PNG of exactly the given size.

A size that is out of range, or too small for the numbers, shows a message and saves nothing.

![The Save color bar window with Width, Height, Numbers, Background and the preview](img/color-bar-save.png)

*Figure: the **Save color bar** window at 64 x 628 pixels with **Numbers** on and **Window color** as background; the
preview shows the bar of the two maps.*

### Colormap editor

**Edit colormaps...** in the Colormap section opens the colormap editor. It saves a new map; it does not change a
built-in one. It makes two kinds of map: **Stops** (a continuous scale) and **Labels (N colors)** (see
[N colors for labels](#n-colors-for-labels)).

For a map with **Stops**:

1. **Start from**: the map to copy. **Name**: the name of your map (1 to 64 letters, digits, blanks or
   `- _ . ( ) +`, not starting with a dot, not ending in `.pair`, and not the name of a built-in map).
2. **Stops**: each stop has a position from 0 (Low) to 1 (High) and a color (click the color square to change it).
   **+ Add stop**, **Remove** and **Reverse** edit the list; a map has 2 to 32 stops.
3. **At Low**: **Map color** (the color of the map), **White** or **Transparent**.
4. **Steps**: **Smooth**, or **Steps** with a number from 2 to 64 for that many equal bands of one color each.
5. **Save** saves the map under **Name**. **Save as pair...** saves two maps, `<name>-pos` (the map in the window) and
   `<name>-neg` (made from the map you choose under **Negative side from**), for the two sides of a signed layer. A
   built-in map chosen for the negative side takes the **At Low** and **Steps** of the window.

The editor asks before it replaces a saved map. Saved maps are listed after the built-in maps in the **Colormap**
drop-downs; pick the map there to use it. They are kept in the BrkRaw config folder under
`viewer/colormaps/`, one `<name>.json` file per map (a pair adds `<name>.pair.json`). Copy a file to use the map on
another computer; the viewer reads the folder at start.

![The colormap editor in the Stops kind: a preview of the map, the list of stops, At Low and Steps](img/colormap-editor.png)

*Figure: the colormap editor starting from `reds-w` with the name `my-map`: the preview with its stop markers, the stops with **+ Add stop** and **Reverse**, and **At Low** and **Steps** at the right.*

### N colors for labels

For an atlas or another image of whole numbers you need many colors that are easy to tell apart. Choose **Labels (N
colors)** in the editor:

1. **N**: the number of colors, 2 to 1024.
2. Press **Random colors**; press it again for another set. **Seed** names the set: the same seed and N give the same
   colors again.
3. Click a color in the preview to change it.
4. **Save** keeps the map under **Name**.

Up to 24 colors, any two differ clearly. With more colors, only neighbors in the list are sure to differ clearly.

The colors are given out in index order: the smallest label number in the image takes the first color, the next
number present takes the second, and so on, so gaps in the numbers use no color. With more labels than N the colors
start over.

- **For an image layer** (or the shown scan) whose values are all whole numbers, a saved map of N colors is offered in
  the **Colormap** drop-down of the Layer frame. Values of 0 or below are not drawn. It has no display range, and the
  3D view shows the same colors.
- **For a label layer**, select it and press **Random colors...** in the Colormap section. The editor opens with N set
  to the number of its labels. **Apply to labels** gives these colors to its label table in index order; the names
  stay, and one **Undo** takes it back. The views, the 3D view and the [Labels tab](#labels-tab) follow at once.

![The colormap editor in the Labels kind with 12 random colors and the Apply to labels button](img/colormap-editor-labels.png)

*Figure: **Labels (N colors)** with N = 12, its seed and **Random colors**; **Apply to labels** colors the label layer
the editor was opened for.*

![The atlas labels on the three slice views in the twelve new colors, also in the label list and the plot](img/labels-random-colors.png)

*Figure: the same labels after **Apply to labels**, with the Colormap section showing their color strip and **Random
colors...**. The labels are those of the Waxholm Space rat atlas (version 4.01,
CC BY 4.0), registered to this scan for the picture, resampled to it and grouped into fewer regions; see
[Papp et al., NeuroImage 2014](https://doi.org/10.1016/j.neuroimage.2014.04.001) and [Kleven et al., Nature Methods 2023](https://doi.org/10.1038/s41592-023-02034-3).*

## Underlay

To see anatomy behind a functional scan, open **+** in the [Layers box](#layers-box), choose **Underlay**
and pick a scan and reco or **NIfTI file...**. You can also right-click a scan, reco or NIfTI file in the
left panel and choose **Use as underlay**. There is one underlay. It stays until you choose another one
or remove it. The viewer uses the first 3D volume and warns if the images do not overlap.

- To compare scans at the same place, left-click another scan in **Scans**. The underlay picture stays in
  place. Its name and **Value** at the crosshair stay the same in the bottom row of **Layers**.
- To adjust either image, select its row. Each image has its own colormap, range, opacity and interpolation.
  The scan starts at **60 %** opacity over an underlay unless the study has a saved value, which the viewer restores.
  Lower **Opacity** on the scan
  row to see more of the underlay. Replacing the underlay keeps the scan's current opacity.
- To see the scan alone, uncheck the underlay row. Check it again to bring the underlay back at the same place.
- To remove it, right-click its row and choose **Remove underlay**, or select the row and click **Delete**.
  The scan returns to the opacity it had before you added the underlay.
- To paint a label while the underlay is visible, choose the scan or the underlay in [**Draw on**](#draw-on).
  ROIs always use the scan. The voxel timecourse and ROI statistics also come from the scan.

When you [show a NIfTI file](#a-nifti-file-while-a-scan-is-open), the underlay stays if the file is in the
same space. Otherwise it waits and comes back with the scan.

Extensions can set the underlay with `viewer_api.set_underlay`. Their slice overlays (`viewer_api.overlays`)
appear over it on the slice they were set for. The viewer resamples them only for display.
See [Viewer API](../dev/viewer-api.md#underlay).

## Registration

(0.6.1) Registration places an image or label layer on the scan by hand. Select the layer in the **Layers** box and
press **Register...**, or right-click its row and choose **Register to the scan...** (an extension can also start it).
It is not offered for the shown scan or the underlay.

![Registration by hand: scan 9 as an image layer over scan 11, with the frame on three slice views and the Registration box at the right](img/registration.png)

*Figure: registration by hand of scan 9, an image layer, over scan 11. The pointer is in the turn zone of the X-Y view
(hint **Turn**) and the layer's box around the circle is filled. The bar with **Apply** and **Cancel** is over the views,
and the **Registration** box at the right is in the place of the ROI tool and Segment tool boxes.*

While it is on:

- The views switch to the 2x2 layout and the layout icons are off. A bar over the views reads
  "Registration: <layer> to <scan>" with **Apply** and **Cancel**.
- The **Registration** box takes the place of the ROI tool and Segment tool boxes. Painting and ROI drawing are off.
  The **Registration** box is seen only while a registration is on; **Apply** or **Cancel** closes it.
- Each slice view shows a yellow frame around the layer's box, with squares on its corners and sides, a circle in the
  middle and a small cross. The cross is the turning point: the center of the layer's box. Where you press decides what
  a drag does:

| Press | Drag |
|---|---|
| inside the circle | moves the layer |
| outside the circle, inside or outside the frame | turns it about the cross |
| on a side square | stretches one direction |
| on a corner square | stretches both directions |

- Each view moves and stretches the layer in its plane, and turns it about the axis perpendicular to the view.
- The zone under the pointer is filled with a transparent color: the circle for a move, the layer's box around the circle
  for a turn (a square grows instead).
- A hint beside the pointer says **Move**, **Turn**, **Stretch** or **Stretch both**. During a drag it gives the change
  since the press:

| Hint | Value |
|---|---|
| "Move +1.20, -0.40 mm" | mm to the right and up in this view |
| "Turn +12.3 deg" | degrees; + is counterclockwise as seen in the view |
| "Stretch 104 %" or "Stretch 104 %, 98 %" | size in percent; two values for a corner |

- Hold **Shift** for finer steps; the hint then ends with "fine".
- **Ctrl+click** (Command-click also works on macOS) moves the crosshair; while the key is held, the hint and the fill
  are hidden. The wheel steps through slices and zooms as usual.
- The fields **Move mm**, **Turn deg** and **Size %** (x, y, z, about the center of the layer) agree with the frame;
  type a value and press Return.
- **Undo** (or **Ctrl+Z**) and **Redo** (**Ctrl+Y** or **Ctrl+Shift+Z**) step through the actions; one drag is one
  action. **Reset** removes the whole transform.
- **Fit to** and **Fit** put the center and box size of the layer on **the scan** or on another label layer (a mask).
- An extension may add its own button, for example for an automatic step; its result is one action that you can correct
  or undo.

**Apply** keeps the transform with the layer. **Cancel** puts back the one from before. **Esc** during a drag drops the
drag; otherwise it cancels the mode and asks first when there are changes. Showing another scan, showing a NIfTI file
in place of the scan, or removing the layer cancels too. Then the layout, crosshair and zoom from before come back, and the layer is drawn aligned
everywhere: slice views, mosaic, 3D, screenshots and movies. The value at the crosshair and the label statistics read
it at its new place.

The layer's file and array are never changed. An applied transform is kept with the study's
[work](#your-work-comes-back); it is not part of the last session or a preset. To use it elsewhere, use (in the box, or in the right-click menu of the layer):

- **Save transform...** / **Load transform...**: a JSON file with the 4x4 matrix (layer world to scan world).
- **Save layer on the scan's grid...**: a new `.nii.gz`, resampled once from the original (nearest for labels; for
  images as the layer's own interpolation), 0 outside the layer.

To undo after **Apply**, choose **Clear transform** in the right-click menu. A label layer that has a transform cannot be
painted until you clear it (the **Layers** box says "Has a transform: painting is off."); **Save label...** writes such a layer as
it was, without the transform.

## NIfTI mode

The Load menu has **Folder (NIfTI)...** and **File (NIfTI: .nii, .nii.gz)...**. The files are listed in the tab
**NIfTI** of the left panel. An open dataset stays open: the scan, its layers, ROIs, view and settings stay, and the
shown image does not change.

- The tab **NIfTI** holds a **file navigator**: a tree of the NIfTI files in the folder and its subfolders with the
  columns **Name** and **Dims**, read from the headers only, and the Status panel below it. Right-click the list header
  to switch the optional columns **Frames** (on by default), **Voxel** and **TR** on or off; the chosen columns and their
  widths are kept. A name that its column cuts is shown whole in a tooltip.
  Opening a single file lists its folder with that file selected. Without a dataset the file is shown at once; with one
  it is only selected.
- Changing the tab changes the list only, never the image. The cards below the lists describe the image that is shown.
- To browse files, left-click a file in **NIfTI**. When you go from one file to another this way, the added
  layers and labels stay. The underlay stays if the file is in the same space. Otherwise it waits and comes
  back when you return to its space.
- While a scan is shown, a single click selects the file and leaves the scan in view. To show the file in
  place of the scan, double-click it, press Return or choose **Show as image**.
- Right-click a file for **Show as image**, **Add as image layer**, **Add as label layer** and **Use as underlay**. An
  entry that cannot work now is gray and says why, for example "(already shown)" or "(no image shown)". The **+** menu
  of the Layers box also takes **NIfTI file...** as image layer or underlay.
- To go back to a scan, choose it in the tab **Scans** or press **Back to scan N** at the top of the tab **NIfTI** (see
  [Looking at something else and coming back](#looking-at-something-else-and-coming-back)).
- The **x** button right of the tabs (**Close the NIfTI folder**) empties the tab. If a file of the folder is shown, it
  is closed and the open scan returns, or the view is empty without a dataset. Closing or opening a dataset does not
  close the folder; opening a dataset switches the list to the tab **Scans**.
- Alignment is in world space (RAS, mm): a NIfTI is placed by its own affine (the sform when its code is above 0, else the qform) and a Bruker
  scan by its subject RAS affine; a [NIfTI file of the same study](#a-nifti-file-of-the-same-study) added to a scan is laid on its scan instead. Each image is read at the world position of the crosshair; no file is resampled and the values do not change.
  A [registration](#registration) transform is applied on top of a layer's affine.
- While a NIfTI is part of the view the **Space** choice is fixed to subject RAS (the radio buttons for raw and scanner are
  disabled, with a tooltip saying so); a scan shown at the time is reloaded in subject RAS.
- A NIfTI file added to a scan locks **Space** only; a file shown as the image also locks the other
  [orientation controls](#controls). While a NIfTI is part of the view the session and presets leave **Space** and
  **Flip** alone: a preset does not change them, and closing the viewer keeps the values saved earlier.
- When a NIfTI file is opened, the view settings stay as they are (background, layout, panels, crosshair, colormap,
  negative map, opacity). The range starts at Auto for the new image; a range restored from the last session is applied
  to the first image shown, when it overlaps the data. See
  [what stays when you return to a scan](#a-nifti-file-while-a-scan-is-open).
- A label NIfTI with a `*_dseg.nii.gz` name takes its names and colors from the `dseg.tsv` beside it, otherwise from the viewer's label sidecar.
  A warning shows when an added image and the scan do not overlap in world space.
- The status rows describe the NIfTI (dimensions, frames) instead of the scan.

The ROI list keeps its column headings when it holds no ROIs. An empty ROI list and an empty Segment table keep a white body with the hint shown inside it.

## Reorient a NIfTI file

Use **Reorient...** when a NIfTI file has a wrong orientation in its header, for example because a wrong subject
position was entered before it was converted. Show the file as the image ([NIfTI mode](#nifti-mode)), open the
**Orientation** section at the top of the left panel and press **Reorient...**. The button is gray for a scan, and
while another image is shown over the file (close that one first); its tooltip says why.

**Reorient...** never changes the original file. The window names the file and lists the layers and ROIs
that move with it. An underlay shared with the scan stays in place. An underlay added to the file moves
with it in the preview. Drawings of extensions
cannot go with it, and the window says so. Every change is shown in the views at once, and a line says what it does:
**no change: the orientation in the file**, **mirror: left and right swap** or **no mirror (rotation or permutation
only)**. The file is turned or mirrored about the center of its grid; the voxel values do not change. Only the tab that
is open counts.

- **Pose correction**: choose for **Made with** the subject type and position that the file was converted with, and for
  **Actual** the ones that are true.
- **Axes**: in **Data axes point to**, type where the data axes really point, as three letters such as `RAS` or `LPI`
  (**in the file:** shows what the header says), and tick **R-L**, **A-P** or **S-I** under **Then flip** to mirror.

Then choose one of:

- **Save as...**: writes a new NIfTI file (by default `<name>_reoriented.nii.gz` beside the original) with the same
  data and a corrected sform and qform, and a `.json` file beside it that records the correction. Choose an unused
  name. The viewer opens the new file with your layers, unsaved labels and ROIs still on it.
- **Apply to view only** writes nothing. The viewer remembers the correction until you close the program.
  When you return to the file, the correction turns only the file. The underlay stays in place, whether it
  comes from a scan or a NIfTI file. The status says **orientation corrected (not saved)**.
  A layer or underlay read from the file uses the file as it is. The exception is a layer on the very grid
  of the shown file (a mask of it, or the file itself), which goes with the correction.
- **Cancel** (also **Esc** or closing the window): the view is as it was before the window opened.

If the window does not open, the status line says why: finish or cancel a [registration](#registration) first, or wait
until a layer or your work has finished loading or saving, then try again. If saving fails, the message names the reason
(full disk, no permission); choose another folder.

**Reorient...** is for the header of one NIfTI file, in 90 degree steps. The **Orientation** controls
([Controls](#controls)) change how a Bruker scan is shown, and [**Register...**](#registration) moves a layer onto a scan
by hand. **Caution:** a wrong side (left for right) is not seen in the picture, so check it against something whose side
you know.

## Looking at something else and coming back

While one study is open, looking at another image does not cost you your work.

### A NIfTI file while a scan is open

Open the file or its folder (see [NIfTI mode](#nifti-mode)), then look at it in one of two ways:

- **As a layer on the scan**: right-click the file and choose **Add as image layer** or **Add as label layer** (or **Use
  as underlay**). The scan stays shown with its layers and ROIs. The Space turns to subject RAS, so ROIs may wait (see
  below).
- **As the image**: **Show as image** (or double-click, or Return). The file takes the place of the scan. The viewer
  asks nothing, because nothing is lost.

The underlay stays visible if it shares the file's space. Otherwise it waits until you return to the scan.
The scan's own layers, unsaved labels and ROIs wait too. The status line says what waits, for example
"Scan 5 waits with 2 layers and 1 ROI". If you add layers or paint labels on the file, left-click another
file to keep them while you browse.

To return, click **Back to scan 5** in this example or choose the scan in **Scans**. Its layers, labels and
ROIs return, along with any waiting underlay. The viewer restores the reco, Space, slicepack, zoom and frame
(a [preview](#preview-and-full-load) has only the first frame). If you moved the crosshair on a shared
underlay, you stay at that place. When you return to a scan, the viewer removes layers you added to the
file and asks first about [unsaved labels](#the-question-about-unsaved-labels) on those layers.

### A NIfTI file of the same study

A NIfTI file made from a scan of the open study, for example a mask, a map or a converted image, lies on that scan when
you add it as an image layer, a label layer or the underlay. It follows that scan's subject type, position and flip, also
when you change them later with the [Controls](#controls), so it stays on the anatomy. When this moves the file from
the place its header gives, the status line says **On the grid of scan N: follows the position.**

Which file counts: one with the grid of a scan of the study, that is the same matrix (axes may be stored in another order
or direction) and voxels at the places brkraw writes for that scan, in raw, scanner or subject RAS with any subject
position. When the grid fits in more than one way, a file stored in the scan's own voxel order is still taken when it
was written in raw, scanner, the recorded position or the position now set; otherwise it stays where its header puts it.

A file that belongs to no scan (another matrix, voxel size or place, for example an atlas) lies where its own header puts
it and does not follow the position. A layer added to a NIfTI file that is shown as the image also lies where its own
header puts it, unless it is on the very grid of that file (the same matrix and the same place in the header, for example
a mask of it). Such a layer lies on the file, also when [**Reorient...**](#reorient-a-nifti-file) has corrected it.

Known limit: while converter hook options that turn the image are on, a file of a scan other than the shown one is not
recognized and stays where its header puts it. Show its scan first; if the file is already added, remove it and add it
again.

### ROIs, layers and the underlay between scans

When you choose another scan or reco of the study, the added layers and labels stay. The underlay keeps its
name, value and picture, and you stay at the same place on it. A label keeps the grid you drew it on.
To continue painting, select its row in **Layers** and check [Draw on](#draw-on) for the voxel size it needs.

A layer is drawn where its own affine puts it, with its [registration](#registration) transform on top.
A subject type and pose chosen by hand hold as well:
the next scan is shown with them, not with its recorded ones. A change of type, pose or flip takes registered layers,
painted labels, layers read from a scan and [NIfTI files that lie on their scan](#a-nifti-file-of-the-same-study) along
with the image (see [Controls](#controls)).

An ROI belongs to the grid it was drawn on: the matrix size and the position in the scanner.

- On another scan or reco with the **same grid** the same ROIs are shown, and their timecourses and statistics are
  computed again from the new data.
- On another grid they **wait**. They are not deleted, and nothing is moved to another grid: no ROI is shifted or
  resampled. The ROI tool box says how many wait and where, for example "2 ROIs wait on scan 5". Go back to that grid
  and they return with their shape, slice, thickness and color. ROIs that you draw meanwhile get new numbers.
- A change of flip, slicepack or converter hook follows the same rule. After a change of **Space** the ROIs keep their
  place in the image when they fit the new planes; otherwise they wait until you set the Space back.
- ROIs of scans and ROIs of NIfTI files are kept apart, also when the grids are the same. Two files with the same grid
  show the same ROIs.

**Caution:** layers and ROIs that stay from one scan to another are right only while the animal did not move between the
scans. Check their position on each scan before you use the numbers.

### When things go, and when the viewer asks

- **Closing the dataset or opening another one** removes from the screen every layer in the **Layers** list, the layers
  that wait behind a shown NIfTI file, the underlay and all ROIs, shown or waiting. What is
  [kept with the study](#your-work-comes-back) comes back when you open it again.
- **A NIfTI file shown over a scan when you close the dataset** stays, with its own layers, the ROIs shown on it and a
  NIfTI underlay. What waits behind it goes from the screen. Opening another dataset closes the file, with its layers.
- **Opening the same dataset again** keeps the layers in the list, and the kept ROIs and underlay come back. With
  `viewer.work.keep` off, the underlay and all ROIs are dropped. If a file is shown, it is closed with its own layers,
  and the layers that wait behind it leave the list (kept ones come back).
- If the dataset cannot be opened, the present one stays as it was (labels that you discarded at the question below
  stay discarded).
- **Without a dataset**, ROIs of a file wait while another file is shown. Closing the file or the NIfTI folder deletes
  the ROIs of all files. The first dataset you open does not delete them; they wait.
- The viewer asks about [unsaved labels](#the-question-about-unsaved-labels) before you close the dataset, open a
  dataset (also the same one again) or close the window (the question also names waiting layers), before closing
  a file would drop painted layers, and when you delete such a layer. **Discard** removes those labels at once.
  **Cancel** changes nothing.

## ROI timecourse

The **Timecourse** panel sits directly under the views of the Viewer tab, in a resizable split (drag the sash between them). A strip over
its whole width at its top edge folds and unfolds it, like the handle of the right side panel; folded, only the strip stays and the views
take the height. It is folded until the first ROI is drawn and then unfolds by itself.

Tabs at the top of the panel (real tabs; the ROI color and the close mark are inside the tab):

- **Voxel**: the timecourse of the voxel under the crosshair.
- **ROI1, ROI2, ...**: one tab per ROI of the shown grid, with the ROI color in the tab and a close mark (**x**) in the same tab that deletes that ROI. Closing a tab falls back to the Voxel tab. With many ROIs, when the tabs do not fit, a button at the right end of the strip shows how many are hidden and opens a list of all of them; the mouse wheel over the strip steps through the tabs.
- **Labels**: the mean timecourse of each label, see [Labels tab](#labels-tab). It stands after **Voxel** while there
  is a label layer.
- **+** (the last tab): adds the next ROI, the same as **+ Add ROI** in the ROI tool box.

Drawing an ROI:

1. Press the **ROI** toggle in the [ROI tool box](#roi-tool-box).
2. Press in a view (or a mosaic tile) and drag: a square is drawn between the two corners of the drag.
3. Release the button: the ROI is set on the slice shown in that view, the crosshair goes to the release point, and its tab shows the mean of the voxels inside it for each frame.
   The plot shows the mean and a shaded band of the standard error ("mean ± SEM" stands at the lower right of the plot while the band is
   drawn) and a marker for lost frames. The plot takes the whole height of the panel. One column at its right holds the statistics as
   a table (voxel count n, temporal mean and SD, min and max of the mean, tSNR; the names have tooltips), the **Y axis** choice
   (**Auto**, or **Manual** with min and max: Return or leaving the field applies it; there is no Apply button) and **Export CSV**.
   In a low panel the table uses two pairs of columns; what does not fit is in its tooltip. The frame axis shows whole frames only.
   The status line then says how many voxels the ROI has (for example "ROI2 drawn: 77 voxels in 1 slice.").
   For 3D data (no frames) the tab shows the statistics read-out instead of a line.
4. Drag again: the drag redraws the selected ROI (ROI1 at first) and the panel updates at once. With no ROI selected (the Voxel
   tab) a drag adds a new ROI instead. To draw another ROI press **+** (or **+ Add ROI**), then drag.
   With **±1 slice** on, the ROI covers three slices and its numbers and CSV count all of them.
5. Press **ROI** again or press **Esc** to return to the crosshair tool.

**Export CSV** in the column writes the shown timecourse as CSV, and the capture button saves the plot as PNG. Clicking the plot moves to that frame.

Limits: ROIs are squares drawn on one slice of one view (three slices with **±1 slice** on). They are not written to a file; they are kept with the study (see [Your work comes back](#your-work-comes-back)). Values that are not finite are left out of the mean.
Python access is described under [Viewer hooks](../dev/hooks.md) (provisional). The plot windows of
extensions (`viewer_api`) are separate windows.

### Labels tab

The **Labels** tab shows the label layer of the Segment tool (the selected one, or the one painted last); otherwise
the one shown last, or the top label layer. **Plot** in the Segment tool box unfolds the panel and selects the tab.

- Left (or above the table in a narrow window): one row per label with a checkbox, its color, its name and its voxel
  count; a name that does not fit ends in "..." and shows whole in its tooltip. Unticking hides it from the plot, the table
  and the export; the labels on the image are not changed.
- Middle: **Overlay** (all labels in one plot) or **Stack** (one plot per label), the y axis control and the plot with
  a band of mean +/- 1 SEM.
- Right: a table (label, n, mean, SD, tSNR) and **Export CSV** of the ticked labels.

For a label layer with a [registration](#registration) transform the statistics use the labels where they are drawn.

Data with a single volume show the table only. In a [preview](#preview-and-full-load) the tab shows
**Full load needed**.

![The Labels tab under three slice views with atlas labels: the plot of the label means, the list of regions and the table](img/labels-tab.png)

*Figure: the **Labels** tab in **Overlay**. The labels are those of the Waxholm Space rat atlas (version 4.01, CC BY 4.0), registered to this scan for the picture, resampled to it and grouped into fewer regions; see [Papp et al., NeuroImage 2014](https://doi.org/10.1016/j.neuroimage.2014.04.001) and [Kleven et al., Nature Methods 2023](https://doi.org/10.1038/s41592-023-02034-3).*

![The Timecourse panel with the ROI1 tab: the plot of the mean, its statistics and Export CSV](img/roi-timecourse.png)

*Figure: the Timecourse panel with the ROI1 tab. The statistics table (Voxels, Mean, SD, Min, Max, tSNR), the Y axis choice and Export CSV form one column at the right of the plot. The ROI tool is on and the status line says "165 voxels in 1 slice".*

![Two ROIs on the X-Y view and the Timecourse panel with the ROI1 and ROI2 tabs](img/roi-timecourse-add-roi.png)

*Figure: after **+ Add ROI** and a second drag, the panel has a tab per ROI, each with its color and close mark, and the status line reports the voxel count.*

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
- **Format**: APNG (lossless, default) or GIF. GIF keeps up to 256 colors and the dialog warns when it reduces them. There is no MP4.
- **Scale**: whole-number enlargement. Frames are rendered at the data's native pixel grid and enlarged by whole-pixel replication only;
  there is no interpolation and the smooth display option does not apply.

**Save...** asks for a file name and exports with progress; **Cancel** stops it.

The crosshair in a movie has the color chosen in the viewer (0.6.1). In the mm [position](#position) choices a slice
movie carries the slice title, and a mosaic movie always titles its tiles. Region borders are drawn at the export size.

![The Save movie dialog over the viewer, with View, Axis, Range, fps, Format and Scale](img/save-movie-dialog.png)

*Figure: the Save movie dialog.*

In a preview (only frame 0 held) the dialog leaves **Frame** out of the **Axis** list (tooltip "needs Full load"), and movies on
X, Y and Z can be saved. **Save movie** never starts a Full load: press **Full load** first for a Frame movie.

## Extensions

The **Extensions** menu in the top bar, right of the Hook controls, lists the installed viewer extensions. Picking one opens it in
its own window; picking an extension whose window is open raises that window. Disabled entries are grayed out in the menu.
Install or remove extensions with the [Plugin manager](plugins.md). Extension authors: see [Viewer API](../dev/viewer-api.md).

![The Extensions menu open over the viewer, with Install extensions... and Reload](img/extensions-menu.png)

*Figure: the Extensions menu; with no extension installed it shows "No extensions installed", Install extensions... and Reload.*

Screenshots on this page use the BOLD-EPI scan of PV5.1 data from
[BrkRaw/brkraw-dataset](https://github.com/BrkRaw/brkraw-dataset), CC BY 4.0, UNC CAMRI. Most window pictures show it
over the RARE scan of the same study as underlay, in subject RAS with Type **Quadruped** and Pose **Head Prone** chosen
by hand (nose A, back S).

## Label painting

Open **Segment tool** in the side panel to paint labels in a slice view or on a mosaic tile. The name above
the label table tells you which layer you are editing. You can add, remove or rename a label, change its
**Color**, **Plot** its timecourse, **Import labels...** or **Save label...**.

### Draw on

In **Segment tool**, you can draw only on the scan or the checked [underlay](#underlay). **Draw on**
shows each available image's voxel size. To trace anatomy on the underlay, check it in **Layers**,
choose it in **Draw on**, select **Brush** and drag in a view. A new label takes the grid of the image
you draw on. An added image layer can supply threshold values for [Only values between](#only-values-between).

- If the selected label limits **Draw on** to images on its grid, click the name of the scan or the
  checked underlay in **Layers** to switch grids. On a different grid, your next stroke starts a new
  label layer. The earlier label stays as you drew it.
- To continue an earlier label, select its row in **Layers** and paint. The label stays when you choose
  another scan. If no image on the label's grid is available, drawing on that label is disabled. The
  **Segment tool** box shows the voxel size you need. Bring back the image you drew on and select the
  label's row again.
- To start a separate label layer on the same grid, choose **+** and **New label layer** in **Layers**.

**Draw on** affects labels only. You always draw ROIs on the scan, even when you can see the underlay.
You cannot paint during [registration](#registration) or on a layer that has a registration transform.

### Paint a label

1. Choose a paint tool. For **Brush**, choose a disc or square and set **Size** to 1 to 99 voxels.
   The viewer remembers the shape, size, **3D brush** and [value range](#only-values-between) settings
   in `viewer.ui.paint`. Choosing a paint tool turns off the ROI tool.
2. Press in a view or a mosaic tile and drag. The left button writes the selected label and the right button writes 0.
   Points outside the volume are ignored. On release the crosshair goes to the release point.
   - **Brush**: a disc (or square) of the set size in the slice shown in that view; with **3D brush** a ball (or cube) of voxels.
   - **Eraser**: writes 0.
   - **Fill**: 2D flood fill at the clicked voxel, in one undo step (the right button fills with 0).
   - **Lasso**: drag an outline by hand, or click point by point and double-click to close it; the inside of the outline on that view's plane is filled.
   - The brush size also changes with the `[` and `]` keys with focus on a view.
3. Release the button: the stroke is one undo step.

Press the tool's button again or press **Esc** to leave. The painted layer stays visible. Its table, **Undo**
(or **Ctrl+Z**), **Plot**, **Import labels...** and **Save label...** still work on that layer. If the tool
created a layer and you left it empty, the viewer removes it when you leave the tool.

### Only values between

Switch on **Only values between** to paint only voxels whose value in the chosen image lies between **Low** and
**High** (both included). Choose the scan or an image layer for the range check. **Pick** sets Low and High to the
smallest and largest value of the 3 x 3 x 3 voxels around the crosshair in that image.

**Brush**, **Fill** and **Lasso** obey the range; erasing (the Eraser, the right button) never does. Fill stays within
the connected voxels in the range, and a click on a voxel outside it fills nothing. If Low is above High or a field is
not a number, the field is marked and nothing is painted until it is right.

For example, to mark bright tissue only: switch it on, set Low and High around the tissue values, and draw a rough
outline round the area with **Lasso**. Only the voxels in the range are painted.

![A rough Lasso outline round the brain painted only where the values are in range, with the Segment tool open](img/segment-value-range.png)

*Figure: Lasso drawn roughly round the brain with **Only values between** 120000 and 300000: only the voxels in the range
are painted, so voxels inside the outline that are below or above the range stay unlabeled.*

### Fit to image

**Fit to image** moves the edge of a rough label, such as a brain mask, toward a nearby edge in the image.
**Distance (mm)** limits how far it can move in one step. It is made to leave a dark rim at the edge of the brain
outside the mask. Check the preview before you press **Fit to image**. Only the active label changes.

1. In **Segment tool**, select the label layer and the row of the label.
2. Choose the image in **Draw on**.
3. Switch on **Preview** to see the fitted edge as a white line. Nothing is changed yet.
4. Set the options.
5. Press **Fit to image**.

The **Fit to image** button is off while the viewer calculates the preview. A progress bar appears
if the preview or fit takes more than a moment.

Press **Undo** to reverse the last fit. Press **Fit to image** again to start from the new edge.

| Option | Range | Default | What it does |
| --- | --- | --- | --- |
| **Distance (mm)** | 0.01 to 10 | 0.5 | How far the edge can move. Below the smallest voxel size, nothing changes. |
| **Direction** | **Grow and shrink**, **Only grow**, **Only shrink** | **Grow and shrink** | Whether the label can grow, shrink or both. |
| **Smoothness** | 0.1 to 10 | 3 | A higher value gives a smoother edge. |
| **3D** | on or off | on | Off: each slice is fitted by itself, across the thickest direction of the voxels. Good for thick slices. |

The viewer keeps these options for the next window. It does not keep **Preview**. In a time series, the shown
frame is used. With a wrong number, the field is marked and nothing is fitted.

Limits:

- The edge moves at most **Distance (mm)** in one press. If a part is missing by more, paint it with the brush
  first or press **Fit to image** again. If the mask is farther from the edge, try a **Distance** of about
  1 to 1.5 mm. A large **Distance** can include bright tissue next to the brain. Check the preview.
- Where tissue of the same brightness touches the label, there is no edge to find. Look at the preview and
  correct the label by hand.
- A label layer that was read from a NIfTI file cannot be edited, so the button is off for it.

### Trim outside and Fill holes

Select the label you want to edit in **Segment tool**. Both buttons change the active label directly.
**Preview** shows only the result of **Fit to image**. Press **Undo** once to reverse either change.

- **Trim outside** removes parts attached to the main mask by a connection thinner than **Width (mm)**,
  such as skull or muscle touching the brain. Set **Width (mm)** from 0.05 to 5 mm (default 0.3 mm).
  Trimming always works on the whole volume. It can remove thin parts of the brain too.
  Check the result. If you lose tissue, press **Undo** and try a smaller width.
- **Fill holes** fills gaps enclosed by the label. With **3D** on, a gap that opens to the outside
  through another slice stays open. Turn **3D** off to fill holes slice by slice. The viewer then fills
  the gap on each slice where the label surrounds it. Other labels keep their voxels.

### Undo, cancel and save

- **Undo** (or **Ctrl+Z** anywhere in the main window outside a text field) reverts the last
  finished stroke. The undo history is kept in memory up to 64 MiB; the oldest steps drop first. The newest
  step is always kept, also when it alone is larger.
- **Esc** during a stroke cancels it, restores the voxels it changed and leaves the tool.
  It is not an undo step. In a text field, a drop-down or a dialog, Esc keeps its usual meaning.

Saving: **Save label...** asks for a file name and writes the layer as `.nii.gz` (the extension is
added when missing) with the layer's affine; the data type is uint8, or uint16 when a label is
above 255. The layer stays editable. Painted labels of a study are also
[kept with the study](#your-work-comes-back), which does not write a NIfTI file: use **Save label...** for a file that
other programs can read. Delete in the Layers box asks first before it removes a layer with unsaved edits
(**Save...**, **Discard**, **Cancel**).

Label descriptions (ITK-SNAP): **Save label...** also writes an ITK-SNAP label description next to the image,
named `<stem>_itksnap.txt` (for `seg.nii.gz` it is `seg_itksnap.txt`), with the label values, names and colors.
**Import labels...** (next to **Save label...** in the Segment tool) asks for an ITK-SNAP label description file
and loads its names and colors onto the selected label layer; a file that cannot be read shows an error message and changes
nothing. **Load table...** in the Layer frame of a label layer also reads FreeSurfer ColorLUT, BIDS `dseg.tsv`,
3D Slicer `.ctbl` and the viewer's `.json` tables.
The label index table holds more than one label per layer: each row has a value, a name and a color, and **Plot** shows the mean timecourse of each label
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

## Known limitations

- One scan or NIfTI file is the base image at a time; other images are added as layers or as the underlay. The layer
  core (grids, resampling, layer composition, ROI statistics) is in `brkraw_viewer.core`.
- Brightness is one range per frame unless you change it in the Layer frame of the **Control** box.
- NIfTI images are placed by their affine, or on their scan ([NIfTI file of the same study](#a-nifti-file-of-the-same-study)), and by a
  [registration](#registration) transform if you set one: no file is
  resampled for display, and the Space is fixed to subject RAS while one is shown.
- Extensions add layers, ROIs and plots to the Viewer tab through `viewer_api`; see [the viewer API](../dev/viewer-api.md). An extension that has a panel opens it from the Extensions menu, in its own window.

## Config output preview

In the **Config** tab, the **Output** section shows a preview line above the fields: the file name that the Output layout
entries give for the scan selected in the viewer. It updates as the entries change and is empty when no scan is selected.
