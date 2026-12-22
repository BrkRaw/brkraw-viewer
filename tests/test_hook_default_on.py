"""Hook default: Apply is OFF when a scan is opened; ``viewer.hook.auto_apply`` turns it on.

The hook name is found and shown either way, and the Convert tab shows the same state.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from brkraw_viewer.app.controller import viewer as viewer_module
from brkraw_viewer.app.controller.viewer import ViewerController
from brkraw_viewer.app.services import viewer_config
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


def _ctrl(monkeypatch, names, resolvable=True, auto_apply=None):
    cfg = viewer_config.default_viewer_config()
    if auto_apply is not None:
        cfg["hook"]["auto_apply"] = auto_apply
    monkeypatch.setattr(viewer_module, "load_viewer_config", lambda root=None: cfg)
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


def test_auto_apply_is_off_by_default():
    assert viewer_config.default_viewer_config()["hook"]["auto_apply"] is False


def test_scan_with_hook_shows_the_name_with_apply_off(monkeypatch):
    c = _ctrl(monkeypatch, {1: "sordino"})
    c._refresh_hook_state_for_scan(1)
    assert c._viewer_hook_enabled is False
    assert c._view.viewer[-1][:2] == ("sordino", False)
    assert c._view.convert[-1][:2] == ("sordino", False)


def test_apply_turned_on_does_not_carry_to_another_scan_or_reco(monkeypatch):
    c = _ctrl(monkeypatch, {1: "sordino", 2: "sordino"})
    c._refresh_hook_state_for_scan(1)
    c._viewer_hook_enabled = True  # the user turned Apply on
    c._reset_viewer_hook_state()  # what action_select_scan and action_select_reco do
    assert c._viewer_hook_enabled is False
    c._viewer_hook_enabled = True
    c._refresh_hook_state_for_scan(2)
    assert c._viewer_hook_enabled is False


def test_auto_apply_turns_apply_on_when_opened(monkeypatch):
    c = _ctrl(monkeypatch, {1: "sordino"}, auto_apply=True)
    c._refresh_hook_state_for_scan(1)
    assert c._view.viewer[-1][:2] == ("sordino", True)
    assert c._view.convert[-1][:2] == ("sordino", True)
    c._viewer_hook_enabled = False
    c._reset_viewer_hook_state()
    assert c._viewer_hook_enabled is True


@pytest.mark.parametrize("names, resolvable", [({}, True), ({1: "sordino"}, False)])
def test_auto_apply_needs_a_usable_hook(monkeypatch, names, resolvable):
    c = _ctrl(monkeypatch, names, resolvable=resolvable, auto_apply=True)
    c._refresh_hook_state_for_scan(1)
    assert c._viewer_hook_enabled is False
