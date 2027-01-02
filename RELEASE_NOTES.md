# Release v0.6.1rc5

Date: 2027-01-02

This is a release candidate of 0.6.1.

Requires brkraw >=0.6.2,<0.7

Changes since 0.6.1rc4

- The viewer did not open on a Mac: laying out the side panel did not end. This was seen with 0.6.0 too.
- On a Mac, the window also did not open when BrkRaw was started without a terminal. This also stopped the update from
  inside the viewer.
- The Linux files were missing on the release page of 0.6.1rc4.

The other changes of 0.6.1 are listed under the earlier candidates in the full release notes.

# Release v0.6.1rc4

0.6.1rc3 was tagged, but its files were not published; 0.6.1rc4 is the same program with a repaired release check.

Date: 2027-01-02

This is a release candidate of 0.6.1.

Requires brkraw >=0.6.2,<0.7

Changes since 0.6.1rc2

Summary

- One package: the Rust engine of the 3D view is inside `brkraw-viewer`.
- The mosaic opens with up to 16 evenly spaced slices, keeps the numbers you set and follows the slices of the scan.
- The mosaic opens faster over a high-resolution underlay and for large scans.
- The + menu of the Layers box closes with a click elsewhere, and an underlay can be removed.
- In a narrow window each slice slider stands above its view.
- Linux now has an offline installer and packages for Debian, Ubuntu, Fedora and Rocky Linux.
- With our Linux, Windows and macOS installers, update from inside the viewer with "Update all and restart".
- "Reorient..." corrects the orientation of a NIfTI file.
- A NIfTI file of the same study added to a scan lies on that scan and follows its position.

What you see

- Explanations moved from the windows into tooltips and the documentation.

Underlay and labels
- Fixed a bug that replaced the underlay picture under its old name when you chose another scan.
- The underlay keeps its value and position. Uncheck its row to see the scan alone.
- The scan and underlay each have their own colormap, range, opacity and interpolation.
- The scan starts at 60 % opacity over an underlay. If you set another opacity for that study, it comes back.
  Removing the underlay restores the opacity of the scan alone.
- Browsing NIfTI files keeps added layers and labels. The underlay stays visible in the same space.
- In the Segment tool, use "Draw on" to paint on the scan or underlay. ROIs use the scan only.
- Painting on another grid starts a new label. Select an earlier label to resume or see the voxel size it needs.

Datasets window
- Click "Datasets" on the toolbar. Use "Registry actions" to create or open a list of studies.
- Search one registry or all registries and load a study.
- Choose "+ Add" > "Folder of studies..." to find studies. "Add selected" adds only the selected studies
  visible in the search results. Clear the search to see hidden selections again.
- Copy entries between lists or share a list with "Export..." and "Import...".
- If studies moved, use "Find it..." on one row marked "not found" to update their paths.
- If an open registry becomes unreachable, its studies stay visible. You can edit the list again when it returns.

Linux
- Install the `.run` file without administrator rights on x86_64 Linux.
- An administrator can install the `.deb` or `.rpm`. Start the viewer as yourself to set up your copy.
- A newer package updates the copy that an earlier package made at the next start; a newer viewer, or one you
  installed yourself, stays as it is.
- The Linux launcher now opens the study you specify with `brkraw-viewer /path/to/study`.
- Close BrkRaw and wait for updates to finish before removing your copy.

Updates
- The Plugin manager lists brkraw, the viewer, plugins and the installer with "Version", "Newest" and "Status".
- With our Linux, Windows or macOS installer, use "Update all and restart" to update brkraw and the viewer,
  or "Update" for one package when the Plugin manager offers it. In other environments, for brkraw and the
  viewer, the Plugin manager shows a command when it can prepare an update. Otherwise, it explains why it cannot
  update the package there, as with an editable source checkout.
- With our installers, if the new viewer fails to start after an update, BrkRaw tries to restore the previous version.
- If you close the Plugin manager while it prepares an update, it asks whether to stop.
- On Linux, after an update restarts the viewer, look in the BrkRaw folder for `viewer.log` even if you
  started the viewer from a terminal.

Reorient
- "Reorient..." in the Orientation section, for a NIfTI file shown as the image: "Pose correction" or "Axes", a live
  preview, then "Save as..." (a new file; the original is not changed), "Apply to view only" or "Cancel".
- Check the side by something you know: a left-right swap is not seen in the picture.

NIfTI files of the same study
- A file with the grid of a scan, added as a layer or underlay, follows that scan's subject type, position and flip. A file
  that belongs to no scan stays where its header puts it.

One package
- `pip install brkraw-viewer` is all you need. On Windows (64-bit Intel/AMD), macOS and Linux (x86_64, aarch64) with CPython
  3.10 or newer the Rust engine is inside; anywhere else numpy draws the 3D view, with the same results.
- Coming from 0.6.0: the package `brkraw-viewer-accel` is no longer used. It may stay, or remove it with
  `pip uninstall brkraw-viewer-accel`. `brkraw-viewer[accel]` is still accepted and adds nothing.
- An install from source draws with numpy. With Rust, run `python scripts/build_accel.py` in the checkout and then
  `pip install -e .`.

Mosaic
- It opens with up to 16 evenly spaced slices in 4 columns, leaving about 10 % of the slices free at each end. A scan of 16
  slices or fewer shows all of them.
