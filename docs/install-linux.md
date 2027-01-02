# Install on Linux

Use the [`.run` installer](#install) for your own account without administrator rights. Administrators can install
a [`.deb` or `.rpm` package](#linux-packages) for everyone on the computer. Each user gets a separate copy.
All three downloads include Python, `brkraw`, `brkraw-viewer` and the Rust engine for the 3D view.

## Requirements

- An x86_64 (Intel or AMD, 64-bit) computer. For other processors, see
  [Installation](https://github.com/brkraw/brkraw-viewer#installation) in the README.
- A Linux with glibc 2.17 or newer (CentOS 7 has 2.17). Linux systems that use musl, such as Alpine, are not
  supported.
- The usual command-line tools of a Linux system, among them `tar`, `gzip` and `sha256sum`.
- To show a window, an X11 display. On a Wayland desktop this is XWayland.
- For the `.run` file, free space for at least twice the unpacked content in your home folder or on the disk
  where `XDG_DATA_HOME` points. For a package, allow space under `/opt` and for each user's copy.

## Download

Open the [brkraw-viewer releases page](https://github.com/brkraw/brkraw-viewer/releases) and look under **Assets**.
Choose one file. The examples below use 0.6.1. In each command, use the exact file name you downloaded.

| For | Download |
| --- | --- |
| Your account on any supported Linux system | `BrkRaw-0.6.1-linux-x86_64.run` |
| Debian or Ubuntu with APT | `brkraw-viewer_0.6.1_amd64.deb` |
| Fedora or Rocky Linux with DNF | `brkraw-viewer-0.6.1-1.x86_64.rpm` |

For test builds, sign in to GitHub and open the
[Linux Installer workflow](https://github.com/brkraw/brkraw-viewer/actions/workflows/linux-installer.yml).
Download and unzip `BrkRaw-Linux` for the installer or `BrkRaw-Linux-packages` for the packages.
Only run files from the official release or workflow.

## Linux packages

Open a terminal in the download folder. Run only the command for your system. Use `sudo` only for the package
manager. **Run the viewer, checks and per-user uninstall as yourself, without sudo or root privileges.**

On Debian or Ubuntu, install the `.deb` with APT.

```bash
sudo apt install ./brkraw-viewer_0.6.1_amd64.deb
```

On Fedora or Rocky Linux, install the `.rpm` with DNF.

```bash
sudo dnf install ./brkraw-viewer-0.6.1-1.x86_64.rpm
```

### First start and check

Choose **BrkRaw Viewer** from the desktop menu or run `/usr/bin/brkraw-viewer`. The package launcher refuses
to run as root. On first start, it uses the files in `/opt/brkraw` to set up your copy without a network
connection. Allow a few minutes.
The [default folder](#what-gets-installed-and-where) is `~/.local/share/BrkRaw`. If you already have a working
copy from the `.run` installer there, the launcher can use it.

To [check the installation](#check-the-installation) without opening a dataset, run the following command.
It also sets up your copy if this is your first start.

```bash
/usr/bin/brkraw-viewer --check
```

### Update a package installation

You can [update from inside the viewer](#updating) for your account alone. To update the system package,
close BrkRaw and run the appropriate install command above with the newer file. The next time you start
the package launcher, it checks your copy. If a different package version installed it, the launcher can
replace it unless your viewer is newer than the one in the package. Be ready to reinstall plugins you added.
If the launcher reports that it started the installed version after an update failed, check
[`install.log`](#logs) and resolve the error before starting again.

### Remove a package installation

1. Have each user wait for updates to finish, close BrkRaw and read the [uninstall warning](#uninstalling).
   Each user then runs `/usr/bin/brkraw-viewer --uninstall` without `sudo` to remove their copy and plugins.
   Check that removal succeeded for each user before removing the package. Starting the package launcher
   again can recreate the copy.
2. Then remove the system package with `sudo apt remove brkraw-viewer` or `sudo dnf remove brkraw-viewer`.

Removing the package alone leaves users' copies in place. If the package is already gone, use
`sh ~/.local/share/BrkRaw/uninstall.sh` to remove your copy.

## Install

For the `.run` installer, open a terminal in the download folder and run the file as yourself, without `sudo`.
Once you have the file, installation needs no network connection.

```bash
sh BrkRaw-0.6.1-linux-x86_64.run
```

The installation is done when the installer prints `BrkRaw <version> is installed.` If it ends without that line,
deal with the cause it names, if it names one, and run it again. If it says that the file is damaged, download the
file again.

You can install without a display, for example in an SSH session without X forwarding.
[Check the installation](#check-the-installation) on your desktop afterward to test the display.

## Start

Choose **BrkRaw Viewer** from the desktop menu. If it is missing, log out and back in or use a terminal.
To open a study from a terminal, replace `/path/to/study` with the path to your study folder.

| Installation | Command |
| --- | --- |
| `.deb` or `.rpm` | `brkraw-viewer /path/to/study` |
| `.run` | `~/.local/share/BrkRaw/bin/brkraw-viewer /path/to/study` |

Omit the path to start without specifying a study. To use the short command `brkraw-viewer` with the
`.run` installation, add the `bin` directory in your [BrkRaw folder](#what-gets-installed-and-where) to your `PATH`.

## Check the installation

```bash
sh BrkRaw-0.6.1-linux-x86_64.run --check
```

Both the `.run` command above and the package's `/usr/bin/brkraw-viewer --check` run `viewer --help` with the
installed BrkRaw, try to open a hidden window and check the font system. To test the viewer with a dataset,
[start it](#start).

| Exit code | Meaning |
| --- | --- |
| 0 | these tests passed |
| 3 | `viewer --help` worked, but the window test could not connect to a display |
| any other | something failed; read the message |

`~/.local/share/BrkRaw/bin/brkraw-viewer --check` runs the same tests without the `.run` file. The installer runs
them too, in its step `Trying the viewer`.

## Options

These options apply to the `.run` file.

| Option | Effect |
| --- | --- |
| `--check` | run the tests of [Check the installation](#check-the-installation); this does not start the viewer |
| `--uninstall` | remove BrkRaw; read [Uninstalling](#uninstalling) first |
| `--no-menu` | with an installation: add no menu entry and no link in `~/.local/bin`; those already there stay |
| `--unpack DIR` | only unpack the content into the new folder `DIR`; install it later with `sh DIR/install.sh` |
| `--version` | print the version |
| `--help` | print the usage text |

## What gets installed and where

BrkRaw is installed for your user account, in `~/.local/share/BrkRaw`. If `XDG_DATA_HOME` is set to a full path, that
folder is used in place of `~/.local/share` everywhere on this page. Keep the variable the same when you check,
update or uninstall so BrkRaw can find your copy. The last three rows apply only to the `.run` installer.

| Path | Content |
| --- | --- |
| `~/.local/share/BrkRaw/python` | Python 3.12, for BrkRaw only |
| `~/.local/share/BrkRaw/tools` | the environment holding `brkraw-viewer` and `brkraw` |
| `~/.local/share/BrkRaw/bin` | the `brkraw` and `brkraw-viewer` commands |
| `~/.local/share/BrkRaw/uv` | the `uv` package manager |
| `~/.local/share/BrkRaw/install.log` | the install log |
| `~/.local/share/BrkRaw/viewer.log` | viewer messages after a menu start or an update that restarts the viewer |
| `~/.local/share/BrkRaw/update/update.log` | log of updates from inside the viewer |
| `~/.local/share/BrkRaw/uninstall.sh` | the uninstaller |
| `~/.local/share/BrkRaw/launch-viewer.py`, `setup.py`, `installed.json` | files that the commands and the uninstaller use |
| `~/.local/share/applications/org.brkraw.viewer.desktop` | the menu entry (not with `--no-menu`) |
| `~/.local/share/icons/hicolor` | the icons of the menu entry (not with `--no-menu`) |
| `~/.local/bin/brkraw` | the link to the `brkraw` command (not with `--no-menu`, or if another `brkraw` is there) |

The installer does not change your own Python installations.

## Adding plugins

Use the Plugin manager of the viewer (**Extensions** menu, **Install extensions...**); see
[Plugin manager](user/plugins.md). It can use the `uv` that comes with BrkRaw. You need a network connection to
install a plugin from the package index.

## Updating

### From inside the viewer

With a network connection, open **Extensions** > **Install extensions...** and choose **Update all and restart**.
Review the proposed versions of `brkraw`, the viewer, plugins and `uv`, then choose **OK** to proceed.
This updates your copy whether you used the `.run`, `.deb` or `.rpm` file. See
[Update all and restart](user/plugins.md#update-all-and-restart) for plugin compatibility and recovery.

If an update is interrupted, wait for any running update to finish, then try starting BrkRaw again.
If it still fails, check the [logs](#logs) before reinstalling.

### From a newer download

For a `.deb` or `.rpm`, follow [Update a package installation](#update-a-package-installation).
For the standalone installer, download the newer `.run` file. Check the version before you run it.
The installer can replace a newer version with an older one.

Back up any personal files in the BrkRaw folder and make a list of your plugins. The installer replaces
the Python environment, so you may need to reinstall plugins. Your settings and kept work are in
`~/.brkraw` by default, outside the BrkRaw folder.

Wait for updates to finish, close BrkRaw and [run the new installer](#install) as yourself. After it prints
`BrkRaw <version> is installed.`, use the Plugin manager to reinstall any missing plugins.

## Uninstalling

**Wait for updates to finish and close BrkRaw before removing it.** The uninstaller waits up to 3 seconds
for processes using your copy of BrkRaw's Python to exit. If any are still running, it stops and lists
their process IDs. It also refuses removal while the updater holds the update lock. If removal stops,
wait for the update to finish, close any remaining BrkRaw processes and run the command again.

Uninstalling deletes BrkRaw and its plugins. It deletes the environment `tools/brkraw` and the Python folders that
the installer made under `python/` **with everything in them, files of your own included**. Do not keep files or
data of your own anywhere in the BrkRaw folder.

For a `.deb` or `.rpm`, follow [Remove a package installation](#remove-a-package-installation).
For a `.run` installation, run one of these commands as yourself.

```bash
sh ~/.local/share/BrkRaw/uninstall.sh
sh BrkRaw-0.6.1-linux-x86_64.run --uninstall
```

Look for the line `BrkRaw was removed, with the plugins that were installed in it.` If removal fails, read the
message and fix the problem before trying again. If the installed Python is missing, use the `.run` file
with `--uninstall` from the download folder.

Your settings and kept work are by default in `~/.brkraw`, outside the BrkRaw folder.

## Logs

When you report a problem on the [issue tracker](https://github.com/brkraw/brkraw-viewer/issues), include the
terminal output and the relevant log from `~/.local/share/BrkRaw`, if available. Check `install.log` for setup,
`update/update.log` for an update from inside the viewer and `viewer.log` for the viewer itself. After an update
restarts a viewer you launched from a terminal, look in `viewer.log` for further terminal messages.
If the updater cannot open the log or finds a symbolic link there, it discards those messages.
Review attachments before posting. They are public and can include folder and file names.
