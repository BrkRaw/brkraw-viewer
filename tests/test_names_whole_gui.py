"""Names and values are shown whole: the label list of the Labels tab, the Value column of the Layers box
and the color strip of a label layer. A list above the table has the table's edges.

Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).
"""

from __future__ import annotations

from tkinter import font as tkfont
from tkinter import ttk

import numpy as np
import pytest

from brkraw_viewer.ui.tabs.viewer.labels_view import PLOT_MIN_WIDTH
from test_paint_tool_gui import _new_layer, gui  # noqa: F401  (fixture: window on a 4D phantom)

# the twelve regions of the documentation atlas and their colors
NAMES = (
    "Primary somatosensory cortex", "Secondary somatosensory cortex", "Motor cortex",
    "Cingulate and prelimbic cortex", "Retrosplenial cortex", "Visual cortex", "Auditory cortex",
    "Insular cortex", "Caudate putamen", "Nucleus accumbens", "Hippocampus", "Thalamus",
)
COLORS = (
    (230, 85, 75), (245, 150, 90), (90, 150, 220), (250, 205, 90), (150, 110, 200), (95, 190, 130),
    (225, 120, 180), (140, 200, 220), (70, 120, 180), (200, 160, 110), (120, 185, 80), (175, 135, 215),
)
FRAMES = 90
CELL_PAD = 8  # inner margin of a tree cell


def _resize(gui, width):
    gui.root.minsize(800, 600)
    gui.root.maxsize(2400, 1400)
    gui.root.geometry(f"{width}x940")
    gui.pump(lambda: False, limit=0.8)
    assert gui.root.winfo_width() == width


def _entries(names=NAMES):
    return [{
        "value": i, "name": name, "color": "#%02x%02x%02x" % COLORS[(i - 1) % 12], "n_voxels": 965,
        "mean": [1000.0 + i] * FRAMES, "sd": [5.0] * FRAMES, "sem": [1.0] * FRAMES,
        "stats": {"mean": 1000.0 + i, "sd": 5.0, "tsnr": 200.0},
    } for i, name in enumerate(names, 1)]


def _full(entry):
    return f"{entry['value']} {entry['name']}  n={entry['n_voxels']}"


def _labels_tab(gui, width, entries):
    _resize(gui, width)
    _new_layer(gui)
    assert gui.ctrl.plot_labels()
    gui.pump(lambda: False, limit=0.6)
    view = gui.ctrl.label_window()
    view.set_data(entries, list(range(FRAMES)), single_frame=False)
    gui.pump(lambda: False, limit=0.8)
    return view


def _rows(view):
    """(check box, color box, name label) of every row of the list."""
    return [tuple(row.pack_slaves()) for row in view.list_frame.pack_slaves()]


def _list_canvas(view):
    return view.list_frame.master


def _check_list(view, entries):
    """Every row is inside the list; a name is whole, or ends in "..." with the room used up. Returns the cut ones."""
    canvas = _list_canvas(view)
    right = canvas.winfo_rootx() + canvas.winfo_width()
    font = tkfont.nametofont("TkDefaultFont", root=view)
    cut = []
    for entry, (check, swatch, name) in zip(entries, _rows(view)):
        full, shown = _full(entry), str(name.cget("text"))
        assert name.winfo_rootx() + name.winfo_reqwidth() <= right, \
            f"the name {shown!r} sticks out of the list ({canvas.winfo_width()} px)"
        assert font.measure(shown) <= name.winfo_reqwidth(), f"the name {shown!r} is cut inside its label"
        for box in (check, swatch):
            assert box.winfo_ismapped() and box.winfo_rootx() + box.winfo_width() <= right, \
                f"the check or color box of {shown!r} is not shown inside the list"
        if shown != full:
            assert shown.endswith("...") and full.startswith(shown[:-3]), f"a cut name does not end in dots: {shown!r}"
            cut.append(full)
    if cut:  # only where the plot has nothing left to give
        assert view.plots()[0].winfo_width() <= PLOT_MIN_WIDTH + 4, \
            f"names are cut while the plot has room to give: tab {view.winfo_width()}, cut {cut}"
    return cut


def _inside(widget, view):
    assert widget.winfo_ismapped(), f"{widget} is not shown"
    x = widget.winfo_rootx() - view.winfo_rootx()
    assert x >= 0 and x + widget.winfo_width() <= view.winfo_width(), \
        f"{widget} sticks out of the Labels tab: x {x}, width {widget.winfo_width()}, tab {view.winfo_width()}"


