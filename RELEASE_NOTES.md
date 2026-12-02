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

