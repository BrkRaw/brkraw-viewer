# Install on macOS

The BrkRaw app sets up `brkraw-viewer` and the `brkraw` version it requires on macOS. You do not need to
install Python or any other tool first, and you do not need administrator rights. It runs on macOS 11 or
later, on both Apple silicon and Intel Macs.

## Download

1. Open the [brkraw-viewer releases page](https://github.com/brkraw/brkraw-viewer/releases).
2. Under the release you want, download `BrkRaw-<version>-macos.dmg` from the Assets list. Test builds are
   also available as the `BrkRaw-macOS` artifact of the `macos-installer` workflow on the Actions page.
3. Double-click the `.dmg` file to open it.
4. Drag **BrkRaw.app** onto the **Applications** shortcut in the window.

## First open: macOS blocks the app

The app is ad-hoc signed only; it is not notarized by Apple yet. For this reason macOS blocks it the first
time you open it. This is expected. Only do this for a file you downloaded from the official releases page
above.

Use either method:

- **System Settings > Privacy & Security**: try to open BrkRaw once, then scroll down to the Security
  section, click **Open Anyway** next to the message about BrkRaw, and confirm.
- **Right-click > Open**: in Finder, right-click (or Control-click) **BrkRaw.app**, choose **Open**, then
  click **Open** in the dialog.

You only need to do this once.

## First start

The first start installs Python and BrkRaw, with the Rust engine for the 3D view. A notification says "Installing BrkRaw, this takes a few
minutes". The app needs an internet connection at this point, because `uv` downloads Python 3.12. The
`brkraw` and `brkraw-viewer` packages themselves are bundled in the app; the engine is inside `brkraw-viewer`. When the
install ends, the viewer opens. Later starts open the viewer directly.

If the install fails, an alert names the log file to check (see below).

## What gets installed and where

Everything goes into your user account. Nothing is written outside your home folder.

| Path | Content |
| --- | --- |
| `~/Library/Application Support/BrkRaw/tools` | the environment holding `brkraw-viewer` and `brkraw` |
| `~/Library/Application Support/BrkRaw/bin` | the tool commands, including `brkraw` |
| `~/Library/Application Support/BrkRaw/python` | Python 3.12, installed by `uv` for BrkRaw only |
| `~/Library/Application Support/BrkRaw/cache` | the `uv` cache |
| `~/Library/Application Support/BrkRaw/update` | files and the log `update.log` of updates from the viewer |
| `~/Library/Logs/BrkRaw/install.log` | the install log |
| `~/Library/Logs/BrkRaw/viewer.log` | output of the viewer |

Your own Python installations are not touched.

## Logs

If a step fails, attach `~/Library/Logs/BrkRaw/install.log` (and `viewer.log` if the viewer itself fails)
when you report the problem on the [issue tracker](https://github.com/brkraw/brkraw-viewer/issues). After a
failed install the app tries again at the next start.

## Using brkraw from a terminal

The `brkraw` command is in the `bin` folder. Run it by its full path, or add the folder to your PATH:

```bash
"$HOME/Library/Application Support/BrkRaw/bin/brkraw" --version
export PATH="$HOME/Library/Application Support/BrkRaw/bin:$PATH"
```

## Adding plugins

The simplest way is the Plugin manager of the viewer (**Extensions** menu, **Install extensions...**), which can use the uv bundled in the app (see [Plugin manager](user/plugins.md)). The manual steps below do the same from a terminal.

The viewer and `brkraw` live in one `uv` tool environment, so a plugin must be installed into that same
environment. The environment is in the folder `tools` under the support folder; `uv` is bundled in the app
at `BrkRaw.app/Contents/Resources` (`uv-arm64` on Apple silicon, `uv-x86_64` on Intel). Point `uv` at the
BrkRaw folders and reinstall with the plugin added:

```bash
SUPPORT="$HOME/Library/Application Support/BrkRaw"
export UV_TOOL_DIR="$SUPPORT/tools" UV_TOOL_BIN_DIR="$SUPPORT/bin"
export UV_PYTHON_INSTALL_DIR="$SUPPORT/python" UV_CACHE_DIR="$SUPPORT/cache"
UV=/Applications/BrkRaw.app/Contents/Resources/uv-arm64   # uv-x86_64 on Intel
"$UV" tool install brkraw --with brkraw-viewer --with <plugin> --python 3.12 --force
```

Replace `<plugin>` with the plugin package name. The Rust engine of the 3D view is inside `brkraw-viewer`, so no
extra option is needed; see [Rust engine and numpy](user/viewer.md#rust-engine-and-numpy). If you also have your own `uv`, you can use it with the
same environment variables. A reinstall of the app version (see Updating) resets the environment to the
bundled packages, so repeat this step afterward.

## Updating

You can update from inside the viewer: open **Extensions** > **Install extensions...** and press **Update all and
restart**. It updates `brkraw`, `brkraw-viewer`, your plugins and `uv`, without downloading a new app; see
[Update all and restart](user/plugins.md#update-all-and-restart).

You can also use a newer app. Download the newer `BrkRaw-<version>-macos.dmg`, drag the new **BrkRaw.app** to
**Applications** and replace the old one. The first start of a new version runs the install step again. This is fine
over an installation that was updated from the viewer: it installs the versions the app carries, which can be older
than the ones you updated to (update from the viewer again then). Replacing the app with the same version installs
nothing again.

If an update from the viewer was cut off (for example the Mac was shut down), BrkRaw puts it right at the next start,
before the viewer opens. If it says that BrkRaw is being updated, wait a few minutes and start it again; if that
keeps coming, look at `viewer.log`.

## Uninstalling

1. Run `uninstall.sh` from the app's Resources folder. It removes the support folder and the logs folder
   with everything that updates left in them, and prints what it removed:

   ```bash
   /Applications/BrkRaw.app/Contents/Resources/uninstall.sh
   ```

2. Delete **BrkRaw.app** from Applications yourself (drag it to the Trash).

Uninstalling never touches your data folders or the brkraw configuration in `~/.brkraw`.