@pytest.mark.parametrize("width", [1100, 1900])
def test_a_name_with_no_room_ends_in_dots_and_has_a_tooltip(gui, width):
    names = ("Primary somatosensory cortex " * 10,) + NAMES[1:]
    entries = _entries(names)
    view = _labels_tab(gui, width, entries)
    cut = _check_list(view, entries)
    assert _full(entries[0]) in cut
    name = _rows(view)[0][2]
    name.event_generate("<Enter>")
    gui.pump(lambda: False, limit=0.9)
    tips = [w for w in name.winfo_children() if w.winfo_class() == "Toplevel"]
    assert [t.winfo_children()[0].cget("text") for t in tips] == [_full(entries[0])]
    name.event_generate("<Leave>")


def test_the_label_list_follows_the_window_width_and_comes_to_rest(gui):
    entries = _entries()
    view = _labels_tab(gui, 1900, entries)
    wide = [str(row[2].cget("text")) for row in _rows(view)]
    for width in (1100, 1440, 1100, 1900):
        _resize(gui, width)
        _check_list(view, entries)
        seen = []
        for widget in (view, _list_canvas(view), view.list_frame):
            widget.bind("<Configure>", lambda e: seen.append((str(e.widget), e.width, e.height)), add="+")
        gui.pump(lambda: False, limit=0.6)
        assert seen == [], (width, seen[:8])
    assert [str(row[2].cget("text")) for row in _rows(view)] == wide == [_full(e) for e in entries]


def _add_constant(gui, name, value, kind="image"):
    grid = gui.ctrl._display_grid()
    data = np.full(grid.shape, value, np.uint8 if kind == "label" else np.float32)
    lid = gui.ctrl._add_array_layer(data, grid.affine, name=name, kind=kind)
    gui.root.update()
    return lid


def _tree_font(tree):
    name = str(ttk.Style(tree).lookup("Treeview", "font") or "TkDefaultFont")
    return tkfont.Font(root=tree, name=name, exists=True)


@pytest.mark.parametrize("width", [1100, 1440, 1900])
def test_no_number_in_the_value_column_is_cut(gui, width):
    _resize(gui, width)
    high = _add_constant(gui, "high", 31190.0)
    low = _add_constant(gui, "low", -123400.0)
    lab = _add_constant(gui, "atlas", 4, kind="label")
    gui.ctrl._layer_label_names[lab] = {4: NAMES[3]}
    gui.layers.refresh()
    gui.pump(lambda: False, limit=0.5)
    tree = gui.layers.tree
    font = _tree_font(tree)
    room = int(tree.column("value", "width")) - CELL_PAD
    assert (tree.set(high, "value"), tree.set(low, "value")) == ("3.119e+04", "-1.234e+05")
    for row in (high, low):
        assert font.measure(str(tree.set(row, "value"))) <= room, (tree.set(row, "value"), room)
    shown = str(tree.set(lab, "value"))
    assert shown.endswith("...") and f"4 {NAMES[3]}".startswith(shown[:-3]) and font.measure(shown) <= room, shown
    columns = sum(int(tree.column(c, "width")) for c in ("#0", "name", "kind", "value"))
    assert columns <= tree.winfo_width() + 2, (columns, tree.winfo_width())  # none is pushed out of the box


def _strip(gui, count):
    """The color at the middle of each of ``count`` equal parts of the preview strip."""
    image = gui.layers._preview_img
    return [tuple(image.get(int((i + 0.5) * image.width() / count), 0)) for i in range(count)]


def _select(gui, layer_id):
    gui.layers.tree.selection_set(layer_id)
    gui.pump(lambda: False, limit=0.3)
    assert gui.layers.selected_layer == layer_id


def test_the_color_strip_shows_the_colors_of_the_label_table(gui):
    lab = _add_constant(gui, "atlas", 1, kind="label")
    table = {i: {"name": name, "rgb": COLORS[i - 1]} for i, name in enumerate(NAMES, 1)}
    gui.ctrl._apply_label_sidecar(lab, dict(reversed(list(table.items()))))
    _select(gui, lab)
    assert _strip(gui, 12) == list(COLORS)  # in index order
    gui.ctrl.set_label_color(lab, 3, (1, 2, 3))
    gui.pump(lambda: False, limit=0.3)
    assert _strip(gui, 12) == [*COLORS[:2], (1, 2, 3), *COLORS[3:]]


def test_a_label_layer_without_own_colors_keeps_the_automatic_strip(gui):
    lab = _add_constant(gui, "plain", 1, kind="label")
    _select(gui, lab)
    from brkraw_viewer.core.labeltable import PALETTE

    assert _strip(gui, 12) == [tuple(c) for c in PALETTE]


def _span(*widgets):
    """Left and right screen edge of widgets that stand side by side."""
    return (min(w.winfo_rootx() for w in widgets), max(w.winfo_rootx() + w.winfo_width() for w in widgets))


