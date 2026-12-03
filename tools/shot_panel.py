#!/usr/bin/env python3
"""Save PNG screenshots of the Viewer tab's right panel with every section expanded.

The main window runs on a synthetic 4D volume (no data files). Every foldable section (Orientation, ROI tool,
Segment tool, Control) is expanded and a PNG of the panel (Layers box included) at its default width is saved
twice: with default fonts and with every named Tk font enlarged by 3 pt. Run under a virtual display:

    PYTHONPATH=src xvfb-run -a -s "-screen 0 1920x1080x24" python tools/shot_panel.py --output-dir OUT
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageGrab

SHAPE = (32, 28, 6, 3)
N = SHAPE[-1]
PHANTOM = np.random.default_rng(0).random(SHAPE).astype(np.float32) * 100.0
GB = 1024 * 1024 * 1024


class _Queue:
    def __init__(self) -> None:
        self.items: list = []

    def put(self, item) -> None:
        self.items.append(item)


class _Scan:
    image_info = {1: {"num_cycles": N, "dataobj": None}}

    def __init__(self) -> None:
        self.avail = {1: SimpleNamespace(file_visu_pars={})}

    def get_dataobj(self, reco_id, axis=None, frames=None, **kwargs):
        if frames is None:
            return PHANTOM.copy()
        start, stop = frames.split(":")
        return PHANTOM[..., int(start): int(stop or N)].copy()


def _bump_fonts(extra_pt: int) -> None:
    for name in tkfont.names():
        try:
            f = tkfont.nametofont(name)
            size = int(f.cget("size"))
            f.configure(size=size + extra_pt if size > 0 else size - round(extra_pt * 96 / 72))
        except tk.TclError:
            pass


def _settle(root: tk.Misc) -> None:
    for _ in range(6):
        root.update_idletasks()
        root.update()


def _grab(widget: tk.Misc, path: Path) -> None:
    _settle(widget)
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + widget.winfo_width(), y + widget.winfo_height())).save(path)
    print(f"saved {path} ({widget.winfo_width()}x{widget.winfo_height()})")


def _grab_full(panel: tk.Misc, path: Path) -> None:
    """Save the whole panel; the scrolling tools area is stitched from scrolled grabs so no section is cut off."""
    _settle(panel)
    canvas = panel._canvas
    px, py = panel.winfo_rootx(), panel.winfo_rooty()
    pw, ph = panel.winfo_width(), panel.winfo_height()
    cx, cy = canvas.winfo_rootx() - px, canvas.winfo_rooty() - py
    cw, ch = canvas.winfo_width(), canvas.winfo_height()
    total = int(panel._inner.winfo_height())
    base = ImageGrab.grab(bbox=(px, py, px + pw, py + ph))
    canvas.yview_moveto(0.0)
    _settle(panel)
    strips, offset = [], 0
    while True:
        top = int(round(canvas.canvasy(0)))
        img = ImageGrab.grab(bbox=(px + cx, py + cy, px + cx + cw, py + cy + ch))
        strips.append((top, img))
        if top + ch >= total:
            break
        canvas.yview_moveto(min(1.0, (top + ch - 20) / total))
        _settle(panel)
        if int(round(canvas.canvasy(0))) <= top:
            break
    height = max(total, ch)
    stitched = Image.new("RGB", (cw, height), "white")
    for top, img in strips:
        stitched.paste(img, (0, top))
    below = base.crop((0, cy + ch, pw, ph))
    out = Image.new("RGB", (pw, cy + height + below.height), "white")
    out.paste(base.crop((0, 0, pw, cy)), (0, 0))
    out.paste(stitched, (cx, cy))
    out.paste(below, (0, cy + height))
    out.save(path)
    print(f"saved {path} ({out.width}x{out.height})")


def _destroy(root: tk.Tk) -> None:
    try:
        for job in root.tk.splitlist(root.tk.call("after", "info")):
            try:
                root.after_cancel(job)
            except tk.TclError:
                pass
        root.destroy()
    except tk.TclError:
        pass
    finally:
        if getattr(tk, "_default_root", None) is root:
            tk._default_root = None


def shoot(out: Path, name: str, extra_pt: int) -> int:
    from brkraw_viewer.app.controller import viewer as viewer_module
    from brkraw_viewer.app.controller.viewer import ViewerController
    from brkraw_viewer.app.services import memory_limit, viewer_config
    from brkraw_viewer.app.workers import convert_worker
    from brkraw_viewer.app.workers.protocol import LoadVolumeRequest, TimecourseRequest
    from brkraw_viewer.ui import assets
    from brkraw_viewer.ui.main import MainWindow

    cfg = viewer_config.default_viewer_config()
    viewer_module.load_viewer_config = lambda root=None: cfg
    memory_limit.installed_memory = lambda: (64 * GB, False)
    viewer_module.brkapi.hook.resolve_hook = lambda n: {}
    for store in (convert_worker._meta_cache, convert_worker._held_recos, convert_worker._held_scans,
                  convert_worker._held_hook_keys, convert_worker._held_hook_data):
        store.clear()
    scan = _Scan()
    convert_worker._get_loader = lambda path: object()
    convert_worker._ensure_hook_state = lambda loader, sid, enable_hook: scan
    convert_worker._frame_axis_number = lambda s, r: 3
    convert_worker._resolve_affine_for_space = lambda s, **kw: np.eye(4)
    assets._load_icon_cached.cache_clear()

    root = tk.Tk()
    try:
        if extra_pt:
            _bump_fonts(extra_pt)
        root.geometry("1500x1040+0+0")
        ctrl = ViewerController()

        def submit(req) -> None:
            q = _Queue()
            if isinstance(req, LoadVolumeRequest):
                convert_worker._process_load_volume(req, q)
                ctrl._on_volume_result(q.items[0])
            elif isinstance(req, TimecourseRequest):
                convert_worker._process_timecourse(req, q)
                ctrl._on_timecourse_result(q.items[0])

        ctrl._worker = SimpleNamespace(submit=submit, log_queue=None, check_results=lambda: None)
        ctrl.state.dataset.path = Path(tempfile.gettempdir()) / "synthetic-study"
        ctrl.state.dataset.selected_scan_id = 1
        ctrl.state.dataset.selected_reco_id = 1
        ctrl._resolve_cycle_frames = lambda: N
        win = MainWindow(root, ctrl)
        win.tabs.select_tab("Viewer")
        root.update()
        ctrl._request_viewer_volume()
        _settle(root)
        panel = win.tabs.get_tab("Viewer")._tab_instance.top
        for sec in panel.sections.values():
            sec.set_expanded(True)
        _settle(root)
        print(f"{name}: sections {list(panel.sections)} width {panel.winfo_width()}")
        _grab_full(panel, out / f"panel_{name}.png")
    finally:
        _destroy(root)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("BRKRAW_VIEWER_SMOKE", "1")
    home = tempfile.mkdtemp(prefix="shot-panel-home-")  # keep the real settings untouched
    Path.home = classmethod(lambda cls: Path(home))  # type: ignore[method-assign]
    os.environ["HOME"] = home
    rc = shoot(args.output_dir, "default_fonts", 0)
    rc |= shoot(args.output_dir, "fonts_plus3pt", 3)
    return rc


if __name__ == "__main__":
    sys.exit(main())
