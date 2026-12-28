"""The ``gui`` marker splits the tests into two stages that together are the whole run.

A copy of conftest.py and pyproject.toml collects a few small files in a temporary folder, in a
new process and without a display: nothing is run, so no window is opened.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent

SAMPLE = """
import pytest


@pytest.fixture
def window(gui_gate):
    pass


@pytest.fixture
def outer(window):
    pass


def test_direct(gui_gate):
    pass


def test_shared_roots(tk_roots):
    pass


def test_through_two_fixtures(outer):
    pass


@pytest.mark.usefixtures("gui_gate")
def test_usefixtures():
    pass


def test_plain():
    pass


def test_strict_gate(gui_gate_strict):
    pass
"""

REALDATA = """
import pytest

pytestmark = pytest.mark.realdata


def test_real_plain():
    pass


def test_real_window(gui_gate):
    pass
"""

SPEED = """
import pytest


@pytest.mark.speed
def test_speed_plain():
    pass


@pytest.mark.speed
def test_speed_window(gui_gate):
    pass


@pytest.mark.speed
@pytest.mark.realdata
def test_speed_real():
    pass
"""

GUI = {"test_direct", "test_shared_roots", "test_through_two_fixtures", "test_usefixtures"}
NOT_GUI = {"test_plain", "test_strict_gate"}
REAL = {"test_real_plain", "test_real_window"}
FAST = {"test_speed_plain", "test_speed_window"}


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("stages")
    shutil.copy(TESTS.parent / "pyproject.toml", root / "pyproject.toml")
    tests = root / "tests"
    tests.mkdir()
    for name in ("conftest.py", "tk_close.py"):
        shutil.copy(TESTS / name, tests / name)
    (tests / "test_sample.py").write_text(SAMPLE, encoding="ascii")
    (tests / "test_sample_real.py").write_text(REALDATA, encoding="ascii")
    (tests / "test_sample_speed.py").write_text(SPEED, encoding="ascii")
    return root


def _collect(root, *args):
    """Names of the tests a ``pytest`` call in ``root`` selects."""
    env = dict(os.environ)
    for name in ("PYTEST_ADDOPTS", "DISPLAY", "WAYLAND_DISPLAY", "BRKRAW_VIEWER_SMOKE"):
        env.pop(name, None)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    # No -q here: the one in pyproject.toml gives one node id per line, a second one only counts per file.
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--strict-markers", "--collect-only"]
    done = subprocess.run(command + list(args), cwd=str(root), env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode in (0, 5), done.stdout + done.stderr  # 5: nothing selected
    return [line.split("::")[-1] for line in done.stdout.splitlines() if "::" in line]


def test_gui_marker_follows_the_fixture(project):
    assert set(_collect(project, "-m", "gui")) == GUI


def test_the_two_stages_are_the_plain_run(project):
    plain = _collect(project)
    gui = _collect(project, "-m", "gui")
    other = _collect(project, "-m", "not gui")
    assert set(plain) == GUI | NOT_GUI
    assert set(other) == NOT_GUI
    assert sorted(gui + other) == sorted(plain)


@pytest.mark.parametrize(
    "expression, expected",
    [
        ("realdata", REAL),
        ("realdata and gui", {"test_real_window"}),
        ("realdata and not gui", {"test_real_plain"}),
        ("not realdata", GUI | NOT_GUI),
    ],
)
def test_an_expression_that_names_realdata_decides(project, expression, expected):
    assert set(_collect(project, "-m", expression)) == expected


@pytest.mark.parametrize(
    "expression, expected",
    [
        ("speed", FAST),
        ("speed and gui", {"test_speed_window"}),
        ("speed and realdata", {"test_speed_real"}),
        ("not speed", GUI | NOT_GUI),
    ],
)
def test_an_expression_that_names_speed_decides(project, expression, expected):
    """The plain run and the two stages hold no speed test (the tests above); ``-m speed`` holds only them."""
    assert set(_collect(project, "-m", expression)) == expected
