"""Install BrkRaw into a folder of the user, or remove it. Started by install.sh, the .run file and uninstall.sh.

    setup.py install APP CONTENT [--no-menu]
    setup.py uninstall APP [--keep-python]

CONTENT is only read. A new Python and a new environment are made beside the old ones and tried; two renames then put
the environment in place. Whatever fails, everything is put back. Runs with CONTENT/python, whose own path is not
adapted yet, so nothing here may need more than the standard library.

APP afterward:
    python/<version>-<n>   the Python of BrkRaw, adapted to this path
    tools/brkraw           the environment with brkraw and brkraw-viewer (relocatable: it may be renamed)
    tools/lib              links to the scripts of Tcl and Tk (link_tcl)
    bin, uv, launch-viewer.py, setup.py, uninstall.sh, install.log
    installed.json         what was made outside APP
    update, cache, uv.old  what updates from inside the viewer make (updater.py)
"""
import contextlib
import errno
import fcntl
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from xml.sax.saxutils import escape

TCL = ("tcl8.6", "tk8.6")
ENTRY = "org.brkraw.viewer"  # the name of the menu entry and of its icons
MARK = ".brkraw-installer"  # in each Python folder made here; others are never removed
LEFTOVERS = ("brkraw.new", "brkraw.old", "brkraw.old2", "brkraw.next")  # ours, and those of an update from inside
APP_FILES = ("bin/brkraw", "bin/brkraw-viewer", "uv", "launch-viewer.py", "setup.py", "uninstall.sh",
             "installed.json", "viewer.log")
UV_KEPT = ("uv.old", "uv.old.part")  # the uv before an update, until the new version has started well
NOTE = "update/switch.json"  # there while an update is not finished (updater.py)


class Failed(Exception):
    """A plain reason for the user."""


def say(text, stream=None):
    """Print for the user. A terminal that takes nothing (closed, or a full disk) stops nothing."""
    stream = stream or sys.stdout
    try:
        print(text, file=stream, flush=True)
    except (OSError, ValueError):
        with contextlib.suppress(OSError, ValueError):  # or Python fails again when it ends
            os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())


def plain(error):
    if isinstance(error, OSError):
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            return "The disk is full, or your share of it is used up."
        return "%s: %s" % (error.strerror or error, error.filename) if error.filename else str(error)
    return str(error) or type(error).__name__


def remove(path):
    """Remove a file, a link (never what it points to) or a folder, also one without write permission."""
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        def again(function, name, _info):
            os.chmod(os.path.dirname(name), 0o700)
            if os.path.isdir(name) and not os.path.islink(name):
                os.chmod(name, 0o700)
            function(name)
        shutil.rmtree(path, onerror=again)


def running(app):
    """Processes of this computer that run from the Python of BrkRaw, without this one."""
    folder = os.path.realpath(os.path.join(app, "python")) + os.sep
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit() and int(name) != os.getpid():
            with contextlib.suppress(OSError):
                if os.readlink("/proc/%s/exe" % name).startswith(folder):
                    found.append(name)
    return found


def stop_if_running(app):
    # The switch is logged before the updater's window closes. The viewer's
    # worker can also outlive its window briefly. Never remove a live Python.
    deadline = time.monotonic() + 3
    found = running(app)
    while found and time.monotonic() < deadline:
        time.sleep(0.2)
        found = running(app)
    if found:
        raise Failed("BrkRaw is running (process %s). Close it first, then start this again." % ", ".join(found))


class Log:
    """install.log; the open file is also the lock that keeps a second installation out."""

    def __init__(self, app):
        self.path = os.path.join(app, "install.log")
        self.file = open(self.path, "a", encoding="utf-8", errors="backslashreplace")
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failed("Another installation of BrkRaw is running. Wait until it has ended.") from None
        except OSError:
            pass  # a disk without locks

    def write(self, text):
        """A log that cannot be written (a full disk) stops nothing, least of all the way back."""
        with contextlib.suppress(OSError, ValueError):
            self.file.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), text))
            self.file.flush()


