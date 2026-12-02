"""GUI test of the "Layers" box of the Viewer tab in a real Tk window.

Same set-up as tests/test_paint_tool_gui.py (a real ``MainWindow``, a synthetic 4D phantom loaded
through the faked worker). Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb,
docs/dev/gui.md).

- the box sits in the side panel, last section below Control;
- the list shows the layers in draw order, the base layer last and marked "(base)";
- selecting an editable label layer enables Drawing, any other row disables it;
- New label layer adds a layer and selects it;
- Up and Down change the order of the layer stack and are disabled for the base and at the ends;
- Delete removes a layer (the unsaved-edits question is patched) and never the base;
- colormap and display range apply to an image layer; invalid ranges change nothing;
- the list follows the Python layers API and the visibility toggle.
"""

from __future__ import annotations

import re
from tkinter import messagebox, ttk

import numpy as np
import pytest

from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)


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
    assert ctrl._selected_layer_id is None and gui.radio_state("paint") == "disabled"


def test_a_label_layer_without_editing_does_not_enable_drawing(gui):
    lab = _add_label(gui)
    _select(gui, lab)
    assert gui.ctrl._selected_layer_id is None and gui.radio_state("paint") == "disabled"


def test_new_label_layer_adds_and_selects(gui):
    ctrl = gui.ctrl
    before = list(ctrl._layers.ids())
    assert str(gui.layers.new_button.cget("state")) == "normal"
    gui.layers.new_button.invoke()
    gui.root.update()
    added = [i for i in ctrl._layers.ids() if i not in before]
    assert len(added) == 1
    lid = added[0]
    assert ctrl._layers.get(lid).kind == "label" and ctrl._layers.get(lid).editable
    assert _listed(gui)[0] == lid and gui.layers.selected_layer == lid
    assert gui.layers.tree.selection() == (lid,)
    assert gui.radio_state("paint") == "normal"
    gui.layers.new_button.invoke()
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

    def ask(title, message, **kw):
        asked.append((title, message))
        return answer[0]

    answer = [False]
    monkeypatch.setattr(messagebox, "askyesno", ask)
    lid, data = _new_layer(gui)
    gui.paint.brush_var.set(1)
    gui.mode("paint")
    gui.stroke((5, 4), (5, 8))
    assert data.any() and lid in ctrl._layer_dirty
    gui.layers.delete_button.invoke()
    gui.root.update()
    assert len(asked) == 1 and lid in ctrl._layers.ids() and lid in _listed(gui)  # kept on No
    answer[0] = True
    gui.layers.delete_button.invoke()
    gui.root.update()
    assert len(asked) == 2 and lid not in ctrl._layers.ids() and _listed(gui) == [base_id]
    assert ctrl.viewer_paint_state()["enabled"] is False


def test_colormap_and_range_apply_to_an_image_layer(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui)
    lab = _add_label(gui)
    base_id = ctrl._layers.ids()[0]
    for lid in (base_id, lab):  # base, label: the controls are disabled
        _select(gui, lid)
        assert _state(box.cmap_combo) == "disabled" and _state(box.apply_button) == "disabled"
        assert _state(box.min_entry) == "disabled" and _state(box.max_entry) == "disabled"
    _select(gui, img)
    assert _state(box.cmap_combo) == "readonly" and _state(box.apply_button) == "normal"
    assert _state(box.min_entry) == "normal" and _state(box.max_entry) == "normal"
    assert tuple(box.cmap_combo.cget("values")) == ("gray", "hot", "jet", "red", "green", "blue")
    assert box.cmap_var.get() == "gray" and box.min_var.get() == box.max_var.get() == ""

    box.cmap_var.set("hot")
    box.min_var.set("10")
    box.max_var.set("50.5")
    box.apply_button.invoke()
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
    box.apply_button.invoke()
    gui.root.update()
    assert ctrl._layers.get(img).window is None and ctrl._layers.get(img).cmap == "blue"

    _select(gui, lab)  # the row shows its own values when it is selected again
    _select(gui, img)
    assert box.cmap_var.get() == "blue" and box.min_var.get() == box.max_var.get() == ""


