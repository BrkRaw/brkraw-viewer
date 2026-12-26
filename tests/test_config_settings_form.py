"""Config tab settings form (spec section K)."""

from __future__ import annotations

import tkinter as tk

import pytest

from brkraw_viewer.ui.tabs.config import settings_form as sf


@pytest.fixture()
def cfg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture()
def root(gui_gate):
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    yield r
    r.destroy()


def _write(home, text):
    (home / "config.yaml").write_text(text, encoding="utf-8")


def test_defaults_include_core_and_viewer():
    d = sf.default_values()
    assert d["output"]["slicepack_suffix"] == "_slpack{index}"
    assert "registry" in d["viewer"] and d["viewer"]["cache"]["hook_memory_percent"] == 25
    assert not {"enabled", "max_items"} & set(d["viewer"]["cache"])


def test_infer_type_by_shape():
    assert sf.infer_type(True) == "bool"
    assert sf.infer_type(3) == "int"
    assert sf.infer_type(1.5) == "float"
    assert sf.infer_type("x") == "str"
    assert sf.infer_type({"a": 1}) == "group"
    assert sf.infer_type([{"a": 1}, {"a": 2}]) == "table"
    assert sf.infer_type([{"a": 1}, {"b": 2}]) == "list"


def test_schema_and_undocumented():
    class Ext:
        name = "MyExt"
        settings_schema = [{"key": "viewer.myext.gain", "type": "float", "range": [0, 2], "default": 1.0,
                            "description": "Gain"}]

    extra = sf.collect_schema_fields([Ext(), object()])
    assert extra[0].section == "MyExt" and extra[0].range == (0.0, 2.0)
    fields = sf.build_fields({"viewer": {"other": {"flag": True}}, "mystery": 4}, extra)
    und = {f.key: f for f in fields if not f.documented}
    assert und["viewer.other.flag"].type == "bool"
    assert und["mystery"].section == sf.OTHER_SECTION
    assert "MyExt" in sf.sections_of(fields)


def test_search_matches_key_and_description():
    fields = sf.build_fields({})
    assert any(f.key == "viewer.cache.hook_memory_percent" for f in sf.search_fields(fields, "hook's peak"))
    assert sf.search_fields(fields, "zzzz-none") == []


def test_removed_cache_keys_are_not_listed_and_stay_in_the_file(cfg_home, root):
    _write(cfg_home, "viewer:\n  cache:\n    enabled: false\n    max_items: 3\n    max_gb: 5\n")
    form = sf.SettingsForm(root, extra_fields=[])  # a saved config that still has them loads
    keys = {f.key for f in form._fields}
    assert not sf.REMOVED_KEYS & keys and "viewer.cache.max_gb" in keys
    form.select_section("Viewer > Cache")
    form._rows["viewer.cache.hook_memory_percent"].var.set("40")
    assert form.save()
    data = sf.parse_yaml((cfg_home / "config.yaml").read_text(encoding="utf-8"))
    assert data["viewer"]["cache"]["enabled"] is False and data["viewer"]["cache"]["max_items"] == 3
    form.reset_all()
    assert not sf.REMOVED_KEYS & set(form.modified_keys())


def test_apply_edits_keeps_comments_and_unknown_keys():
    text = "# top\nfoo: 1  # keep\nviewer:\n  cache:\n    max_items: 3\n"
    out = sf.apply_edits(text, {"viewer.cache.max_items": 7, "viewer.cache.enabled": False}, ["foo2"])
    assert "# top" in out and "# keep" in out and "foo: 1" in out
    data = sf.parse_yaml(out)
    assert data["viewer"]["cache"]["max_items"] == 7 and data["viewer"]["cache"]["enabled"] is False


def test_parse_yaml_reports_line():
    with pytest.raises(ValueError, match=r"^line \d+"):
        sf.parse_yaml("a: 1\nb: [1, 2\nc: 3\n")
    with pytest.raises(ValueError):
        sf.parse_yaml("- a\n- b\n")


