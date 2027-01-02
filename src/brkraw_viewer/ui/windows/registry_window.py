"""The Datasets window: a study is found in the registries (lists of studies) and loaded.

Whatever asks a disk (reading a registry, the record of them or the settings, looking for a study) runs in daemon
threads; their answers are taken by a poll on the main thread, which calls no file function itself. What may be done
with a registry is asked of ``registry.look`` only.
A change of a list is made by the worker (``add_paths`` and so on) and comes back as ``set_status`` and ``refresh``.
"""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

from brkraw_viewer.app.services import registry as registry_service
from brkraw_viewer.app.services import registry_files, study_paths
from brkraw_viewer.app.services.registries import Registries, Registry, free_name
from brkraw_viewer.app.services.registry import Look, RegistryContent
from brkraw_viewer.app.services.viewer_config import default_viewer_config
from brkraw_viewer.app.workers.protocol import RegistryProgress
from brkraw_viewer.ui.components.column_fit import (
    MAX_WIDTH, PAD, SummedFont, attach_xscroll, cut_text_at, style_font)
from brkraw_viewer.ui.components.popup import monitor_box, popup_position
from brkraw_viewer.ui.components.popup_menu import post_menu
from brkraw_viewer.ui.components.tooltip import CellTip, Tooltip

logger = logging.getLogger("brkraw.viewer")

TITLE = "Datasets"
STYLE = "Datasets.Treeview"
REGISTRY = "_registry"
STATE = "_state"
NOT_FOUND = "not found"
PATH_TEXT = {study_paths.GONE: NOT_FOUND, study_paths.NO_ANSWER: "no answer"}
# shown unless viewer.registry.columns is set to something else than its default
COLUMNS = (("basename", "Study"), ("Study.Subject", "Subject"), ("Study.Date", "Date"), ("num_scans", "Scans"))
LEFT_COLUMNS = ("basename", "path", "Study.Subject", REGISTRY)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
ARROWS = {True: "\u25bc", False: "\u25b2"}
POLL_MS = 40
FILE_TYPES = (("Registry files", "*.jsonl"), ("All files", "*.*"))
ARCHIVE_TYPES = (("Dataset archives", "*.zip *.PvDatasets *.pvdatasets"), ("All files", "*.*"))
WATCH_MS = 3000  # how often the open registry is looked at: it may go away and come back


@dataclass
class _Row:
    registry: Registry
    path: str
    search: str
    archive: bool = False
    values: Dict[str, Any] = field(default_factory=dict)
    iid: str = ""


@dataclass
class _Imported:
    registry: Registry
    left: int

    def summary(self, count: int) -> str:
        text = f'Imported {_studies(count)} as "{self.registry.name}".'
        return f"{text} {_count(self.left, 'line', 'lines')} left out." if self.left else text


def _count(number: int, one: str, many: str) -> str:
    return f"1 {one}" if number == 1 else f"{number} {many}"


def _studies(number: int) -> str:
    return _count(number, "study", "studies")


def _day(stamp: str) -> str:
    """"today", "Dec 12", or "Dec 12, 2025" of another year; empty when never used."""
    try:
        when = datetime.fromisoformat(stamp).astimezone()
    except ValueError:
        return ""
    now = datetime.now().astimezone()
    if when.date() == now.date():
        return "today"
    text = f"{MONTHS[when.month - 1]} {when.day}"
    return text if when.year == now.year else f"{text}, {when.year}"


def _refusal(error: BaseException) -> str:
    return f"Not done: {_error_text(error).rstrip('.')}."


def _error_text(error: BaseException) -> str:
    """The reason in one line."""
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error) or type(error).__name__


def _size(count: Optional[int]) -> str:
    if count is None:
        return ""
    value = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000:
            break
        value /= 1000
    else:
        unit = "TB"
    return f"{value:.0f} {unit}" if value >= 10 or unit == "B" else f"{value:.1f} {unit}"


class _AskOthers(simpledialog.Dialog):
    """Yes, only the selected study, or no change (also on Escape or close)."""

    def __init__(self, parent: tk.Misc, question: str) -> None:
        self.question = question
        super().__init__(parent, "Find it")

    def body(self, master: tk.Frame) -> None:
        ttk.Label(master, text=self.question, wraplength=min(520, self.winfo_screenwidth() - 60)).pack(padx=12, pady=12)

    def buttonbox(self) -> None:
        bar = ttk.Frame(self, padding=(12, 0, 12, 12))
        bar.pack()
        ttk.Button(bar, text="Yes", command=lambda: self._choose(True)).pack(side="left")
        ttk.Button(bar, text="Only this one", command=lambda: self._choose(False)).pack(side="left", padx=8)
        ttk.Button(bar, text="Cancel", command=self.cancel).pack(side="left")
        self.bind("<Escape>", self.cancel)

    def _choose(self, answer: bool) -> None:
        self.result = answer
        self.cancel()


