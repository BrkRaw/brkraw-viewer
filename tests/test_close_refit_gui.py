"""Closing the window while a refit is due or runs is silent; the TR value's source is its tooltip.

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1. Events are handled one at a time with a time limit.
"""

from __future__ import annotations

import time
import tkinter as tk

import _tkinter
import pytest

from brkraw_viewer.ui.components.refit import Refit
from brkraw_viewer.ui.main.status_panel import StatusPanel
from test_paint_tool_gui import gui  # noqa: F401  (fixture)

AFTER_CLOSE_S = 1.0  # longer than every short delayed call of the window


def _run(root, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not root.tk.dooneevent(_tkinter.DONT_WAIT):
            time.sleep(0.005)


def _collect_errors(root) -> list:
    errors: list = []
    root.report_callback_exception = lambda exc, value, tb: errors.append(f"{exc.__name__}: {value}")
    root.tk.createcommand("bgerror", lambda message: errors.append(f"Tcl: {message}"))
    return errors


def _prepare(gui, layout: str, background: str) -> None:
    right = gui.right
    right.set_background(background)
    right._layout.set_layout(layout)
    if layout == "2x2":
        right.pane3d.turn_on()
    _run(gui.root, 0.5)


def _delayed_calls(root) -> tuple:
    return root.tk.splitlist(root.tk.call("after", "info"))


CASES = [(layout, "black") for layout in ("2x2", "mosaic")]


@pytest.mark.parametrize("layout,background", CASES)
def test_close_inside_a_refit_is_silent(gui, layout, background):
    _prepare(gui, layout, background)
    root, refit = gui.root, gui.right._refit
    errors = _collect_errors(root)
    inside: list = []

    def close() -> None:
        inside.append(refit.running)
        gui.win._on_close()

    refit.cancel()
    refit.mark()
    root.after_idle(close)  # runs in the update_idletasks() of the refit step
    _run(root, AFTER_CLOSE_S)
    assert inside == [True]
    assert errors == []
    assert not _delayed_calls(root)


@pytest.mark.parametrize("layout,background", CASES)
def test_close_right_after_a_mark_is_silent(gui, layout, background):
    _prepare(gui, layout, background)
    root, right = gui.root, gui.right
    errors = _collect_errors(root)
    # a widget destroyed on its own takes its due refit with it (closing the window would cancel every call anyway)
    part, drawn = tk.Frame(root), []
    refit = Refit(part, lambda: drawn.append(True))
    refit.mark()
    job = refit._job
    assert job in _delayed_calls(root)
    part.destroy()
    assert job not in _delayed_calls(root), "the due refit of a destroyed widget is still scheduled"
    _run(root, AFTER_CLOSE_S)
    assert drawn == [] and errors == []
    gui.win.schedule_poll(lambda: None, 50)
    right.pane3d._on_configure()  # a delayed refit of the 3D cell
    right._refit.mark()
    gui.win._on_close()
    assert not _delayed_calls(root)
    right._refit.mark()  # a late event: nothing is armed
    right._refit.run()
    _run(root, AFTER_CLOSE_S)
    assert errors == []


@pytest.mark.parametrize("fault", [tk.TclError, RuntimeError])
def test_a_fault_inside_a_refit_is_still_raised(gui, fault):
    refit = gui.right._refit

    def draw() -> None:
        raise fault("broken draw")

    refit._draw = draw
    with pytest.raises(fault, match="broken draw"):
        refit.run()
    assert not refit.due and not refit.running


def test_status_value_tooltip(tk_roots):
    panel = StatusPanel(tk_roots())
    panel.set_rows([("TR", "2000 ms", False, "VisuAcqRepetitionTime")])
    assert panel.value_of("TR") == "2000 ms" and panel.tooltip_of("TR") == "VisuAcqRepetitionTime"
    panel.set_rows([("TR", "-", False)])
    assert panel.tooltip_of("TR") == ""
