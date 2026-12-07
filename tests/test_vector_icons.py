"""Vector icons (ui/icons.py): every icon renders crisp and anti-aliased; scaling; top bar Reload button."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import pytest

from brkraw_viewer.ui import icons
from brkraw_viewer.ui.tabs.viewer.icon_buttons import icon_button
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

REQUIRED = (
    "plus", "minus", "rename", "plot", "import", "save", "undo", "crosshair", "square", "circle", "gear",
    "brush", "eraser", "fill", "lasso", "play", "pause", "delete", "up", "down", "reload",
)


def test_all_required_names_exist():
    assert set(REQUIRED) <= set(icons.ICON_NAMES)


@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("size", (16, 32))
def test_icon_renders_not_blank_and_antialiased(name, size):
    img = icons.render(name, size)
    assert img.size == (size, size) and img.mode == "RGBA"
    alpha = set(img.getchannel("A").getdata())
    assert max(alpha) > 0, "blank icon"
    assert len(alpha) > 2, "no anti-aliased edges"


def test_unknown_icon_raises():
    with pytest.raises(ValueError):
        icons.render("nope", 16)


def test_disabled_variant_differs():
    a = icons.render("gear", 16, icons.NORMAL)
    b = icons.render("gear", 16, icons.DISABLED)
    assert a.tobytes() != b.tobytes()


def test_flatten_path_handles_curves():
    pts = icons.flatten_path("M 0 0 L 10 0 V 10 H 0 Z")
    assert pts[0] == (0, 0) and pts[-1] == (0, 0) and (10, 10) in pts
    assert len(icons.flatten_path("M 0 0 Q 5 5 10 0 C 10 5 12 5 14 0")) > 10


def test_contact_sheet_is_written(tmp_path):
    out = tmp_path / "sheet.png"
    icons.contact_sheet().convert("RGB").save(out)
    print("icon contact sheet:", out)
    assert out.stat().st_size > 0


def _drop(root):
    root.destroy()
    if getattr(tk, "_default_root", None) is root:
        tk._default_root = None


@pytest.fixture
def root(gui_gate):
    r = tk.Tk()
    try:
        yield r
    finally:
        _drop(r)


def test_size_follows_tk_scaling_and_cache(root):
    orig = root.tk.call("tk", "scaling")
    try:
        root.tk.call("tk", "scaling", 1.0)
        one = icons.pixel_size(root)
        root.tk.call("tk", "scaling", 2.0)
        two = icons.pixel_size(root)
        assert abs(two / one - 2.0) < 0.2
        img = icons.get_icon(root, "plus")
        assert img.width() == two
        assert icons.get_icon(root, "plus") is img  # cached
        assert icons.get_icon(root, "plus", icons.DISABLED) is not img
    finally:
        root.tk.call("tk", "scaling", orig)


def test_scaling_change_does_not_leak_into_a_new_root(gui_gate):
    r1 = tk.Tk()
    try:
        orig = float(r1.tk.call("tk", "scaling"))
        default = icons.pixel_size(r1)
        r1.tk.call("tk", "scaling", 2.0)
        assert icons.get_icon(r1, "plus").width() > default
    finally:
        r1.tk.call("tk", "scaling", orig)  # Tk scaling is per display, shared by roots of the process
        _drop(r1)
    r2 = tk.Tk()
    try:
        assert icons.get_icon(r2, "plus").width() == default
    finally:
        _drop(r2)


def test_icon_button_keeps_text_and_tooltip(root):
    btn = icon_button(root, "gear", "Hook Options", None)
    assert str(btn.cget("text")) == "Hook Options"
    assert btn.tooltip.text == "Hook Options"


def test_top_bar_has_reload_icon_button(root):
    from brkraw_viewer.ui.main.top import TopBar

    calls = []
    bar = TopBar(
        root, path_var=tk.StringVar(master=root), on_open_folder=lambda: None, on_open_archive=lambda: None,
        on_refresh=lambda: calls.append(1), on_open_registry=lambda: None,
    )
    bar.pack()
    root.update()
    assert bar.reload_button.tooltip.text == "Reload"
    texts = [str(w.cget("text")) for w in bar.winfo_children() if isinstance(w, (ttk.Button, tk.Button))]
    assert "Refresh" not in texts
    bar.reload_button._command()
    assert calls == [1]


def test_icons_keep_the_side_panel_narrow(gui_panel):
    """Vector icons must not widen the right side panel beyond its 0.5.0b9 default width (2 px tolerance)."""
    panel = gui_panel
    for sec in panel.sections.values():
        sec.set_expanded(True)
    for _ in range(4):
        panel.update_idletasks()
        panel.update()
    for name, sec in panel.sections.items():
        assert sec.body.winfo_reqwidth() <= panel.default_width() + 2, name
    assert panel.layers_box.winfo_reqwidth() <= panel.default_width() + 2
    assert panel.winfo_width() <= panel.default_width() + 2


@pytest.fixture
def gui_panel(gui):
    gui.root.update()
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top
