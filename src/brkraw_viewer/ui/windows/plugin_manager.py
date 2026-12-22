from __future__ import annotations

import importlib
import queue
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Callable, List, Optional

from brkraw_viewer.app.services import plugins as svc
from brkraw_viewer.ui.components.column_fit import attach_xscroll, cut_text_at, fit_columns, fitted_width
from brkraw_viewer.ui.components.tooltip import CellTip

_INSTALLER_LABELS = {"auto": "Auto", "pip": "pip", "uv": "uv"}


class PluginManagerPanel(ttk.Frame):
    """Plugin manager body: installed plugins, catalog, install/update/remove, output log."""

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
        self._runner = runner
        self._on_changed = on_changed
        self.win = self
        self._q: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._polling = False
        self._catalog: List[svc.CatalogEntry] = []
        self._installed: List[svc.InstalledPlugin] = []
        self._installer = svc.configured_installer()
        self._build()
        self._show_installer()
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
        w.rowconfigure(1, weight=1)
        w.rowconfigure(3, weight=1)
        ttk.Label(w, text="Installed").grid(row=0, column=0, sticky="w", padx=6, pady=(6, 0))
        self._inst = ttk.Treeview(w, columns=("version", "kinds", "eps"), height=6)
        for col, title in (("#0", "Name"), ("version", "Version"), ("kinds", "Kinds"), ("eps", "Entry points")):
            self._inst.heading(col, text=title)
        self._inst.grid(row=1, column=0, sticky="nsew", padx=6)
        attach_xscroll(self._inst)
        ttk.Label(w, text="Available").grid(row=2, column=0, sticky="w", padx=6, pady=(6, 0))
        self._avail = ttk.Treeview(w, columns=("pypi", "kinds", "brkraw", "index", "status", "desc"), height=6)
        for col, title in (
            ("#0", "Name"), ("pypi", "PyPI"), ("kinds", "Kinds"), ("brkraw", "BrkRaw"),
            ("index", "Index"), ("status", "Status"), ("desc", "Description"),
        ):
            self._avail.heading(col, text=title)
        self._avail.grid(row=3, column=0, sticky="nsew", padx=6)
        attach_xscroll(self._avail)
        for tree, flex in ((self._inst, "eps"), (self._avail, "desc")):
            tree.bind("<Configure>", lambda _e, t=tree, f=flex: self._fit(t, f), add=True)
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
        bar = ttk.Frame(w)
        bar.grid(row=5, column=0, sticky="ew", padx=6, pady=6)
        ttk.Button(bar, text="Install", command=self._install).pack(side="left")
        ttk.Button(bar, text="Update", command=self._update).pack(side="left", padx=4)
        ttk.Button(bar, text="Remove", command=self._remove).pack(side="left")
        ttk.Button(bar, text="Install by name...", command=self._install_by_name).pack(side="left", padx=4)
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right")
        self._log = tk.Text(w, height=8, state="disabled")
        self._log.grid(row=6, column=0, sticky="ew", padx=6, pady=(0, 6))
        self._status = ttk.Label(w, text="")
        self._status.grid(row=7, column=0, sticky="w", padx=6, pady=(0, 6))

    def refresh(self) -> None:
        self._catalog, _src = svc.load_catalog(svc.configured_catalog_url(), extra=svc.configured_extra_entries())
        self._installed = svc.discover_installed(catalog=self._catalog)
        if self._kinds:
            wanted = set(self._kinds)
            self._catalog = [e for e in self._catalog if wanted & set(e.kinds)]
            self._installed = [p for p in self._installed if wanted & set(p.kinds)]
        self._inst.delete(*self._inst.get_children())
        for p in self._installed:
            self._inst.insert("", "end", iid=p.name, text=p.name,
                              values=(p.version, ", ".join(p.kinds), ", ".join(p.entry_points)))
        self._avail.delete(*self._avail.get_children())
        for e in self._catalog:
            self._avail.insert("", "end", iid=e.name, text=e.name, values=(
                e.pypi, ", ".join(e.kinds), e.brkraw,
                e.index + (" (pre)" if e.prerelease else "") + (" (config)" if e.user else ""),
                svc.entry_status(e, self._installed), e.description))
        self._fit(self._inst, "eps")
        self._fit(self._avail, "desc")
        self._show_installer()

    def _fit(self, tree: ttk.Treeview, flex: str) -> None:
        # Entry points stay whole; a long description is cut at the window edge.
        fit_columns(tree, flex, keep_content=flex != "desc")

    def content_width(self) -> int:
        """Window width that shows both lists without cutting a column."""
        return max(fitted_width(self._inst, "eps"), fitted_width(self._avail, "desc")) + 12

    def _installer_chosen(self, _event: object = None) -> None:
        label = self._installer_box.get()
        self._installer = next((c for c, text in _INSTALLER_LABELS.items() if text == label), "auto")
        try:
            svc.save_installer(self._installer)
        except Exception as exc:  # noqa: BLE001 - the choice still holds for this window
            self._append(f"Could not save viewer.plugins.installer: {exc}")
        self._show_installer()

    def _show_installer(self) -> None:
        self._installer_line.configure(text=svc.plan_installer(self._installer).summary())

    def _selected_entry(self) -> Optional[svc.CatalogEntry]:
        sel = self._avail.selection()
        for e in self._catalog:
            if sel and e.name == sel[0]:
                return e
        return None

    def _install(self) -> None:
        e = self._selected_entry()
        if e:
            self._run("install", e.pypi, e.index, e.prerelease, "viewer-extension" in e.kinds)

    def _update(self) -> None:
        e = self._selected_entry()
        if e:
            self._run("update", e.pypi, e.index, e.prerelease, "viewer-extension" in e.kinds)

    def _remove(self) -> None:
        sel = self._inst.selection()
        if sel:
            self._run("remove", sel[0], "pypi", False, False)

    def _install_by_name(self) -> None:
        name = simpledialog.askstring(
            "Install by name",
            "Package name (not in the catalog; install only packages you trust):",
            parent=self.win,
        )
        if name and name.strip():
            self._run("install", name.strip(), "pypi", False, True)

    def _run(self, action: str, spec: str, index: str, pre: bool, ext: bool) -> None:
        problem = svc.pip_missing_message(installer=self._installer)
        if problem:
            messagebox.showerror("Plugins", problem, parent=self.win)
            self._append(problem)
            return
        cmd = svc.build_command(action, spec, index=index, prerelease=pre, installer=self._installer)
        loaded = action != "install" and svc.is_extension_loaded(spec)

        def confirm(text: str) -> bool:
            return messagebox.askokcancel("Run command", text, parent=self.win)

        def on_line(line: str) -> None:
            self._after(lambda: self._append(line))

        def on_done(code: int, lines: List[str]) -> None:
            msg = svc.status_message(action, spec, code, lines, viewer_extension=ext)
            if code == 0 and loaded:
                msg += "\n" + svc.RESTART_NOTE
            self._after(lambda: self._finish(msg, action, code))

        self._start_poll()
        svc.run_action(cmd, confirm, on_line, on_done, self._runner)

    def _after(self, fn: Callable[[], None]) -> None:
        """Called from the worker thread: queue fn; the Tk thread drains the queue."""
        self._q.put(fn)

    def _start_poll(self) -> None:
        if not self._polling:
            self._polling = True
            self._poll()

    def _poll(self) -> None:
        try:
            while True:
                fn = self._q.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        try:
            self.after(30, self._poll)
        except Exception:
            self._polling = False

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
        self.win.geometry("820x560")
        self.win.columnconfigure(0, weight=1)
        self.win.rowconfigure(0, weight=1)
        self.panel = PluginManagerPanel(self.win, runner=runner, on_changed=on_changed)
        self.panel.grid(row=0, column=0, sticky="nsew")
        _size_to_content(self.win, self.panel, min_width=820, height=560)


def _size_to_content(win: tk.Toplevel, panel: PluginManagerPanel, min_width: int = 640,
                     height: Optional[int] = None) -> None:
    """Open wide enough for the columns, within the screen."""
    win.update_idletasks()
    width = min(max(panel.content_width(), min_width), win.winfo_screenwidth() - 40)
    win.geometry(f"{width}x{height or win.winfo_reqheight()}")


def open_plugin_manager(
    parent: tk.Misc,
    on_changed: Optional[Callable[[str, str], None]] = None,
    kinds: Optional[List[str]] = None,
    runner: svc.Runner = svc.subprocess_runner,
) -> tk.Toplevel:
    """Open the one plugin manager window, optionally filtered by plugin kind."""
    win = tk.Toplevel(parent)
    win.title("Plugin manager")
    win.columnconfigure(0, weight=1)
    win.rowconfigure(0, weight=1)
    panel = PluginManagerPanel(win, runner=runner, on_changed=on_changed, kinds=kinds)
    panel.grid(row=0, column=0, sticky="nsew")
    setattr(win, "panel", panel)
    _size_to_content(win, panel)
    return win
