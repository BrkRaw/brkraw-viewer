"""Print one JSON line describing this interpreter's Tk: version, windowing system, font system (xft or x11),
default font and its linespace.

Exit 1 when Tk cannot open a window. With ``--require-ci-fonts`` also exit 1 unless the fonts are the ones of
the PR CI runner (Xft, DejaVu Sans 10, linespace 17).
"""
import json
import platform
import sys


def probe():
    out = {"python": platform.python_version(), "executable": sys.executable}
    try:
        import tkinter as tk
        import tkinter.font as tkfont

        root = tk.Tk()
        root.update()
        out["tk"] = str(root.call("info", "patchlevel"))
        out["windowingsystem"] = str(root.call("tk", "windowingsystem"))
        try:
            out["fontsystem"] = str(root.call("::tk::pkgconfig", "get", "fontsystem"))
        except tk.TclError as exc:
            out["fontsystem"] = "unknown (%s)" % exc
        # not nametofont(): it has no root argument on Python 3.9
        font = tkfont.Font(root=root, name="TkDefaultFont", exists=True)
        out["default_font"] = font.actual()
        out["linespace"] = font.metrics("linespace")
        root.destroy()
    except Exception as exc:  # report, do not hide
        out["error"] = "%s: %s" % (type(exc).__name__, exc)
    return out


def main(argv):
    out = probe()
    print(json.dumps(out, sort_keys=True))
    if "error" in out:
        return 1
    if "--require-ci-fonts" in argv:
        font = out["default_font"]
        got = (out["fontsystem"], font["family"], font["size"], out["linespace"])
        want = ("xft", "DejaVu Sans", 10, 17)
        if got != want:
            print("Tk fonts differ from CI: got %r, want %r" % (got, want), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
