"""The color bar of the main window: as high as the views, in the window color, saved as PNG
(BRKRAW_VIEWER_SMOKE=1, a display; the drawing tests of the file need neither)."""
from __future__ import annotations

from tkinter import filedialog, ttk

import numpy as np
import pytest
from PIL import Image

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.core import colorbar

from test_layers_box_gui import _add_image, _add_label, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_window_fits_gui import sized_gui  # noqa: F401  (fixture: the window at font sizes 9, 10 and 13)

SIGNED = {"cmap": "reds-w", "window": (2.0, 10.0), "negative": True, "neg_cmap": "blues-w", "neg_window": (2.0, 10.0)}
PLAIN = {"cmap": "gray", "window": (0.0, 100.0), "negative": False, "neg_cmap": "blues-w", "neg_window": None}


@pytest.fixture(autouse=True)
def _no_config_writes(monkeypatch):
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda *a, **k: None)


def _settle(gui):
    for _ in range(8):
        gui.root.update_idletasks()
        gui.root.update()


def _window_colors(widget):
    style = ttk.Style(widget)
    colors = (style.lookup("TFrame", "background"), style.lookup("TLabel", "foreground") or "#000000")
    return tuple("#%02x%02x%02x" % tuple(c // 257 for c in widget.winfo_rgb(str(v))) for v in colors)


def _rgb(hex_color):
    return [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)]


def _bar_on(gui):
    base = gui.ctrl._layers.ids()[0]
    _select(gui, base)
    gui.layers.colormap_card.bar_check.invoke()
    _settle(gui)
    return base


# ----- B1: the height of the views -----

def _span(widget):
    return widget.winfo_rooty(), widget.winfo_rooty() + widget.winfo_height()


def _assert_level(gui, where):
    right = gui.right
    bar, host, split = right.color_bar, right._xz.master, right._split
    assert bar.winfo_ismapped()
    assert _span(bar) == _span(host), where
    assert split.winfo_width() == right.winfo_width(), where  # handle and Timecourse panel under the bar
    assert right.timecourse.winfo_width() == split.winfo_width(), where
    assert _span(right.timecourse)[0] >= _span(bar)[1], where
    outline = [bar.coords(i) for i in bar.find_all() if bar.type(i) == "rectangle"]
    assert [(c[1], c[3]) for c in outline] == [(0.0, bar.winfo_height() - 1.0)], where


def _layouts(gui):
    right = gui.right
    for name in ("1x3", "2x2", "single", "mosaic"):
        right._layout.toggles.buttons[name].event_generate("<Button-1>")
        _settle(gui)
        if name != "single":
            yield name
            continue
        for axis in ("z", "3d"):
            right._picker_buttons[axis].event_generate("<Button-1>")
            _settle(gui)
            yield f"single {axis}"


def test_the_bar_is_as_high_as_the_views_in_every_layout(gui):  # noqa: F811
    gui.root.geometry("1440x940+0+0")
    _settle(gui)
    _bar_on(gui)
    panel = gui.right.timecourse
    for folded in (True, False):
        panel.fold() if folded else panel.unfold()
        _settle(gui)
        for name in _layouts(gui):
            _assert_level(gui, (name, folded))
    gui.root.geometry("1250x760+0+0")
    _settle(gui)
    for name in _layouts(gui):
        _assert_level(gui, (name, "resized"))


def test_the_bar_follows_the_handle_and_does_not_move_it(gui):  # noqa: F811
    gui.root.geometry("1440x940+0+0")
    _settle(gui)
    right, split = gui.right, gui.right._split
    right.timecourse.unfold()
    _settle(gui)
    before = split.sashpos(0)
    _bar_on(gui)
    assert split.sashpos(0) == before
    x, y = split.winfo_width() // 2, before + 2
    split.event_generate("<ButtonPress-1>", x=x, y=y)
    for step in (-40, -90):
        split.event_generate("<B1-Motion>", x=x, y=y + step, state=0x100)
        _settle(gui)
        assert split.sashpos(0) != before
        _assert_level(gui, step)
    split.event_generate("<ButtonRelease-1>", x=x, y=y - 90)
    _settle(gui)
    dragged = split.sashpos(0)
    gui.layers.colormap_card.bar_check.invoke()
    _settle(gui)
    assert not right.color_bar.winfo_ismapped() and split.sashpos(0) == dragged


# ----- B2: the colors of the GUI window -----

def test_the_bar_has_the_colors_of_the_window_on_black_and_on_white(gui):  # noqa: F811
    _bar_on(gui)
    bar = gui.right.color_bar
    window, ink = _window_colors(bar)
    for background in ("black", "white", "black"):
        gui.ctrl.on_viewer_background_change(background)
        _settle(gui)
        assert str(bar.cget("background")) == window, background
        fills = {kind: {str(bar.itemcget(i, "fill")) for i in bar.find_all() if bar.type(i) == kind}
                 for kind in ("text", "line")}
        assert fills == {"text": {ink}, "line": {ink}}
        assert {str(bar.itemcget(i, "outline")) for i in bar.find_all() if bar.type(i) == "rectangle"} == {ink}


# ----- B3 to B6: saving -----

def _window(gui):
    return gui.root.__dict__["_brkraw_color_bar_save"]["window"]


def _type(entry, text):
    entry.delete(0, "end")
    entry.insert(0, text)


def _click(widget):
    x, y = widget.winfo_width() // 2, widget.winfo_height() // 2
    at = {"x": x, "y": y, "rootx": widget.winfo_rootx() + x, "rooty": widget.winfo_rooty() + y}
    widget.event_generate("<ButtonPress-1>", **at)
    widget.event_generate("<ButtonRelease-1>", **at)


def _choose(window, background=None, numbers=None, width=None, height=None):
    if background is not None:
        window.background_combo.set(background)
    if numbers is not None and bool(window.numbers_var.get()) != numbers:
        window.numbers_check.invoke()
    if width is not None:
        _type(window.width_entry, width)
    if height is not None:
        _type(window.height_entry, height)


def _save(gui, monkeypatch, path):
    offered = []

    def ask(**options):
        offered.append(options["initialfile"])
        return str(path)

    monkeypatch.setattr(filedialog, "asksaveasfilename", ask)
    _window(gui).save_button.invoke()
    _settle(gui)
    return offered


def test_the_button_and_the_icon_open_one_window(gui):  # noqa: F811
    gui.root.geometry("1440x940+0+0")
    base = gui.ctrl._layers.ids()[0]
    _select(gui, base)
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    _settle(gui)
    card, bar = gui.layers.colormap_card, gui.right.color_bar
    assert str(card.save_button.cget("state")) == "normal" and not bar.winfo_ismapped()
    edit, save = card.edit_button, card.save_button
    if edit.winfo_reqwidth() + 4 + save.winfo_reqwidth() <= card.actions.winfo_width():  # beside where there is room
        assert save.winfo_rooty() == edit.winfo_rooty() and save.winfo_rootx() > edit.winfo_rootx()
    else:
        assert save.winfo_rooty() >= edit.winfo_rooty() + edit.winfo_height()
    card.save_button.invoke()  # works with the bar switched off
    _settle(gui)
    window = _window(gui)
    assert (window.width_var.get(), window.height_var.get()) == ("64", "512")
    assert window.background_var.get() == "Window color" and window.numbers_var.get()
    assert window.error_var.get() == ""
    window.cancel_button.invoke()
    card.bar_check.invoke()
    _settle(gui)
    size = (str(bar.winfo_width()), str(bar.winfo_height()))
    _click(bar.save_button)
    _settle(gui)
    window = _window(gui)
    assert (window.width_var.get(), window.height_var.get()) == size
    card.save_button.invoke()
    assert _window(gui) is window
    _choose(window, background="White", numbers=False, width="33", height="77")
    _settle(gui)
    window.cancel_button.invoke()
    card.save_button.invoke()
    window = _window(gui)
    assert [window.width_var.get(), window.height_var.get(), window.background_var.get(),
            window.numbers_var.get()] == ["33", "77", "White", False]
    window.destroy()
    _select(gui, _add_label(gui))
    _settle(gui)
    assert str(card.save_button.cget("state")) == "disabled"


def test_a_row_without_a_map_shows_why_and_has_nothing_to_save(gui):  # noqa: F811
    gui.root.geometry("1440x940+0+0")
    _bar_on(gui)
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    _settle(gui)
    box, card, bar = gui.layers, gui.layers.colormap_card, gui.right.color_bar
    assert card.save_button.winfo_ismapped() and bar.save_button.winfo_ismapped()
    _select(gui, _add_label(gui))
    _settle(gui)
    assert box.colormap_reason.winfo_ismapped()
    assert str(box.colormap_reason.cget("text")) == "Label layer: uses its label table."
    assert not card.save_button.winfo_ismapped() and not bar.save_button.winfo_ismapped()
    assert str(card.save_button.cget("state")) == "disabled"
    card.save_button.invoke()
    box.save_selected_color_bar()
    box.save_shown_color_bar()
    _settle(gui)
    assert "_brkraw_color_bar_save" not in gui.root.__dict__


@pytest.mark.parametrize("background", ["Window color", "White", "Black", "Transparent"])
def test_the_saved_file_has_the_size_and_the_colors(gui, monkeypatch, tmp_path, background):  # noqa: F811
    image = _add_image(gui)
    _select(gui, image)
    gui.ctrl.on_viewer_negative(image, True)
    _settle(gui)
    info = gui.ctrl.viewer_colormap_info(image)
    spec = {k: info[k] for k in ("cmap", "window", "negative", "neg_cmap", "neg_window")}
    gui.layers.colormap_card.save_button.invoke()
    _settle(gui)
    height = 3000  # more than the screen
    _choose(_window(gui), background=background, numbers=False, width="40", height=str(height))
    offered = _save(gui, monkeypatch, tmp_path / "bar")
    assert offered == ["img_colorbar.png"] and not _window(gui).winfo_exists()
    saved = Image.open(tmp_path / "bar.png")
    assert saved.size == (40, height)
    pixels = np.asarray(saved.convert("RGBA"))
    under = {"White": [255, 255, 255], "Black": [0, 0, 0]}.get(background) or _rgb(_window_colors(gui.root)[0])
    expected = colorbar.bar_image(spec, height, 40, gap=tuple(under)).transpose(1, 0, 2)[::-1]
    for row in (0, height // 2, height - 1):
        if background == "Transparent":
            shown = bool(colorbar.bar_colors(spec, height)[1][height - 1 - row])
            assert (pixels[row, :, 3] == (255 if shown else 0)).all(), row
            if shown:
                np.testing.assert_array_equal(pixels[row, :, :3], expected[row])
        else:
            assert (pixels[row, :, 3] == 255).all()
            np.testing.assert_array_equal(pixels[row, :, :3], expected[row])
    if background == "Transparent":
        assert pixels[height // 2, 0, 3] == 0  # the center of a signed map has no color
        assert pixels[0, 0, 3] == 255 and pixels[-1, 0, 3] == 255


def test_bad_sizes_and_files_give_a_message_and_save_nothing(gui, monkeypatch, tmp_path):  # noqa: F811
    _select(gui, gui.ctrl._layers.ids()[0])
    gui.layers.colormap_card.save_button.invoke()
    _settle(gui)
    window = _window(gui)
    for text in ("12.5", "7", "10001", "", "abc"):  # the dialog of conftest.py fails the test if asked
        _choose(window, width=text, height="512")
        window.width_entry.event_generate("<Return>")
        window.save_button.invoke()
        _settle(gui)
        assert "whole number from 8 to 10000" in window.error_var.get(), text
    _choose(window, numbers=True, width="16", height="200")
    window.save_button.invoke()
    _settle(gui)
    assert "Numbers need more room" in window.error_var.get()
    _choose(window, width="64", height="512")
    _settle(gui)
    assert window.error_var.get() == ""
    _save(gui, monkeypatch, tmp_path / "missing" / "bar.png")
    assert window.winfo_exists() and "not written" in window.error_var.get()
    assert list(tmp_path.rglob("*.png")) == []


def test_the_buttons_of_the_section_are_whole_at_every_font_size(sized_gui):  # noqa: F811
    gui = sized_gui
    _select(gui, _add_image(gui))
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Colormap"].set_expanded(True)
    _settle(gui)
    card = gui.layers.colormap_card
    assert card.actions.winfo_reqwidth() <= card.bar_check.winfo_reqwidth()
    for button in (card.edit_button, card.save_button):
        assert button.winfo_ismapped()
        assert button.winfo_width() >= button.winfo_reqwidth()
        assert button.winfo_rootx() + button.winfo_width() <= card.winfo_rootx() + card.winfo_width()
        assert button.winfo_rooty() + button.winfo_height() <= card.winfo_rooty() + card.winfo_height()


# ----- the picture (no window) -----

def test_picture_without_numbers_is_the_colors_alone_in_both_directions():
    from brkraw_viewer.core import colorbar_png

    tall = np.asarray(colorbar_png.render(PLAIN, 8, 101, numbers=False, background="#102030", ink="#000000"))
    wide = np.asarray(colorbar_png.render(PLAIN, 101, 8, numbers=False, background="#102030", ink="#000000"))
    assert tall.shape == (101, 8, 3) and wide.shape == (8, 101, 3)
    assert tall[0, 0].tolist() == [255, 255, 255] and tall[-1, -1].tolist() == [0, 0, 0]  # high at the top
    assert wide[0, 0].tolist() == [0, 0, 0] and wide[-1, -1].tolist() == [255, 255, 255]  # low at the left


@pytest.mark.parametrize("size", [(64, 512), (512, 64), (640, 5120), (10000, 300)])
@pytest.mark.parametrize("background", ["#d9d9d9", None])
def test_picture_with_numbers_keeps_the_size_and_cuts_nothing(size, background):
    from brkraw_viewer.core import colorbar_png

    picture = colorbar_png.render(SIGNED, *size, numbers=True, background=background, ink="#000000")
    assert picture.size == size and picture.mode == ("RGBA" if background is None else "RGB")
    found = colorbar_png.layout(SIGNED, *size)
    texts = [label[1] for label in found.labels]
    assert "-10" in texts and "10" in texts
    for _along, text, x, y, _left, _top in found.labels:
        left, top, right, bottom = found.font.getbbox(text)
        assert x >= 0 and y >= 0 and x + right - left <= size[0] and y + bottom - top <= size[1], text


def test_picture_sizes_and_names():
    from brkraw_viewer.core import colorbar_png

    with pytest.raises(colorbar_png.NumbersNeedRoom):
        colorbar_png.layout(SIGNED, 16, 400)
    with pytest.raises(colorbar_png.NumbersNeedRoom):
        colorbar_png.layout(SIGNED, 400, 12)
    assert colorbar_png.parse_size(" 8 ", "Width") == 8 and colorbar_png.parse_size("10000", "Width") == 10000
    assert colorbar_png.file_name("T2 map / echo") == "T2_map_echo_colorbar.png"
    assert colorbar_png.file_name("///") == "colorbar.png"