- Start, End, Step and Columns that you set are kept for each orientation and used again for scans with the same number of
  slices, also after a restart. The new button Auto brings the default back.
- Start, End and Step count the slices of the scan, also over an underlay; the underlay is shown on the slices of the scan.
- Opening the mosaic again is faster. Measured on one Linux computer: with a high-resolution underlay 1.06 s before and
  0.03 s now; a scan of 1024 x 1024 x 40 0.89 s before and 0.03 s now.

Layers box
- The + menu closes with a click elsewhere or Escape, as do the other popup menus of the viewer. On Linux, an entry that
  happens to lie under the pointer no longer opens by itself.
- An underlay is taken out with "Remove underlay" in the menu of its row (right-click) or with the Delete button.

Narrow window
- The sliders of the 1x3 layout stand each above its view, and the position box and the layout icons one line higher. In 2x2
  the three sliders share a line in equal parts.

3D view
- Roll the mouse wheel over the 3D view to zoom in or out. Double-click the image or press Reset to see the whole view again.
- Switching between 2x2 (three slice views and 3D) and 3D alone keeps the angle, pan and zoom. The Zoom slider
  controls the slices in 2x2 and the 3D view when it stands alone.

Segment tool
- Fit to image moves the edge of a rough label toward a nearby edge in the image. Distance (mm) sets how far it can move
  in one press. It is made to leave a dark rim at the edge of the brain outside the mask. Check the preview
  before you press Fit to image.
- Preview shows the fitted edge before you apply it. A progress bar appears during longer calculations.
- Trim outside can remove skull or muscle attached to the brain by a connection thinner than Width (mm).
  Set it from 0.05 to 5 mm (default 0.3 mm). Check the result. Trimming can remove thin parts of the brain too.
- Fill holes fills enclosed gaps in the volume. With 3D off it fills each slice separately and leaves gaps open
  to the edge of that slice.
- Press Undo once to reverse a fit, trim or fill.

Volume TR
- The TR shown is the time from one volume to the next.
- For SORDINO and ZTE scans the viewer uses NPro x PVM_RepetitionTime. Old scans without PVM_RepetitionTime
  use NPro x RepetitionTime.
- If these values are missing, the viewer divides scan time by the number of cycles when there is more than one cycle.
  It also uses this rule for segmented EPI.
- If the volume TR is unknown for these scans, no TR is shown. The TR field shows a dash.

Fixed

- A slice field can be emptied and typed anew; an empty field or a word goes back to the slice shown.

# Release v0.6.1rc2

Date: 2026-12-27

This is a release candidate of 0.6.1.

Requires brkraw >=0.6.2,<0.7

Changes since 0.6.1rc1

Summary

- A study opens again with your work: ROIs, painted labels, added layers, the underlay, the zero point and the
  scan shown last, also after a crash.
- Start fresh, or go back to earlier work; nothing is deleted.
- The Crosshair card shows the source above the value.
- Registration by hand has a **Register...** button, and a circle that moves the layer.
- A pose chosen by hand holds from scan to scan.
- Fixes for narrow windows, long layer names and painting speed.

What you see

Your work comes back
- ROIs, painted labels, added layers with their transform, the underlay, the zero point and the scan and
  reconstruction shown last are there again when you open the study, also after a crash; an underlay or the scan
  shown last alone starts no kept work. While they cannot be saved, the bar says so and the viewer tries again.
- A subject type and pose that you chose by hand are kept too, and hold for all scans of the study until RESET;
  Start fresh keeps them too.
- A bar above the status bar says what was put back, with the buttons Earlier work... and Start fresh.
- Earlier work is also in the Load menu ("Work of this study..."). Choose a state and press Go back to this.
- The setting viewer.work.keep turns this off, from the next opening of a study on (Config tab, Viewer > Work).
- The question about unsaved labels offers Keep for next time when you close or open a study.
- Keeping never writes into the study.

Registration by hand
- A **Register...** button in the Layers box starts it for the selected layer.
- Drag inside the circle to move the layer and outside it to turn it; the squares stretch it.
- The zone under the pointer is filled with a transparent color, and a hint says what a drag does and by how much.

Crosshair and views
- The Crosshair card shows, for each visible label layer, the layer's name above the label at the crosshair.
- In a narrow window, the buttons of the bar under Path stay whole, and the row under the views (Frame, play,
  Save movie) shows all its controls.
- Painting and moving the crosshair over a large label on the grid of the scan draw faster.
- Slices of a large volume whose axes are turned against the display (an atlas, for example) draw faster.
- The position text of a view and the numbers of the mosaic, also in saved pictures and movies, have a backing, so they
  are readable over bright voxels.

For extensions

- A layer is kept with the study when it has a file or a scan as its source, or is a label layer that can be
  edited or has unsaved edits. See "Kept work of a study" in the developer guide.

Fixed

- The fields of the Layer box are off while no layer is chosen; after a 4D scan was read they were on and empty.
- A pose chosen by hand went back to the recorded one when another scan was shown; registered layers then no longer
  lay on the image. It holds now.
- A long layer name made the side panel wider than its place and cut its fields. Names are cut in the middle now,
  keeping their start and end, and the tooltip has the whole name.
- The status bar still said "Loading image layer" after the layer was loaded. It says that the layer is loaded now.

Known limits

