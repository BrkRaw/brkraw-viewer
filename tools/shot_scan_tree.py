#!/usr/bin/env python3
"""Save PNG screenshots of the main window's scan tree built from synthetic scans.

One scan (5) has no data and is a disabled grey row. One scan has two recos (1 Magnitude, 2 Phase). The tool saves the closed state and the state with that
scan's reco block open. No data files are needed; run it under a virtual display (xvfb-run).

    PYTHONPATH=src xvfb-run -a python tools/shot_scan_tree.py --output-dir OUT
"""
from __future__ import annotations

import argparse
import sys
import tkinter as tk
from pathlib import Path

from PIL import ImageGrab

from brkraw_viewer.ui.main.sidebar import Sidebar

SCANS = [
    {"id": 1, "protocol": "Localizer", "method": "FLASH", "recos": [(1, "Magnitude")], "frames": 1,
     "matrix": "128x128", "tr": "100", "time": "10:02:11"},
    {"id": 2, "protocol": "T2w_TurboRARE", "method": "RARE", "recos": [(1, "Magnitude")], "frames": 1,
     "matrix": "256x256", "tr": "3000", "time": "10:05:40"},
    {"id": 3, "protocol": "B0map", "method": "MapShim", "recos": [(1, "Magnitude"), (2, "Phase")], "frames": 2,
     "matrix": "64x64", "tr": "20", "time": "10:12:03"},
    {"id": 4, "protocol": "rsfMRI_EPI", "method": "EPI", "recos": [(1, "Magnitude")], "frames": 300,
     "matrix": "96x96", "tr": "1500", "time": "10:20:15"},
    {"id": 5, "protocol": "NoData_Scan", "method": "EPI", "recos": [], "frames": 0,
     "matrix": "", "tr": "", "time": "10:31:00", "disabled": True},
]


def _grab(widget: tk.Misc, path: Path) -> None:
    widget.update_idletasks()
    widget.update()
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    img = ImageGrab.grab(bbox=(x, y, x + widget.winfo_width(), y + widget.winfo_height()))
    img.save(path)
    print(f"saved {path}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    root = tk.Tk()
    root.geometry("560x420+0+0")
    side = Sidebar(root, on_select_scan=lambda _s: None, on_select_reco=lambda _r: None)
    side.pack(fill="both", expand=True)
    side.set_scan_list(SCANS)
    root.update()
    if not side.is_disabled(5):
        print("scan 5 is not a disabled row", file=sys.stderr)
        return 1
    _grab(root, args.output_dir / "scan_tree_closed.png")

    side.tree.selection_set("s3")
    root.update()
    side.show_reco_block(3)
    if not side.reco_block_visible():
        print("reco block did not open", file=sys.stderr)
        return 1
    _grab(root, args.output_dir / "scan_tree_reco_open.png")
    root.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
