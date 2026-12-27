"""The two cards at the lower left in a real Tk window: the labels under the crosshair and the image's pairs.

Same set-up as tests/test_paint_tool_gui.py (a real ``MainWindow`` on a synthetic 4D phantom, identity
affine). Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb, docs/dev/gui.md).
"""

from __future__ import annotations

from tkinter import font as tkfont

import nibabel as nib
import numpy as np
import pytest

from brkraw_viewer.app.bootstrap import MIN_HEIGHT, MIN_WIDTH
from brkraw_viewer.ui.main.status_panel import WARN_COLOR, StatusPanel
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

AT = (3, 4, 2)
DASH = "\u2013"


def _label(gui, name, value=0, at=AT, index_name=None, editable=False):
    """A label layer named ``name`` with ``value`` at the voxel ``at``."""
    grid = gui.ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    if value:
        data[at] = value
    lid = gui.ctrl._add_array_layer(data, grid.affine, name=name, kind="label", editable=editable)
    if index_name is not None:
        gui.ctrl.set_label_name(lid, value, index_name)
    return lid


def _draw(gui):
    gui.ctrl._render_viewer_views()
    for _ in range(3):
        gui.root.update()


def _go(gui, at=AT):
    gui.ctrl.on_viewer_jump(*at)
    for _ in range(3):
        gui.root.update()


def _card(gui):
    return gui.win.sidebar.crosshair_card


def _row(card, lid):
    return next(r for r in card.rows if r["id"] == lid)


def _shown(card, lid, part):
    return card.body.itemcget(card.items_of(lid)[part], "text")


def test_without_a_label_layer_the_card_is_the_head_line_with_the_voxel_numbers(gui):
    _go(gui)
    card = _card(gui)
    assert card.winfo_ismapped() and card.head.winfo_ismapped()
    assert card.rows == [] and not card.body.winfo_ismapped() and not card.bar.winfo_ismapped()
    assert card.place_text == "3, 4, 2"
    assert gui.win.sidebar.status_panel.value_of("Crosshair") is None
    gui.ctrl.on_viewer_crosshair_toggle(False)
    gui.root.update()
    assert card.place_text == "3, 4, 2 (off)"
    gui.ctrl.on_viewer_crosshair_toggle(True)
    gui.ctrl.set_position_mode("zero")
    gui.root.update()
    assert card.place_text.endswith(" mm")


@pytest.mark.parametrize("count", [1, 4, 12])
def test_every_visible_label_layer_has_a_row_in_the_order_of_the_list(gui, count):
    ids = [_label(gui, f"layer {k}", value=k + 1) for k in range(count)]
    _draw(gui)
    _go(gui)
    card = _card(gui)
    assert [r["id"] for r in card.rows] == ids[::-1]
    assert [r["number"] for r in card.rows] == [str(k) for k in range(count, 0, -1)]
    assert int(card.body.cget("height")) == min(count, 4) * card.row_height
    assert bool(card.bar.winfo_ismapped()) == (count > 4)
    tops = [card.body.coords(card.items_of(r["id"])["back"]) for r in card.rows]
    assert [c[3] - c[1] for c in tops] == [card.row_height] * count
    for part in ("square", "number", "name", "layer"):
        assert len({card.body.coords(card.items_of(r["id"])[part])[0] for r in card.rows}) == 1, part
    assert gui.win.sidebar.tree.winfo_height() >= 3 * card.line
    assert gui.win.sidebar.status_panel.winfo_ismapped()


def _assert_cards_whole(gui, panel):
    """Both cards of ``panel`` at their asked height, inside the window; the list keeps its 6 lines."""
    root = gui.root
    end = min(w.winfo_rooty() + w.winfo_height() for w in (panel, gui.win._paned, root))  # nothing below shows
    card, status = panel.crosshair_card, panel.status_panel
    for part in (card, card.head, card.body, status, status.canvas):
        sizes = (part.winfo_height(), part.winfo_reqheight(), part.winfo_rooty() + part.winfo_height(), end)
        assert part.winfo_ismapped() and sizes[0] >= sizes[1] and sizes[2] <= sizes[3], (str(part), sizes)
    listed = panel.grid_slaves(row=0)[0]
    assert listed.winfo_height() >= 6 * card.line, (listed.winfo_height(), card.line)


def test_both_cards_are_whole_at_the_smallest_window_size(gui, tmp_path):
    _label(gui, "atlas", value=1)
    _draw(gui)
    _go(gui)
    width, height = gui.root.minsize()[0], MIN_HEIGHT  # the height as the program sets it, not the test screen's
    assert width >= MIN_WIDTH
    gui.root.geometry(f"{width}x{height}")
    assert gui.pump(lambda: (gui.root.winfo_width(), gui.root.winfo_height()) == (width, height))
    _draw(gui)
    _assert_cards_whole(gui, gui.win.sidebar)

    data = np.zeros((10, 10, 6), np.uint8)
    data[AT] = 8
    nib.save(nib.Nifti1Image(data.astype(np.float32), np.eye(4)), str(tmp_path / "image.nii"))
    nib.save(nib.Nifti1Image(data, np.eye(4)), str(tmp_path / "mask.nii"))
    gui.ctrl.open_nifti_file(tmp_path / "image.nii")
    gui.ctrl.nifti_show(tmp_path / "image.nii")  # a scan is shown: "Show as image"
    gui.root.update()
    gui.ctrl.add_nifti_label_layer(tmp_path / "mask.nii")
    _draw(gui)
    _go(gui)
    assert (gui.root.winfo_width(), gui.root.winfo_height()) == (width, height)
    _assert_cards_whole(gui, gui.win.nifti_nav)


