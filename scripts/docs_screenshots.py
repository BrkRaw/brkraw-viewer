#!/usr/bin/env python
"""Render the viewer docs screenshots (brkraw-viewer 0.5.0) from the public PV5.1 BOLD-EPI study.

Usage (headless)::

    xvfb-run -a -s '-screen 0 1600x1000x24' uv run --no-sync python scripts/docs_screenshots.py \
        --data STUDY --out DIR [--size 1400x900]

STUDY is the unpacked BrkRaw/brkraw-dataset PV5.1 BOLD-EPI study folder (scan 11 EPI time series,
scan 9 TurboRARE underlay). The real viewer (``MainWindow`` + ``ViewerController``) runs in a real Tk
window; the worker functions answer in this process, as in tests/test_realdata_gui.py, whose helpers
are mirrored here (that module imports pytest, which the run environment does not have).
Writes viewer-window, roi-tool-box (one ROI), layers-box, underlay, roi-timecourse, params-tab and
convert-tab as PNG files into DIR.
"""

from __future__ import annotations

import argparse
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
from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, TimecourseRequest  # noqa: E402
from brkraw_viewer.ui.main import MainWindow  # noqa: E402

EPI_SCAN = 11
RARE_SCAN = 9
GB = 1024 * 1024 * 1024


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
        self.tool_section = tab.top.sections["ROI tool"]
        self.views = {"xz": self.right._xz, "xy": self.right._xy, "zy": self.right._zy}

    def pump(self, cond=lambda: True, limit=120.0) -> bool:
        end = time.monotonic() + limit
        while True:
            self.root.update()
            if cond():
                return True
            if time.monotonic() > end:
                return False

    def radio(self, text):
        return self.right._tool_box._shape_radios[text.lower()]

    def choose(self, text):
        """"Off" is the Crosshair mode; "Square" / "Circle" are Selection with that shape."""
        box = self.right._tool_box
        on = text != "Off"
        if bool(box.selection_var.get()) != on:
            box.selection_check.invoke()
        if on:
            self.radio(text).invoke()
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

    ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
    win = MainWindow(root, ctrl)
    win.tabs.select_tab("Viewer")
    root.update()
    g = Gui(root, win, ctrl)
    g.study, g.nrep = study, repetitions(study)
    return root, g


def run(study: Path, out: Path, size: tuple[int, int]) -> list[Path]:
    import tempfile

    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as home:
        root, g = open_viewer(study, size, Path(home))
        try:
            return capture_all(g, out)
        finally:
            destroy_root(root)


def capture_all(g, out: Path) -> list[Path]:
    s = Shots(g, out)
    ctrl = g.ctrl
    open_scan(g)  # scan 11, the EPI time series
    g.win.tabs.select_tab("Viewer")
    s.settle(0.8)
    s.window("viewer-window")

    # the TurboRARE scan as underlay (anatomy under the EPI)
    ctrl.set_underlay(RARE_SCAN)
    if not g.pump(lambda: ctrl.underlay_data() is not None, 120.0):
        raise RuntimeError(f"underlay scan {RARE_SCAN} did not load")
    s.settle(0.8)
    s.save("underlay", grab(g.right))
    s.save("layers-box", grab(g.layers))

    # ROI: a square ROI on the axial image and its plot window
    g.choose("Square")
    g.drag("xy", *g.drag_box())
    if not g.pump(g.answered, 120.0):
        raise RuntimeError("no ROI timecourse answer")
    s.settle(0.6)
    s.save("roi-tool-box", grab(g.tool_section))
    roi = ctrl._roi
    g.top.tool_box.plot_button.invoke()
    g.root.update()
    win = roi["win"]
    if win is None or not win.exists():
        raise RuntimeError("the ROI plot window did not open")
    g.pump(lambda: win.plot._mode == "lines", 30.0)
    top = win.plot.winfo_toplevel()
    top.lift()
    s.settle(0.6)
    s.save("roi-timecourse", grab(top))
    g.escape()
    ctrl.clear_roi()
    g.root.lift()

    # Params and Convert tabs of the open scan
    for title, name in (("Params", "params-tab"), ("Convert", "convert-tab")):
        g.win.tabs.select_tab(title)
        inst = getattr(g.win.tabs.get_tab(title), "_tab_instance", None)
        if title == "Params" and inst is not None:
            inst._param_query_var.set("RepetitionTime")  # fill the table with rows
            inst._run_param_search()
        if title == "Convert" and inst is not None:
            inst._output_dir_var.set("output")  # no absolute path of this machine
        s.settle(0.8)
        s.window(name)
    g.win.tabs.select_tab("Viewer")
    return s.written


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
