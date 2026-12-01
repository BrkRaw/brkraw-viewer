"""GUI test of the label index table (Segment tool) and the Selection toggle in a real Tk window.

Same set-up as tests/test_paint_tool_gui.py (real ``MainWindow``, synthetic phantom). Runs only with a
display and ``BRKRAW_VIEWER_SMOKE=1`` (use Xvfb, docs/dev/gui.md).
"""

from __future__ import annotations

from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)


def _rows(gui):
    return {r["index"]: r for r in gui.paint.table_rows()}


def test_table_is_empty_and_buttons_disabled_without_a_label_layer(gui):
    gui.root.update()
    assert gui.paint.table.get_children() == ()
    assert str(gui.paint.add_button.cget("state")) == "disabled"
    assert str(gui.paint.remove_button.cget("state")) == "disabled"


def test_table_add_select_rename_recolour_and_hide(gui):
    lid, _data = _new_layer(gui)
    paint = gui.paint
    assert str(paint.add_button.cget("state")) == "normal"

    paint.add_button.invoke()
    paint.add_button.invoke()
    gui.root.update()
    rows = _rows(gui)
    assert sorted(rows) == [1, 2]
    assert rows[2]["active"] and not rows[1]["active"]
    assert paint.table.selection() == ("2",)
    assert len(paint.table.get_children()) == 2

    paint.select_index(1)
    gui.root.update()
    assert gui.ctrl.active_label_index(lid) == 1 and paint.table.selection() == ("1",)

    paint.rename_index(1, "cortex")
    paint.recolor_index(2, (10, 20, 30))
    paint.toggle_visible(2)
    gui.root.update()
    rows = _rows(gui)
    assert rows[1]["name"] == "cortex"
    assert tuple(rows[2]["rgb"]) == (10, 20, 30)
    assert rows[2]["visible"] is False
    assert paint.table.set("2", "visible") == ""
    assert paint.table.set("1", "name") == "cortex"
    paint.toggle_visible(2)
    assert _rows(gui)[2]["visible"] is True


def test_selection_toggle_alongside_the_table(gui):
    _new_layer(gui)
    gui.paint.add_button.invoke()
    box = gui.box
    box.selection_check.invoke()
    gui.root.update()
    assert box.mode == "selection" and box.selection_var.get()
    assert len(gui.paint.table.get_children()) == 1  # the table stays while Selection is on
    box.selection_check.invoke()
    gui.root.update()
    assert box.mode == "crosshair" and not box.selection_var.get()
