"""Layer selection and scan opacity over an underlay."""

from brkraw_viewer.app.controller.underlay import UNDERLAY_ROW_ID
from test_paint_tool_gui import _click_layer_name, _show_fine_underlay, gui  # noqa: F401
from test_underlay import _show, env, uenv  # noqa: F401


def test_click_highlighted_underlay_name_restores_draw_on(gui):
    _show_fine_underlay(gui)
    box = gui.paint._draw_on
    _click_layer_name(gui, UNDERLAY_ROW_ID)
    assert box.get().startswith("Underlay: ")

    box.current(0)
    box.event_generate("<<ComboboxSelected>>")
    gui.layers.refresh()
    gui.root.update()
    assert gui.layers.tree.selection() == (UNDERLAY_ROW_ID,)
    assert box.get().startswith("Scan: ")

    _click_layer_name(gui, UNDERLAY_ROW_ID)
    assert box.get().startswith("Underlay: ")
    assert gui.ctrl.viewer_paint_state()["draw_on"] == UNDERLAY_ROW_ID


def test_reset_look_forgets_saved_opacity_over_underlay(uenv):
    ctrl = uenv
    ctrl.apply_look({"display": {"alpha_over_underlay": 0.25}})
    _show(ctrl)
    assert ctrl.viewer_style_info("base")["alpha"] == 0.25

    ctrl.reset_viewer_look()
    assert ctrl.viewer_style_info("base")["alpha"] == 0.6
    ctrl.clear_underlay()
    assert ctrl.viewer_style_info("base")["alpha"] == 1.0
    _show(ctrl)
    assert ctrl.viewer_style_info("base")["alpha"] == 0.6
