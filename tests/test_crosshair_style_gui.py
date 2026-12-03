"""Control section: crosshair style row (colour, width, line style, gap) and the RGB state indicator."""

from __future__ import annotations

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.core.crosshair import DEFAULT_CROSSHAIR_STYLE, normalize_crosshair_style
from test_roi_timecourse import env  # noqa: F401  (fixture: controller on a 4D phantom)
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


def test_normalize_style():
    assert normalize_crosshair_style(None) == DEFAULT_CROSSHAIR_STYLE
    st = normalize_crosshair_style({"color": [1, 2, 3], "width": 3, "style": "dotted", "gap": 1})
    assert st == {"color": (1, 2, 3), "width": 3, "style": "dotted", "gap": True}
    bad = normalize_crosshair_style({"color": "red", "width": 9, "style": "wavy"})
    assert bad == DEFAULT_CROSSHAIR_STYLE


def _setup(gui, monkeypatch):
    store = {}
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: dict(store))
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: store.update(cfg))
    gui.root.update()
    tab = gui.win.tabs.get_tab("Viewer")._tab_instance
    return store, tab


def _lines(vp, colour):
    c = vp._canvas
    return [i for i in c.find_all() if c.type(i) == "line" and c.itemcget(i, "fill") == colour]


def test_row_changes_the_drawn_lines_and_persists(gui, monkeypatch):
    store, tab = _setup(gui, monkeypatch)
    top = tab.top
    top._ch_color = (255, 0, 0)
    top._ch_width_var.set("3")
    top._ch_style_var.set("solid")
    top._ch_gap_var.set(True)
    top._on_crosshair_style(gui.ctrl)
    gui.root.update()
    saved = store["ui"]["crosshair"]
    assert saved == {"color": [255, 0, 0], "width": 3, "style": "solid", "gap": True}
    vp = tab.right._xy
    lines = _lines(vp, "#ff0000")
    assert len(lines) == 4  # gap: two segments per axis
    assert all(int(float(vp._canvas.itemcget(i, "width"))) == 3 for i in lines)
    assert all(not vp._canvas.itemcget(i, "dash") for i in lines)
    top._ch_gap_var.set(False)
    top._ch_style_var.set("dotted")
    top._on_crosshair_style(gui.ctrl)
    gui.root.update()
    lines = _lines(vp, "#ff0000")
    assert len(lines) == 2 and all(vp._canvas.itemcget(i, "dash") for i in lines)
    assert gui.ctrl.viewer_crosshair_style()["style"] == "dotted"


def test_rgb_indicator_hidden_for_non_rgb_and_follows_the_controller_state(gui, monkeypatch):
    _, tab = _setup(gui, monkeypatch)
    top = tab.top
    top.sections["Control"].set_expanded(True)
    gui.root.update()
    assert not top._rgb_check.winfo_ismapped()  # the phantom is not RGB
    top.set_rgb_state(enabled=True, active=True)
    gui.root.update()
    assert top._rgb_check.winfo_ismapped() and top._rgb_var.get() is True
    top.set_rgb_state(enabled=False, active=False)
    gui.root.update()
    assert not top._rgb_check.winfo_ismapped()


def test_three_frame_scan_opens_with_rgb_off_and_declared_rgb_opens_on(env):
    from test_external_image import _Spy, AFFINE, _arr
    api = env.viewer_api
    spy = env._view = _Spy()
    api.open_external(_arr((6, 5, 4, 3)), AFFINE, name="scan")  # a 3-repetition scan looks like colour
    assert env.state.viewer.rgb_mode is False
    env.on_viewer_rgb_toggle(True)  # the user opts in
    assert env.state.viewer.rgb_mode is True
    env.on_viewer_rgb_toggle(False)
    env._render_viewer_views()
    assert env.state.viewer.rgb_mode is False  # a click sticks
    env._viewer_volume = _arr((6, 5, 4, 3)).copy()  # a new volume from a source that declares colour
    env._declares_rgb = lambda: True
    env._render_viewer_views()
    assert env.state.viewer.rgb_mode is True