class ChooseStudies:
    """The studies found in a folder, listed before their fields are read.

    Added are the ones that are shown and selected. A selection hidden by the search stays for when it is shown again.
    """

    COLUMNS = (("basename", "Study", 280), ("subject", "Subject", 110), ("date", "Date", 100), ("scans", "Scans", 60),
               ("size", "Size", 80), ("note", "", 130), ("path", "Path", 300))

    def __init__(
        self, parent: tk.Misc, registry: Registry, folder: str, listed: Set[str],
        add: Callable[[List[dict]], None], cancel: Callable[[], None],
    ) -> None:
        self._listed, self._add, self._cancel = listed, add, cancel
        self.folder = folder
        self.registry = registry
        self.studies: Dict[str, dict] = {}  # by path, in the order they were found
        self._iids: Dict[str, str] = {}  # row -> path
        self._texts: Dict[str, str] = {}
        self._chosen: Set[str] = set()  # paths of the selected ones, shown or not
        self._own_choice = False  # the user selected by hand: what is found later is not selected
        self._state = "Searching"

        self.window = top = tk.Toplevel(parent)
        from brkraw_viewer.ui.assets import apply_window_icon

        apply_window_icon(top)
        top.title(f"Add studies to {registry.name}")
        top.geometry("1000x480")
        top.minsize(560, 260)
        top.transient(parent.winfo_toplevel())  # type: ignore[call-overload]
        top.columnconfigure(0, weight=1)
        top.rowconfigure(1, weight=1)
        head = ttk.Frame(top, padding=(12, 12, 12, 8))
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="Search").grid(row=0, column=0)
        self.search_var = tk.StringVar(master=top)
        self.search_entry = ttk.Entry(head, textvariable=self.search_var)
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=(8, 12))
        self.search_var.trace_add("write", lambda *_: self._filter())
        self.all_button = ttk.Button(head, text="Select all", command=self.select_all)
        self.all_button.grid(row=0, column=2)
        self.none_button = ttk.Button(head, text="Select none", command=self.select_none)
        self.none_button.grid(row=0, column=3, padx=(6, 0))

        body = ttk.Frame(top, padding=(12, 0))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(body, columns=[c[0] for c in self.COLUMNS], show="headings", selectmode="extended",
                                 height=5, style=STYLE)
        for key, title, width in self.COLUMNS:
            anchor: Any = "w" if key in ("basename", "subject", "path", "note") else "center"
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, minwidth=40, anchor=anchor, stretch=key in ("basename", "path"))
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        attach_xscroll(self.tree)
        self.tree.tag_configure("listed", foreground="#808080")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_select())
        for sequence in ("<Button-1>", "<Key>"):
            self.tree.bind(sequence, self._by_hand, add="+")

        foot = ttk.Frame(top, padding=(12, 8, 12, 12))
        foot.grid(row=2, column=0, sticky="ew")
        self.add_button = ttk.Button(foot, text="Add selected", command=self.add_selected)
        self.add_button.pack(side="right")
        self.cancel_button = ttk.Button(foot, text="Cancel", command=self.close)
        self.cancel_button.pack(side="right", padx=8)
        self.status = ttk.Label(foot, text="", width=1)
        self.status.pack(side="left", fill="x", expand=True)
        top.bind("<Escape>", lambda _e: self.close())
        top.protocol("WM_DELETE_WINDOW", self.close)
        self._update()

    def exists(self) -> bool:
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def close(self) -> None:
        """Nothing is added."""
        self._cancel()
        if self.exists():
            self.window.destroy()

    def _values(self, study: dict) -> List[Any]:
        fields = study.get("study") or {}
        note = "listed already" if study["path"] in self._listed else "cannot be read" if study.get("error") else ""
        return [study["basename"], fields.get("Subject", ""), fields.get("Date", ""), study.get("num_scans", ""),
                _size(study.get("size")), note, study["path"]]

    def _shown(self, path: str) -> bool:
        return registry_service.matches(self._texts[path], registry_service.search_words(self.search_var.get()))

    def on_message(self, message: Any) -> None:
        """A RegistryProgress, or the RegistryResult that ends the search."""
        if not isinstance(message, RegistryProgress):
            self._state = f"Not done: {message.error}" if message.error else ""
            self._update()
            return
        if message.listed:
            self._state = "Reading subjects and dates"
        for study in message.found:
            path = study["path"]
            if path not in self.studies:
                self.studies[path] = dict(study)
                self._texts[path] = registry_service.search_text(study)
                iid = self.tree.insert("", "end", values=self._values(study),
                                       tags=("listed",) if path in self._listed else ())
                self._iids[iid] = path
                if path not in self._listed and not self._own_choice:
                    self._chosen.add(path)
                    self.tree.selection_add(iid)
                if not self._shown(path):
                    self.tree.detach(iid)
        for fields in message.read:
            study = self.studies.get(fields["path"])
            if study is not None:
                before = self._shown(study["path"])
                study.update(fields)
                self._texts[study["path"]] = registry_service.search_text(study)
                iid = next(i for i, p in self._iids.items() if p == study["path"])
                self.tree.item(iid, values=self._values(study))
                if self._shown(study["path"]) != before:  # found by its subject now
                    self._filter()
        self._update()

    def _filter(self) -> None:
        """Show what the search finds; what is selected stays selected, shown or not."""
        self._take_selection()  # its event may still be on the way
        shown = [iid for iid, path in self._iids.items() if self._shown(path)]
        self.tree.set_children("", *shown)
        self.tree.selection_set([i for i in shown if self._iids[i] in self._chosen])
        self._update()

    def _take_selection(self) -> None:
        """The rows that are shown as they are marked; the choice among the others stays."""
        marked = set(self.tree.selection())
        for iid in self.tree.get_children():
            path = self._iids[iid]
            if iid in marked and path not in self._listed:
                self._chosen.add(path)
            else:
                self._chosen.discard(path)

    def select_all(self) -> None:
        """All that are shown."""
        if not self.search_var.get().strip():
            self._own_choice = False  # what is found later too
        self.tree.selection_set(self.tree.get_children())
        self._on_select()

    def select_none(self) -> None:
        """None of those that are shown."""
        self._own_choice = True
        self.tree.selection_set([])
        self._on_select()

    def _by_hand(self, event: Any) -> None:
        if getattr(event, "num", None) != 1 or self.tree.identify_region(event.x, event.y) == "cell":
            self._own_choice = True

    def _on_select(self) -> None:
        listed = [i for i in self.tree.selection() if self._iids[i] in self._listed]
        if listed:
            self.tree.selection_remove(*listed)
        self._take_selection()
        self._update()

    def chosen(self) -> List[dict]:
        """The studies that are shown and selected: the ones to be added."""
        return [study for path, study in self.studies.items() if path in self._chosen and self._shown(path)]

    def _update(self) -> None:
        chosen = len(self.chosen())
        parts = [f"{_studies(len(self.studies))} found, {chosen} selected"]
        hidden = len(self._chosen) - chosen
        if hidden:
            parts.append(f"{hidden} more selected, not shown")
        listed = sum(1 for path in self.studies if path in self._listed)
        if listed:
            parts.append(f"{listed} listed already")
        state = f"{self._state}...  " if self._state and not self._state.startswith("Not") else f"{self._state}  "
        self.status.configure(text=(state.strip() + "  " + ", ".join(parts)).strip())
        self.add_button.configure(text=f"Add selected ({chosen})")
        self.add_button.state(["!disabled" if chosen else "disabled"])

    def add_selected(self) -> None:
        self._take_selection()
        chosen = self.chosen()
        if chosen:
            self.window.destroy()
            self._add([{k: v for k, v in study.items() if k in ("path", "study", "num_scans")} for study in chosen])