class Undo:
    """Changes that can be taken back, the last one first. Each is noted before it is made, so none is forgotten when
    the program is interrupted; taking back a change that was not made does nothing."""

    def __init__(self, log):
        self.log = log
        self.steps = []

    def back(self):
        """Take back every step, also after one that fails; return what could not be taken back."""
        failed = []
        while self.steps:
            function, args = self.steps.pop()
            try:
                function(*args)
            except Exception as error:
                failed.append("%s: %s" % (args[0], plain(error)))
                self.log.write("could not take back %s %s: %s" % (function.__name__, args[0], error))
        return failed

    def made(self, path):
        self.steps.append((remove, (path,)))

    def folder(self, path):
        """Make a folder and the missing ones above it; return those that were made."""
        if os.path.isdir(path):
            return []
        made = self.folder(os.path.dirname(path))
        self.steps.append((remove_empty, (path,)))
        os.mkdir(path)
        return made + [path]

    def rename(self, old, new):
        self.steps.append((rename_back, (new, old)))
        os.rename(old, new)

    def _put(self, path, put, *args):
        """Replace a file or link in one instant; undo brings back what was there."""
        if os.path.islink(path):
            self.steps.append((replace_link, (path, os.readlink(path))))
        elif os.path.isfile(path):
            self.steps.append((replace_file, (path, read(path), stat.S_IMODE(os.stat(path).st_mode))))
        elif os.path.lexists(path):
            raise Failed("%s is in the way. Move it elsewhere, then start this again." % path)
        else:
            self.made(path)
        put(path, *args)

    def file(self, path, data, mode=0o644):
        self._put(path, replace_file, data, mode)

    def link(self, path, target):
        self._put(path, replace_link, target)


def rename_back(new, old):
    if os.path.lexists(new) and not os.path.lexists(old):
        os.rename(new, old)


def remove_empty(path):
    if os.path.isdir(path) and not os.listdir(path):
        os.rmdir(path)


def replace_file(path, data, mode):
    part = path + ".part"
    try:
        remove(part)
        with open(part, "wb") as file:
            file.write(data)
        os.chmod(part, mode)
        os.replace(part, path)
    except BaseException:
        remove(part)
        raise


def replace_link(path, target):
    part = path + ".part"
    remove(part)
    os.symlink(target, part)
    os.replace(part, path)


def read(path):
    with open(path, "rb") as file:
        return file.read()


# ---- the Python of BrkRaw ----

def copy_tree(source, target):
    """Copy a folder. The new files belong to the user and can be changed, however the old ones are protected."""
    os.mkdir(target)
    for name in os.listdir(source):
        old, new = os.path.join(source, name), os.path.join(target, name)
        if os.path.islink(old):
            os.symlink(os.readlink(old), new)
        elif os.path.isdir(old):
            copy_tree(old, new)
        else:
            shutil.copyfile(old, new)
            os.chmod(new, 0o755 if os.stat(old).st_mode & 0o100 else 0o644)


def adapt(folder):
    """Write the path of the folder into the files that need it (relocate.json: the list of the conda packages)."""
    path = os.fsencode(folder)
    for name, (mode, placeholder) in json.loads(read(os.path.join(folder, "relocate.json"))).items():
        old, file = placeholder.encode(), os.path.join(folder, name)
        data = read(file)
        if mode == "binary":
            # A text in a program keeps its length: it is filled up with zeros.
            def shorter(match):
                text = match.group()
                return text.replace(old, path) + b"\0" * ((len(old) - len(path)) * text.count(old))
            data = re.sub(re.escape(old) + rb"[^\0]*\0", shorter, data)
        elif name.endswith(".py"):
            data = data.replace(old, path.replace(b"\\", b"\\\\").replace(b"'", b"\\'").replace(b'"', b'\\"'))
        elif name.endswith((".conf", ".xml")):
            data = data.replace(old, os.fsencode(escape(folder)))
        else:
            data = data.replace(old, path)
        with open(file, "r+b") as out:
            out.write(data)
            out.truncate()


def link_tcl(undo, folder, target):
    """Links to the scripts of Tcl and Tk in FOLDER/lib, relative to it.

    Tcl reads the path that adapt() wrote into it wrongly when it holds a letter beyond ASCII. It also looks into
    <environment>/lib and into the lib beside the environment, and reads those paths rightly.
    """
    undo.folder(os.path.join(folder, "lib"))
    for name in TCL:
        undo.link(os.path.join(folder, "lib", name), os.path.join(target, "lib", name))


