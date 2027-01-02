"""GUI test of the "Layers" box of the Viewer tab in a real Tk window.

Same set-up as tests/test_paint_tool_gui.py (a real ``MainWindow``, a synthetic 4D phantom loaded
through the faked worker). Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb,
docs/dev/gui.md).

- the box sits in the side panel, last section below Control;
- the list shows the layers in draw order, the base layer last and marked "(base)";
- selecting an editable label or the scan enables Drawing, an image overlay disables it;
- New label layer adds a layer and selects it;
- Up and Down change the order of the layer stack and are disabled for the base and at the ends;
- Delete removes a layer (the unsaved-labels question is patched) and never the base;
- colormap and display range apply to an image layer; invalid ranges change nothing;
- the list follows the Python layers API and the visibility toggle.
"""

from __future__ import annotations

import re
from tkinter import ttk

import numpy as np
import pytest

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from brkraw_viewer.core.colormaps import ALL_CMAPS
from brkraw_viewer.ui.windows import unsaved_labels
from test_paint_tool_gui import _click_layer_name, _new_layer, _show_fine_underlay, gui  # noqa: F401


def _walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from _walk(child)


def _frame_by_text(root, text):
    found = [w for w in _walk(root) if isinstance(w, ttk.LabelFrame) and str(w.cget("text")) == text]
    assert len(found) == 1, f"LabelFrame {text!r}: found {len(found)}"
    return found[0]


def _state(widget) -> str:
    return str(widget.cget("state"))


def _select(gui, layer_id):
    gui.layers.tree.selection_set(layer_id)
    gui.root.update()
    assert gui.layers.selected_layer == layer_id


def _add_image(gui, name="img"):
    grid = gui.ctrl._display_grid()
    data = np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape)
    lid = gui.ctrl._add_array_layer(data, grid.affine, name=name)
    gui.root.update()
    return lid


def _add_label(gui, name="lab"):
    grid = gui.ctrl._display_grid()
    lid = gui.ctrl._add_array_layer(np.zeros(grid.shape, np.uint8), grid.affine, name=name, kind="label")
    gui.root.update()
    return lid


def _shows_auto(box, window) -> bool:
    """Min and Max hold the automatic range ``window``, in gray."""
    texts = (box.min_var.get(), box.max_var.get()) == (f"{window[0]:g}", f"{window[1]:g}")
    return texts and all(str(e.cget("foreground")) == "#767676" for e in (box.min_entry, box.max_entry))


def _auto_window(gui, layer_id):
    return gui.ctrl.viewer_style_info(layer_id)["used"]


def _listed(gui):
    return list(gui.layers.tree.get_children())


def _img(tree, iid):
    return str(tree.item(iid, "image")[0]) if tree.item(iid, "image") else ""


def test_no_unicode_checkbox_glyphs_in_module():
    import brkraw_viewer.ui.tabs.viewer.layers_box as mod

    src = open(mod.__file__, encoding="utf-8").read()
    assert "\u2610" not in src and "\u2611" not in src


def test_box_sits_below_control(gui):
    gui.root.geometry("1400x1200")  # large enough that no section is scrolled under the pinned Layers frame
    gui.root.update()
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    top = tab.top
    sections = top.sections
    box = top.layers_box
    assert "Layers" not in sections  # Layers is pinned below the scrolling sections, not foldable
    assert box is gui.layers and box.master is top.layers_frame
    assert box.winfo_ismapped()
    control = sections["Control"]
    assert control.winfo_rooty() < top.layers_frame.winfo_rooty()  # Layers sits below the last section


def test_list_order_and_base_marking(gui):
    ctrl = gui.ctrl
    base_id = ctrl._layers.ids()[0]
    assert _listed(gui) == [base_id]
    first = _add_image(gui, "first")
    second = _add_label(gui, "second")
    assert ctrl._layers.ids() == [base_id, first, second]
    assert _listed(gui) == [second, first, base_id]  # the layer drawn last is on top
    tree = gui.layers.tree
    assert str(tree.set(base_id, "name")).endswith("(base)")
    assert "(base)" not in str(tree.set(first, "name")) and str(tree.set(first, "name")) == "first"
    assert str(tree.set(first, "kind")) == "image" and str(tree.set(second, "kind")) == "label"
    assert _img(tree, first) == str(gui.layers.img_on)


