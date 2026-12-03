"""Follow-ups 2: Output preview callback, brush option persistence, NIfTI column toggles."""
from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.core import niftiinfo
from brkraw_viewer.ui.main.nifti_navigator import NiftiNavigator
from brkraw_viewer.ui.tabs.config.settings_form import SettingsForm
from brkraw_viewer.ui.tabs.viewer.paint_tool import PaintTool

from test_nifti_navigator_gui import _tree  # noqa: F401
from test_config_settings_form import cfg_home, root  # noqa: F401
from test_paint_tool_gui import gui  # noqa: F401


def _ctl(rendered):
    ctl = ViewerController.__new__(ViewerController)
    ctl.state = SimpleNamespace(dataset=SimpleNamespace(selected_scan_id=3, selected_reco_id=2))

    def render(sid, rid, **kw):
        rendered.append((sid, rid, kw))
        return "sub-01_scan3"

    ctl.dataset = SimpleNamespace(render_layout=render)
    return ctl


def test_output_preview_renders_selected_scan():
    rendered = []
    ctl = _ctl(rendered)
    assert ctl.output_preview([{"key": "a"}]) == "sub-01_scan3"
    assert rendered[0][:2] == (3, 2) and rendered[0][2]["layout_entries"] == [{"key": "a"}]
    ctl.state.dataset.selected_scan_id = None
    assert ctl.output_preview([]) == ""


def test_form_preview_uses_controller_callback(cfg_home, root):  # noqa: F811
    form = SettingsForm(root, callbacks=_ctl([]), extra_fields=[])
    form.select_section("Output")
    assert "sub-01_scan3" in form._preview_var.get()


def test_brush_options_persist(gui, monkeypatch):  # noqa: F811
    saved = []
    monkeypatch.setattr(viewer_module, "save_viewer_config", lambda cfg, root=None: saved.append(cfg))
    root = gui.root
    tool = PaintTool(root, callbacks=gui.ctrl, master=root)
    tool.shape_var.set("square")
    tool.brush_var.set(7)
    tool.three_d_var.set(True)
    tool.thr_var.set(True)
    tool.low_var.set("2")
    assert saved and saved[-1]["ui"]["paint"] == {
        "shape": "square", "size": 7, "three_d": True, "threshold": True, "low": "2", "high": "1"}
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: saved[-1])
    again = PaintTool(root, callbacks=gui.ctrl, master=root)
    assert again.brush_shape() == "square" and again.brush_size() == 7
    assert again.three_d_var.get() and again.thr_var.get() and again.low_var.get() == "2"


def test_nifti_header_toggles_columns_and_saves(tk_roots, tmp_path):
    root = tk_roots()
    root.deiconify()
    saved = []
    nav = NiftiNavigator(root, on_select=lambda p: None, on_prefs_change=saved.append)
    nav.pack(fill="both", expand=True)
    nav.set_tree(_tree(tmp_path))
    root.update()
    assert nav.shown_columns() == ["dims", "frames"]
    nav._col_menu.invoke(1)  # Voxel entry
    assert nav.shown_columns() == ["dims", "frames", "voxel"]
    assert saved[-1]["columns"] == ["frames", "voxel"]
    nav._col_menu.invoke(0)
    assert nav.shown_columns() == ["dims", "voxel"] and saved[-1]["columns"] == ["voxel"]
    again = NiftiNavigator(root, on_select=lambda p: None, get_prefs=lambda: saved[-1])
    assert again.shown_columns() == ["dims", "voxel"]
