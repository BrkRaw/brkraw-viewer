"""Hook in the top bar, one hook state (spec C): Hook [name] [ ] Apply [gear] right of Study Date.

The right panel has no Hook section; the Convert tab shows the same state read-only.
"""

from __future__ import annotations

from tkinter import ttk

from test_paint_tool_gui import gui  # noqa: F401  (fixture: MainWindow on a 4D phantom)


def _bar(gui):
    return gui.win.subject


def test_right_panel_has_no_hook_section(gui):
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    assert "Hook" not in tab.top.sections
    assert not hasattr(tab.top, "hook_frame")


def test_hook_controls_sit_right_of_study_date_in_the_subject_bar(gui):
    gui.root.update()
    bar = _bar(gui)
    kids = list(bar.pack_slaves())
    assert bar.hook_frame in kids
    date = [w for w in kids if isinstance(w, ttk.Entry)][-1]
    assert bar.hook_frame.winfo_x() > date.winfo_x() + date.winfo_width() - 1
    assert str(bar._hook_check.cget("text")) == "Apply hook"  # an icon (play) toggle button
    assert str(bar._hook_check.cget("compound")) == "image"


def test_no_hook_shows_gray_none_and_disables_apply_and_gear(gui):
    gui.win.set_viewer_hook_state("None", False, None)
    gui.root.update()
    bar = _bar(gui)
    assert bar._hook_name_var.get() == "none"
    assert str(bar._hook_name_label.cget("fg")) == "#8a8a8a"
    assert "disabled" in str(bar._hook_check.cget("state"))
    assert "disabled" not in str(bar._hook_options_button.cget("state"))  # the gear still offers Install hooks...


def test_hook_present_enables_apply_and_gear_and_follows_the_state(gui):
    gui.win.set_viewer_hook_state("sordino", True, {"alpha": 2})
    gui.root.update()
    bar = _bar(gui)
    assert bar._hook_name_var.get() == "sordino"
    assert bar._hook_enabled_var.get() is True
    assert "disabled" not in str(bar._hook_check.cget("state"))
    assert "disabled" not in str(bar._hook_options_button.cget("state"))
    assert bar._hook_args == {"alpha": 2}


def test_convert_tab_shows_the_same_state_read_only(gui):
    gui.win.set_viewer_hook_state("sordino", True, {"alpha": 2})
    convert = gui.win.tabs.get_tab("Convert")._tab_instance
    assert convert._hook_name_var.get() == "sordino"
    assert convert._hook_enabled_var.get() is True
    assert convert._hook_args == {"alpha": 2}
    assert "sordino" in convert._hook_line_var.get() and "top bar" in convert._hook_line_var.get()
    assert not hasattr(convert, "_open_hook_options")
    gui.win.set_viewer_hook_state("sordino", False, {"alpha": 2})
    assert convert._hook_enabled_var.get() is False
    assert "not applied" in convert._hook_line_var.get()


def test_apply_check_calls_the_viewer_toggle(gui):
    calls = []
    bar = _bar(gui)
    bar.set_hook_state("sordino", False)
    bar._callbacks = type("CB", (), {"on_viewer_hook_toggle": staticmethod(lambda e, n: calls.append((e, n)))})()
    bar._hook_enabled_var.set(True)
    bar._hook_check.invoke()  # invoke flips the variable back; the handler reads the current value
    assert calls and calls[-1][1] == "sordino"


def test_gear_install_hooks_opens_the_hook_plugin_manager(gui, monkeypatch):
    seen = {}
    import brkraw_viewer.ui.windows.plugin_manager as pm

    monkeypatch.setattr(pm, "open_plugin_manager", lambda parent, **kw: seen.update(kw))
    _bar(gui)._install_hooks()
    assert seen["kinds"] == ["hook"]


def test_apply_play_button_is_pressed_while_applied_and_follows_the_state(gui):
    bar = _bar(gui)
    bar.set_hook_state("sordino", True)
    gui.root.update()
    assert bar._hook_check.instate(["selected"])
    bar.set_hook_state("sordino", False)
    assert not bar._hook_check.instate(["selected"])
    bar.set_hook_state("none", True)  # no hook: off and disabled
    assert not bar._hook_check.instate(["selected"])
    assert bar._hook_check.instate(["disabled"])


def test_hook_block_gap_fixed_slot_and_ellipsis(gui):
    gui.root.update()
    bar = _bar(gui)
    # a window wide enough for the whole bar (a narrower one takes room from the hook name slot)
    chrome = gui.root.winfo_width() - bar.winfo_width()
    needed = bar._needed_width(bar._hook_slot_full, [entry[2] for entry in bar._entries])
    gui.root.maxsize(needed + chrome + 1000, 4000)  # not held by the size of the test screen
    gui.root.geometry(f"{max(gui.root.winfo_width(), needed + chrome)}x{gui.root.winfo_height()}")
    gui.root.update()
    gui.root.update()
    assert bar.winfo_width() >= needed
    date = [w for w in bar.pack_slaves() if isinstance(w, ttk.Entry)][-1]
    gap = bar.hook_frame.winfo_x() - (date.winfo_x() + date.winfo_width())
    assert gap >= 24
    assert bar.hook_separator.winfo_x() > date.winfo_x() + date.winfo_width()

    gui.win.set_viewer_hook_state("None", False, None)
    gui.root.update()
    slot_w = bar._hook_slot.winfo_width()
    check_x = bar._hook_check.winfo_x() + bar.hook_frame.winfo_x()
    combo = ttk.Combobox(bar, width=24)
    assert slot_w == combo.winfo_reqwidth()
    combo.destroy()

    long_name = "a_very_long_hook_name_that_cannot_possibly_fit_in_the_slot"
    gui.win.set_viewer_hook_state(long_name, False, None)
    gui.root.update()
    assert bar._hook_slot.winfo_width() == slot_w
    assert bar._hook_check.winfo_x() + bar.hook_frame.winfo_x() == check_x
    shown = bar._hook_display_var.get()
    assert shown.endswith("…") and len(shown) < len(long_name)
    assert bar._hook_name_var.get() == long_name  # full name kept (tooltip text)
    bar._show_hook_tip()
    assert bar._hook_tip is not None
    bar._hide_hook_tip()
