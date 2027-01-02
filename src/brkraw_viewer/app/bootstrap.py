from __future__ import annotations

import logging
import sys
import threading
import tkinter as tk
import os
from pathlib import Path

from brkraw.core import config as config_core
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV, launch_registry_path
from brkraw_viewer.utils import debug_log

_ICON_REF: tk.PhotoImage | None = None

# The same name as in the shortcuts and the launcher of the installers (tools/).
APP_USER_MODEL_ID = "BrkRaw.Viewer"

# 1350 plus the 30 px fold strip of the left panel, so the views keep their width.
WINDOW_WIDTH = 1380
WINDOW_HEIGHT = 640
MIN_WIDTH = 800
MIN_HEIGHT = 600


SCREEN_MARGIN = 8
# Space kept free where the platform does not report a work area (menu bar and dock on macOS,
# panels on X11).
NON_WINDOWS_RESERVED_HEIGHT = 80

Area = tuple[int, int, int, int]  # x, y, width, height


def name_registry(registry: str | Path) -> None:
    """``--registry``: the registry of this viewer and its worker. The file is not looked for here."""
    os.environ[REGISTRY_PATH_ENV] = launch_registry_path(registry)


def say_refused_registry() -> threading.Thread:
    """One line in the log when the registry given at launch cannot be used; asked in a thread, the start goes on."""
    def ask() -> None:
        from brkraw_viewer.app.services import registry as registry_service

        found = registry_service.look(registry_service.registry_path())
        if found.state == registry_service.REFUSED:
            logging.getLogger("brkraw.viewer").warning(found.line)

    thread = threading.Thread(target=ask, name="registry-at-launch", daemon=True)
    thread.start()
    return thread


def fit_geometry(
    request: tuple[int, int],
    minimum: tuple[int, int],
    area: Area,
    *,
    margin: int = SCREEN_MARGIN,
) -> tuple[int, int, int, int, int, int]:
    """Fit a window into the usable screen area.

    Returns ``(width, height, x, y, min_width, min_height)``. The size is the request capped by
    the area minus ``margin`` on every side, the minimum size is capped the same way, and the
    window is centered in the area and never leaves it.
    """
    ax, ay, aw, ah = (int(v) for v in area)
    max_w = max(aw - 2 * margin, 1)
    max_h = max(ah - 2 * margin, 1)
    width = max(1, min(int(request[0]), max_w))
    height = max(1, min(int(request[1]), max_h))
    min_w = min(int(minimum[0]), max_w, width)
    min_h = min(int(minimum[1]), max_h, height)
    x = ax + (aw - width) // 2
    y = ay + (ah - height) // 2
    x = min(max(x, ax + margin), ax + aw - margin - width)
    y = min(max(y, ay + margin), ay + ah - margin - height)
    return width, height, x, y, min_w, min_h


def geometry_string(width: int, height: int, x: int, y: int) -> str:
    """Tk geometry string with an absolute position; a negative coordinate is written as "+-N"."""
    return f"{int(width)}x{int(height)}+{int(x)}+{int(y)}"


def usable_area(root: tk.Tk) -> Area:
    """Usable screen area (x, y, width, height) of the monitor under the pointer."""
    root.update_idletasks()
    px = root.winfo_pointerx()
    py = root.winfo_pointery()

    screen_x = 0
    screen_y = 0
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    work_area_found = False

    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]

            MonitorFromPoint = user32.MonitorFromPoint
            MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            MonitorFromPoint.restype = wintypes.HMONITOR

            GetMonitorInfoW = user32.GetMonitorInfoW
            GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
            GetMonitorInfoW.restype = wintypes.BOOL

            pt = wintypes.POINT(px, py)
            MONITOR_DEFAULTTONEAREST = 2
            hmon = MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)

            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork  # use work area (excludes taskbar)
                screen_x = int(r.left)
                screen_y = int(r.top)
                screen_w = int(r.right - r.left)
                screen_h = int(r.bottom - r.top)
                work_area_found = True
        except Exception:
            pass

    if not work_area_found:
        screen_h = max(screen_h - NON_WINDOWS_RESERVED_HEIGHT, 1)
    return screen_x, screen_y, int(screen_w), int(screen_h)


def center_on_current_monitor(
        root: tk.Tk, *,
        width: int | None = None,
        height: int | None = None,
        area: Area | None = None,
    ) -> None:
    # Make sure geometry info is available
    root.update_idletasks()

    w = int(width or root.winfo_width() or root.winfo_reqwidth())
    h = int(height or root.winfo_height() or root.winfo_reqheight())
    if area is None:
        area = usable_area(root)

    min_w, min_h = root.minsize()
    w, h, x, y, min_w, min_h = fit_geometry((w, h), (min_w, min_h), area)
    root.minsize(min_w, min_h)
    root.geometry(geometry_string(w, h, x, y))