def test_visibility_toggle_sets_visible(gui):
    ctrl = gui.ctrl
    lid = _add_image(gui)
    assert ctrl._layers.get(lid).visible
    gui.layers.toggle_visible(lid)
    gui.root.update()
    assert not ctrl._layers.get(lid).visible
    assert _img(gui.layers.tree, lid) == str(gui.layers.img_off)
    gui.layers.toggle_visible(lid)
    gui.root.update()
    assert ctrl._layers.get(lid).visible and _img(gui.layers.tree, lid) == str(gui.layers.img_on)


def test_selecting_a_label_layer_enables_drawing_and_an_image_layer_disables_it(gui):
    ctrl = gui.ctrl
    img = _add_image(gui)
    lab, _data = _new_layer(gui)
    assert gui.layers.selected_layer == lab and ctrl._selected_layer_id == lab
    assert gui.radio_state("paint") == "normal"
    gui.mode("paint")
    assert gui.paint.active
    _select(gui, img)
    assert ctrl._selected_layer_id is None
    assert gui.radio_state("paint") == "disabled" and not gui.paint.active
    assert str(gui.paint.color_button.cget("state")) == "disabled"
    _select(gui, lab)
    assert ctrl._selected_layer_id == lab and gui.radio_state("paint") == "normal"
    assert str(gui.paint.color_button.cget("state")) == "normal"
    base_id = ctrl._layers.ids()[0]
    _select(gui, base_id)
    assert ctrl._selected_layer_id is None and gui.radio_state("paint") == "normal"


def test_clicking_the_scan_name_twice_after_selecting_an_underlay_label_starts_fresh(gui):
    ctrl = gui.ctrl
    _show_fine_underlay(gui)
    gui.paint.brush_var.set(1)
    ctrl.on_viewer_paint_draw_on(UNDERLAY_ROW_ID)
    gui.mode("paint")
    first = ctrl.viewer_selected_layer()
    gui.press(12, 14)
    gui.release(12, 14)
    _click_layer_name(gui, "base")
    gui.mode("paint")
    second = ctrl.viewer_selected_layer()
    gui.press(8, 10)
    gui.release(8, 10)
    assert first != second and ctrl._paint_last == second

    gui.mode("off")
    _click_layer_name(gui, first)
    assert ctrl.viewer_selected_layer() == first
    _click_layer_name(gui, "base")
    _click_layer_name(gui, "base")
    gui.mode("paint")
    gui.press(16, 20)
    gui.release(16, 20)
    fresh = ctrl.viewer_selected_layer()
    assert fresh not in (first, second)
    assert ctrl.viewer_paint_state()["draw_on"] == "base"
    assert ctrl._layer_data[fresh].shape == ctrl._layer_data[second].shape
    assert all(ctrl._layer_data[lid].sum() == 1 for lid in (first, second, fresh))


def test_clearing_the_layer_selection_during_brush_resumes_the_last_stroke(gui):
    lid, data = _new_layer(gui)
    gui.mode("paint")
    gui.paint.brush_var.set(1)
    gui.press(8, 10)
    gui.release(8, 10)
    assert data.sum() == 1
    ids = gui.ctrl._layers.ids()
    gui.layers.tree.selection_remove(lid)
    gui.root.update()  # let Brush leave after the selection event
    assert gui.ctrl.viewer_selected_layer() is None and not gui.paint.active
    gui.mode("paint")
    assert gui.paint.active and gui.ctrl.viewer_selected_layer() == lid
    assert gui.ctrl._layers.ids() == ids


def test_a_label_layer_without_editing_does_not_enable_drawing(gui):
    lab = _add_label(gui)
    _select(gui, lab)
    assert gui.ctrl._selected_layer_id is None and gui.radio_state("paint") == "disabled"


def test_new_label_layer_adds_and_selects(gui):
    ctrl = gui.ctrl
    before = list(ctrl._layers.ids())
    assert str(gui.layers.new_button.cget("state")) == "normal"
    gui.layers.build_add_menu().invoke(0)
    gui.root.update()
    added = [i for i in ctrl._layers.ids() if i not in before]
    assert len(added) == 1
    lid = added[0]
    assert ctrl._layers.get(lid).kind == "label" and ctrl._layers.get(lid).editable
    assert _listed(gui)[0] == lid and gui.layers.selected_layer == lid
    assert gui.layers.tree.selection() == (lid,)
    assert gui.radio_state("paint") == "normal"
    gui.layers.build_add_menu().invoke(0)
    gui.root.update()
    assert len(ctrl._layers.ids()) == len(before) + 2
    assert gui.layers.selected_layer == ctrl._selected_layer_id != lid


