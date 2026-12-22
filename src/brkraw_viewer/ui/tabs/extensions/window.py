from __future__ import annotations

import logging
import tkinter as tk
from typing import Any, Callable, Dict, List, Optional

from brkraw_viewer.app.services.hooks import load_viewer_hooks

logger = logging.getLogger("brkraw.viewer")


class ExtensionWindows:
    """Installed viewer extensions, each opened in its own Toplevel from the header menu."""

    def __init__(self, parent: tk.Misc, callbacks: Any) -> None:
        self._parent = parent
        self._cb = callbacks
        self._hooks: Dict[str, Any] = {}
        self._windows: Dict[str, tk.Toplevel] = {}
        self._geom: Dict[str, str] = {}
        self._data_open = False
        self._on_change: List[Callable[[], None]] = []
        self._hooks = self._collect_hooks()

    # ---- hooks ------------------------------------------------------------------------
    @staticmethod
    def _collect_hooks() -> Dict[str, Any]:
        available: Dict[str, Any] = {}
        for hook in load_viewer_hooks():
            build_tab = getattr(hook, "build_tab", None)
            if callable(build_tab):
                name = getattr(hook, "name", None) or getattr(hook, "tab_title", None) or "Extension"
                available[str(name)] = hook
        return available

    @staticmethod
    def _needs_data(hook: Any) -> bool:
        return bool(getattr(hook, "needs_data", True))

    def names(self) -> List[str]:
        return sorted(self._hooks.keys())

    def disabled_entries(self) -> List[str]:
        """Entries that need a dataset while none is open."""
        if self._data_open:
            return []
        return sorted(n for n, h in self._hooks.items() if self._needs_data(h))

    def open_names(self) -> List[str]:
        return sorted(self._windows.keys())

    def get_window(self, name: str) -> Optional[tk.Toplevel]:
        return self._windows.get(name)

    def add_change_listener(self, fn: Callable[[], None]) -> None:
        self._on_change.append(fn)

    def _changed(self) -> None:
        for fn in list(self._on_change):
            try:
                fn()
            except Exception:
                pass

    def reload(self) -> None:
        """Re-read the extension entry points; windows of extensions that vanished are closed."""
        self._hooks = self._collect_hooks()
        for name in list(self._windows):
            if name not in self._hooks:
                self.close(name)
        self._changed()

    def set_data_open(self, is_open: bool) -> None:
        self._data_open = bool(is_open)
        for name in list(self._windows):
            if name in self.disabled_entries():
                self.close(name)
        self._changed()

    # ---- windows ----------------------------------------------------------------------
    def open(self, name: str) -> Optional[tk.Toplevel]:
        """Open the extension in its own window, or raise the window when it is open already."""
        win = self._windows.get(name)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_set()
                    return win
            except Exception:
                pass
            self._windows.pop(name, None)
        hook = self._hooks.get(name)
        if hook is None or name in self.disabled_entries():
            return None
        build_tab = getattr(hook, "build_tab", None)
        if not callable(build_tab):
            return None
        win = tk.Toplevel(self._parent)
        try:
            from brkraw_viewer.ui.assets import apply_window_icon

            apply_window_icon(win)
        except Exception:
            pass
        win.title(name)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        try:
            widget = build_tab(win, self._cb)
        except Exception as exc:
            logger.warning("Failed to build extension tab for %s: %s", name, exc)
            win.destroy()
            return None
        if widget is None or not isinstance(widget, tk.Widget):
            if widget is not None:
                logger.warning("Extension %s returned non-widget tab: %s", name, widget)
            win.destroy()
            return None
        widget.grid(row=0, column=0, sticky="nsew")
        win.protocol("WM_DELETE_WINDOW", lambda n=name: self.close(n))
        self._windows[name] = win
        self._place(win, name, widget)
        self._changed()
        return win

    def _place(self, win: tk.Toplevel, name: str, widget: tk.Widget) -> None:
        try:
            win.update_idletasks()
        except Exception:
            pass
        geo = self._geom.get(name)
        try:
            if geo:
                win.geometry(geo)
            else:
                width = max(int(widget.winfo_reqwidth()) + 24, 360)
                height = max(int(widget.winfo_reqheight()) + 24, 240)
                win.geometry(f"{width}x{height}")
        except Exception:
            pass
        try:
            win.lift()
        except Exception:
            pass

    def close(self, name: str) -> None:
        win = self._windows.pop(name, None)
        if win is None:
            return
        try:
            self._geom[name] = win.geometry()
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass
        self._changed()

    def close_all(self) -> None:
        for name in list(self._windows):
            self.close(name)

    # ---- plugin manager ---------------------------------------------------------------
    def open_manager(self) -> None:
        from brkraw_viewer.ui.windows.plugin_manager import open_plugin_manager

        open_plugin_manager(self._parent, on_changed=self.manager_changed, kinds=["viewer-extension"])

    def manager_changed(self, action: str = "", msg: str = "") -> None:
        cb = getattr(self._cb, "on_extensions_changed", None)
        if callable(cb):
            cb()
        else:
            self.reload()
