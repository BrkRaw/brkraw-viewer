"""Start the BrkRaw viewer without a console window.

The shortcut runs the installed tool environment's pythonw.exe with this file:
  {localappdata}\\BrkRaw\\tools\\brkraw-viewer\\Scripts\\pythonw.exe launch-viewer.pyw
With --check it imports brkraw_viewer, runs `viewer --help` and exits 0 only
if the viewer subcommand is registered (used by the smoke job).
"""
import sys


def _check():
    import brkraw_viewer  # noqa: F401
    from brkraw.cli import main
    try:
        main(["viewer", "--help"])
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 1
    return 1


def _run():
    if "--check" in sys.argv[1:]:
        return _check()
    from brkraw.cli import main
    return main(["viewer"])


if __name__ == "__main__":
    sys.exit(_run())