def test_coerce_range():
    fld = sf.Field("x", "int", range=(0, 5))
    assert sf.coerce(fld, "3") == 3
    with pytest.raises(ValueError):
        sf.coerce(fld, "9")


def test_form_modified_reset_and_save(cfg_home, root):
    _write(cfg_home, "# my comment\nmystery: 4\nviewer:\n  cache:\n    hook_memory_percent: 25\n")
    form = sf.SettingsForm(root, extra_fields=[])
    form.pack()
    root.update()
    assert form.modified_keys() == ["mystery"]
    form.select_section("Viewer > Cache")
    form._rows["viewer.cache.hook_memory_percent"].var.set("40")
    root.update()
    assert "viewer.cache.hook_memory_percent" in form.modified_keys()
    assert form._rows["viewer.cache.hook_memory_percent"].marker.cget("text") == "modified"
    form.reset_field("viewer.cache.hook_memory_percent")
    assert "viewer.cache.hook_memory_percent" not in form.modified_keys()
    form._rows["viewer.cache.hook_memory_percent"].var.set("40")
    assert form.save()
    text = (cfg_home / "config.yaml").read_text(encoding="utf-8")
    assert "# my comment" in text and "mystery: 4" in text and "hook_memory_percent: 40" in text
    assert form.value("viewer.cache.hook_memory_percent") == 40


def test_form_range_error_blocks_save(cfg_home, root, monkeypatch):
    monkeypatch.setattr(sf.messagebox, "showerror", lambda *a, **k: None)
    form = sf.SettingsForm(root, extra_fields=[])
    form.select_section("Viewer > Cache")
    form._rows["viewer.cache.hook_memory_percent"].var.set("500")
    assert form.save() is False


def test_table_add_remove_reorder_and_preview(cfg_home, root):
    seen = []
    form = sf.SettingsForm(root, extra_fields=[], output_preview=lambda e: seen.append(len(e)) or "sub-01_scan-1")
    form.select_section("Output")
    n = len(form.value("output.layout_entries"))
    form.table_op("output.layout_entries", "add")
    assert len(form.value("output.layout_entries")) == n + 1
    first = form.value("output.layout_entries")[0]
    form.table_op("output.layout_entries", "move", 0, delta=1)
    assert form.value("output.layout_entries")[1] == first
    form.table_op("output.layout_entries", "remove", n)
    assert len(form.value("output.layout_entries")) == n
    assert "sub-01_scan-1" in form._preview_var.get() and seen


def test_reset_section_and_all(cfg_home, root):
    _write(cfg_home, "viewer:\n  cache:\n    hook_memory_percent: 3\noutput:\n  slicepack_suffix: _x\n")
    form = sf.SettingsForm(root, extra_fields=[])
    assert set(form.modified_keys()) == {"viewer.cache.hook_memory_percent", "output.slicepack_suffix"}
    form.select_section("Output")
    form.reset_section()
    assert form.modified_keys() == ["viewer.cache.hook_memory_percent"]
    form.reset_all()
    assert form.modified_keys() == []


def test_edit_as_yaml_validates(cfg_home, root):
    form = sf.SettingsForm(root, extra_fields=[])
    win = form.edit_as_yaml()
    win._yaml_text.delete("1.0", tk.END)
    win._yaml_text.insert("1.0", "a: 1\nb: [1, 2\n")
    assert win._yaml_save() is False
    assert win._yaml_error.get().startswith("line ")
    win._yaml_text.delete("1.0", tk.END)
    win._yaml_text.insert("1.0", "# c\nmystery: 9\n")
    assert win._yaml_save() is True
    assert "mystery: 9" in (cfg_home / "config.yaml").read_text(encoding="utf-8")


def test_packages_section_opens_manager(cfg_home, root):
    calls = []
    form = sf.SettingsForm(root, extra_fields=[], open_manager=lambda w: calls.append(w))
    form.select_section("Packages")
    form.open_packages()
    assert calls


def test_tab_builds_form(cfg_home, root):
    from brkraw_viewer.ui.tabs import config as tab

    frame = tab.build(root, None)
    assert isinstance(frame._tab_instance.form, sf.SettingsForm)
