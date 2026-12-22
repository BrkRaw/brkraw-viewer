"""Plugins tab, Extensions refresh after install, restart note (spec viewer-plugins-tab)."""
from __future__ import annotations

import sys
import time
import tkinter as tk
from tkinter import messagebox
from types import SimpleNamespace

from brkraw_viewer.app.controller import ViewerController
from brkraw_viewer.app.services import plugins as svc
from brkraw_viewer.ui.windows.plugin_manager import open_plugin_manager


def _states(win):
    nb = win.tabs.notebook
    return {str(nb.tab(t, "text")): str(nb.tab(t, "state")) for t in nb.tabs()}


def _titles(win):
    nb = win.tabs.notebook
    return [str(nb.tab(t, "text")) for t in nb.tabs()]


class _Hook:
    needs_data = False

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


def test_tab_order_and_state(tk_roots):
    root, win = _make(tk_roots)
    titles = _titles(win)
    assert "Plugins" not in titles
    assert titles.index("Addons") < titles.index("Config")
    st = _states(win)
    assert st["Config"] == "normal" and st["Viewer"] == "normal" and "Extensions" not in titles
    root.deiconify()
    root.update()
    x, y = _tab_xy(win, "Addons")
    if (x, y) != (0, 0):
        assert win.tabs.tab_tooltip_at(x, y) == "rules, specs, layouts"
    else:
        # geometry unavailable under this display: map the tab title directly
        win.tabs._tab_title_at = lambda _x, _y: "Addons"
        assert win.tabs.tab_tooltip_at(1, 1) == "rules, specs, layouts"
    tk_roots.destroy(root)


def _tab_xy(win, title):
    nb = win.tabs.notebook
    win.update()
    for i, t in enumerate(nb.tabs()):
        if str(nb.tab(t, "text")) == title:
            box = nb.bbox(i)
            if not box:
                return 0, 0
            bx, by, bw, bh = box
            return bx + bw // 2, by + bh // 2
    raise AssertionError(title)


def _menu_labels(win):
    win.subject.refresh_extensions_menu()
    menu = win.subject.extensions_menu
    out = []
    for i in range(int(menu.index("end")) + 1):
        if menu.type(i) == "command":
            out.append((str(menu.entrycget(i, "label")), str(menu.entrycget(i, "state"))))
    return out


def _invoke(win, label):
    win.subject.refresh_extensions_menu()
    menu = win.subject.extensions_menu
    for i in range(int(menu.index("end")) + 1):
        if menu.type(i) == "command" and menu.entrycget(i, "label").startswith(label):
            menu.invoke(i)
            return
    raise AssertionError(label)


def _patch_hooks(monkeypatch, hooks):
    import brkraw_viewer.ui.tabs.extensions.window as extwin

    monkeypatch.setattr(extwin, "load_viewer_hooks", lambda: list(hooks))


def test_menu_lists_extensions_right_of_hook(tk_roots, monkeypatch):
    _patch_hooks(monkeypatch, [_Hook("B"), _Hook("A")])
    root, win = _make(tk_roots)
    labels = [t for t, _ in _menu_labels(win)]
    assert labels[:2] == ["A", "B"]
    assert "Extensions" not in _titles(win)
    bar = win.subject
    assert str(bar.extensions_button.cget("text")) == "Extensions"
    bar.update_idletasks()
    assert bar.extensions_button.winfo_x() > bar.hook_frame.winfo_x()
    tk_roots.destroy(root)


def test_pick_opens_window_and_pick_again_raises(tk_roots, monkeypatch):
    _patch_hooks(monkeypatch, [_Hook("A"), _Hook("B")])
    root, win = _make(tk_roots)
    assert win.extensions.open_names() == []
    _invoke(win, "A")
    first = win.extensions.get_window("A")
    assert isinstance(first, tk.Toplevel) and first.title() == "A"
    assert win.extensions.open_names() == ["A"]
    _invoke(win, "A")
    assert win.extensions.get_window("A") is first
    assert len(win.extensions.open_names()) == 1
    _invoke(win, "B")
    second = win.extensions.get_window("B")
    assert second is not None and second is not first
    assert win.extensions.open_names() == ["A", "B"]
    assert "Extensions" not in _titles(win)
    win.extensions.close("A")
    assert win.extensions.open_names() == ["B"]
    _invoke(win, "A")
    assert win.extensions.get_window("A") is not first
    tk_roots.destroy(root)