class RegistryWindow:
    def __init__(
        self,
        parent: tk.Misc,
        *,
        registries: Registries,
        add_paths: Callable[..., Any],
        remove_paths: Callable[..., Any],
        find_studies: Callable[..., Any],
        cancel_find: Callable[[], None],
        add_found: Callable[..., Any],
        fill: Callable[[Registry], None],
        open_path: Callable[[Path], Any],
        get_current_path: Callable[[], Optional[Path]],
    ) -> None:
        self._registries = registries
        self._add_paths = add_paths
        self._remove_paths = remove_paths
        self._find_studies = find_studies
        self._cancel_find = cancel_find
        self._add_found = add_found
        self._fill = fill
        self._open_path = open_path
        self._get_current_path = get_current_path

        self._listed: List[Registry] = []  # the open one first; empty until the record was read
        self._listing = False  # the record is being read
        self._list_again = False
        self._list_everything = False
        self._trouble = ""  # why the record was never read
        self._menu_paths: List[str] = []  # the registries of the Switch menu, as it was made
        self._looks: Dict[str, Look] = {}  # the last answer about each registry, by its path
        self._content: Dict[str, RegistryContent] = {}  # the last one read: it stays when the file goes away
        self._reading: Set[str] = set()
        self._read_again: Set[str] = set()
        self._rows: Dict[str, _Row] = {}  # in the order of the list
        self._filled: Any = None  # what the rows were made of
        self._visible: List[str] = []
        self._look_stop: Optional[threading.Event] = None
        self._looking = False
        self._pending_find: Optional[Tuple[_Row, str]] = None
        self._path_answers: queue.SimpleQueue[Tuple[str, str]] = queue.SimpleQueue()
        self._by_path: Dict[str, List[_Row]] = {}
        self._missing = 0
        self._repair: Optional[Tuple[str, str, str]] = None  # registry, old and new paths during a write
        self._keep_visible: Optional[Tuple[str, str]] = None  # the search may include the old path
        self._answers: "queue.SimpleQueue[Tuple[Callable, Any, Optional[BaseException]]]" = queue.SimpleQueue()
        self._jobs = 0
        self._poll_id: Optional[str] = None
        self._watch_id: Optional[str] = None
        self._message: Union[str, _Imported] = ""
        self._opening = False
        self._sort_key = "Study.Date"
        self._sort_desc = True
        self._widths: Dict[str, int] = {}
        self.chooser: Optional[ChooseStudies] = None

        self._window = tk.Toplevel(parent)
        self._window.withdraw()
        from brkraw_viewer.ui.assets import apply_window_icon

        apply_window_icon(self._window)
        self._window.title(TITLE)
        self._columns = self._columns_of([])
        self._columns_read = False
        self._build()
        self._place(parent)
        self._bind_keys()
        self._show()  # empty, and says that the registries are read
        self.refresh(everything=True)
        self._window.deiconify()
        self.tree.focus_set()
        self._watch_id = self._window.after(WATCH_MS, self._watch)

    # ----- the window -----

    def _build(self) -> None:
        top = self._window
        top.columnconfigure(0, weight=1)
        top.rowconfigure(2, weight=1)

        head = ttk.Frame(top, padding=(12, 12, 12, 6))
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="Registry").grid(row=0, column=0, sticky="w")
        # never wider than its two buttons, so its one column with a weight can only narrow: the name gives way first
        names = ttk.Frame(head)
        names.grid(row=0, column=1, sticky="w")
        names.columnconfigure(0, weight=1)
        self.switch_button = ttk.Menubutton(names, width=24)
        self.switch_menu = tk.Menu(self.switch_button, tearoff=False, postcommand=self._post_switch_menu)
        self.switch_button.configure(menu=self.switch_menu)
        self.switch_button.grid(row=0, column=0, sticky="ew", padx=(8, 6))
        self.switch_tip = Tooltip(self.switch_button, "")
        self.actions_button = ttk.Menubutton(names, text="Registry actions")
        self.actions_menu = menu = tk.Menu(self.actions_button, tearoff=False, postcommand=self._update_actions)
        menu.add_command(label="New...", command=self.new_registry)
        menu.add_command(label="Open a registry file...", command=self.open_registry_file)
        menu.add_separator()
        menu.add_command(label="Save as...", command=self._save_as)
        menu.add_command(label="Import...", command=self._import_file)
        menu.add_command(label="Export...", command=self._export)
        menu.add_separator()
        menu.add_command(label="Rename...", command=self.rename_registry)
        menu.add_command(label="Remove registry...", command=self.remove_registry)
        self.actions_button.configure(menu=menu)
        self.actions_button.grid(row=0, column=1, padx=(0, 18))
        self.remove_button = ttk.Button(head, text="Remove from list", command=self.remove_selected)
        self.remove_button.grid(row=0, column=2, padx=(0, 6))
        self.add_button = ttk.Menubutton(head, text="+ Add")
        self.add_menu = menu = tk.Menu(self.add_button, tearoff=False, postcommand=self._update_add_menu)
        menu.add_command(label="Current session", command=self._add_current_session)
        menu.add_command(label="Folder (Study)...", command=self._add_study)
        menu.add_command(label="Archive File (.zip / .PvDatasets)...", command=self._add_archive)
        menu.add_separator()
        menu.add_command(label="Folder of studies...", command=self._add_folder)
        self.again_menu = tk.Menu(menu, tearoff=False)
        menu.add_cascade(label="Read again", menu=self.again_menu)
        self.add_button.configure(menu=menu)
        self.add_button.grid(row=0, column=3)

        find = ttk.Frame(top, padding=(12, 4, 12, 8))
        find.grid(row=1, column=0, sticky="ew")
        find.columnconfigure(1, weight=1)
        ttk.Label(find, text="Search").grid(row=0, column=0, sticky="w")
        self.search_var = tk.StringVar(master=top)
        self.search_entry = ttk.Entry(find, width=24, textvariable=self.search_var)
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=(17, 14))
        self.search_var.trace_add("write", lambda *_: self._on_search())
        self.scope_var = tk.StringVar(master=top, value="one")
        self.scope_buttons = []
        for column, (value, text) in enumerate((("one", "This registry"), ("all", "All registries")), 2):
            button = ttk.Radiobutton(find, text=text, value=value, variable=self.scope_var, command=self._on_scope)
            button.grid(row=0, column=column, padx=(0, 10))
            self.scope_buttons.append(button)

        body = ttk.Frame(top, padding=(12, 0))
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        style = ttk.Style(top)
        line = style_font(top, "Treeview", "TkDefaultFont").metrics("linespace")
        style.configure(STYLE, rowheight=int(line * 1.5))
        style.configure(f"{STYLE}.Heading", padding=(0, max(line // 4, 3)))
        self.tree = ttk.Treeview(body, show="headings", selectmode="extended", height=5, style=STYLE)
        self._make_columns()
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        attach_xscroll(self.tree)
        self.tip = CellTip(self.tree, self._text_at, wraplength=600)
        self.row_menu = tk.Menu(self.tree, tearoff=False)
        self.row_menu.add_command(label="Load", command=self.open_selected)
        self.copy_menu = tk.Menu(self.row_menu, tearoff=False)
        self.row_menu.add_cascade(label="Copy to", menu=self.copy_menu)
        self.row_menu.add_command(label="Find it...", command=self._find_it)

        foot = ttk.Frame(top, padding=(12, 8, 12, 12))
        foot.grid(row=3, column=0, sticky="ew")
        self.load_button = ttk.Button(foot, text="Load", command=self.open_selected)
        self.load_button.pack(side="right")
        self.cancel_button = ttk.Button(foot, text="Cancel", command=self.destroy)
        self.cancel_button.pack(side="right", padx=8)
        self._status_var = tk.StringVar(master=top)
        self.status_label = ttk.Label(foot, textvariable=self._status_var, width=1, anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.status_label.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(1, e.width - 6)))
        self.status_tip = Tooltip(self.status_label, "")

    def _make_columns(self) -> None:
        """The columns of the list, which is empty now."""
        keys = [key for key, _title, _width in self._columns]
        self.tree.configure(displaycolumns=())  # none of the columns before
        self.tree.configure(columns=keys, displaycolumns=keys[:-1])
        for key in keys:
            anchor: Any = "w" if key in LEFT_COLUMNS else "center"
            self.tree.heading(key, anchor=anchor, command=lambda k=key: self._on_sort(k))  # type: ignore[misc]
            self.tree.column(key, width=60, minwidth=40, anchor=anchor)

    def _place(self, parent: tk.Misc) -> None:
        """The smallest size shows every button; the first one is that of the pictures or more."""
        top, main = self._window, parent.winfo_toplevel()
        top.update_idletasks()
        screen = monitor_box(main)
        low = (min(top.winfo_reqwidth(), screen[2]), min(top.winfo_reqheight(), screen[3]))
        size = (min(max(1040, low[0]), screen[2]), min(max(560, low[1]), screen[3]))
        top.minsize(*low)
        box = (main.winfo_rootx(), main.winfo_rooty(), main.winfo_width(), main.winfo_height())
        x, y = popup_position(size, None, box, screen)
        top.geometry(f"{size[0]}x{size[1]}+{x}+{y}")
        try:
            top.transient(main)  # type: ignore[call-overload]
        except tk.TclError:
            pass

    def _bind_keys(self) -> None:
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._row_click)
        for sequence in ("<Menu>", "<Shift-F10>"):
            self.tree.bind(sequence, self._row_key)
        self.tree.bind("<Configure>", lambda _e: self._fit_columns(), add="+")
        for sequence in ("<Return>", "<KP_Enter>"):
            self.tree.bind(sequence, lambda _e: self.open_selected())
            self.search_entry.bind(sequence, lambda _e: self.open_selected())
        self.search_entry.bind("<Down>", lambda _e: self._to_list())
        find = ["<Control-f>", "<Control-F>"]
        if self._window.tk.call("tk", "windowingsystem") == "aqua":
            find.append("<Command-f>")
            self.tree.bind("<Button-2>", self._row_click)
            self.tree.bind("<Control-Button-1>", self._row_click)
        for sequence in find:
            self._window.bind(sequence, self._to_search)
            self.search_entry.bind(sequence, self._to_search)  # before the cursor key of an entry
        self._window.bind("<Escape>", lambda _e: self.destroy())
        self._window.bind("<Destroy>", self._on_destroy, add="+")

    def winfo_exists(self) -> bool:
        try:
            return bool(self._window.winfo_exists())
        except tk.TclError:
            return False

    def lift(self) -> None:
        self._window.deiconify()
        self._window.lift()
        self.tree.focus_set()

    def destroy(self) -> None:
        if self.winfo_exists():
            self._window.destroy()

    def _on_destroy(self, event: Any) -> None:
        if event.widget is not self._window:
            return
        for job in (self._poll_id, self._watch_id):
            if job is not None:
                try:
                    self._window.after_cancel(job)
                except tk.TclError:
                    pass
        self._poll_id = self._watch_id = None
        self._stop_look()
        self._cancel_find()

    # ----- work outside the main thread -----

    def _run(self, work: Callable[[], Any], done: Callable[[Any, Optional[BaseException]], None]) -> None:
        """``work()`` in a thread (no Tk in it), then ``done(result, error)`` here, unless the window is closed."""

        def run() -> None:
            try:
                self._answers.put((done, work(), None))
            except Exception as exc:
                self._answers.put((done, None, exc))

        self._jobs += 1
        threading.Thread(target=run, name="datasets-window", daemon=True).start()
        self._poll_later()

    def _poll_later(self) -> None:
        if self._poll_id is None and self._jobs:
            self._poll_id = self._window.after(POLL_MS, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            while self.winfo_exists():
                try:
                    done, result, error = self._answers.get_nowait()
                except queue.Empty:
                    break
                self._jobs -= 1
                done(result, error)
        finally:
            if self.winfo_exists():
                self._take_paths()
                self._poll_later()

    def _watch(self) -> None:
        """Look at the open registry again: its folder may have gone away, or come back."""
        self._watch_id = None
        if not self._listed:
            if not self._listing:
                self.refresh(everything=True)
        elif self.current.path not in self._reading:
            self._read(self.current)
        self._watch_id = self._window.after(WATCH_MS, self._watch)

    # ----- the registries -----

    @property
    def current(self) -> Registry:
        """The open one; one without a name and a path until the record was read."""
        return self._listed[0] if self._listed else Registry("", "")

    @property
    def _shows_all(self) -> bool:
        return self.scope_var.get() == "all"

    def _shown_registries(self) -> List[Registry]:
        return self._listed if self._shows_all else self._listed[:1]

    def _usable(self) -> bool:
        """Studies can be added to the open registry and taken out of it."""
        found = self._looks.get(self.current.path)
        return found is not None and found.usable

    def refresh(self, everything: bool = False) -> None:
        """Read the record, then the shown registries again (``everything``: each one, to know which can be reached).

        What is on the screen stays until the answer is there.
        """
        self._stop_look()
        self._list_everything |= everything
        if self._listing:
            self._list_again = True
            return
        self._listing = True

        def work() -> Tuple[List[Registry], Optional[List[Dict[str, Any]]]]:
            return self._registries.all(), None if self._columns_read else registry_service.read_columns()

        self._run(work, self._refreshed)
        self._update_status()

    def _refreshed(self, answer: Any, error: Optional[BaseException]) -> None:
        self._listing = False
        if error is None:
            self._trouble = ""
            self._listed, chosen = answer
            if chosen is not None:
                self._set_columns(chosen)
            self.switch_button.configure(text=self.current.name)
            self.switch_tip.text = self.current.path
            if self._menu_paths and self._menu_paths != [r.path for r in self._listed]:
                self._make_switch_menu()
        elif _error_text(error) != self._trouble:
            self._trouble = _error_text(error)
            logger.warning("The registries cannot be read: %s", self._trouble)
        if self._list_again:  # asked for meanwhile
            self._list_again = False
            self.refresh()
            return
        everything, self._list_everything = self._list_everything, False
        for registry in self._listed if everything else self._shown_registries():
            self._read(registry)
        self._show()

    def _read(self, registry: Registry) -> None:
        path = registry.path
        if path in self._reading:
            self._read_again.add(path)
            return
        self._reading.add(path)

        def done(found: Optional[Look], error: Optional[BaseException]) -> None:
            self._reading.discard(path)
            if found is None:
                found = Look(registry_service.AWAY, path, _error_text(error) if error else "")
            before = self._looks.get(path)
            self._looks[path] = found
            if found.usable:
                self._content[path] = found.content
            elif before is None or before.state != found.state:
                logger.warning("%s", found.line)
            if path in self._read_again:
                self._read_again.discard(path)
                self._read(registry)
            self._label_switch_menu()
            if any(r.path == path for r in self._shown_registries()):
                self._show()
            if self.row_menu.winfo_ismapped() and (before is None or before.state != found.state):
                self._update_row_menu()
            if found.usable and path == self.current.path and any(
                    e.get(registry_service.PENDING) for e in found.content.entries):
                self._fill(registry)

        self._run(lambda: registry_service.look(path), done)

    def _switch_label(self, registry: Registry) -> str:
        found = self._looks.get(registry.path)
        if found is not None and not found.usable:
            return f"{registry.name}   (cannot be reached)"
        if registry.path == self.current.path:
            return f"{registry.name}   (open)"
        if registry.given:
            return registry.name
        note = _day(registry.last_used) if registry.own or registry.first else registry.path
        return f"{registry.name}   ({note})" if note else registry.name

    def _post_switch_menu(self) -> None:
        self._make_switch_menu()
        self.refresh(everything=True)

    def _make_switch_menu(self) -> None:
        self.switch_menu.delete(0, "end")
        self._menu_paths = [r.path for r in self._listed]
        for path in self._menu_paths:
            self.switch_menu.add_command(command=lambda p=path: self.switch(p))  # type: ignore[misc]
        self._label_switch_menu()

    def _label_switch_menu(self) -> None:
        """The menu is there while its registries are looked at: one that cannot be reached turns gray."""
        by_path = {r.path: r for r in self._listed}
        for index, path in enumerate(self._menu_paths):
            found = self._looks.get(path)
            away = found is not None and not found.usable
            if path in by_path:
                self.switch_menu.entryconfigure(
                    index, label=self._switch_label(by_path[path]), state="disabled" if away else "normal")

    def switch(self, path: str) -> None:
        # also the open one: one given at launch is recorded, and opened last, only when it is chosen
        self._stop_look()
        self._then_open("Opening...", lambda: self._registries.switch(path))

    def _opened(self, message: Union[str, _Imported]) -> None:
        """Another registry is the open one."""
        self._repair = None
        self._keep_visible = None
        self._message = message
        self.refresh()

    def _then_open(
        self, saying: str, work: Callable[[], Any], *, refusal: Callable[[BaseException], str] = _refusal,
    ) -> None:
        """Open in a thread. An import supplies a note to show with the new list."""

        def done(result: Any, error: Optional[BaseException]) -> None:
            if error is None:
                self._opened(result if isinstance(result, (str, _Imported)) else "")
            else:
                self.set_status(refusal(error))
                self._check_paths()

        self.set_status(saying)
        self._run(work, done)

    def _update_actions(self) -> None:
        current = self.current
        for label, possible in (("Save as...", self._usable()), ("Export...", self._usable()),
                                ("Rename...", current.path and not current.given),
                                ("Remove registry...", current.path and not (current.given or current.first))):
            self.actions_menu.entryconfigure(label, state="normal" if possible else "disabled")

    def _ask_name(self, title: str, initial: str, but: str = "") -> Optional[str]:
        """A name that can be used, asked again with the reason when it cannot; None when canceled.

        One that another viewer took since the record was read is refused when it is written.
        """
        prompt = "Name of the registry:"
        while True:
            name = simpledialog.askstring(title, prompt, initialvalue=initial, parent=self._window)
            if name is None:
                return None
            try:
                return free_name(name, self._listed, but)
            except ValueError as exc:
                prompt, initial = f"{exc}\n\nName of the registry:", name

    def new_registry(self) -> None:
        name = self._ask_name("New registry", "")
        if name is not None:
            self._then_open("Making...", lambda: self._registries.create(name))

    def open_registry_file(self) -> None:
        file = filedialog.askopenfilename(title="Open a registry file", filetypes=FILE_TYPES, parent=self._window)
        if file:
            self._then_open("Opening...", lambda: self._registries.open_file(file))

    def _save_as(self) -> None:
        source = self.current
        name = self._ask_name("Save as", source.name)
        if name is None:
            return

        def save() -> Registry:
            made = registry_files.save_as(self._registries, source, name)
            return self._registries.switch(made.path)

        self._then_open("Saving...", save)

    def _import_file(self) -> None:
        file = filedialog.askopenfilename(title="Import", filetypes=FILE_TYPES, parent=self._window)
        if not file:
            return

        def load() -> _Imported:
            made, left = registry_files.import_file(self._registries, file)
            self._registries.switch(made.path)
            return _Imported(made, left)

        self._then_open("Importing...", load, refusal=_error_text)

    def _export(self) -> None:
        source = self.current
        file = filedialog.asksaveasfilename(
            title="Export", filetypes=FILE_TYPES, defaultextension=".jsonl",
            confirmoverwrite=False, parent=self._window)
        if not file:
            return

        def done(_result: Any, error: Optional[BaseException]) -> None:
            self.set_status(_error_text(error) if error else "Exported.")

        self.set_status("Exporting...")
        self._run(lambda: registry_files.export(source, file), done)

    def rename_registry(self) -> None:
        current = self.current
        name = self._ask_name("Rename", current.name, but=current.path)
        if name is not None:
            self._then_open("Renaming...", lambda: self._registries.rename(current.path, name))

    def remove_registry(self) -> None:
        current = self.current
        content = self._content.get(current.path)
        count = f" ({_studies(len(content.entries))})" if content is not None else ""
        what = "This list is deleted." if current.own else f"The file of the list stays:\n{current.path}"
        if not messagebox.askyesno(
            "Remove registry", f"Remove the registry {current.name}{count}?\n\n{what}\n\nNo data is deleted.",
            parent=self._window, default="no",
        ):
            return

        def done(kept: Optional[str], error: Optional[BaseException]) -> None:
            if error is not None:
                self.set_status(_refusal(error))
                return
            self._looks.pop(current.path, None)
            self._content.pop(current.path, None)
            self._opened(f"Removed the registry {current.name}; no data was deleted. {kept}".rstrip())

        self.set_status("Removing...")
        self._run(lambda: self._registries.remove(current.path), done)

    # ----- the list of studies -----

    def _set_columns(self, chosen: List[Dict[str, Any]]) -> None:
        """The columns of the settings, once they were read."""
        self._columns_read = True
        columns = self._columns_of(chosen)
        if columns != self._columns:
            self._columns = columns
            self._widths = {}  # of the columns before
            self._make_columns()

    @staticmethod
    def _columns_of(chosen: List[Dict[str, Any]]) -> List[Tuple[str, str, int]]:
        """(key, title, width) of the columns; width 0: that of the content."""
        out: List[Tuple[str, str, int]] = []
        if chosen != default_viewer_config()["registry"]["columns"]:
            for column in chosen:
                key = str(column.get("key") or "")
                if key and key not in (STATE, REGISTRY) and not column.get("hidden") and key not in [c[0] for c in out]:
                    try:
                        width = int(column.get("width") or 0)
                    except (TypeError, ValueError):
                        width = 0
                    out.append((key, str(column.get("title") or key), width))
        out = out or [(key, title, 0) for key, title in COLUMNS]
        out.insert(1, (STATE, "State", 0))
        return out + [(REGISTRY, "Registry", 0)]

    @property
    def _flexible(self) -> str:
        keys = [c[0] for c in self._columns]
        return next((k for k in ("basename", "path") if k in keys), keys[0])

    def _make_rows(self) -> List[_Row]:
        rows = []
        for registry in self._shown_registries():
            content = self._content.get(registry.path)
            for entry in content.entries if content is not None else ():
                row = _Row(registry, str(entry.get("path") or ""), registry_service.search_text(entry))
                kind = entry.get("kind")
                row.archive = kind == "archive" or (not kind and row.path.lower().endswith((".zip", ".pvdatasets")))
                for key, _title, _width in self._columns:
                    value = registry_service.resolve_entry_value(entry, key)
                    row.values[key] = "" if value is None else value
                if entry.get(registry_service.PENDING):
                    row.values["num_scans"] = ""
                row.values["basename"] = entry.get("basename") or ""
                row.values[REGISTRY] = registry.name
                row.values[STATE] = ""
                rows.append(row)
        return rows

    def _show(self) -> None:
        """Put the shown registries in the list, when they changed."""
        shown = self._shown_registries()
        filled = [(r.path, r.name, self._content.get(r.path)) for r in shown]
        if filled != self._filled:
            self._stop_look()
            self._missing = 0
            self._filled = filled
            keys = [c[0] for c in self._columns]
            self.tree.configure(displaycolumns=keys if self._shows_all else keys[:-1])
            chosen = self._keys_of(self.tree.selection())
            self.tree.delete(*self._rows)  # hidden ones too
            rows = self._make_rows()
            self._by_path.clear()
            for index, row in enumerate(rows):
                row.iid = f"r{index}"
                if row.path:
                    self._by_path.setdefault(row.path, []).append(row)
                self.tree.insert("", "end", iid=row.iid, values=[row.values[k] for k in keys])
            self._rows = {row.iid: row for row in rows}
            if self._repair is not None:
                source, old, new = self._repair
                present = self._keys_of(list(self._rows))
                if (source, old) in chosen and (source, old) not in present and (source, new) in present:
                    self._keep_visible = (source, new)
                    chosen.add(self._keep_visible)
                if (source, new) in present or (source, old) not in chosen:
                    self._repair = None
            self._sort_rows()
            self._measure()
            self._filter()
            again = [iid for iid in self._visible if self._keys_of([iid]) <= chosen] if chosen else []
            if again:
                self._select(again)
        state = "!disabled" if self._usable() else "disabled"
        self.add_button.state([state])
        self.remove_button.state([state])
        self._update_actions()
        self._check_paths()
        self._update_status()

    def _keys_of(self, iids: Sequence[str]) -> Set[Tuple[str, str]]:
        return {(self._rows[i].registry.path, self._rows[i].path) for i in iids if i in self._rows}

    def _stop_look(self) -> None:
        if self._look_stop is not None:
            self._look_stop.set()
            self._look_stop = None
            self._looking = False
            self._pending_find = None
            self._path_answers = queue.SimpleQueue()  # even a late answer goes to the old queue

    def _check_paths(self) -> None:
        """One check per list or explicit refresh. The regular watch of an unchanged file leaves it alone."""
        if self._listing or self._look_stop is not None or not self._by_path:
            return
        paths = list(self._by_path)
        self._look_stop = stop = threading.Event()
        self._looking = True
        answers = self._path_answers

        def check() -> None:
            for answer in study_paths.look(paths, stop):
                answers.put(answer)

        def done(_result: Any, error: Optional[BaseException]) -> None:
            if stop.is_set():
                return
            self._looking = False
            pending, self._pending_find = self._pending_find, None
            # The last answers can still be queued when _poll takes this completion.
            self._take_paths()
            if error:
                self.set_status(_refusal(error))
            elif pending is not None:
                row, new = pending
                self._update_status()
                self._propose(row, new, stop)

        self._run(check, done)

    def _take_paths(self) -> None:
        """Show each disk's answers as they arrive, including for rows hidden by a search."""
        changed = False
        while not self._path_answers.empty():
            path, state = self._path_answers.get_nowait()
            text = PATH_TEXT.get(state, "")
            for row in self._by_path.get(path, []):
                before = row.values[STATE]
                if before != text:
                    self._missing += int(text == NOT_FOUND) - int(before == NOT_FOUND)
                    row.values[STATE] = text
                    self.tree.set(row.iid, STATE, text)
                    changed = True
        if not changed:
            return
        if self._sort_key == STATE:
            self._sort_rows()
            self._filter()
        if self.row_menu.winfo_ismapped():
            self._update_row_menu()
        self._update_status()

    # searching

    def _on_search(self) -> None:
        self._message = ""
        self._keep_visible = None
        self._filter()
        self._update_status()

    def _filter(self) -> None:
        words = registry_service.search_words(self.search_var.get())
        self._visible = [iid for iid, row in self._rows.items()
                         if (row.registry.path, row.path) == self._keep_visible
                         or registry_service.matches(row.search, words)]
        self.tree.set_children("", *self._visible)
        shown = set(self._visible)
        kept = [iid for iid in self.tree.selection() if iid in shown]
        self._select(kept or self._visible[:1])

    def _select(self, iids: Sequence[str]) -> None:
        self.tree.selection_set(list(iids))
        if iids:
            self.tree.focus(iids[0])
            self.tree.see(iids[0])

    def _on_scope(self) -> None:
        self._message = ""
        self._keep_visible = None
        self.refresh()
        self._show()

    def _to_search(self, _event: Any = None) -> str:
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        self.search_entry.icursor("end")
        return "break"

    def _to_list(self) -> str:
        self.tree.focus_set()
        return "break"

    # sorting and widths

    def _on_sort(self, key: str) -> None:
        self._sort_desc = not self._sort_desc if self._sort_key == key else False
        self._sort_key = key
        self._sort_rows()
        self._filter()

    def _sort_rows(self) -> None:
        key = self._sort_key if self._sort_key in [c[0] for c in self._columns] else "basename"

        def order(row: _Row) -> Tuple[int, float, str]:
            value = row.values[key]
            try:
                return (0, float(value), "")
            except (TypeError, ValueError):
                return (1, 0.0, str(value).casefold())

        rows = sorted(self._rows.values(), key=lambda row: str(row.values["basename"]).casefold())
        rows.sort(key=order, reverse=self._sort_desc)
        rows.sort(key=lambda row: str(row.values[key]) == "")  # without a value: last, whichever way
        self._rows = {row.iid: row for row in rows}
        for column, title, _width in self._columns:
            self.tree.heading(column, text=f"{title} {ARROWS[self._sort_desc]}" if column == key else title)

    def _measure(self) -> None:
        """The width each column needs; measured when the rows change, not at every key."""
        body = SummedFont(style_font(self.tree, STYLE, "TkDefaultFont"))
        head = SummedFont(style_font(self.tree, f"{STYLE}.Heading", "TkHeadingFont"))
        for key, title, width in self._columns:
            need = head.measure(f"{title} {ARROWS[True]}")
            if key == STATE:
                need = max(need, *(body.measure(text) for text in PATH_TEXT.values()))
            for text in {str(row.values[key]) for row in self._rows.values()}:
                need = max(need, body.measure(text))
            self._widths[key] = max(need + PAD, width)
        self._fit_columns()

    def _fit_columns(self) -> None:
        if not self._widths:
            return
        flexible = self._flexible
        shown = [c[0] for c in self._columns if c[0] != REGISTRY or self._shows_all]
        rest = self.tree.winfo_width() - 4
        for key in shown:
            if key != flexible:
                width = min(self._widths[key], MAX_WIDTH)
                rest -= width
                self.tree.column(key, width=width, stretch=False)
        self.tree.column(flexible, width=max(rest, min(self._widths[flexible], MAX_WIDTH)), stretch=True)

    def _text_at(self, x: int, y: int) -> str:
        """The path of the study over its name; the whole text over a cell that is cut."""
        row = self._rows.get(self.tree.identify_row(y))
        if row is None:
            return ""
        column = self.tree.identify_column(x)
        shown = self.tree.column(column, "id") if column else ""
        return row.path if shown == "basename" else cut_text_at(self.tree, x, y)

    # ----- the status line -----

    def set_status(self, text: str) -> None:
        """A message before the count of studies, until the next search or switch."""
        self._message = text
        self._update_status()

    def _update_status(self) -> None:
        message = self._message or ("Looking for the other studies..." if self._pending_find else "")
        if isinstance(message, _Imported):
            # Keep the count from the first read of this registry, even when showing all registries.
            content = self._content.get(message.registry.path)
            if content is None:
                message = ""
            else:
                message = message.summary(len(content.entries))
                self._message = message
        self._status_var.set(" ".join(part for part in (message, self._count_text()) if part))
        self.status_tip.text = self._status_var.get()

    def _count_text(self) -> str:
        if not self._listed:
            return f"The registries cannot be read: {self._trouble}" if self._trouble else "Reading the registries..."
        shown = self._shown_registries()
        looks = [self._looks.get(registry.path) for registry in shown]
        if not self._shows_all:
            if looks[0] is None:
                return f"Reading {self.current.name}..."
            if looks[0].state == registry_service.AWAY:
                return f"{self.current.name} cannot be reached: {looks[0].reason}"
            if looks[0].state == registry_service.REFUSED:
                return looks[0].line
        total, visible = len(self._rows), len(self._visible)
        parts = [_studies(total) if visible == total else f"{visible} of {_studies(total)}"]
        if self._missing:
            parts.append(f"{self._missing} not found")
        unreadable = sum(len(self._content[r.path].unreadable) for r in shown if r.path in self._content)
        if unreadable:
            parts.append(f"{_count(unreadable, 'line', 'lines')} cannot be read")
        away = sum(1 for found in looks if found is not None and not found.usable)
        if away:
            parts.append(f"{_count(away, 'registry', 'registries')} cannot be reached")
        return ", ".join(parts)

    # ----- loading a study -----

    def _selected_rows(self) -> List[_Row]:
        chosen = set(self.tree.selection())
        return [self._rows[iid] for iid in self._visible if iid in chosen]

    def _on_double_click(self, event: Any) -> Optional[str]:
        region = self.tree.identify_region(event.x, event.y)
        if region == "separator":
            key = str(self.tree.column(self.tree.identify_column(event.x), "id"))
            self.tree.column(key, width=self._widths[key])
            return "break"
        iid = self.tree.identify_row(event.y)
        if region == "cell" and iid:
            self.tree.selection_set(iid)
            self.open_selected()
            return "break"
        return None

    def open_selected(self) -> None:
        """Load the first selected study, when it is at its place; the window closes then."""
        rows = self._selected_rows()
        if not rows or self._opening:
            return
        path = rows[0].path
        if not path:
            self.set_status("This line has no path.")
            return
        self._opening = True
        self.set_status("Opening...")

        def done(there: Any, error: Optional[BaseException]) -> None:
            self._opening = False
            if error is not None:
                self.set_status(f"Cannot open {Path(path).name}: {_error_text(error)}.")
                return
            if not there:
                self.set_status(f"Not found: {Path(path).name}.")
                return
            try:
                opened = self._open_path(Path(path))
            except Exception as exc:
                logger.warning("The study %s cannot be opened", path, exc_info=True)
                self.set_status(f"Cannot open {Path(path).name}: {_error_text(exc)}.")
                return
            if opened is False:  # unsaved labels: the present study stays
                self.set_status("")
            else:
                self.destroy()

        self._run(lambda: registry_service.is_there(path), done)

    # ----- the menu of a row -----

    def _row_click(self, event: tk.Event) -> str:
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self._select([iid])
            self.tree.focus_set()
            self._post_row_menu(event.x_root, event.y_root)
        return "break"

    def _row_key(self, _event: tk.Event) -> str:
        selected = self.tree.selection()
        if selected:
            iid = self.tree.focus() if self.tree.focus() in selected else selected[0]
            self.tree.see(iid)
            box = self.tree.bbox(iid)
            if box:
                self._post_row_menu(self.tree.winfo_rootx() + 12, self.tree.winfo_rooty() + box[1] + box[3])
        return "break"

    def _post_row_menu(self, x: int, y: int) -> None:
        self._update_row_menu()
        # Unlike the open list, the other files have no regular watch.
        for registry in self._listed[1:]:
            if registry.path not in self._reading:
                self._read(registry)
        post_menu(self.row_menu, at=(x, y))

    def _update_row_menu(self) -> None:
        rows = self._selected_rows()
        sources = {row.registry.path for row in rows}
        ready = self._usable() and bool(rows) and all(row.path and self._looks[row.registry.path].usable for row in rows)
        find = ready and len(rows) == 1 and rows[0].values[STATE] == NOT_FOUND and self._pending_find is None
        self.row_menu.entryconfigure("Find it...", state="normal" if find else "disabled")
        self.row_menu.entryconfigure("Copy to", state="normal" if ready else "disabled")
        menu = self.copy_menu
        menu.delete(0, "end")
        for target in self._listed:
            found = self._looks.get(target.path)
            if target.path not in sources and found is not None and found.state == registry_service.THERE:
                menu.add_command(label=target.name, command=lambda r=target: self._copy_to(r))
        menu.add_command(label="New registry...", command=self._copy_to)

    def _copy_to(self, target: Optional[Registry] = None) -> None:
        groups: Dict[Registry, List[str]] = {}
        for row in self._selected_rows():
            groups.setdefault(row.registry, []).append(row.path)
        if not groups or not self._usable():
            return
        destination = target or self._ask_name("New registry", "")
        if destination is None:
            return

        added = already = 0

        def copy() -> None:
            # All registries can have a selection spanning more than one source.
            nonlocal added, already
            to: Union[str, Registry] = destination
            for source, paths in groups.items():
                new, present = registry_files.copy_studies(self._registries, source, paths, to)
                added += new
                already += present
                if isinstance(to, str) and len(groups) > 1:
                    to = next(r for r in self._registries.all() if r.name == destination and not r.given)

        def done(_result: Any, error: Optional[BaseException]) -> None:
            message = f"Added {added}, {already} already listed."
            if error:
                message = (message + " " if added or already else "") + _refusal(error)
            self.set_status(message)
            self.refresh(everything=True)

        self.set_status("Copying...")
        self._run(copy, done)

    def _find_it(self) -> None:
        rows = self._selected_rows()
        if len(rows) != 1 or rows[0].values[STATE] != NOT_FOUND or not self._usable():
            return
        row = rows[0]
        stop = self._look_stop
        if row.archive:
            new = filedialog.askopenfilename(title="Find the archive", filetypes=ARCHIVE_TYPES, parent=self._window)
        else:
            new = filedialog.askdirectory(title="Find the study folder", mustexist=True, parent=self._window)
        if not new or stop is None or stop.is_set():
            return
        new = str(Path(new))
        if self._looking:
            self._pending_find = (row, new)
            self.set_status("")
            return
        self._propose(row, new, stop)

    def _propose(self, row: _Row, new: str, stop: threading.Event) -> None:
        if row.values[STATE] != NOT_FOUND or not self._usable() or not self._looks[row.registry.path].usable:
            return
        gone = [path for path, rows in self._by_path.items()
                if any(r.registry.path == row.registry.path and r.values[STATE] == NOT_FOUND for r in rows)]

        def proposed(result: Tuple[str, str, List[str]], error: Optional[BaseException]) -> None:
            if stop.is_set():
                return
            if error:
                self.set_status(_refusal(error))
                return
            old_start, new_start, others = result
            if others:
                number = _count(len(others), "other study", "other studies")
                answer = _AskOthers(self._window, f"Also point {number} to {new_start}?").result
                if answer is None or stop.is_set():
                    return
                if not answer:
                    others = []
            paths = [row.path, *others]
            self._repair = (row.registry.path, row.path, new)
            self.set_status("Changing paths...")
            self._run(lambda: study_paths.repoint(
                self._registries, row.registry, old_start, new_start, paths), written)

        def written(result: Tuple[int, int], error: Optional[BaseException]) -> None:
            if error:
                self._repair = None
                self.set_status(_refusal(error))
                return
            changed, skipped = result
            if not changed:
                self._repair = None
            note = f", {skipped} already listed" if skipped else ""
            self.set_status(f"Changed {_studies(changed)}{note}.")
            self.refresh()

        self._run(lambda: study_paths.proposal(gone, row.path, new), proposed)

    # ----- changing the list -----

    def remove_selected(self) -> None:
        """Take the selected studies out of their registries; the data stays."""
        paths: Dict[str, List[str]] = {}
        for row in self._selected_rows():
            if row.path:
                paths.setdefault(row.registry.path, []).append(row.path)
        for registry in self._listed:
            if registry.path in paths:
                self._remove_paths(paths[registry.path], registry)

    def _update_add_menu(self) -> None:
        self.add_menu.entryconfigure(
            "Current session", state="normal" if self._get_current_path() is not None else "disabled")
        folders = self.current.folders
        self.again_menu.delete(0, "end")
        for folder in folders:
            self.again_menu.add_command(label=folder, command=lambda f=folder: self.choose_studies(f))
        self.add_menu.entryconfigure("Read again", state="normal" if folders else "disabled")

    def _add_current_session(self) -> None:
        path = self._get_current_path()
        if path is None:
            self.set_status("No dataset is loaded.")
        else:
            self._add_paths([path], self.current)

    def _add_study(self) -> None:
        path = filedialog.askdirectory(title="Select Bruker study folder", parent=self._window)
        if path:
            self._add_paths([path], self.current)

    def _add_archive(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Bruker dataset archive", filetypes=ARCHIVE_TYPES, parent=self._window)
        if path:
            self._add_paths([path], self.current)

    def _add_folder(self) -> None:
        path = filedialog.askdirectory(title="Select a folder of studies", parent=self._window)
        if path:
            self.choose_studies(path)

    def choose_studies(self, folder: str) -> None:
        """List the studies in ``folder``; the selected ones are added to the registry that is open now."""
        if self.chooser is not None and self.chooser.exists():
            self.chooser.close()
        registry = self.current
        content = self._content.get(registry.path)
        listed = {str(e.get("path") or "") for e in content.entries} if content is not None else set()
        self.chooser = ChooseStudies(
            self._window, registry, folder, listed,
            lambda studies: self._add_found(studies, registry, folder), self._cancel_find)
        self._find_studies(folder, registry)

    def on_found(self, message: Any) -> None:
        if self.chooser is not None and self.chooser.exists():
            self.chooser.on_message(message)