def test_five_layers_scroll_inside_the_card_and_the_head_stays(gui):
    for k in range(5):
        _label(gui, f"layer {k}", value=1)
    _draw(gui)
    card = _card(gui)
    head_y = card.head.winfo_rooty()
    assert card.body.yview()[0] == 0.0 and card.body.yview()[1] == pytest.approx(0.8)
    card.body.event_generate("<Button-5>")
    gui.root.update()
    assert card.body.yview()[1] == pytest.approx(1.0) and card.head.winfo_rooty() == head_y


def test_hidden_and_removed_layers_have_no_row_and_outside_is_a_dash(gui):
    a = _label(gui, "a", value=2)
    b = _label(gui, "b")
    _draw(gui)
    _go(gui)
    card = _card(gui)
    assert _row(card, b) == {"id": b, "number": "", "name": "no label here", "color": None, "layer": "b",
                             "selected": _row(card, b)["selected"]}
    assert _shown(card, b, "number") == DASH
    assert card.body.itemcget(card.items_of(b)["square"], "state") == "hidden"
    gui.ctrl.on_viewer_layer_visible(a, False)
    gui.root.update()
    assert [r["id"] for r in card.rows] == [b]
    gui.ctrl.on_viewer_layer_visible(a, True)
    gui.ctrl._remove_layer(b)
    gui.root.update()
    assert [r["id"] for r in card.rows] == [a]


def test_name_and_color_follow_the_label_table_and_the_rows_stay(gui):
    lid = _label(gui, "atlas", value=3)
    _draw(gui)
    _go(gui)
    card = _card(gui)
    assert _row(card, lid)["name"] == "label 3"
    items = card.items_of(lid)
    gui.ctrl.set_label_name(lid, 3, "Fr3/S1FL")
    gui.root.update()
    assert _shown(card, lid, "name") == "Fr3/S1FL"
    gui.ctrl.set_label_color(lid, 3, (10, 20, 30))
    gui.root.update()
    assert card.body.itemcget(items["square"], "fill") == "#0a141e"
    _go(gui, (1, 1, 1))
    assert _row(card, lid)["name"] == "no label here" and card.items_of(lid) == items


def test_one_calculation_per_move_and_the_number_is_the_value_column(gui, monkeypatch):
    lid = _label(gui, "atlas", value=5)
    _draw(gui)
    calls = []
    real = gui.ctrl._layer_values
    monkeypatch.setattr(gui.ctrl, "_layer_values", lambda: calls.append(1) or real())
    _go(gui)
    assert len(calls) == 1
    assert gui.layers.tree.set(lid, "value").split()[0] == _row(_card(gui), lid)["number"] == "5"


def test_the_number_follows_a_registration_transform(gui):
    lid = _label(gui, "moved", value=4)
    _draw(gui)
    _go(gui, (AT[0] + 2, AT[1], AT[2]))
    card = _card(gui)
    assert _row(card, lid)["number"] == ""
    shift = np.eye(4)
    shift[0, 3] = 2.0
    gui.ctrl.viewer_api.registration.set_transform(lid, shift)
    gui.root.update()
    assert _row(card, lid)["number"] == "4"


def test_over_an_underlay_the_number_is_that_of_the_value_column(gui, tmp_path):
    nib.save(nib.Nifti1Image(np.ones((40, 40, 8), np.float32), np.eye(4)), str(tmp_path / "u.nii.gz"))
    gui.ctrl.set_underlay_file(tmp_path / "u.nii.gz")  # reads the scan in subject_ras: older layers are dropped
    assert gui.pump(lambda: gui.ctrl._ul_active())
    lid = _label(gui, "atlas", value=6)
    _draw(gui)
    gui.ctrl.set_crosshair_data(*AT)
    gui.root.update()
    assert _row(_card(gui), lid)["number"] == "6"
    assert gui.layers.tree.set(lid, "value").split()[0] == "6"


def test_the_nifti_view_has_the_card_and_the_file_name(gui, tmp_path):
    data = np.zeros((10, 10, 6), np.uint8)
    data[AT] = 8
    nib.save(nib.Nifti1Image(data.astype(np.float32), np.eye(4)), str(tmp_path / "image.nii"))
    nib.save(nib.Nifti1Image(data, np.eye(4)), str(tmp_path / "mask.nii"))
    gui.ctrl.open_nifti_file(tmp_path / "image.nii")
    gui.ctrl.nifti_show(tmp_path / "image.nii")  # a scan is shown: "Show as image"
    gui.root.update()
    lid = gui.ctrl.add_nifti_label_layer(tmp_path / "mask.nii")
    _draw(gui)
    _go(gui)
    nav = gui.win.nifti_nav
    assert nav.crosshair_card.winfo_ismapped() and _row(nav.crosshair_card, lid)["number"] == "8"
    assert nav.crosshair_card.place_text == "3, 4, 2"
    assert nav.status_panel.value_of("Image") == "image.nii"
    assert nav.status_panel.value_of("Voxel") == "1 mm"
    assert nav.status_panel.tooltip_of("Space").startswith("Affine: ")


