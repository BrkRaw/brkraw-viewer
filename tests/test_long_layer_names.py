"""A long layer name widens no panel and is cut where it is shown; a loaded image layer is said to be loaded."""
from __future__ import annotations

from tkinter import font as tkfont
from types import SimpleNamespace

import numpy as np
import pytest

from test_layers_box_gui import _add_image, _add_label, _select
from test_window_fits_gui import sized_gui  # noqa: F401  (fixture: the window at font sizes 9, 10 and 13)

SHORT = "abcde"
LONG = "S9 R1 " + "rat_WholeBrain_Isotropic_TurboRARE_" * 3 + "3D_end_of_name"  # over 120 characters


def _settle(gui):
    for _ in range(8):
        gui.root.update_idletasks()
        gui.root.update()


def _top(gui):
    return gui.win.tabs.get_tab("Viewer")._tab_instance.top


def _open(gui):
    for name in ("Control", "Colormap"):
        _top(gui).sections[name].set_expanded(True)
    _settle(gui)


def _widths(gui):
    top = _top(gui)
    return int(top._inner.winfo_reqwidth()), bool(top._hscroll.winfo_ismapped())


def _cut_in_middle(text, prefix):
    assert text.startswith(prefix) and "..." in text and "of_name" in text, text


@pytest.mark.parametrize("kind", ["image", "label", "base"])
@pytest.mark.parametrize("registration", [False, True])
def test_side_panel_width_does_not_depend_on_the_name(sized_gui, kind, registration):  # noqa: F811
    gui = sized_gui
    _open(gui)
    add = _add_label if kind == "label" else _add_image
    got = []
    for name in (SHORT, LONG):
        if kind == "base":
            lid = gui.ctrl._layers.ids()[0]
            gui.ctrl._layers.update(lid, name=name)
            gui.ctrl._render_viewer_views()
        else:
            lid = add(gui, name)
        if registration:  # the base itself cannot be registered: a second layer of that name is
            gui.ctrl.enter_registration(_add_image(gui, name) if kind == "base" else lid)
        _select(gui, lid)
        _settle(gui)
        got.append(_widths(gui))
        if registration:
            gui.ctrl.cancel_registration()
            _settle(gui)
    assert got[0] == got[1]


@pytest.mark.parametrize("make", [_add_image, _add_label])
def test_layer_titles_are_cut_in_the_middle(sized_gui, make):  # noqa: F811
    gui = sized_gui
    _open(gui)
    _select(gui, make(gui, LONG))
    _settle(gui)
    top, box = _top(gui), gui.layers
    title = box._layer_title
    shown = str(title.label.cget("text"))
    _cut_in_middle(shown, "Layer: ")
    assert str(top.layer_style_frame.cget("text")) == shown
    assert title.label.winfo_reqwidth() <= top.layer_style_frame.winfo_width()
    assert title.tip.text == LONG
    _cut_in_middle(str(box.colormap_layer_label.cget("text")), "Layer: ")
    assert box.colormap_name_tip.text == LONG

    top.set_panel_width(top.panel_width() + 150, save=False)
    _settle(gui)
    assert len(str(title.label.cget("text"))) > len(shown)  # fitted to the new width

    _select(gui, make(gui, SHORT))
    _settle(gui)
    assert str(title.label.cget("text")) == f"Layer: {SHORT}" and title.tip.text == ""


def test_title_is_fitted_again_when_the_font_grows(sized_gui):  # noqa: F811
    gui = sized_gui
    _open(gui)
    _select(gui, _add_image(gui, LONG))
    _settle(gui)
    title = gui.layers._layer_title
    before = str(title.label.cget("text"))
    tkfont.Font(root=gui.root, name="TkDefaultFont", exists=True).configure(size=18)
    _settle(gui)
    assert len(str(title.label.cget("text"))) < len(before)
    assert title.label.winfo_reqwidth() <= _top(gui).layer_style_frame.winfo_width()


def test_label_table_line_is_cut_in_the_middle(sized_gui):  # noqa: F811
    gui = sized_gui
    grid = gui.ctrl._display_grid()
    lid = gui.ctrl._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name=LONG, kind="label",
                                    editable=True)
    gui.root.update()
    _select(gui, lid)
    _top(gui).sections["Segment tool"].set_expanded(True)
    _settle(gui)
    paint = gui.paint
    _cut_in_middle(str(paint.layer_label.cget("text")), "Layer: ")
    assert paint.layer_tip.text == LONG