def test_up_and_down_change_the_order(gui):
    ctrl = gui.ctrl
    base_id = ctrl._layers.ids()[0]
    a, b, c = _add_image(gui, "a"), _add_image(gui, "b"), _add_image(gui, "c")
    assert ctrl._layers.ids() == [base_id, a, b, c]
    _select(gui, base_id)
    assert _state(gui.layers.up_button) == _state(gui.layers.down_button) == "disabled"
    _select(gui, c)  # the top row: Up is disabled
    assert _state(gui.layers.up_button) == "disabled" and _state(gui.layers.down_button) == "normal"
    gui.layers.down_button.invoke()
    gui.root.update()
    assert ctrl._layers.ids() == [base_id, a, c, b]
    assert _listed(gui) == [b, c, a, base_id] and gui.layers.selected_layer == c
    assert _state(gui.layers.up_button) == "normal" and _state(gui.layers.down_button) == "normal"
    gui.layers.down_button.invoke()
    gui.root.update()
    assert ctrl._layers.ids() == [base_id, c, a, b]
    assert _state(gui.layers.down_button) == "disabled"  # next to the base
    assert _state(gui.layers.up_button) == "normal"
    gui.layers.up_button.invoke()
    gui.layers.up_button.invoke()
    gui.root.update()
    assert ctrl._layers.ids() == [base_id, a, b, c]
    assert _state(gui.layers.up_button) == "disabled"
    assert ctrl.on_viewer_layer_move(c, "up") is False  # past the end: nothing happens
    assert ctrl._layers.ids() == [base_id, a, b, c]
    with pytest.raises(ValueError, match="direction: got 'left', expected one of"):
        ctrl.on_viewer_layer_move(c, "left")


def test_delete_removes_a_layer_and_asks_about_unsaved_edits(gui, monkeypatch):
    ctrl = gui.ctrl
    base_id = ctrl._layers.ids()[0]
    img = _add_image(gui)
    _select(gui, base_id)
    assert _state(gui.layers.delete_button) == "disabled"
    with pytest.raises(ValueError, match="expected a non-base layer"):
        ctrl.on_viewer_layer_delete(base_id)
    _select(gui, img)
    assert _state(gui.layers.delete_button) == "normal"
    gui.layers.delete_button.invoke()
    gui.root.update()
    assert img not in ctrl._layers.ids() and _listed(gui) == [base_id]
    assert gui.layers.selected_layer is None
    assert _state(gui.layers.delete_button) == "disabled"

    asked = []

    def ask(parent, names):
        asked.append(list(names))
        return answer[0]

    answer = ["cancel"]
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", ask)
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    gui.stroke((5, 4), (5, 8))
    assert data.any() and lid in ctrl._layer_dirty
    gui.layers.delete_button.invoke()
    gui.root.update()
    assert len(asked) == 1 and lid in ctrl._layers.ids() and lid in _listed(gui)  # kept on Cancel
    answer[0] = "discard"
    gui.layers.delete_button.invoke()
    gui.root.update()
    assert len(asked) == 2 and lid not in ctrl._layers.ids() and _listed(gui) == [base_id]
    assert ctrl.viewer_paint_state()["enabled"] is False


def test_colormap_and_range_apply_to_an_image_layer(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui)
    lab = _add_label(gui)
    base_id = ctrl._layers.ids()[0]
    _select(gui, base_id)  # the base scan takes the same controls (spec F)
    assert _state(box.cmap_combo) == "readonly" and _state(box.min_entry) == "normal"
    _select(gui, lab)  # a label layer follows its index table: source text, no combo, no range
    assert not box.cmap_combo.grid_info() and not box.range_frame.grid_info()
    assert box.source_var.get() == "Label table"
    _select(gui, img)
    assert _state(box.cmap_combo) == "readonly"
    assert _state(box.min_entry) == "normal" and _state(box.max_entry) == "normal"
    assert tuple(box.cmap_combo.cget("values")) == ALL_CMAPS
    assert box.cmap_var.get() == "gray" and _shows_auto(box, _auto_window(gui, img))

    box.cmap_var.set("hot")
    box.min_var.set("10")
    box.max_var.set("50.5")
    box.apply_style()
    gui.root.update()
    layer = ctrl._layers.get(img)
    assert layer.cmap == "hot" and layer.window == (10.0, 50.5)
    assert box.error_var.get() == "" and box.min_var.get() == "10" and box.max_var.get() == "50.5"
    assert ctrl._layer_window(layer, 0, np.zeros((2, 2, 2))) == (10.0, 50.5)

    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Control"].set_expanded(True)  # entries must be mapped
    gui.root.update()
    box.cmap_var.set("blue")  # Enter in an entry applies, too
    gui.root.focus_force()
    box.min_entry.focus_force()
    gui.root.update()
    box.min_entry.event_generate("<Return>")
    gui.root.update()
    assert ctrl._layers.get(img).cmap == "blue" and ctrl._layers.get(img).window == (10.0, 50.5)

    box.min_var.set("")  # empty Min and Max restore the automatic window
    box.max_var.set("")
    box.apply_style()
    gui.root.update()
    assert ctrl._layers.get(img).window is None and ctrl._layers.get(img).cmap == "blue"

    _select(gui, lab)  # the row shows its own values when it is selected again
    _select(gui, img)
    assert box.cmap_var.get() == "blue" and _shows_auto(box, _auto_window(gui, img))


