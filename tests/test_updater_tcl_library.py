"""macOS: the window of the update also sets TCL_LIBRARY while ``tk.Tk()`` runs.

No display is needed: ``tk.Tk`` is replaced by a function that notes what TCL_LIBRARY was.
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
from pathlib import Path

import pytest

from brkraw_viewer.app.services import updater


@pytest.fixture
def seen(monkeypatch, tmp_path):
    """Each call of ``tk.Tk`` notes TCL_LIBRARY here."""
    notes: list = []
    root = object()

    def fake_tk():
        notes.append(os.environ.get("TCL_LIBRARY"))
        return root

    monkeypatch.setattr(tk, "Tk", fake_tk)
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))
    # set first, so that monkeypatch puts the variable back after the test
    monkeypatch.setenv("TCL_LIBRARY", "")
    monkeypatch.delenv("TCL_LIBRARY")
    return notes, root


def _library(prefix: Path) -> Path:
    return prefix / "lib" / f"tcl{tk.TclVersion}"


def _init_tcl(prefix: Path) -> Path:
    library = _library(prefix)
    library.mkdir(parents=True)
    (library / "init.tcl").write_text("", encoding="utf-8")
    return library


@pytest.mark.parametrize("before", [None, ""])
def test_mac_sets_the_library_and_puts_it_back(seen, monkeypatch, tmp_path, before) -> None:
    notes, root = seen
    library = _init_tcl(tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    if before is not None:
        monkeypatch.setenv("TCL_LIBRARY", before)
    assert updater._new_root() is root
    assert notes == [str(library)]
    assert os.environ.get("TCL_LIBRARY") == before


def test_mac_library_already_set_is_kept(seen, monkeypatch, tmp_path) -> None:
    notes, _root = seen
    _init_tcl(tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("TCL_LIBRARY", "/my/tcl")
    updater._new_root()
    assert notes == ["/my/tcl"]
    assert os.environ["TCL_LIBRARY"] == "/my/tcl"


def test_mac_without_that_init_tcl_is_not_touched(seen, monkeypatch, tmp_path) -> None:
    notes, _root = seen
    _library(tmp_path).mkdir(parents=True)  # the folder alone is not enough
    monkeypatch.setattr(sys, "platform", "darwin")
    updater._new_root()
    assert notes == [None]
    assert "TCL_LIBRARY" not in os.environ


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_other_systems_are_not_touched(seen, monkeypatch, tmp_path, platform) -> None:
    notes, _root = seen
    _init_tcl(tmp_path)
    monkeypatch.setattr(sys, "platform", platform)
    updater._new_root()
    assert notes == [None]
    assert "TCL_LIBRARY" not in os.environ


@pytest.mark.parametrize("before", [None, ""])
def test_mac_error_of_tk_goes_on_and_the_variable_is_as_before(seen, monkeypatch, tmp_path, before) -> None:
    library = _init_tcl(tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    if before is not None:
        monkeypatch.setenv("TCL_LIBRARY", before)
    error = tk.TclError("no window")
    notes: list = []

    def failing_tk():
        notes.append(os.environ.get("TCL_LIBRARY"))
        raise error

    monkeypatch.setattr(tk, "Tk", failing_tk)
    with pytest.raises(tk.TclError) as caught:
        updater._new_root()
    assert caught.value is error
    assert notes == [str(library)]
    assert os.environ.get("TCL_LIBRARY") == before


def test_the_window_makes_its_root_this_way(seen, monkeypatch) -> None:
    class Made(Exception):
        pass

    def new_root():
        raise Made

    monkeypatch.setattr(updater, "_new_root", new_root)
    with pytest.raises(Made):
        updater.Window()
    assert seen[0] == []  # tk.Tk was not called beside it
