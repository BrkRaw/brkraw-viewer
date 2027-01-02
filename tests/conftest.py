"""Shared pytest fixtures: Tk modal dialogs fail fast instead of blocking a headless run."""

from __future__ import annotations

import importlib
import logging
import os
import re
import sys

import pytest

from tk_close import close_root, is_open

_MESSAGEBOX = (
    "showinfo", "showwarning", "showerror", "askquestion", "askokcancel",
    "askyesno", "askyesnocancel", "askretrycancel",
)
_FILEDIALOG = (
    "askopenfilename", "askopenfilenames", "asksaveasfilename", "askdirectory",
    "askopenfile", "askopenfiles", "asksaveasfile",
)
_SIMPLEDIALOG = ("askstring", "askinteger", "askfloat")


def _blocker(name: str):
    def _fail(*args, **kwargs):
        raise RuntimeError(
            f"{name} was called in a test; a modal dialog would block under xvfb. "
            "Monkeypatch it in the test."
        )

    return _fail


@pytest.fixture(autouse=True)
def _no_unsaved_labels_dialog(monkeypatch):
    """The viewer's own modal question (Save..., Discard, Cancel) fails fast like the Tk dialogs."""
    from brkraw_viewer.ui.windows import unsaved_labels

    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", _blocker("ask_unsaved_labels"))


@pytest.fixture
def rust():
    """The compiled 3D engine; only an absent one skips, one that is broken fails here."""
    try:
        return importlib.import_module("brkraw_viewer._accel")
    except ModuleNotFoundError as exc:
        if exc.name != "brkraw_viewer._accel":
            raise
        pytest.skip("brkraw_viewer._accel is not in the package")


def pytest_configure(config):
    """Register the ``gui`` and ``speed`` markers, and give captured log lines a millisecond time.

    Runs before pytest's logging plugin reads the options.
    """
    config.addinivalue_line("markers", "gui: uses the fixture gui_gate (set at collection, needs a display to run)")
    config.addinivalue_line("markers", "speed: a limit on how fast something is; deselected by default, run with -m speed")
    if not config.getoption("log_format"):
        config.option.log_format = "%(asctime)s.%(msecs)03d %(levelname).1s %(name)s: %(message)s"
    if not config.getoption("log_date_format"):
        config.option.log_date_format = "%H:%M:%S"


@pytest.hookimpl(tryfirst=True)  # before pytest's own -m selection reads the markers
def pytest_collection_modifyitems(config, items):
    """Mark the window tests ``gui``; keep ``realdata`` and ``speed`` tests out unless ``-m`` names them.

    A test is a window test when it uses ``gui_gate``, directly or through another fixture.
    A ``-m`` on the command line replaces the ``-m 'not realdata'`` of pyproject.toml, so the
    ``realdata`` tests are deselected here whenever the ``-m`` expression does not name them.
    ``speed`` tests follow the same rule: a busy computer must not fail the plain run.
    """
    for item in items:
        if "gui_gate" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.gui)
    expression = config.getoption("markexpr") or ""
    left_out = [name for name in ("realdata", "speed") if not re.search(rf"\b{name}\b", expression)]
    dropped = [item for item in items if any(item.get_closest_marker(name) for name in left_out)]
    if dropped:
        items[:] = [item for item in items if item not in dropped]
        config.hook.pytest_deselected(items=dropped)


@pytest.fixture(autouse=True)
def _no_window_left_open(request):
    """Fail a test that leaves a Tk root it made open (and close it, so that the next test is clean).

    Set up before the other function fixtures, so torn down after them. Roots of wider fixtures are
    made before this one starts and are not counted.
    """
    try:
        import tkinter as tk
    except Exception:  # pragma: no cover - Tk unavailable
        yield
        return
    cls = tk.Tk  # a test may replace tk.Tk with a subclass; the original stays patched and restored
    original = cls.__init__
    made = []

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        made.append(self)

    cls.__init__ = init
    try:
        yield
    finally:
        cls.__init__ = original
    left = [root for root in made if is_open(root)]
    for root in left:
        close_root(root)
    if left:
        pytest.fail(f"{request.node.nodeid} left {len(left)} Tk root(s) open")