- Images computed by an extension are not kept; the viewer names them.
- The viewer never deletes earlier states, and they take disk space. The window "Work of this study" shows how
  much and where.
- One window at a time keeps a study. Changes in a second window on the same study are not kept.
- The viewer does not reopen a study by itself.
- The ParaVision repair was tested with a stand-in for ParaVision, not yet at a console.
- Region borders, thresholds and outlines are not drawn in 3D.
- A flip changes the sign of positions from the zero point along the flipped axis.
- Kept ROIs and layers stay at the same scanner position, so they are off if the animal moved between scans.

# Release v0.6.1rc1

Date: 2026-12-26

This is a release candidate of 0.6.1.

Requires brkraw >=0.6.2,<0.7

Changes since 0.6.0

Summary

- Read the crosshair position as voxel numbers, in scanner mm, or in mm from a zero point that you set.
- Draw labels as region borders, and give maps a threshold, fading and an outline.
- Move, turn and stretch an added layer by hand with the new registration mode, and save the result.
- Maps drawn by extensions now also appear over an underlay.
- Look at NIfTI files beside an open scan; ROIs, layers and the underlay stay while one study is open.
- A fix for a scan using values of a study that was opened before; see Fixed.
- A repair for loading a dataset that is open in ParaVision.

What you see

- A new drop-down left of the layout icons sets the position: voxel numbers, scanner mm, or mm from a zero point.
- The button beside it sets the zero point at the crosshair. Mosaic tiles then show positions instead of slice numbers.
- A label layer can be drawn filled, as region borders, or both, in the label colors or in one color.
- An image layer can have a threshold. Values below it fade or are hidden, and an outline can mark the rest.
- Right-click an image or label layer and choose "Register to the scan..." to move, turn and stretch it by hand.
- Apply keeps the transform. You can save it, or save the layer on the grid of the scan as a new file.
- Maps that extensions draw on a slice are shown over an underlay too.
- The left panel has the tabs Scans and NIfTI. Opening NIfTI files no longer closes the open dataset.
- Look at a NIfTI file beside an open scan, as the image in its place or as a layer on it.
- "Back to scan N" at the top of the tab NIfTI returns to the scan with its ROIs, layers and underlay.
- While one study is open, layers and the underlay stay when you choose another scan.
- ROIs are shown on every scan with the same grid. Where the grid differs they wait with their scan.
- A file name that is cut in the NIfTI list is shown whole in a tooltip.
- Painted labels that are not saved are not discarded without a question (Save, Discard or Cancel).
- Label files also open from the + menu of the Layers box (Label layer > NIfTI file...).
- The list under the crosshair position names the label there for each visible label layer.

For extensions

- viewer_api 1.4 reads and sets the position form and the zero point.
- It can read and set the transform of a layer, run the registration mode and add its own steps to that mode.
- New layer style settings cover threshold, outline, fill and region borders.
- ROIs that wait for their grid are not listed, and waiting sends no removal event.
- get_series raises ValueError ("ask again") if the dataset is changed, closed or reloaded while it waits.

Fixed

- A ParaVision session is found from any terminal of the account that runs ParaVision, also from an icon start.
- The mosaic showed a map of an extension on every slice; it now shows it only on its own slice.
- The crosshair in movies now has the color that you chose.
- After you flip an axis, added layers are now placed as they are after loading the scan with that flip.
- If you opened another study without closing the first, a scan with the same number could show and use
  the orientation, repetition time and parameters of the first study, also for a conversion with the
  orientation of the viewer. This is in 0.3.0 to 0.6.0. Check the orientation of data converted that way.
- Layers of a closed study no longer stay in the list.

Known limits

- The ParaVision repair was tested with a stand-in for ParaVision, not yet at a console.
- Region borders, thresholds and outlines are not drawn in 3D.
- A transform is not kept with the session. Save it to a file if you need it later.
- A flip changes the sign of positions from the zero point along the flipped axis.
- Kept ROIs and layers stay at the same scanner position, so they are off if the animal moved between scans.
- ROIs, layers and the underlay are not kept after the study is closed or the viewer ends. Saved label
  files are.

# Release v0.6.0

Date: 2026-12-24

This is the final release of 0.6.0.

Requires brkraw >=0.6.2,<0.7

Changes since 0.5.0

Summary

- New layouts: 2x2, a single view and a Mosaic of slices, beside the three views in a row.
- A new 3D view with an axis guide and a cut-away, drawn by a faster engine that comes with the viewer.
- Easier ROI and painting work, with a Timecourse panel under the views.
- Color maps for positive and negative values, a color map editor, and a color bar that you can save.
- A large scan opens at once as a preview, and the viewer comes back as you left it.

What you see

Window and layout
- Layouts: 1x3 (the default), 2x2, single view and Mosaic. In Mosaic you set the orientation, slices, columns and order.
- The control boxes are in a side panel on the right. Orientation is at the top of the left panel. Panels and boxes fold.
- The next start looks like the last session, and the Presets menu saves named settings. No dataset is reopened.

Images and colors
- The values shown are now scaled values, not the stored numbers.
- A layer can have a positive and a negative color map. The Colormap panel has a color map editor, with random colors for labels.
- A color bar stands right of the views; you can save it as a PNG picture. The background can be black or white.
- You can switch on direction labels at the edges of the views.

