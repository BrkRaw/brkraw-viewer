"""The debug log: the switch, the rotating file, what a line costs when off, and what a failed test shows."""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from brkraw_viewer import cli_viewer
from brkraw_viewer.app.services.worker_manager import WorkerManager
from brkraw_viewer.utils import debug_log
from test_paint_tool_gui import gui  # noqa: F401  (fixture: window on a 4D phantom)


@pytest.fixture
def switched_off():
    """Every test here ends with the log switched off again."""
    debug_log.disable()
    yield
    debug_log.disable()


def _launch(monkeypatch, argv):
    """``brkraw viewer <argv>`` without a window: what ``run_app`` got and how often the log was switched on."""
    got, enabled = {}, []
    monkeypatch.setattr(cli_viewer, "run_app", lambda **kw: got.update(kw))
    monkeypatch.setattr(debug_log, "enable", lambda *a, **k: enabled.append(1))
    for name in ("BRKRAW_PATH", "BRKRAW_SCAN_ID", "BRKRAW_RECO_ID"):
        monkeypatch.delenv(name, raising=False)
    parser = argparse.ArgumentParser()
    cli_viewer.register(parser.add_subparsers())
    args = parser.parse_args(["viewer", *argv])
    assert args.func(args) == 0
    return got["debug"], len(enabled)


@pytest.mark.parametrize(
    "argv, env, on",
    [([], None, False), ([], "0", False), (["--debug"], None, True), ([], "1", True)],
)
def test_the_switch(monkeypatch, argv, env, on):
    if env is None:
        monkeypatch.delenv(debug_log.ENV_DEBUG, raising=False)
    else:
        monkeypatch.setenv(debug_log.ENV_DEBUG, env)
    assert _launch(monkeypatch, argv) == (on, 1 if on else 0)


def test_on_writes_to_the_terminal_and_the_file_and_off_restores(tmp_path, switched_off):
    before = {n: (logging.getLogger(n).level, logging.getLogger(n).propagate) for n in debug_log.LOGGERS}
    stream = io.StringIO()
    path = debug_log.enable(tmp_path, stream=stream)
    assert path == tmp_path / "viewer" / "logs" / "viewer-debug.log"
    assert debug_log.enable(tmp_path) == path  # a second switch adds no handler
    logging.getLogger("brkraw_viewer.app.controller.viewer").debug("from a module logger")
    debug_log.event("xy", "render ms=%.1f", 2.0)
    for text in (stream.getvalue(), path.read_text(encoding="utf-8")):
        assert text.count("from a module logger") == 1
        assert text.count("brkraw.viewer.event: xy: render ms=2.0") == 1
        assert all(line[2] == ":" and line[8] == "." and line[9:12].isdigit() for line in text.splitlines())
    debug_log.disable()
    assert {n: (logging.getLogger(n).level, logging.getLogger(n).propagate) for n in debug_log.LOGGERS} == before


def test_the_file_rotates_within_three_files(tmp_path, switched_off):
    assert (debug_log.MAX_BYTES, debug_log.BACKUPS) == (2 * 1024 * 1024, 2)
    path = debug_log.enable(tmp_path, stream=io.StringIO(), max_bytes=500)
    for n in range(200):
        debug_log.event("xy", "line %d", n)
    files = sorted(path.parent.iterdir())
    assert [f.name for f in files] == ["viewer-debug.log", "viewer-debug.log.1", "viewer-debug.log.2"]
    assert all(f.stat().st_size <= 500 for f in files)


def test_a_traceback_keeps_the_type_and_drops_the_message(tmp_path, switched_off):
    stream = io.StringIO()
    debug_log.enable(tmp_path, stream=stream)
    try:
        raise OSError("/data/subject-name/2dseq")
    except OSError:
        logging.getLogger("brkraw.viewer").debug("read failed", exc_info=True)
    text = stream.getvalue()
    assert "Traceback:" in text and text.rstrip().endswith("OSError")  # no "OSError: <path>" line
    assert "OSError: /data" not in text


POSIX = "/data/John Doe/20260101_study"
WINDOWS = "C:\\data\\Doe\\study"
UNC = "\\\\filer7\\John Doe\\20260101_study"


@pytest.mark.parametrize("dataset", [POSIX, WINDOWS, UNC, "~/John Doe/20260101_study"])
def test_no_dataset_path_reaches_the_file(tmp_path, switched_off, dataset):
    class Reader:
        def read(self):
            raise OSError(2, "gone", dataset)

    path = debug_log.enable(tmp_path, stream=io.StringIO())
    logger = logging.getLogger("brkraw.viewer")
    error = OSError(dataset)
    logger.debug("as an argument %s", error)
    logger.debug("in a mapping %(error)s", {"error": error})
    logger.debug(error)
    debug_log.event("load", "failed: %s", error)
    logger.debug(f"in an f-string {dataset}")
    logger.debug(f"quoted {dataset!r} then more")
    logger.debug("as a string argument %s", dataset)
    try:
        json.load(Reader())
    except OSError:
        logger.debug("as exc_info", exc_info=True)
    text = path.read_text(encoding="utf-8")
    for part in ("John", "Doe", "20260101", "study", "filer7"):
        assert part not in text, text
    assert "as an argument OSError" in text and "in a mapping OSError" in text
    assert "load: failed: OSError" in text and "in an f-string <path>" in text
    assert "then more" in text
    assert f'File "{json.__file__}"' in text, text  # a library frame keeps its file name
    assert 'File "<path>"' in text, text  # this test file is not one


