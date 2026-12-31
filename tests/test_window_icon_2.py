"""The crisp BrkRaw icon: its files, the root window, every other window, and the name for the Windows taskbar."""

from __future__ import annotations

import argparse
import ast
import ctypes
import importlib.resources as res
import sys
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PIL import Image

import brkraw_viewer
import brkraw_viewer.app.controller as controller_package
import brkraw_viewer.ui.main as main_package
from brkraw_viewer import cli_viewer
from brkraw_viewer.app import bootstrap
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV
from brkraw_viewer.assets import make_icons
from brkraw_viewer.ui import assets as ui_assets
from brkraw_viewer.utils import debug_log

SRC = Path(brkraw_viewer.__file__).resolve().parent
ASSETS = SRC / "assets"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# Functions that make a borderless tooltip, not a window: no icon. A menu is a tk.Menu and the picture of a
# drag is drawn in its own widget, so neither has an entry.
NO_ICON = {
    ("ui/components/plotter.py", "_show_lost_tip"),
    ("ui/components/tooltip.py", "_show"),
    ("ui/main/orientation.py", "_show_space_tip"),
    ("ui/main/subject_bar.py", "_show_hook_tip"),
    ("ui/main/tabs.py", "_on_tab_motion"),
    ("ui/tabs/addons/window.py", "_show"),
    ("ui/tabs/viewer/layers_box.py", "_show_base_tip"),
    ("ui/tabs/viewer/timecourse_panel.py", "_show"),
}


# ----- the files -----


def _frames(path: Path) -> dict:
    with Image.open(path) as im:
        return {size: im.ico.getimage(size).convert("RGBA").tobytes() for size in im.info["sizes"]}


