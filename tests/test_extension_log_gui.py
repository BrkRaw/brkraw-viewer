"""The extension log API (``viewer_api.log`` / ``open_log``) and the shared Log window.

Run only under a display with BRKRAW_VIEWER_SMOKE=1 (use ``xvfb-run``).
"""

from __future__ import annotations

import logging
import queue
import re
import threading

from test_checklist_gui import gui  # noqa: F401  (fixture)

LINE = re.compile(r"^\d\d:\d\d:\d\d \[(\w+)\] (\S+): (.*)$")


def _text(win):
    win.update()
    return win.text.get("1.0", "end").splitlines()


def _pump(gui, win, cond, timeout=3.0):
    return gui.pump(lambda: cond(_text(win)), timeout)


def test_log_from_worker_thread_appears_in_window(gui):
    app = gui.ctrl
    app.viewer_api.open_log()
    win = gui.win._worker_log_window
    assert win is not None and win.title() == "Log"
    t = threading.Thread(target=lambda: app.viewer_api.log("hello from thread", "warning", source="ext"))
    t.start()
    t.join()
    assert _pump(gui, win, lambda lines: any("hello from thread" in x for x in lines))
    line = [x for x in _text(win) if "hello from thread" in x][0]
    m = LINE.match(line)
    assert m and m.group(1) == "WARNING" and m.group(2) == "ext"


def test_default_source_is_caller_package(gui):
    gui.ctrl.viewer_api.log("who am i")
    assert gui.ctrl.log_hub.lines()[-1].endswith("] test_extension_log_gui: who am i")


def test_lines_written_while_closed_show_on_open(gui):
    app = gui.ctrl
    assert gui.win._worker_log_window is None
    app.viewer_api.log("early one")
    app.viewer_api.log("early two", "ERROR", "x")
    app.viewer_api.open_log()
    lines = _text(gui.win._worker_log_window)
    assert [LINE.match(x).group(3) for x in lines if x] == ["early one", "early two"]


def test_cap_of_5000_lines(gui):
    app = gui.ctrl
    for i in range(5003):
        app.viewer_api.log(f"n{i}", source="s")
    kept = app.log_hub.lines()
    assert len(kept) == 5000
    assert kept[0].endswith("s: n3") and kept[-1].endswith("s: n5002")
    app.viewer_api.open_log()
    lines = [x for x in _text(gui.win._worker_log_window) if x]
    assert len(lines) == 5000


def test_open_log_twice_keeps_one_window(gui):
    api = gui.ctrl.viewer_api
    api.open_log()
    first = gui.win._worker_log_window
    api.open_log()
    assert gui.win._worker_log_window is first and first.winfo_exists()


def test_worker_records_still_appear_with_prefix(gui):
    q = queue.Queue()
    gui.ctrl._worker.log_queue = q
    gui.ctrl.viewer_api.open_log()
    win = gui.win._worker_log_window
    q.put(logging.LogRecord("w", logging.INFO, __file__, 1, "convert done", None, None))
    assert _pump(gui, win, lambda lines: any("convert done" in x for x in lines))
    m = LINE.match([x for x in _text(win) if "convert done" in x][0])
    assert m and m.group(1) == "INFO" and m.group(2) == "worker"


def test_clear_and_save_use_kept_lines(gui, tmp_path, monkeypatch):
    from tkinter import filedialog

    app = gui.ctrl
    app.viewer_api.log("keep me", source="s")
    app.viewer_api.open_log()
    win = gui.win._worker_log_window
    out = tmp_path / "log.txt"
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(out))
    win._save()
    assert "s: keep me" in out.read_text()
    win._clear()
    assert [x for x in _text(win) if x] == [] and app.log_hub.lines() == []
