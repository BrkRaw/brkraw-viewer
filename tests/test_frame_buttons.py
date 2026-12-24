"""The Play and Save movie buttons are real buttons (WI-0660 F3): Xvfb, BRKRAW_VIEWER_SMOKE=1."""

from __future__ import annotations

from tkinter import ttk

import pytest
from PIL import ImageChops

from brkraw_viewer.ui import icons
from brkraw_viewer.ui.components.icon_button import IconButton
from test_paint_tool_gui import N, gui  # noqa: F401  (fixture: window on a 4D phantom)


def test_movie_icon_is_a_vector_icon_and_centered():
    assert "movie" in icons.ICON_NAMES
    for size in (16, 24, 32):
        img = icons.render("movie", size)
        box = img.getchannel("A").getbbox()
        assert box is not None
        assert abs((box[0] + box[2]) / 2 - size / 2) <= 1.5 and abs((box[1] + box[3]) / 2 - size / 2) <= 1.5, (size, box)
    assert ImageChops.difference(icons.render("movie", 24), icons.render("save", 24)).getbbox() is not None


def test_both_are_ttk_buttons_with_a_tooltip(gui):
    right = gui.right
    for btn, tip in ((right.play_button, "Play"), (right.save_movie_button, "Save movie...")):
        assert isinstance(btn, ttk.Button) and not isinstance(btn, IconButton)
        assert btn.winfo_class() == "TButton"
        assert btn.tooltip.text == tip
        assert btn.cget("image")  # an icon, normal and disabled
    assert right.play_button.winfo_manager() == "pack" and right.save_movie_button.winfo_manager() == "pack"


def test_heights_equal_the_arrow_buttons(gui):
    right = gui.right
    gui.root.update()
    arrows = [left for _s, _v, left, _r in right._arrows if left.winfo_ismapped()]
    assert arrows
    for btn in (right.play_button, right.save_movie_button):
        for arrow in arrows:
            assert abs(btn.winfo_height() - arrow.winfo_height()) <= 2, (btn.winfo_height(), arrow.winfo_height())


def test_play_swaps_to_pause_without_changing_size(gui):
    right = gui.right
    btn = right.play_button
    gui.root.update()
    size = (btn.winfo_reqwidth(), btn.winfo_reqheight())
    play_image = btn.cget("image")
    assert btn.tooltip.text == "Play"
    btn.invoke()
    assert right._player.playing
    gui.root.update()
    assert btn.tooltip.text == "Pause"
    assert btn.cget("image") != play_image
    assert (btn.winfo_reqwidth(), btn.winfo_reqheight()) == size
    btn.invoke()
    assert not right._player.playing
    gui.root.update()
    assert btn.tooltip.text == "Play" and btn.cget("image") == play_image
    assert (btn.winfo_reqwidth(), btn.winfo_reqheight()) == size


def test_save_movie_invoke_opens_the_dialog_and_disabled_does_nothing(gui):
    right = gui.right
    assert right.save_movie_button.instate(["!disabled"]) and N > 1
    assert right._movie_dialog is None
    right.save_movie_button.invoke()
    gui.root.update()
    dlg = right._movie_dialog
    assert dlg is not None
    try:
        dlg.destroy()
    except Exception:
        pass
    right._movie_dialog = None
    right.set_ranges(x=5, y=5, z=5, frames=1, slicepacks=1)  # one frame: both disabled
    assert right.play_button.instate(["disabled"]) and right.save_movie_button.instate(["disabled"])
    right.save_movie_button.invoke()
    right.play_button.invoke()
    gui.root.update()
    assert right._movie_dialog is None and not right._player.playing
    right.set_ranges(x=5, y=5, z=5, frames=N, slicepacks=1)
    assert right.play_button.instate(["!disabled"]) and right.save_movie_button.instate(["!disabled"])
