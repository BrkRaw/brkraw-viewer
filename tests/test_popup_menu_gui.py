"""Popup menus: nothing opens by itself, a click elsewhere or Escape closes them, the underlay can be removed.

The pointer, the buttons and the keys are events of the X server (tests/x_input.py), so the grab and the
window under the pointer count as they do for a user. The numbers are those of the cases of the work item.
Needs a display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb).
"""

from __future__ import annotations

import ast
import sys
import time
import tkinter as tk
from pathlib import Path

import numpy as np
import pytest

import brkraw_viewer
from brkraw_viewer.ui.components import popup_menu
from brkraw_viewer.ui.components.popup_menu import menu_position, post_menu
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_underlay_row_gui import OPTIONS, _entries, _install_underlay, _submenu
from x_input import DOWN, ESCAPE, RIGHT, XInput

UNDERLAY = "__underlay__"
UI = Path(brkraw_viewer.__file__).parent / "ui"


@pytest.fixture
def mouse(gui_gate):
    if not sys.platform.startswith("linux"):
        pytest.skip("the events are made by a local X server")
    x = XInput()
    x.move(0, 0)
    try:
        yield x
    finally:
        for button in (1, 3):
            x.release(button)
        x.close()


def _wait(root, seconds=0.25):
    """Longer than the 50 ms after which Tk opens the submenu of an active entry."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.005)


def _click(root, mouse, x, y, button=1):
    mouse.move(x, y)
    _wait(root, 0.05)
    mouse.press(button)
    _wait(root, 0.05)
    mouse.release(button)
    _wait(root)


def _box(widget):
    return widget.winfo_rootx(), widget.winfo_rooty(), widget.winfo_width(), widget.winfo_height()


def _inside(box, point):
    return box[0] <= point[0] < box[0] + box[2] and box[1] <= point[1] < box[1] + box[3]


def _center(widget):
    x, y, w, h = _box(widget)
    return x + w // 2, y + h // 2


def _entry_point(menu, label):
    for i, _kind, text in _entries(menu):
        if text == label:
            last = int(menu.index("end"))
            top = menu.yposition(i)
            end = menu.yposition(i + 1) if i < last else menu.winfo_height()
            return menu.winfo_rootx() + 20, menu.winfo_rooty() + (top + end) // 2
    raise AssertionError(f"no entry {label!r}")


def _no_grab(root):
    return not str(root.tk.call("grab", "current"))


def _open_menus(root):
    """Every menu of the program that is on the screen."""
    found, todo = [], [root]
    while todo:
        for child in todo.pop().winfo_children():
            todo.append(child)
            if isinstance(child, tk.Menu) and child.winfo_viewable():
                found.append(child)
    return found


def _submenus(menu):
    return [_submenu(menu, text) for _i, kind, text in _entries(menu) if kind == "cascade"]


def _alive(widget):
    return bool(int(widget.tk.call("winfo", "exists", str(widget))))


# ----- the + menu of the Layers box -----


@pytest.fixture
def plus(gui, mouse, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gui.ctrl, "underlay_options", lambda: list(OPTIONS))
    box = gui.layers

    def press(bottom=None):
        """Move the window (``bottom``: the button's lower edge on the screen), press +; the menu."""
        root, btn = gui.root, box.new_button
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        bottom = sh // 2 if bottom is None else bottom
        dx = min(0, sw - 300 - (btn.winfo_rootx() - root.winfo_rootx()))
        root.geometry(f"+{dx}+{bottom - btn.winfo_height() - (btn.winfo_rooty() - root.winfo_rooty())}")
        _wait(root)
        assert btn.winfo_rooty() + btn.winfo_height() == bottom and 0 <= btn.winfo_rootx() < sw - 100
        _click(root, mouse, *_center(btn))
        return box.add_menu

    return press


def test_1_in_the_middle_the_menu_is_below_the_button(gui, plus):  # noqa: F811
    menu = plus()
    x, y, _w, h = _box(gui.layers.new_button)
    assert menu.winfo_viewable() and (menu.winfo_rootx(), menu.winfo_rooty()) == (x, y + h)
    assert menu.index("active") is None and _open_menus(gui.root) == [menu]


def test_2_at_the_lower_edge_the_menu_is_above_the_button(gui, plus):  # noqa: F811
    menu = plus(gui.root.winfo_screenheight())
    assert menu.winfo_viewable() and menu.winfo_rooty() + menu.winfo_height() == gui.layers.new_button.winfo_rooty()
    assert not _inside(_box(menu), gui.root.winfo_pointerxy())
    assert menu.index("active") is None and _open_menus(gui.root) == [menu]


def _bring(gui, point, x, y):  # noqa: F811
    """Move the window (larger than some screens) so that its present ``point`` comes to (x, y)."""
    root = gui.root
    root.geometry(f"+{root.winfo_rootx() + x - point[0]}+{root.winfo_rooty() + y - point[1]}")
    _wait(root)
    return x, y


def _image_point(gui, row, col):  # noqa: F811
    """A pixel of the image, brought to a place where no menu of these tests is."""
    canvas = gui.views["xy"]._canvas
    x, y = gui.xy_of("xy", row, col)
    return _bring(gui, (canvas.winfo_rootx() + x, canvas.winfo_rooty() + y), 560, 60)


def test_3_a_click_on_the_image_closes_the_menu_and_the_next_works(gui, plus, mouse):  # noqa: F811
    layers, at = list(gui.ctrl._layers.ids()), gui.idx()
    menu = plus()
    _click(gui.root, mouse, *_image_point(gui, 2, 3))
    assert not _open_menus(gui.root) and _no_grab(gui.root) and not _alive(menu)
    assert gui.ctrl._layers.ids() == layers and gui.idx() == at
    for row, col in ((2, 3), (4, 5)):
        _click(gui.root, mouse, *_image_point(gui, row, col))
        assert gui.idx()[:2] == (col, row)


def test_4_a_click_outside_closes_the_open_submenu_too(gui, plus, mouse, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(gui.ctrl, "on_viewer_underlay_select", calls.append)
    layers = list(gui.ctrl._layers.ids())
    menu = plus()
    mouse.move(*_entry_point(menu, "Underlay"))
    _wait(gui.root)
    assert set(_open_menus(gui.root)) == {menu, _submenu(menu, "Underlay")}
    _click(gui.root, mouse, *_image_point(gui, 2, 3))
    assert not _open_menus(gui.root) and _no_grab(gui.root) and not _alive(menu)
    assert calls == [] and gui.ctrl._layers.ids() == layers


def test_5_escape_closes_the_menu(gui, plus, mouse):  # noqa: F811
    menu = plus()
    mouse.key(ESCAPE)
    _wait(gui.root)
    assert not _open_menus(gui.root) and _no_grab(gui.root) and not _alive(menu)


def test_6_an_entry_is_done_once(gui, plus, mouse, monkeypatch):  # noqa: F811
    before = list(gui.ctrl._layers.ids())
    menu = plus()
    _click(gui.root, mouse, *_entry_point(menu, "New label layer"))
    added = [i for i in gui.ctrl._layers.ids() if i not in before]
    assert len(added) == 1 and gui.ctrl._layers.get(added[0]).kind == "label"
    assert not _alive(menu) and _no_grab(gui.root)
    calls = []
    monkeypatch.setattr(gui.ctrl, "on_viewer_underlay_select", calls.append)
    menu = plus()
    mouse.move(*_entry_point(menu, "Underlay"))
    _wait(gui.root)
    _click(gui.root, mouse, *_entry_point(_submenu(menu, "Underlay"), OPTIONS[1]["label"]))
    assert calls == [OPTIONS[1]["label"]]
    assert not _open_menus(gui.root) and not _alive(menu) and _no_grab(gui.root)


def _row_point(tree, iid):
    x, y, _w, h = tree.bbox(iid)
    return tree.winfo_rootx() + x + 25, tree.winfo_rooty() + y + h // 2


def test_7_a_row_menu_closes_on_a_click_elsewhere(gui, mouse, monkeypatch):  # noqa: F811
    done = []
    sidebar = gui.win.sidebar
    monkeypatch.setattr(sidebar, "_on_use_underlay", lambda *a: done.append(a))
    monkeypatch.setattr(sidebar, "_on_full_load", lambda *a: done.append(a))
    monkeypatch.setattr(gui.layers, "_registration_call", lambda *a: done.append(a))
    sidebar.set_scan_list([{"id": n, "protocol": "A", "recos": [(1, "a")]} for n in (1, 2)])
    lid = gui.ctrl._add_array_layer(np.ones(gui.ctrl._display_grid().shape, np.float32), np.eye(4), name="img")
    _wait(gui.root)
    layers = list(gui.ctrl._layers.ids())
    for tree, iid, current in ((gui.layers.tree, lid, lambda: gui.layers.layer_menu),
                               (sidebar.tree, "s2", lambda: sidebar._row_menu)):
        point = _bring(gui, _row_point(tree, iid), 150, 300)
        _click(gui.root, mouse, *point, button=3)
        menu = current()
        assert _open_menus(gui.root) == [menu] and (menu.winfo_rootx(), menu.winfo_rooty()) == point
        assert menu.index("active") is None  # it lies under the pointer, which has not moved
        _click(gui.root, mouse, *_image_point(gui, 2, 3))
        assert not _open_menus(gui.root) and _no_grab(gui.root)
    assert done == [] and gui.ctrl._layers.ids() == layers
    assert not _alive(gui.layers.layer_menu) and _alive(sidebar._row_menu)  # the second one is used again


def test_8_pressed_twice_there_is_one_menu_at_most(gui, plus, mouse):  # noqa: F811
    btn = gui.layers.new_button
    first = plus()
    btn.invoke()  # opened again while open: the new menu takes the place of the first
    _wait(gui.root)
    second = gui.layers.add_menu
    assert _open_menus(gui.root) == [second] and second is not first and not _alive(first)
    _click(gui.root, mouse, *_center(btn))  # a press outside the menu: it closes
    assert not _open_menus(gui.root) and _no_grab(gui.root) and not _alive(second)
    _click(gui.root, mouse, *_center(btn))
    assert _open_menus(gui.root) == [gui.layers.add_menu]
    assert [c for c in gui.layers.winfo_children() if isinstance(c, tk.Menu)] == [gui.layers.add_menu]


# ----- the function itself -----


def test_9_no_other_module_opens_a_menu():
    found = []
    for path in sorted(UI.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in ("tk_popup", "grab_release"):
                found.append((path.relative_to(UI).as_posix(), node.attr))
    assert set(found) == {("components/popup_menu.py", "tk_popup"), ("components/popup_menu.py", "grab_release")}


@pytest.fixture
def small(gui_gate, mouse, tk_roots):
    """A window of 300 x 200 at (100, 100) with a button, and a function that builds a menu with a submenu."""
    root = tk_roots()
    root.geometry("300x200+100+100")
    root.deiconify()
    root.button = tk.Button(root, text="open")
    root.button.place(x=20, y=20, width=60, height=30)
    root.done = []

    def build(master=root):
        menu = tk.Menu(master, tearoff=0)
        menu.add_command(label="One", command=lambda: root.done.append("One"))
        sub = tk.Menu(menu, tearoff=0)
        sub.add_command(label="Two", command=lambda: root.done.append("Two"))
        menu.add_cascade(label="More", menu=sub)
        menu.add_command(label="Three", command=lambda: root.done.append("Three"))
        return menu

    root.build = build
    _wait(root)
    root.focus_force()  # there is no window manager to give the window the keyboard
    _wait(root)
    return root


@pytest.mark.parametrize("system", ["win32", "aqua"])
def test_10_windows_and_macos_release_the_grab_after_the_menu_closed(small, monkeypatch, system):
    calls = []
    monkeypatch.setattr(popup_menu, "windowing_system", lambda _w: system)
    monkeypatch.setattr(tk.Menu, "tk_popup", lambda _m, x, y, entry="": calls.append(("popup returns", x, y)))
    monkeypatch.setattr(tk.Menu, "grab_release", lambda _m: calls.append("grab_release"))
    x, y, _w, h = _box(small.button)
    first = small.build()
    post_menu(first, button=small.button, temporary=True)
    assert calls == [("popup returns", x, y + h), "grab_release"]
    first.invoke("One")  # its command may come after tk_popup has returned
    assert small.done == ["One"] and not first.bind()
    second = small.build()
    post_menu(second, at=(7, 9), temporary=True)
    assert calls[2:] == [("popup returns", 7, 9), "grab_release"]
    assert not _alive(first) and _alive(second)


def test_position_of_a_buttons_menu():
    screen = (0, 0, 1000, 800)
    for size, button, expected in [
        ((100, 200), (50, 300, 40, 20), (50, 320)),  # below
        ((100, 200), (50, 580, 40, 20), (50, 600)),  # it just fits
        ((100, 200), (50, 581, 40, 20), (50, 381)),  # above
        ((100, 200), (980, 300, 40, 20), (900, 320)),  # the right edge
        ((100, 200), (-10, 300, 40, 20), (0, 320)),  # the left edge
        ((100, 700), (50, 300, 40, 20), (90, 100)),  # taller than both: to the right
        ((100, 700), (900, 300, 40, 20), (800, 100)),  # and to the left
        ((100, 900), (50, 300, 40, 20), (90, 0)),  # taller than the screen
    ]:
        assert menu_position(size, button, screen) == expected
    assert menu_position((100, 200), (1050, 780, 40, 20), (1000, 0, 1000, 800)) == (1050, 580)  # another monitor


def test_a_click_on_the_desktop_or_another_window_closes_it(small, mouse):
    other = tk.Toplevel(small)
    other.geometry("100x100+600+100")
    heard = []
    other.bind("<Button-1>", lambda e: heard.append(e.x))
    _wait(small)
    for point in ((650, 150), (700, 600)):  # the second: no window there
        menu = small.build()
        post_menu(menu, button=small.button, temporary=True)
        _wait(small)
        assert _open_menus(small) == [menu]
        _click(small, mouse, *point)
        assert not _open_menus(small) and _no_grab(small) and not _alive(menu)
    assert small.done == [] and heard == []
    _click(small, mouse, 650, 150)
    assert len(heard) == 1


def test_escape_in_a_submenu_closes_all_and_the_keys_open_it(small, mouse):
    menu = small.build()
    post_menu(menu, button=small.button, temporary=True)
    _wait(small)
    for key in (DOWN, DOWN, RIGHT):
        mouse.key(key)
        _wait(small, 0.1)
    assert set(_open_menus(small)) == {menu, *_submenus(menu)}
    mouse.key(ESCAPE)
    _wait(small)
    assert not _open_menus(small) and _no_grab(small) and small.done == []


def test_a_right_click_menu_moved_under_the_pointer_waits_for_it_to_move(small, mouse):
    """Near the lower edge Tk moves the menu up, so an entry with a submenu lies under the pointer."""
    height = small.winfo_screenheight()
    small.geometry(f"300x200+100+{height - 200}")
    _wait(small)
    menu = small.build()  # used again and again
    small.bind("<Button-3>", lambda e: post_menu(menu, at=(e.x_root, e.y_root)))
    menu.update_idletasks()
    point = (200, height - menu.winfo_reqheight() + (menu.yposition(1) + menu.yposition(2)) // 2)
    for _ in range(2):
        _click(small, mouse, *point, button=3)
        assert _inside(_box(menu), small.winfo_pointerxy())
        assert _open_menus(small) == [menu] and menu.index("active") is None
        mouse.move(point[0] + 1, point[1])  # a shaking hand
        _wait(small)
        assert _open_menus(small) == [menu]
        mouse.move(point[0] + 8, point[1])
        _wait(small)
        assert set(_open_menus(small)) == {menu, *_submenus(menu)}
        _click(small, mouse, 150, height - 190)
        assert not _open_menus(small) and _no_grab(small)
    # a second press where the first was, without a move, chooses nothing
    _click(small, mouse, 200, height - 150, button=3)
    _click(small, mouse, 200, height - 150, button=3)
    assert not _open_menus(small) and _no_grab(small) and small.done == [] and _alive(menu)


def test_a_temporary_menu_outlives_its_command(small, mouse):
    menu = small.build()
    seen = []

    def command():  # as a file dialog does: Tk goes on while the command runs
        _wait(small)
        seen.append((_alive(menu), bool(menu.winfo_viewable()), _no_grab(small)))

    menu.entryconfigure(0, command=command)
    post_menu(menu, button=small.button, temporary=True)
    _wait(small)
    _click(small, mouse, *_entry_point(menu, "One"))
    assert seen == [(True, False, True)] and not _alive(menu)


def test_the_grab_of_a_dialog_is_given_back(small, mouse):
    dialog = tk.Toplevel(small)
    dialog.geometry("200x150+600+100")
    _wait(small)
    dialog.grab_set()
    menu = small.build(dialog)
    post_menu(menu, at=(620, 120), temporary=True)
    _wait(small)
    assert small.grab_current() is menu
    _click(small, mouse, 150, 280)
    assert not _alive(menu) and small.grab_current() is dialog
    dialog.grab_release()


def test_a_window_closed_with_its_menu_does_not_stop_the_next(small, mouse):
    dialog = tk.Toplevel(small)
    post_menu(small.build(dialog), at=(620, 120), temporary=True)
    _wait(small)
    dialog.destroy()
    _wait(small)
    assert _no_grab(small)
    errors = []
    small.report_callback_exception = lambda *error: errors.append(error)
    dialog = tk.Toplevel(small)
    menu = small.build(dialog)
    menu.entryconfigure(0, command=dialog.destroy)  # the command itself closes the window
    post_menu(menu, at=(620, 120), temporary=True)
    _wait(small)
    _click(small, mouse, *_entry_point(menu, "One"))
    assert not _alive(dialog) and errors == [] and _no_grab(small)
    menu = small.build()
    post_menu(menu, button=small.button, temporary=True)
    _wait(small)
    _click(small, mouse, *_entry_point(menu, "Three"))
    assert small.done == ["Three"] and not _alive(menu) and _no_grab(small)


# ----- 11: the underlay can be removed -----


@pytest.mark.parametrize("source", ["scan", "file"])
def test_11_the_underlay_is_removed_by_delete_and_by_its_menu(gui, mouse, monkeypatch, tmp_path, source):  # noqa: F811,E501
    import nibabel as nib

    ctrl, box = gui.ctrl, gui.layers
    # the phantom has an affine in every Space (as a real scan), so its layers follow when the Space changes
    monkeypatch.setattr(ctrl.dataset, "get_scan", lambda _sid: object())
    grid = ctrl._display_grid()
    ctrl._add_array_layer(np.ones(grid.shape, np.float32), grid.affine, name="img", cmap="hot")
    ctrl.set_crosshair_data(2, 3, 1)
    ctrl.set_display_style("base", cmap="viridis")
    gui.root.update()
    path = tmp_path / "under.nii.gz"
    nib.save(nib.Nifti1Image(np.full(grid.shape, 42.0, np.float32), np.asarray(grid.affine, float)), str(path))

    def state():
        return ctrl.viewer_layer_rows(), gui.idx(), {k: v._render_state for k, v in gui.views.items()}

    def add():
        if source == "scan":
            _install_underlay(gui)
        else:
            ctrl.set_underlay_file(path)
            gui.root.update()
        assert box.tree.get_children()[-1] == UNDERLAY and ctrl._ul_active()

    def removed():
        assert UNDERLAY not in box.tree.get_children() and not ctrl._ul_active() and ctrl.underlay_choice is None
        assert state() == alone

    alone = state()
    add()
    box.select_row(UNDERLAY)
    gui.root.update()
    assert str(box.delete_button.cget("state")) == "normal"
    box.delete_button.invoke()
    gui.root.update()
    removed()

    add()
    _click(gui.root, mouse, *_bring(gui, _row_point(box.tree, UNDERLAY), 150, 200), button=3)
    menu = box.layer_menu
    assert menu.entrycget(0, "label") == "Remove underlay" and str(menu.entrycget(0, "state")) == "normal"
    _click(gui.root, mouse, *_entry_point(menu, "Remove underlay"))
    removed()
    assert not _alive(menu) and _no_grab(gui.root)

    add()  # and once more; the scan's own row still cannot be removed
    box.select_base()
    gui.root.update()
    assert str(box.delete_button.cget("state")) == "disabled"
    for layer_id in ctrl._layers.ids():
        assert box.build_layer_menu(layer_id).entrycget(0, "label").startswith("Register to the scan")