# ---- the menu ----

def desktop_entry(starter):
    quoted = re.sub(r'(["`$\\])', r"\\\1", starter).replace("\\", "\\\\").replace("%", "%%")
    return os.fsencode("\n".join((
        "[Desktop Entry]", "Type=Application", "Version=1.0", "Name=BrkRaw Viewer",
        "GenericName=MRI Data Viewer", "Comment=Look at Bruker ParaVision data and convert it",
        'Exec="%s" --from-menu %%f' % quoted, "Icon=" + ENTRY, "Terminal=false",
        "Categories=Science;MedicalSoftware;", "Keywords=Bruker;ParaVision;MRI;NIfTI;", "")))


def add_to_menu(undo, app, content):
    """The menu entry, its icons and the link in ~/.local/bin; return what was made outside the app."""
    data = os.path.dirname(app)
    files, folders = [], []
    icons = os.path.join(data, "icons", "hicolor")
    for name in sorted(os.listdir(os.path.join(content, "icons"))):
        size = name.split(".")[0]
        folder = os.path.join(icons, "%sx%s" % (size, size), "apps")
        folders += undo.folder(folder)
        files.append(os.path.join(folder, ENTRY + ".png"))
        undo.file(files[-1], read(os.path.join(content, "icons", name)))
    os.utime(icons)  # tells the desktop that its list of icons is old
    folder = os.path.join(data, "applications")
    folders += undo.folder(folder)
    files.append(os.path.join(folder, ENTRY + ".desktop"))
    undo.file(files[-1], desktop_entry(os.path.join(app, "bin", "brkraw-viewer")))

    command = os.path.join(app, "bin", "brkraw")
    folder = os.path.join(os.path.expanduser("~"), ".local", "bin")
    link = os.path.join(folder, "brkraw")
    if os.path.lexists(link) and not (os.path.islink(link) and os.readlink(link) == command):
        say("Another brkraw is in %s; it stays. The new one is %s" % (folder, command))
    else:
        folders += undo.folder(folder)
        undo.link(link, command)
        files.append(link)
        if folder not in os.environ.get("PATH", "").split(":"):
            say("The command brkraw is in %s, which is not in your PATH now; many systems add it at the next login."
                % folder)
    return files, folders


# ---- install ----

class Step:
    """Names what is being done, for the user and the log, and lets a test stop exactly there."""

    def __init__(self, log):
        self.log = log
        self.text = "Starting"

    def __call__(self, name, text):
        self.text = text
        self.log.write("step %s: %s" % (name, text))
        say(text + " ...")
        # Only for test.sh: "fail NAME", "kill NAME", "wait NAME" (until the test interrupts it), or "full NAME" (the
        # disk is full: this step fails, and so does every later write to the log).
        wanted = os.environ.get("BRKRAW_SETUP_TEST", "").split()
        if wanted == ["fail", name]:
            raise Failed("a failure asked for by a test")
        if wanted == ["full", name]:
            self.log.file = open("/dev/full", "w")
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        if wanted == ["kill", name]:
            os.kill(os.getpid(), signal.SIGKILL)
        if wanted == ["wait", name]:
            say("Waiting at %s for a signal" % name)
            time.sleep(600)
            raise Failed("no signal came")


def run(log, command, env, codes=(0,), cwd=None):
    log.write("run: %r" % (command,))
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=env, cwd=cwd, timeout=900)
    except subprocess.TimeoutExpired:
        raise Failed("It did not end within 15 minutes.") from None
    text = done.stdout.decode("utf-8", "replace").rstrip()
    log.write("exit code %d\n%s" % (done.returncode, text))
    if done.returncode not in codes:
        raise Failed("The last message was: %s" % (text.splitlines() or ["(none)"])[-1].strip())
    return done.returncode


def unfinished(app):
    """As updater.py decides it: its note is there, or the environment is missing and the one before is kept."""
    now = os.path.join(app, "tools", "brkraw")
    old = now + ".old"
    return os.path.lexists(os.path.join(app, NOTE)) or (
        not os.path.lexists(now) and os.path.isdir(old) and not os.path.islink(old))


