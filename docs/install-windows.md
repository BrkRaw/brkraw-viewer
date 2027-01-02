# Install on Windows

The BrkRaw installer sets up `brkraw-viewer` and the `brkraw` version it requires on Windows with a
normal setup wizard. You do not need to install Python or any other tool first, and you do not need
administrator rights.

## Download

1. Open the [brkraw-viewer releases page](https://github.com/brkraw/brkraw-viewer/releases).
2. Under the release you want, download `BrkRaw-Setup-<version>.exe` from the Assets list.
3. Double-click the file to start the wizard.

The installer is for 64-bit Windows.

## SmartScreen warning

The installer is not code-signed yet, so Windows SmartScreen shows "Windows protected your PC" and
"Unknown publisher". This is expected. To continue, click **More info**, then **Run anyway**. Only do
this for a file you downloaded from the official releases page above.

## What gets installed and where

Everything goes into one per-user folder, `%LOCALAPPDATA%\BrkRaw`
(usually `C:\Users\<you>\AppData\Local\BrkRaw`). No administrator rights are needed and nothing is
written to `Program Files`.

| Path | Content |
| --- | --- |
| `%LOCALAPPDATA%\BrkRaw\uv.exe` | the `uv` package manager, bundled with the installer |
| `%LOCALAPPDATA%\BrkRaw\python` | Python 3.12, installed by `uv` for BrkRaw only |
| `%LOCALAPPDATA%\BrkRaw\tools` | the environment holding `brkraw-viewer` and `brkraw` |
| `%LOCALAPPDATA%\BrkRaw\bin` | the `brkraw` command |
| `%LOCALAPPDATA%\BrkRaw\install.log` | the install log |
| `%LOCALAPPDATA%\BrkRaw\update` | files and the log `update.log` of updates from the viewer |

Your own Python installations are not touched. The installer needs an internet connection: during the
install, `uv` downloads Python 3.12 and the packages, which can take a few minutes.

The installer includes the Rust engine for the 3D view, which is inside the package `brkraw-viewer`. For an install with
`pip`, see [Rust engine and numpy](user/viewer.md#rust-engine-and-numpy).

## Desktop icon and Start menu

The wizard offers a **Create a desktop shortcut** checkbox (on by default). The shortcut is named
**BrkRaw Viewer** and opens the viewer without a console window. A **BrkRaw Viewer** entry is also added
to the Start menu.

## PATH option

The checkbox **Add BrkRaw to PATH (current user)** is off by default. If you turn it on, the
`%LOCALAPPDATA%\BrkRaw\bin` folder is added to your user PATH, so `brkraw` works from a new Command
Prompt or PowerShell window, for example:

```text
brkraw --version
brkraw viewer
```

Only your user PATH changes; the system PATH is not modified. Open a new terminal after installing so it
sees the change. Without this option the viewer still works from the shortcut.

## Updating

You can update from inside the viewer: open **Extensions** > **Install extensions...** and press **Update all and
restart**. It updates `brkraw`, `brkraw-viewer`, your plugins and `uv`, without downloading a new installer; see
[Update all and restart](user/plugins.md#update-all-and-restart).

You can also use a newer installer. Download the newer `BrkRaw-Setup-<version>.exe` and run it. It installs into the same folder and
replaces the installed versions of `brkraw-viewer` and `brkraw`. The installer reinstalls the tool environment
with `uv tool install ... --force`, so running it over an existing installation (the same or a newer version)
works without uninstalling first. This is also true over an installation that was updated from the viewer: the
installer installs the versions it carries, which can be older than the ones you updated to (update from the viewer
again then). If an update still fails, uninstall and run the new installer again.

If an update from the viewer was cut off (for example the computer was shut down) and BrkRaw no longer starts, run
the installer again: it first puts the unfinished update right. If the installer fails because an update is running
or a file is in use, close BrkRaw, restart the computer and run it again.

The installers are built by the release workflow, which waits (up to 20 minutes, retrying every 30 seconds)
until the matching `brkraw` and `brkraw-viewer` wheels are listed on the package index before it bundles them.
This only affects when a release's installer appears on the releases page; it changes nothing on your machine.

## Uninstalling

Open **Settings > Apps > Installed apps**, select **BrkRaw** and choose **Uninstall**. This removes the
whole `%LOCALAPPDATA%\BrkRaw` folder (Python, tools, `uv`, shortcuts, and what updates from the viewer left)
and the PATH entry, if you added one. It never touches your data folders or the brkraw configuration in `~/.brkraw`.

## Install log

The installer writes its steps and the output of `uv` to `%LOCALAPPDATA%\BrkRaw\install.log`. If a step
fails, the wizard shows the log path and stops. Attach this file when you report an installation problem
on the [issue tracker](https://github.com/brkraw/brkraw-viewer/issues).

## Prerelease and final builds

- **Final builds** install `brkraw-viewer` and `brkraw` from PyPI only.
- **Prerelease builds** (versions with `a`, `b` or `rc`, for example `0.5.0rc1`) are marked as
  prerelease on the releases page. They also use TestPyPI to find the matching packages and allow
  prerelease versions.

Choose a final build unless you want to try a new feature early. See
[Try new features](user/try-new-features.md) for details.

## Silent install

For scripted setups, the standard Inno Setup switches work, for example
`BrkRaw-Setup-<version>.exe /VERYSILENT /SUPPRESSMSGBOXES /LOG=setup.log`.