def _check_columns_fill(view):
    table = view.table
    inset = int(table.bbox(table.get_children()[0], table["columns"][0])[0])
    columns = sum(int(table.column(c, "width")) for c in table["columns"])
    if not view.table_xscroll.winfo_ismapped():
        assert table.winfo_width() - 2 * inset <= columns <= table.winfo_width(), (
            f"Columns do not fit the table without scrolling: total width {columns} px, "
            f"expected {table.winfo_width() - 2 * inset} to {table.winfo_width()} px"
        )


EDGE_CASES = [pytest.param(width, NAMES, id=f"{width}-twelve") for width in (1100, 1440, 1900)] + [
    pytest.param(width, ("A", "B", "C"), id=f"{width}-three-short") for width in (1100, 1900)]


@pytest.mark.parametrize("width,names", EDGE_CASES)
def test_names_take_the_free_room_and_list_table_and_export_button_share_their_edges(gui, width, names):
    entries = _entries(names)
    view = _labels_tab(gui, width, entries)
    if names == NAMES:  # the names take the free room
        assert len(_rows(view)) == len(NAMES), "not every label has a row"
        cut = _check_list(view, entries)
        if width >= 1440:
            assert cut == [], f"names are cut in a wide window: tab {view.winfo_width()}, cut {cut}"
        assert view.plots()[0].winfo_width() >= PLOT_MIN_WIDTH, "the plot is narrower than its minimum"
        _inside(view.export_button, view)
        _inside(view.table, view)
    listed = _span(view._list_canvas, view._list_scroll)
    tabled = _span(view._table_box, view._table_scroll)
    button = _span(view.export_button)
    right_edge = view.winfo_rootx() + view.winfo_width()
    if (width, names) == (1440, NAMES):
        assert view._arrangement == "stacked", \
            f"Expected a stacked layout for 12 names at 1440 px, got {view._arrangement!r}"
    if view._arrangement == "stacked":
        assert listed == tabled == button and listed[1] == right_edge, (
            f"Stacked widgets must share both edges and reach the tab's right edge at {right_edge} px: "
            f"list {listed}, table {tabled}, export button {button}"
        )
    elif view._arrangement == "below":
        assert max(tabled[1], button[1]) == right_edge - 6, (
            f"Expected a 6 px right margin in the below layout, got {right_edge - max(tabled[1], button[1])} px "
            f"(table ends at {tabled[1]}, export button at {button[1]})"
        )
    assert _span(view.table)[1] == view._table_scroll.winfo_rootx(), (
        f"Table does not fill its frame: right edge at {_span(view.table)[1]} px, "
        f"scrollbar starts at {view._table_scroll.winfo_rootx()} px"
    )
    _check_columns_fill(view)


def _strip_runs(gui):
    """The colors of the preview strip from left to right, each run once."""
    image = gui.layers._preview_img
    out = []
    for x in range(image.width()):
        color = tuple(image.get(x, 0))
        if not out or out[-1] != color:
            out.append(color)
    return out


def test_the_color_strip_drops_the_color_of_a_removed_index(gui):
    from brkraw_viewer.core.labeltable import palette_color

    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    shown = int(ctrl.state.viewer.z_index)
    data = np.zeros(grid.shape, np.uint8)
    data[:, :, (shown + 1) % grid.shape[2]] = 1
    data[:, :, (shown + 2) % grid.shape[2]] = 2
    data[:, :, shown] = 3  # index 3 is on the shown slice only
    lab = ctrl._add_array_layer(data, grid.affine, name="atlas", kind="label", editable=True)
    ctrl._apply_label_sidecar(lab, {i: {"name": NAMES[i - 1], "rgb": COLORS[i - 1]} for i in (1, 2, 3)})
    ctrl.select_layer(lab)
    gui.layers.refresh()
    gui.pump(lambda: False, limit=0.3)
    assert gui.layers.selected_layer == lab
    assert _strip_runs(gui) == list(COLORS[:3])

    everywhere = [(-999, -999), (-999, 999), (999, 999), (999, -999)]
    assert ctrl.on_viewer_paint_polygon("xy", everywhere, erase=True) > 0  # painted away
    gui.pump(lambda: False, limit=0.3)
    assert 3 not in ctrl.label_table(lab)
    assert _strip_runs(gui) == list(COLORS[:2])
    assert ctrl.on_viewer_paint_undo()
    gui.pump(lambda: False, limit=0.3)
    assert _strip_runs(gui) == list(COLORS[:3])

    assert ctrl.remove_label_index(lab, 3, confirm=True)
    gui.pump(lambda: False, limit=0.3)
    assert _strip_runs(gui) == list(COLORS[:2])
    assert ctrl.on_viewer_paint_undo()  # the voxels are back, the removed name and color are not
    gui.pump(lambda: False, limit=0.3)
    assert _strip_runs(gui) == [*COLORS[:2], palette_color(3)]
