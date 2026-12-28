#!/usr/bin/env python
"""Render the viewer docs screenshots from the public PV5.1 BOLD-EPI study (G-0010 C5).

Usage (headless)::

    xvfb-run -a -s '-screen 0 1600x1000x24' uv run python scripts/docs_screenshots.py \
        --data STUDY --out DIR [--size 1400x900]

STUDY is the unpacked BrkRaw/brkraw-dataset PV5.1 BOLD-EPI study folder (scan 11 EPI time series,
scan 9 TurboRARE). The real viewer (``MainWindow`` + ``ViewerController``) runs in a real Tk window; the
worker functions answer in this process, as in tests/test_realdata_gui.py, whose helpers are mirrored
here (that module imports pytest, which the run environment does not have).
Writes 13 pictures as PNG files into DIR: layout-1x3, layout-2x2, layout-single, mosaic, 3d-mip, 3d-composite,
roi-timecourse, layers-box, (0.6.0b2 window) viewer-timecourse-folded, roi-timecourse-add-roi,
save-movie-dialog, extensions-menu and registration. layout-1x3 is the real "1x3" layout (three slice views in
one row); every shot sets its layout itself. The layout pictures have the base row of the Layers box selected.
The registration picture has no ROI and a folded Timecourse panel, so that the views are large.

The study records Head_Supine for scan 11, but the rat lay prone. All pictures are taken in the true pose:
space subject_ras, type Quadruped, position Head, pose Prone.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageGrab  # noqa: E402

from brkraw_viewer.app.controller import viewer as viewer_module  # noqa: E402
from brkraw_viewer.app.controller.viewer import ViewerController  # noqa: E402
from brkraw_viewer.app.services import memory_limit, viewer_config  # noqa: E402
from brkraw_viewer.app.workers import convert_worker  # noqa: E402
from brkraw_viewer.app.workers.protocol import (  # noqa: E402
    FullLoadProgress,
    FullLoadRequest,
    LoadVolumeRequest,
    TimecourseRequest,
)
from brkraw_viewer.core import registration as reg  # noqa: E402
from brkraw_viewer.ui.main import MainWindow  # noqa: E402
from brkraw_viewer.ui.tabs.viewer.registration_box import TAG as HANDLES_TAG  # noqa: E402

EPI_SCAN = 11
RARE_SCAN = 9
GB = 1024 * 1024 * 1024
TURN_CLEARANCE_PX = 12.0  # the pointer of the registration picture stays this far from all else


def _read_param(file: Path, names: tuple):
    """First integer of ``##$NAME=`` in a JCAMP file (as tests/test_realdata_gui.py)."""
    if not file.is_file():
        return None
    text = file.read_text(encoding="latin-1", errors="replace")
    for name in names:
        m = re.search(r"^##[$]" + re.escape(name) + r"=\s*(?:\([^)]*\)\s*\n)?\s*(-?\d+)", text, flags=re.M)
        if m:
            return int(m.group(1))
    return None


def repetitions(study: Path) -> int:
    scan_dir = study / str(EPI_SCAN)
    n = _read_param(scan_dir / "method", ("PVM_NRepetitions",))
    if n is None:
        n = _read_param(scan_dir / "acqp", ("NR",))
    if n is None:
        raise RuntimeError(f"no PVM_NRepetitions / NR in {scan_dir}")
    return n


