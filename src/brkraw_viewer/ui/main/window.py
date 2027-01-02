from __future__ import annotations

import logging

from pathlib import Path
from tkinter import filedialog, messagebox
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional, Sequence, Any, cast
from brkraw.api.types import AffineSpace, SubjectType, SubjectPose
from brkraw_viewer.app.protocols import MainCallbacks, ViewerView

from brkraw_viewer.ui.components.tooltip import Tooltip
from .top import TopBar
from .subject_bar import SubjectBar
from .sidebar import Sidebar
from .nifti_navigator import NiftiNavigator
from .orientation import OrientationSection
from .tabs import TabsArea
from .status import StatusBar
from .work_bar import WorkBar
from brkraw_viewer.ui.windows.task_progress import TaskProgressWindow
from brkraw_viewer.ui.windows.worker_log import WorkerLogWindow
from brkraw_viewer.ui.windows.study_info import StudyInfoWindow
from brkraw_viewer.ui.windows.registry_window import RegistryWindow
from brkraw_viewer.ui.windows.pv_session import PvSessionWindow
from brkraw_viewer.ui.windows.kept_work import KeptWorkWindow


def _cancel_delayed_calls(interp: Any) -> None:
    """Drop every pending after/after_idle call of a destroyed window: its Tcl command is gone with the widget.

    ``after cancel`` is called directly: ``after_cancel`` would also delete commands their widgets own.
    """
    try:
        for job in interp.splitlist(interp.call("after", "info")):
            interp.call("after", "cancel", job)
    except tk.TclError:
        pass


