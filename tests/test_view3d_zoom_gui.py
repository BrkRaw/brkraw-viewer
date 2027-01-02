"""Resize and zoom the 3D pane in a real Tk window on the 4D phantom."""

import numpy as np
import pytest

from test_control_box_layout_gui import _panel
from test_paint_tool_gui import gui  # noqa: F401
from test_view3d_gui import _base_id, _wait_render


def _start(gui):
    gui.ctrl.on_viewer_layer_3d(_base_id(gui), mode="MIP")
    pane = gui.right.pane3d
    _wait_render(gui, pane)
    return pane


def _picture(pane):
    canvas = pane._canvas
    item = pane._canvas_id
    image = canvas.itemcget(item, "image")
    size = tuple(int(canvas.tk.call("image", dim, image)) for dim in ("width", "height"))
    return size, canvas.coords(item)


def test_resize_fits_last_picture_before_the_worker_replies(gui, monkeypatch):
    pane = _start(gui)
    pane.camera = pane.camera.dragged(12, 9).panned(0.1, -0.1).zoomed(1.6)
    pane.request("full")
    assert pane.wait_idle()
    camera = pane.camera
    original, _ = _picture(pane)
    asked = []

    def record(scene, camera, size, quality, token):
        asked.append((size, quality))

    monkeypatch.setattr(pane._worker, "submit", record)
    for change in (lambda: gui.ctrl.set_viewport_layout("single", "3d"),
                   lambda: gui.root.geometry("1120x780+0+0"),
                   lambda: gui.ctrl.set_viewport_layout("2x2")):
        old = pane.winfo_width(), pane.winfo_height()
        asked.clear()
        change()
        gui.root.update()
        w, h = pane.winfo_width(), pane.winfo_height()
        assert (w, h) != old
        scale = min(w, h) / min(original)
        size, center = _picture(pane)
        assert size == tuple(round(side * scale) for side in original)
        assert center == pytest.approx((w / 2, h / 2), abs=0.5)
        assert ((w, h), "fast") in asked
        # Deliver a late render from the previous geometry.
        pane._draw(np.zeros((old[1], old[0], 4), dtype=np.uint8), "full")
        assert _picture(pane) == (size, center)
        assert gui.pump(lambda: ((w, h), "full") in asked)
        assert pane.camera is camera


def test_zoom_control_follows_the_single_view_without_drawing_slices(gui, monkeypatch):
    top = _panel(gui)
    pane = _start(gui)
    gui.ctrl.on_viewer_zoom_change(2.0)
    gui.root.update()
    pane._canvas.event_generate("<Button-4>")
    gui.root.update()
    assert pane.camera.zoom > 1.0
    assert top._zoom_scale.get() == gui.ctrl.state.viewer.zoom == 2.0
    assert top._zoom_entry_var.get() == "2.00"
    gui.ctrl.set_viewport_layout("single", "3d")
    gui.root.update()
    assert top._zoom_scale.get() == pytest.approx(pane.camera.zoom, abs=0.005)
    before = gui.ctrl.state.viewer.zoom
    draws = []
    monkeypatch.setattr(gui.ctrl, "_render_viewer_views", lambda: draws.append(1))
    for view in gui.views.values():
        monkeypatch.setattr(view, "_render", lambda: draws.append(1))
    top._zoom_scale.set(2.5)
    gui.root.update()
    assert pane.camera.zoom == pytest.approx(2.5)
    top._zoom_entry.focus_force()
    gui.root.update()
    top._zoom_entry_var.set("3.25")
    top._zoom_entry.event_generate("<Return>")
    gui.root.update()
    assert pane.camera.zoom == pytest.approx(3.25)
    pane._canvas.event_generate("<Shift-Button-4>")
    gui.root.update()
    assert top._zoom_scale.get() == pytest.approx(pane.camera.zoom, abs=0.0051)
    assert top._zoom_entry_var.get() == f"{pane.camera.zoom:.2f}"
    pane.buttons["reset"].event_generate("<Button-1>")
    gui.root.update()
    assert pane.camera.zoom == top._zoom_scale.get() == 1.0
    assert top._zoom_entry_var.get() == "1.00"
    assert gui.ctrl.state.viewer.zoom == before
    assert draws == []