class _Queue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class Gui:
    def __init__(self, root, win, ctrl):
        self.root, self.win, self.ctrl = root, win, ctrl
        tab = win.tabs.get_tab("Viewer")._tab_instance
        self.top, self.right = tab.top, tab.right
        self.layers = tab.top.layers_box
        self.views = {"xz": self.right._xz, "xy": self.right._xy, "zy": self.right._zy}

    def pump(self, cond=lambda: True, limit=120.0) -> bool:
        end = time.monotonic() + limit
        while True:
            self.root.update()
            if cond():
                return True
            if time.monotonic() > end:
                return False

    def choose(self, text):
        box = self.right._tool_box
        box.tool_buttons["crosshair" if text == "Off" else text.lower()].invoke()
        self.root.update()

    def xy_of(self, plane, row, col):
        img_h, img_w, ox, oy, tw, th = self.views[plane]._render_state
        return (int(ox + (col + 0.5) * tw / img_w), int(oy + (img_h - 1 - row + 0.5) * th / img_h))

    def _gen(self, plane, seq, row, col, **kw):
        x, y = self.xy_of(plane, row, col)
        self.views[plane]._canvas.event_generate(seq, x=x, y=y, **kw)
        self.root.update()

    def drag(self, plane, start, end):
        self._gen(plane, "<ButtonPress-1>", *start)
        for i in range(1, 5):
            r = start[0] + (end[0] - start[0]) * i / 4
            c = start[1] + (end[1] - start[1]) * i / 4
            self._gen(plane, "<B1-Motion>", int(round(r)), int(round(c)), state=0x100)
        self._gen(plane, "<ButtonRelease-1>", *end)

    def escape(self, plane="xy"):
        canvas = self.views[plane]._canvas
        self.root.focus_force()
        canvas.focus_force()
        self.root.update()
        canvas.event_generate("<Escape>")
        self.root.update()

    def answered(self):
        return self.ctrl.roi_timecourse() is not None

    def drag_box(self):
        img_h, img_w = self.views["xy"]._render_state[:2]
        return (int(img_h * 0.35), int(img_w * 0.35)), (int(img_h * 0.65), int(img_w * 0.65))


def destroy_root(root):
    try:
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            try:
                root.after_cancel(job)
            except tk.TclError:
                pass
    except tk.TclError:
        pass
    try:
        root.destroy()
    except tk.TclError:
        pass
    finally:
        if getattr(tk, "_default_root", None) is root:
            tk._default_root = None


def open_scan(g):
    g.ctrl.action_open_dataset(g.study)
    ids = [e[0] for e in g.ctrl.dataset.scan_entries()]
    if EPI_SCAN not in ids or RARE_SCAN not in ids:
        raise RuntimeError(f"scans {EPI_SCAN} and {RARE_SCAN} expected in the dataset, got {ids}")
    g.ctrl.action_select_scan(EPI_SCAN)
    if not g.pump(lambda: all(v._render_state is not None for v in g.views.values())):
        raise RuntimeError("the views did not render")
    if g.ctrl._viewer_volume is None:
        raise RuntimeError(f"scan {EPI_SCAN} did not load")


def check_pose(g, when: str) -> None:
    """RuntimeError unless the viewer and its pose boxes hold the true pose."""
    st, panel = g.ctrl.state.viewer, g.win.orientation
    found = (st.space, st.subject_type, st.subject_pose)
    shown = (panel._subject_type_var.get(), panel._pose_primary_var.get(), panel._pose_secondary_var.get())
    if found != ("subject_ras", "Quadruped", "Head_Prone") or shown != ("Quadruped", "Head", "Prone"):
        raise RuntimeError(f"the true pose does not hold {when}: space, type, pose = {found}, boxes show {shown}")


def set_true_pose(g) -> None:
    g.ctrl.on_viewer_space_change("subject_ras")
    g.ctrl.on_viewer_subject_change("Quadruped", "Head", "Prone")
    # a pick in the boxes shows itself; a call of the controller's function does not, so the boxes are set here
    g.win.set_viewer_subject_values("Quadruped", "Head", "Prone")
    if not g.pump(lambda: all(v._render_state is not None for v in g.views.values())):
        raise RuntimeError("the views did not render in the true pose")
    check_pose(g, "after it was set")


def parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = text.lower().split("x")
        return int(w), int(h)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"--size: got {text!r}, expected WxH such as 1400x900") from exc


def grab(widget: tk.Misc) -> Image.Image:
    widget.update_idletasks()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    w, h = widget.winfo_width(), widget.winfo_height()
    if w < 2 or h < 2:
        raise RuntimeError(f"cannot capture {widget}: size {w}x{h}")
    return ImageGrab.grab(bbox=(x, y, x + w, y + h)).convert("RGB")