def test_invalid_ranges_change_nothing_and_show_an_error(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui)
    _select(gui, img)
    box.cmap_var.set("hot")
    box.min_var.set("3")
    box.max_var.set("9")
    box.apply_button.invoke()
    gui.root.update()
    before = (ctrl._layers.get(img).cmap, ctrl._layers.get(img).window)
    assert before == ("hot", (3.0, 9.0))
    for lo, hi in (("9", "3"), ("5", "5"), ("a", "7"), ("1", ""), ("", "4"), ("nan", "2"), ("0", "inf")):
        box.cmap_var.set("red")
        box.min_var.set(lo)
        box.max_var.set(hi)
        box.apply_button.invoke()
        gui.root.update()
        assert (ctrl._layers.get(img).cmap, ctrl._layers.get(img).window) == before, (lo, hi)
        assert box.error_var.get() != "", (lo, hi)
    box.cmap_var.set("hot")
    box.min_var.set("1")
    box.max_var.set("2")
    box.apply_button.invoke()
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
    buttons = (box.new_button, box.up_button, box.down_button, box.delete_button, box.underlay_button)
    assert len({int(b.grid_info()["row"]) for b in buttons}) == 1
    assert len({b.winfo_y() for b in buttons}) == 1
    assert all(str(b.cget("compound")) == "image" and str(b.cget("image")) for b in buttons[:4])
    assert str(box.underlay_button.cget("text")) == "Underlay..."


def test_tree_style_has_no_indent_and_check_column_fits_the_image(gui):
    tree = gui.layers.tree
    assert str(tree.cget("style")) == "Layers.Treeview"
    assert int(str(ttk.Style(tree).lookup("Layers.Treeview", "indent") or 0)) == 0
    assert int(tree.column("#0", "width")) >= 24
    lid = _add_image(gui)
    gui.root.update()
    x, y, _w, _h = tree.bbox(lid, "#0")
    assert x >= 0
    tree.event_generate("<Button-1>", x=x + 5, y=y + 5)
    gui.root.update()
    assert gui.ctrl._layers.get(lid).visible is False


def test_underlay_dialog_is_one_instance_and_button_shows_the_state(gui):
    box = gui.layers
    box.underlay_button.invoke()
    gui.root.update()
    dlg = box.underlay_dialog
    assert dlg.wm_state() == "normal"
    gui.root.update_idletasks()
    box.underlay_button.invoke()
    assert [w for w in _walk(box) if isinstance(w, type(dlg))] == [dlg]
    assert box.underlay_combo.winfo_toplevel() is dlg
    box._refresh_underlay_text("Scan 7 : something very long indeed")
    assert str(box.underlay_button.cget("text")).startswith("Underlay: Scan 7")
    assert len(str(box.underlay_button.cget("text"))) <= len("Underlay: ") + 16
    box._refresh_underlay_text("none")
    assert str(box.underlay_button.cget("text")) == "Underlay..."
    dlg.withdraw()


def test_colormap_widgets_live_in_the_control_section(gui):
    top = gui.win.tabs.get_tab("Viewer")._tab_instance.top
    box = gui.layers
    control = top.sections["Control"]
    for w in (box.cmap_combo, box.apply_button, box.min_entry, box.max_entry):
        assert str(w).startswith(str(control))
        assert not str(w).startswith(str(box) + ".")
    img = _add_image(gui, "scanimg")
    _select(gui, img)
    assert str(top.layer_style_frame.cget("text")) == "Layer: scanimg"


# ----- per-layer value column, underlay row, scan opacity label (notes/specs/viewer-layer-readout.md) -----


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
    assert row["kind"] == "underlay" and str(row["name"]).startswith("underlay: ")
    assert not (row["can_up"] or row["can_down"] or row["can_delete"])
    assert _value(gui, "__underlay__") == "42"
    gui.layers.toggle_visible("__underlay__")
    assert ctrl._ul_visible is False
    gui.layers.toggle_visible("__underlay__")
    assert ctrl._ul_visible is True
    _select(gui, "__underlay__")
    assert not gui.layers.delete_button.instate(["!disabled"])
    ctrl.clear_underlay()
    gui.root.update()
    assert "__underlay__" not in _listed(gui)


