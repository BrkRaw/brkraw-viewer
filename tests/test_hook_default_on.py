"""Hook default (spec C, desk rework): Apply is ON whenever the selected scan has a hook.

Selecting another scan or reco resets to that default, not to off; converting without the hook is
the user's explicit choice. The Convert tab shows the same state.
"""

from __future__ import annotations

from types import SimpleNamespace

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.state import AppState


class _View:
    def __init__(self):
        self.viewer = []
        self.convert = []

    def set_viewer_hook_state(self, name, enabled, args, allow_toggle=True):
        self.viewer.append((name, enabled, args))

    def set_convert_hook_state(self, name, enabled, args):
        self.convert.append((name, enabled, args))

    def refresh_addons(self):
        pass


def _ctrl(monkeypatch, names, resolvable=True):
    c = ViewerController.__new__(ViewerController)
    c.state = AppState()
    c._view = _View()
    c.dataset = SimpleNamespace(get_converter_hook_name=lambda sid: names.get(sid))
    c._viewer_hook_enabled = False
    c._viewer_hook_name = None
    c._viewer_hook_args = None
    c._viewer_hook_locked = False
    c._hook_args_by_name = {}

    def _resolve(name):
        if not resolvable:
            raise RuntimeError("missing")

    monkeypatch.setattr(viewer_module.brkapi.hook, "resolve_hook", _resolve)
    return c


def test_scan_with_hook_defaults_to_apply_on_in_viewer_and_convert(monkeypatch):
    c = _ctrl(monkeypatch, {1: "sordino"})
    c._refresh_hook_state_for_scan(1)
    assert c._viewer_hook_enabled is True
    assert c._view.viewer[-1][:2] == ("sordino", True)
    assert c._view.convert[-1][:2] == ("sordino", True)


def test_scan_without_hook_is_off(monkeypatch):
    c = _ctrl(monkeypatch, {})
    c._refresh_hook_state_for_scan(2)
    assert c._viewer_hook_enabled is False
    assert c._view.convert[-1][:2] == ("None", False)


def test_unresolvable_hook_is_not_applied(monkeypatch):
    c = _ctrl(monkeypatch, {1: "sordino"}, resolvable=False)
    c._refresh_hook_state_for_scan(1)
    assert c._viewer_hook_enabled is False


def test_changing_scan_or_reco_resets_to_the_default_not_to_off(monkeypatch):
    c = _ctrl(monkeypatch, {1: "sordino", 2: "sordino"})
    c._refresh_hook_state_for_scan(1)
    c._viewer_hook_enabled = False  # the user turned Apply off
    c._reset_viewer_hook_state()  # what action_select_reco does
    assert c._viewer_hook_enabled is True
    c._viewer_hook_enabled = False
    c._refresh_hook_state_for_scan(2)  # another scan with a hook
    assert c._viewer_hook_enabled is True
    assert c._view.viewer[-1][:2] == ("sordino", True)