def bring_to_front_once(root: "tk.Tk") -> None:
    def _try() -> None:
        try:
            root.deiconify()
        except Exception:
            pass
        try:
            root.lift()
        except Exception:
            pass

        try:
            root.attributes("-topmost", True)
            root.after(80, lambda: root.attributes("-topmost", False))
        except Exception:
            pass

        try:
            root.focus_force()
        except Exception:
            pass

    root.after(0, _try)
    root.after(250, _try)


def _icon_paths() -> tuple[Path, Path]:
    here = Path(__file__).resolve()
    assets = here.parents[1] / "assets"
    return assets / "icon.png", assets / "icon.ico"


def _set_app_icon(root: tk.Tk) -> None:
    try:
        png, ico = _icon_paths()
    except Exception:
        return

    if png.exists():
        try:
            global _ICON_REF
            img = tk.PhotoImage(master=root, file=str(png))
            root.iconphoto(True, img)
            _ICON_REF = img  # prevent GC (module-level ref)
        except Exception:
            pass

    if sys.platform == "win32" and ico.exists():
        # The default is for windows made later (also the dialogs of tkinter); the root gets its own.
        for option in ({"default": str(ico)}, {"bitmap": str(ico)}):
            try:
                root.iconbitmap(**option)
            except Exception:
                pass


def _set_app_user_model_id() -> None:
    """Windows: the taskbar groups the windows under BrkRaw and its icon, not under python.exe."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            APP_USER_MODEL_ID)
    except Exception:
        pass


def _new_root() -> tk.Tk:
    """``tk.Tk()``, with TCL_LIBRARY set for that call only where macOS needs it."""
    # macOS, a virtual environment, standard input not a terminal (as from Finder): Tk makes a second Tcl
    # interpreter that does not find init.tcl (astral-sh/python-build-standalone issue 939).
    before = os.environ.get("TCL_LIBRARY")
    if sys.platform != "darwin" or before:
        return tk.Tk()
    library = os.path.join(sys.base_prefix, "lib", f"tcl{tk.TclVersion}")
    if not os.path.isfile(os.path.join(library, "init.tcl")):
        return tk.Tk()
    os.environ["TCL_LIBRARY"] = library
    try:
        return tk.Tk()
    finally:
        if before is None:
            os.environ.pop("TCL_LIBRARY", None)
        else:
            os.environ["TCL_LIBRARY"] = before


def run_app(
    *,
    path: str | Path | None = None,
    scan_id: int | None = None,
    reco_id: int | None = None,
    info_spec: str | Path | None = None,
    registry: str | Path | None = None,
    debug: bool = False,
) -> None:
    from brkraw_viewer.app.controller import ViewerController
    from brkraw_viewer.ui.main import MainWindow

    debug = debug or debug_log.env_enabled()
    log_file = debug_log.enable() if debug else None
    _set_app_user_model_id()  # before the first window
    root = _new_root()
    if debug:
        debug_log.start_line(root, log_file)

    # ---- window metadata ----
    root.title("BrkRaw Viewer")
    root.minsize(MIN_WIDTH, MIN_HEIGHT)
    root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")

    # ---- icon ----
    _set_app_icon(root)

    try:
        config_core.configure_logging(root=None, stream=sys.stdout)
    except Exception:
        pass
    if registry:
        name_registry(registry)
    if os.environ.get(REGISTRY_PATH_ENV, "").strip():
        say_refused_registry()
    controller = ViewerController()
    controller.start_keeping_work()  # ROIs and the shown scan of a study come back
    window = MainWindow(root, controller)
    _set_app_icon(root)  # again, now that the main window is built
    # The last session: only the look is restored, never a dataset.
    try:
        if root.tk.call("tk", "windowingsystem") == "aqua":  # Cmd+Q does not send WM_DELETE_WINDOW
            root.createcommand("tk::mac::Quit", window._on_close)
        controller.restore_session()
    except Exception:
        logging.getLogger("brkraw.viewer").warning("Could not restore the last session", exc_info=True)

    # Defer centering until layout stabilizes to avoid snapping to a corner.
    root.after(50, lambda: center_on_current_monitor(root))
    bring_to_front_once(root)
    if path:
        try:
            controller.action_open_dataset(Path(path))
        except Exception:
            pass
        if scan_id is not None:
            try:
                controller.action_select_scan(int(scan_id))
            except Exception:
                pass
        if reco_id is not None:
            try:
                controller.action_select_reco(int(reco_id))
            except Exception:
                pass
        if info_spec:
            try:
                controller.on_apply_addon_spec("info_spec", str(info_spec))
            except Exception:
                pass
    root.mainloop()
