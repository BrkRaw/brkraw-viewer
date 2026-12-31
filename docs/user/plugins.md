# Plugin manager

BrkRaw plugins are separate Python packages: viewer extensions, converter hooks and command line tools (for example brkraw-fmri, brkraw-dti, brkraw-mrs, brkraw-bids and brkraw-backup), and niseg, the brain-mask segmentation that brkraw-fmri uses. The Plugin manager installs them into the environment the viewer runs in.

## Open it

Open the **Extensions** menu (top bar, right of the Hook controls) and choose **Install extensions...**. The **Plugin manager** window has the list **Installed** and, below it, a list **Available** of known plugins. **Install hooks...** in the Hook gear menu and **Manage packages...** in the Packages section of the Config tab open the same window. **Available** depends on where you opened it: it lists viewer extensions from the **Extensions** menu, converter hooks from **Install hooks...** and command line (CLI) plugins from **Manage packages...**. niseg is none of these, so it is not in **Available** ([install it by name](#niseg)). The main window has no tab of its own for it.

## What is installed, and what is new

**Installed** lists `brkraw`, `brkraw-viewer`, every plugin and the installer (uv or pip), with these columns among others:

- **Version**: what you have now.
- **Newest**: the newest version on the package index for your Python, looked up when the window opens; `-` when it is not known. A pre-release counts only when you already have one, or the catalog marks the plugin as a pre-release.
- **Status**: for example **up to date**, **update available**, **not checked** (no answer), **not on PyPI**, **source checkout, not updated here** or **not updated here (shared tool)**.

**Refresh** reads both lists again and asks for the newest versions again. Without a network the line above the list says **Newest versions: not checked (no answer from the network)**; check the connection and press **Refresh**.

To look the versions up, the viewer sends the package index only package names (and, to say why a package stays back, a version number of that package). The installer also contacts the index when it works out or installs an update.

## Two kinds of installation

- **BrkRaw installers for Windows, macOS and Linux** let you update `brkraw`, the viewer, plugins and uv in this window.
  On [Linux](../install-linux.md#updating), this updates your own copy, whether you installed it with the
  `.run` file or started it from a `.deb` or `.rpm` package. The system package keeps its installed version.
- **Any other environment**, such as your own `pip install`, requires you to update `brkraw` and the viewer yourself.
  When the Plugin manager can prepare an update, it shows the command to run after you close BrkRaw.
  Otherwise, it explains why it cannot update the package there, for example if you installed a source checkout
  in editable mode. A plugin the viewer is not using yet
  is updated directly when the Plugin manager offers **Update**; an editable or repository install shows the reason
  instead.

When BrkRaw may not change the environment at all (a Python managed by the system, or folders you cannot write to), the window says so, and gives a command where there is one, instead of installing, updating or removing anything.

## Update one package

Select a row and press **Update**. An editable or repository install shows the reason instead.

- A plugin that the viewer is not using yet is updated directly when the Plugin manager offers **Update**, after the window shows the command and you confirm it.
- For `brkraw`, `brkraw-viewer`, a plugin already in use and, with our installers, uv, **Update** works like **Update all and restart** for that one row; the other packages in **Installed** change only as far as that row needs it.

## Update all and restart

1. Press **Update all and restart**. The viewer looks up the newest versions and works out which of them fit together. This can take a while; the buttons other than **Close** are gray meanwhile.
2. One question (**Update and restart**) lists what will change:
   - **These are updated:** each package with the old and new version;
   - what they also change or add;
   - **Not kept, because nothing here needs it** (installer installations only: something in the environment that no listed package needs);
   - **Not updated, or not to the newest version:** each with the reason, for example that a plugin does not allow the newer `brkraw`.
3. Choose **OK** to go on, or **Cancel** (nothing is changed).
4. With our installers, BrkRaw first builds and tries the new version beside the present one. You can go on working meanwhile. Then the viewer closes, with the usual question about unsaved labels (**Cancel** there keeps the viewer open and nothing is updated), a small **BrkRaw update** window shows the steps, and the viewer starts again. If BrkRaw is still open somewhere else, that window asks you to close it and choose **Try again**, or **Cancel**.

On Linux, after an update restarts a viewer you launched from a terminal, look for further messages in
`viewer.log` in the BrkRaw folder (by default `~/.local/share/BrkRaw`). The restarted viewer sends terminal
output there. If the log is a symbolic link or cannot be opened, those messages are discarded.

For a viewer installed in your own Python environment, the question is headed **Update**. Its list starts
with **These can be updated:**. Choose **OK** to see the command to run after closing BrkRaw. If you have
unsaved labels, the viewer asks about them first. The viewer stays open and the installation is unchanged.

If you close the Plugin manager (**Close**, **Esc** or the window's close button) while an update is being worked out or prepared, it asks **Stop the update?** **Yes** stops the update and closes the window; nothing of the present installation is changed, although a step that is running may still finish in the background. **No** (the default) keeps the window open and the update goes on.

Plugins are carried into the new version. With our installers, a plugin that is a source checkout or was installed from a repository cannot be carried over; **Remove** it first, then update.

### If an update fails

- If it fails before the viewer closes (for example no network, or the new version does not work), the version you have stays as it was.
- If the new version cannot be put in place or does not start, BrkRaw puts the version before back and starts it; if it cannot, the message says what to do.
- If an installer update fails while building, testing or switching versions, look for `update.log` in the
  `update` subfolder of the BrkRaw folder. The default folder is `%LOCALAPPDATA%\BrkRaw` on Windows,
  `~/Library/Application Support/BrkRaw` on macOS and `~/.local/share/BrkRaw` on Linux. A failed version
  lookup alone does not produce an update log.
- If the computer or BrkRaw stopped during the update, see Updating for [Windows](../install-windows.md#updating),
  [macOS](../install-macos.md#updating) or [Linux](../install-linux.md#updating).

## Install and remove

- **Install**: select a plugin in **Available**. **Remove**: select a plugin in **Installed** (`brkraw`, the viewer and the installer cannot be removed here).
- **Install by name...**: type a package name to install a plugin that **Available** does not show, for example `niseg` or one that is not in the catalog. Install only packages you trust.
- **Installer: Auto / pip / uv** chooses the tool; the choice is saved as `viewer.plugins.installer` (default `auto`), and the line beside it says which installer and which Python are used. **Auto** takes uv for an environment made by uv (its `pyvenv.cfg` has a `uv` key, as in the environments the BrkRaw installers make) or without pip, else pip. With our installers, an update with a restart uses uv; **Update** of a single plugin from PyPI that is not in use goes directly from PyPI with the chosen installer, pip too.
- **Install**, **Remove** and, when the Plugin manager offers it, **Update** of a plugin that is not in use act on the running environment, and the exact command is shown before it runs.
- The Windows, macOS and Linux installers include uv. The viewer can also find uv through the `BRKRAW_UV`
  environment variable (set it to the path of uv if you installed it elsewhere), on the `PATH` and in the
  usual installation folders. If the chosen installer is unavailable, the window tells you what to do.
- The columns of both lists fit their content; a description that is cut shows in full when you hover over it.
- After an install from the window that **Install extensions...** opened, the Extensions menu lists a newly installed extension at once; after an install from one of the other two places, choose **Reload** in the Extensions menu. Removing an extension that is already loaded needs a restart of the viewer; the window says so.

## niseg

niseg (rodent brain-mask segmentation, used by the brkraw-fmri Brain mask) is in the catalog, but not in **Available** (see [Open it](#open-it)). In the Plugin manager, press **Install by name...**, type `niseg`, press **OK** and confirm the command. Its dependency torch is installed together with niseg, so the first install is large and can take several minutes.

## Catalog

The catalog is read from the URL in the config setting `viewer.plugins.catalog_url`. When the setting is unset, the default catalog on the brkraw-viewer repository is read. When the catalog cannot be fetched or read, the copy that comes with the viewer is used.

```yaml
viewer:
  plugins:
    catalog_url: https://example.org/plugins_catalog.json
```

See [Config](config.md) for the config file.

## Pre-releases (TestPyPI)

A catalog entry marked as a pre-release from TestPyPI is installed or updated from the one file of that release on TestPyPI, checked against its checksum. Everything else it needs comes from PyPI (`https://pypi.org/simple/`). The viewer asks TestPyPI first. It uses PyPI instead only when the version you have is on PyPI and not on TestPyPI.

## If something fails

For an install, a removal or the update of a plugin that is not in use, the installer output is shown in the window. Fix the cause (network, permissions on the environment) and run the action again. **Another installation or update still runs** means: wait until it is done. For an update with a restart, see [If an update fails](#if-an-update-fails).