def test_ico_has_every_frame_with_round_corners() -> None:
    assert set(_frames(ASSETS / "icon.ico")) == {(s, s) for s in SIZES}
    for (width, height), pixels in _frames(ASSETS / "icon.ico").items():
        frame = Image.frombytes("RGBA", (width, height), pixels)
        assert frame.getpixel((0, 0))[3] < 128, width
        assert frame.getpixel((width // 2, height // 2))[3] == 255, width


def test_png_is_256_rgba_with_transparent_corner() -> None:
    with Image.open(ASSETS / "icon.png") as im:
        assert im.size == (256, 256)
        assert im.convert("RGBA").getpixel((0, 0))[3] == 0
        assert im.convert("RGBA").getpixel((128, 128))[3] == 255


def test_the_script_gives_the_same_files(tmp_path) -> None:
    """Pixels, not bytes: the compression may differ between versions of Pillow."""
    make_icons.make(tmp_path)
    assert _frames(tmp_path / "icon.ico") == _frames(ASSETS / "icon.ico")
    with Image.open(tmp_path / "icon.png") as new, Image.open(ASSETS / "icon.png") as kept:
        assert (new.mode, new.size, new.tobytes()) == (kept.mode, kept.size, kept.tobytes())


def test_assets_are_in_the_package() -> None:
    base = res.files("brkraw_viewer") / "assets"
    assert (base / "icon.png").is_file()
    assert (base / "icon.ico").is_file()


def test_png_loads_in_tk(tk_roots) -> None:
    root = tk_roots()
    try:
        assert tk.PhotoImage(master=root, file=str(ASSETS / "icon.png")).width() == 256
    finally:
        tk_roots.destroy(root)


# ----- every window -----


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _window_makers(source: str) -> list:
    """``(function or class, has the icon, is borderless)`` for whatever makes a Toplevel in ``source``."""
    found = []

    def calls(node: ast.AST) -> set:
        return {_name(n.func) for n in ast.walk(node) if isinstance(n, ast.Call)}

    def visit(node: ast.AST, owner: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = node
        elif isinstance(node, ast.ClassDef) and "Toplevel" in {_name(b) for b in node.bases}:
            init = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"]
            made = calls(init[0]) if init else set()
            found.append((node.name, "apply_window_icon" in made, False))
        elif isinstance(node, ast.Call) and _name(node.func) == "Toplevel":
            made = calls(owner)
            found.append((getattr(owner, "name", "<module>"), "apply_window_icon" in made,
                          bool(made & {"wm_overrideredirect", "overrideredirect"})))
        for child in ast.iter_child_nodes(node):
            visit(child, owner)

    tree = ast.parse(source)
    visit(tree, tree)
    return found


def test_the_reader_of_the_sources_sees_a_window_without_icon() -> None:
    assert _window_makers("class A(tk.Toplevel):\n    def __init__(self): pass") == [("A", False, False)]
    assert _window_makers("def f():\n    w = Toplevel()") == [("f", False, False)]
    assert _window_makers("def f():\n    w = tk.Toplevel()\n    apply_window_icon(w)") == [("f", True, False)]


def test_every_window_gets_the_icon() -> None:
    missing, tips, windows = [], set(), set()
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        for name, icon, borderless in _window_makers(path.read_text(encoding="utf-8")):
            if (rel, name) in NO_ICON and borderless:
                tips.add((rel, name))
                continue
            windows.add(rel)
            if not icon:
                missing.append(f"{rel}: {name}")
    assert missing == []
    assert tips == NO_ICON  # no entry of the list is out of date
    assert {f"ui/windows/{name}.py" for name in
            ("registry_window", "colormap_editor", "worker_log", "color_bar_save")} <= windows
    assert "ui/tabs/viewer/movie_dialog.py" in windows


def test_the_log_window_gets_the_new_picture(tk_roots, monkeypatch) -> None:
    from brkraw_viewer.ui.windows import worker_log

    given: list = []
    monkeypatch.setattr(ui_assets, "_WINDOW_ICON_REFS", {})
    monkeypatch.setattr(tk.Toplevel, "iconphoto", lambda self, default, image: given.append((self, image.width())))
    root = tk_roots()
    try:
        window = worker_log.WorkerLogWindow(root)
        assert given == [(window, 256)]
        window.destroy()
    finally:
        tk_roots.destroy(root)


# ----- the root window and the start -----


class _Stop(Exception):
    """Raised in place of the root window: the start got that far."""


def _start_until_the_root(monkeypatch, platform: str, *, fails: bool = False) -> list:
    """``brkraw viewer`` up to the root window: the calls made, in order."""
    calls: list = []

    def set_id(name: str) -> None:
        calls.append(name)
        if fails:
            raise OSError("refused")

    def no_root(*_a, **_k):
        calls.append("root")
        raise _Stop

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(
        shell32=SimpleNamespace(SetCurrentProcessExplicitAppUserModelID=set_id)), raising=False)
    monkeypatch.setattr(tk, "Tk", no_root)
    for name in ("BRKRAW_PATH", "BRKRAW_SCAN_ID", "BRKRAW_RECO_ID", debug_log.ENV_DEBUG):
        monkeypatch.delenv(name, raising=False)
    parser = argparse.ArgumentParser()
    cli_viewer.register(parser.add_subparsers())
    args = parser.parse_args(["viewer"])
    with monkeypatch.context() as patch, pytest.raises(_Stop):
        patch.setattr(sys, "platform", platform)
        args.func(args)
    return calls


@pytest.mark.parametrize("fails", [False, True])
def test_windows_gets_the_name_before_the_root(monkeypatch, fails) -> None:
    assert _start_until_the_root(monkeypatch, "win32", fails=fails) == ["BrkRaw.Viewer", "root"]


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_elsewhere_no_name_is_set(monkeypatch, platform) -> None:
    assert _start_until_the_root(monkeypatch, platform) == ["root"]


def test_a_windows_without_the_call_still_starts(monkeypatch) -> None:
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(), raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    bootstrap._set_app_user_model_id()


def test_the_root_has_the_icon_after_the_main_window_is_built(monkeypatch) -> None:
    order: list = []
    root = MagicMock(name="root")
    monkeypatch.setattr(tk, "Tk", lambda: root)
    monkeypatch.setattr(controller_package, "ViewerController", MagicMock())
    monkeypatch.setattr(main_package, "MainWindow", lambda *_a: order.append("main window") or MagicMock())
    monkeypatch.setattr(bootstrap, "_set_app_icon", lambda win: order.append(("icon", win)))
    monkeypatch.setattr(bootstrap.config_core, "configure_logging", lambda **_k: None)
    for name in (REGISTRY_PATH_ENV, debug_log.ENV_DEBUG):
        monkeypatch.delenv(name, raising=False)
    bootstrap.run_app()
    assert order == [("icon", root), "main window", ("icon", root)]
    root.mainloop.assert_called_once_with()


@pytest.mark.parametrize("platform, wanted", [
    ("win32", [{"default": str(ASSETS / "icon.ico")}, {"bitmap": str(ASSETS / "icon.ico")}]),
    ("linux", []),
])
def test_the_ico_is_for_windows_only(monkeypatch, platform, wanted) -> None:
    given: list = []
    root = SimpleNamespace(iconphoto=lambda *_a: None, iconbitmap=lambda **kw: given.append(kw))
    monkeypatch.setattr(tk, "PhotoImage", lambda **_k: object())
    monkeypatch.setattr(bootstrap, "_ICON_REF", None)
    monkeypatch.setattr(sys, "platform", platform)
    bootstrap._set_app_icon(root)  # type: ignore[arg-type]
    assert given == wanted