def test_source_files_and_the_log_file_keep_their_paths(tmp_path, tk_roots, switched_off):
    stream = io.StringIO()
    path = debug_log.enable(tmp_path, stream=stream)
    debug_log.start_line(tk_roots(), path)
    logging.getLogger("brkraw.viewer").debug('File "%s", line 1; %s:12: note', debug_log.__file__, json.__file__)
    logging.getLogger("brkraw.viewer").debug("mm/px 1 / 2, not a path")
    text = stream.getvalue()
    assert f"log={path}" in text
    assert f'File "{debug_log.__file__}", line 1; {json.__file__}:12: note' in text
    assert "mm/px 1 / 2, not a path" in text and "<path>" not in text


def test_a_disabled_line_builds_no_string(caplog, switched_off):
    built = []

    class Costly:
        def __str__(self):
            built.append(1)
            return "costly"

    caplog.set_level(logging.WARNING, logger="brkraw.viewer")
    assert not debug_log.on()
    debug_log.event("xy", "value=%s", Costly())
    assert built == []


def test_load_start_and_end_name_scan_reco_and_time(caplog):
    class Request:
        job_id, scan_id, reco_id, hook_name, path = "viewer-load-1", 3, 1, "some-hook", "/data/subject-name"

    manager = WorkerManager.__new__(WorkerManager)
    manager._log_request(Request())
    manager._log_result(SimpleNamespace(job_id="viewer-load-1", error=None))
    start, end = [r.getMessage() for r in caplog.records if r.name == "brkraw.viewer.event"]
    assert "start Request job=viewer-load-1 scan=3 reco=1" in start and "hook=some-hook" in start
    assert "subject-name" not in start
    assert end.startswith("worker: end SimpleNamespace job=viewer-load-1 ms=") and "ms=-1" not in end


def test_the_start_line(tmp_path, tk_roots, caplog):
    debug_log.start_line(tk_roots(), tmp_path / "viewer-debug.log")
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("start: "))
    for key in ("viewer=", "brkraw=", "python=", "tk=", "fonts=", "screen=", "log="):
        assert key in line
    assert "unknown" not in line.split("tk=")[1].split(" log=")[0]


def test_a_failed_test_prints_the_debug_lines_and_a_passed_one_does_not(tmp_path):
    shutil.copy(Path(__file__).with_name("conftest.py"), tmp_path / "conftest.py")
    shutil.copy(Path(__file__).with_name("tk_close.py"), tmp_path / "tk_close.py")
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_two.py").write_text(
        "import logging\n"
        "def test_bad():\n"
        "    logging.getLogger('brkraw.viewer.event').debug('line-of-the-failed-test')\n"
        "    assert False\n"
        "def test_good():\n"
        "    logging.getLogger('brkraw_viewer.x').debug('line-of-the-passed-test')\n"
    )
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", str(tmp_path)],
        cwd=tmp_path, capture_output=True, text=True, timeout=120,
        env={k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"},
    ).stdout
    assert "1 failed, 1 passed" in out, out
    assert "D brkraw.viewer.event: line-of-the-failed-test" in out, out
    assert "line-of-the-passed-test" not in out, out


def test_a_slow_view_switch_leaves_armed_fired_configured_in_the_log(gui, monkeypatch, caplog, tmp_path):
    right = gui.right
    assert gui.pump(lambda: all(v._render_state is not None for v in gui.views.values()), 5.0)
    gui.pump(lambda: False, 0.5)  # the start-up refits are done
    caplog.clear()
    right._layout.toggles.buttons["single"].event_generate("<Button-1>")

    def lines():
        return [r.getMessage() for r in caplog.records if r.name == "brkraw.viewer.event"]

    def first(text, after=-1):
        return next((i for i, m in enumerate(lines()) if i > after and text in m), None)

    def sequence():
        armed = first("viewer-host: refit armed")
        fired = None if armed is None else first("viewer-host: refit fired", armed)
        return fired is not None and first("xy: configure ") is not None

    assert gui.pump(sequence, 5.0), lines()
    for text in ("layout: change layout=single", "shared-scale: mm_per_px=", "xy: render canvas="):
        assert gui.pump(lambda: first(text) is not None, 5.0), (text, lines())
    assert not any(str(tmp_path) in m for m in lines())