Labels and ROIs
- One square ROI tool, which can also cover the slice before and after. ROI and paint tools also work on Mosaic tiles.
- Fast paint strokes no longer leave gaps, and painting can be limited to a value range. Press Esc to leave a tool.

Timecourse
- A panel under the views shows the crosshair voxel, each ROI and each label, with statistics and CSV export.

3D
- MIP, composite, mask and atlas surfaces and a glass brain. Turn, move and zoom the view, and save a PNG picture.
- Press an end of the axis guide to look from that side. Cut away along X, Y and Z, or hide what lies outside a rough brain mask.

Movies
- Play or save a movie along the frames or along X, Y or Z, as APNG or GIF. Stop goes back to where you began.

Loading
- A scan with many frames first shows its first frame. Full load reads all of it, with a progress bar and Cancel.
- Scans with five or more dimensions can be viewed, and frame groups can be flattened.
- "ParaVision session..." in the Load menu opens a dataset that is open in ParaVision.
- The converter hook is not applied until you press Apply. A setting can turn it on by default.

Installation
- The faster 3D engine comes with the viewer on common computers; no extra option is needed.
- The plugin manager lets you choose pip or uv and says which one it uses.

Extensions
- Extensions open from the Extensions menu, each in its own window; the Extensions tab is gone.
- For extension writers: viewer API 1.3 offers much more to read and control, and spells the key "color".

Changes since 0.6.0rc1

- A scan without a recorded subject type is now shown as Quadruped (was Biped), as brkraw 0.6.2 reads it.
- This applies in the view and in the Convert tab. For a human scan, choose Biped by hand.
- It needs brkraw 0.6.2.

Known limits

- The Apple Silicon installer was built and its files were checked, but it was not installed and started automatically. Reports are welcome at https://github.com/brkraw/brkraw-viewer/issues.
- The ParaVision session entry was tested with a stand-in for ParaVision, not on a console. Reports are welcome at the same address.
- For rodent scans of ParaVision 5.1, the Type is now right by default. The Pose may still need to be set by hand.

# Release v0.6.0rc1

Date: 2026-12-24

This is the first release candidate of 0.6.0.

Requires brkraw >=0.6.2b1,<0.7

Changes since 0.6.0b4

Summary

- The side panel is clearer: colors have a panel of their own, and Orientation is at the top of the left panel.
- ROI and paint tools work in Mosaic, drawing is easier, and the 3D view has an axis guide.
- You can save the color bar as a picture and load a dataset that is open in ParaVision.

What you see

- A new Colormap panel below Control holds the negative map, the color strip, the color bar switch and the colormap editor. It is folded at first.
- Orientation is at the top of the left panel, above the scan list, and is folded at first.
- Each color setting is in one place: colormap, range and opacity in Control, the rest in the Colormap panel.
- Label plots show whole label names where there is room, and the label list and the table have matching widths.
- The TR line shows the value without the parameter name. Point at it to see where the value comes from.
- Mosaic: the ROI tool and the paint tools work on the tiles. End sets the last slice, and Order turns the slices round by direction.
- The 3D view has an axis guide at the top left. Press one of its ends to look from that side.
- Drawing tools: when you release the button, the crosshair goes to that point.
- Press the tool button again or press Esc to leave a tool. Leaving a paint tool goes back to the scan.
- Fast strokes on tilted layers no longer have gaps.
- Only values between: Brush, Fill and Lasso can paint only the voxels in a value range that you set.
- The colormap editor makes random colors for N labels. You can apply them to a label layer.
- The color bar is as high as the views and has the color of the window.
- You can save the color bar as a PNG file in a size that you choose.
- A new "ParaVision session..." entry in the Load menu loads a dataset that is open in ParaVision.
- The manual has new pictures of the window with real data.
- Closing the window while the views are being redrawn no longer shows errors.
- The Apple Silicon installer for macOS is now built on an Intel Mac.
- The texts of the program and the manual are now in American spelling.
- For extension writers: in viewer API 1.3, rois.list() gives "color" instead of "colour", and plots.show takes "color" and still reads "colour" with a warning.
- The faster 3D engine is now installed with the viewer; no extra option is needed.

Known limits

- The Apple Silicon installer was built and its files were checked, but it was not installed and started automatically. Reports are welcome at https://github.com/brkraw/brkraw-viewer/issues.
- The ParaVision session entry was tested with a stand-in for ParaVision, not on a console. Reports are welcome at the same address.
- Rodent scans of ParaVision 5.1 may need Type and Pose set by hand.

# Release v0.6.0b4

Date: 2026-12-23

This is the fourth beta of 0.6.0.

Requires brkraw >=0.6.2b1,<0.7

Changes since 0.6.0b3

Summary

- The viewer comes back as you left it, and you can keep named presets.
- White background, one-click 3D with a cut-away, and positive and negative colour maps with a colour map editor.
- Label plots moved into the Timecourse panel, a debug log for problem reports, and the faster 3D engine comes with the installers.

What you see

