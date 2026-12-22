"""One padding/spacing constant set shared by every section of the Viewer side panel."""

from __future__ import annotations

FRAME_PAD = (6, 4)  # padding of a section's content frame
ROW_GAP = 4  # vertical gap between rows inside a section
COL_GAP = 4  # horizontal gap between a label and its field, or between buttons
SECTION_GAP = 4  # vertical gap between sections
BUTTON_WIDTH = 6  # width (characters) of buttons that sit in one row
LAYER_BUTTON_WIDTH = 15  # the Layers box buttons (the longest label is "New label layer")
DEFAULT_PANEL_WIDTH = 340  # compact start width at 100 % Tk scaling (pixels)
MAX_SAVED_FRACTION = 0.6  # a saved width wider than this share of the window is ignored once
MIN_PANEL_WIDTH = 260  # smallest width the user can drag the side panel to (pixels)
MIN_TOOLS_HEIGHT = 60  # smallest height of the scrolling tools area above the Layers box (pixels)
LABEL_CHARS = 8  # the shared label column is as wide as this many digits of the default font
COMPACT_LINESPACE = 15  # default-font line height (pixels at 100 % scaling) above which the layout is compact


def scaled(widget, pixels: int) -> int:
    """``pixels`` at 100 % Tk scaling (96 dpi) converted to this display's scaling."""
    try:
        factor = float(widget.tk.call("tk", "scaling")) / (96.0 / 72.0)
    except Exception:
        factor = 1.0
    return max(int(round(pixels * factor)), 1)


def compact(widget) -> bool:
    """True when Tk draws large text for its scaling: X11 with Xft fonts (DejaVu Sans and the like).

    Paddings, gaps and a few widths are then tighter, so that the same controls show in the same window.
    With the smaller metrics (core X fonts, Windows, macOS) nothing changes.
    """
    try:
        from tkinter import font as tkfont

        if str(widget.tk.call("tk", "windowingsystem")) != "x11":
            return False
        # not nametofont(): it takes no root before Python 3.10
        height = tkfont.Font(root=widget, name="TkDefaultFont", exists=True).metrics("linespace")
        return int(height) > scaled(widget, COMPACT_LINESPACE)
    except Exception:
        return False


def label_minsize(widget) -> int:
    """Pixel width of the label column every section of the side panel uses (one shared width)."""
    try:
        from tkinter import font as tkfont

        font = tkfont.Font(root=widget, name="TkDefaultFont", exists=True)  # nametofont() has no root in 3.9
        return int(font.measure("0" * LABEL_CHARS))
    except Exception:
        return 64


def two_columns(frame) -> None:
    """The panel grid: a label column of one shared width, and a content column that stretches."""
    frame.columnconfigure(0, weight=0, minsize=label_minsize(frame))
    frame.columnconfigure(1, weight=1)


def button_row(parent, buttons, *, gap: int = COL_GAP) -> None:
    """Put ``buttons`` into one row of ``parent``: equal width by construction, right-aligned.

    Every button gets the same character width (the longest label); the columns have weight 0 and
    one uniform group, and an empty weight-1 column at the left takes the slack.
    """
    group = f"btnrow{id(parent)}"
    chars = max([len(str(b.cget("text"))) for b in buttons] + [1]) + 2
    parent.columnconfigure(0, weight=1)
    for idx, button in enumerate(buttons, start=1):
        button.configure(width=chars)
        button.grid(row=0, column=idx, sticky="", padx=(gap if idx > 1 else 0, 0))
        parent.columnconfigure(idx, weight=0, uniform=group)


def empty_hint_style(tree) -> str:
    """A label style whose background is the Treeview field background (the hint sits on the empty list body)."""
    from tkinter import ttk

    style = ttk.Style(tree)
    cls = tree.winfo_class()
    bg = (
        style.lookup(cls, "fieldbackground") or style.lookup(cls, "background")
        or style.lookup("Treeview", "fieldbackground") or style.lookup("Treeview", "background") or "white"
    )
    style.configure("EmptyHint.TLabel", background=bg, foreground="gray50")
    return "EmptyHint.TLabel"