class Shots:
    def __init__(self, g, out: Path) -> None:
        self.g, self.out, self.written = g, out, []

    def settle(self, seconds: float = 0.4) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.g.root.update()
            time.sleep(0.02)

    def save(self, name: str, img: Image.Image) -> None:
        path = self.out / f"{name}.png"
        img.save(path)
        self.written.append(path)
        print(f"wrote {path} {img.size[0]}x{img.size[1]}")

    def window(self, name: str) -> None:
        self.settle()
        self.save(name, grab(self.g.root))

    def wait_3d(self, before: int) -> None:
        pane = self.g.right.pane3d
        if not self.g.pump(lambda: pane.wait_idle(5.0) and pane.rendered > before, 60.0):
            raise RuntimeError("the 3D view did not render")


def open_viewer(study: Path, size: tuple[int, int], home: Path):
    cfg = viewer_config.default_viewer_config()
    viewer_module.load_viewer_config = lambda root=None: cfg
    memory_limit.installed_memory = lambda: (64 * GB, False)
    Path.home = classmethod(lambda cls: home)  # keep the user's real home out of the run
    viewer_module.brkapi.hook.resolve_hook = lambda name: {}
    root = tk.Tk()
    root.geometry(f"{size[0]}x{size[1]}+0+0")
    ctrl = ViewerController()

    def submit(req):  # the real worker functions answer at once, in this process
        out = _Queue()
        if isinstance(req, LoadVolumeRequest):
            convert_worker._process_load_volume(req, out)
            ctrl._on_volume_result(out.items[0])
        elif isinstance(req, TimecourseRequest):
            convert_worker._process_timecourse(req, out)
            ctrl._on_timecourse_result(out.items[0])
        elif isinstance(req, FullLoadRequest):  # without it the scan stays in preview (frame 0) and no ROI answers
            convert_worker._process_full_load(req, out)
            for item in out.items:
                if isinstance(item, FullLoadProgress):
                    ctrl._on_full_load_progress(item)
                else:
                    if getattr(item, "error", None):
                        raise RuntimeError(f"full load failed: {item.error}")
                    ctrl._on_full_load_result(item)

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
    win = MainWindow(root, ctrl)
    # The images are public: the Path field shows the study folder name, never a local user path.
    shown = study.name
    win.set_dataset_path = lambda path: win._path_var.set(shown if path else "")
    win.set_path = lambda path: win._path_var.set(shown if path else "")
    win.tabs.select_tab("Viewer")
    root.update()
    g = Gui(root, win, ctrl)
    g.study, g.nrep = study, repetitions(study)
    return root, g


def run(study: Path, out: Path, size: tuple[int, int]) -> list[Path]:
    import shutil
    import tempfile

    out.mkdir(parents=True, exist_ok=True)
    home = tempfile.mkdtemp()
    try:
        root, g = open_viewer(study, size, Path(home))
        try:
            return capture_all(g, out)
        finally:
            destroy_root(root)
    finally:
        # the scan cache may stay memory-mapped on a network file system; a leftover folder is not an error
        shutil.rmtree(home, ignore_errors=True)


