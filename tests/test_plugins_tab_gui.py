"""Plugins tab, Extensions refresh after install, restart note (spec viewer-plugins-tab)."""
from __future__ import annotations

import sys
import time
import tkinter as tk
from tkinter import messagebox
from types import SimpleNamespace

from brkraw_viewer.app.controller import ViewerController
from brkraw_viewer.app.services import plugins as svc


def _states(win):
    nb = win.tabs.notebook
    return {str(nb.tab(t, "text")): str(nb.tab(t, "state")) for t in nb.tabs()}


def _titles(win):
    nb = win.tabs.notebook
    return [str(nb.tab(t, "text")) for t in nb.tabs()]


class _Hook:
    def __init__(self, name):
        self.name = name

    def build_tab(self, parent, app):
        return tk.Frame(parent)


def _make(tk_roots):
    from brkraw_viewer.ui.main import MainWindow

    root = tk_roots()
    win = MainWindow(root, ViewerController())
    root.update_idletasks()
    return root, win


def _pump(root, cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_plugins_tab_order_and_state(tk_roots):
    root, win = _make(tk_roots)
    titles = _titles(win)
    assert titles.index("Extensions") + 1 == titles.index("Plugins") == titles.index("Config") - 1
    st = _states(win)
    assert st["Plugins"] == "normal" and st["Config"] == "normal" and st["Viewer"] == "normal"
    assert st["Extensions"] == "disabled"
    tk_roots.destroy(root)


def _install_flow(tk_roots, monkeypatch, action, loaded):
    import brkraw_viewer.ui.tabs.extensions.window as extwin

    hooks = []
    monkeypatch.setattr(extwin, "load_viewer_hooks", lambda: list(hooks))
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **k: True)
    monkeypatch.setattr(svc, "load_catalog", lambda *a, **k: ([svc.CatalogEntry(name="fake", pypi="fake-pkg", kinds=["viewer-extension"])], "x"))
    monkeypatch.setattr(svc, "discover_installed", lambda *a, **k: [])
    monkeypatch.setattr(svc, "is_extension_loaded", lambda spec, dists=None: loaded)
    root, win = _make(tk_roots)
    ext = win.tabs.get_tab("Extensions")._tab_instance
    assert list(ext._extensions_combo.cget("values")) == ["None"]
    plug = win.tabs.get_tab("Plugins")._tab_instance
    panel = plug.panel
    ran = []

    def runner(cmd, emit):
        ran.append(list(cmd))
        hooks.append(_Hook("Fake Ext"))  # the entry point appears once pip is done
        emit("ok")
        return 0

    panel._runner = runner
    panel.refresh()
    panel._avail.selection_set("fake")
    {"install": panel._install, "update": panel._update}[action]()
    assert _pump(root, lambda: "Fake Ext" in ext._extensions_combo.cget("values"))
    assert ran
    out = panel._log.get("1.0", "end")
    return root, ext, out


def test_install_refreshes_extensions(tk_roots, monkeypatch):
    root, ext, out = _install_flow(tk_roots, monkeypatch, "install", loaded=False)
    assert list(ext._extensions_combo.cget("values")) == ["None", "Fake Ext"]
    assert ext._extensions_combo.get() == "None"
    assert "Restart the viewer" not in out
    tk_roots.destroy(root)


def test_update_of_loaded_extension_notes_restart(tk_roots, monkeypatch):
    root, ext, out = _install_flow(tk_roots, monkeypatch, "update", loaded=True)
    assert svc.RESTART_NOTE in out
    tk_roots.destroy(root)


def test_reload_keeps_selection_or_falls_back(tk_roots, monkeypatch):
    import brkraw_viewer.ui.tabs.extensions.window as extwin

    hooks = [_Hook("A"), _Hook("B")]
    monkeypatch.setattr(extwin, "load_viewer_hooks", lambda: list(hooks))
    extwin.ExtensionsTab._last_selected = None
    root, win = _make(tk_roots)
    ext = win.tabs.get_tab("Extensions")._tab_instance
    ext._extensions_combo.set("A")
    ext._on_extension_selected()
    hooks.append(_Hook("C"))
    ext.reload_extensions()
    assert ext._extensions_combo.get() == "A"
    assert list(ext._extensions_combo.cget("values")) == ["None", "A", "B", "C"]
    del hooks[0]
    ext.reload_extensions()
    assert ext._extensions_combo.get() == "None"
    extwin.ExtensionsTab._last_selected = None
    tk_roots.destroy(root)


def test_is_extension_loaded():
    def dist(name, mod):
        return SimpleNamespace(
            metadata={"Name": name},
            entry_points=[SimpleNamespace(group="brkraw.viewer.hook", name="h", value=f"{mod}:Hook")],
        )

    assert svc.is_extension_loaded("My_Ext", [dist("my-ext", "os")])
    assert not svc.is_extension_loaded("my-ext", [dist("my-ext", "no_such_mod_xyz")])
    assert not svc.is_extension_loaded("other", [dist("my-ext", "os")])
    assert "os" in sys.modules


def _niseg_panel(tk_roots, monkeypatch, installed):
    entry = svc.CatalogEntry(name="niseg", pypi="niseg", kinds=["companion"], index="testpypi", prerelease=True)
    monkeypatch.setattr(svc, "load_catalog", lambda *a, **k: ([entry], "x"))
    inst = [svc.InstalledPlugin("niseg", "0.1", ["companion"], [])] if installed else []
    monkeypatch.setattr(svc, "discover_installed", lambda *a, **k: inst)
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **k: True)
    root, win = _make(tk_roots)
    panel = win.tabs.get_tab("Plugins")._tab_instance.panel
    ran = []

    def runner(cmd, emit):
        ran.append(list(cmd))
        return 0

    panel._runner = runner
    panel.refresh()
    return root, panel, ran


def test_niseg_row_install_when_absent(tk_roots, monkeypatch):
    root, panel, ran = _niseg_panel(tk_roots, monkeypatch, installed=False)
    assert panel._avail.set("niseg", "status") == ""
    assert panel._avail.set("niseg", "kinds") == "companion"
    panel._avail.selection_set("niseg")
    panel._install()
    assert _pump(root, lambda: bool(ran))
    assert "niseg" in ran[0] and "--prerelease" in ran[0] or "--pre" in ran[0]
    assert "https://test.pypi.org/simple/" in ran[0]
    tk_roots.destroy(root)


def test_niseg_row_update_remove_when_present(tk_roots, monkeypatch):
    root, panel, ran = _niseg_panel(tk_roots, monkeypatch, installed=True)
    assert panel._avail.set("niseg", "status") == "installed 0.1"
    panel._avail.selection_set("niseg")
    panel._update()
    assert _pump(root, lambda: len(ran) == 1)
    assert "--upgrade" in ran[0] and ran[0][-1] == "niseg"
    panel._inst.selection_set("niseg")
    panel._remove()
    assert _pump(root, lambda: len(ran) == 2)
    assert "uninstall" in ran[1] and ran[1][-1] == "niseg"
    tk_roots.destroy(root)