def test_extension_needs_data_gating(tk_roots, monkeypatch):
    class H(_Hook):
        needs_data = True

    _patch_hooks(monkeypatch, [H("Needs"), _Hook("Free")])
    root, win = _make(tk_roots)
    assert win.extensions.disabled_entries() == ["Needs"]
    states = dict(_menu_labels(win))
    assert states["Needs"] == "disabled" and states["Free"] == "normal"
    assert win.extensions.open("Needs") is None
    win.set_tabs_enabled(True)
    assert win.extensions.disabled_entries() == []
    assert win.extensions.open("Needs") is not None
    win.set_tabs_enabled(False)
    assert win.extensions.open_names() == []
    tk_roots.destroy(root)


def test_empty_state_and_manager_filter(tk_roots, monkeypatch):
    from brkraw_viewer.ui.windows.plugin_manager import open_plugin_manager

    _patch_hooks(monkeypatch, [])
    entries = [
        svc.CatalogEntry(name="ext", pypi="ext", kinds=["viewer-extension"]),
        svc.CatalogEntry(name="conv", pypi="conv", kinds=["converter-hook"]),
    ]
    monkeypatch.setattr(svc, "load_catalog", lambda *a, **k: (entries, "x"))
    monkeypatch.setattr(svc, "discover_installed", lambda *a, **k: [])
    root, win = _make(tk_roots)
    labels = [t for t, _ in _menu_labels(win)]
    assert "No extensions installed" in labels and "Install extensions..." in labels and "Reload" in labels
    mgr = open_plugin_manager(root, kinds=["viewer-extension"])
    assert list(mgr.panel._avail.get_children()) == ["ext"]
    tk_roots.destroy(root)


def _install_flow(tk_roots, monkeypatch, action, loaded):
    hooks = []
    _patch_hooks(monkeypatch, hooks)
    monkeypatch.setattr(messagebox, "askokcancel", lambda *a, **k: True)
    monkeypatch.setattr(svc, "load_catalog", lambda *a, **k: ([svc.CatalogEntry(name="fake", pypi="fake-pkg", kinds=["viewer-extension"])], "x"))
    monkeypatch.setattr(svc, "discover_installed", lambda *a, **k: [])
    monkeypatch.setattr(svc, "is_extension_loaded", lambda spec, dists=None: loaded)
    root, win = _make(tk_roots)
    assert win.extensions.names() == []
    mgr = open_plugin_manager(root, on_changed=win.extensions.manager_changed, kinds=["viewer-extension"])
    panel = mgr.panel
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
    assert _pump(root, lambda: "Fake Ext" in win.extensions.names())
    assert ran
    out = panel._log.get("1.0", "end")
    return root, win, out


def test_install_refreshes_extensions(tk_roots, monkeypatch):
    root, win, out = _install_flow(tk_roots, monkeypatch, "install", loaded=False)
    assert win.extensions.names() == ["Fake Ext"]
    assert "Fake Ext" in [t for t, _ in _menu_labels(win)]
    assert win.extensions.open_names() == []
    assert "Restart the viewer" not in out
    tk_roots.destroy(root)


def test_update_of_loaded_extension_notes_restart(tk_roots, monkeypatch):
    root, win, out = _install_flow(tk_roots, monkeypatch, "update", loaded=True)
    assert svc.RESTART_NOTE in out
    tk_roots.destroy(root)


def test_reload_closes_vanished_extension_windows(tk_roots, monkeypatch):
    hooks = [_Hook("A"), _Hook("B")]
    _patch_hooks(monkeypatch, hooks)
    root, win = _make(tk_roots)
    win.extensions.open("A")
    win.extensions.open("B")
    hooks.append(_Hook("C"))
    win.reload_extensions()
    assert win.extensions.names() == ["A", "B", "C"]
    assert win.extensions.open_names() == ["A", "B"]
    del hooks[0]
    win.reload_extensions()
    assert win.extensions.open_names() == ["B"]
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
    panel = open_plugin_manager(root, on_changed=win.extensions.manager_changed).panel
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