@pytest.mark.parametrize("nifti", [False, True], ids=["scan", "nifti"])
def test_image_card_follows_the_visible_zoom(gui, tmp_path, monkeypatch, nifti):
    ctrl = gui.ctrl
    if nifti:
        from test_nifti_mode import _open, _save

        path = tmp_path / "zoom.nii.gz"
        _save(path, shape=(24, 24, 6))
        _open(ctrl, path)
    top = _panel(gui)
    pane = _start(gui)

    def check(value):
        gui.root.update()
        rows = {row[0]: row[1] for row in gui.win._status_rows}
        assert rows["Zoom"] == f"{value:.2f}x"
        assert top._zoom_entry_var.get() == f"{value:.2f}"
        if nifti:
            assert rows["Image"] == path.name

    ctrl.on_viewer_zoom_change(2.0)
    pane._canvas.event_generate("<Button-4>")
    check(2.0)
    ctrl.set_viewport_layout("single", "3d")
    check(pane.camera.zoom)
    with monkeypatch.context() as patch:
        patch.setattr(ctrl, "_render_viewer_views", lambda: pytest.fail("camera zoom redrew slices"))
        top._zoom_scale.set(2.5)
        check(2.5)
        pane._canvas.event_generate("<Button-4>")
        gui.root.update()
        assert pane.camera.zoom > 2.5
        check(pane.camera.zoom)
        pane.reset_view()
        check(1.0)
        pane.set_zoom(3.0)
        check(3.0)
    ctrl.set_viewport_layout("2x2")
    check(1.0)
    ctrl.set_viewport_layout("single", "3d")
    check(3.0)


def test_slice_wheel_updates_the_control_with_one_draw(gui, monkeypatch):
    top = _panel(gui)
    pane = _start(gui)
    draws = []
    render = gui.ctrl._render_viewer_views

    def counted():
        draws.append(gui.ctrl.state.viewer.zoom)
        render()

    monkeypatch.setattr(gui.ctrl, "_render_viewer_views", counted)
    gui.ctrl.on_viewer_zoom_step(120)
    gui.root.update()
    assert draws == [1.2]
    assert top._zoom_scale.get() == gui.ctrl.state.viewer.zoom == 1.2
    assert pane.camera.zoom == 1.0


@pytest.mark.parametrize("event,options", [
    ("<Shift-MouseWheel>", {"delta": 120}),
    ("<Shift-Button-4>", {}),
    ("<Shift-Button-5>", {}),
    ("<MouseWheel>", {"delta": -120}),
    ("<Button-4>", {}),
])
def test_wheel_keeps_true_zoom_across_layouts(gui, event, options):
    top = _panel(gui)
    pane = _start(gui)
    gui.ctrl.set_viewport_layout("single", "3d")
    gui.root.update()
    up = event.endswith("4>") or options.get("delta", 0) > 0
    end = 4.0 if up else 1.0
    gui.ctrl.on_viewer_zoom_change(end)
    pane._canvas.event_generate(event, **options)
    gui.root.update()
    zoom = pane.camera.zoom
    assert zoom == pytest.approx(end * 1.1 if up else end / 1.1)
    assert top._zoom_scale.get() == end
    assert top._zoom_entry_var.get() == f"{zoom:.2f}"
    top._zoom_entry.event_generate("<FocusOut>")
    gui.root.update()
    assert pane.camera.zoom == zoom
    gui.ctrl.set_viewport_layout("2x2")
    gui.root.update()
    assert top._zoom_scale.get() == gui.ctrl.state.viewer.zoom == 1.0
    assert top._zoom_entry_var.get() == "1.00"
    gui.ctrl.set_viewport_layout("single")
    gui.root.update()
    assert pane.camera.zoom == zoom
    assert top._zoom_entry_var.get() == f"{zoom:.2f}"