- The next start looks like the last session: window size, panels, layout, orientation, colour maps and ranges, 3D choice, speed and background. No dataset is reopened.
- A new Presets menu in the top bar: Save current as..., apply a saved preset, Delete, Reset to defaults.
- While a NIfTI image is shown, the session and presets leave Space and Flip alone.
- Background: Black | White in the Control box switches the slice views, the mosaic, the 3D view and the saved pictures and movies.
- 3D movies on a white or grey background are no longer darkened.
- A Turn on 3D button in the empty 3D view.
- A Cut icon in the 3D view: cut away along X, Y and Z, and hide what lies outside a rough brain mask.
- A Colormap card in the Layer box: a positive and a negative map, each with its own range, and a colour bar right of the views.
- A colour map editor: your own colour stops, White or Transparent at Low, Steps, Save and Save as pair.
- New colour maps: white-based maps (reds-w, blues-w, greens-w, grays-w, purples-w, hot-w) and cool, spring, summer, autumn, winter, copper, bone.
- In an added image layer, values below zero are no longer drawn while the range Low is 0 or above.
- The label plots are in a new Labels tab of the Timecourse panel; the separate label plot window is gone.
- A debug log: brkraw viewer --debug or BRKRAW_VIEWER_DEBUG=1; file paths in it are written as <path>.
- pip install brkraw-viewer[accel] installs the Rust engine for the 3D view; the Windows and macOS installers include it.
- After each added ROI is drawn, the status line says how many voxels it has.
- With many ROIs the Voxel tab stays visible, and the button for hidden tabs no longer covers the statistics.
- In a narrow window the slice sliders take two lines, so every slider stays usable.
- The title of a narrow view, the text of the colour map editor and the row of a label layer are no longer cut or covered, and plot axis numbers are exact enough to read their position.
- After a change of layout or window size the views are drawn once, and the Preview / Full load box settles at once.
- The Config tab no longer lists two cache settings that had no effect (viewer.cache.enabled, viewer.cache.max_items).
- Extensions: viewer API 1.2 with layers.list_colormaps, get_style and set_style for signed colour maps, and "labels" in timecourse.selected.

# Release v0.6.0b3

Date: unreleased

This is the third beta of 0.6.0.

Requires brkraw >=0.6.2b1,<0.7

Changes since 0.6.0b2

Summary

- The Timecourse panel is much taller and has its statistics and Export CSV beside the plot.
- The ROI button and the ROI list read better, and drawing an ROI on a preview loads the frames by itself.
- In a preview, the controls that need every frame are off; the hook is no longer applied until you ask; and the Windows and macOS installers are built correctly again.

What you see

- The timecourse plot is much higher: the statistics and Export CSV sit beside it.
- Plot labels: the y labels no longer overlap and are distinct; the frame axis shows whole frames.
- The ROI button carries the word ROI and shows when it is on; the ROI list shows whole mean values.
- Drawing an ROI on a preview loads all frames by itself and then shows the timecourse.
- In a preview the controls that need all frames are off (tooltip "needs Full load"): the Frame slider, its entry and arrows, the frame-group sliders, Play, Stop, fps and Save movie on the Frame axis, and the Frame choice in the Save movie dialog. 0.6.0b2 saved a movie that repeated the first frame.
- Playback and Save movie along X, Y and Z work in a preview, and Save movie never starts a Full load. A single-volume scan has nothing turned off.
- Play and Pause react to every click.
- The converter hook's Apply starts off for every scan you open; the new setting viewer.hook.auto_apply (Config tab, Viewer > Display, default off) restores the old behaviour.
- A click on a scan, reco or NIfTI file highlights it at once with a busy cursor and then opens it; quick clicks open only the last one.
- The plugin manager columns fit their content, and a cut description shows in full on hover.
- New "Installer: Auto / pip / uv" choice in the plugin manager (setting viewer.plugins.installer, default auto), with a line saying which installer and Python are used.
- The Layer box has a Range choice "Volume | Scan": the histogram and span come from the shown volume or from all frames of the scan; Scan needs a Full load.
- The window also fits on Linux systems with a tall default font: no cut boxes and no hidden slider arrows.
- The Windows and macOS installers are built with the brkraw version that the release needs; there were no installers for 0.6.0b2.
- The Timecourse panel folds with a strip over its whole width at its top edge, like the right side panel; folded, only the strip stays. The "Timecourse" button is gone.
- Voxel, ROI1, ROI2, ... are real tabs with the ROI colour and the close mark inside the tab; the last tab "+" adds an ROI. With many ROIs the mouse wheel over the tabs steps through them.
- After an ROI is drawn the status line says how many voxels it has.
- The user guide has new screenshots of the 0.6.0b3 window.
- The mosaic layout: tiles edge to edge without gaps, the crosshair only on the selected slice, drawing tools on a tile, one screenshot button that saves the whole mosaic as one PNG, Shift + wheel zooms all tiles. 0.6.0b1 and 0.6.0b2 were missing these.
- The left panel (scan list or NIfTI file navigator) folds with a strip at its inner edge, like the right panel; 0.6.0b1 and 0.6.0b2 were missing this. Open or folded and the width are remembered.
- The Control box is at the top of the right panel and open at the start; Orientation starts folded.
- The 1x3 layout is back and is the default; the layout icons are 1x3, 2x2, single, mosaic. A layout saved earlier is kept; 3D on in 1x3 switches to 2x2.
- The Timecourse panel has its statistics, Y axis choice and Export CSV in one column at the right of the plot; with many ROIs a button at the end of the tab strip lists the hidden tabs.
- The Control box is tighter (Crosshair, Direction labels, Zoom), and the Opacity value in the Layer frame is a field you can type in.
- At start the right side panel is as wide as its contents need, so no horizontal scroll bar shows when the window has room; a double-click on the sash gives that width again.
- The slice sliders shrink with the window, so both arrow buttons always show.
- A drag redraws the selected ROI; with no ROI selected (Voxel tab) a drag adds a new ROI and never overwrites one.
- New "±1 slice" checkbox right of + Add ROI in the ROI tool box (three slices are covered when on): the ROI also covers the slice before and after (fewer at the edge); the voxel count, statistics, timecourse and CSV cover all its slices, and the CSV names them in a "# slices:" line. The choice is remembered.
- The Plot button of the ROI box is gone: selecting an ROI row or its tab shows its timecourse.
- The Preview badge and Full load button stand on the Frame line, left of the Frame label; the Frame slider gets shorter to make room, and the box moves to its own line below only when the window is too narrow.
- New view picker Y Z X 3D beside the layout icons in the single layout (the layout icons themselves were only redrawn).
- Every change of view fits the image to the width or height of its pane.
- After switching the layout, the picked view or the window size, the image always fills its pane, also on a slow computer.
- New "Direction labels" checkbox in the Control box (x+ x- y+ y- z+ z- in the scanner space, L R, A P, S I in subject RAS), with a small background so the crosshair does not run through a label; the choice is remembered.
- Play and Save movie buttons beside the Frame slider, and a new Stop button right of Play: it ends the playback and goes back to the index where it began; Pause stays where it is. Another axis, a manual move of the slider or another scan end the playback where it is.
- The columns of the scan list and the ROI table fill their width: no empty space before the colour mark or after Mean.
- Viewer API 1.1 for extensions: rois.selected, rois.update and ROI thickness, api.timecourse, api.loading, api.movie.export, view.layout, view.single_view, view.fit() and view.direction_labels, and the events roi_selected, load_changed and layout_changed. Test api.api_version. The Space buttons in Orientation follow a change made with api.view.space.