def test_invalid_ranges_change_nothing_and_show_an_error(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui)
    _select(gui, img)
    box.cmap_var.set("hot")
    box.min_var.set("3")
    box.max_var.set("9")
    box.apply_style()
    gui.root.update()
    before = (ctrl._layers.get(img).cmap, ctrl._layers.get(img).window)
    assert before == ("hot", (3.0, 9.0))
    for lo, hi in (("9", "3"), ("5", "5"), ("a", "7"), ("1", ""), ("", "4"), ("nan", "2"), ("0", "inf")):
        box.cmap_var.set("red")
        box.min_var.set(lo)
        box.max_var.set(hi)
        box.apply_style()
        gui.root.update()
        assert (ctrl._layers.get(img).cmap, ctrl._layers.get(img).window) == before, (lo, hi)
        assert box.error_var.get() != "", (lo, hi)
    box.cmap_var.set("hot")
    box.min_var.set("1")
    box.max_var.set("2")
    box.apply_style()
    gui.root.update()
    assert box.error_var.get() == "" and ctrl._layers.get(img).window == (1.0, 2.0)
    with pytest.raises(ValueError, match="cmap: got 'nope', expected one of"):
        ctrl.on_viewer_layer_style(img, "nope", None)
    with pytest.raises(ValueError, match="window: got .* expected finite"):
        ctrl.on_viewer_layer_style(img, "gray", (2, 1))
    lab = _add_label(gui)
    with pytest.raises(ValueError, match="expected a non-base image layer"):
        ctrl.on_viewer_layer_style(lab, "gray", None)
    assert ctrl._layers.get(img).window == (1.0, 2.0)


def test_the_list_follows_the_layers_api(gui):
    ctrl = gui.ctrl
    api = ctrl.layers_api
    base_id = ctrl._layers.ids()[0]
    grid = ctrl._display_grid()
    data = np.ones(grid.shape, np.float32)
    lid = api.add_overlay(data, grid.affine, name="from api")
    gui.root.update()
    assert _listed(gui) == [lid, base_id]
    assert str(gui.layers.tree.set(lid, "name")) == "from api"
    api.set_overlay(lid, visible=False, name="renamed")
    gui.root.update()
    assert _img(gui.layers.tree, lid) == str(gui.layers.img_off) and str(gui.layers.tree.set(lid, "name")) == "renamed"
    _select(gui, lid)
    api.set_overlay(lid, cmap="green", window=(0.0, 4.0))
    gui.root.update()
    assert gui.layers.cmap_var.get() == "green" and gui.layers.min_var.get() == "0" and gui.layers.max_var.get() == "4"
    api.remove_overlay(lid)
    gui.root.update()
    assert _listed(gui) == [base_id] and gui.layers.selected_layer is None


# ----- compact box (0.5.0b8) -----


def test_icon_buttons_share_one_row_with_tooltips(gui):
    box = gui.layers
    gui.root.update()
    buttons = (box.new_button, box.up_button, box.down_button, box.delete_button)
    assert len({int(b.grid_info()["row"]) for b in buttons}) == 1
    assert len({b.winfo_y() for b in buttons}) == 1
    assert all(str(b.cget("compound")) == "image" and str(b.cget("image")) for b in buttons)


def test_tree_style_has_no_indent_and_check_column_fits_the_image(gui):
    tree = gui.layers.tree
    assert str(tree.cget("style")) == "Layers.Treeview"
    assert int(str(ttk.Style(tree).lookup("Layers.Treeview", "indent") or 0)) == 0
    assert int(tree.column("#0", "width")) == 13 + 2 * 4
    lid = _add_image(gui)
    gui.root.update()
    x, y = _elem_x(tree, lid, "image")
    tree.event_generate("<Button-1>", x=x, y=y)
    gui.root.update()
    assert gui.ctrl._layers.get(lid).visible is False


