"""viewer_api.plots (notes/specs/viewer-plot-api.md): show() and close() of extension curves."""
from __future__ import annotations

import warnings

import pytest

from test_roi_timecourse import env  # noqa: F401  (fixture: headless controller)
from test_paint_tool_gui import gui  # noqa: F401  (fixture: real Tk window)

X = [0.0, 1.0, 2.0, 3.0]


def _entries():
    return [
        {"value": 1, "name": "A", "color": (255, 0, 0), "mean": [1, 2, 3, 4], "sem": [0.1] * 4},
        {"value": 2, "name": "B", "color": None, "mean": [4, 3, 2, 1], "sem": None},
    ]


def test_plot_api_exists_and_bad_lengths_raise(env):
    plots = env.viewer_api.plots
    with pytest.raises(ValueError, match="mean"):
        plots.show("t", X, [{"value": 1, "mean": [1, 2, 3]}])
    with pytest.raises(ValueError, match="sem"):
        plots.show("t", X, [{"value": 1, "mean": X, "sem": [0.0]}])
    with pytest.raises(ValueError, match="color"):
        plots.show("t", X, [{"value": 1, "mean": X, "color": (1, 2, 999)}])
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
    assert rows[0]["color"] == "#ff0000"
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


# ---- event markers (notes/specs/viewer-plot-markers.md) ----

def test_markers_validation(env):
    plots = env.viewer_api.plots
    for bad in (
        [{"end": 1.0}],
        [{"start": "a"}],
        [{"start": 1.0, "end": 1.0}],
        [{"start": 2.0, "end": 1.0}],
        [{"start": float("nan")}],
        [{"start": 1.0, "color": (1, 2, 999)}],
        [{"start": 1.0, "label": 3}],
        [5],
        "x",
    ):
        with pytest.raises(ValueError, match="markers"):
            plots.show("t", X, [{"value": 1, "mean": X}], markers=bad)


def test_markers_color_per_label():
    from brkraw_viewer.app.controller.viewer_api import PlotsAPI
    m = PlotsAPI._markers([
        {"start": 0.5, "label": "a"}, {"start": 1.5, "end": 2.0, "label": "b"},
        {"start": 2.5, "label": "a"}, {"start": 1.0, "label": "c", "color": (1, 2, 3)},
    ])
    assert m[0][2] == m[2][2] and m[0][2] != m[1][2]
    assert m[3][2] == "#010203"
    assert m[0][1] is None and m[1][1] == 2.0
    assert PlotsAPI._markers(None) == []


def test_markers_drawn_clipped_and_csv_unchanged(gui):
    plots = gui.ctrl.viewer_api.plots
    key = plots.show("t", X, _entries())
    base = repr(plots._data[key])  # repr: rows hold NaN sem values (nan != nan)
    win = plots._wins[key]
    gui.root.update()
    assert not win.plots()[0]._canvas.find_withtag("marker")
    plots.show("t", X, _entries(), markers=[
        {"start": 1.0, "label": "line"},               # dashed line
        {"start": 1.5, "end": 2.5, "label": "band"},   # band
        {"start": 10.0, "label": "line"},              # outside: clipped
        {"start": 5.0, "end": 6.0, "label": "band"},   # outside: clipped
        {"start": 2.5, "end": 9.0, "label": "band"},   # partly outside: clipped to range
    ])
    gui.root.update()
    c = win.plots()[0]._canvas
    kinds = [c.type(i) for i in c.find_withtag("marker")]
    assert kinds.count("line") == 1 and kinds.count("rectangle") == 2
    assert len(c.find_withtag("marker_legend")) == 4  # swatch + text per label (two labels)
    assert repr(plots._data[key]) == base  # CSV source unchanged
    plots.close(key)


# ---- the key of API 1.2 (WI-0734) ----

def _old(rgb):
    return {"value": 1, "mean": X, "colour": rgb}


def test_old_color_key_is_still_read_with_one_warning_per_call(gui):
    plots = gui.ctrl.viewer_api.plots
    with pytest.warns(DeprecationWarning, match='"color"') as caught:
        key = plots.show("t", X, [_old((255, 0, 0)), {**_old((0, 255, 0)), "value": 2}],
                         markers=[{"start": 1.0, "colour": (1, 2, 3)}])
    assert len([w for w in caught if w.category is DeprecationWarning]) == 1
    assert [r["color"] for r in plots._wins[key].list_rows()] == ["#ff0000", "#00ff00"]
    plots.close(key)


def test_color_counts_over_the_old_key_and_may_be_text(gui):
    plots = gui.ctrl.viewer_api.plots
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        key = plots.show("t", X, [{**_old((255, 0, 0)), "color": "#0000ff"}])
    assert not [w for w in caught if "plots.show" in str(w.message)]  # the old key was not needed
    assert plots._wins[key].list_rows()[0]["color"] == "#0000ff"
    plots.close(key)


def test_marker_color_keys():
    from brkraw_viewer.app.controller.viewer_api import PlotsAPI
    old_read: list = []
    m = PlotsAPI._markers([{"start": 1.0, "colour": (1, 2, 3), "color": "#040506"}], old_read)
    assert m[0][2] == "#040506" and not old_read
    assert PlotsAPI._markers([{"start": 1.0, "colour": (1, 2, 3)}], old_read)[0][2] == "#010203" and old_read
    with pytest.raises(ValueError, match=r"markers\[0\]\.color"):
        PlotsAPI._markers([{"start": 1.0, "colour": (1, 2, 999)}])
    with pytest.raises(ValueError, match=r"markers\[0\]\.color"):
        PlotsAPI._markers([{"start": 1.0, "color": "red"}])
