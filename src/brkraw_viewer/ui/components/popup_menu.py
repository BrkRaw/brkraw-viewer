"""The one function that opens a popup menu of the viewer (no other module calls ``tk_popup``).

On X11 ``tk_popup`` returns at once and the menu stays open under a global grab: that grab is how Tk sees a
click outside the menu, so it is never released here while the menu is open. On Windows and macOS
``tk_popup`` returns after the menu has closed.
"""

from __future__ import annotations

import logging
import tkinter as tk
from typing import Optional, Tuple

from .popup import monitor_box

logger = logging.getLogger(__name__)

#: the pointer has moved when it is more than this many pixels from where it was when the menu opened
MOVED = 3


def windowing_system(widget: tk.Misc) -> str:
    return str(widget.tk.call("tk", "windowingsystem"))


def menu_position(size: Tuple[int, int], button: Tuple[int, int, int, int],
                  screen: Tuple[int, int, int, int]) -> Tuple[int, int]:
    """Top-left of a button's menu of ``size`` (no Tk): below the button when there is room, else above it,
    else (a menu taller than both) beside it; never over it. ``button`` and ``screen`` are (x, y, w, h)."""
    w, h = size
    bx, by, bw, bh = button
    ox, oy, sw, sh = screen
    x = max(ox, min(bx, ox + sw - w))
    if by + bh + h <= oy + sh:
        return x, by + bh
    if by - h >= oy:
        return x, by - h
    y = max(oy, min(by + bh, oy + sh - h))
    return (bx + bw if bx + bw + w <= ox + sw else bx - w), y


def post_menu(menu: tk.Menu, *, button: Optional[tk.Misc] = None, at: Optional[Tuple[int, int]] = None,
              temporary: bool = False) -> None:
    """Open ``menu`` at its ``button``, or ``at`` a point of the screen (a right click).

    A click elsewhere or Escape closes it with its submenus and chooses nothing. Until the pointer moves,
    an entry that happens to lie under it is neither active nor chosen. A ``temporary`` menu (built for
    this one time) is destroyed once it is closed and its command has returned.
    """
    if button is None and at is None:
        raise ValueError("button, at: got neither, expected one of them")
    if windowing_system(menu) != "x11":
        if button is not None:
            at = button.winfo_rootx(), button.winfo_rooty() + button.winfo_height()
        if temporary:
            _replace_last(menu)
        try:
            menu.tk_popup(int(at[0]), int(at[1]))
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass
        return
    _close_open_menu(menu)
    if button is not None:
        menu.update_idletasks()  # the size asked for
        at = menu_position(
            (menu.winfo_reqwidth(), menu.winfo_reqheight()),
            (button.winfo_rootx(), button.winfo_rooty(), button.winfo_width(), button.winfo_height()),
            monitor_box(button))
    guard = menu.__dict__.get("_popup_guard")
    if guard is None:
        guard = menu.__dict__["_popup_guard"] = _Guard(menu, temporary)
    guard.start()
    # With this set Tk gives the grab back when it closes the menu (it sets it itself for a menu button).
    menu.tk.call("set", "::tk::Priv(tearoff)", 1)
    try:
        menu.tk_popup(int(at[0]), int(at[1]))
    except tk.TclError:  # another program holds the mouse: a menu without the grab could not be closed
        logger.warning("The menu could not be opened", exc_info=True)
        menu.unpost()


def _replace_last(menu: tk.Menu) -> None:
    """Windows and macOS: the command may run after ``tk_popup`` has returned, so a temporary menu goes when
    the next one of the same widget opens."""
    owner = menu.master.__dict__
    last = owner.get("_last_popup_menu")
    if last is not None and last is not menu:
        last.destroy()
    owner["_last_popup_menu"] = menu


def _close_open_menu(widget: tk.Misc) -> None:
    """Close the popup menu that is still open, as a click outside it does."""
    call = widget.tk.call
    path = str(call("set", "::tk::Priv(popup)"))
    if not path:
        return
    if int(call("winfo", "exists", path)):
        call("::tk::MenuUnpost", path)
    else:  # its window was closed with it
        call("set", "::tk::Priv(popup)", "")


class _Guard:
    """What Tk's own menu bindings lack, on one menu (X11); a handler returns "break" to keep an event from them."""

    def __init__(self, menu: tk.Menu, temporary: bool) -> None:
        self.menu = menu
        self.temporary = temporary
        self.start_at = (0, 0)
        self.still = True  # the pointer has not moved since the menu opened
        self.running = 0  # commands of a temporary menu that have not returned
        self.closed = False
        for sequence in ("<Enter>", "<Leave>", "<Motion>", "<ButtonRelease>"):
            menu.bind(sequence, self._on_pointer)
        menu.bind("<ButtonPress>", self._on_press)
        menu.bind("<Unmap>", self._on_unmap)
        for one in self._tree(menu):
            one.bind("<Escape>", self._on_escape)
            if temporary:
                for op, handler in (("enter", self._command_starts), ("leave", self._command_ends)):
                    one.tk.call("trace", "add", "execution", str(one), op, one.register(handler))

    def _tree(self, menu: tk.Menu) -> list:
        """``menu`` and its submenus."""
        found = [menu]
        last = menu.index("end")
        for i in range(0 if last is None else int(last) + 1):
            if menu.type(i) == "cascade" and str(menu.entrycget(i, "menu")):
                found += self._tree(menu.nametowidget(menu.entrycget(i, "menu")))
        return found

    def start(self) -> None:
        self.start_at = self.menu.winfo_pointerxy()
        self.still = True
        self.closed = False

    def _on_pointer(self, event: tk.Event) -> Optional[str]:
        """The menu came to lie under the pointer, or the button that opened it is let go: not a choice."""
        if self.still:
            dx, dy = event.x_root - self.start_at[0], event.y_root - self.start_at[1]
            self.still = max(abs(dx), abs(dy)) <= MOVED
        return "break" if self.still else None

    def _on_press(self, _event: tk.Event) -> None:
        self.still = False  # its release is the user's: with no active entry Tk closes the menu

    def _on_escape(self, _event: tk.Event) -> str:
        _close_open_menu(self.menu)  # from a submenu too, where Tk goes back one menu only
        return "break"

    # ----- the end of a temporary menu -----

    def _command_starts(self, command: str, *_args) -> None:
        self.running += self._is_invoke(command)

    def _command_ends(self, command: str, *_args) -> None:
        self.running -= self._is_invoke(command)
        self._destroy_when_done()

    def _is_invoke(self, command: str) -> bool:
        words = self.menu.tk.splitlist(command)
        return len(words) > 1 and words[1] == "invoke"

    def _on_unmap(self, event: tk.Event) -> None:
        if event.widget is self.menu:
            self.closed = True
            self._destroy_when_done()

    def _destroy_when_done(self) -> None:
        """Later, not here: Tk closes the menu first and runs the chosen command next, in one go."""
        if self.temporary and self.closed and not self.running:
            self.closed = False  # asked once
            menu, owner = self.menu, self.menu.master

            def finish() -> None:
                owner.deletecommand(name)
                if self.running:  # Tk is idle inside the command (a dialog): its end asks again
                    self.closed = True
                else:
                    menu.destroy()

            name = owner.register(finish)
            # catch: the owner may be gone, with its Tcl commands, before Tk is idle
            owner.tk.call("after", "idle", f"catch {{{name}}}")
