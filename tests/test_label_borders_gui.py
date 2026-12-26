"""Label borders in a real window: the Layer box switches, the slice views and the mosaic.

Same set-up as tests/test_layers_box_gui.py; runs only with a display and ``BRKRAW_VIEWER_SMOKE=1``.
"""
from __future__ import annotations

import numpy as np

from brkraw_viewer.ui.components import color_picker
from test_layers_box_gui import _add_image, _select
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
MAGENTA = (255, 0, 255)


def _count(picture) -> int:
    return int((np.asarray(picture) == GREEN).all(axis=2).sum())


def test_layer_box_switches_draw_borders_on_screen(gui, monkeypatch, tmp_path):  # noqa: F811
    ctrl, box = gui.ctrl, gui.layers
    grid = ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    data[tuple(slice(n // 4, n - n // 4) for n in grid.shape)] = 1
    lid = ctrl._add_array_layer(data, grid.affine, name="atlas", kind="label")
    image = _add_image(gui)
    _select(gui, image)
    assert not box.border_frame.winfo_ismapped()  # label layers only
    _select(gui, lid)
    assert box.border_frame.winfo_ismapped() and box.fill_var.get() and not box.borders_var.get()
    assert not box.line_combo.winfo_ismapped()

    box.borders_check.invoke()  # one click; the fill stays
    gui.root.update()
    assert ctrl._layers.get(lid).borders and ctrl._layers.get(lid).fill and box.line_combo.winfo_ismapped()
    box.fill_check.invoke()
    gui.root.update()
    assert ctrl._layers.get(lid).borders and not ctrl._layers.get(lid).fill
    monkeypatch.setattr(color_picker, "ask_color", lambda *a, **k: GREEN)
    box.line_var.set("One color")
    box.line_combo.event_generate("<<ComboboxSelected>>")
    box.pick_line_color()
    gui.root.update()
    assert ctrl._layers.get(lid).border_color == "#00ff00"

    box.borders_check.invoke()  # off: the line color control goes away, the chosen color is kept
    gui.root.update()
    assert not ctrl._layers.get(lid).borders and ctrl._layers.get(lid).border_color == "#00ff00"
    assert not box.line_combo.winfo_ismapped() and not box.line_swatch.winfo_ismapped()
    box.borders_check.invoke()
    gui.root.update()
    assert ctrl._layers.get(lid).borders and ctrl._layers.get(lid).border_color == "#00ff00"
    assert box.line_combo.winfo_ismapped() and box.line_swatch.winfo_ismapped()
    assert box.line_var.get() == "One color" and str(box.line_swatch.cget("background")) == "#00ff00"

    right = gui.win.tabs.get_tab("Viewer")._tab_instance.right
    viewport = next(v for v in _viewports(right) if v.winfo_ismapped() and v._render_state is not None)
    shown = viewport.snapshot_image(crosshair=False, title=False)
    assert _count(shown) > 0
    img_h, img_w, _ox, _oy, tw, th = viewport._render_state
    assert _count(shown) < _count_fill(viewport, (tw / img_w) * (th / img_h))  # lines, not the filled region
    path = tmp_path / "shot.png"
    assert viewport.capture_to_file(path)
    from PIL import Image

    assert _count(Image.open(path).convert("RGB")) > 0


def _with_lines(gui, viewport, box):
    """Crosshair (blue) and a ROI outline (magenta) on ``box`` = (row0, row1, col0, col1); the canvas picture."""
    viewport.set_crosshair_style({"color": BLUE, "style": "solid", "gap": False})
    viewport.set_roi_outlines([("rect", *box, "#ff00ff", "")])
    gui.root.update()
    return np.asarray(viewport.snapshot_image(crosshair=True, title=False))


def test_crosshair_and_roi_outline_are_drawn_above_the_borders(gui):  # noqa: F811
    ctrl = gui.ctrl
    grid = ctrl._display_grid()
    data = np.zeros(grid.shape, np.uint8)
    data[tuple(slice(n // 4, n - n // 4) for n in grid.shape)] = 1
    lid = ctrl._add_array_layer(data, grid.affine, name="atlas", kind="label", fill=False, borders=True,
                                border_color="#00ff00")
    ctrl._render_viewer_views()
    gui.root.update()
    viewport = gui.views["xy"]
    assert viewport._show_crosshair and viewport._crosshair_rc is not None
    plane = next(layer for layer in viewport._last_layers if getattr(layer, "border", None) is not None)
    rows, cols = np.nonzero(plane.border.codes)
    region = (rows.min(), rows.max() + 1, cols.min(), cols.max() + 1)  # the outline lies on the region border
    bare = np.asarray(viewport.snapshot_image(crosshair=False, title=False))
    both = _with_lines(gui, viewport, region)

    # on the canvas: the borders are part of the image item, the lines are items above it
    canvas = viewport._canvas
    order = list(canvas.find_all())
    cross = [i for i in order if canvas.type(i) == "line" and canvas.itemcget(i, "fill") == "#0000ff"]
    assert cross and viewport._roi_shape_ids
    assert all(order.index(i) > order.index(viewport._img_id) for i in cross + viewport._roi_shape_ids)

    # in the picture: both cross a border line, and there they show
    green = (bare == GREEN).all(axis=2)
    assert (green & (both == BLUE).all(axis=2)).any() and (green & (both == MAGENTA).all(axis=2)).any()
    # every crosshair and outline pixel is the same as with no borders under it
    ctrl._layers.update(lid, borders=False)
    ctrl._render_viewer_views()
    gui.root.update()
    without = _with_lines(gui, viewport, region)
    for color in (BLUE, MAGENTA):
        drawn = (without == color).all(axis=2)
        assert drawn.any() and (both[drawn] == color).all()


def _count_fill(viewport, area) -> int:
    """Screen pixels the drawn region would cover when filled."""
    plane = next(layer for layer in viewport._last_layers if getattr(layer, "border", None) is not None)
    return int(np.count_nonzero(plane.border.codes) * area)


def _viewports(widget):
    from brkraw_viewer.ui.components.viewport import ViewportCanvas

    for child in widget.winfo_children():
        if isinstance(child, ViewportCanvas):
            yield child
        yield from _viewports(child)
