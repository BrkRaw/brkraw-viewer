"""Close a test window for real (shared by conftest.py and the GUI tests)."""

from __future__ import annotations


def is_open(root) -> bool:
    """True while the main window of ``root`` exists (``winfo exists .`` raises once it is gone)."""
    import tkinter as tk

    try:
        root.tk.call("winfo", "exists", ".")
    except tk.TclError:
        return False
    return True


def close_root(root) -> None:
    """Cancel the pending calls, destroy ``root`` and clear tkinter's default root when it is ``root``.

    The calls are cancelled with ``after cancel`` itself: ``Misc.after_cancel`` also deletes the Tcl
    command, which another widget owns, and ``destroy`` then stops halfway. A root that is already
    closed is fine; an error of ``destroy`` is raised. A root left alive would stay the default root,
    and images made without a master would bind to it in the next test.
    """
    import tkinter as tk

    try:
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            root.tk.call("after", "cancel", job)
        if is_open(root):
            root.destroy()
            if is_open(root):
                raise AssertionError("close_root: the window is still open after root.destroy()")
    finally:
        if getattr(tk, "_default_root", None) is root:
            tk._default_root = None