def test_colormap_widgets_live_in_the_control_section(gui):
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    box = gui.layers
    control = top.sections["Control"]
    for w in (box.cmap_combo, box.histogram, box.min_entry, box.max_entry):
        assert str(w).startswith(str(control))
        assert not str(w).startswith(str(box) + ".")
    img = _add_image(gui, "scanimg")
    _select(gui, img)
    assert str(top.layer_style_frame.cget("text")) == "Layer: scanimg"


# ----- per-layer value column, underlay row, opacity label (notes/specs/viewer-layer-readout.md) -----


def _value(gui, iid):
    return str(gui.layers.tree.set(iid, "value"))


def test_value_column_for_image_and_label_layers_at_the_crosshair(gui):
    grid = gui.ctrl._display_grid()
    shape = grid.shape
    data = np.arange(int(np.prod(shape)), dtype=np.float32).reshape(shape) * 1.234567
    lid = gui.ctrl._add_array_layer(data, grid.affine, name="img")
    lab = np.zeros(shape, np.uint8)
    lab[2, 3, 1] = 7
    lab_id = gui.ctrl._add_array_layer(lab, grid.affine, name="lab", kind="label")
    nan = np.full(shape, np.nan, np.float32)
    nan_id = gui.ctrl._add_array_layer(nan, grid.affine, name="nan")
    gui.ctrl._layer_label_names[lab_id] = {7: "cortex"}
    gui.ctrl.set_crosshair_data(2, 3, 1)
    gui.root.update()
    assert str(gui.layers.tree.heading("value", "text")) == "Value"
    assert _value(gui, lid) == f"{float(data[2, 3, 1]):.4g}"
    assert _value(gui, lab_id) == "7 cortex"
    assert _value(gui, nan_id) == ""
    assert _value(gui, "base") != ""
    gui.ctrl.set_crosshair_data(5, 5, 2)  # a voxel of another value: the column follows the crosshair
    gui.root.update()
    assert _value(gui, lid) == f"{float(data[5, 5, 2]):.4g}"
    assert _value(gui, lab_id) == "0"


def test_underlay_row_follows_the_underlay_and_hides_it(gui):
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    under = np.full(grid.shape, 42.0, np.float32)
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(under, grid.affine)
    gui.root.update()
    ids = _listed(gui)
    assert ids[-1] == "__underlay__"
    row = [r for r in ctrl.viewer_layer_rows() if r["id"] == "__underlay__"][0]
    assert row["kind"] == "underlay" and row["name"] == "S2 R1"
    assert not (row["can_up"] or row["can_down"]) and row["can_delete"]
    assert _value(gui, "__underlay__") == "42"
    gui.layers.toggle_visible("__underlay__")
    assert ctrl._ul_visible is False
    gui.layers.toggle_visible("__underlay__")
    assert ctrl._ul_visible is True
    _select(gui, "__underlay__")
    assert gui.layers.delete_button.instate(["!disabled"])
    ctrl.clear_underlay()
    gui.root.update()
    assert "__underlay__" not in _listed(gui)


def test_underlay_has_the_same_opacity_label_as_the_base_row(gui):
    _select(gui, "base")
    assert str(gui.layers.opacity_title.cget("text")) == "Opacity"
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    ctrl._ul_choice = (2, 1)
    ctrl._install_underlay(np.full(grid.shape, 42.0, np.float32), grid.affine)
    gui.root.update()
    _select(gui, "__underlay__")
    assert str(gui.layers.opacity_title.cget("text")) == "Opacity"
    assert "selected row's own image" in gui.layers.opacity_tip.text
    ctrl.clear_underlay()
    gui.root.update()
    assert str(gui.layers.opacity_title.cget("text")) == "Opacity"


