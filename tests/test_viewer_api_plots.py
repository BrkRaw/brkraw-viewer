"""viewer_api.plots (notes/specs/viewer-plot-api.md): show() and close() of extension curves."""
from __future__ import annotations

import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: headless controller)
from test_paint_tool_gui import gui  # noqa: F401  (fixture: real Tk window)

X = [0.0, 1.0, 2.0, 3.0]


def _entries():
    return [
        {"value": 1, "name": "A", "colour": (255, 0, 0), "mean": [1, 2, 3, 4], "sem": [0.1] * 4},
        {"value": 2, "name": "B", "colour": None, "mean": [4, 3, 2, 1], "sem": None},
    ]


def test_plot_api_exists_and_bad_lengths_raise(env):
    plots = env.viewer_api.plots
    with pytest.raises(ValueError, match="mean"):
        plots.show("t", X, [{"value": 1, "mean": [1, 2, 3]}])
    with pytest.raises(ValueError, match="sem"):
        plots.show("t", X, [{"value": 1, "mean": X, "sem": [0.0]}])
    with pytest.raises(ValueError, match="colour"):
        plots.show("t", X, [{"value": 1, "mean": X, "colour": (1, 2, 999)}])
    with pytest.raises(ValueError, match="x"):
        plots.show("t", ["a"], [])
    plots.close("never-opened")  # no-op


def test_plot_show_two_entries_in_a_window(gui):
    plots = gui.ctrl.viewer_api.plots
    key = plots.show("Event average", X, _entries())
    assert key == "extension"
    win = plots._wins[key]
    gui.root.update()
    rows = win.list_rows()
    assert [r["value"] for r in rows] == [1, 2]
    assert rows[0]["colour"] == "#ff0000"
    assert len(win.plots()) == 1 and len(win.plots()[0]._ys) == 2
    assert [r[0] for r in win.table_rows()] == ["1", "2"]
    win.set_mode("stack")
    assert len(win.plots()) == 2
    win.set_mode("overlay")
    win.set_visible(2, False)
    assert len(win.plots()[0]._ys) == 1
    # re-show replaces the data in the same window
    assert plots.show("Event average", X, _entries()[:1]) == key
    assert plots._wins[key] is win
    assert [r["value"] for r in win.list_rows()] == [1]
    plots.close(key)
    gui.root.update()
    assert not win.exists()
    assert key not in plots._wins
