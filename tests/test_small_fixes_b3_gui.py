"""Small fixes after 0.6.0b3 (notes/G-beta/viewer-small-fixes.md, S2 to S4).

Runs only with a display and BRKRAW_VIEWER_SMOKE=1. S1 is in test_config_settings_form.py.
"""

from __future__ import annotations

import pytest

from brkraw_viewer.ui.tabs.viewer.right_panel import AXIS_SLIDER_FLOOR, AXIS_SLIDER_MIN
from brkraw_viewer.ui.tabs.viewer.viewport_layout import visible_axes
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)
from test_roi_windows_gui import _drag
from test_timecourse_layout_gui import _filled
from test_viewer_b3_ui_gui import tk_root  # noqa: F401  (fixture)

SIZES = ("1180x800", "1310x900", "1920x1080", "1180x800")  # the last: back to narrow


def _settle(gui, n=8):
    for _ in range(n):
        gui.root.update_idletasks()
        gui.root.update()


# ----- S2 -----


def test_s2_status_after_each_added_roi_is_drawn(gui):
    _drag(gui)
    for number, start in ((2, (6, 6)), (3, (8, 8))):
        gui.box.add_button.invoke()
        gui.root.update()
        assert f"Draw ROI{number}" in gui.win._status_var.get()
        gui.stroke(start, (start[0] + 6, start[1] + 6))
        _settle(gui)
        status = gui.win._status_var.get()
        assert status.startswith(f"ROI{number} drawn: ") and "voxels" in status


# ----- S3 -----


@pytest.mark.parametrize("width", [450, 700])
def test_s3_voxel_tab_always_shown_and_button_clear_of_the_statistics(tk_root, width):
    panel, _page = _filled(tk_root, width=width)
    for n in range(1, 13):
        panel.add_roi(f"R{n}", label=f"ROI{n}", color="#ff0000")
    for key in ("R12", "R6", "voxel", "R1"):
        panel.select(key, notify=False)
        tk_root.update()
        tk_root.update()
        assert panel.hidden_tabs() > 0, key
        assert str(panel.tabs.tab(panel._tabs["voxel"]["frame"], "state")) == "normal", key
        assert panel.tab_box("voxel") is not None and panel.tab_box(key) is not None, key
        states = [str(panel.tabs.tab(panel._tabs[k]["frame"], "state")) for k in panel.roi_keys()]
        assert states.count("hidden") == panel.hidden_tabs(), key
        button = panel.more_button
        assert button.winfo_ismapped()
        assert button.winfo_rooty() + button.winfo_height() < panel.bar.winfo_rooty(), key


# ----- S4 -----


@pytest.mark.parametrize("layout,single", [("1x3", None), ("2x2", None), ("single", "y"), ("single", "z"),
                                           ("single", "x")])
def test_s4_every_shown_slice_slider_is_usable(gui, layout, single):
    right = gui.right
    viewport = right.viewport_layout()
    top = gui.win.winfo_toplevel()
    for size in SIZES:
        top.geometry(f"{size}+0+0")
        _settle(gui)
        viewport.set_layout(layout)
        if single:
            viewport.set_single(single)
        _settle(gui)
        scales = {"x": right._x_scale, "y": right._y_scale, "z": right._z_scale}
        axes = visible_axes(layout, viewport.single)
        assert axes
        # a narrow bar has the sliders on a line of their own, over their views
        least = AXIS_SLIDER_FLOOR if right._axis_row.winfo_ismapped() else AXIS_SLIDER_MIN
        for axis in axes:
            scale = scales[axis]
            assert scale.winfo_ismapped() and scale.winfo_width() >= least, (size, axis, scale.winfo_width())
        for scale, _var, left, rgt in right._arrows:
            if not scale.winfo_ismapped():
                continue
            for button in (left, rgt):
                assert button.winfo_ismapped(), (size, str(scale))
                assert button.winfo_width() >= button.winfo_reqwidth(), (size, str(scale))
            wanted = least if scale in scales.values() else AXIS_SLIDER_MIN
            assert scale.winfo_width() >= wanted, (size, str(scale), scale.winfo_width())