def test_registration_bar_keeps_the_scan(sized_gui):  # noqa: F811
    gui = sized_gui
    name = LONG * 3
    gui.ctrl.enter_registration(_add_image(gui, name))
    _settle(gui)
    bar = gui.right.registration_bar
    text = str(bar.label.cget("text"))
    # the room may hold only a few characters of the name (font 13): compare with what fits
    assert text.startswith("Registration: ") and text.endswith(" to scan 1"), text
    head, dots, tail = text[len("Registration: "):-len(" to scan 1")].partition("...")
    assert dots and head and tail and name.startswith(head) and name.endswith(tail), text
    assert bar.label_tip.text == f"Registration: {name} to scan 1"
    # a narrower bar by its own padding: the window may already be at its smallest width (font 13)
    bar.grid_configure(padx=(0, 80))
    _settle(gui)
    narrow = str(bar.label.cget("text"))
    # N3: the scan stays whole while a cut name leaves room for it, else the end is cut
    assert len(narrow) < len(text) and narrow.startswith("Registration: "), narrow
    assert narrow.endswith(" to scan 1") or narrow.endswith("..."), narrow
    bar.grid_configure(padx=0)
    _settle(gui)
    assert str(bar.label.cget("text")) == text


def _status(gui):
    return gui.ctrl._view.status_text()


def _load(gui, monkeypatch, *, error=None, between=None):
    """Ask for an image layer of a scan and hand the controller the worker's answer; the layers added."""
    ctrl = gui.ctrl
    asked = []
    grid = ctrl._display_grid()

    def volume(_result, _sid, _rid):
        if error:
            raise ValueError(error)
        return np.ones(grid.shape, np.float32), np.asarray(grid.affine, float), False, grid.shape

    monkeypatch.setattr(ctrl, "underlay_options", lambda: [{"scan_id": 2, "reco_id": 1, "label": "S2 R1"}])
    monkeypatch.setattr(ctrl, "_scan_load_request", lambda job_id, sid, rid: asked.append(job_id))
    monkeypatch.setattr(ctrl, "_worker", SimpleNamespace(submit=lambda _request: None, check_results=lambda: None))
    monkeypatch.setattr(ctrl, "_scan_layer_volume", volume)
    ctrl.add_scan_layer(2, 1)
    assert _status(gui) == "Loading image layer S2 R1..."
    if between:
        ctrl._view.set_status(between)
    count = len(ctrl._layers.ids())
    ctrl._on_scan_layer_result(SimpleNamespace(job_id=asked[0], shm_name=None))
    return len(ctrl._layers.ids()) - count


@pytest.mark.parametrize("error, between, expected", [
    (None, None, "Image layer loaded: S2 R1"),
    (None, "Later message.", "Later message."),
    ("no memory", None, "Image layer failed: no memory"),
])
def test_status_after_an_image_layer(sized_gui, monkeypatch, error, between, expected):  # noqa: F811
    added = _load(sized_gui, monkeypatch, error=error, between=between)
    assert added == (0 if error else 1)
    assert _status(sized_gui).startswith(expected)


def _required(gui):
    right = gui.right
    return [int(w.winfo_reqwidth()) for w in (gui.root, right, right._bar_room, right.timecourse)]


def test_names_under_the_views_widen_no_window(sized_gui, monkeypatch):  # noqa: F811
    """N6a: the bar under the views and the Timecourse panel. A ROI has no name to set (its tab is "ROI<n>")."""
    gui = sized_gui
    grid = gui.ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    data[0, 0, 0] = 1
    lid = gui.ctrl._add_array_layer(data, grid.affine, name="lab", kind="label", editable=True)
    _select(gui, lid)  # plot_labels takes the selected layer
    right = gui.right
    # a render of this 4D scan would take the slider of the extra dimension away again
    monkeypatch.setattr(gui.win, "set_viewer_ranges", lambda **_kw: None)
    got = []
    for name in (SHORT, LONG):
        gui.ctrl.set_label_name(lid, 1, name)
        assert gui.ctrl.plot_labels()  # the Labels tab of the Timecourse panel, with the label's name
        _settle(gui)
        right.set_extra_dims([4], [0])
        gui.win.set_viewer_frame_groups({
            "visible": True, "flatten": False, "label": f"frame 1 = {name} 1, {name} 1", "names": (name,),
            "frame_name": name,
        })
        _settle(gui)
        got.append(_required(gui))
        shown = [
            (str(right._frame_name_label.cget("text")), right._frame_name_tip.text, f"Frame ({name})"),
            (right._fg_label_var.get(), right._fg_tip.text, f"frame 1 = {name} 1, {name} 1"),
        ]
        slider, tip = right._extra_name_labels[0]
        shown.append((str(slider.cget("text")), tip.text, right._extra_label(0)))
        for text, said, whole in shown:
            if name == SHORT:
                assert text == whole and said == "", text
            else:
                assert "..." in text and said == whole, (text, said)
    assert all(long <= short for short, long in zip(*got)), got