@pytest.fixture(autouse=True)
def _viewer_debug_lines(caplog):
    """The viewer's DEBUG lines are captured in every test; pytest prints them for a failed test only."""
    for name in ("brkraw.viewer", "brkraw_viewer", "brkraw.manager"):
        caplog.set_level(logging.DEBUG, logger=name)


@pytest.fixture(autouse=True)
def _no_modal_dialogs(monkeypatch):
    try:
        import tkinter
        from tkinter import colorchooser, filedialog, messagebox, simpledialog
    except Exception:  # pragma: no cover - Tk unavailable
        yield
        return
    for mod, names in (
        (messagebox, _MESSAGEBOX),
        (filedialog, _FILEDIALOG),
        (simpledialog, _SIMPLEDIALOG),
    ):
        for n in names:
            if hasattr(mod, n):
                monkeypatch.setattr(mod, n, _blocker(f"{mod.__name__}.{n}"))
    monkeypatch.setattr(colorchooser, "askcolor", _blocker("colorchooser.askcolor"))
    monkeypatch.setattr(tkinter.Misc, "wait_window", _blocker("wait_window"))
    monkeypatch.setattr(tkinter.Misc, "wait_variable", _blocker("wait_variable"))
    yield


@pytest.fixture(autouse=True)
def _dump_stacks_on_hang():
    import faulthandler
    import sys

    faulthandler.dump_traceback_later(100, exit=False, file=sys.stderr)
    yield
    faulthandler.cancel_dump_traceback_later()


@pytest.fixture(autouse=True)
def _desktop_sized_screen(monkeypatch):
    """GUI tests run on a desktop-sized usable area.

    ``xvfb-run`` defaults to a 640x480 screen, and the main window fits itself into the usable
    area, which shrinks it to about 624 px: views a few pixels wide, a side panel that no longer
    fits. The tests assume an ordinary desktop, so the screen query returns one.
    """
    try:
        from brkraw_viewer.app import bootstrap
    except Exception:  # pragma: no cover - viewer not importable here
        return
    monkeypatch.setattr(bootstrap, "usable_area", lambda root: (0, 0, 1920, 1080))


def _display_available() -> bool:
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@pytest.fixture(scope="session")
def gui_gate():
    """Skip a GUI test unless BRKRAW_VIEWER_SMOKE=1 and a display exist (the one shared gate)."""
    if os.environ.get("BRKRAW_VIEWER_SMOKE") != "1":
        pytest.skip("Set BRKRAW_VIEWER_SMOKE=1 to enable GUI tests (run under xvfb-run).")
    if not _display_available():
        pytest.skip("No display available for Tk")


@pytest.fixture(scope="session")
def gui_gate_strict():
    """Like ``gui_gate`` but a missing smoke flag or display is a failure (real-data tests)."""
    if os.environ.get("BRKRAW_VIEWER_SMOKE") != "1":
        pytest.fail("Set BRKRAW_VIEWER_SMOKE=1 to enable GUI tests.")
    if not _display_available():
        pytest.fail("No display available for Tk (run under xvfb-run).")


class TkRoots:
    """Creates withdrawn Tk roots and closes them with ``close_root``."""

    def __init__(self):
        self._roots = []

    def __call__(self):
        import tkinter as tk

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            pytest.skip(f"Tk not available: {exc}")
        root.withdraw()
        self._roots.append(root)
        return root

    def destroy(self, root) -> None:
        if root in self._roots:
            self._roots.remove(root)
        close_root(root)

    def close_all(self) -> None:
        for root in list(self._roots):
            self.destroy(root)


@pytest.fixture
def tk_roots(gui_gate):
    """Shared GUI fixture: ``tk_roots()`` returns a withdrawn Tk root, ``tk_roots.destroy(root)`` ends it."""
    roots = TkRoots()
    yield roots
    roots.close_all()


#: Lines a test wants at the end of the log (measured numbers of a passed test).
REPORT_LINES: list = []


@pytest.hookimpl(trylast=True)
def pytest_terminal_summary(terminalreporter):
    for line in REPORT_LINES:
        terminalreporter.write_line(line)
