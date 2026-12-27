"""Load > "ParaVision session..." in the real window; the query is faked, no test needs ParaVision.

Runs only with a display and ``BRKRAW_VIEWER_SMOKE=1`` (use ``xvfb-run``).
"""
from __future__ import annotations

import shutil
import threading

import pytest

from brkraw_viewer.core import pvsession
from brkraw_viewer.ui.components.column_fit import cut_text_at

from synth_study import make_study
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)

LABEL = "ParaVision session..."


class Fake:
    """Stands in for ``pvsession.query``; with ``hold`` it answers only after ``release``."""

    def __init__(self, result, hold=False):
        self.result = result
        self.calls = 0
        self.release = threading.Event()
        if not hold:
            self.release.set()

    def __call__(self):
        self.calls += 1
        assert self.release.wait(20.0)
        return self.result


@pytest.fixture
def app(gui, monkeypatch):  # noqa: F811
    gui.messages, gui.errors, gui.statuses = [], [], []
    monkeypatch.setattr(gui.win, "notify_warning", lambda title, message: gui.messages.append((title, message)))
    set_status = gui.win.set_status
    monkeypatch.setattr(gui.win, "set_status", lambda text: (gui.statuses.append(text), set_status(text)))
    gui.root.report_callback_exception = lambda *args: gui.errors.append(args)
    yield gui
    assert gui.errors == []


def _fake(monkeypatch, result, hold=False):
    fake = Fake(result, hold)
    monkeypatch.setattr(pvsession, "query", fake)
    return fake


def _answered(app):
    app.win.top.load_menu.invoke(LABEL)
    assert app.pump(lambda: app.ctrl._pv_answer is None, 10.0)
    app.root.update()


def _datasets(*items):
    return pvsession.PvSession(pvsession.DATASETS, tuple(pvsession.PvDataset(str(p), s, r) for p, s, r in items), "me")


def _study(tmp_path, name="pv_study"):
    root = make_study(tmp_path / name, {1: ("FLASH", 3), 2: ("EPI", 3)})
    shutil.copytree(root / "2" / "pdata" / "1", root / "2" / "pdata" / "2")
    return root


def _loaded(app):
    state = app.ctrl.state.dataset
    return (str(state.path), state.selected_scan_id, state.selected_reco_id)


def test_the_entry_follows_the_archive_entry(app):
    menu = app.win.top.load_menu
    archive = menu.index("Archive File (.zip/.PvDatasets)...")
    assert menu.index(LABEL) == archive + 1


@pytest.mark.parametrize("status, words", [
    (pvsession.NO_PARAVISION, ["no ParaVision on this computer"]),
    (pvsession.UNREACHABLE, ["cannot be reached", "Is it running", "this account (the-account)", "same account"]),
    (pvsession.NO_DATASET, ["running", "no dataset is open"]),
])
def test_each_case_has_its_own_message(app, monkeypatch, status, words):
    before = _loaded(app)
    _fake(monkeypatch, pvsession.PvSession(status, user="the-account"))
    _answered(app)
    [(title, message)] = app.messages
    assert title == "ParaVision session"
    for word in words:
        assert word in message
    assert _loaded(app) == before and app.win._pv_window is None


@pytest.mark.parametrize("running, words, absent", [
    (True, "A ParaVision of this account (the-account) is running, but it does not answer.", "Is it running"),
    (False, "No ParaVision is running under this account (the-account).", "does not answer"),
])
def test_the_unreachable_message_says_whether_paravision_runs(app, monkeypatch, running, words, absent):
    _fake(monkeypatch, pvsession.PvSession(
        pvsession.UNREACHABLE, user="the-account", details="/opt/PV-1 (installed), probe: exit code 1",
        running=running, others=("operator",),
    ))
    _answered(app)
    [(_, message)] = app.messages
    assert words in message and absent not in message
    assert "another account is running: operator." in message
    assert message.endswith("What was tried:\n/opt/PV-1 (installed), probe: exit code 1")


def test_a_query_that_fails_gives_a_message(app, monkeypatch):
    def broken():
        raise ValueError("odd listing")

    monkeypatch.setattr(pvsession, "query", broken)
    _answered(app)
    [(_, message)] = app.messages
    assert "odd listing" in message


def test_one_dataset_is_loaded_with_its_scan_and_reco(app, monkeypatch, tmp_path):
    study = _study(tmp_path)
    _fake(monkeypatch, _datasets((study, 2, 2)))
    _answered(app)
    assert _loaded(app) == (str(study), 2, 2)
    assert app.messages == [] and app.win._pv_window is None