def put_right(app, log):
    """Finish an unfinished update from inside the viewer with the updater's own repair, before anything is moved."""
    work = os.path.join(app, "update")
    if os.path.islink(os.path.join(app, "tools")) or os.path.islink(work) or not unfinished(app):
        return
    updater = os.path.join(work, "run", "updater.py")
    if not os.path.isfile(updater):
        log.write("an unfinished update: its repair cannot be run; installing over it")
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    run(log, [sys.executable, "-I", "-B", updater, "repair", app], env, codes=(0, 1))
    if unfinished(app):
        raise Failed("BrkRaw is being updated, or an update could not be put right yet. Wait a few minutes, "
                     "then start this again.")


def recover(app, log):
    """Repair what a killed installation left: the environment is missing only between the two renames."""
    tools = os.path.join(app, "tools")
    now, old = os.path.join(tools, "brkraw"), os.path.join(tools, "brkraw.old")
    if not os.path.lexists(now) and os.path.isdir(old):
        os.rename(old, now)
        log.write("an interrupted installation: the earlier environment is back")


def our_pythons(app):
    folder = os.path.join(app, "python")
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    return [n for n in names if os.path.isfile(os.path.join(folder, n, MARK))]


def unused_pythons(app):
    """Those of our Python folders that no environment uses; none when that cannot be told."""
    used = set()
    tools = os.path.join(app, "tools")
    for name in ("brkraw", *LEFTOVERS):
        python = os.path.join(tools, name, "bin", "python")
        if os.path.islink(python):
            used.add(os.path.basename(os.path.dirname(os.path.dirname(os.readlink(python)))))
        elif os.path.lexists(os.path.join(tools, name)):
            return []
    return [n for n in our_pythons(app) if n not in used]