def test_box_has_its_own_narrow_column_without_indicator_space(gui):
    import tkinter as tk
    from brkraw_viewer.ui.tabs.viewer import layers_box as lb

    style = ttk.Style(gui.root)
    top = tk.Toplevel(gui.root)
    box = lb.LayersBox(top, callbacks=gui.layers._callbacks)
    tree = box.tree
    assert "name" in tree.cget("columns")
    layout = str(style.layout("Layers.Treeview.Item"))
    assert "indicator" not in layout and "Treeitem.text" not in layout and "Treeitem.image" in layout
    assert lb.check_column_width(box.img_on.width()) == box.img_on.width() + 2 * lb._BOX_PAD
    assert int(tree.column("#0", "width")) == lb.check_column_width(box.img_on.width())
    assert not bool(tree.column("#0", "stretch"))
    tree.insert("", "end", iid="probe", text="", values=("scan (base)", "image", ""), image=box.img_on)
    box.grid(row=0, column=0)
    top.update()
    x, y, w, h = tree.bbox("probe", "#0")
    cy = y + h // 2
    img_xs = [x + dx for dx in range(w) if tree.identify("element", x + dx, cy) == "image"]
    assert img_xs and min(img_xs) - x <= lb._BOX_PAD + 2  # no indicator margin before the box
    assert tree.identify_column(x + 1) == "#0"
    nx, ny, nw, nh = tree.bbox("probe", "name")
    assert nx >= x + w - 1 and str(tree.set("probe", "name")) == "scan (base)"
    top.destroy()


def _elem_x(tree, iid, kind):
    col = "#0" if kind == "image" else "name"
    x, y, w, h = tree.bbox(iid, col)
    return x + w // 2, y + h // 2


def test_click_on_box_toggles_and_click_on_name_only_selects(gui):
    lid = _add_image(gui, "named")
    gui.root.update()
    tree = gui.layers.tree
    before = gui.ctrl._layers.get(lid).visible
    x, y = _elem_x(tree, lid, "text")
    tree.event_generate("<Button-1>", x=x, y=y)
    gui.root.update()
    assert gui.ctrl._layers.get(lid).visible == before
    x, y = _elem_x(tree, lid, "image")
    tree.event_generate("<Button-1>", x=x, y=y)
    gui.root.update()
    assert gui.ctrl._layers.get(lid).visible != before


def test_opacity_scale_is_per_layer_and_in_the_control_section(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui, "img")
    lab = _add_label(gui, "lab")
    base_id = ctrl._layers.ids()[0]
    assert box.opacity_scale in set(_walk(box._style_parent))
    assert box.cmap_combo in set(_walk(box._style_parent))

    _select(gui, base_id)  # the base scan has an opacity too (spec F)
    assert "disabled" not in box.opacity_scale.state()
    ctrl._layers.update(lab, alpha=0.9)
    gui.root.update()

    _select(gui, img)
    assert "disabled" not in box.opacity_scale.state()
    assert box.opacity_text_var.get() == "100 %"
    box.opacity_scale.set(40)
    box._on_opacity_move()
    box._flush_opacity()  # the throttle may defer the redraw
    gui.root.update()
    assert ctrl._layers.get(img).alpha == pytest.approx(0.4)
    assert ctrl._layers.get(lab).alpha == pytest.approx(0.9)
    assert box.opacity_text_var.get() == "40 %"

    _select(gui, lab)  # a label layer shows and accepts its own value
    assert float(box.opacity_var.get()) == pytest.approx(90.0)
    assert box.opacity_text_var.get() == "90 %"
    box.opacity_scale.set(25)
    box._on_opacity_move()
    box._flush_opacity()  # the throttle may defer the redraw
    gui.root.update()
    assert ctrl._layers.get(lab).alpha == pytest.approx(0.25)
    assert ctrl._layers.get(img).alpha == pytest.approx(0.4)

    _select(gui, img)  # switching back shows the layer's own value
    assert float(box.opacity_var.get()) == pytest.approx(40.0)
    assert ctrl.state.viewer.style.alpha == 1.0
    _select(gui, base_id)
    box.opacity_scale.set(10)
    box._on_opacity_move()
    box._flush_opacity()
    gui.root.update()
    assert ctrl.state.viewer.style.alpha == pytest.approx(0.1)


def _click_check(gui, iid):
    tree = gui.layers.tree
    tree.update()
    x, y = _elem_x(tree, iid, "image")
    tree.event_generate("<Button-1>", x=x, y=y)
    gui.root.update()


def test_base_row_check_box_is_disabled_and_a_click_does_nothing(gui, monkeypatch):
    box = gui.layers
    base = [r["id"] for r in box._rows if r["base"]][0]
    assert _img(box.tree, base) == str(box.img_base)
    calls = []
    monkeypatch.setattr(box, "toggle_visible", lambda lid: calls.append(lid))
    _click_check(gui, base)
    assert calls == []
    assert gui.ctrl._layers.get(base).visible
    assert _img(box.tree, base) == str(box.img_base)


