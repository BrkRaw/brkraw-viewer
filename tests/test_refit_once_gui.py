"""One refit step: one size change gives one draw of each shown view, and nothing runs at rest.

GUI tests run under Xvfb with BRKRAW_VIEWER_SMOKE=1. Events are handled one at a time with a time limit
(never ``update()``), so a loop of callbacks fails a test and never hangs it.
"""

from __future__ import annotations

import time
import tkinter

import _tkinter
import pytest

from test_paint_tool_gui import gui  # noqa: F401  (fixture)

QUIET_S = 1.0
LIMIT_S = 60.0


def _run(widget, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not widget.tk.dooneevent(_tkinter.DONT_WAIT):
            time.sleep(0.005)


def _views(right) -> list:
    return [right._xz, right._xy, right._zy] + list(right._mosaic.tiles)


def _count(right) -> dict:
    """Count the images put on every view canvas (one per draw) and the runs of the refit step."""
    counts: dict = {"step": 0}
    for vp in _views(right):
        create = vp._canvas.create_image
        counts[vp] = 0

        def counted(*args, _vp=vp, _create=create, **kw):
            counts[_vp] += 1
            return _create(*args, **kw)

        vp._canvas.create_image = counted
    draw = right._refit._draw

    def step():
        counts["step"] += 1
        draw()

    right._refit._draw = step
    return counts


def _settle(right) -> None:
    """Run until the refit step and the draws have been quiet for ``QUIET_S``."""
    end = time.monotonic() + LIMIT_S
    seen = None
    since = time.monotonic()
    while time.monotonic() < end:
        _run(right, 0.1)
        now = [(vp._render_state, vp._rendered_size) for vp in _views(right)]
        if now != seen or right._refit.due:
            seen, since = now, time.monotonic()
        elif time.monotonic() - since >= QUIET_S:
            return
    pytest.fail("the layout never came to rest")


def _watch_size(right) -> list:
    """Collect the new sizes the view host is told about (<Configure>), from now on."""
    host = right._xy.master
    before = (host.winfo_width(), host.winfo_height())
    sizes: list = []

    def configured(event):
        if (event.width, event.height) != before:
            sizes.append((event.width, event.height))

    host.bind("<Configure>", configured, add="+")
    return sizes


def _wait_new_size(right, width: int, sizes: list) -> None:
    """Run until the new window size has reached the views; on a slow computer it arrives late."""
    top = right.winfo_toplevel()
    end = time.monotonic() + LIMIT_S
    while not (top.winfo_width() == width and sizes):
        if time.monotonic() >= end:
            pytest.fail(f"the new size never arrived: window width {top.winfo_width()} (wanted {width}), "
                        f"new view host sizes {sizes}")
        _run(right, 0.1)


def _late(monkeypatch, delay_ms: int) -> None:
    call = tkinter.CallWrapper.__call__

    def slow(self, *args):
        time.sleep(delay_ms / 1000.0)
        return call(self, *args)

    monkeypatch.setattr(tkinter.CallWrapper, "__call__", slow)


def _check_one_draw(right, counts, *, hidden_too: bool = True) -> None:
    shown = right._shown_views()
    assert shown
    for vp in _views(right):
        if vp in shown or hidden_too:  # a view not shown does nothing
            assert counts[vp] == (1 if vp in shown else 0), (vp.debug_name, counts[vp], vp in shown)
        counts[vp] = 0
    counts["step"] = 0
    _run(right, 0.5)
    assert counts["step"] == 0
    assert not any(counts[vp] for vp in _views(right))


@pytest.mark.parametrize("delay_ms", [0, 50, 150])
@pytest.mark.parametrize("layout", ["2x2", "single", "mosaic"])
def test_one_size_change_draws_each_shown_view_once_and_then_nothing_runs(gui, monkeypatch, layout, delay_ms):
    right = gui.right
    right._layout.set_layout(layout)
    _settle(right)
    assert all(vp._render_state is not None for vp in right._shown_views())
    counts = _count(right)
    sizes = _watch_size(right)
    _late(monkeypatch, delay_ms)
    gui.root.geometry("1210x820+0+0")
    _wait_new_size(right, 1210, sizes)
    _settle(right)
    _check_one_draw(right, counts)


@pytest.mark.parametrize("delay_ms", [0, 150])
def test_a_layout_change_draws_each_shown_view_once(gui, monkeypatch, delay_ms):
    right = gui.right
    _settle(right)
    counts = _count(right)
    _late(monkeypatch, delay_ms)
    for layout in ("single", "1x3", "2x2"):
        right._layout.set_layout(layout)
        _settle(right)
        _check_one_draw(right, counts, hidden_too=False)


def test_a_mark_during_the_step_leads_to_one_more_run(gui):
    right = gui.right
    _settle(right)
    runs = []

    def step():
        runs.append(1)
        if len(runs) == 1:
            right._refit.mark()
            right._refit.run()  # no nested run

    right._refit._draw = step
    right._refit.mark()
    _settle(right)
    assert len(runs) == 2
