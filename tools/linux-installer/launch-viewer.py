"""Start the BrkRaw viewer from the installation on Linux.

Run with the environment's python: <app>/tools/brkraw/bin/python launch-viewer.py [PATH]
With --check it runs `viewer --help`, opens a hidden window and looks at the fonts. Exit code 0: all is well;
1: something failed; 3: all that can be tested without a display is well, but there is no display for a window.
Keep in sync with tools/macos-installer/launch-viewer.py.
"""
import os
import sys


def _set_bundled_uv():
    """Point BRKRAW_UV at the bundled uv so the viewer Plugins tab finds it."""
    if os.environ.get("BRKRAW_UV"):
        return
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uv")
    if os.path.isfile(path):
        os.environ["BRKRAW_UV"] = path


def _check():
    try:
        import brkraw_viewer  # noqa: F401
        from brkraw.cli import main
        try:
            main(["viewer", "--help"])
        except SystemExit as exc:
            sys.stdout.flush()  # before any message of the window
            if exc.code in (0, None):
                return _check_window()
            print("check failed: viewer --help exited with %r" % (exc.code,), file=sys.stderr)
            return 1
        print("check failed: viewer --help returned without SystemExit", file=sys.stderr)
        return 1
    except BaseException:
        import traceback
        traceback.print_exc()
        return 1


def _check_window():
    import tkinter
    from tkinter import font

    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        if "display" not in str(exc):
            raise
        print("check: the viewer command answers, but no window could be tested: %s" % exc, file=sys.stderr)
        return 3
    root.withdraw()
    system = root.tk.call("tk::pkgconfig", "get", "fontsystem")
    name = font.nametofont("TkDefaultFont").actual("family")
    tkinter.Label(root, text="BrkRaw").pack()
    root.update()
    root.destroy()
    print("check: window ok, font system %s, font %s" % (system, name))
    if system != "xft":
        print("check failed: the font system is not xft", file=sys.stderr)
        return 1
    return 0


def _run():
    if "--check" in sys.argv[1:]:
        return _check()
    from brkraw.cli import main
    return main(["viewer", *sys.argv[1:]])  # a dataset to open, or other words of `brkraw viewer`


if __name__ == "__main__":
    _set_bundled_uv()
    sys.exit(_run())