def install(app, content, menu):
    about = json.loads(read(os.path.join(content, "about.json")))
    if re.search(r"[\0-\x1f\x7f]", app):
        raise Failed("The path %r holds a control character; BrkRaw cannot be installed there." % app)
    number = 1
    while os.path.lexists(os.path.join(app, "python", "%s-%d" % (about["python"], number))):
        number += 1
    name = "%s-%d" % (about["python"], number)
    python = os.path.join(app, "python", name)
    places = json.loads(read(os.path.join(content, "python", "relocate.json")))
    longest = min(len(p) for _mode, p in places.values())
    if len(os.fsencode(python)) > longest:
        raise Failed("The path %s is too long (more than %d bytes)." % (python, longest))
    try:
        os.makedirs(app, exist_ok=True)
        log = Log(app)
    except OSError as error:
        raise Failed("Nothing can be written in %s: %s" % (app, plain(error))) from None
    log.write("=== BrkRaw %s into %s" % (about["version"], app))
    say("Installing BrkRaw %s in %s" % (about["version"], app))
    undo, step = Undo(log), Step(log)
    tools = os.path.join(app, "tools")
    now, new, old, older = (os.path.join(tools, "brkraw" + end) for end in ("", ".new", ".old", ".old2"))
    try:
        stop_if_running(app)
        put_right(app, log)
        recover(app, log)
        remove(new)
        if os.path.lexists(now):
            remove(older)
        for path in unused_pythons(app):
            remove(os.path.join(app, "python", path))
        free = shutil.disk_usage(app).free
        if free < about["size"]:
            raise Failed("The disk is too full: %d MB are needed, %d MB are free."
                         % (about["size"] // 10 ** 6, free // 10 ** 6))

        step("python", "Copying Python")
        undo.folder(os.path.dirname(python))
        undo.made(python)
        copy_tree(os.path.join(content, "python"), python)
        replace_file(os.path.join(python, MARK), b"made by the BrkRaw installer\n", 0o644)
        adapt(python)

        step("packages", "Installing brkraw and brkraw-viewer")
        undo.folder(tools)
        undo.made(new)
        cache = os.path.join(python, "cache")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("UV_", "PYTHON", "PIP_", "CONDA", "VIRTUAL_ENV", "TCL", "TK_"))}
        quiet = dict(env, UV_CACHE_DIR=cache, UV_NO_CONFIG="1", UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never",
                     UV_NO_PROGRESS="1")
        uv = os.path.join(content, "uv")
        run(log, [uv, "venv", "--relocatable", "--prompt", "brkraw",
                  "--python", os.path.join(python, "bin", "python3.12"), new], quiet)
        run(log, [uv, "pip", "install", "--python", new, "--no-index", "--find-links", "wheels", "--require-hashes",
                  "-r", "requirements.txt"], quiet, cwd=content)
        remove(cache)
        link_tcl(undo, new, os.path.join("..", "..", "..", "python", name))

        step("trial", "Trying the viewer")
        code = run(log, [os.path.join(new, "bin", "python"), os.path.join(content, "launch-viewer.py"), "--check"],
                   env, codes=(0, 3))

        step("switch", "Putting it in place")
        stop_if_running(app)  # again: the steps above took a while
        if os.path.lexists(now):
            if os.path.lexists(old):  # an update from inside keeps it until the next good start
                undo.rename(old, older)
            undo.rename(now, old)
            step("between", "The earlier version is set aside")
        undo.rename(new, now)
        link_tcl(undo, tools, os.path.join("..", "..", "python", name))  # for an environment made by an update

        step("commands", "Adding the commands")
        undo.folder(os.path.join(app, "bin"))
        for target, source, mode in (("uv", "uv", 0o755), ("launch-viewer.py", "launch-viewer.py", 0o644),
                                     ("setup.py", "setup.py", 0o644), ("uninstall.sh", "uninstall.sh", 0o755),
                                     ("bin/brkraw", "brkraw.sh", 0o755),
                                     ("bin/brkraw-viewer", "brkraw-viewer.sh", 0o755)):
            undo.file(os.path.join(app, target), read(os.path.join(content, source)), mode)

        record = {"files": [], "folders": []}
        with contextlib.suppress(OSError, ValueError):
            record.update(json.loads(read(os.path.join(app, "installed.json"))))
        if menu:
            step("menu", "Adding BrkRaw Viewer to the menu")
            files, folders = add_to_menu(undo, app, content)
            record["files"] += [f for f in files if f not in record["files"]]
            record["folders"] += [f for f in folders if f not in record["folders"]]
        record.update(schema=1, version=about["version"], python=name)
        undo.file(os.path.join(app, "installed.json"), (json.dumps(record, indent=1) + "\n").encode())

        step("last", "Testing the installed command")
        run(log, [os.path.join(app, "bin", "brkraw"), "--version"], env)
    except BaseException as error:
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, signal.SIG_IGN)  # taking back is not interrupted
        if not isinstance(error, (Failed, OSError, KeyboardInterrupt)):
            import traceback
            log.write(traceback.format_exc())
        reason = "It was interrupted." if isinstance(error, KeyboardInterrupt) else plain(error)
        log.write("FAILED at %s: %s" % (step.text, reason))
        failed = undo.back()
        if failed:
            state = "\n".join(["Not everything could be put back. Running the installer again repairs it."] + failed)
        elif os.path.lexists(now):
            state = "The earlier BrkRaw is as it was."
        else:
            state = "Nothing was installed."
        raise Failed("BrkRaw could not be installed. It failed at: %s\n%s\n%s\nLog: %s"
                     % (step.text, reason, state, log.path)) from None

    # From here on the new version is in use; what cannot be removed now goes at the next installation.
    # The note of an update goes first: what may be left of an earlier version is then never put back.
    leftovers = [os.path.join(tools, name) for name in LEFTOVERS] + [os.path.join(app, name) for name in UV_KEPT]
    if not os.path.islink(os.path.join(app, "update")):  # nothing is removed through a link
        leftovers[:0] = [os.path.join(app, NOTE), os.path.join(app, NOTE + ".part")]
    for path in leftovers:
        try:
            remove(path)
        except OSError as error:
            log.write("could not remove the earlier version: %s" % error)
    try:
        for path in unused_pythons(app):
            remove(os.path.join(app, "python", path))
    except OSError as error:
        log.write("could not remove the earlier Python: %s" % error)
    log.write("=== installed")
    if code == 3:
        say("There is no display here, so the window could not be tested. Run the file with --check on your desktop.")
    starter = os.path.join(app, "bin", "brkraw-viewer")
    say("BrkRaw %s is installed. %s %s" % (
        about["version"], "Open BrkRaw Viewer from the menu, or run:" if menu else "Start it with:", starter))
    say("To remove it: sh %s" % os.path.join(app, "uninstall.sh"))


