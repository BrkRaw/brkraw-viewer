# Release v0.5.0

Date: 2026-12-08

Requires brkraw >=0.6.1,<0.7

Changes since 0.5.0rc2

Summary

- Final release of 0.5.0. The code is the same as 0.5.0rc2; only CI and the release workflow changed.

Changes

- CI and release workflow: main keeps only final releases. A release ref check, a main-final-only CI job and release on merge for squash merges were added; the release guide (docs/dev/releasing.md) describes them.
- Ubuntu CI: the GUI tests read ttk padding through Tk so Tcl pixel objects work in the layer card width test.

0.5.0 since 0.4.x (kept from the release candidate notes)

- niseg in the Plugins tab catalog; the Plugins tab works in the macOS and Windows installs (it uses the installer's bundled uv, `BRKRAW_UV`).
- Per-layer opacity slider and a compact right side panel with icon buttons and tooltips; vector icons and a reload button in the top bar.
- The Layer card spans the full width of the side panel.
- The release workflow also starts the macOS installer build.
- Requires brkraw >=0.6.1,<0.7.
- 0.5.0rc1 is not part of this line: its NIfTI open and the other changes it added are not in 0.5.0; they come in a later release.

See the 0.5.0rc2, 0.5.0b9 and 0.5.0b8 entries below for details.

# Release v0.5.0rc2

Date: 2026-12-04

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b9

Summary

- Release candidate of 0.5.0 final; built from 0.5.0b9 with design fixes only.

Changes

- Layer card (WI-0348): the Layer card spans the full width of the side panel; an empty ROI list and an empty Segment table keep the white Treeview field background. See docs/user/viewer.md.
- Icons (WI-0349): vector icons for the Layers row, the paint and ROI tools, the gear and hook options, and a rotating-arrow reload button in the top bar. The side panel is not wider than on 0.5.0b9. See docs/user/viewer.md.

Note

- 0.5.0rc1 is not part of this line: its NIfTI open and the other changes it added are not in 0.5.0; they come in a later release.

# Release v0.5.0b9

Date: 2026-12-02

Requires brkraw >=0.6.1rc3,<0.7

Changes since 0.5.0b8

Summary

- niseg in the Plugins tab catalog; the Plugins tab works in the macOS and Windows installs.
- Per-layer opacity slider and a compact right side panel.
- The release workflow also starts the macOS installer build.

New features

- niseg in the catalog (WI-0236): install niseg from the Plugins tab; torch comes with niseg. See docs/user/plugins.md.
- Per-layer opacity (WI-0243): an Opacity slider in the Control section. See docs/user/viewer.md.
- Compact side panel (WI-0246): icon buttons with tooltips for the Layers row and the paint and ROI tools, and a compact default width. See docs/user/viewer.md.
- Plugins tab in installers (WI-0248, WI-0249): it uses the installer's bundled uv (`BRKRAW_UV`) and says what to do when neither uv nor pip is available. See docs/user/plugins.md.
- macOS installer (WI-0235): the release workflow also starts the macOS installer build.

Changes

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