def capture_all(g, out: Path) -> list[Path]:
    s = Shots(g, out)
    ctrl, right = g.ctrl, g.right
    open_scan(g)  # scan 11, the EPI time series
    set_true_pose(g)  # before the first picture
    g.win._path_var.set(g.study.name)  # study folder name only
    ctrl.start_full_load()  # the scan opens in preview (frame 0 only); ROI timecourse, movie need all frames
    g.pump(lambda: not ctrl._in_preview(), 120.0)
    if ctrl._in_preview():
        raise RuntimeError("the scan is still in preview after Full load; the ROI timecourse cannot answer")

    # the TurboRARE scan as underlay (anatomy under the EPI)
    ctrl.set_underlay(RARE_SCAN)
    g.pump(lambda: ctrl.underlay_data() is not None, 120.0)

    # layouts, with the base row selected: the Layer box shows its histogram
    g.layers.select_base()
    right._layout.set_layout("1x3")
    s.settle()
    s.window("layout-1x3")

    right._layout.set_layout("2x2")
    s.settle()
    s.window("layout-2x2")

    right._layout.set_single("z")
    right._layout.set_layout("single")
    s.settle()
    s.window("layout-single")

    right._layout.set_layout("mosaic")
    g.pump(lambda: True, 1.0)
    s.settle(1.0)
    s.window("mosaic")

    # 3D view: base scan as MIP, then Composite (single layout, 3D picked)
    right._layout.set_layout("single")
    right._layout.set_single("3d")
    base = next(r["id"] for r in ctrl.viewer_layer_rows() if r["base"])
    ctrl.select_layer(base)
    pane = right.pane3d
    before = pane.rendered
    ctrl.on_viewer_layer_3d(base, mode="MIP")
    s.wait_3d(before)
    s.settle(0.5)
    s.window("3d-mip")
    before = pane.rendered
    ctrl.on_viewer_layer_3d(base, mode="Composite", tf=((0.0, 0.0), (0.25, 0.0), (0.6, 0.6), (1.0, 1.0)))
    s.wait_3d(before)
    s.settle(0.5)
    s.window("3d-composite")
    ctrl.on_viewer_layer_3d(base, mode="Off")

    # ROI timecourse (0.6.0b2): the Timecourse panel under the views, ROI toggle, "+ Add ROI", Extensions menu,
    # Save movie dialog. The shots grab the screen at the window position (the window sits at +0+0).
    right._layout.set_layout("1x3")
    s.settle(0.8)
    s.window("viewer-timecourse-folded")  # the panel before any ROI is drawn
    tools = right._tool_box
    panel = right.timecourse

    def roi_box(r0, c0, r1, c1):
        h, w = g.views["xy"]._render_state[:2]
        return (int(h * r0), int(w * c0)), (int(h * r1), int(w * c1))

    def wait_roi():
        if not g.pump(g.answered, 120.0):
            raise RuntimeError("no ROI timecourse answer")

    def screen(name):
        s.settle(0.6)
        x, y = g.root.winfo_rootx(), g.root.winfo_rooty()
        s.save(name, ImageGrab.grab(bbox=(x, y, x + g.root.winfo_width(), y + g.root.winfo_height())).convert("RGB"))

    tools.tool_buttons["square"].invoke()  # ROI toggle on, square shape
    g.root.update()
    g.drag("xy", *roi_box(0.42, 0.30, 0.62, 0.45))
    wait_roi()
    s.settle(1.0)
    s.window("roi-timecourse")  # ROI 1 and its timecourse in the panel

    tools.add_button.invoke()  # + Add ROI
    g.root.update()
    g.drag("xy", *roi_box(0.42, 0.55, 0.62, 0.70))
    wait_roi()
    s.settle(1.0)
    s.window("roi-timecourse-add-roi")  # second ROI tab
    print("timecourse tabs:", panel.roi_keys(), "current:", panel.current)

    dialog = right.open_movie_dialog()
    if dialog is None:
        raise RuntimeError("the Save movie dialog did not open")
    dialog.geometry("+520+300")
    dialog.lift()
    screen("save-movie-dialog")
    dialog.destroy()

    button = g.win.subject.extensions_button
    menu = g.win.subject.extensions_menu
    menu.post(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
    screen("extensions-menu")
    menu.unpost()
    g.escape()
    ctrl.clear_roi()
    g.root.lift()

    # Layers box: scan layer, TurboRARE underlay, the 3D row of the selected base layer
    right._layout.set_layout("2x2")  # 3D switches 1x3 to 2x2
    ctrl.select_layer(base)
    ctrl.on_viewer_layer_3d(base, mode="MIP")
    s.settle(0.8)
    s.save("layers-box", grab(g.layers))
    ctrl.on_viewer_layer_3d(base, mode="Off")

    registration_picture(s)  # taken last
    return s.written


def turn_place(view, handles) -> tuple[int, int]:
    """The canvas point of the turn zone inside the frame that is farthest from the circle, the squares, the
    direction letters, the title and the edges of the frame and the canvas."""
    _view_map, frame, places = handles.geometry("xy")
    canvas = view._canvas
    width, height = view.get_canvas_size()
    circle = reg.move_circle(frame, (width, height))
    items = list(view.direction_label_items().values())
    if view._title_id is not None:
        items.append(view._title_id)
    boxes = [canvas.bbox(item) for item in items]
    side_a, side_b = math.hypot(*frame.a), math.hypot(*frame.b)
    best, place = 0.0, None
    for x in range(0, width, 3):
        for y in range(0, height, 3):
            local = frame.local(x, y)
            if local is None or reg.hit(frame, places, x, y, circle) != "turn":
                continue
            clearance = min(
                (1.0 - abs(local[0])) * side_a, (1.0 - abs(local[1])) * side_b,
                x, y, width - x, height - y,
                math.hypot(x - circle.x, y - circle.y) - circle.radius,
                *(math.hypot(x - px, y - py) for px, py in places.values()),
                *(math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1)) for x0, y0, x1, y1 in boxes),
            )
            if clearance > best:
                best, place = clearance, (x, y)
    if place is None or best < TURN_CLEARANCE_PX:
        raise RuntimeError(f"no clear turn zone on the canvas {width}x{height}: frame at {frame.center}, "
                           f"circle {circle}, best clearance {best:.1f} px at {place}")
    print(f"turn zone pointer at {place}, clearance {best:.1f} px, canvas {width}x{height}")
    return place


