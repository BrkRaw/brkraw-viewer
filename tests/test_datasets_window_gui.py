"""The Datasets window on a real display (BRKRAW_VIEWER_SMOKE=1): switching, searching, choosing, a list that goes away.

The controller part and the worker's function are the real ones; the worker runs in a thread of this process.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from brkraw_viewer.app.controller.registries import RegistriesMixin
from brkraw_viewer.app.services import registry, study_paths
from brkraw_viewer.app.services.registries import FIRST_NAME, Registries
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV
from brkraw_viewer.app.workers import convert_worker
from brkraw_viewer.app.workers.protocol import RegistryProgress
from brkraw_viewer.ui.windows import registry_window as rw

from silent_disk import SilentDisk
from synth_study import make_study
from test_paint_tool_gui import gui  # noqa: F401  (fixture: the whole viewer on a phantom)


def entry(path, *, kind="study", **study):
    return {"path": str(path), "basename": Path(path).name, "study": study, "num_scans": 2, "kind": kind,
            "added_at": "t", "last_seen": "t"}


def write(file, entries):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return file


def paths_in(file):
    return [e["path"] for e in registry.parse_registry(Path(file).read_bytes()).entries]


class Ctl(RegistriesMixin):
    """The registry part of the controller, with a worker in this process."""

    def __init__(self):
        self._registry_jobs = {}
        self._view = None
        self._out = queue.Queue()
        self._cancel = threading.Event()
        self._worker = SimpleNamespace(submit=self._submit, cancel_registry_find=self._cancel.set)
        self.opened = []
        self.answer = True
        self.path = None

    def _submit(self, request):
        self._cancel.clear()
        threading.Thread(target=convert_worker._process_registry, args=(request, self._out, self._cancel),
                         daemon=True).start()

    def take(self):
        while not self._out.empty():
            result = self._out.get()
            (self._on_registry_progress if isinstance(result, RegistryProgress) else self._on_registry_result)(result)

    def action_open_dataset(self, path):
        if isinstance(self.answer, Exception):
            raise self.answer
        self.opened.append(path)
        return self.answer

    def registry_current_path(self):
        return self.path


class App:
    def __init__(self, root):
        self.root, self.ctl, self.win = root, Ctl(), None
        self.errors = []
        root.report_callback_exception = lambda *args: self.errors.append(args)

    def open(self):
        ctl = self.ctl
        self.win = win = rw.RegistryWindow(
            self.root, registries=ctl.registries, add_paths=ctl.registry_add_paths,
            remove_paths=ctl.registry_remove_paths, find_studies=ctl.registry_find_studies,
            cancel_find=ctl.registry_cancel_find, add_found=ctl.registry_add_found, fill=ctl.registry_fill,
            open_path=ctl.registry_open_path, get_current_path=ctl.registry_current_path)
        ctl._view = SimpleNamespace(registry_set_status=win.set_status, registry_refresh=win.refresh,
                                    registry_found=win.on_found)
        self.settle()
        return win

    def pump(self, until, limit=20.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            self.root.update()
            self.ctl.take()
            if until():
                return True
            time.sleep(0.005)
        return False

    def settle(self):
        """Until everything asked for is answered and shown."""
        assert self.pump(lambda: not self.win.winfo_exists() or (
            self.win._jobs == 0 and not self.ctl._registry_jobs))
        self.root.update()

    def names(self):
        return [self.win.tree.set(i, "basename") for i in self.win.tree.get_children()]

    def status(self):
        return self.win._status_var.get()

    def search(self, text):
        self.win.search_var.set(text)
        self.root.update()

    def scope(self, value):
        self.win.scope_buttons[["one", "all"].index(value)].invoke()
        self.settle()

    def switch_labels(self):
        """The registries of the menu and whether each can be chosen."""
        menu = self.win.switch_menu
        self.win._post_switch_menu()
        self.settle()
        return {str(menu.entrycget(i, "label")): str(menu.entrycget(i, "state")) == "normal"
                for i in range(menu.index("end") + 1)}


@pytest.fixture
def config(tmp_path, monkeypatch):
    root = tmp_path / "config"
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(root))
    monkeypatch.delenv(REGISTRY_PATH_ENV, raising=False)
    return root


@pytest.fixture
def app(config, tk_roots, tmp_path, monkeypatch):
    """The first registry holds three studies; the folder of the third is missing."""
    for name in ("s1_rat", "s2_mouse"):
        (tmp_path / "data" / name).mkdir(parents=True)
    write(config / "viewer" / "registry.jsonl", [
        entry(tmp_path / "data" / "s1_rat", Subject="rat07", Date="2026-12-01"),
        entry(tmp_path / "data" / "s2_mouse", Subject="mouse12", Date="2026-12-09"),
        entry(tmp_path / "old" / "s3_rat", Subject="rat08", Date="2026-11-01")])
    monkeypatch.setattr(rw, "WATCH_MS", 200)
    root = tk_roots()
    root.deiconify()
    root.update()
    app = App(root)
    app.disk = SilentDisk(tmp_path, monkeypatch)
    yield app
    app.disk.answer()
    assert app.disk.on_main == []  # in every test: the window calls no file function on the main thread
    if app.win is not None:
        app.win.destroy()
    root.update()
    assert app.errors == []


WAYS = ("missing file", "missing folder", pytest.param("no right to read", marks=pytest.mark.skipif(
    os.name == "nt", reason="file modes of Unix")))


def take_away(file, how):
    """The file cannot be read any more; what is returned brings it back."""
    if how == "missing file":
        aside = file.with_name("aside")
        file.rename(aside)
        return lambda: aside.rename(file)
    if how == "missing folder":
        aside = file.parent.with_name("aside")
        file.parent.rename(aside)
        return lambda: aside.rename(file.parent)
    file.chmod(0)
    if os.access(file, os.R_OK):
        file.chmod(0o644)
        pytest.skip("this user may read everything")
    return lambda: file.chmod(0o644)


def test_the_first_look(app):
    win = app.open()
    assert win._window.title() == "Datasets" and win.switch_button.cget("text") == FIRST_NAME
    assert app.names() == ["s2_mouse", "s1_rat", "s3_rat"]  # the newest first
    assert app.status() == "3 studies, 1 not found"
    assert [win.tree.set(i, rw.STATE) for i in win.tree.get_children()] == ["", "", "not found"]
    assert win.tree.set(win.tree.get_children()[0], "Study.Subject") == "mouse12"


def test_typing_finds_studies_and_keeps_every_word(app):
    win = app.open()
    app.search("rat")
    assert app.names() == ["s1_rat", "s3_rat"] and app.status() == "2 of 3 studies, 1 not found"
    app.search("rat 07")
    assert app.names() == ["s1_rat"] and win.tree.selection() == win.tree.get_children()
    app.search("nothing")
    assert app.names() == [] and win.tree.selection() == ()
    app.search("")
    assert app.names() == ["s2_mouse", "s1_rat", "s3_rat"]


def test_all_registries_show_a_column_for_theirs(app, tmp_path):
    other = app.ctl.registries.create("Rat rest")
    write(Path(other.path), [entry(tmp_path / "data" / "s1_rat")])
    win = app.open()
    assert win.switch_button.cget("text") == "Rat rest" and rw.REGISTRY not in win.tree.cget("displaycolumns")
    app.scope("all")
    assert rw.REGISTRY in win.tree.cget("displaycolumns") and len(app.names()) == 4
    app.search("s1")
    assert {win.tree.set(i, rw.REGISTRY) for i in win.tree.get_children()} == {"Rat rest", FIRST_NAME}
    chosen = next(i for i in win.tree.get_children() if win.tree.set(i, rw.REGISTRY) == FIRST_NAME)
    win.tree.selection_set(chosen)
    win.remove_button.invoke()  # from the registry of the row, not from the open one
    app.settle()
    assert len(paths_in(app.ctl.registries.all()[1].path)) == 2 and len(paths_in(other.path)) == 1


@pytest.mark.parametrize("how", WAYS)
def test_switch_and_a_registry_that_is_away(app, tmp_path, how):
    shared = write(tmp_path / "net" / "shared.jsonl", [entry("/x/y")])
    app.ctl.registries.open_file(shared)
    app.ctl.registries.create("Rat rest")
    back = take_away(shared, how)
    win = app.open()
    labels = app.switch_labels()
    assert labels["Rat rest   (open)"] and labels["shared   (cannot be reached)"] is False
    win.switch(str(shared))  # it went away while the menu was open
    app.settle()
    assert win.switch_button.cget("text") == "Rat rest" and "cannot be reached" in app.status()
    back()
    assert paths_in(shared) == ["/x/y"]
    labels = app.switch_labels()
    assert labels[f"shared   ({shared})"]
    win.switch_menu.invoke(list(labels).index(f"shared   ({shared})"))
    app.settle()
    assert win.switch_button.cget("text") == "shared" and app.names() == ["y"]


@pytest.mark.parametrize("how", WAYS)
@pytest.mark.parametrize("kind", ["last open", "launched", "first"])
def test_an_open_one_is_away_at_the_start(app, config, tmp_path, monkeypatch, kind, how):
    shared = write(tmp_path / "net" / "shared.jsonl", [entry("/x/y")])
    if kind == "first":
        (config / "config.yaml").write_text(
            f"viewer:\n  registry:\n    path: {json.dumps(str(shared))}\n", encoding="utf-8")
        assert registry.look(shared).state == registry.THERE  # read by an earlier viewer
    else:
        app.ctl.registries.open_file(shared)
    for name, empty in (("_seen_here", set()), ("_known", {})):  # of the earlier viewer
        monkeypatch.setattr(registry, name, empty)
    back = take_away(shared, how)
    if kind == "launched":
        monkeypatch.setenv(REGISTRY_PATH_ENV, str(shared))
    app.ctl._registries = Registries()  # the next start
    win = app.open()
    name = FIRST_NAME if kind == "first" else "shared"
    assert app.status().startswith(f"{name} cannot be reached") and app.names() == []
    assert win.add_button.instate(["disabled"]) and win.remove_button.instate(["disabled"])
    back()
    assert app.pump(lambda: app.names() == ["y"])


def test_a_first_registry_that_is_refused_is_one_line_and_a_new_one_is_empty(app, config, tmp_path, caplog):
    (config / "config.yaml").write_text(
        f"viewer:\n  registry:\n    path: {json.dumps(str(tmp_path / 'no' / 'x.jsonl'))}\n", encoding="utf-8")
    with caplog.at_level("WARNING", logger="brkraw.viewer"):
        win = app.open()
        assert app.pump(lambda: False, 0.6) is False  # looked at again meanwhile
    assert len([r for r in caplog.records if "Not usable" in r.getMessage()]) == 1
    assert app.names() == [] and "Not usable" in app.status() and win.add_button.instate(["disabled"])
    (tmp_path / "no").mkdir()
    assert app.pump(lambda: app.status() == "0 studies")
    assert win.add_button.instate(["!disabled"]) and not (tmp_path / "no" / "x.jsonl").exists()
    app.ctl.registry_add_paths([make_study(tmp_path / "s", {1: ("FLASH", 1)})], win.current)
    app.settle()
    assert app.names() == ["s"] and len(paths_in(tmp_path / "no" / "x.jsonl")) == 1


def test_a_first_registry_in_a_missing_folder_of_the_config_folder_is_new(app, config, tmp_path):
    (config / "config.yaml").write_text("viewer:\n  registry:\n    path: lists/lab/x.jsonl\n", encoding="utf-8")
    win = app.open()
    assert app.status() == "0 studies" and win.add_button.instate(["!disabled"]) and not (config / "lists").exists()
    app.ctl.registry_add_paths([make_study(tmp_path / "s", {1: ("FLASH", 1)})], win.current)
    app.settle()
    assert app.names() == ["s"] and len(paths_in(config / "lists" / "lab" / "x.jsonl")) == 1


@pytest.mark.parametrize("how", WAYS)
def test_a_list_that_goes_away_while_it_is_open_stays_on_the_screen(app, tmp_path, how):
    file = write(tmp_path / "net" / "shared.jsonl", [entry(f"/x/s{i}") for i in (1, 2, 3)])
    app.ctl.registries.open_file(file)
    win = app.open()
    back = take_away(file, how)
    assert app.pump(lambda: "cannot be reached" in app.status())
    assert len(app.names()) == 3
    assert win.add_button.instate(["disabled"]) and win.remove_button.instate(["disabled"])
    app.ctl.registry_add_paths([file.parent], win.current)
    app.settle()
    assert "Not done: The registry cannot be reached" in app.status()
    back()
    assert len(paths_in(file)) == 3
    assert app.pump(lambda: win.add_button.instate(["!disabled"]))
    app.search("s1")
    win.remove_button.invoke()
    app.settle()
    assert len(paths_in(file)) == 2


def test_a_registry_that_does_not_answer_does_not_hold_the_window(app, tmp_path, monkeypatch):
    shared = write(tmp_path / "shared.jsonl", [entry("/x/y")])
    app.ctl.registries.open_file(shared)
    release, read = threading.Event(), registry._read_file
    monkeypatch.setattr(
        registry, "_read_file", lambda p: release.wait(60) and b"" if str(p) == str(shared) else read(p))
    app.settle = lambda: app.root.update()
    try:
        win = app.open()
        assert app.pump(lambda: app.status() == "Reading shared...") and win.add_button.instate(["disabled"])
        win.switch(next(r.path for r in app.ctl.registries.all() if r.first))
        assert app.pump(lambda: len(app.names()) == 3)
    finally:
        release.set()


@pytest.fixture
def silent(app, monkeypatch):
    """The disk of ``app``, with a short limit; ``app.settle`` waits for the window as long as ever."""
    monkeypatch.setattr(registry, "LOOK_LIMIT", 0.4)
    monkeypatch.setattr(registry, "RECORD_WAIT", 0.1)
    return app.disk


def test_the_window_opens_while_the_config_folder_does_not_answer(app, silent):
    silent.stop()
    settle, app.settle = app.settle, lambda: app.root.update()
    win = app.open()
    assert app.status() == "Reading the registries..." and win.add_button.instate(["disabled"])
    assert app.pump(lambda: app.status().startswith("The registries cannot be read: "))
    win._update_actions()
    win._update_add_menu()
    win._post_switch_menu()
    app.search("rat")
    app.search("")
    assert app.names() == [] and win.add_button.instate(["disabled"]) and silent.asked
    silent.answer()
    assert app.pump(lambda: len(app.names()) == 3 and win.add_button.instate(["!disabled"]))
    assert win.switch_button.cget("text") == FIRST_NAME
    app.settle = settle


@pytest.mark.parametrize("act", ["refresh", "all registries", "Switch", "New", "Rename", "Remove registry", "Open", "Add",
                                 "Add found", "Remove", "Load"])
def test_the_window_answers_while_the_disk_does_not(app, silent, tmp_path, monkeypatch, act):
    other = app.ctl.registries.create("Rat rest")
    write(Path(other.path), [entry(tmp_path / "data" / "s1_rat")])
    lab = write(tmp_path / "Lab.jsonl", [entry("/x/y")])
    win = app.open()
    monkeypatch.setattr(rw.simpledialog, "askstring", lambda *_args, **_kw: "a new name")
    monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **_kw: str(lab))
    monkeypatch.setattr(rw.messagebox, "askyesno", lambda *_args, **_kw: True)
    first = next(r.path for r in win._listed if r.first)
    before = {f: Path(f).read_bytes() for f in (first, other.path, str(lab))}
    record = json.loads((tmp_path / "config" / "viewer" / "datasets.json").read_bytes())
    silent.stop()
    acts = {
        "refresh": win.refresh, "all registries": lambda: win.scope_buttons[1].invoke(),
        "Switch": lambda: win.switch(first), "New": win.new_registry, "Rename": win.rename_registry,
        "Remove registry": win.remove_registry, "Open": win.open_registry_file,
        "Add": lambda: app.ctl.registry_add_paths([tmp_path / "data" / "s2_mouse"], win.current),
        "Add found": lambda: app.ctl.registry_add_found([{"path": "/n/a"}], win.current, "/n"),
        "Remove": win.remove_selected, "Load": win.open_selected}
    acts[act]()
    app.settle()  # each work ends by itself, the disk is silent all the while
    assert silent.asked and win.winfo_exists() and win.switch_button.cget("text") == "Rat rest"
    if act not in ("refresh", "all registries"):
        assert app.pump(lambda: "Not done: " in app.status() or "Cannot open s1_rat: " in app.status()), app.status()
    assert app.pump(lambda: "cannot be reached" in app.status()) and win.add_button.instate(["disabled"])
    assert "s1_rat" in app.names()  # the list stays on the screen
    silent.answer()
    assert app.pump(lambda: win.add_button.instate(["!disabled"]))
    if win.scope_var.get() == "all":
        app.scope("one")
    assert app.names() == ["s1_rat"] and app.ctl.opened == []
    assert {f: Path(f).read_bytes() for f in before} == before  # nothing came later either
    now = json.loads((tmp_path / "config" / "viewer" / "datasets.json").read_bytes())
    assert (now["registries"], now["open"], now["folders"]) == (record["registries"], record["open"], record["folders"])
    win.switch(first)
    app.settle()
    assert win.switch_button.cget("text") == FIRST_NAME and len(app.names()) == 3


def test_a_record_that_does_not_answer_leaves_the_open_registry(app, silent, tmp_path):
    lab = write(tmp_path / "Lab.jsonl", [entry("/x/y")])
    app.ctl.registries.open_file(lab)
    win = app.open()
    silent.stop("datasets")
    win.refresh(everything=True)
    app.settle()
    assert silent.asked and win.switch_button.cget("text") == "Lab" and app.names() == ["y"]
    assert [r.name for r in win._listed] == ["Lab", FIRST_NAME] and win.add_button.instate(["!disabled"])


def test_the_registry_menu(app, tmp_path, monkeypatch):
    win = app.open()
    menu = win.actions_menu
    answers, prompts = [], []

    def ask(title, prompt, **_kw):
        prompts.append(prompt)
        return answers.pop(0)

    monkeypatch.setattr(rw.simpledialog, "askstring", ask)
    win._update_actions()
    assert str(menu.entrycget("Remove registry...", "state")) == "disabled"  # the first one stays
    answers[:] = ["", FIRST_NAME, "Visual EPI"]
    menu.invoke("New...")
    app.settle()
    assert win.switch_button.cget("text") == "Visual EPI" and app.names() == [] and app.status() == "0 studies"
    assert "Type a name" in prompts[1] and "already" in prompts[2]
    answers[:] = ["EPI"]
    menu.invoke("Rename...")
    app.settle()
    assert win.switch_button.cget("text") == "EPI"

    files = [str(tmp_path / "none.jsonl"), str(write(tmp_path / "Lab.jsonl", [entry("/x/y")]))]
    monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **_kw: files.pop(0))
    menu.invoke("Open a registry file...")
    app.settle()
    assert "No such file" in app.status() and win.switch_button.cget("text") == "EPI"
    assert not (tmp_path / "none.jsonl").exists()
    menu.invoke("Open a registry file...")
    app.settle()
    assert win.switch_button.cget("text") == "Lab" and app.names() == ["y"]

    win.switch(next(r.path for r in app.ctl.registries.all() if r.name == "EPI"))
    app.settle()
    asked = []
    monkeypatch.setattr(rw.messagebox, "askyesno", lambda title, text, **_kw: asked.append(text) or len(asked) > 1)
    path = Path(win.current.path)
    win._update_actions()  # as when the menu is opened
    menu.invoke("Remove registry...")
    assert path.is_file() and win.switch_button.cget("text") == "EPI"  # answered No
    menu.invoke("Remove registry...")
    app.settle()
    assert not path.exists() and win.switch_button.cget("text") == FIRST_NAME
    assert "No data is deleted" in asked[0] and "no data was deleted" in app.status()

    answers[:] = ["Notes"]
    menu.invoke("New...")
    app.settle()
    path = Path(win.current.path)
    path.write_text("my notes\n", encoding="utf-8")  # the user put another file there
    win._update_actions()
    menu.invoke("Remove registry...")
    app.settle()
    assert path.read_text(encoding="utf-8") == "my notes\n" and "The file stays" in app.status()
    assert win.switch_button.cget("text") == FIRST_NAME


@pytest.mark.parametrize("extra, note", [(b"", ""), (b'broken\n{"no": "path"}\n', " 2 lines left out.")])
@pytest.mark.parametrize("scope, total", [("one", "3 studies, 1 not found"), ("all", "9 studies, 3 not found")])
def test_save_as_export_and_import_in_the_registry_menu(app, tmp_path, monkeypatch, extra, note, scope, total):
    win = app.open()
    source = Path(win.current.path)
    before = source.read_bytes()
    menu = win.actions_menu
    monkeypatch.setattr(win, "_ask_name", lambda *_: "Copy")
    menu.invoke("Save as...")
    app.settle()
    copy = win.current
    assert copy.name == "Copy" and copy.path != str(source)
    assert paths_in(copy.path) == paths_in(source)

    handover = tmp_path / "Copy.jsonl"  # the imported registry needs a different name
    options = []
    monkeypatch.setattr(rw.filedialog, "asksaveasfilename", lambda **kw: options.append(kw) or str(handover))
    menu.invoke("Export...")
    app.settle()
    assert options[0]["confirmoverwrite"] is False and options[0]["defaultextension"] == ".jsonl"
    assert app.status() == "Exported. 3 studies, 1 not found"
    assert paths_in(handover) == paths_in(source) and win.current == copy

    exported = handover.read_bytes() + extra
    handover.write_bytes(exported)
    app.scope(scope)
    monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **kw: str(handover))
    menu.invoke("Import...")
    app.settle()
    assert win.current.name == "Copy 2" and win.current.path != str(handover)
    assert paths_in(win.current.path) == paths_in(source)
    assert app.status() == f'Imported 3 studies as "Copy 2".{note} {total}'
    assert source.read_bytes() == before and handover.read_bytes() == exported


def test_export_cannot_replace_a_registry_and_a_bad_import_leaves_it_open(app, tmp_path, monkeypatch):
    win = app.open()
    source = Path(win.current.path)
    listed = list(win._listed)
    bad = tmp_path / "broken.jsonl"
    bad.write_bytes(b"broken\n")
    empty = tmp_path / "empty.jsonl"
    empty.touch()
    before = {file: file.read_bytes() for file in (source, bad, empty)}

    def refused(label, path, line):
        dialog = "asksaveasfilename" if label == "Export..." else "askopenfilename"
        monkeypatch.setattr(rw.filedialog, dialog, lambda **kw: str(path))
        win.actions_menu.invoke(label)
        app.settle()
        assert app.status() == f"{line} 3 studies, 1 not found"
        assert win.current.path == str(source) and app.ctl.registries.all() == win._listed == listed
        assert {file: file.read_bytes() for file in before} == before

    for taken in (source, bad):
        refused("Export...", taken, f"Not saved: {taken.name} exists. Choose a new name.")
    refused("Import...", bad, f"Not usable as a registry: {bad} (not a registry file)")
    refused("Import...", empty, "The file has no readable studies.")


def row_menu(app, monkeypatch, click=None):
    """Send the real key or click. Keep the menu here instead of grabbing the display."""
    shown = []
    monkeypatch.setattr(rw, "post_menu", lambda menu, *, at: shown.append(menu))
    tree = app.win.tree
    if click is None:
        _key(app, tree, "<Menu>")
    else:
        x, y, _, height = tree.bbox(click)
        tree.event_generate("<Button-3>", x=x + 8, y=y + height // 2)
    menu, = shown
    return menu


def copy_menu(menu):
    assert str(menu.entrycget("Copy to", "state")) == "normal"
    return menu.nametowidget(str(menu.entrycget("Copy to", "menu")))


def test_copy_selected_to_an_existing_and_a_new_registry(app, tmp_path, monkeypatch):
    lists = app.ctl.registries
    source = lists.current()
    other = lists.create("Lab")
    write(Path(other.path), [entry(tmp_path / "data" / "s1_rat")])
    away = lists.create("Away")
    lists.switch(source.path)
    Path(away.path).unlink()
    win = app.open()
    first, second, last = win.tree.get_children()
    win.tree.selection_set([first, second])
    menu = row_menu(app, monkeypatch, second)
    assert str(menu.entrycget("Find it...", "state")) == "disabled"
    targets = copy_menu(menu)
    assert [targets.entrycget(i, "label") for i in range(targets.index("end") + 1)] == ["Lab", "New registry..."]
    targets.invoke("Lab")
    app.settle()
    assert paths_in(other.path) == paths_in(source.path)[:2]
    assert "Added 1, 1 already listed" in app.status()

    win.tree.selection_set(last)
    monkeypatch.setattr(win, "_ask_name", lambda *_: "Subset")
    copy_menu(row_menu(app, monkeypatch)).invoke("New registry...")
    app.settle()
    made = next(r for r in win._listed if r.name == "Subset")
    assert paths_in(made.path) == paths_in(source.path)[2:]
    assert "Added 1, 0 already listed" in app.status() and win.current.path == source.path


def test_copy_to_a_new_name_that_looks_like_a_registry_path(app, monkeypatch):
    win = app.open()
    source = Path(win.current.path)
    monkeypatch.chdir(source.parent)
    before = source.read_bytes()
    win.tree.selection_set(win.tree.get_children()[-1])
    monkeypatch.setattr(rw.simpledialog, "askstring", lambda *args, **kw: source.name)
    copy_menu(row_menu(app, monkeypatch)).invoke("New registry...")
    app.settle()
    made = next(r for r in win._listed if r.name == source.name)
    assert paths_in(made.path) == paths_in(source)[2:]
    assert source.read_bytes() == before


def test_copy_from_two_registries_to_one_new_list(app, tmp_path, monkeypatch):
    other = app.ctl.registries.create("Lab")
    write(Path(other.path), [entry(tmp_path / "other_rat")])
    win = app.open()
    app.scope("all")
    app.search("rat")
    win.tree.selection_set(win.tree.get_children())
    monkeypatch.setattr(win, "_ask_name", lambda *_: "Together")
    copy_menu(row_menu(app, monkeypatch)).invoke("New registry...")
    app.settle()
    made = next(r for r in win._listed if r.name == "Together")
    assert {Path(p).name for p in paths_in(made.path)} == {"s1_rat", "s3_rat", "other_rat"}
    assert "Added 3, 0 already listed" in app.status()


def test_a_silent_study_does_not_hold_the_list_or_offer_find_it(app, silent, monkeypatch):
    win = app.open()
    app.switch_labels()
    silent.stop("s3_rat")
    win.switch_menu.invoke(0)
    assert app.pump(lambda: bool(silent.asked))
    app.search("s3")
    assert app.names() == ["s3_rat"]
    app.settle()
    assert win.tree.set(win.tree.selection()[0], rw.STATE) == "no answer"
    assert "not found" not in app.status()
    menu = row_menu(app, monkeypatch)
    assert str(menu.entrycget("Find it...", "state")) == "disabled"
    silent.answer()


@pytest.mark.parametrize("act", ["switch", "refresh", "close"])
def test_a_late_study_answer_is_dropped(app, tmp_path, monkeypatch, act):
    other = app.ctl.registries.create("Lab")
    shared = tmp_path / "data" / "s1_rat"
    write(Path(other.path), [entry(shared)])
    win = app.open()
    app.switch_labels()
    calls, release = [], threading.Event()

    def late(paths, stop):
        assert threading.current_thread() is not threading.main_thread()
        calls.append(stop)
        if len(calls) == 1:
            release.wait(10)
            yield str(shared), study_paths.GONE
        else:
            for path in paths:
                yield path, study_paths.HERE

    monkeypatch.setattr(study_paths, "look", late)
    try:
        win.switch_menu.invoke(0)
        assert app.pump(lambda: bool(calls))
        if act == "switch":
            win.switch_menu.invoke(1)
            assert app.pump(lambda: win.current.first and len(calls) >= 2)
        elif act == "refresh":
            win.refresh()
            assert app.pump(lambda: len(calls) >= 2)
        else:
            win.destroy()
        assert calls[0].is_set()
    finally:
        release.set()
    app.settle()
    if act != "close":
        assert "not found" not in app.status()
        assert all(not win.tree.set(i, rw.STATE) for i in win.tree.get_children())


@pytest.mark.parametrize("answer, changed", [(True, 3), (False, 1), (None, 0)])
def test_find_it_after_the_parent_of_three_studies_moves(app, tmp_path, monkeypatch, answer, changed):
    old, new = tmp_path / "original", tmp_path / "moved"
    names = ["one", "two", "three"]
    for name in names:
        (old / name).mkdir(parents=True)
    file = write(tmp_path / "Lab.jsonl", [entry(old / name, Subject="rat") for name in names])
    old.rename(new)
    app.ctl.registries.open_file(file)
    win = app.open()
    assert "3 not found" in app.status()
    app.search("rat")
    chosen = win.tree.get_children()[app.names().index("two")]
    questions = []
    proposal = study_paths.proposal

    def propose(*args):
        assert threading.current_thread() is not threading.main_thread()
        return proposal(*args)

    monkeypatch.setattr(study_paths, "proposal", propose)
    monkeypatch.setattr(rw.filedialog, "askdirectory", lambda **kw: str(new / "two"))
    monkeypatch.setattr(rw, "_AskOthers", lambda parent, text: questions.append(text) or SimpleNamespace(result=answer))
    menu = row_menu(app, monkeypatch, chosen)
    menu.invoke("Find it...")
    app.settle()
    assert questions == [f"Also point 2 other studies to {new}?"]
    assert paths_in(file) == [str((new if answer or (answer is False and n == "two") else old) / n) for n in names]
    assert win.search_var.get() == "rat" and win.tree.set(win.tree.selection()[0], "basename") == "two"
    if changed:
        assert ("Changed 3 studies." if changed == 3 else "Changed 1 study.") in app.status()
        assert win.tree.set(win.tree.selection()[0], rw.STATE) == ""
    else:
        assert "3 not found" in app.status()


@pytest.mark.parametrize("act", ["finish", "switch", "refresh", "close"])
def test_find_it_while_two_other_paths_are_still_being_checked(app, tmp_path, monkeypatch, act):
    win = app.open()
    first = win.current
    old, new = tmp_path / "original", tmp_path / "moved"
    names = ["one", "two", "three"]
    for name in names:
        (new / name).mkdir(parents=True)
    file = write(tmp_path / "Lab.jsonl", [entry(old / name, Subject=f"rat-{name}") for name in names])
    look, proposal = study_paths.look, study_paths.proposal
    release = threading.Event()
    checks, dialogs, proposals, questions = [], [], [], []

    def delayed(paths, stop):
        if checks:
            yield from look(paths, stop)
            return
        checks.append(stop)
        yield str(old / "two"), study_paths.GONE
        assert release.wait(10)
        for name in ("one", "three"):
            yield str(old / name), study_paths.GONE

    def propose(gone, *args):
        proposals.append(list(gone))
        assert threading.current_thread() is not threading.main_thread()
        return proposal(gone, *args)

    monkeypatch.setattr(study_paths, "look", delayed)
    monkeypatch.setattr(study_paths, "proposal", propose)
    monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **kw: str(file))
    monkeypatch.setattr(rw.filedialog, "askdirectory", lambda **kw: dialogs.append(kw) or str(new / "two"))
    monkeypatch.setattr(rw, "_AskOthers", lambda parent, text: questions.append(text) or SimpleNamespace(result=True))
    try:
        win.actions_menu.invoke("Open a registry file...")
        assert app.pump(lambda: win.current.path == str(file) and "1 not found" in app.status())
        app.search("rat-two")
        assert app.names() == ["two"]
        row_menu(app, monkeypatch).invoke("Find it...")
        assert len(dialogs) == 1 and app.status().startswith("Looking for the other studies...")
        app.search("rat")
        assert len(app.names()) == 3 and not proposals and not questions
        if act == "switch":
            win.switch(first.path)
        elif act == "refresh":
            win.refresh()
        elif act == "close":
            win.destroy()
        assert checks[0].is_set() == (act != "finish")
    finally:
        release.set()
    app.settle()
    if act != "close":
        assert "Looking for the other studies..." not in app.status()
    if act == "finish":
        assert proposals == [[str(old / name) for name in names]]
        assert questions == [f"Also point 2 other studies to {new}?"]
        assert paths_in(file) == [str(new / name) for name in names]
        assert "Changed 3 studies." in app.status()
        assert win.search_var.get() == "rat" and win.tree.set(win.tree.selection()[0], "basename") == "two"
    else:
        assert not proposals and not questions
        assert paths_in(file) == [str(old / name) for name in names]


def test_find_it_for_a_moved_study_folder_ending_in_zip(app, tmp_path, monkeypatch):
    old, new = tmp_path / "original" / "rat.zip", tmp_path / "moved" / "rat.zip"
    old.mkdir(parents=True)
    file = write(tmp_path / "Lab.jsonl", [entry(old)])
    old.parent.rename(new.parent)
    app.ctl.registries.open_file(file)
    win = app.open()
    app.search("original")
    monkeypatch.setattr(rw.filedialog, "askdirectory", lambda **kw: str(new))
    monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **kw: pytest.fail("Expected a folder picker"))
    row_menu(app, monkeypatch).invoke("Find it...")
    app.settle()
    assert paths_in(file) == [str(new)]
    assert win.search_var.get() == "original"
    selected, = win.tree.selection()
    assert win.tree.set(selected, "basename") == "rat.zip" and win.tree.set(selected, rw.STATE) == ""


def test_load_and_find_a_missing_archive_without_a_question(app, tmp_path, monkeypatch):
    file = write(tmp_path / "Lab.jsonl", [entry(tmp_path / "lost" / "a.zip", kind="archive")])
    new = tmp_path / "found.zip"
    new.touch()
    app.ctl.registries.open_file(file)
    win = app.open()
    questions = []
    monkeypatch.setattr(rw, "_AskOthers", lambda *args: questions.append(args))
    monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **kw: str(new))
    monkeypatch.setattr(rw.filedialog, "askdirectory", lambda **kw: pytest.fail("Expected a file picker"))
    app.search("lost")
    row_menu(app, monkeypatch).invoke("Load")
    app.settle()
    assert app.status().startswith("Not found: ") and len(app.status().splitlines()) == 1
    assert not app.ctl.opened and not questions and win.winfo_exists()
    row_menu(app, monkeypatch).invoke("Find it...")
    app.settle()
    assert not questions and paths_in(file) == [str(new)] and "Changed 1 study" in app.status()
    assert win.search_var.get() == "lost" and win.tree.selection() == win.tree.get_children()
    assert len(win.tree.selection()) == 1


def test_find_it_keeps_the_selected_study_when_another_would_be_a_duplicate(app, tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    for name in ("one", "two"):
        (new / name).mkdir(parents=True)
    file = write(tmp_path / "Lab.jsonl", [entry(old / "one"), entry(old / "two"), entry(new / "one")])
    app.ctl.registries.open_file(file)
    win = app.open()
    app.search("two")
    monkeypatch.setattr(rw.filedialog, "askdirectory", lambda **kw: str(new / "two"))
    monkeypatch.setattr(rw, "_AskOthers", lambda *_: SimpleNamespace(result=True))
    row_menu(app, monkeypatch).invoke("Find it...")
    app.settle()
    assert paths_in(file) == [str(old / "one"), str(new / "two"), str(new / "one")]
    assert "Changed 1 study, 1 already listed" in app.status()
    assert win.tree.set(win.tree.selection()[0], "basename") == "two"


def test_an_away_registry_disables_file_and_row_actions(app, monkeypatch):
    win = app.open()
    app.search("s3")
    back = take_away(Path(win.current.path), "missing file")
    assert app.pump(lambda: "cannot be reached" in app.status())
    menu = row_menu(app, monkeypatch)
    for where, label in ((win.actions_menu, "Save as..."), (win.actions_menu, "Export..."),
                         (menu, "Copy to"), (menu, "Find it...")):
        assert str(where.entrycget(label, "state")) == "disabled"
        where.invoke(label)
    assert str(win.actions_menu.entrycget("Import...", "state")) == "normal"
    back()
    assert app.pump(lambda: win.add_button.instate(["!disabled"]))
    assert str(row_menu(app, monkeypatch).entrycget("Find it...", "state")) == "normal"


def test_choosing_the_open_launched_registry_records_it(app, config, tmp_path, monkeypatch):
    file = write(tmp_path / "Lab.jsonl", [entry("/x/y")])
    monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    app.ctl._registries = Registries()
    win = app.open()
    record = config / "viewer" / "datasets.json"
    assert app.switch_labels() and json.loads(record.read_bytes())["registries"] == []  # only that it was read
    win.switch_menu.invoke(0)  # the open one, from the menu
    app.settle()
    record = json.loads(record.read_bytes())
    assert [r["name"] for r in record["registries"]] == ["Lab"] and record["open"] == str(file)
    assert win.switch_button.cget("text") == "Lab" and app.names() == ["y"]


def test_a_new_registry_that_cannot_be_made_leaves_the_open_one(app, monkeypatch):
    def refused(_name):
        raise PermissionError(13, "Permission denied")

    win = app.open()
    monkeypatch.setattr(rw.simpledialog, "askstring", lambda *_args, **_kw: "a")
    monkeypatch.setattr(app.ctl.registries, "create", refused)
    win.actions_menu.invoke("New...")
    app.settle()
    assert win.switch_button.cget("text") == FIRST_NAME and "Not done: Permission denied." in app.status()


@pytest.fixture
def folder(tmp_path):
    for name in ("a_rat", "b_mouse", "c_rat"):
        make_study(tmp_path / "studies" / name, {1: ("FLASH", 1)})
    return tmp_path / "studies"


def found(app):
    tree = app.win.chooser.tree
    return [tree.set(i, "basename") for i in tree.get_children()]


def test_the_selected_ones_of_the_studies_found_are_added(app, folder, monkeypatch):
    monkeypatch.setattr(rw.filedialog, "askdirectory", lambda **_kw: str(folder))
    win = app.open()
    app.ctl.registry_add_paths([folder / "c_rat"], win.current)
    app.settle()
    win._update_add_menu()
    assert str(win.add_menu.entrycget("Read again", "state")) == "disabled"
    before = Path(win.current.path).read_bytes()
    win.add_menu.invoke("Folder of studies...")
    app.settle()
    chooser = win.chooser
    assert sorted(found(app)) == ["a_rat", "b_mouse", "c_rat"]
    assert sorted(s["basename"] for s in chooser.chosen()) == ["a_rat", "b_mouse"]  # all, but the one listed already
    assert {chooser.tree.set(i, "basename"): chooser.tree.set(i, "note") for i in chooser.tree.get_children()} == {
        "a_rat": "", "b_mouse": "", "c_rat": "listed already"}
    assert {chooser.tree.set(i, "subject") for i in chooser.tree.get_children()} == {"synthid"}
    assert chooser.add_button.cget("text") == "Add selected (2)"
    chooser.none_button.invoke()
    app.root.update()
    assert chooser.chosen() == [] and chooser.add_button.instate(["disabled"])
    chooser.search_var.set("rat synthid")
    app.root.update()
    assert sorted(found(app)) == ["a_rat", "c_rat"] and chooser.chosen() == []
    chooser.all_button.invoke()
    app.root.update()
    assert [s["basename"] for s in chooser.chosen()] == ["a_rat"]
    assert Path(win.current.path).read_bytes() == before  # nothing is added yet
    chooser.add_button.invoke()
    app.settle()
    assert not chooser.exists() and len(app.names()) == 5 and "b_mouse" not in app.names()
    assert app.status() == f"Added 1 to {FIRST_NAME}. 5 studies, 1 not found"
    win._update_add_menu()
    win.again_menu.invoke(0)
    app.settle()
    assert [s["basename"] for s in win.chooser.chosen()] == ["b_mouse"]
    win.chooser.cancel_button.invoke()
    app.settle()
    assert len(app.names()) == 5


def test_only_studies_that_are_shown_and_selected_are_added(app, folder):
    make_study(folder / "d_mouse", {1: ("FLASH", 1)})
    win = app.open()
    win.choose_studies(str(folder))
    app.settle()
    chooser = win.chooser

    def chosen():
        return sorted(s["basename"] for s in chooser.chosen())

    def search(text):
        chooser.search_var.set(text)
        app.root.update()

    def line(count, hidden):
        """The button and the line below tell the same."""
        text = chooser.status.cget("text")
        assert chooser.add_button.cget("text") == f"Add selected ({count})" and f"{count} selected" in text
        assert chooser.add_button.instate(["!disabled" if count else "disabled"])
        assert (f"{hidden} more selected, not shown" in text) if hidden else ("not shown" not in text)

    out = next(i for i in chooser.tree.get_children() if chooser.tree.set(i, "basename") == "a_rat")
    chooser.tree.selection_remove(out)  # taken out by hand
    for text, shown in (("rat", ["c_rat"]), ("mouse", ["b_mouse", "d_mouse"]), ("nothing", []),
                        ("", ["b_mouse", "c_rat", "d_mouse"])):  # cleared: the hidden ones count again
        search(text)
        assert chosen() == shown
        line(len(shown), 3 - len(shown))
    assert out not in chooser.tree.selection() and len(chooser.tree.selection()) == 3
    search("mouse")
    first = chooser.tree.get_children()[0]
    left = next(name for name in ("b_mouse", "d_mouse") if name != chooser.tree.set(first, "basename"))
    chooser.tree.selection_remove(first)
    app.root.update()
    line(1, 1)
    chooser.add_button.invoke()  # not c_rat, which the search hides
    app.settle()
    assert [Path(p).name for p in paths_in(win.current.path)][3:] == [left]


def test_select_all_under_a_search_adds_only_what_the_search_shows(app, folder):
    win = app.open()
    win.choose_studies(str(folder))
    app.settle()
    chooser = win.chooser
    chooser.search_var.set("rat")
    chooser.all_button.invoke()
    app.root.update()
    assert chooser.add_button.cget("text") == "Add selected (2)"
    assert "1 more selected, not shown" in chooser.status.cget("text")
    chooser.add_button.invoke()
    app.settle()
    assert sorted(Path(p).name for p in paths_in(win.current.path)[3:]) == ["a_rat", "c_rat"]


def test_choosing_and_adding_do_not_wait_for_the_fields(app, folder, monkeypatch):
    go, read = threading.Event(), registry.read_fields

    def slow(path):
        go.wait(60)
        return read(path)

    monkeypatch.setattr(registry, "read_fields", slow)
    win = app.open()
    win.choose_studies(str(folder))
    try:
        assert app.pump(lambda: len(win.chooser.studies) == 3)
        tree = win.chooser.tree
        win.chooser._own_choice = True  # as after a click
        tree.selection_set([i for i in tree.get_children() if tree.set(i, "basename") != "b_mouse"])
        app.root.update()
        win.chooser.add_button.invoke()
        assert app.pump(lambda: len(app.names()) == 5)
        rows = [i for i in win.tree.get_children() if win.tree.set(i, "basename") == "a_rat"]
        assert win.tree.set(rows[0], "Study.Subject") == ""
    finally:
        go.set()
    app.settle()
    rows = [i for i in win.tree.get_children() if win.tree.set(i, "basename") in ("a_rat", "c_rat")]
    assert [win.tree.set(i, "Study.Subject") for i in rows] == ["synthid"] * 2


def test_cancel_while_the_studies_are_read_adds_nothing(app, folder, monkeypatch):
    go, read = threading.Event(), registry.read_fields
    monkeypatch.setattr(registry, "read_fields", lambda path: go.wait(60) and read(path))
    win = app.open()
    before = Path(win.current.path).read_bytes()
    win.choose_studies(str(folder))
    assert app.pump(lambda: len(win.chooser.studies) == 3)
    win.chooser.cancel_button.invoke()
    go.set()
    app.settle()
    assert not win.chooser.exists() and Path(win.current.path).read_bytes() == before


def test_studies_an_earlier_viewer_did_not_read_are_read_at_the_next_start(app, folder, config):
    registry.add_found([{"path": str(folder / "a_rat")}], config / "viewer" / "registry.jsonl")
    win = app.open()
    assert app.pump(lambda: any(win.tree.set(i, "Study.Subject") == "synthid" for i in win.tree.get_children()))


def test_the_current_session_is_added(app, tmp_path):
    app.ctl.path = make_study(tmp_path / "now", {1: ("FLASH", 1)})
    win = app.open()
    win._update_add_menu()
    win.add_menu.invoke("Current session")
    app.settle()
    assert "now" in app.names()


def _key(app, widget, sequence):
    widget.focus_force()
    app.root.update()
    widget.event_generate(sequence)
    app.root.update()


@pytest.mark.parametrize("how", ["button", "return", "search", "double"])
def test_a_study_is_loaded(app, tmp_path, how):
    win = app.open()
    app.search("s1")
    if how == "button":
        win.load_button.invoke()
    elif how == "return":
        _key(app, win.tree, "<Return>")
    elif how == "search":
        _key(app, win.search_entry, "<Return>")
    else:
        x, y, _w, height = win.tree.bbox(win.tree.get_children()[0])
        for event in ("<ButtonPress-1>", "<ButtonRelease-1>", "<ButtonPress-1>"):
            win.tree.event_generate(event, x=x + 5, y=y + height // 2)
    app.settle()
    assert app.ctl.opened == [tmp_path / "data" / "s1_rat"] and not win.winfo_exists()


def test_a_study_that_cannot_be_loaded_leaves_the_window(app):
    win = app.open()
    app.search("s3")
    win.load_button.invoke()
    app.settle()
    assert app.ctl.opened == [] and app.status().startswith("Not found: ")
    app.search("s1")
    app.ctl.answer = ValueError("no scan in it")
    win.load_button.invoke()
    app.settle()
    assert win.winfo_exists() and "Cannot open s1_rat: no scan in it." in app.status()
    app.ctl.answer = False  # the user kept the present study
    win.load_button.invoke()
    app.settle()
    assert win.winfo_exists()


def test_the_keys(app):
    win = app.open()
    _key(app, win.tree, "<Down>")
    assert win.tree.set(win.tree.selection()[0], "basename") == "s1_rat"
    _key(app, win.tree, "<Control-f>")
    assert app.root.focus_get() is win.search_entry
    _key(app, win.search_entry, "<Down>")
    assert app.root.focus_get() is win.tree
    _key(app, win.tree, "<Escape>")
    assert not win.winfo_exists()


def test_set_columns_are_kept(app, config):
    (config / "config.yaml").write_text(
        "viewer:\n  registry:\n    columns:\n      - {key: path, title: Place, width: 300}\n"
        "      - {key: Study.Subject, title: Who}\n      - {key: num_scans, title: N, hidden: true}\n", encoding="utf-8")
    win = app.open()
    assert list(win.tree.cget("displaycolumns")) == ["path", rw.STATE, "Study.Subject"]
    assert str(win.tree.heading("path", "text")) == "Place" and int(win.tree.column("path", "width")) >= 300


@pytest.mark.parametrize("scaling", [1.0, 1.5, 2.0])
def test_everything_is_whole_at_the_smallest_size(app, scaling, tmp_path, monkeypatch):
    before = float(app.root.tk.call("tk", "scaling"))
    app.root.tk.call("tk", "scaling", scaling * 96 / 72)
    try:
        win = app.open()
        app.scope("all")
        width, height = win._window.minsize()
        win._window.geometry(f"{width}x{height}")
        assert app.pump(lambda: win._window.winfo_width() == width and win._window.winfo_height() == height)
        file = write(tmp_path / "Lab.jsonl", [entry(tmp_path / "data" / "s1_rat")])
        file.write_bytes(file.read_bytes() + b"broken\n")
        monkeypatch.setattr(rw.filedialog, "askopenfilename", lambda **kw: str(file))
        win.actions_menu.invoke("Import...")
        app.settle()
        app.root.update()
        assert app.status() == 'Imported 1 study as "Lab". 1 line left out. 4 studies, 1 not found'
        body = rw.style_font(win.tree, rw.STYLE, "TkDefaultFont")
        need = max(body.measure(text) for text in ("not found", "no answer")) + 8
        assert int(win.tree.column(rw.STATE, "width")) >= need
        right = win._window.winfo_rootx() + width
        bottom = win._window.winfo_rooty() + height
        # the name gives way on a small screen; its menu has it in full
        assert win.switch_button.winfo_ismapped() and win.switch_button.winfo_width() >= 80
        for widget in (win.actions_button, win.remove_button, win.add_button, *win.scope_buttons,
                       win.load_button, win.cancel_button, win.status_label):
            assert widget.winfo_ismapped(), str(widget)
            assert widget.winfo_width() >= widget.winfo_reqwidth(), str(widget)
            assert widget.winfo_height() >= widget.winfo_reqheight(), str(widget)
            assert widget.winfo_rootx() + widget.winfo_width() <= right, str(widget)
            assert widget.winfo_rooty() + widget.winfo_height() <= bottom, str(widget)
        assert win.tree.bbox(win.tree.get_children()[1])  # two rows at least
    finally:
        app.root.tk.call("tk", "scaling", before)


def test_only_the_name_button_narrows_in_a_narrow_window(app):
    """As on a screen that is smaller than the first row, whatever the size of this one."""
    win = app.open()
    top, name = win._window, win.switch_button
    others = (win.actions_button, win.remove_button, win.add_button)
    top.minsize(1, 1)
    need = win.add_button.master.winfo_reqwidth()
    for width, cut in ((need + 60, 0), (need, 0), (need - 60, 60), (need + 60, 0)):
        top.geometry(f"{width}x{top.winfo_height()}")
        assert app.pump(lambda: top.winfo_width() == width)
        app.root.update()
        assert name.winfo_ismapped() and name.winfo_width() == name.winfo_reqwidth() - cut, width
        for widget in others:
            assert widget.winfo_ismapped() and widget.winfo_width() >= widget.winfo_reqwidth(), (width, str(widget))
            assert widget.winfo_rootx() + widget.winfo_width() <= top.winfo_rootx() + width, (width, str(widget))
        assert win.actions_button.winfo_rootx() == name.winfo_rootx() + name.winfo_width() + 6, width
    assert any(label.startswith(FIRST_NAME) for label in app.switch_labels())  # the full name


def test_the_window_closes_while_it_waits(app, monkeypatch):
    release = threading.Event()
    app.settle = lambda: app.root.update()
    monkeypatch.setattr(registry, "_read_file", lambda _path: release.wait(20) and b"")
    win = app.open()
    win.destroy()
    release.set()
    app.pump(lambda: False, 0.3)
    assert not win.winfo_exists()


def test_the_toolbar_button_opens_the_window(gui, config, tmp_path):  # noqa: F811
    top = gui.win.top
    assert top.datasets_tip.text == "Datasets"
    gui.ctrl.on_open_registry()
    window = gui.win._registry_window
    assert window._window.title() == "Datasets"
    assert gui.pump(lambda: window._jobs == 0, 10.0)
    gui.ctrl.on_open_registry()  # the same window again
    assert gui.win._registry_window is window
    assert window.switch_button.cget("text") == FIRST_NAME