def test_scan_opacity_label_and_tooltip(gui):
    assert str(gui.layers.underlay_opacity_label.cget("text")) == "Scan opacity"


def test_check_column_follows_a_style_indent_and_box_ends_before_the_name(gui):
    from brkraw_viewer.ui.tabs.viewer import layers_box as lb

    style = ttk.Style(gui.root)
    old = style.lookup("Layers.Treeview", "indent")
    style.configure("Layers.Treeview", indent=20)  # simulates Windows, which ignores indent 0
    try:
        import tkinter as tk

        top = tk.Toplevel(gui.root)
        box = lb.LayersBox(top, callbacks=gui.layers._callbacks)
        tree = box.tree
        width = int(tree.column("#0", "width"))
        assert width >= 20 + lb._BOX
        assert int(tree.column("#0", "minwidth")) == width
        box._rows = []
        tree.insert("", "end", iid="probe", text="", values=("scan (base)", "image", ""), image=box.img_on)
        box.grid(row=0, column=0)
        top.update()
        x, _y, w, _h = tree.bbox("probe", "#0")
        nx, _ny, _nw, _nh = tree.bbox("probe", "name")
        assert x + w <= nx
        assert 20 + lb._BOX <= nx - x
        top.destroy()
    finally:
        style.configure("Layers.Treeview", indent=int(str(old or 0)))


def test_opacity_scale_is_per_layer_and_in_the_control_section(gui):
    ctrl, box = gui.ctrl, gui.layers
    img = _add_image(gui, "img")
    lab = _add_label(gui, "lab")
    base_id = ctrl._layers.ids()[0]
    assert box.opacity_scale in set(_walk(box._style_parent))
    assert box.cmap_combo in set(_walk(box._style_parent))

    _select(gui, base_id)  # the base has no opacity
    assert "disabled" in box.opacity_scale.state()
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
    assert ctrl._layers.get(base_id).alpha == 1.0
    _select(gui, base_id)
    assert "disabled" in box.opacity_scale.state()
    box.opacity_scale.set(10)
    gui.root.update()
    assert ctrl._layers.get(base_id).alpha == 1.0


def _click_check(gui, iid):
    tree = gui.layers.tree
    tree.update()
    bbox = tree.bbox(iid, "#0")
    assert bbox
    x, y = bbox[0] + 3, bbox[1] + bbox[3] // 2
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


def test_underlay_dialog_opens_next_to_the_main_window(gui):
    box = gui.layers
    gui.root.geometry("600x440+0+0")
    gui.root.update()
    box.underlay_button.invoke()
    gui.root.update()
    dlg = box.underlay_dialog
    assert str(dlg.transient()) == str(gui.root.winfo_toplevel())
    m = re.search(r"([+-]\d+)([+-]\d+)$", dlg.wm_geometry())
    x, y = int(m.group(1)), int(m.group(2))
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    sw, sh = gui.root.winfo_screenwidth(), gui.root.winfo_screenheight()
    assert 0 <= x and x + w <= sw and 0 <= y and y + h <= sh

    def clamp(px, py):
        return max(0, min(px, sw - w)), max(0, min(py, sh - h))

    btn = box.underlay_button
    below = clamp(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height() + 2)
    top = gui.root.winfo_toplevel()
    centre = clamp(
        top.winfo_rootx() + (top.winfo_width() - w) // 2,
        top.winfo_rooty() + (top.winfo_height() - h) // 2,
    )
    tol = 6
    assert any(abs(x - ex) <= tol and abs(y - ey) <= tol for ex, ey in (below, centre)), (
        (x, y), below, centre)
    dlg.withdraw()
