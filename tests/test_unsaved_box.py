"""The question about unsaved labels with "Keep for next time", and the window of earlier work (U1 to U8, V1).

The studies and the controller are those of tests/test_keep_store_rois.py; the kept work goes to a temporary
``BRKRAW_CONFIG_HOME``. The last tests use a real window (``BRKRAW_VIEWER_SMOKE=1``, use Xvfb).

Clauses: U1, U3, U4 test_each_step_with_each_answer, test_a_canceled_file_dialog_keeps_the_study;
U3 test_a_failing_disk_at_keep; U5 test_keep_is_not_offered_with_the_setting_off,
test_keep_is_not_offered_in_another_window, test_keep_is_not_offered_over_newer_work,
test_keep_is_not_offered_for_the_empty_layer_of_a_paint_tool, test_a_file_shown_over_the_study,
test_keep_of_the_layers_behind_a_shown_file (U5 last save failed: test_a_failing_disk_at_keep);
U6 test_the_other_steps_ask_with_three_answers; U7 test_a_question_that_knows_no_keep;
U2, U8 test_the_box, test_the_box_keys; V1 test_the_newest_readable_state_is_selected;
P3 test_the_question_opens_over_its_window.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog

import numpy as np
import pytest

from brkraw_viewer.app.services import work_store
from brkraw_viewer.ui.windows import unsaved_labels
from test_keep_store_labels import _labels, _paint
from test_keep_store_rois import _open, _poll, _work, make  # noqa: F401
from test_layer_safety import _nifti
from test_roi_timecourse import env  # noqa: F401  (used by ``make``)

STEPS = ["window", "close", "open", "image"]
# The real functions, taken at import: conftest.py replaces both in every test.
_ASK = unsaved_labels.ask_unsaved_labels
_WAIT_WINDOW = tk.Misc.wait_window


def _box(monkeypatch, tmp_path, answer):
    """The question answers ``answer``; returns what was asked as ``(names, keep offered)``."""
    asked = []

    def ask(parent, names, *, keep=False):
        asked.append((list(names), keep))
        return answer

    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels", ask)
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: str(tmp_path / "saved.nii.gz"))
    return asked


def _go(ctrl, step, tmp_path):
    """The study goes; True when it went."""
    if step == "window":
        if not ctrl.on_confirm_close():
            return False
        ctrl._keep_leave()
        return True
    if step == "close":
        ctrl.action_close_dataset()
    elif step == "open":
        return ctrl.action_open_dataset(tmp_path / "two")
    else:
        ctrl.open_external(np.ones((10, 8, 4), np.float32), np.eye(4), name="image")
    return not ctrl.state.dataset.is_open


@pytest.mark.parametrize("answer", ["keep", "save", "discard", "cancel"])
@pytest.mark.parametrize("step", STEPS)
def test_each_step_with_each_answer(make, tmp_path, monkeypatch, step, answer):
    asked = _box(monkeypatch, tmp_path, answer)
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    name, voxels = ctrl._layers.get(lid).name, ctrl._layer_data[lid].copy()
    went = _go(ctrl, step, tmp_path)
    assert asked == [([name], True)]  # once, also where one step closes the dataset on its way
    assert went is (answer != "cancel")
    assert (tmp_path / "saved.nii.gz").is_file() is (answer == "save")
    if answer == "cancel":
        assert _labels(ctrl) == [lid] and lid in ctrl._layer_dirty
        ctrl._layer_dirty.clear()
        return
    ctrl._keep_leave()
    again = _open(make(), tmp_path)
    if answer == "discard":
        assert _labels(again) == []
        return
    assert _labels(again) == [lid] and np.array_equal(again._layer_data[lid], voxels)
    assert (lid in again._layer_dirty) is (answer == "keep")
    again._layer_dirty.clear()


def test_a_canceled_file_dialog_keeps_the_study(make, tmp_path, monkeypatch):
    _box(monkeypatch, tmp_path, "save")
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **kw: "")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    ctrl.action_close_dataset()
    assert ctrl.state.dataset.is_open and lid in ctrl._layer_dirty
    ctrl._layer_dirty.clear()


def test_a_failing_disk_at_keep(make, tmp_path, monkeypatch):
    asked = _box(monkeypatch, tmp_path, "keep")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)

    def full(*_a, **_kw):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(work_store, "_write_file", full)
        ctrl.action_close_dataset()
        assert ctrl.state.dataset.is_open and _labels(ctrl) == [lid] and lid in ctrl._layer_dirty
        said = [line for line in ctrl._view.status if line.startswith("Not kept for next time")]
        assert said and "disk full" in said[-1]
        ctrl.action_close_dataset()  # the last save failed: no such offer
    assert [keep for _names, keep in asked] == [True, False]
    assert ctrl.state.dataset.is_open
    ctrl._layer_dirty.clear()


def _asked_at_close(ctrl, asked):
    ctrl.action_close_dataset()
    assert not ctrl.state.dataset.is_open
    return [keep for _names, keep in asked]


def test_keep_is_not_offered_with_the_setting_off(make, tmp_path, monkeypatch):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "config.yaml").write_text("viewer:\n  work:\n    keep: no\n", encoding="utf-8")
    asked = _box(monkeypatch, tmp_path, "discard")
    ctrl = _open(make(), tmp_path)
    _paint(ctrl)
    assert _asked_at_close(ctrl, asked) == [False]


@pytest.mark.parametrize("when", ["at the opening", "after the opening"])
def test_keep_is_not_offered_in_another_window(make, tmp_path, monkeypatch, when):
    asked = _box(monkeypatch, tmp_path, "discard")
    if when == "at the opening":
        first = _open(make(), tmp_path)
        _paint(first)
        _poll(first)
        second = _open(make(), tmp_path)
    else:
        second = _open(make(), tmp_path)
        first = _open(make(), tmp_path)
        _paint(first)
        _poll(first)
    _paint(second)
    assert _asked_at_close(second, asked) == [False]
    first._layer_dirty.clear()


def test_keep_is_not_offered_over_newer_work(make, tmp_path, monkeypatch):
    _work(tmp_path).mkdir(parents=True)
    (_work(tmp_path) / "work.json").write_text('{"version": 99}')
    asked = _box(monkeypatch, tmp_path, "discard")
    ctrl = _open(make(), tmp_path)
    _paint(ctrl)
    assert _asked_at_close(ctrl, asked) == [False]


def test_keep_is_not_offered_for_the_empty_layer_of_a_paint_tool(make, tmp_path, monkeypatch):
    asked = _box(monkeypatch, tmp_path, "discard")
    ctrl = _open(make(), tmp_path)
    lid = ctrl.on_viewer_paint_new_layer()
    ctrl.on_viewer_paint_auto_layer(lid)
    ctrl._layer_dirty.add(lid)  # painted and erased again
    assert _asked_at_close(ctrl, asked) == [False]


def test_a_file_shown_over_the_study(make, tmp_path, monkeypatch):
    asked = _box(monkeypatch, tmp_path, "cancel")
    ctrl = _open(make(), tmp_path)
    _paint(ctrl)
    _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    _paint(ctrl)
    assert not ctrl.on_confirm_close()
    (names, keep), = asked
    assert len(names) == 2 and keep is False  # a layer of the file is named: it is not kept
    _box(monkeypatch, tmp_path, "discard")
    ctrl.action_select_scan(1)
    ctrl._layer_dirty.clear()


@pytest.mark.parametrize("step", ["window", "close"])
def test_keep_of_the_layers_behind_a_shown_file(make, tmp_path, monkeypatch, step):
    asked = _box(monkeypatch, tmp_path, "keep")
    ctrl = _open(make(), tmp_path)
    lid = _paint(ctrl)
    voxels = ctrl._layer_data[lid].copy()
    _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
    ctrl.nifti_show(tmp_path / "a.nii.gz")
    if step == "window":
        assert _go(ctrl, step, tmp_path)
    else:
        ctrl.action_close_dataset()  # the file stays the image
        assert not ctrl.state.dataset.is_open and ctrl.external_mode
    assert [keep for _names, keep in asked] == [True]
    ctrl._keep_leave()
    again = _open(make(), tmp_path)
    assert _labels(again) == [lid] and np.array_equal(again._layer_data[lid], voxels)
    again._layer_dirty.clear()


@pytest.mark.parametrize("step", ["delete", "close file", "space"])
def test_the_other_steps_ask_with_three_answers(make, tmp_path, monkeypatch, step):
    asked = _box(monkeypatch, tmp_path, "cancel")
    ctrl = _open(make(), tmp_path)
    if step == "close file":
        _nifti(tmp_path / "a.nii.gz", np.ones((10, 8, 4), np.float32), np.eye(4))
        ctrl.nifti_show(tmp_path / "a.nii.gz")
    lid = _paint(ctrl)
    if step == "delete":
        assert not ctrl._remove_layer(lid)
    elif step == "close file":
        ctrl.close_external()
    else:
        monkeypatch.setattr(ctrl, "_space_link", lambda *_a: None)
        assert ctrl.on_viewer_space_change("raw") is False
    assert [keep for _names, keep in asked] == [False] and lid in ctrl._layers.ids()
    ctrl._layer_dirty.clear()


def test_a_question_that_knows_no_keep(make, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(unsaved_labels, "ask_unsaved_labels",
                        lambda parent, names: asked.append(names) or "discard")
    ctrl = _open(make(), tmp_path)
    _paint(ctrl)
    ctrl.action_close_dataset()
    assert len(asked) == 1 and not ctrl.state.dataset.is_open


# ----- real window -----


def _buttons(top):
    found = [w for row in top.winfo_children() for w in row.winfo_children()]
    return {str(w.cget("text")): w for w in found}


def _inside(widget, top):
    assert widget.winfo_ismapped(), widget
    assert widget.winfo_width() >= widget.winfo_reqwidth(), widget
    assert widget.winfo_height() >= widget.winfo_reqheight(), widget
    for start, size in (("winfo_rootx", "winfo_width"), ("winfo_rooty", "winfo_height")):
        low, first = getattr(top, start)(), getattr(widget, start)()
        assert low <= first and first + getattr(widget, size)() <= low + getattr(top, size)(), widget


@pytest.fixture
def root(gui_gate):
    import tkinter as tk

    from tk_close import close_root

    out = tk.Tk()
    try:
        yield out
    finally:
        close_root(out)


@pytest.mark.parametrize("count,length", [(1, 8), (12, 8), (1, 300), (12, 80)])
def test_the_box(root, count, length):
    names = [f"layer {i} " + "x" * length for i in range(count)]
    top, _answer = unsaved_labels.build_dialog(root, names, keep=True)
    root.update()
    (label,) = [w for w in top.winfo_children() if w.winfo_class() == "TLabel"]
    text = str(label.cget("text"))
    assert text.startswith(f"Labels not saved to a file: {names[0]}")
    assert text.endswith("\n\nKept for next time, they are there again when this study is opened again. "
                         "Discard removes them for good.")
    assert (f" and {count - 8} more\n" in text) is (count > 8)
    assert (names[-1] in text) is (count <= 8)
    buttons = _buttons(top)
    order = sorted(buttons, key=lambda name: buttons[name].winfo_rootx())
    assert order == ["Keep for next time", "Save to file...", "Discard", "Cancel"]
    assert str(buttons["Keep for next time"].cget("default")) == "active"
    assert top.focus_lastfor() is buttons["Keep for next time"]
    _inside(label, top)
    boxes = [(buttons[name].winfo_rootx(), buttons[name].winfo_width()) for name in order]
    assert all(x + w <= u for (x, w), (u, _) in zip(boxes, boxes[1:]))
    for button in buttons.values():
        _inside(button, top)
    top.destroy()


@pytest.mark.parametrize("way,expected", [("Return", "keep"), ("Return on Discard", "discard"),
                                          ("Escape", "cancel"), ("x", "cancel"), ("Keep for next time", "keep"),
                                          ("Save to file...", "save"), ("Discard", "discard"),
                                          ("Cancel", "cancel")])
def test_the_box_keys(root, way, expected):
    top, answer = unsaved_labels.build_dialog(root, ["Label 1"], keep=True)
    root.update()
    buttons = _buttons(top)
    if way.startswith("Return") or way == "Escape":
        target = buttons["Discard" if way.endswith("Discard") else "Keep for next time"]
        target.focus_force()
        root.update()
        target.event_generate("<Escape>" if way == "Escape" else "<Return>")
    elif way == "x":
        top.tk.call(top.protocol("WM_DELETE_WINDOW"))
    else:
        buttons[way].invoke()
    assert answer[0] == expected


@pytest.mark.parametrize("blocked", ["", "This study is open in another window"])
def test_the_newest_readable_state_is_selected(root, blocked):
    from brkraw_viewer.ui.assets import _load_icon_cached
    from brkraw_viewer.ui.windows.kept_work import KeptWorkWindow

    _load_icon_cached.cache_clear()

    def never(*_a):
        raise AssertionError("pressed")

    bad = [work_store.Shelved(f"work-200001{i:02d}T000000.json", 0.0, 0, 0, 1, "The file is damaged")
           for i in range(28, 16, -1)]
    good = [work_store.Shelved(f"work-200001{i:02d}T000000.json", 0.0, 1, 0, 1) for i in (2, 1)]
    window = KeptWorkWindow(root, folder="folder", states=bad + good, blocked=blocked, can_start_fresh=True,
                            on_go_back=never, on_start_fresh=never)
    root.update()
    assert window.tree.selection() == (good[0].name,)
    assert window.tree.bbox(good[0].name)  # in view
    assert window.back_button.instate(["disabled" if blocked else "!disabled"])
    assert window.back_tip.text == blocked
    window.tree.focus_force()
    root.update()
    window.tree.event_generate("<Return>")
    x, y, _w, height = window.tree.bbox(good[0].name)
    for _ in range(2):
        window.tree.event_generate("<ButtonPress-1>", x=x + 5, y=y + height // 2)
        window.tree.event_generate("<ButtonRelease-1>", x=x + 5, y=y + height // 2)
    root.update()
    assert window.winfo_exists()
    window.destroy()


@pytest.mark.parametrize("keep", [True, False])
def test_the_question_opens_over_its_window(root, monkeypatch, keep):
    """P3: centered over the window it belongs to, also one that is not at the corner of the screen."""
    monkeypatch.setattr(tk.Misc, "wait_window", _WAIT_WINDOW)  # the box is closed by the test below
    # A little off the screen's middle: away from the corner, and room for the box on a small screen.
    x0, y0 = (root.winfo_screenwidth() - 400) // 2 + 30, (root.winfo_screenheight() - 300) // 2 + 20
    root.geometry(f"400x300+{x0}+{y0}")
    root.update()
    seen = []

    def give_up():  # a failed look must not leave the modal box open
        for box in [w for w in root.winfo_children() if w.winfo_class() == "Toplevel"]:
            box.destroy()

    def look():
        boxes = [w for w in root.winfo_children() if w.winfo_class() == "Toplevel"]
        if not boxes or not boxes[0].winfo_ismapped():
            root.after(50, look)
            return
        top = boxes[0]
        top.update_idletasks()
        seen.append((top.winfo_rootx(), top.winfo_rooty(), top.winfo_width(), top.winfo_height(),
                     root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height(),
                     str(top.wm_transient())))
        top.event_generate("<Escape>")

    root.after(100, look)
    fallback = root.after(10000, give_up)
    assert _ASK(root, ["Label 1"], keep=keep) == "cancel"
    root.after_cancel(fallback)
    ((x, y, w, h, mx, my, mw, mh, owner),) = seen
    assert abs((x + w / 2) - (mx + mw / 2)) <= 6 and abs((y + h / 2) - (my + mh / 2)) <= 6, seen
    assert owner == str(root)
