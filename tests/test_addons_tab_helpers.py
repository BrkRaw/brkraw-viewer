"""Headless tests for the path and state helpers of the Addons tab (no Tk window is built)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from brkraw_viewer.ui.tabs.addons import window as addons_window
from brkraw_viewer.ui.tabs.addons.window import AddonsTab


class _Var:
    def __init__(self, value=""):
        self._v = value

    def get(self):
        return self._v

    def set(self, v):
        self._v = v


def _tab(**attrs):
    tab = AddonsTab.__new__(AddonsTab)  # skip the Tk build; set what the helper reads
    tab._cb = attrs.pop("cb", SimpleNamespace())
    tab._editor_windows = {}
    tab._default_info_spec_display = "Default"
    for k, v in attrs.items():
        setattr(tab, k, v)
    return tab


class _Win:
    def __init__(self, exists=True, fail=False):
        self.exists, self.fail = exists, fail
        self.calls = []

    def winfo_exists(self):
        if self.fail:
            raise RuntimeError("gone")
        return self.exists

    def deiconify(self):
        self.calls.append("deiconify")

    def lift(self):
        self.calls.append("lift")

    def focus_force(self):
        self.calls.append("focus")


def test_editor_key_is_resolved_path_and_category(tmp_path):
    f = tmp_path / "a" / ".." / "r.yaml"
    assert AddonsTab._editor_key(f) == (str((tmp_path / "r.yaml").resolve()), None)
    assert AddonsTab._editor_key(f, "info_spec")[1] == "info_spec"


def test_resolve_rule_file_selection(tmp_path):
    real = tmp_path / "r.yaml"
    real.write_text("x")
    tab = _tab(_addon_rule_file_map={"shown": "/mapped/r.yaml"})
    assert tab._resolve_rule_file_selection("") is None
    assert tab._resolve_rule_file_selection("None") is None
    assert tab._resolve_rule_file_selection("shown") == "/mapped/r.yaml"
    assert tab._resolve_rule_file_selection(str(real)) == str(real)
    assert tab._resolve_rule_file_selection(str(tmp_path / "missing.yaml")) is None


def test_resolve_transform_source_cases(tmp_path, monkeypatch):
    tab = _tab()
    assert tab._resolve_transform_source("", None) == ""
    assert tab._resolve_transform_source("   ", None) == ""
    absolute = str(tmp_path / "t.py")
    assert tab._resolve_transform_source(absolute, None) == absolute
    spec_dir = tmp_path / "specs"
    spec_dir.mkdir()
    (spec_dir / "tr.py").write_text("x")
    assert tab._resolve_transform_source("tr.py", str(spec_dir / "spec.yaml")) == str((spec_dir / "tr.py").resolve())
    tdir = tmp_path / "transforms"
    tdir.mkdir()
    (tdir / "other.py").write_text("x")
    monkeypatch.setattr(addons_window.config_core, "paths", lambda root=None: SimpleNamespace(transforms_dir=tdir))
    assert tab._resolve_transform_source("other.py", None) == str((tdir / "other.py").resolve())
    monkeypatch.chdir(tmp_path)
    assert tab._resolve_transform_source("nowhere.py", None) == str((tmp_path / "nowhere.py").resolve())


def _spec_section(auto, selection):
    return {"auto_var": _Var(auto), "file_var": _Var(selection)}


def test_spec_path_auto_uses_the_callback_or_none():
    tab = _tab(_addon_spec_sections={"info_spec": _spec_section(True, "x")}, _addon_spec_choices={},
               cb=SimpleNamespace(resolve_addon_spec=lambda cat: Path("/auto") / cat))
    assert tab._resolve_spec_path_for_category("info_spec") == str(Path("/auto/info_spec"))
    tab._cb = SimpleNamespace(resolve_addon_spec=lambda cat: None)
    assert tab._resolve_spec_path_for_category("info_spec") is None
    tab._cb = SimpleNamespace()
    assert tab._resolve_spec_path_for_category("info_spec") is None


def test_spec_path_manual_selection():
    tab = _tab(_addon_spec_sections={"info_spec": _spec_section(False, "None")},
               _addon_spec_choices={"info_spec": {"mine": {"path": "/specs/mine.yaml"}}})
    state = tab._addon_spec_sections["info_spec"]
    assert tab._resolve_spec_path_for_category("info_spec") is None
    state["file_var"].set("Default")
    assert tab._resolve_spec_path_for_category("info_spec") == ""
    state["file_var"].set("mine")
    assert tab._resolve_spec_path_for_category("info_spec") == "/specs/mine.yaml"


def test_current_spec_category_maps_the_notebook_index():
    class _Book:
        def __init__(self, idx):
            self.idx = idx

        def index(self, which):
            if self.idx is None:
                raise RuntimeError("no tab")
            return self.idx

    assert _tab(_spec_tabs=None)._current_spec_category() is None
    assert [_tab(_spec_tabs=_Book(i))._current_spec_category() for i in (0, 1, 2, 3)] == [
        "info_spec", "metadata_spec", "converter_hook", None]
    assert _tab(_spec_tabs=_Book(None))._current_spec_category() is None


def test_show_existing_editor_brings_the_window_forward_or_forgets_it():
    live, dead, broken = _Win(), _Win(exists=False), _Win(fail=True)
    tab = _tab(_editor_windows={"live": live, "dead": dead, "broken": broken})
    assert not tab._show_existing_editor("none")
    assert tab._show_existing_editor("live") and live.calls == ["deiconify", "lift", "focus"]
    assert not tab._show_existing_editor("dead") and "dead" not in tab._editor_windows
    assert not tab._show_existing_editor("broken") and "broken" not in tab._editor_windows


def test_editor_conflict_between_text_editor_and_rule_section_editor(monkeypatch):
    shown = []
    monkeypatch.setattr(addons_window.messagebox, "showinfo", lambda *a, **k: shown.append(a))
    win = _Win()
    tab = _tab(_editor_windows={("/f.yaml", None): win})
    assert tab._editor_conflict(("/f.yaml", "info_spec")) is True  # section editor vs text editor
    assert len(shown) == 1 and "/f.yaml" in shown[0][1]
    assert tab._editor_conflict(("/f.yaml", None)) is False  # same kind: no conflict
    assert tab._editor_conflict(("/other.yaml", "info_spec")) is False


def test_two_section_editors_of_one_file_do_not_conflict(monkeypatch):
    monkeypatch.setattr(addons_window.messagebox, "showinfo", lambda *a, **k: pytest.fail("no dialog expected"))
    tab = _tab(_editor_windows={("/f.yaml", "info_spec"): _Win()})
    assert tab._editor_conflict(("/f.yaml", "metadata_spec")) is False