def test_non_base_row_still_toggles_on_check_click(gui):
    lid = _add_image(gui)
    _click_check(gui, lid)
    assert not gui.ctrl._layers.get(lid).visible
    assert _img(gui.layers.tree, lid) == str(gui.layers.img_off)


# ----- spec F: full-width layout, changes apply at once, histogram range, presets, label source -----

def test_changes_apply_at_once_without_an_apply_button(gui):
    from types import SimpleNamespace

    ctrl, box = gui.ctrl, gui.layers
    assert not hasattr(box, "apply_button")
    img = _add_image(gui)
    _select(gui, img)
    box.cmap_var.set("viridis")  # a selection applies
    box.cmap_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert ctrl._layers.get(img).cmap == "viridis"
    assert box.colormap_card.preview.spec["cmap"] == "viridis"  # the preview strip follows
    gui.win.tabs.get_tab("Viewer")._tab_instance.top.sections["Control"].set_expanded(True)  # entries must be mapped
    gui.root.update()
    box.min_var.set("4")  # Enter applies
    box.max_var.set("30")
    gui.root.focus_force()
    box.min_entry.focus_force()
    gui.root.update()
    box.min_entry.event_generate("<Return>")
    gui.root.update()
    assert ctrl._layers.get(img).window == (4.0, 30.0)
    hist = box.histogram  # a drag applies: the min handle moves to a quarter of the way
    hist.update()
    assert hist.window == (4.0, 30.0)
    lo, hi = hist.span
    x0, x1 = hist.handle_xs()
    target = hist.x_for(15.0)
    hist._on_press(SimpleNamespace(x=x0))
    hist._on_motion(SimpleNamespace(x=(x0 + target) / 2))
    hist._on_release(SimpleNamespace(x=target))
    gui.root.update()
    new_lo, new_hi = ctrl._layers.get(img).window
    assert new_lo == pytest.approx(hist.value_for(target), abs=1e-6) and new_hi == pytest.approx(30.0)
    assert box.min_var.get() == f"{new_lo:g}" and box.max_var.get() == "30"
    hist._on_press(SimpleNamespace(x=hist.handle_xs()[1]))  # the max handle too
    hist._on_release(SimpleNamespace(x=hist.x_for(hi)))
    gui.root.update()
    assert ctrl._layers.get(img).window[1] == pytest.approx(hi, abs=1e-6)


def test_histogram_handles_never_cross_and_are_clamped(gui):
    from types import SimpleNamespace

    from brkraw_viewer.ui.components.range_slider import HistogramRange

    seen = []
    h = HistogramRange(gui.root, on_change=lambda a, b: seen.append((a, b)), width=101)
    try:
        h.set_data(np.log10(1 + np.arange(10.0)), 0.0, 100.0)
        h.set_window(20.0, 60.0)
        h._on_press(SimpleNamespace(x=h.x_for(20.0)))
        h._on_motion(SimpleNamespace(x=h.x_for(90.0)))  # past the max handle: stops just below it
        h._on_release(SimpleNamespace(x=h.x_for(90.0)))
        lo, hi = h.window
        assert lo < hi == 60.0 and lo > 59.0
        h._on_press(SimpleNamespace(x=h.x_for(lo)))
        h._on_release(SimpleNamespace(x=-50))  # off the left end: clamped to the data range
        assert h.window == (0.0, 60.0)
        assert seen and all(a < b for a, b in seen)
    finally:
        h.destroy()


def test_range_presets_and_auto(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui)
    _select(gui, img)
    from brkraw_viewer.core.window import WINDOW_PRESETS

    assert tuple(box.preset_combo.cget("values")) == tuple(WINDOW_PRESETS)
    box.preset_var.set("Full range")
    box.preset_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    data = np.asarray(ctrl._layer_data[img])
    assert ctrl._layers.get(img).window == (float(data.min()), float(data.max()))
    box._on_auto()
    gui.root.update()
    assert ctrl._layers.get(img).window is None and _shows_auto(box, _auto_window(gui, img))
    _select(gui, ctrl._layers.ids()[0])  # the base scan: presets and Auto apply to it too
    box.preset_var.set("Full range")
    box.preset_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert ctrl.state.viewer.style.window is not None
    box._on_auto()
    gui.root.update()
    assert ctrl.state.viewer.style.window is None