class MainWindow(ttk.Frame):
    def __init__(self, master: tk.Tk, callbacks: MainCallbacks) -> None:
        super().__init__(master)
        self._cb = callbacks

        self._path_var = tk.StringVar(master=self, value="")
        self._status_var = tk.StringVar(master=self, value="Ready")

        self._study_id_var = tk.StringVar(master=self, value="None")
        self._subject_id_var = tk.StringVar(master=self, value="None")
        self._study_date_var = tk.StringVar(master=self, value="None")
        self._study_window: Optional[StudyInfoWindow] = None
        self._registry_window: Optional[RegistryWindow] = None
        self._task_window: Optional[TaskProgressWindow] = None
        self._worker_log_window: Optional[WorkerLogWindow] = None
        self._pv_window: Optional[PvSessionWindow] = None
        self.kept_work_window: Optional[KeptWorkWindow] = None

        self._build()
        self.pack(fill="both", expand=True)
        self._finalize_geometry()
        self._bind_close()
        if hasattr(self._cb, "attach_view"):
            try:
                self._cb.attach_view(self)
            except Exception:
                pass

    def _build(self) -> None:
        # Top (load, refresh, registry, path)
        self.top = TopBar(
            self,
            path_var=self._path_var,
            on_open_folder=self._cb.on_open_folder,
            on_open_archive=self._cb.on_open_archive,
            on_refresh=self._cb.on_refresh,
            on_open_registry=self._cb.on_open_registry,
            on_open_nifti_folder=getattr(self._cb, "on_open_nifti_folder", None),
            on_open_nifti_file=getattr(self._cb, "on_open_nifti_file", None),
            on_open_pv_session=getattr(self._cb, "on_open_pv_session", None),
            preset_callbacks=self._cb if hasattr(self._cb, "viewer_preset_names") else None,
            on_open_kept_work=getattr(self._cb, "on_open_kept_work", None),
            kept_work_enabled=getattr(self._cb, "kept_work_enabled", None),
        )
        self.top.pack(side="top", fill="x")

        # Subject / Study summary row
        self.subject = SubjectBar(
            self,
            study_id_var=self._study_id_var,
            subject_id_var=self._subject_id_var,
            study_date_var=self._study_date_var,
            on_open_study_info=self._cb.on_open_study_info,
            callbacks=self._cb,
        )
        self.subject.pack(side="top", fill="x")
        from brkraw_viewer.ui.tabs.extensions import ExtensionWindows

        self.extensions = ExtensionWindows(self.winfo_toplevel(), self._cb)
        self.subject.bind_extensions(self.extensions)

        # Status bar: packed before the body so it is never the widget that loses space.
        self.status = StatusBar(self, status_var=self._status_var, on_open_worker_log=self._open_worker_log)
        self.status.pack(side="bottom", fill="x")
        # The note about the kept work: a line above the status bar, packed only while it says something.
        self.work_bar = WorkBar(self, on_start_fresh=getattr(self._cb, "on_start_fresh", None),
                                on_earlier=getattr(self._cb, "on_open_kept_work", None))

        # Body: left sidebar + right tabs
        body = ttk.Frame(self, padding=(10, 4, 10, 10))
        body.pack(side="top", fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        paned = ttk.Panedwindow(body, orient="horizontal")
        paned.grid(row=0, column=0, sticky="nsew")
        paned.columnconfigure(0, weight=1)
        paned.rowconfigure(0, weight=1)

        # Left pane: the panel (scan tree or NIfTI navigator) and a fold strip on its inner (right) edge, the
        # same kind of strip as the one of the right panel of the Viewer tab.
        self._left = ttk.Frame(paned)
        self._left.columnconfigure(0, weight=1)
        self._left.columnconfigure(1, weight=0)
        self._left.rowconfigure(2, weight=1)  # the list takes, and gives, the height
        self._left_tab = "scans"
        self._status_rows: list = []
        self._left_open = True
        self._left_width: Optional[int] = None  # remembered open width
        self._left_applied = False
        self._auto_width: int | None = None
        self._last_sash: int | None = None
        self._left_handle = ttk.Button(self._left, text="\u25c2", width=2, command=self.toggle_left_panel)
        self._left_handle.grid(row=0, column=1, rowspan=3, sticky="ns", padx=(2, 0))
        self._left_tip = Tooltip(self._left_handle, "Show or hide the file panel")

        # Above the list (created first: the Tab order follows the screen).
        self.orientation = OrientationSection(self._left, callbacks=self._cb)
        self.orientation.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        # The tabs of the list: an empty notebook draws them, the panels below are swapped by hand.
        self._tab_strip = ttk.Frame(self._left)
        self._tab_strip.grid(row=1, column=0, sticky="ew", padx=(0, 8), pady=(4, 2))
        self._tab_strip.columnconfigure(0, weight=1)
        self.list_tabs = ttk.Notebook(self._tab_strip, height=0)
        self._tab_pages = {name: ttk.Frame(self.list_tabs, height=0) for name in ("scans", "nifti")}
        self.list_tabs.add(self._tab_pages["scans"], text="Scans")
        self.list_tabs.add(self._tab_pages["nifti"], text="NIfTI")
        self.list_tabs.grid(row=0, column=0, sticky="w")
        self.list_tabs.bind("<<NotebookTabChanged>>", self._on_list_tab)
        self.close_folder_button = ttk.Button(
            self._tab_strip, text="\u00d7", width=2, command=getattr(self._cb, "on_nifti_close_folder", None) or "")
        self.close_folder_button.grid(row=0, column=1, sticky="e")
        self._close_folder_tip = Tooltip(self.close_folder_button, "Close the NIfTI folder")
        self._tab_strip.rowconfigure(0, minsize=self.close_folder_button.winfo_reqheight())  # no jump of the list
        self.close_folder_button.grid_remove()

        self.sidebar = Sidebar(
            self._left,
            on_select_scan=self._cb.on_select_scan,
            on_select_reco=self._cb.on_select_reco,
            get_prefs=getattr(self._cb, "scan_list_prefs", None),
            on_prefs_change=getattr(self._cb, "on_scan_list_prefs_change", None),
            on_use_underlay=getattr(self._cb, "on_use_as_underlay", None),
            on_full_load=getattr(self._cb, "on_full_load_scan", None),
            on_select_layer=self._select_layer_row,
        )
        self._layer_rows: list = []  # the last rows of the Layers list, for a navigator made later
        self.nifti_nav: Optional[NiftiNavigator] = None
        self._nifti_back: tuple = (None, "")
        self.tabs = TabsArea(paned, callbacks=self._cb)

        from brkraw_viewer.ui.tabs.registry import iter_tabs

        for title, builder in iter_tabs():
            self.tabs.register_tab(title, lambda parent, b=builder: b(parent, self._cb))
        self.tabs.build_tabs()
        viewer_tab = self._viewer_tab()
        if viewer_tab is not None:
            viewer_tab.top.layers_box.rows_sink = self._set_card_layer_rows

        self.sidebar.grid(row=2, column=0, sticky="nsew", in_=self._left)
        paned.add(self._left, weight=0)
        paned.add(self.tabs, weight=1)
        self._paned = paned
        self._restore_sidebar_width()
        paned.bind("<ButtonRelease-1>", self._save_sidebar_width, add="+")
        paned.bind("<Configure>", self._on_paned_configure, add="+")

    def _scan_list_prefs(self) -> dict:
        getter = getattr(self._cb, "scan_list_prefs", None)
        try:
            return dict(getter() or {}) if callable(getter) else {}
        except Exception:
            return {}

    _LEFT_MIN = 150

    # ``_left_width`` is the width of the panel WITHOUT the fold strip, as the user chose it (saved as
    # ``sidebar_width``); None means "the width the panel asks for". The sash is that width plus the strip.

    def _restore_sidebar_width(self) -> None:
        prefs = self._scan_list_prefs()
        width = prefs.get("sidebar_width")
        if isinstance(width, (int, float)) and int(width) >= self._LEFT_MIN:
            self._left_width = int(width)
        else:
            self._left_width = None
        self._left_open = prefs.get("sidebar_open") is not False
        self._apply_left_state()
        self.after_idle(self._apply_left_width)

    def _on_paned_configure(self, _event: object = None) -> None:
        # The sash cannot be placed before the paned window has a size: place it on the first real size.
        if self._left_applied:
            return
        self._apply_left_width()

    def _handle_width(self) -> int:
        try:
            return int(self._left_handle.winfo_reqwidth()) + 2
        except tk.TclError:
            return 30

    def _panel_width(self) -> int:
        """Width of the open panel without the strip: the saved one, else what the panel asks for."""
        if self._left_width:
            return int(self._left_width)
        if self._auto_width is None:
            # Taken once, when the pane gets its first real size; no idle work is run here.
            try:
                self._auto_width = max(self._LEFT_MIN, int(self._left_panel().winfo_reqwidth()))
            except tk.TclError:
                return self._LEFT_MIN
        return self._auto_width

    def _apply_left_width(self) -> None:
        try:
            if int(self._paned.winfo_width()) <= 1:
                return
            if self._left_open:
                sash = self._panel_width() + self._handle_width()
            else:
                sash = self._handle_width()
            if int(self._paned.sashpos(0)) != int(sash):
                self._paned.sashpos(0, int(sash))
            self._last_sash = int(sash)
            self._left_applied = True
        except tk.TclError:
            pass

    def _left_panel(self) -> tk.Misc:
        if self._left_tab == "nifti" and self.nifti_nav is not None:
            return self.nifti_nav
        return self.sidebar

    def _apply_left_state(self) -> None:
        panel = self._left_panel()
        if self._left_open:
            self.orientation.grid()
            self._tab_strip.grid()
            panel.grid()
            self._left_handle.configure(text="\u25c2")
        else:
            self.orientation.grid_remove()
            self._tab_strip.grid_remove()
            panel.grid_remove()
            self._left_handle.configure(text="\u25b8")

    def left_panel_open(self) -> bool:
        return self._left_open

    def toggle_left_panel(self) -> None:
        self.set_left_panel_open(not self._left_open)

    def _remember_dragged_width(self) -> None:
        """Keep the panel width when the user moved the sash (a width nobody chose stays automatic)."""
        try:
            width = int(self._paned.sashpos(0)) - self._handle_width()
        except tk.TclError:
            return
        sash = width + self._handle_width()
        if self._last_sash is None or abs(sash - self._last_sash) <= 2:
            return  # the sash is where the program put it: nobody chose this width
        if width >= self._LEFT_MIN:
            self._left_width = width

    def set_left_panel_open(self, is_open: bool, *, save: bool = True) -> None:
        is_open = bool(is_open)
        if is_open == self._left_open:
            return
        if not is_open:
            self._remember_dragged_width()
        self._left_open = is_open
        self._apply_left_state()
        self._apply_left_width()
        if save:
            self._save_sidebar_width()

    def unfold_left_panel(self) -> None:
        """Opening data shows the file panel, even when it was folded."""
        if self._left_open:
            self._apply_left_state()
            self._apply_left_width()
            return
        self.set_left_panel_open(True)

    def sidebar_width(self) -> int:
        """Width of the left panel without the fold strip."""
        try:
            return int(self._paned.sashpos(0)) - self._handle_width()
        except tk.TclError:
            return int(self._left.winfo_width()) - self._handle_width()

    def _save_sidebar_width(self, _event: object = None) -> None:
        if self._left_open:
            self._remember_dragged_width()
        else:
            self._apply_left_width()  # folded: the sash stays at the strip
        handler = getattr(self._cb, "on_scan_list_prefs_change", None)
        if not callable(handler):
            return
        prefs = self.sidebar.prefs()
        if self._left_width:
            prefs["sidebar_width"] = int(self._left_width)
        else:
            prefs.pop("sidebar_width", None)
        prefs["sidebar_open"] = bool(self._left_open)
        try:
            handler(prefs)
        except Exception:
            pass

    def _bind_close(self) -> None:
        root = self.winfo_toplevel()
        try:
            root.protocol("WM_DELETE_WINDOW", self._on_close)
            # for a window that must close the viewer the ordinary way (Update all and restart)
            setattr(root, "close_viewer", lambda before_end=None: self._on_close(before_end))
        except Exception:
            pass

    def _on_close(self, before_end: Optional[Callable[[], object]] = None) -> bool:
        """Close the viewer; False when it stays open.

        ``before_end`` runs once nothing can keep the window open any more. An error of it is raised, and the
        window stays.
        """
        confirm = getattr(self._cb, "on_confirm_close", None)
        if callable(confirm):
            try:
                if confirm() is False:
                    return False  # Cancel at the unsaved-labels question
            except Exception:
                logging.getLogger(__name__).warning(
                    "The unsaved-labels question failed; the window stays open", exc_info=True)
                return False
        if before_end is not None:
            before_end()
        try:
            save = getattr(self._cb, "on_save_session", None)
            if callable(save):
                save()  # while every widget still has its size
        except Exception:
            pass
        try:
            if hasattr(self._cb, "on_close"):
                self._cb.on_close()
        except Exception:
            pass
        interp = self.tk
        try:
            self.winfo_toplevel().destroy()
        except Exception:
            pass
        _cancel_delayed_calls(interp)
        return True

    def _required_width(self) -> int:
        """Width at which the side panel with a minimum viewport and the subject bar fit (0 when unknown)."""
        try:
            bar_w = int(self.subject.min_width())
        except Exception:
            bar_w = 0
        try:
            top = self.tabs.get_tab("Viewer")._tab_instance.top  # type: ignore[attr-defined]
            box_w = int(top.required_width())
            tab_w = int(self.tabs.get_tab("Viewer")._tab_instance.frame.winfo_width())  # type: ignore[attr-defined]
            chrome = int(self.winfo_toplevel().winfo_width()) - tab_w
            if tab_w <= 1 or chrome < 0:
                chrome = int(self._left.winfo_reqwidth()) + 60
            return max(box_w + chrome, bar_w)
        except Exception:
            return bar_w

    def _finalize_geometry(self) -> None:
        # Make the initial toplevel big enough for the side panel, a minimum view width and all children, but never larger
        # than the usable screen area, so the status bar is not clipped on first show.
        from brkraw_viewer.app.bootstrap import MIN_HEIGHT, MIN_WIDTH, center_on_current_monitor

        root = self.winfo_toplevel()

        def _apply() -> None:
            try:
                root.update_idletasks()
                req_w = max(self._required_width(), MIN_WIDTH)
                req_h = int(max(self.winfo_reqheight(), root.winfo_reqheight()))
                cur_w = int(root.winfo_width())
                cur_h = int(root.winfo_height())
                root.minsize(req_w, MIN_HEIGHT)
                center_on_current_monitor(
                    root, width=max(cur_w, req_w), height=max(cur_h, req_h)
                )
            except Exception:
                pass

        try:
            self.after(0, _apply)
        except Exception:
            _apply()

    # ----- the look (last session and presets) -----

    def _viewer_tab(self):
        return getattr(self.tabs.get_tab("Viewer"), "_tab_instance", None)

    def _look_sections(self, top) -> dict:
        """The sections a saved look remembers: the side panel's and Orientation of the left panel."""
        return {**top.sections, "Orientation": self.orientation.section}

    def capture_window_look(self) -> dict:
        """Window size, panels, sections, 3D quality and axis guide as shown."""
        root = self.winfo_toplevel()
        root.update_idletasks()
        look: dict = {}
        width, height = int(root.winfo_width()), int(root.winfo_height())
        if width > 1 and height > 1:
            look["window"] = {"width": width, "height": height}
        if self._left_open:
            self._remember_dragged_width()
        look["left_panel"] = {"open": self._left_open, "width": self._left_width}
        tab = self._viewer_tab()
        if tab is None:
            return look
        top, right = tab.top, tab.right
        look["side_panel"] = {
            "open": top.panel_open, "width": top.chosen_width, "layers_height": top.chosen_layers_height,
            "sections": {title: sec.expanded for title, sec in self._look_sections(top).items()},
        }
        look["timecourse"] = right.timecourse_look()
        look["view3d"] = {"quality": right.pane3d.quality, "axis_guide": bool(right.pane3d.guide_var.get())}
        look["mosaic_order"] = right.mosaic_order()
        look["mosaic_range"] = right.mosaic_range()
        return look

    def apply_window_look(self, look: dict) -> None:
        """The window's part of a saved look; absent settings stay as they are."""
        if "window" in look:
            self._apply_window_size(look["window"])
        left = look.get("left_panel", {})
        if left:
            if "width" in left:
                width = left["width"]
                self._left_width = width if width and width >= self._LEFT_MIN else None
            if "open" in left:
                self._left_open = left["open"]
            self._apply_left_state()
            self._apply_left_width()
            self._save_sidebar_width()
        tab = self._viewer_tab()
        if tab is None:
            return
        top, right = tab.top, tab.right
        side = look.get("side_panel", {})
        for title, expanded in side.get("sections", {}).items():
            section = self._look_sections(top).get(title)
            if section is not None:
                section.set_expanded(expanded)
        if "width" in side:
            if side["width"]:
                top.set_panel_width(side["width"])
            else:
                top.reset_panel_width()
        if "layers_height" in side:
            if side["layers_height"]:
                top.set_layers_height(side["layers_height"])
            else:
                top.reset_layers_height()
        if "open" in side:
            top.set_panel_open(side["open"])
        if "timecourse" in look:
            right.apply_timecourse_look(look["timecourse"])
        if "fps" in look:
            right.set_fps(look["fps"])
        if "mosaic_order" in look:
            right.set_mosaic_order(look["mosaic_order"])
        if "mosaic_range" in look:
            right.set_mosaic_range(look["mosaic_range"])
        if "quality" in look.get("view3d", {}):
            right.pane3d.set_quality(look["view3d"]["quality"])
        if "axis_guide" in look.get("view3d", {}):
            right.pane3d.set_axis_guide(look["view3d"]["axis_guide"])
        state = getattr(self._cb, "state", None)
        if "orientation" in look and state is not None:  # what is in effect (a locked space keeps its own)
            self.orientation.set_flip_values(state.viewer.flip_x, state.viewer.flip_y, state.viewer.flip_z)
            self.orientation.set_space(state.viewer.space)
        cross = look.get("crosshair", {})
        if cross:
            top.set_crosshair(cross.get("show"), cross.get("style"))

    def _apply_window_size(self, size: Optional[dict]) -> None:
        from brkraw_viewer.app.bootstrap import WINDOW_HEIGHT, WINDOW_WIDTH, center_on_current_monitor

        root = self.winfo_toplevel()
        min_w, min_h = root.minsize()
        width = max(int(size["width"]) if size else WINDOW_WIDTH, min_w)
        height = max(int(size["height"]) if size else WINDOW_HEIGHT, min_h)
        root.geometry(f"{width}x{height}")
        center_on_current_monitor(root, width=width, height=height)

    # ----- Methods controller can call (UI update API) -----
    def schedule_poll(self, callback, interval_ms: int) -> None:
        try:
            self.after(interval_ms, callback)
        except Exception:
            pass

    def open_worker_popup(self, log_queue: Any, title: str):
        # ViewerView expects this to be a UI side-effect. Keep the handle internally.
        try:
            if self._task_window is not None and self._task_window.winfo_exists():
                # One progress window: bring the open one forward and hand it back, so the
                # caller finishes the window that is on screen (a second window used
                # to be created and the first lost).
                try:
                    self._task_window.lift()
                except Exception:
                    pass
                return self._task_window
            self._task_window = TaskProgressWindow(self.winfo_toplevel(), log_queue, title=title)
            return self._task_window
        except Exception:
            self._task_window = None
        return None

    def open_worker_log(self) -> None:
        """Open the Log window or lift it (one instance)."""
        self._open_worker_log()

    def _open_worker_log(self) -> None:
        queue = None
        hub = None
        try:
            queue = self._cb.get_worker_log_queue()
        except Exception:
            queue = None
        try:
            hub = self._cb.get_log_hub()
        except Exception:
            hub = None
        if queue is None and hub is None:
            return
        if self._worker_log_window is not None and self._worker_log_window.winfo_exists():
            try:
                self._worker_log_window.lift()
            except Exception:
                pass
            return
        self._worker_log_window = WorkerLogWindow(self.winfo_toplevel(), queue, hub)

    def close_worker_popup(self) -> None:
        try:
            if self._task_window is not None and self._task_window.winfo_exists():
                self._task_window.destroy()
        except Exception:
            pass
        self._task_window = None

    def open_study_info(self, info: dict) -> None:
        if self._study_window is not None and self._study_window.winfo_exists():
            self._study_window.update_info(info)
            self._study_window.lift()
            return
        self._study_window = StudyInfoWindow(self.winfo_toplevel(), info)

    def open_registry_window(self) -> None:
        if self._registry_window is not None and self._registry_window.winfo_exists():
            self._registry_window.refresh()
            self._registry_window.lift()
            return
        self._registry_window = RegistryWindow(
            self.winfo_toplevel(),
            registries=self._cb.registries,
            add_paths=self._cb.registry_add_paths,
            remove_paths=self._cb.registry_remove_paths,
            find_studies=self._cb.registry_find_studies,
            cancel_find=self._cb.registry_cancel_find,
            add_found=self._cb.registry_add_found,
            fill=self._cb.registry_fill,
            open_path=self._cb.registry_open_path,
            get_current_path=self._cb.registry_current_path,
        )

    def registry_refresh(self) -> None:
        if self._registry_window is not None and self._registry_window.winfo_exists():
            self._registry_window.refresh()

    def registry_set_status(self, text: str) -> None:
        if self._registry_window is not None and self._registry_window.winfo_exists():
            self._registry_window.set_status(text)

    def registry_found(self, message: Any) -> None:
        if self._registry_window is not None and self._registry_window.winfo_exists():
            self._registry_window.on_found(message)

    def show_pv_sessions(self, datasets: Sequence[Any], on_open: Any) -> None:
        self.close_pv_sessions()
        self._pv_window = PvSessionWindow(self.winfo_toplevel(), datasets, on_open)

    def close_pv_sessions(self) -> None:
        if self._pv_window is not None:
            self._pv_window.destroy()
            self._pv_window = None

    def prompt_open_folder(self) -> Optional[Path]:
        path_str = filedialog.askdirectory(title="Select dataset folder")
        return Path(path_str) if path_str else None

    def prompt_open_archive(self) -> Optional[Path]:
        path_str = filedialog.askopenfilename(
            title="Select dataset archive",
            filetypes=[
                ("Bruker datasets", "*.zip *.PvDatasets"),
                ("ZIP", "*.zip"),
                ("All files", "*"),
            ],
        )
        return Path(path_str) if path_str else None

    def set_path(self, path: str) -> None:
        self._path_var.set(path)

    def set_dataset_path(self, path: Optional[Path]) -> None:
        self._path_var.set(str(path) if path else "")

    def set_status(self, text: str) -> None:
        self._status_var.set(text)

    def status_text(self) -> str:
        """The message the status bar shows now."""
        return str(self._status_var.get())

    # -- the kept work of the study
    def set_work_note(self, text: str, *, fresh: Optional[str] = None, earlier: bool = False) -> None:
        """The line above the status bar ("" hides it). ``fresh``: None without the button Start fresh, "" with
        it, else why it is disabled; ``earlier``: with the button Earlier work..."""
        self.work_bar.show(text, fresh=fresh, earlier=earlier)

    def set_work_fresh(self, why: str) -> None:
        """The button Start fresh of that line: enabled (""), else disabled for ``why``."""
        self.work_bar.set_fresh(why)

    def open_kept_work(self, **kw: Any) -> None:
        self.close_kept_work()
        self.kept_work_window = KeptWorkWindow(self.winfo_toplevel(), **kw)

    def close_kept_work(self) -> None:
        window, self.kept_work_window = self.kept_work_window, None
        if window is not None:
            window.destroy()

    def set_subject_summary(self, *, study_id: str, subject_id: str, study_date: str) -> None:
        self._study_id_var.set(study_id)
        self._subject_id_var.set(subject_id)
        self._study_date_var.set(study_date)

    # -- the Crosshair card (the scan list and the NIfTI list hold one each)
    def _crosshair_cards(self) -> list:
        nav = self.nifti_nav
        return [self.sidebar.crosshair_card] + ([] if nav is None else [nav.crosshair_card])

    def _set_card_layer_rows(self, rows: list) -> None:
        self._layer_rows = rows
        for card in self._crosshair_cards():
            card.set_layer_rows(rows)

    def _select_layer_row(self, layer_id: str) -> None:
        tab = self._viewer_tab()
        if tab is not None:
            tab.top.layers_box.select_row(layer_id)

    def refresh_viewer_layers(self) -> None:
        tab = self._viewer_tab()
        if tab is not None:
            tab.top.layers_box.refresh()

    def set_viewer_status_rows(self, rows: Sequence[Any]) -> None:
        self._status_rows = list(rows)
        self.sidebar.set_status_rows(rows)
        if self.nifti_nav is not None:
            self.nifti_nav.set_status_rows(rows)

    # -- the tabs Scans and NIfTI of the list: only the list changes, both panels' cards show the same image
    def prompt_open_nifti_folder(self) -> Optional[Path]:
        path_str = filedialog.askdirectory(title="Select a folder with NIfTI files")
        return Path(path_str) if path_str else None

    def prompt_open_nifti_file(self) -> Optional[Path]:
        path_str = filedialog.askopenfilename(
            title="Select a NIfTI file",
            filetypes=[("NIfTI", "*.nii *.nii.gz"), ("All files", "*")],
        )
        return Path(path_str) if path_str else None

    def select_nifti_path(self, path: Optional[str]) -> None:
        """Select ``path`` in the NIfTI list without opening it; None clears the selection."""
        nav = self.nifti_nav
        if nav is None:
            return
        if path:
            nav.select_path(path, notify=False)
        else:
            nav.tree.selection_set(())

    def _make_nifti_nav(self) -> NiftiNavigator:
        if self.nifti_nav is None:
            cb = self._cb
            self.nifti_nav = NiftiNavigator(
                self._left,
                on_select=getattr(cb, "on_nifti_select", lambda p: None),
                on_open=getattr(cb, "on_nifti_select", None),
                on_add_image=getattr(cb, "on_nifti_add_image", None),
                on_add_label=getattr(cb, "on_nifti_add_label", None),
                on_use_underlay=getattr(cb, "on_nifti_use_underlay", None),
                get_prefs=getattr(cb, "nifti_list_prefs", None),
                on_prefs_change=getattr(cb, "on_nifti_list_prefs_change", None),
                on_select_layer=self._select_layer_row,
                opens_on_click=getattr(cb, "nifti_click_opens", None),
                shown_path=getattr(cb, "nifti_shown_path", None),
                menu_reasons=getattr(cb, "nifti_menu_reasons", None),
                on_back=getattr(cb, "on_nifti_back", None),
            )
            self.nifti_nav.set_back(*self._nifti_back)
            self.nifti_nav.crosshair_card.set_place(self.sidebar.crosshair_card.place_text)
            self.nifti_nav.crosshair_card.set_layer_rows(self._layer_rows)
            self.nifti_nav.set_status_rows(self._status_rows)
            self.nifti_nav.grid(row=2, column=0, sticky="nsew", in_=self._left)
            self.nifti_nav.grid_remove()
        return self.nifti_nav

    def show_list_tab(self, name: str) -> None:
        """Show the list ``"scans"`` or ``"nifti"``; nothing but the list changes."""
        if name == "nifti":
            shown, hidden = self._make_nifti_nav(), self.sidebar
        else:
            name, shown, hidden = "scans", self.sidebar, self.nifti_nav
        self._left_tab = name
        if hidden is not None:
            hidden.grid_remove()
        page = self._tab_pages[name]
        if str(self.list_tabs.select()) != str(page):
            self.list_tabs.select(page)
        if self._left_open:
            shown.grid()
        self._update_close_button()

    def show_scan_tab(self) -> None:
        self.show_list_tab("scans")

    def _on_list_tab(self, _event: object = None) -> None:
        current = str(self.list_tabs.select())
        name = "nifti" if current == str(self._tab_pages["nifti"]) else "scans"
        if name != self._left_tab:
            self.show_list_tab(name)

    def _update_close_button(self) -> None:
        nav = self.nifti_nav
        if self._left_tab == "nifti" and nav is not None and nav.root_path:
            self.close_folder_button.grid()
        else:
            self.close_folder_button.grid_remove()

    def show_nifti_navigator(self, tree: Any, select: Optional[str] = None) -> None:
        """List ``tree`` (a ``niftiinfo.TreeNode``) in the tab NIfTI and open the tab; keep the sash."""
        self._make_nifti_nav().set_tree(tree, select)
        self.show_list_tab("nifti")
        self.unfold_left_panel()

    def hide_nifti_navigator(self) -> None:
        """Forget the NIfTI folder and its list; back to the tab Scans."""
        nav = self.nifti_nav
        if nav is None:
            return
        self.nifti_nav = None
        nav.grid_forget()
        nav.destroy()
        self.show_list_tab("scans")
        self._apply_left_state()

    def nifti_navigator_active(self) -> bool:
        """True while the tab NIfTI is open."""
        return self._left_tab == "nifti"

    def clear_scan_selection(self) -> None:
        self.sidebar.clear_selection()

    def set_nifti_selected(self, path: str) -> None:
        if self.nifti_nav is not None:
            self.nifti_nav.select_path(path, notify=False)

    def set_viewer_space(self, space: str) -> None:
        self.orientation.set_space(space)

    def set_viewer_space_locked(self, locked: bool, tooltip: str = "") -> None:
        self.orientation.set_space_locked(locked, tooltip)

    def set_viewer_nifti_shown(self, path: Optional[str], tooltip: str = "", off: str = "") -> None:
        """``path``: the NIfTI file that is the image; the position is off and Reorient... on. None: no file is.
        ``off``: why Reorient... cannot be used although a file is (another image is over it), else empty."""
        self.orientation.set_position_locked(path is not None, tooltip, off)
        dialog = getattr(self, "reorient_dialog", None)
        if dialog is not None and (off or dialog.path != path):  # its file is not shown any more
            self.close_reorient_dialog()

    def close_reorient_dialog(self) -> None:
        dialog, self.reorient_dialog = getattr(self, "reorient_dialog", None), None
        if dialog is not None:
            dialog.close()

    def open_reorient_dialog(self, controller: Any) -> None:
        from brkraw_viewer.ui.windows.reorient_dialog import ReorientDialog

        dialog = getattr(self, "reorient_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            dialog.lift()
            return
        self.reorient_dialog = ReorientDialog(self.winfo_toplevel(), controller,
                                              anchor=self.orientation.reorient_button)

    def set_scan_list(self, scan_ids: Sequence[Any]) -> None:
        self.sidebar.set_scan_list(list(scan_ids))
        if len(list(scan_ids)) and not self.nifti_navigator_active():
            self.unfold_left_panel()

    def set_reco_list(self, reco_ids: Sequence[tuple[int, str]] | Sequence[int]) -> None:
        # Normalize to the exact list type expected by Sidebar.
        items = list(reco_ids)
        if not items:
            self.sidebar.set_reco_list([])
            return

        first = items[0]
        if isinstance(first, tuple):
            self.sidebar.set_reco_list(cast(list[tuple[int, str]], items))
        else:
            self.sidebar.set_reco_list(cast(list[int], items))

    def set_scan_selected(self, scan_id: Optional[int]) -> None:
        if scan_id is None:
            return
        self.sidebar.select_scan_id(scan_id)

    def set_reco_selected(self, reco_id: Optional[int]) -> None:
        if reco_id is None:
            return
        self.sidebar.select_reco_id(reco_id)

    def set_tabs_enabled(self, enabled: bool, *, external: bool = False) -> None:
        self.tabs.set_tabs_enabled(enabled, external=external)
        self.extensions.set_data_open(bool(enabled or external))
        self.subject.refresh_extensions_menu()

    def get_selected_tab(self) -> Optional[str]:
        return self.tabs.get_selected_title()

    def select_tab(self, title: str) -> None:
        self.tabs.select_tab(title)

    def reload_extensions(self) -> None:
        self.extensions.reload()
        self.subject.refresh_extensions_menu()

    def select_tab(self, title: str) -> None:
        self.tabs.select_tab(title)

    def set_params_summary(self, summary: dict) -> None:
        tab = self.tabs.get_tab("Params")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_summary"):
            target.set_summary(summary)

    def set_param_results(self, rows: list[dict], *, truncated: int = 0) -> None:
        tab = self.tabs.get_tab("Params")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_search_results"):
            target.set_search_results(rows, truncated=truncated)

    def set_viewer_smooth(self, smooth: bool) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_smooth"):
            target.set_smooth(smooth)

    def set_viewer_background(self, name: str) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_background"):
            target.set_background(name)

    def set_viewer_crosshair_style(self, style: dict | None) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_crosshair_style"):
            target.set_crosshair_style(style)

    def set_viewer_position(self, state: dict) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_position"):
            target.set_position(state)
        if "place" in state:
            for card in self._crosshair_cards():
                card.set_place(state["place"])

    def set_viewer_views(
        self,
        views: dict,
        *,
        indices: tuple[int, int, int] | None = None,
        res: dict[str, tuple[float, float]] | None = None,
        crosshair: dict | None = None,
        show_crosshair: bool = False,
        lock_scale: bool = True,
        allow_overflow: bool = False,
        overflow_blend: float | None = None,
        zoom_scale: float | None = None,
        window: tuple[float, float] | None = None,
        layers: dict | None = None,
        direction_labels: dict | None = None,
    ) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_views"):
            target.set_views(
                views,
                indices=indices,
                res=res,
                crosshair=crosshair,
                show_crosshair=show_crosshair,
                lock_scale=lock_scale,
                allow_overflow=allow_overflow,
                overflow_blend=overflow_blend,
                zoom_scale=zoom_scale,
                window=window,
                layers=layers,
                direction_labels=direction_labels,
            )

    def stop_viewer_playback(self) -> None:
        """A scan change stops playback."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "stop_playback"):
            target.stop_playback()

    def set_viewer_registration(self, state: dict | None) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_registration"):
            target.set_registration(state)

    def set_viewer_3d(self, provider, key=None) -> None:
        """The 3D pane's scene (a callable returning a ``render3d.Scene`` or None) and its change key."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_3d"):
            target.set_3d(provider, key)

    def set_viewer_rois(self, rois: list | None) -> None:
        """Draw the ROI outlines: ``(id, shape, geometry, axis, color, visible)`` each."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "right"):
            target.right.set_rois(rois or [])

    def set_viewer_roi_slices(self, slices: dict | None) -> None:
        """``{ROI id: (axis, first, last)}``: the slices each ROI covers, for the mosaic tiles."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "right"):
            target.right.set_roi_slices(slices or {})

    def viewer_timecourse_panel(self):
        """The Timecourse panel under the viewports of the Viewer tab, or None."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        right = getattr(target, "right", None)
        return getattr(right, "timecourse", None)

    def viewer_right_panel(self):
        """The right panel of the Viewer tab (viewports, layout, frame row, movie), or None."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        return getattr(target, "right", None)

    def set_viewer_direction_labels(self, enabled: bool) -> None:
        """Make the Direction labels checkbox of the Viewer tab show ``enabled``."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        top = getattr(target, "top", None)
        if top is not None and hasattr(top, "set_direction_labels"):
            top.set_direction_labels(enabled)

    def viewer_roi_tool_on(self) -> None:
        """Press the ROI toggle of the ROI tool box (the next drag on a slice view draws a ROI)."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        top = getattr(target, "top", None)
        if top is not None:
            top.tool_box.set_tool("square")

    def set_viewer_roi_list(self, entries: list | None, active: str | None) -> None:
        """Fill the ROI list of the ROI tool box: ``(id, color, shape, n_voxels)`` each."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "top"):
            target.top.tool_box.set_roi_list(entries or [], active)

    def set_viewer_roi_waiting(self, text: str) -> None:
        """The ROI tool box's line about ROIs that wait on other images ("" for none)."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "top"):
            target.top.tool_box.set_roi_waiting(text)

    def set_nifti_back(self, label: str | None, tooltip: str = "") -> None:
        """The button of the tab NIfTI that returns to the waiting scan; None hides it."""
        self._nifti_back = (label, tooltip)
        if self.nifti_nav is not None:
            self.nifti_nav.set_back(label, tooltip)

    def set_viewer_subject_enabled(self, enabled: bool) -> None:
        self.orientation.set_subject_enabled(enabled)

    def set_viewer_status(self, text: str) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_status"):
            target.set_status(text)

    def set_viewer_pose_by_hand(self, pose: str) -> None:
        self.orientation.set_by_hand(pose)

    def set_viewer_subject_values(self, subject_type: str, pose_primary: str, pose_secondary: str) -> None:
        self.orientation.set_subject_values(subject_type, pose_primary, pose_secondary)

    def set_viewer_rgb_state(self, *, enabled: bool, active: bool) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_rgb_state"):
            target.set_rgb_state(enabled=enabled, active=active)

    def set_viewer_zoom_value(self, value: float) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_zoom_value"):
            target.set_zoom_value(value)

    def set_viewer_window(self, vmin: float, vmax: float, lo: float, hi: float, *, auto: bool = True) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        right = getattr(target, "right", None)
        if right is not None and hasattr(right, "set_window"):
            try:
                right.set_window(vmin, vmax, lo, hi, auto=auto)
            except Exception:
                pass

    def set_viewer_load_state(self, state: dict) -> None:
        """Preview badge, Full load button, progress with Cancel and the hook notice of the Viewer tab."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_load_state"):
            target.set_load_state(state)

    def set_viewer_frame_groups(self, state: dict) -> None:
        """Flatten toggle, frame label and group names of a scan with several frame groups (Viewer tab)."""
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_frame_groups"):
            target.set_frame_groups(state)

    def set_convert_flatten(self, enabled: bool) -> None:
        """The Convert tab's Flatten frame groups (-F) option follows the Viewer toggle."""
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_flatten"):
            target.set_flatten(enabled)

    def set_viewer_controls_enabled(self, enabled: bool) -> None:
        self.orientation.set_controls_enabled(enabled)
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_controls_enabled"):
            target.set_controls_enabled(enabled)

    def set_viewer_hook_state(self, hook_name: str, enabled: bool, hook_args: Optional[dict], *, allow_toggle: bool = True) -> None:
        # One hook state: the top bar owns the controls, the Convert tab shows the same state read-only.
        self.subject.set_hook_state(hook_name, enabled, allow_toggle=allow_toggle)
        self.subject.set_hook_args(hook_args)
        self.set_convert_hook_state(hook_name, enabled, hook_args)

    def set_convert_hook_state(self, hook_name: str, enabled: bool, hook_args: Optional[dict]) -> None:
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_hook_state"):
            target.set_hook_state(hook_name, enabled, hook_args)

    def set_convert_orientation_fields(
        self,
        *,
        use_viewer: bool,
        space: str,
        subject_type: Optional[str],
        pose_primary: str,
        pose_secondary: str,
        flip: tuple[bool, bool, bool],
    ) -> None:
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_orientation_fields"):
            target.set_orientation_fields(
                use_viewer=use_viewer,
                space=space,
                subject_type=subject_type,
                pose_primary=pose_primary,
                pose_secondary=pose_secondary,
                flip=flip,
            )

    def set_convert_layout_fields(
        self,
        *,
        rule: str,
        info_spec: str,
        metadata_spec: str,
        context_map: str,
        template: str,
        slicepack_suffix: str,
    ) -> None:
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_layout_fields"):
            target.set_layout_fields(
                rule=rule,
                info_spec=info_spec,
                metadata_spec=metadata_spec,
                context_map=context_map,
                template=template,
                slicepack_suffix=slicepack_suffix,
            )

    def set_convert_layout_keys(self, keys: list[str]) -> None:
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_layout_keys"):
            target.set_layout_keys(keys)

    def set_convert_preview_text(self, text: str) -> None:
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_preview_text"):
            target.set_preview_text(text)

    def set_convert_settings_text(self, text: str) -> None:
        tab = self.tabs.get_tab("Convert")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_settings_text"):
            target.set_settings_text(text)

    def notify_task_result(self, title: str, message: str, success: bool) -> None:
        try:
            if success:
                messagebox.showinfo(title, message, parent=self.winfo_toplevel())
            else:
                messagebox.showerror(title, message, parent=self.winfo_toplevel())
        except Exception:
            pass

    def notify_warning(self, title: str, message: str) -> None:
        try:
            messagebox.showwarning(title, message, parent=self.winfo_toplevel())
        except Exception:
            pass

    def confirm_large_load(self, estimated_mb: float, limit_mb: float, message: str | None = None) -> bool:
        """Warn that the data held would go over the memory limit; Yes continues, No cancels.

        ``message`` is the full text from the controller (sizes, the limit and where it comes
        from); without it the short text of earlier versions is shown.
        """
        text = message or (
            f"With this scan the viewer would hold about {estimated_mb:,.0f} MB, over the "
            f"{limit_mb:,.0f} MB limit (viewer.cache.memory_limit_mb).\n\n"
            "Loading keeps the data in memory and needs somewhat more while loading. "
            "Load it anyway?"
        )
        try:
            return bool(messagebox.askyesno("Large data", text, icon="warning", parent=self.winfo_toplevel()))
        except Exception:
            return False

    def set_viewer_ranges(
        self,
        *,
        x: int,
        y: int,
        z: int,
        frames: int,
        slicepacks: int,
        indices: tuple[int, int, int],
        frame: int,
        slicepack: int,
        extra_dims: list[int] | None = None,
        extra_indices: list[int] | None = None,
    ) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "right"):
            try:
                target.right.set_ranges(x=x, y=y, z=z, frames=frames, slicepacks=slicepacks)
                target.right.set_indices(x=indices[0], y=indices[1], z=indices[2], frame=frame, slicepack=slicepack)
                target.right.set_extra_dims(extra_dims or [], extra_indices or [])
            except Exception:
                pass

    def set_viewer_value_display(self, value_text: str, *, plot_enabled: bool) -> None:
        tab = self.tabs.get_tab("Viewer")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "set_value_display"):
            target.set_value_display(value_text, plot_enabled=plot_enabled)

    def refresh_addons(self) -> None:
        tab = self.tabs.get_tab("Addons")
        target = getattr(tab, "_tab_instance", None)
        if target is not None and hasattr(target, "refresh_installed"):
            target.refresh_installed()
            if hasattr(target, "show_default_info_spec"):
                try:
                    target.show_default_info_spec()
                except Exception:
                    pass
