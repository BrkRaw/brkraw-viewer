"""The work of the package's brkraw-viewer: "package-start.py DATA APP CONTENT [WORD ...]" (starter.sh starts it).

It installs BrkRaw into APP with install.sh of CONTENT when there is no installation, or when the one there was made by a
package of another version and no newer viewer is in it (one that the user updated from inside stays). Then it becomes
APP/bin/brkraw-viewer. It runs with the Python of CONTENT, which only reads that folder.
"""
import contextlib
import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from xml.sax.saxutils import escape

HELP = """BrkRaw Viewer

  brkraw-viewer              start the viewer (the first start installs it for you, without network)
  brkraw-viewer --check      test it: the viewer, a hidden window, smooth fonts
  brkraw-viewer --uninstall  remove your installation; your settings and kept work stay
  brkraw-viewer --version    print the version of this package

Your installation is in %s. Removing the package leaves it."""


def say(text):
    with contextlib.suppress(OSError, ValueError):
        print(text, flush=True)


def version_key(version):
    """The order of the versions (PEP 440, the forms BrkRaw uses)."""
    release, pre, number, post, dev = re.match(
        r"v?(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?(?:\.post(\d+))?(?:\.dev(\d+))?", version).groups()
    release = [int(part) for part in release.split(".")]
    while release and release[-1] == 0:
        release.pop()
    if pre:
        stage = ({"a": 0, "b": 1, "rc": 2}[pre], int(number))
    else:
        stage = (-1, 0) if dev and not post else (3, 0)
    return release, stage, -1 if post is None else int(post), float("inf") if dev is None else int(dev)


def wheel_version(content):
    wheel, = glob.glob(os.path.join(glob.escape(content), "wheels", "brkraw_viewer-*.whl"))
    return os.path.basename(wheel).split("-")[1]


def installed_version(app):
    """The version of the viewer in the installation; None when there is no installation that can start."""
    env = os.path.join(app, "tools", "brkraw")
    if not (os.path.isfile(os.path.join(app, "bin", "brkraw-viewer")) and os.path.exists(
            os.path.join(env, "bin", "python"))):
        return None
    found = glob.glob(os.path.join(glob.escape(env), "lib", "python*", "site-packages", "brkraw_viewer-*.dist-info"))
    versions = [os.path.basename(path)[len("brkraw_viewer-"):-len(".dist-info")] for path in found]
    return max(versions, key=version_key) if versions else None