# Release v0.6.0b2

Date: unreleased

This is the second beta of 0.6.0.

Requires brkraw >=0.6.2b1,<0.7

Changes since 0.6.0b1

Summary

- Timecourse panel under the views, one square ROI tool, slider arrows, playback and movie export on any axis, and an Extensions menu with one window per extension.
- Preview and Full load now cover 5-D scans and scans outside the first preview path; study and scan open read less.

New features

- Timecourse panel (WI-0634): a collapsible panel directly under the views of the Viewer tab, in a resizable split. Tabs: Voxel (crosshair voxel), one per ROI (ROI1, ROI2, ...) with a colour swatch and a delete button, and "+". It is folded until the first ROI is drawn. It replaces the per-ROI plot windows; mean, standard-error band, n, tSNR, lost-frame marker, y range and CSV export are kept, and 3D data shows the statistics read-out.
- One square ROI tool (WI-0634): the crosshair/square/circle toggles became the crosshair and one "ROI" toggle plus "+ Add ROI". A drag redraws the selected ROI and its tab updates at once; "+" adds the next ROI. The circle ROI is gone from the UI; ROI masks and the CSV format are unchanged.
- Slider arrows (WI-0636): X, Y, Z, Frame and the extra-dimension sliders have left and right arrow buttons; a click steps one index and holding repeats, clamped at the range ends.
- Playback and movie export (WI-0636): play/pause and fps next to the Frame slider, restored from 0.5.0b8 and extended to slices. An axis box (Frame, X, Y, Z) picks the stepped axis, and the Save movie dialog has an Axis choice; range and fps apply to it. Formats are APNG (lossless, default) and GIF; no interpolation.
- Extensions menu (WI-0635): the Extensions tab is removed. An "Extensions" menu right of the Hook controls lists the installed extensions; each opens in its own window, and picking an open one raises it.
- 5-D scans (WI-0622, A-0018): preview and Full load work for 5-D scans, with an option to flatten frame groups (also a convert option, as `brkraw convert -F`).
- Wider preview and scaled values (WI-0620): preview, Full load and slope/offset-scaled values also for scans outside the first preview path (frames off the frame axis, truncated 2dseq, archive Full load).

Changes