def test_the_marked_row_is_the_labels_tab_layer_and_a_click_selects(gui):
    a = _label(gui, "a", value=1, editable=True)
    b = _label(gui, "b", value=2, editable=True)
    _draw(gui)
    card = _card(gui)

    def marked():
        return [r["id"] for r in card.rows if card.body.itemcget(card.items_of(r["id"])["mark"], "state") == "normal"]

    gui.ctrl.select_layer(a)
    gui.root.update()
    assert marked() == [a]
    card.body.event_generate("<ButtonPress-1>", x=30, y=card.row_height // 2)  # the top row: b
    gui.root.update()
    assert gui.layers.selected_layer == b and marked() == [b]
    gui.ctrl.on_viewer_layer_visible(a, False)
    gui.root.update()
    assert marked() == []  # a single row is never marked


def test_long_names_are_cut_each_line_by_itself_and_whole_in_the_tooltip(gui):
    long_label = "primary somatosensory cortex forelimb"
    lid = _label(gui, "a layer with a very long name " * 3, value=1, index_name=long_label)
    _draw(gui)
    _go(gui)
    card = _card(gui)
    name, layer = _shown(card, lid, "name"), _shown(card, lid, "layer")
    assert layer.endswith("...")
    assert len(name) >= 20 or name == long_label
    assert long_label in card._row_tip(5, card.row_height // 2)
    boxes = [card.body.bbox(card.items_of(lid)[part]) for part in ("name", "layer")]
    assert boxes[1][3] <= boxes[0][1] + 2 and max(b[2] for b in boxes) <= card.body.winfo_width()


def test_large_fonts_cut_nothing_in_height(gui):
    tkfont.Font(root=gui.root, name="TkDefaultFont", exists=True).configure(size=18)
    lid = _label(gui, "atlas", value=1)
    _draw(gui)
    _go(gui)
    card = _card(gui)
    back = card.body.coords(card.items_of(lid)["back"])
    for part in ("number", "name", "layer"):
        box = card.body.bbox(card.items_of(lid)[part])
        assert back[1] <= box[1] and box[3] <= back[3], part
    for canvas in (card.head, gui.win.sidebar.status_panel.canvas):
        texts = [i for i in canvas.find_all() if canvas.type(i) == "text"]
        assert max(canvas.bbox(i)[3] for i in texts) <= int(canvas.cget("height"))


def test_image_card_pairs_of_a_scan(gui):
    _draw(gui)
    panel = gui.win.sidebar.status_panel
    names = [r[0] for r in panel.rows]
    assert names[:7] == ["Image", "Matrix", "Frames", "Voxel", "TR", "Space", "Zoom"]
    assert set(names[7:]) <= {"RGB"}  # the phantom has three frames
    assert panel.value_of("Image") == "1" and panel.value_of("Voxel") == "1 mm"
    assert panel.value_of("Matrix") == "32 x 28 x 6" and panel.value_of("Frames") == "3"


def test_image_card_columns_and_warning_line(tk_roots):
    root = tk_roots()
    root.deiconify()
    root.geometry("520x500")
    panel = StatusPanel(root)
    panel.pack(fill="x")
    rows = [("Image", "11  rat_EPI_isotropic"), ("Matrix", "72 x 72 x 32"), ("Frames", "900"),
            ("Voxel", "0.4 mm"), ("TR", "2000 ms"), ("Space", "Subject RAS"), ("Zoom", "1.00x")]
    panel.set_rows(rows)
    root.update()

    def at(name, part):
        return panel.canvas.coords(panel.items_of(name)[part])

    assert panel.columns_shown == 2
    assert at("Matrix", 1)[0] == at("Voxel", 1)[0] == at("Space", 1)[0]
    assert at("Frames", 1)[0] == at("TR", 1)[0] == at("Zoom", 1)[0] > at("Matrix", 1)[0]
    assert at("Matrix", 0)[1] == at("Frames", 0)[1]
    rows[2] = ("Frames", "5 of 10 (lost 5)", True)
    panel.set_rows(rows)
    root.update()
    assert panel.canvas.itemcget(panel.items_of("Frames")[1], "fill") == WARN_COLOR
    assert at("Frames", 0)[0] == at("Matrix", 0)[0] and at("Frames", 0)[1] > at("Zoom", 0)[1]
    root.geometry("200x500")
    root.update()
    assert panel.columns_shown == 1 and at("Voxel", 0)[0] == at("Matrix", 0)[0]
    texts = [i for i in panel.canvas.find_all() if panel.canvas.type(i) == "text"]
    assert max(panel.canvas.bbox(i)[2] for i in texts) <= panel.canvas.winfo_width()