# ---- uninstall ----

@contextlib.contextmanager
def hold_update(app):
    """An interrupted update leaves its lock file behind. Only a live updater holds the lock."""
    work = os.path.join(app, "update")
    lock = os.path.join(work, "lock")
    if os.path.islink(work) or os.path.islink(lock) or not os.path.isfile(lock):
        yield
        return
    with open(lock, "rb") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failed("BrkRaw is being updated. Wait for the update to finish, then remove it.") from None
        yield


def uninstall(app, keep_python):
    known = ("installed.json", "tools/brkraw", "tools/brkraw.old", "install.log")
    if not any(os.path.lexists(os.path.join(app, name)) for name in known):
        raise Failed("BrkRaw is not installed in %s." % app)
    log_path = os.path.join(app, "install.log")
    log = None if os.path.isdir(log_path) else Log(app)  # a folder of this name is not ours
    stop_if_running(app)
    with hold_update(app):
        remove_installation(app, keep_python, log_path, log)


def remove_installation(app, keep_python, log_path, log):
    record = {"files": [], "folders": []}
    with contextlib.suppress(OSError, ValueError):
        record.update(json.loads(read(os.path.join(app, "installed.json"))))
    left, kept = [], []

    def drop(path):
        try:
            remove(path)
        except OSError as error:
            left.append("%s: %s" % (path, plain(error)))

    def drop_file(path):
        """For the names under which only a file or a link was made: a folder there belongs to the user."""
        if os.path.lexists(path) and not (os.path.islink(path) or os.path.isfile(path)):
            kept.append(path)
        else:
            drop(path)

    for path in record["files"]:
        if os.path.basename(path) == "brkraw":  # the link; one that leads elsewhere by now is not ours
            if os.path.islink(path) and os.readlink(path) == os.path.join(app, "bin", "brkraw"):
                drop(path)
        elif os.path.basename(path).startswith(ENTRY + "."):
            drop_file(path)
    tools = os.path.join(app, "tools")
    for name in ("brkraw", *LEFTOVERS):
        drop(os.path.join(tools, name))
    for name in TCL:
        drop_file(os.path.join(tools, "lib", name))
    if not keep_python:
        for name in our_pythons(app):
            drop(os.path.join(app, "python", name))
    for name in ("update", "cache", *UV_KEPT):  # made by updates from inside the viewer
        drop(os.path.join(app, name))
    for name in APP_FILES:
        if not (keep_python and name in ("setup.py", "uninstall.sh")):
            drop_file(os.path.join(app, name))
    if left:
        raise Failed("\n".join(["Some of BrkRaw could not be removed:"] + left))
    if log:
        with contextlib.suppress(OSError):
            log.file.close()
    drop_file(log_path)
    if left:  # the log itself
        raise Failed("\n".join(["Some of BrkRaw could not be removed:"] + left))
    # Folders go only when they are empty, the inner ones first.
    folders = [os.path.join(app, "bin"), os.path.join(app, "python"), os.path.join(tools, "lib"), tools, app]
    for path in folders + sorted(record["folders"], key=len, reverse=True):
        with contextlib.suppress(OSError):
            os.rmdir(path)
    settings = os.environ.get("BRKRAW_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".brkraw")
    say("BrkRaw was removed, with the plugins that were installed in it.")
    for path in kept:
        say("Left, because the installer made no file there: %s" % path)
    say("Your settings, caches and kept work stay in %s. Your data was not touched." % settings)
    if not keep_python and os.path.isdir(app):
        say("Files that the installer did not make stay in %s." % app)


def interrupted(_number, _frame):
    raise KeyboardInterrupt


def main(words):
    os.umask(0o022)
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, interrupted)
    try:
        if words[0] == "install":
            install(words[1], words[2], "--no-menu" not in words[3:])
        else:
            uninstall(words[1], "--keep-python" in words[2:])
    except KeyboardInterrupt:
        say("Interrupted.", sys.stderr)
        return 130
    except (Failed, OSError) as error:
        say(plain(error), sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
