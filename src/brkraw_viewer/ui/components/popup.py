"""One placement helper for every pop-up window of the viewer."""
from __future__ import annotations

import tkinter as tk
from typing import Optional, Tuple


def monitor_box(top: tk.Misc) -> Tuple[int, int, int, int]:
    """(x, y, width, height) of the monitor of ``top``'s window.

    The box is [0, sw) x [0, sh) unless the window's top-left corner lies outside it (another
    monitor); then that monitor's box. A window larger than the screen stays on box 0.
    """
    sw, sh = max(1, top.winfo_screenwidth()), max(1, top.winfo_screenheight())
    mx, my = top.winfo_rootx(), top.winfo_rooty()
    ox = (mx // sw) * sw if (mx < 0 or mx >= sw) else 0
    oy = (my // sh) * sh if (my < 0 or my >= sh) else 0
    return ox, oy, sw, sh


def popup_position(
    size: Tuple[int, int], anchor_box: Optional[Tuple[int, int, int, int]],
    main_box: Tuple[int, int, int, int], screen: Tuple[int, int, int, int], gap: int = 2,
) -> Tuple[int, int]:
    """Top-left of a pop-up of ``size`` (no Tk).

    With an ``anchor_box`` (x, y, w, h): right edges aligned, below the anchor, above it when there is no
    room below. Without one: centered over ``main_box``. Always clamped inside ``screen`` (x, y, w, h).
    """
    w, h = size
    ox, oy, sw, sh = screen
    if anchor_box is not None:
        ax, ay, aw, ah = anchor_box
        x = ax + aw - w
        y = ay + ah + gap
        if y + h > oy + sh:
            y = ay - h - gap
    else:
        mx, my, mw, mh = main_box
        x, y = mx + (mw - w) // 2, my + (mh - h) // 2
    x = max(ox, min(x, ox + sw - w))
    y = max(oy, min(y, oy + sh - h))
    return x, y


def place_popup(dlg: tk.Toplevel, main: tk.Misc, anchor: Optional[tk.Misc] = None) -> None:
    """Place ``dlg`` near ``anchor`` (or centered over ``main``) and make it transient to ``main``.

    The pop-up is measured while withdrawn and shown again afterward when it was visible.
    """
    top = main.winfo_toplevel()
    try:
        dlg.transient(top)
    except tk.TclError:
        pass
    try:
        was_shown = str(dlg.state()) != "withdrawn"
    except tk.TclError:
        was_shown = False
    if was_shown:
        dlg.withdraw()
    dlg.update_idletasks()
    size = (dlg.winfo_reqwidth(), dlg.winfo_reqheight())
    anchor_box = None
    if anchor is not None:
        anchor_box = (anchor.winfo_rootx(), anchor.winfo_rooty(), anchor.winfo_width(), anchor.winfo_height())
    main_box = (top.winfo_rootx(), top.winfo_rooty(), top.winfo_width(), top.winfo_height())
    x, y = popup_position(size, anchor_box, main_box, monitor_box(top))
    dlg.geometry(f"+{x}+{y}")
    if was_shown:
        dlg.deiconify()