- Preview first and Full load (WI-0617, office#386): preview badge, Full load button with progress and cancel, notices for features that need every frame, and the scan cache used by the worker. Scan cache service (WI-0615) bounded by `viewer.cache.max_gb` (WI-0616 documents it).
- Faster open (WI-0612, office#379): opening a study reads metadata only, opening a scan reads the first volume, and there is no exit cache walk.
- Version 0.6.0b2 requires brkraw >=0.6.2b1,<0.7 (WI-0639).
- Documentation: docs/user/viewer.md describes the Timecourse panel, the ROI tool, slider arrows, playback and movie export, and the Extensions menu. docs/user/plugins.md and docs/user/examples.md describe the Extensions menu.

# Release v0.6.0b1

Date: unreleased

This is the first beta of 0.6.0.

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.6.0a1

Summary

- Optional Rust accelerator for the 3D view (`brkraw-viewer[accel]`); numpy stays the default fallback.
- The fixes of 0.5.0rc2 are carried over into the 0.6 line.

New features

- Accelerator (WI-0316, WI-0481): install `brkraw-viewer[accel]` to add the `brkraw-viewer-accel` wheel (0.6.0b1). The 3D view then renders MIP, composite, mask surface and atlas surfaces with the Rust kernel. Parity tests compare it with the numpy path in every mode. Measured on a 128^3 volume, 256x256 image, 8 CPUs: full quality is 6.2x to 10.7x faster with 8 threads (about 0.7 s down to under 0.1 s per render); fast quality gains 1.1x to 3.9x, because the time there is mostly Python-side preparation shared by both engines.
- Without the accelerator nothing changes. Set `BRKRAW_VIEWER_3D=numpy` to force the numpy path. See docs/user/viewer.md.
- Preview first (office#386): opening a scan shows its first volume with a "Preview 1/N" badge. Features that need every frame (frame slider past frame 0, ROI timecourse and series, label plot, tSNR) show "Full load needed" until a Full load. Scans with several slice packs, frames not on the last axis or a truncated 2dseq keep the full read.
- Full load: a button (and a scan-row menu entry) with progress and Cancel. A hook with `frame_range` previews; other hooks run the whole reconstruction as a cancellable Full load with a notice.
- Scan cache: plain-folder 2dseq is memory-mapped in place; archive, network and hook data are cached under `<cache>/viewer/scans`, bounded by `viewer.cache.max_gb` (default 20, 0 = no bound). Reopening a scan with a valid entry opens it fully loaded.

Changes

- Displayed values: the viewer shows slope/offset-scaled values (per frame where Bruker gives per-frame values), the same in preview and Full load. Earlier versions showed the stored 2dseq integers. See docs/user/viewer.md.

Fixes carried over from 0.5.0rc2

- Layer card (WI-0348): the Layer card spans the full width of the side panel; an empty ROI list and an empty Segment table keep the white Treeview field background.
- Icons (WI-0349): vector icons for the Layers row, the paint and ROI tools, the gear and hook options, and a rotating-arrow reload button in the top bar. The layout toggles and the 3D corner icons are unchanged from 0.6.0a1.
- Release model: `main` keeps only final releases; prereleases are tags on `release/X.Y.Z` (see docs/dev/releasing.md).

# Release v0.6.0a1

Date: 2026-12-03

This is the first alpha of 0.6.0.

Changes since 0.5.0rc1

Summary

- Layout switch (2x2, single, mosaic), a mosaic view and a 3D view in pure numpy.
- The Rust accelerator for the 3D view is not part of this alpha; it comes with the beta (0.6.0b1).

New features

- Layouts (WI-0310): three icon toggles in the slider row; 2x2 with a 3D cell (default), single view and mosaic; the choice is kept in the settings. The 1x3 row is removed. See docs/user/viewer.md.
- Mosaic (WI-0312): Orientation, Start, Step and Columns; tiles share the slice rendering path; click a tile to move the crosshair.
- 3D engine (WI-0311): `core/render3d.py`, pure numpy: MIP, composite with an opacity transfer function, mask surface, atlas surfaces, glass style, one ray pass in depth order, fast and full paths.
- 3D pane (WI-0313): rotate, pan, zoom, reset, quality, PNG snapshot, per-layer 3D row, labels checklist, opacity curve with presets, Glass brain preset, and 3D settings in the Config tab (ray step, ambient light, background).
- Version 0.6.0a1 (WI-0315).

# Release v0.5.0rc1

Date: 2026-12-03

This is the release candidate for 0.5.0.

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b8

Summary

- niseg in the Plugins tab catalog; the Plugins tab works in the macOS and Windows installs.
- Per-layer opacity slider and a compact right side panel.
- The release workflow also starts the macOS installer build.
- Batch 2: NIfTI mode with a file navigator, scan tree with optional columns and a Status panel, one Layer box
  (colormap, histogram range, opacity) for base, underlay and layers, underlay as a layer row, Segment tools
  (brush, eraser, fill, lasso, 3D and threshold), Hook in the top bar, Config tab as a settings form,
  install of extensions in the Extensions tab (the Plugins tab is removed).

New features

- niseg in the catalog (WI-0236): install niseg from the Plugins tab; torch comes with niseg. See docs/user/plugins.md.
- Per-layer opacity (WI-0243): an Opacity slider in the Control section. See docs/user/viewer.md.
- Compact side panel (WI-0246): icon buttons with tooltips for the Layers row and the paint and ROI tools, and a compact default width. See docs/user/viewer.md.
- Plugins tab in installers (WI-0248, WI-0249): it uses the installer's bundled uv (`BRKRAW_UV`) and says what to do when neither uv nor pip is available. See docs/user/plugins.md.
- macOS installer (WI-0235): the release workflow also starts the macOS installer build.
- NIfTI mode (WI-0274): Load > Folder (NIfTI)... and File (NIfTI: .nii, .nii.gz)...; a file navigator replaces the scan tree, images are aligned in world (RAS) space by their own affine, and the Space is fixed to subject RAS while a NIfTI is shown. Files can be added as image layers, label layers (with `dseg.tsv` or sidecar names and colours) or underlay. See docs/user/viewer.md.
- Scan tree and Status panel (WI-0273): recos fold under their scan, optional Frames, Matrix, TR and Acq. time columns, a Status panel under the tree.
- Reco column and reco block (WI-0302): the scan tree has a Reco column listing the reco ids of each scan. A scan with one reco opens directly and has no arrow. Selecting a scan with two or more recos opens its first reco and the reco block opens in place under the scan row at once: a heading row (Reco, Type) across the full width, then one line per reco. The scans below move down and move back when the block closes, and the block scrolls with the tree. The row has an arrow, and clicking the arrow also opens or closes the block. Click a reco to open it; Esc or a click on another row closes the block; right-click a reco for **Use as underlay**. See docs/user/viewer.md.
- Scans without data (WI-0302): in a folder dataset, a scan without reconstructed data is listed as a grey row that cannot be opened; its tooltip is 'No reconstructed data'. See docs/user/viewer.md.
- Layer box (WI-0271): one Layer frame for the base, the underlay and image layers with colormap and preview, histogram range with presets, opacity, and label tables loaded from ITK-SNAP, FreeSurfer, BIDS dseg.tsv, Slicer ctbl and JSON files.
- Underlay as a layer row (WI-0272): chosen from the Layers + menu (scan or NIfTI), the Window bar is removed (the range is in the Layer frame).
- Segment tools (WI-0266, WI-0267): brush, eraser, fill and lasso buttons in one tool group with the ROI tools, brush shape and size, 3D brush and threshold painting.
- Hook in the top bar (WI-0268): one hook state shared with the Convert tab; Apply is on by default when the scan has a hook.
- Display style (WI-0269, WI-0270): crosshair width, style and gap; the RGB indicator is on only for declared colour data; one `DisplayStyle` model and `set_display_style` path for every style change (see docs/dev/viewer-api.md).
- Config tab as a settings form (WI-0276): sections, search, typed fields, Save, Backup, Reset and Edit as YAML; extensions add fields through `settings_schema`.
- Extensions tab install (WI-0275): the + button opens the Plugin manager (`open_plugin_manager`); the Plugins tab is removed.
- Volume TR (WI-0153): the repetition time is taken from the scan time and cycles, as in brkraw convert.
- Compact ROI tool and Orientation RESET (WI-0265).
- Hook Apply play icon: **Apply** is a play-icon toggle (tooltip "Apply hook") in the top bar. See docs/user/viewer.md.
- Layers list columns: the visibility box is in its own column (narrow, first) and the name is in a separate Name column; click the box to show or hide the layer, click the name to select it. See docs/user/viewer.md.
- Hook slot (WI-0294): the Hook is a slot of its own, separated from Study Date, with a fixed width kept for a later hook list; a long hook name ends in an ellipsis and the full name is shown as a tooltip. See docs/user/viewer.md.
- ROI list headings: the ROI list keeps its column headings when it holds no ROIs. See docs/user/viewer.md.
- Empty lists: an empty ROI list and an empty Segment table keep a white body with the hint inside it. See docs/user/viewer.md.
- Hook gear menu: **Hook options...** and **Install hooks...** (opens the Plugin manager on hook packages). See docs/user/viewer.md.
- Frames column: the real frame count from the Shape dimensions beyond the first three.
- Config output preview: the Output section shows the file name the layout entries give for the selected scan.
- Saved brush options: shape, size, 3D brush and threshold are restored at the next start.
- NIfTI navigator columns: Frames, Voxel and TR can be switched on or off from the header; choice and widths are kept.

Changes

- Plugins tab (WI-0275): the Plugins tab of the earlier entries above is replaced by the + button of the Extensions tab, and the Opacity slider is in the Layer frame of the Layers box (WI-0271).
- Window bar (WI-0272): removed; set the range in the Layer frame. The right-drag window and level of the views is not available.
- Base row (WI-0247): the check box of the base (scan) row is disabled because the base image is always drawn; its opacity is set in the Underlay dialog, which opens next to the main window.
- Extensions window (WI-0237): the Plugins... button is removed; use the Plugins tab.

Fixes

- Windows (WI-0237): the Layers check box no longer covers the layer name.

# Release v0.5.0b8

Date: 2026-12-02

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b7

Summary

- Compact Layers box with a per-layer Value column; resizable right panel.
- Plugins tab, extension log API and a shared Log window.
- ITK-SNAP label description save and import.
- Installer fixes.

New features

- Plugins tab (WI-0209): the Plugins tab lists installed plugins and the catalog, installs, updates and removes them; the extension list refreshes after an install. Pre-release installs use PyPI as the main index and TestPyPI as the extra index. See docs/user/plugins.md.
- Extension log API (WI-0217): `viewer_api.log(text, level="INFO", source=None)` (any thread) and `viewer_api.open_log()` write to and open the shared Log window. See docs/dev/viewer-api.md and docs/user/viewer.md.
- Compact Layers box (WI-0211): check box column for visibility, one row of icon buttons, an Underlay dialog opened by the Underlay... button, and the layer colour map in the Control box.
- Layers Value column (WI-0215): the value of every layer at the crosshair, an underlay row (hide/show) and a "Scan opacity" label for the scan drawn over the underlay.
- Resizable right panel (WI-0222): drag the sash to set the panel width (double-click resets; the width is remembered), a horizontal sash between the tools area and Layers, framed cards. See docs/user/viewer.md.
- ITK-SNAP label description (WI-0223): Save label writes `<stem>_itksnap.txt`; "Import labels..." in the Segment tool loads names and colours onto a label layer. See docs/user/viewer.md.

Fixes

- Windows icon (WI-0212): the BrkRaw icon is set on every Toplevel window.
- Installers (WI-0210): the Windows installer reinstalls with `--force`; the Windows and macOS installer builds wait for the wheels to appear on the index (up to 20 minutes). See docs/install-windows.md.

