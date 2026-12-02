from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Callable, List, Optional

from brkraw_viewer.app.services import plugins as svc


class PluginManagerWindow:
    def __init__(self, parent: tk.Misc, runner: svc.Runner = svc.subprocess_runner) -> None:
        self._runner = runner
        self.win = tk.Toplevel(parent)
        self.win.title("Plugin manager")
        self.win.geometry("820x560")
        self._catalog: List[svc.CatalogEntry] = []
        self._installed: List[svc.InstalledPlugin] = []
        self._build()
        self.refresh()

    def _build(self) -> None:
        w = self.win
        w.columnconfigure(0, weight=1)
        w.rowconfigure(1, weight=1)
        w.rowconfigure(3, weight=1)
        ttk.Label(w, text="Installed").grid(row=0, column=0, sticky="w", padx=6, pady=(6, 0))
        self._inst = ttk.Treeview(w, columns=("version", "kinds", "eps"), height=6)
        for col, title in (("#0", "Name"), ("version", "Version"), ("kinds", "Kinds"), ("eps", "Entry points")):
            self._inst.heading(col, text=title)
        self._inst.grid(row=1, column=0, sticky="nsew", padx=6)
        ttk.Label(w, text="Available").grid(row=2, column=0, sticky="w", padx=6, pady=(6, 0))
        self._avail = ttk.Treeview(w, columns=("pypi", "kinds", "brkraw", "index", "status", "desc"), height=6)
        for col, title in (
            ("#0", "Name"), ("pypi", "PyPI"), ("kinds", "Kinds"), ("brkraw", "BrkRaw"),
            ("index", "Index"), ("status", "Status"), ("desc", "Description"),
        ):
            self._avail.heading(col, text=title)
        self._avail.grid(row=3, column=0, sticky="nsew", padx=6)
        bar = ttk.Frame(w)
        bar.grid(row=4, column=0, sticky="ew", padx=6, pady=6)
        ttk.Button(bar, text="Install", command=self._install).pack(side="left")
        ttk.Button(bar, text="Update", command=self._update).pack(side="left", padx=4)
        ttk.Button(bar, text="Remove", command=self._remove).pack(side="left")
        ttk.Button(bar, text="Install by name...", command=self._install_by_name).pack(side="left", padx=4)
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right")
        self._log = tk.Text(w, height=8, state="disabled")
        self._log.grid(row=5, column=0, sticky="ew", padx=6, pady=(0, 6))
        self._status = ttk.Label(w, text="")
        self._status.grid(row=6, column=0, sticky="w", padx=6, pady=(0, 6))

    def refresh(self) -> None:
        self._catalog, _src = svc.load_catalog(svc.configured_catalog_url())
        self._installed = svc.discover_installed()
        self._inst.delete(*self._inst.get_children())
        for p in self._installed:
            self._inst.insert("", "end", iid=p.name, text=p.name,
                              values=(p.version, ", ".join(p.kinds), ", ".join(p.entry_points)))
        self._avail.delete(*self._avail.get_children())
        for e in self._catalog:
            self._avail.insert("", "end", iid=e.name, text=e.name, values=(
                e.pypi, ", ".join(e.kinds), e.brkraw,
                e.index + (" (pre)" if e.prerelease else ""),
                svc.entry_status(e, self._installed), e.description))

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
        cmd = svc.build_command(action, spec, index=index, prerelease=pre)

        def confirm(text: str) -> bool:
            return messagebox.askokcancel("Run command", text, parent=self.win)

        def on_line(line: str) -> None:
            self._after(lambda: self._append(line))

        def on_done(code: int, lines: List[str]) -> None:
            msg = svc.status_message(action, spec, code, lines, viewer_extension=ext)
            self._after(lambda: self._finish(msg))

        svc.run_action(cmd, confirm, on_line, on_done, self._runner)

    def _after(self, fn: Callable[[], None]) -> None:
        try:
            self.win.after(0, fn)
        except Exception:
            pass

    def _append(self, line: str) -> None:
        self._log.configure(state="normal")
        self._log.insert("end", line + "\n")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _finish(self, msg: str) -> None:
        first = msg.splitlines()[0] if msg else ""
        self._status.configure(text=first)
        if "failed" in first:
            messagebox.showerror("Plugin manager", msg, parent=self.win)
        self.refresh()