def registration_picture(s: Shots) -> None:
    """Registration by hand (2x2): scan 9 as an image layer, the pointer in the turn zone of the X-Y view."""
    g = s.g
    ctrl, right, box = g.ctrl, g.right, g.layers
    right._layout.set_layout("2x2")
    # no ROI and a folded Timecourse panel: the views are as large as in layout-2x2 and show only the registration
    for roi in ctrl.rois():
        ctrl.on_viewer_timecourse_delete(roi["id"])  # as the close mark of its tab does
    right.timecourse.fold()
    s.settle()
    if ctrl.rois() or right.timecourse.roi_keys() or not right.timecourse.folded:
        raise RuntimeError(f"ROIs {ctrl.rois()} are left or the Timecourse panel is not folded")
    before = [layer.id for layer in ctrl._layers]
    option = next(o for o in ctrl.underlay_options() if o["scan_id"] == RARE_SCAN)
    box.add_image_scan(option)  # + > Image layer > the scan
    added = [layer.id for layer in ctrl._layers if layer.id not in before]
    if len(added) != 1:
        raise RuntimeError(f"one image layer of scan {RARE_SCAN} expected, got {added}")
    layer_id = added[0]
    if not g.pump(lambda: not ctrl._sl_jobs and all(v._render_state is not None for v in g.views.values()), 120.0):
        raise RuntimeError(f"the image layer of scan {RARE_SCAN} did not load")
    box.select_row(layer_id)
    s.settle()
    state = str(box.register_button.cget("state"))
    if state != "normal":
        raise RuntimeError(f"Register... is {state}: {box.register_tip.text}")
    box.register_button.invoke()
    s.settle()
    handles = right._registration
    if not handles.on:
        raise RuntimeError("the Register... button did not start the registration")

    view = g.views["xy"]
    x, y = turn_place(view, handles)
    canvas = view._canvas
    canvas.event_generate("<Motion>", x=x, y=y)
    s.settle(0.6)
    hints = [canvas.itemcget(item, "text") for item in canvas.find_withtag(f"{HANDLES_TAG}:hint")
             if canvas.type(item) == "text"]
    if hints != [reg.zone_label("turn")]:
        raise RuntimeError(f"the hint at ({x}, {y}) reads {hints}, expected {reg.zone_label('turn')!r}")
    check_pose(g, "at the last picture")
    s.window("registration")

    ctrl.cancel_registration()
    ctrl.on_viewer_layer_delete(layer_id)
    s.settle()
    if handles.on or layer_id in ctrl._layers.ids():
        raise RuntimeError("the registration or its layer is still there after Cancel and removal")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True, type=Path, help="unpacked PV5.1 BOLD-EPI study folder")
    ap.add_argument("--out", required=True, type=Path, help="output folder for the PNG files")
    ap.add_argument("--size", default="1400x900", type=parse_size, help="window size WxH (default 1400x900)")
    args = ap.parse_args(argv)
    if not args.data.is_dir():
        print(f"error: --data is not a folder: {args.data}", file=sys.stderr)
        return 2
    written = run(args.data, args.out, args.size)
    print(f"{len(written)} screenshots in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
