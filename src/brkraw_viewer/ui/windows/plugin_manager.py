from __future__ import annotations

import importlib
import queue
import threading
import tkinter as tk
from dataclasses import replace
from functools import partial
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable, List, Optional, Tuple

from brkraw_viewer.app.services import plugins as svc
from brkraw_viewer.app.services import updates as upd
from brkraw_viewer.ui.components.column_fit import attach_xscroll, cut_text_at, fit_columns, fitted_width, style_font
from brkraw_viewer.ui.components.tooltip import CellTip

_INSTALLER_LABELS = {"auto": "Auto", "pip": "pip", "uv": "uv"}
_LIST_STYLE = "Plugins.Treeview"
_UPDATE_RUNS = "_brkraw_update_runs"  # on the root window: one update at a time, whatever window started it
_STOP_QUESTION = (
    "An update is being prepared.\n\n"
    "Stop the update and close this window? Nothing of the present installation is changed. "
    "A step that runs now may still finish in the background.\n\n"
    "No: the window stays open and the update goes on."
)


class _UpdateStopped(OSError):
    """Raised from a progress line of a stopped update. An OSError: the updater removes what it has built."""


class PluginManagerPanel(ttk.Frame):
    """Plugin manager body: what is installed with its newest versions, catalog, install/update/remove, output log.

    ``kinds`` narrows the list "Available"; "Installed" always shows everything an update touches.
    """

    def __init__(
        self,
        parent: tk.Misc,
        runner: svc.Runner = svc.subprocess_runner,
        on_changed: Optional[Callable[[str, str], None]] = None,
        lazy: bool = False,
        kinds: Optional[List[str]] = None,
    ) -> None:
        super().__init__(parent)
        self._kinds = list(kinds) if kinds else None
        self.close_button: Optional[ttk.Button] = None  # set by the window that holds the panel
        self._runner = runner
        self._on_changed = on_changed
        self.win = self
        self._q: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._polling = False
        self._poll_id: Optional[str] = None
        self._jobs = 0  # threads whose last word is still to come
        self._gone = False
        self._busy = False  # an update with a restart is under way
        self._preparing = False  # an update is worked out or prepared: closing the window asks
        self._switching = False  # the viewer is being closed for the switch
        self._asking = False  # the question of closing is open; results wait for its answer
        self._stop = threading.Event()  # set when the update under way is to stop
        self._running = 0  # installs, updates and removals of single plugins under way
        self._round = 0  # the look-up that counts; answers of an earlier one are dropped
        self._catalog: List[svc.CatalogEntry] = []
        self._all_entries: List[svc.CatalogEntry] = []
        self._installed: List[svc.InstalledPlugin] = []
        self._rows: List[upd.Package] = []
        self._installer = svc.configured_installer()
        self._build()
        self._show_installer()
        self.bind("<Destroy>", self._on_destroy, add=True)
        if lazy:
            # Defer the catalog fetch (network) until the panel is first shown.
            self._loaded = False
            self.bind("<Map>", self._first_map, add=True)
        else:
            self._loaded = True
            self.refresh()

    def _first_map(self, _event: object = None) -> None:
        if not self._loaded:
            self._loaded = True
            self.refresh()

    def _build(self) -> None:
        w = self
        w.columnconfigure(0, weight=1)
        for row, weight in ((1, 2), (3, 2), (7, 1)):  # on a small screen these give way, the buttons stay whole
            w.rowconfigure(row, weight=weight)
        style = ttk.Style(w)
        line = int(style_font(w, "Treeview", "TkDefaultFont").metrics("linespace"))
        style.configure(_LIST_STYLE, rowheight=max(int(line * 1.25), 20))
        head = ttk.Frame(w)
        head.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 0))
        ttk.Label(head, text="Installed").pack(side="left")
        self._newest_line = ttk.Label(head, text="")
        self._newest_line.pack(side="right")
        self._inst = ttk.Treeview(
            w, columns=("version", "newest", "status", "kinds", "eps"), height=6, style=_LIST_STYLE)
        for col, title in (
            ("#0", "Name"), ("version", "Version"), ("newest", "Newest"), ("status", "Status"), ("kinds", "Kinds"),
            ("eps", "Entry points"),
        ):
            self._inst.heading(col, text=title)
        self._inst.grid(row=1, column=0, sticky="nsew", padx=6)
        attach_xscroll(self._inst)
        ttk.Label(w, text="Available").grid(row=2, column=0, sticky="w", padx=6, pady=(6, 0))
        self._avail = ttk.Treeview(
            w, columns=("pypi", "kinds", "brkraw", "index", "status", "desc"), height=6, style=_LIST_STYLE)
        for col, title in (
            ("#0", "Name"), ("pypi", "PyPI"), ("kinds", "Kinds"), ("brkraw", "BrkRaw"),
            ("index", "Index"), ("status", "Status"), ("desc", "Description"),
        ):
            self._avail.heading(col, text=title)
        self._avail.grid(row=3, column=0, sticky="nsew", padx=6)
        attach_xscroll(self._avail)
        for tree, flex, other in ((self._inst, "eps", self._avail), (self._avail, "desc", self._inst)):
            tree.bind("<Configure>", lambda _e, t=tree, f=flex: self._fit(t, f), add=True)
            tree.bind("<<TreeviewSelect>>", lambda _e, t=tree, o=other: self._one_choice(t, o), add=True)
        # A cut cell (a long description) shows its full text on hover.
        self._tips = [CellTip(t, lambda x, y, t=t: cut_text_at(t, x, y), wraplength=600)
                      for t in (self._inst, self._avail)]
        how = ttk.Frame(w)
        how.grid(row=4, column=0, sticky="ew", padx=6, pady=(6, 0))
        ttk.Label(how, text="Installer:").pack(side="left")
        self._installer_box = ttk.Combobox(
            how, state="readonly", width=6, values=[_INSTALLER_LABELS[c] for c in svc.INSTALLER_CHOICES])
        self._installer_box.set(_INSTALLER_LABELS[self._installer])
        self._installer_box.pack(side="left", padx=4)
        self._installer_box.bind("<<ComboboxSelected>>", self._installer_chosen)
        self._installer_line = ttk.Label(how, text="", width=40, anchor="w", justify="left")
        self._installer_line.pack(side="left", fill="x", expand=True, padx=4)
        self._installer_line.bind(
            "<Configure>", lambda e: self._installer_line.configure(wraplength=max(e.width - 4, 100)))
        self._bars = (ttk.Frame(w), ttk.Frame(w))
        for row, bar in enumerate(self._bars, 5):
            bar.grid(row=row, column=0, sticky="ew", padx=6, pady=(6, 0) if row == 5 else 6)
        self.buttons = {}
        for bar, text, command, side in (
            (0, "Install", self._install, "left"), (0, "Update", self._update, "left"),
            (0, "Remove", self._remove, "left"), (0, "Install by name...", self._install_by_name, "left"),
            (1, "Update all and restart", self._update_all, "left"), (1, "Refresh", self.refresh, "right"),
        ):
            button = self.buttons[text] = ttk.Button(self._bars[bar], text=text, command=command)
            button.pack(side=side, padx=(0, 4) if side == "left" else 0)
        self._log = tk.Text(w, height=8, state="disabled")
        self._log.grid(row=7, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self._status = ttk.Label(w, text="", justify="left")
        self._status.grid(row=8, column=0, sticky="ew", padx=6, pady=(0, 6))
        self._status.bind("<Configure>", lambda e: self._status.configure(wraplength=max(e.width - 4, 100)))

    # -- the lists
    def refresh(self) -> None:
        if self._busy:
            return
        self._all_entries, _src = svc.load_catalog(svc.configured_catalog_url(), extra=svc.configured_extra_entries())
        self._installed = svc.discover_installed(catalog=self._all_entries)
        self._catalog = self._all_entries
        if self._kinds:
            wanted = set(self._kinds)
            self._catalog = [e for e in self._catalog if wanted & set(e.kinds)]
        self._avail.delete(*self._avail.get_children())
        for e in self._catalog:
            self._avail.insert("", "end", iid=e.name, text=e.name, values=(
                e.pypi, ", ".join(e.kinds), e.brkraw,
                e.index + (" (pre)" if e.prerelease else "") + (" (config)" if e.user else ""),
                svc.entry_status(e, self._installed), e.description))
        self._fit(self._avail, "desc")
        self._show_installer()
        self._list_installed()

    def _list_installed(self) -> None:
        """Fill the list "Installed" and ask for the newest versions."""
        env = upd.environment()
        plan = upd.pick_installer(self._installer, env)
        rows = self._rows = upd.installed_packages(self._installed, self._all_entries, env, plan)
        self._inst.delete(*self._inst.get_children())
        for r in rows:
            self._inst.insert("", "end", iid=r.name, text=r.name, values=(
                r.version, "", r.status(), ", ".join(r.kinds), ", ".join(r.entry_points)))
        self._fit(self._inst, "eps")
        self._round += 1
        current, left = self._round, [len(rows)]
        self._newest_line.configure(text="Looking up the newest versions...")

        def arrived(row: upd.Package) -> None:
            left[0] -= 1
            if current != self._round:
                return
            self._show_row(row)
            if not left[0]:
                asked = [r for r in rows if r.checked is not None]
                offline = bool(asked) and not any(r.checked for r in asked)
                self._newest_line.configure(
                    text="Newest versions: not checked (no answer from the network)" if offline else "")

        def ask(row: upd.Package) -> upd.Package:
            if row.role == "installer":
                row.version = upd.installer_version(plan)
            return upd.look_up(row)

        for row in rows:
            self._in_thread(lambda r=row: ask(r), lambda r, _exc, was=row: arrived(r or was))

    def _show_row(self, row: upd.Package) -> None:
        if not self._inst.exists(row.name):
            return
        self._inst.set(row.name, "version", row.version)
        self._inst.set(row.name, "newest", row.newest or "-")
        self._inst.set(row.name, "status", row.status())
        self._fit(self._inst, "eps")
        for e in self._catalog:
            if svc._norm(e.pypi) == row.key and not row.fixed and self._avail.exists(e.name):
                self._avail.set(e.name, "status", svc.entry_status(e, self._installed, latest=row.newest))
                self._fit(self._avail, "desc")

    def _one_choice(self, tree: ttk.Treeview, other: ttk.Treeview) -> None:
        """A choice in one list ends the one in the other."""
        if tree.selection() and other.selection():
            other.selection_set(())

    def _fit(self, tree: ttk.Treeview, flex: str) -> None:
        # Entry points stay whole; a long description is cut at the window edge.
        fit_columns(tree, flex, keep_content=flex != "desc")

    def content_width(self) -> int:
        """Window width that shows both lists without cutting a column, and every button."""
        return max(fitted_width(self._inst, "eps"), fitted_width(self._avail, "desc"),
                   *(bar.winfo_reqwidth() for bar in self._bars)) + 12

    def _installer_chosen(self, _event: object = None) -> None:
        label = self._installer_box.get()
        self._installer = next((c for c, text in _INSTALLER_LABELS.items() if text == label), "auto")
        try:
            svc.save_installer(self._installer)
        except Exception as exc:  # noqa: BLE001 - the choice still holds for this window
            self._append(f"Could not save viewer.plugins.installer: {exc}")
        self._show_installer()
        if not self._busy:
            self._list_installed()

    def _show_installer(self) -> None:
        self._installer_line.configure(text=svc.plan_installer(self._installer).summary())

    # -- what is chosen
    def _selected_entry(self) -> Optional[svc.CatalogEntry]:
        sel = self._avail.selection()
        for e in self._catalog:
            if sel and e.name == sel[0]:
                return e
        return None

    def _row_named(self, name: str) -> Optional[upd.Package]:
        return next((r for r in self._rows if r.key == svc._norm(name)), None)

    def _chosen(self) -> Tuple[Optional[svc.CatalogEntry], Optional[upd.Package]]:
        """What is chosen in either list, as its catalog entry and its installed package (None: there is none)."""
        entry = self._selected_entry()
        if entry is not None:
            return entry, self._row_named(entry.pypi)
        sel = self._inst.selection()
        row = self._row_named(sel[0]) if sel else None
        if row is None:
            return None, None
        return next((e for e in self._all_entries if svc._norm(e.pypi) == row.key), None), row

    # -- the buttons
    def _install(self) -> None:
        e = self._selected_entry()
        if e is None:
            self._say("Choose a plugin in the list Available first, then press Install.")
        else:
            self._install_entry(e)

    def _install_entry(self, e: svc.CatalogEntry) -> None:
        if e.index == "testpypi" and self._row_named(e.pypi) is not None:
            self._say(f"{e.name} is already installed. Press Update for a newer version.")
        else:
            self._run("install", self._new_row(e))

    @staticmethod
    def _new_row(entry: svc.CatalogEntry) -> upd.Package:
        """A plugin of the catalog that is not installed."""
        return upd.Package(entry.pypi, "-", kinds=list(entry.kinds), index=entry.index, prerelease=entry.prerelease)

    def _update(self) -> None:
        entry, row = self._chosen()
        if row is None:
            if entry is None:
                self._say("Choose a package in the list Installed or Available first, then press Update.")
            else:
                self._run("update", self._new_row(entry))
        elif row.fixed:
            self._say(f"{row.name}: {row.fixed}.")
        elif row.role != "plugin" or upd.in_use(row):
            self._start_update(row.name)
        else:
            self._run("update", row)

    def _remove(self) -> None:
        sel = self._inst.selection()
        row = self._row_named(sel[0]) if sel else None
        if row is None:
            self._say("Choose a plugin in the list Installed first, then press Remove.")
        elif row.role != "plugin":
            what = "The viewer needs it" if row.role == "core" else "Plugins are installed with it"
            self._say(f"{row.name} is not removed here. {what}.")
        else:
            self._run("remove", row)

    def _install_by_name(self) -> None:
        name = simpledialog.askstring(
            "Install by name",
            "Package name (not in the catalog; install only packages you trust):",
            parent=self.win,
        )
        if not name or not name.strip():
            return
        entry, only_name = upd.typed_entry(name.strip(), self._all_entries)
        if entry is not None and not only_name:
            self._say(f"{entry.name} comes from TestPyPI, where only its newest version is installed. "
                      f"Type just {entry.pypi}.")
        elif entry is not None:
            self._install_entry(entry)
        else:
            self._run("install", upd.Package(name.strip(), "-", kinds=["viewer-extension"]))

    def _run(self, action: str, row: upd.Package) -> None:
        """Install, update or remove one package; one of TestPyPI is looked up first, for the address of its file."""
        if self._occupied():
            return
        if action == "remove" or row.index != "testpypi":
            self._go(action, row)
            return
        asked = replace(row, page=None, newest=None, checked=None)  # the row of the list stays as it is
        self._set_busy(True)
        self._say(f"Looking up {row.name} on TestPyPI...")

        def ready(_row: Optional[upd.Package], _exc: Optional[BaseException]) -> None:
            self._set_busy(False)
            self._go(action, asked)

        self._in_thread(lambda: upd.look_up(asked), ready)

    def _go(self, action: str, row: upd.Package) -> None:
        if self._occupied() or self._blocked([row], action):
            return
        spec, line, path, runner = row.name, "", "", self._runner
        if action != "remove" and row.index == "testpypi":
            try:
                line = upd.file_line(row)
            except upd.UpdateProblem as exc:
                self._say(str(exc))
                return
        plan = upd.pick_installer(self._installer, upd.environment()) if line else None
        problem = plan.problem if plan is not None else svc.pip_missing_message(installer=self._installer)
        if problem:
            messagebox.showerror("Plugins", problem, parent=self.win)
            self._append(problem)
            return
        if plan is not None:
            path = upd.write_requirements(line + "\n")
            cmd = upd.file_command(action, plan, path)
            if runner is svc.subprocess_runner:  # no setting of the user's adds an index here
                runner = partial(svc.subprocess_runner, env=upd.installer_environ())
        else:
            cmd = svc.build_command(action, spec, index="pypi", prerelease=row.prerelease, installer=self._installer)
        loaded = action != "install" and svc.is_extension_loaded(spec)

        def confirm(text: str) -> bool:
            if line:
                text += f"\n\nThe file {path} says:\n{line}"
            return messagebox.askokcancel("Run command", text, parent=self.win)

        def on_line(text: str) -> None:
            self._after(lambda: self._append(text))

        def on_done(code: int, lines: List[str]) -> None:
            if path:
                upd.remove_requirements(path)
            msg = svc.status_message(action, spec, code, lines, viewer_extension="viewer-extension" in row.kinds)
            if code == 0 and loaded:
                msg += "\n" + svc.RESTART_NOTE

            def finish() -> None:
                self._jobs -= 1
                self._running -= 1
                self._finish(msg, action, code)

            self._after(finish)

        if svc.run_action(cmd, confirm, on_line, on_done, runner) is not None:
            self._jobs += 1
            self._running += 1
            self._start_poll()
        elif path:
            upd.remove_requirements(path)

    # -- update with a restart
    def _update_all(self) -> None:
        self._start_update(None)

    def _blocked(self, rows: List[upd.Package], action: str = "update") -> bool:
        """True, and said, when this environment is not changed by BrkRaw."""
        env = upd.environment()
        if not env.problem:
            return False
        self._say(upd.blocked_text(rows, env, upd.pick_installer(self._installer, env), action))
        return True

    def _start_update(self, only: Optional[str]) -> None:
        """Work out what can be updated (``only`` one package, or all), ask once, update and restart."""
        if self._occupied(self._running > 0):
            return
        closer = getattr(self.nametowidget("."), "close_viewer", None)
        if not callable(closer):
            self._say("This window does not belong to a running viewer, so nothing can be updated from here.")
            return
        if self._blocked(self._rows if only is None else [r for r in self._rows if r.name == only]):
            return
        env = upd.environment()
        plan = upd.pick_installer(self._installer, env)
        if plan.problem:
            messagebox.showerror("Plugins", plan.problem, parent=self.win)
            self._append(plan.problem)
            return
        rows = upd.installed_packages(self._installed, self._all_entries, env, plan)
        self._set_busy(True)
        self._preparing = True
        stop = self._stop = threading.Event()
        self._say("Looking up the newest versions...")

        def tell(line: str) -> None:
            if stop.is_set():
                raise _UpdateStopped("The update was stopped.")
            self._after(lambda: self._say(line))

        def work() -> upd.Outcome:
            threads = [threading.Thread(target=upd.look_up, args=(r,), daemon=True) for r in rows]
            tool = rows[-1]
            tool.version = upd.installer_version(plan)
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            return upd.Resolver(rows, env, plan, emit=tell).resolve(only)

        def ready(outcome: Optional[upd.Outcome], exc: Optional[BaseException]) -> None:
            if exc is not None or outcome is None:
                self._stop_update(upd.failure_text(exc or RuntimeError("no answer")))
            elif not outcome.changes:
                self._stop_update(upd.nothing_text(outcome, rows, only))
            else:
                self._ask_and_go(outcome, rows, env, plan, closer)

        self._in_thread(work, ready)

    def may_close(self) -> bool:
        """True when the window may close now; while an update is prepared it asks, and Yes stops the update."""
        if self._gone:
            return True
        if self._asking or self._switching:
            return False
        if not self._preparing:
            return True
        self._asking = True
        try:
            stop = messagebox.askyesno("Stop the update?", _STOP_QUESTION, default="no", parent=self.win)
        finally:
            self._asking = False
        if stop:
            self._stop.set()
        return bool(stop)

    def _stop_update(self, text: str) -> None:
        self._preparing = False
        self._set_busy(False)
        self._say(text)

    def _ask_and_go(self, outcome: upd.Outcome, rows: List[upd.Package], env: upd.Environment,
                    plan: svc.InstallerPlan, closer: Callable[..., Any]) -> None:
        self._say("Waiting for your answer...")
        title = "Update and restart" if env.app else "Update"
        if not messagebox.askokcancel(title, upd.question_text(outcome, env), parent=self.win):
            self._stop_update("Nothing was updated.")
            return
        if self._gone:  # the window was closed while the question was open
            return
        stop = self._stop
        root = self.nametowidget(".")
        setattr(root, _UPDATE_RUNS, True)

        def tell(line: str) -> None:
            if stop.is_set():
                raise _UpdateStopped("The update was stopped.")
            self._after(lambda: self._say(line))

        def work() -> Tuple[Any, str]:
            try:
                updater = upd.load_updater()
                path = str(upd.write_plan(upd.make_plan(outcome, rows, env, plan), upd.work_folder(env)))
                if stop.is_set():
                    raise _UpdateStopped("The update was stopped.")
                updater.prepare(path, tell)
                return updater, path
            finally:
                setattr(root, _UPDATE_RUNS, False)

        def ready(done: Optional[Tuple[Any, str]], exc: Optional[BaseException]) -> None:
            if exc is not None or done is None:
                text = upd.failure_text(exc or RuntimeError("no answer"))
                self._stop_update(text)
                messagebox.showerror("Update", text, parent=self.win)
                return
            updater, path = done
            if env.app:
                self._say("The viewer closes now and starts again...")
            self._preparing, self._switching = False, True
            try:
                closed = closer(lambda: updater.start_switch(path))
            except Exception as problem:  # noqa: BLE001 - the window is still open and nothing was replaced
                text = upd.failure_text(problem)
                self._stop_update(text)
                messagebox.showerror("Update", text, parent=self.win)
                return
            finally:
                self._switching = False
            if closed is False:
                self._stop_update("The viewer stays open, so nothing was updated.")

        self._say("Preparing the update..." if env.app else "Making the command to run...")
        self._in_thread(work, ready)

    # -- threads: they queue what is to be shown, the Tk thread drains the queue
    def _in_thread(self, work: Callable[[], Any], then: Callable[[Any, Optional[BaseException]], None]) -> None:
        """Run ``work`` in a thread, then ``then(result, error)`` in the Tk thread."""
        def target() -> None:
            result: Any = None
            error: Optional[BaseException] = None
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - given to `then`
                error = exc

            def last() -> None:
                self._jobs -= 1
                then(result, error)

            self._after(last)

        self._jobs += 1
        threading.Thread(target=target, daemon=True).start()
        self._start_poll()

    def _after(self, fn: Callable[[], None]) -> None:
        """Called from the worker thread: queue fn; the Tk thread drains the queue."""
        self._q.put(fn)

    def _start_poll(self) -> None:
        if not self._polling:
            self._polling = True
            self._arm_poll()

    def _arm_poll(self) -> None:
        try:
            self._poll_id = self.after(30, self._poll)
        except Exception:
            self._polling = False

    def _poll(self) -> None:
        self._poll_id = None
        try:
            while not self._gone and not self._asking:
                fn = self._q.get_nowait()
                try:
                    fn()
                except Exception:
                    upd.log.warning("The plugin window could not show a result", exc_info=True)
        except queue.Empty:
            pass
        if self._gone or (not self._asking and self._jobs <= 0 and self._q.empty()):
            self._polling = False
        else:
            self._arm_poll()

    def _on_destroy(self, event: Any) -> None:
        if event.widget is not self:
            return
        self._gone = True
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None

    # -- what is said
    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for button in self.buttons.values():
            button.state(["disabled" if busy else "!disabled"])

    def _occupied(self, running: bool = False) -> bool:
        if running or self._busy or getattr(self.nametowidget("."), _UPDATE_RUNS, False):
            self._say("Another installation or update still runs. Try again when it is done.")
            return True
        return False

    def _say(self, text: str) -> None:
        """A line for the user: at the bottom of the window, and kept in the log."""
        self._status.configure(text=text)
        self._append(text)

    def _append(self, line: str) -> None:
        self._log.configure(state="normal")
        self._log.insert("end", line + "\n")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _finish(self, msg: str, action: str = "", code: int = 1) -> None:
        first = msg.splitlines()[0] if msg else ""
        self._status.configure(text=msg.replace("\n", " ") if code == 0 else first)
        if code == 0:
            self._append(msg.replace("\n", " "))
        else:
            messagebox.showerror("Plugin manager", msg, parent=self.win)
        self.refresh()
        if code == 0:
            try:
                importlib.invalidate_caches()
            except Exception:
                pass
            if self._on_changed is not None:
                try:
                    self._on_changed(action, msg)
                except Exception:
                    pass


class PluginManagerWindow:
    """Thin Toplevel wrapper around the panel."""

    def __init__(self, parent: tk.Misc, runner: svc.Runner = svc.subprocess_runner,
                 on_changed: Optional[Callable[[str, str], None]] = None) -> None:
        self.win = tk.Toplevel(parent)
        from brkraw_viewer.ui.assets import apply_window_icon
        apply_window_icon(self.win)
        self.win.title("Plugin manager")
        self.win.columnconfigure(0, weight=1)
        self.win.rowconfigure(0, weight=1)
        self.panel = PluginManagerPanel(self.win, runner=runner, on_changed=on_changed)
        self.panel.grid(row=0, column=0, sticky="nsew")
        _add_close(self.win, self.panel)
        _size_to_content(self.win, self.panel, min_width=820)


def _add_close(win: tk.Toplevel, panel: PluginManagerPanel) -> None:
    """The button Close, Esc and the window frame close the window by the same way."""
    def close(_event: object = None) -> None:
        if panel.may_close():
            win.destroy()

    refresh = panel.buttons["Refresh"]
    # not among panel.buttons: it works while the others rest
    button = ttk.Button(refresh.master, text="Close", command=close)
    button.pack(side="right", padx=(4, 0), before=refresh)
    panel.close_button = button
    win.protocol("WM_DELETE_WINDOW", close)
    win.bind("<Escape>", close)


def _size_to_content(win: tk.Toplevel, panel: PluginManagerPanel, min_width: int = 640) -> None:
    """Open wide and high enough for the lists and the buttons, within the screen."""
    from brkraw_viewer.app import bootstrap

    win.update_idletasks()
    screen = (win.winfo_screenwidth(), win.winfo_screenheight())
    try:
        _x, _y, *area = bootstrap.usable_area(win)  # type: ignore[arg-type]
    except Exception:
        area = list(screen)
    width = min(max(panel.content_width(), min_width), area[0] - 40, screen[0] - 40)
    height = min(win.winfo_reqheight(), area[1] - 60, screen[1] - 60)  # the title bar takes some
    win.geometry(f"{width}x{height}")


def open_plugin_manager(
    parent: tk.Misc,
    on_changed: Optional[Callable[[str, str], None]] = None,
    kinds: Optional[List[str]] = None,
    runner: svc.Runner = svc.subprocess_runner,
) -> tk.Toplevel:
    """Open the one plugin manager window; ``kinds`` narrows the plugins offered in "Available"."""
    win = tk.Toplevel(parent)
    from brkraw_viewer.ui.assets import apply_window_icon
    apply_window_icon(win)
    win.title("Plugin manager")
    win.columnconfigure(0, weight=1)
    win.rowconfigure(0, weight=1)
    panel = PluginManagerPanel(win, runner=runner, on_changed=on_changed, kinds=kinds)
    panel.grid(row=0, column=0, sticky="nsew")
    setattr(win, "panel", panel)
    _add_close(win, panel)
    _size_to_content(win, panel)
    return win
