"""Start the BrkRaw viewer from BrkRaw.app (macOS).

Run with the tool environment python: <support>/tools/brkraw/bin/python launch-viewer.py
With --check it runs `viewer --help` and exits 0 only if it ends with SystemExit(0) (or None).
Keep in sync with tools/windows-installer/launch-viewer.pyw.
"""
import os
import sys


def _redirect_streams():
    if sys.stdout is not None and sys.stderr is not None:
        return
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "BrkRaw")
    os.makedirs(folder, exist_ok=True)
    log = open(os.path.join(folder, "viewer.log"), "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log


def _set_bundled_uv():
    """Point BRKRAW_UV at the bundled uv so the viewer Plugins tab finds it."""
    if os.environ.get("BRKRAW_UV"):
        return
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(here, "uv")]
    support = os.path.expanduser("~/Library/Application Support/BrkRaw")
    candidates.append(os.path.join(support, "uv"))
    for path in candidates:
        if os.path.isfile(path):
            os.environ["BRKRAW_UV"] = path
            return


def _set_app_id():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BrkRaw.Viewer")
    except BaseException as exc:
        print("AppUserModelID not set: %r" % (exc,), file=sys.stderr)


def _check():
    try:
        import brkraw_viewer  # noqa: F401
        from brkraw.cli import main
        try:
            main(["viewer", "--help"])
        except SystemExit as exc:
            if exc.code in (0, None):
                return 0
            print("check failed: viewer --help exited with %r" % (exc.code,), file=sys.stderr)
            return 1
        print("check failed: viewer --help returned without SystemExit", file=sys.stderr)
        return 1
    except BaseException:
        import traceback
        traceback.print_exc()
        return 1


def _run():
    if "--check" in sys.argv[1:]:
        return _check()
    from brkraw.cli import main
    return main(["viewer"])


if __name__ == "__main__":
    _redirect_streams()
    _set_app_id()
    _set_bundled_uv()
    sys.exit(_run())