def test_base_colormap_from_the_box_is_rendered(gui):
    ctrl, box = gui.ctrl, gui.layers
    base = ctrl._layers.ids()[0]
    _select(gui, base)
    box.cmap_var.set("hot")
    box.cmap_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert ctrl.state.viewer.style.cmap == "hot"
    plane = gui.win.tabs.get_tab("Viewer")._tab_instance.right._xy._last_base
    assert plane is not None and plane.ndim == 3 and plane.shape[2] == 3 and plane.dtype == np.uint8


def test_label_layer_shows_its_source_and_loads_a_table(gui, tmp_path, monkeypatch):
    ctrl, box = gui.ctrl, gui.layers
    lab = _add_label(gui)
    ctrl._layer_data[lab][:] = 0
    ctrl._layer_data[lab][1:3, 1:3, :] = 1
    _select(gui, lab)
    assert box.source_var.get() == "Label table"
    assert box.cmap_source_label.grid_info() and box.lut_button.grid_info()
    assert not box.cmap_combo.grid_info() and not box.range_frame.grid_info()
    f = tmp_path / "t_dseg.tsv"
    f.write_text("index\tname\tcolor\n1\tcortex\t#FF0000\n")
    from tkinter import filedialog

    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(f))
    box.lut_button.invoke()
    gui.root.update()
    assert box.source_var.get() == "Custom (t_dseg.tsv)"
    assert ctrl.label_table(lab)[1]["name"] == "cortex"
    bad = tmp_path / "bad.txt"
    bad.write_text("junk\n")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **kw: str(bad))
    box.import_lut()
    assert box.error_var.get() != "" and box.source_var.get() == "Custom (t_dseg.tsv)"
    img = _add_image(gui)  # an image layer shows the colormap combo again
    _select(gui, img)
    assert box.cmap_combo.grid_info() and box.range_frame.grid_info() and not box.cmap_source_label.grid_info()
    box.cmap_var.set("labels")  # the automatic table: no range
    box.cmap_combo.event_generate("<<ComboboxSelected>>")
    gui.root.update()
    assert ctrl._layers.get(img).cmap == "labels" and not box.range_frame.grid_info()


def test_range_scope_choice_shows_computing_then_the_scan_span(gui):
    grid = gui.ctrl._display_grid()
    data = np.arange(int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape)
    lid = gui.ctrl._add_array_layer(np.stack([data, data + 5000.0], axis=-1), grid.affine, name="4d")
    gui.root.update()
    _select(gui, lid)
    box = gui.layers
    assert box.scope_var.get() == "volume" and str(box.scope_scan.cget("state")) != "disabled"
    held = []
    real, gui.ctrl._view.schedule_poll = gui.ctrl._view.schedule_poll, lambda cb, ms: held.append(cb)
    try:
        box.scope_scan.invoke()
        assert box.histogram.message == "computing..."
        while held:
            held.pop(0)()
    finally:
        gui.ctrl._view.schedule_poll = real
    gui.root.update()
    assert box.histogram.message == "" and box.scope_var.get() == "scan"
    assert box.histogram.span == (0.0, float(data.max()) + 5000.0)
    box._sync_scope({"scope": "volume", "scope_available": False, "scope_note": "needs Full load"})
    assert str(box.scope_scan.cget("state")) == "disabled" and str(box.scope_volume.cget("state")) != "disabled"
    assert box.scope_tip.text.endswith("(needs Full load)")


def test_histogram_bars_keep_their_values_when_the_window_is_wider_than_the_frame(gui):
    grid = gui.ctrl._display_grid()
    first = np.linspace(0.0, 10.0, int(np.prod(grid.shape)), dtype=np.float32).reshape(grid.shape)
    lid = gui.ctrl._add_array_layer(np.stack([first, first * 0.5, first * 0.5], axis=-1), grid.affine, name="frames")
    gui.root.update()
    _select(gui, lid)
    gui.ctrl.layers_api.set_style(lid, window=(0.0, 10.0))
    gui.ctrl._preview = False  # the frame slider moves
    gui.ctrl.on_viewer_frame_change(1)
    gui.layers.refresh()
    gui.root.update()
    hist = gui.layers.histogram
    assert hist.span == (0.0, 10.0) and hist.window == (0.0, 10.0)
    assert (gui.layers.min_var.get(), gui.layers.max_var.get()) == ("0", "10")
    boxes = [hist.coords(i) for i in hist.find_all() if hist.type(i) == "rectangle"]
    right = max(x1 for _x0, y0, x1, y1 in boxes if y1 - y0 > 0)
    width = hist._width()
    assert abs(right - width / 2) <= width / 64 + 2
