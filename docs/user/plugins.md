# Plugin manager

Viewer extensions (brkraw-fmri, brkraw-backup, brkraw-dti, brkraw-mrs, brkraw-bids, niseg) are separate Python packages. The Plugin manager installs them into the environment the viewer runs in.

## Open it

Open the **Extensions** menu (top bar, right of the Hook controls) and choose the plugin manager entry, or press the **+** button where it is shown. The Plugin manager window lists the installed viewer extensions and a catalog of known ones. The main window has no tab of its own for it. In the Config tab, **Manage packages...** in the Packages section opens the same window for CLI plugins.

## Actions

- Install a catalog plugin, update an installed one, or remove it.
- Install by name: type a package name (for example `brkraw-dti`) to install a plugin that is not in the catalog.
- **Installer: Auto / pip / uv** chooses the tool; the choice is saved as `viewer.plugins.installer` (default `auto`), and the line beside it says which installer and which Python are used. **Auto** takes uv for an environment made by uv (its `pyvenv.cfg` has a `uv` key, as in the environments the BrkRaw installers make) or without pip, else pip.
- The installer acts on the running environment. The exact command is shown before it runs.
- In the Windows and macOS installer builds the window can use the uv bundled with the installer. The viewer also looks for uv through the `BRKRAW_UV` environment variable (set it to the path of uv if uv is installed elsewhere), on the `PATH` and in the usual install places. When the chosen installer is not available, the window says so and tells you what to do instead of failing silently.
- The columns of both lists fit their content; a description that is cut shows in full when you hover over it.
- After an install, the list in the Extensions menu refreshes by itself, so a newly installed extension can be chosen at once. Updating or removing an extension that is already loaded needs a restart of the viewer; the window says so.

## niseg

niseg (neural-network segmentation) is in the catalog. Select it in the Plugin manager and press Install; its dependency torch is installed together with niseg, so the first install is large and can take several minutes.

## Catalog

The catalog is read from the URL in the config setting `viewer.plugins.catalog_url`. When it is unset or cannot be fetched, the default catalog on the brkraw-viewer repository (or the bundled copy) is used.

```yaml
viewer:
  plugins:
    catalog_url: https://example.org/plugins_catalog.json
```

See [Config](config.md) for the config file.

## Pre-releases (TestPyPI)

Catalog entries marked as pre-releases are installed with PyPI (`https://pypi.org/simple/`) as the main index and TestPyPI (`https://test.pypi.org/simple/`) as the extra index. PyPI is searched first, so a package that exists on PyPI is never replaced by a TestPyPI copy, and a pre-release only on TestPyPI is still found.

## If something fails

The installer output is shown in the window. Fix the cause (network, permissions on the environment) and run the action again.