def record(app):
    try:
        with open(os.path.join(app, "installed.json"), encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return {}


def mark(app, version):
    """Note that the package of this version made the installation; setup.py keeps what it does not know."""
    data = record(app)
    data["package"] = version
    path = os.path.join(app, "installed.json")
    with open(path + ".part", "w", encoding="utf-8") as file:
        file.write(json.dumps(data, indent=1) + "\n")
    os.replace(path + ".part", path)


def needed(app, content, about):
    have = installed_version(app)
    if have is None:
        return True
    by = record(app).get("package")
    return (by is not None and by != about["version"]
            and version_key(have) <= version_key(wheel_version(content)))


# ---- the sign of life ----

def fonts_file(content, folder):
    """Write a fontconfig file for the fonts of the content into the folder and return its path.

    The Python of the content was not adapted to its folder, so its fontconfig finds no file of its own; and a system
    may have no fonts at all.
    """
    path = os.path.join(folder, "fonts.conf")
    with open(path, "w", encoding="utf-8") as file:
        file.write("<fontconfig><dir>%s</dir><cachedir>%s</cachedir>"
                   '<match target="pattern"><edit name="family" mode="append_last"><string>DejaVu Sans</string>'
                   "</edit></match></fontconfig>\n"
                   % (escape(os.path.join(content, "python", "fonts")), escape(folder)))
    return path


def window(content):
    """An empty window of Tk with the Python of the content; None when there is no display for one."""
    if not os.environ.get("DISPLAY"):
        return None
    before = dict(os.environ)
    folder = None
    try:
        # This Python was not adapted to its folder, so Tcl and fontconfig are told where their files are.
        for variable, name in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
            os.environ[variable] = os.path.join(content, "python", "lib", name)
        folder = tempfile.mkdtemp(prefix="brkraw-fonts-")
        os.environ["FONTCONFIG_FILE"] = fonts_file(content, folder)
        import tkinter
        root = tkinter.Tk(className="BrkRaw")
        root.title("BrkRaw Viewer")
        root.tk.call("tk", "appname", "brkraw-setup")
        # Fontconfig reads its file when a font is first needed: now, while the variable is set.
        root.tk.call("font", "measure", "TkDefaultFont", "BrkRaw")
        return root
    except Exception as error:
        say("No window can be shown: %s" % error)
        return None
    finally:
        os.environ.clear()  # the programs started from here get the environment as it was
        os.environ.update(before)
        if folder:
            shutil.rmtree(folder, ignore_errors=True)


def wait(content, text, done):
    """Return when done() is true; show a window with a moving bar meanwhile, where there is a display."""
    root = window(content)
    if root is not None:
        from tkinter import ttk
        ttk.Label(root, text=text, padding=(24, 18, 24, 8), justify="center").pack()
        bar = ttk.Progressbar(root, mode="indeterminate", length=320)
        bar.pack(padx=24, pady=(0, 20))
        bar.start(12)
        root.protocol("WM_DELETE_WINDOW", root.iconify)  # the work goes on; the window only shows it

        def poll():
            if done():
                root.destroy()
            else:
                root.after(200, poll)

        root.after(0, poll)
        root.mainloop()
    while not done():
        time.sleep(0.2)


def show_error(content, text):
    root = window(content)
    if root is None:
        return
    from tkinter import ttk
    ttk.Label(root, text=text, padding=(24, 18, 24, 12), wraplength=520).pack()
    ttk.Button(root, text="Close", command=root.destroy).pack(pady=(0, 16))
    root.mainloop()


# ---- install ----

class Lock:
    """One start at a time installs. A disk without locks stops nothing; setup.py has its own lock too."""

    def __init__(self, data, content):
        self.path = os.path.join(data, ".BrkRaw-package.lock")
        self.file = None
        try:
            os.makedirs(data, exist_ok=True)
            self.file = open(self.path, "a")
            if not self.take():
                say("Another start of BrkRaw Viewer is installing it. Waiting until it has ended ...")
                wait(content, "Another start of BrkRaw Viewer is installing it.\nWaiting ...", self.take)
        except OSError:
            pass

    def take(self):
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        except OSError:
            pass
        return True

    def release(self):
        if self.file:
            self.file.close()


def install(app, content, about):
    """Run install.sh; return None, or the last lines it said when it failed."""
    say("Preparing BrkRaw Viewer %s for you. This is done once and needs no network." % about["version"])
    lines = []
    process = subprocess.Popen(["sh", os.path.join(content, "install.sh"), content, "--no-menu"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def read():
        for line in process.stdout:
            lines.append(line.decode("utf-8", "replace").rstrip())
            say(lines[-1])

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    wait(content, "Preparing BrkRaw Viewer %s.\nThis is done once and can take some minutes." % about["version"],
         lambda: process.poll() is not None and not reader.is_alive())
    if process.returncode == 0:
        mark(app, about["version"])
        return None
    return "\n".join(lines[-8:]) or "install.sh ended with %s" % process.returncode


def uninstall(data, app, content):
    if not os.path.isdir(app):
        say("BrkRaw is not installed in %s." % app)
        return 1
    lock = Lock(data, content)
    code = subprocess.call([sys.executable, "-I", "-B", "-X", "utf8", os.path.join(content, "setup.py"),
                            "uninstall", app])
    if code == 0:
        with contextlib.suppress(OSError):
            os.unlink(lock.path)
    lock.release()
    return code


def main(data, app, content, words):
    os.umask(0o022)
    with open(os.path.join(content, "about.json"), encoding="utf-8") as file:
        about = json.load(file)
    if "--help" in words or "-h" in words:
        say(HELP % app)
        return 0
    if "--version" in words:
        say(about["version"])
        return 0
    if "--uninstall" in words:
        return uninstall(data, app, content)
    from_menu = "--from-menu" in words
    lock = Lock(data, content)
    error = install(app, content, about) if needed(app, content, about) else None
    lock.release()
    starter = os.path.join(app, "bin", "brkraw-viewer")
    if error:
        if installed_version(app) is None:
            say("BrkRaw Viewer could not be prepared.")
            if from_menu:
                show_error(content, "BrkRaw Viewer could not be prepared.\n\n" + error)
            return 1
        text = "BrkRaw Viewer could not be brought to %s. The installed one is started." % about["version"]
        say(text)
        if from_menu and shutil.which("notify-send"):
            subprocess.call(["notify-send", "BrkRaw Viewer", text])
    if from_menu:  # brkraw-viewer of the installation knows it only as its first word
        words = ["--from-menu"] + [word for word in words if word != "--from-menu"]
    sys.stdout.flush()
    os.execv(starter, [starter] + words)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]))
