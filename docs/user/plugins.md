# Plugin manager

Viewer extensions (brkraw-fmri, brkraw-backup, brkraw-dti, brkraw-mrs, brkraw-bids) are separate Python packages. The Plugin manager installs them into the environment the viewer runs in.

## Open it

Extensions tab, then **Plugins...**. The window lists the installed plugins and a catalog of known ones.

## Actions

- Install a catalog plugin, update an installed one, or remove it.
- Install by name: type a package name (for example `brkraw-dti`) to install a plugin that is not in the catalog.
- The installer is uv when available, otherwise pip, and it acts on the running environment. The exact command is shown before it runs.
- Restart the viewer after an install so the new extension loads.

## Catalog

The catalog is read from the URL in the config setting `viewer.plugins.catalog_url`. When it is unset or cannot be fetched, the default catalog on the brkraw-viewer repository (or the bundled copy) is used.

```yaml
viewer:
  plugins:
    catalog_url: https://example.org/plugins_catalog.json
```

See [Config](config.md) for the config file.

## Pre-releases (TestPyPI)

Catalog entries marked as pre-releases are installed from TestPyPI (`https://test.pypi.org/simple/`) with PyPI as the extra index, so dependencies still resolve.

## If something fails

The installer output is shown in the window. Fix the cause (network, permissions on the environment) and run the action again.