def _choice(app, monkeypatch, tmp_path):
    study = _study(tmp_path)
    _fake(monkeypatch, _datasets((study, 1, 1), (study, 2, 2)))
    before = _loaded(app)
    _answered(app)
    window = app.win._pv_window
    assert window is not None and window.winfo_exists() and _loaded(app) == before
    rows = [tuple(str(v) for v in window.tree.item(i, "values")) for i in window.tree.get_children()]
    assert rows == [(str(study), "1", "1"), (str(study), "2", "2")]
    assert [str(window.tree.heading(c, "text")) for c in ("study", "scan", "reco")] == ["Study", "Scan", "Reco"]
    return window, study, before


def _key(app, window, sequence):
    window.tree.focus_force()
    app.root.update()
    window.tree.event_generate(sequence)
    app.root.update()


@pytest.mark.parametrize("how", ["return", "button", "double"])
def test_several_datasets_load_the_chosen_row(app, monkeypatch, tmp_path, how):
    window, study, _ = _choice(app, monkeypatch, tmp_path)
    window.tree.selection_set("1")
    if how == "return":
        _key(app, window, "<Return>")
    elif how == "button":
        window.open_button.invoke()
    else:
        assert app.pump(lambda: bool(window.tree.bbox("1")), 5.0)
        x, y, _, height = window.tree.bbox("1")
        window.tree.event_generate("<ButtonPress-1>", x=x + 5, y=y + height // 2)
        window.tree.event_generate("<ButtonRelease-1>", x=x + 5, y=y + height // 2)
        window.tree.event_generate("<ButtonPress-1>", x=x + 5, y=y + height // 2)
    app.root.update()
    assert not window.winfo_exists()
    assert _loaded(app) == (str(study), 2, 2)


@pytest.mark.parametrize("how", ["escape", "button"])
def test_the_choice_is_closed_without_loading(app, monkeypatch, tmp_path, how):
    window, _, before = _choice(app, monkeypatch, tmp_path)
    if how == "escape":
        _key(app, window, "<Escape>")
    else:
        window.cancel_button.invoke()
    app.root.update()
    assert not window.winfo_exists() and _loaded(app) == before


def test_a_long_path_has_a_tooltip(app, monkeypatch, tmp_path):
    path = "/opt/data/" + "/".join(["a_long_folder_name_of_a_study"] * 6)
    _fake(monkeypatch, _datasets((path, 1, 1), ("/b", 2, 1)))
    _answered(app)
    tree = app.win._pv_window.tree
    assert app.pump(lambda: bool(tree.bbox("0", "study")), 5.0)
    x, y, _, height = tree.bbox("0", "study")
    assert cut_text_at(tree, x + 5, y + height // 2) == path
    assert app.win._pv_window.tip.text_at(x + 5, y + height // 2) == path


@pytest.mark.parametrize("missing", [True, False])
def test_a_dataset_that_cannot_be_read_gives_a_message_with_its_path(app, monkeypatch, tmp_path, missing):
    study = tmp_path / "gone" if missing else _study(tmp_path)
    if not missing:
        def refuse(path):
            raise PermissionError("not permitted")

        monkeypatch.setattr(app.ctrl, "action_open_dataset", refuse)
    _fake(monkeypatch, _datasets((study, 1, 1)))
    _answered(app)
    [(_, message)] = app.messages
    assert str(study) in message and "Traceback" not in message


def test_a_second_press_starts_nothing_and_the_window_stays_usable(app, monkeypatch):
    fake = _fake(monkeypatch, pvsession.PvSession(pvsession.NO_DATASET), hold=True)
    app.win.top.load_menu.invoke(LABEL)
    first = app.ctrl._pv_thread
    assert "Asking ParaVision" in app.statuses[-1]
    app.pump(lambda: False, limit=0.3)  # the event loop runs while the query waits
    app.win.top.load_menu.invoke(LABEL)
    assert app.ctrl._pv_thread is first
    fake.release.set()
    assert app.pump(lambda: app.ctrl._pv_answer is None, 10.0)
    assert fake.calls == 1 and len(app.messages) == 1


def test_closing_the_window_during_the_query_gives_no_error(app, monkeypatch):
    fake = _fake(monkeypatch, pvsession.PvSession(pvsession.NO_DATASET), hold=True)
    thread_errors = []
    monkeypatch.setattr(threading, "excepthook", thread_errors.append)
    app.win.top.load_menu.invoke(LABEL)
    app.pump(lambda: False, limit=0.3)
    app.win._on_close()
    fake.release.set()
    app.ctrl._pv_thread.join(10.0)
    assert not app.ctrl._pv_thread.is_alive()
    app.ctrl._poll_pv_session()  # a poll still pending does nothing
    assert app.messages == [] and thread_errors == []
