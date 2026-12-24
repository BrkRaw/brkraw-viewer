"""The Rust 3D engine stays a dependency of the viewer: its two pins and the platforms that get it."""
from __future__ import annotations

from pathlib import Path

import pytest

try:
    import tomllib
except ImportError:  # Python 3.9 and 3.10
    tomllib = pytest.importorskip("tomli")

ENGINE = "brkraw-viewer-accel"
PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _project() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]


def _pin(requirements: list) -> tuple:
    """``(requirement, marker)`` of the one engine entry in a list of requirement strings."""
    found = [r for r in requirements if r.startswith(ENGINE)]
    assert len(found) == 1, f"expected one {ENGINE} entry, found {found}"
    requirement, _, marker = found[0].partition(";")
    return requirement.strip(), marker.strip()


def test_both_pins_carry_the_viewer_version():
    project = _project()
    want = f"{ENGINE}=={project['version']}"
    assert _pin(project["dependencies"])[0] == want
    assert _pin(project["optional-dependencies"]["accel"]) == (want, "")


def _environment(python: str, system: str, machine: str, implementation: str = "cpython") -> dict:
    return {"python_version": python, "sys_platform": system, "platform_machine": machine,
            "implementation_name": implementation}


WHEEL_TARGETS = (("linux", "x86_64"), ("linux", "aarch64"), ("darwin", "x86_64"), ("darwin", "arm64"),
                 ("win32", "AMD64"))


def test_the_marker_selects_the_wheel_targets_only():
    markers = pytest.importorskip("packaging.markers")
    text = _pin(_project()["dependencies"])[1]
    assert text, "the engine pin has no environment marker"
    marker = markers.Marker(text)
    for system, machine in WHEEL_TARGETS:
        for python in ("3.10", "3.13"):
            assert marker.evaluate(_environment(python, system, machine)), (python, system, machine)
        assert not marker.evaluate(_environment("3.9", system, machine)), ("3.9", system, machine)
        assert not marker.evaluate(_environment("3.10", system, machine, "pypy")), ("pypy", system, machine)
    assert not marker.evaluate(_environment("3.12", "win32", "x86"))
