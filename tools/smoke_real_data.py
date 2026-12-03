#!/usr/bin/env python3
"""Real-data smoke test of the BrkRaw viewer, headless (xvfb), no user input.

For every input (a Bruker dataset directory/archive or a NIfTI file) the script

1. opens it in the real viewer window (``ViewerController`` + ``MainWindow``),
2. compares the voxel values the viewer holds for display at fixed indices with brkraw's own
   conversion (``scan.get_dataobj`` / ``nibabel``), reoriented the same way (exact match; every
   difference is reported with index, viewer value and reference value),
3. saves a PNG of the main window for each panel state (one per tab, per scan/reco for Bruker data),
4. writes a JSON summary.

No data is copied: only PNG files and the JSON summary are written, to ``--output-dir``.

One Slurm array task per input: give the whole list to every task and let the array index pick
the input (``--task-index N``, or ``SLURM_ARRAY_TASK_ID`` when it is not given). Recipe used in WI-0285:

* ``inputs.txt``: one input path per line (Bruker dataset or NIfTI file); the task index is the
  zero-based line index into this file.
* One shared virtualenv, built once, with brkraw and brkraw-viewer installed (``uv venv``, then
  ``uv pip install <brkraw> <brkraw-viewer>``); every task uses its python.
* Job script (``#SBATCH -t 03:00:00 --mem=48G -c 2``), submitted as an array ``0..N-1``, N = number
  of lines (``sbatch --array=0-$((N-1)) job.sh``)::

      mapfile -t IN < inputs.txt
      idx=$((10#$SLURM_ARRAY_TASK_ID))
      exec xvfb-run -a -n $((200 + ${SLURM_JOB_ID:-$$} % 700)) -s "-screen 0 1920x1080x24" \\
        VENV/bin/python tools/smoke_real_data.py --no-xvfb --output-dir OUT --max-scans 0 \\
        --task-index "$idx" "${IN[@]}"

  ``--max-scans 0`` opens all scans. To test a source tree without installing it, put its ``src``
  on ``PYTHONPATH``. ``--no-xvfb`` is used because the job script already starts xvfb-run.

Exit status: 0 all inputs passed, 1 a difference or a failure, 2 bad usage.
Without a display the script restarts itself under ``xvfb-run``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_REEXEC_ENV = "BRKRAW_SMOKE_UNDER_XVFB"
_SCREEN = "1920x1080x24"
_FRACTIONS = (0.0, 0.25, 0.5, 0.75, 1.0)
_MAX_REPORTED_DIFFS = 20


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="smoke_real_data.py",
        description=(
            "Open Bruker datasets and NIfTI files in the BrkRaw viewer headless (xvfb), compare the "
            "displayed voxel values with brkraw's own conversion (exact match), save a PNG of the main "
            "window per panel state and write a JSON summary."
        ),
    )
    p.add_argument("inputs", nargs="+", help="Bruker dataset paths and/or NIfTI files (.nii, .nii.gz).")
    p.add_argument("--output-dir", "-o", default="smoke_out", help="Directory for PNGs and JSON (default: smoke_out).")
    p.add_argument(
        "--task-index",
        type=int,
        default=None,
        help="Run only inputs[N]. Default: SLURM_ARRAY_TASK_ID when set (one array task per input), else all inputs.",
    )
    p.add_argument("--max-scans", type=int, default=3, help="Bruker datasets: scans to open per dataset (0 = all; default 3).")
    p.add_argument("--scan", type=int, action="append", default=None, help="Bruker datasets: only this scan id (repeatable).")
    p.add_argument("--reco", type=int, default=None, help="Bruker datasets: reco id (default: the viewer's choice).")
    p.add_argument("--tabs", default="all", help="Comma list of tab titles to capture, or 'all' (default).")
    p.add_argument("--timeout", type=float, default=300.0, help="Seconds to wait for a volume to load (default 300).")
    p.add_argument("--no-xvfb", action="store_true", help="Do not restart under xvfb-run when DISPLAY is unset.")
    return p


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "x"


def _is_nifti(path: str) -> bool:
    low = path.lower()
    return low.endswith(".nii") or low.endswith(".nii.gz")


def select_inputs(inputs: Sequence[str], task_index: Optional[int]) -> List[Tuple[int, str]]:
    if task_index is None:
        env = os.environ.get("SLURM_ARRAY_TASK_ID")
        if env not in (None, ""):
            task_index = int(env)
    if task_index is None:
        return list(enumerate(inputs))
    if not 0 <= task_index < len(inputs):
        raise SystemExit(f"error: task index {task_index} outside 0..{len(inputs) - 1}")
    return [(task_index, inputs[task_index])]


def fixed_indices(shape: Sequence[int]) -> List[Tuple[int, int, int]]:
    """Deterministic voxel indices: corners, centre and quarter points of the first three axes."""
    dims = [int(n) for n in shape[:3]]
    out: List[Tuple[int, int, int]] = []
    for fi in _FRACTIONS:
        for fj in (0.0, 0.5, 1.0):
            for fk in (0.0, 0.5, 1.0):
                idx = tuple(int(round(f * (n - 1))) for f, n in zip((fi, fj, fk), dims))
                if idx not in out:
                    out.append(idx)  # type: ignore[arg-type]
    return out


def compare_values(shown: Any, reference: Any, indices: Sequence[Tuple[int, int, int]]) -> Dict[str, Any]:
    """Exact comparison of ``shown`` and ``reference`` (frame 0 when 4D) at ``indices``."""
    import numpy as np

    shown = np.asarray(shown)
    reference = np.asarray(reference)
    result: Dict[str, Any] = {
        "shown_shape": list(shown.shape),
        "reference_shape": list(reference.shape),
        "n_checked": 0,
        "n_different": 0,
        "differences": [],
    }
    if shown.shape[:3] != reference.shape[:3]:
        result["error"] = "shape mismatch (first three axes)"
        result["n_different"] = -1
        return result
    for idx in indices:
        a = shown[idx] if shown.ndim == 3 else shown[idx + (0,) * (shown.ndim - 3)]
        b = reference[idx] if reference.ndim == 3 else reference[idx + (0,) * (reference.ndim - 3)]
        a = float(a)
        b = float(b)
        result["n_checked"] += 1
        same = (a == b) or (a != a and b != b)  # NaN equals NaN
        if not same:
            result["n_different"] += 1
            if len(result["differences"]) < _MAX_REPORTED_DIFFS:
                result["differences"].append({"index": list(idx), "viewer": a, "reference": b})
    return result


# ---------------------------------------------------------------- Tk side (imported lazily)


def _block_modal_dialogs() -> None:
    """A modal dialog would block a headless run forever: make each raise instead."""
    import tkinter
    from tkinter import colorchooser, filedialog, messagebox, simpledialog

    def blocker(name: str):
        def _fail(*args: Any, **kwargs: Any):
            raise RuntimeError(f"{name} called during the smoke run")

        return _fail

    for mod in (messagebox, filedialog, simpledialog, colorchooser):
        for n in dir(mod):
            if n.startswith("ask") or n.startswith("show"):
                setattr(mod, n, blocker(f"{mod.__name__}.{n}"))
    tkinter.Misc.wait_window = blocker("wait_window")  # type: ignore[method-assign]
    tkinter.Misc.wait_variable = blocker("wait_variable")  # type: ignore[method-assign]


def _pump(root: Any, ctrl: Any, cond: Any, limit: float) -> bool:
    end = time.monotonic() + limit
    while True:
        try:
            ctrl._pump_events()
        except Exception:
            root.update()
        if cond():
            return True
        if time.monotonic() > end:
            return False
        time.sleep(0.01)


def _settle(root: Any, ctrl: Any, seconds: float = 0.4) -> None:
    _pump(root, ctrl, lambda: False, seconds)


def _grab_png(root: Any, path: Path) -> Optional[str]:
    """Save the main window to ``path``; returns an error text or None."""
    try:
        from PIL import ImageGrab

        root.update_idletasks()
        root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        w, h = root.winfo_width(), root.winfo_height()
        try:
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ.get("DISPLAY"))
        except TypeError:
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
        img.save(path)
        return None
    except Exception as exc:  # noqa: BLE001 - reported in the summary
        return f"{type(exc).__name__}: {exc}"


def _tab_titles(win: Any, wanted: str) -> List[str]:
    try:
        titles = list(win.tabs._tab_widgets.keys())
    except Exception:
        titles = ["Viewer"]
    if wanted.strip().lower() == "all":
        return titles
    asked = [t.strip() for t in wanted.split(",") if t.strip()]
    return [t for t in titles if t in asked]


def _capture_states(root: Any, win: Any, ctrl: Any, out_dir: Path, stem: str, tabs: List[str]) -> List[Dict[str, Any]]:
    states: List[Dict[str, Any]] = []
    for title in tabs:
        rec: Dict[str, Any] = {"panel": title}
        try:
            win.select_tab(title)
            _settle(root, ctrl, 0.3)
            png = out_dir / f"{stem}__{_slug(title)}.png"
            err = _grab_png(root, png)
            rec["png"] = None if err else str(png)
            if err:
                rec["error"] = err
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"{type(exc).__name__}: {exc}"
        states.append(rec)
    try:
        win.select_tab("Viewer")
    except Exception:
        pass
    return states


def _shown_volume(ctrl: Any) -> Any:
    return ctrl._viewer_volume


def _displayed_text(ctrl: Any) -> Dict[str, str]:
    try:
        return dict(ctrl._layer_values())
    except Exception:
        return {}


def _check_nifti(root: Any, win: Any, ctrl: Any, path: Path, out_dir: Path, stem: str, args: argparse.Namespace) -> Dict[str, Any]:
    import nibabel as nib
    import numpy as np

    from brkraw_viewer.utils.orientation import reorient_to_ras

    res: Dict[str, Any] = {"kind": "nifti", "path": str(path)}
    ctrl.open_nifti_file(path)
    ok = _pump(root, ctrl, lambda: ctrl._viewer_volume is not None, args.timeout)
    if not ok:
        res["error"] = "viewer showed no volume"
        return res
    _settle(root, ctrl)
    img = nib.load(str(path))
    ref = np.asarray(img.dataobj, dtype=float)
    ref_ras, _ = reorient_to_ras(ref, np.asarray(img.affine, dtype=float))
    shown = _shown_volume(ctrl)
    res["comparison"] = compare_values(shown, ref_ras, fixed_indices(np.shape(shown)))
    res["displayed_text"] = _displayed_text(ctrl)
    res["states"] = _capture_states(root, win, ctrl, out_dir, stem, _tab_titles(win, args.tabs))
    return res


def _check_bruker(root: Any, win: Any, ctrl: Any, path: Path, out_dir: Path, stem: str, args: argparse.Namespace) -> Dict[str, Any]:
    import numpy as np

    from brkraw import api as brkapi
    from brkraw_viewer.utils.orientation import reorient_to_ras

    res: Dict[str, Any] = {"kind": "bruker", "path": str(path), "scans": []}
    ctrl.action_open_dataset(path)
    _settle(root, ctrl)
    scan_ids = [int(s) for s in ctrl.dataset.list_scans()]
    res["scan_ids"] = scan_ids
    if args.scan:
        scan_ids = [s for s in scan_ids if s in set(args.scan)]
    elif args.max_scans > 0:
        scan_ids = scan_ids[: args.max_scans]
    loader = brkapi.BrukerLoader(str(path), disable_hook=True)
    for sid in scan_ids:
        entry: Dict[str, Any] = {"scan_id": sid}
        res["scans"].append(entry)
        try:
            ctrl.action_select_scan(sid)
            if args.reco is not None:
                ctrl.action_select_reco(args.reco)
            ok = _pump(
                root,
                ctrl,
                lambda: ctrl._viewer_volume is not None and ctrl.state.dataset.selected_reco_id is not None,
                args.timeout,
            )
            rid = ctrl.state.dataset.selected_reco_id
            entry["reco_id"] = rid
            if not ok:
                entry["error"] = "viewer showed no volume (or asked a memory question)"
                continue
            _settle(root, ctrl)
            if getattr(ctrl, "_viewer_hook_enabled", False):
                entry["skipped_comparison"] = "converter hook active in the viewer"
            else:
                scan = loader.get_scan(sid)
                data = scan.get_dataobj(rid)
                if isinstance(data, (tuple, list)):
                    sp = int(getattr(ctrl.state.viewer, "slicepack_index", 0) or 0)
                    sp = min(sp, len(data) - 1)
                    data = data[sp]
                else:
                    sp = None
                vs = ctrl.state.viewer
                aff = scan.get_affine(
                    rid,
                    space=vs.space,
                    override_subject_type=vs.subject_type if vs.space == "subject_ras" else None,
                    override_subject_pose=vs.subject_pose if vs.space == "subject_ras" else None,
                    flip_x=vs.flip_x,
                    flip_y=vs.flip_y,
                    flip_z=vs.flip_z,
                )
                if isinstance(aff, (tuple, list)):
                    aff = aff[min(sp or 0, len(aff) - 1)]
                data = np.asarray(data)
                while data.ndim < 3:
                    data = data[..., np.newaxis]
                ref_ras, _ = reorient_to_ras(data, np.asarray(aff, dtype=float))
                shown = _shown_volume(ctrl)
                entry["comparison"] = compare_values(shown, ref_ras, fixed_indices(np.shape(shown)))
            entry["displayed_text"] = _displayed_text(ctrl)
            entry["states"] = _capture_states(root, win, ctrl, out_dir, f"{stem}__scan{sid}", _tab_titles(win, args.tabs))
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["traceback"] = traceback.format_exc(limit=6)
    return res


def run_one(index: int, path_text: str, args: argparse.Namespace) -> Dict[str, Any]:
    path = Path(path_text).expanduser()
    stem = f"{index:03d}_{_slug(path.name)}"
    out_dir = Path(args.output_dir) / stem
    out_dir.mkdir(parents=True, exist_ok=True)
    res: Dict[str, Any] = {"index": index, "input": str(path), "output_dir": str(out_dir)}
    t0 = time.monotonic()
    if not path.exists():
        res["error"] = f"input does not exist: {path}"
        res["passed"] = False
        return res
    try:
        import tkinter as tk

        _block_modal_dialogs()
        from brkraw_viewer.app import bootstrap
        from brkraw_viewer.app.controller import ViewerController
        from brkraw_viewer.ui.main import MainWindow

        bootstrap.usable_area = lambda root: (0, 0, 1920, 1080)  # type: ignore[assignment]
        root = tk.Tk()
        try:
            root.geometry("1350x800+0+0")
            ctrl = ViewerController()
            win = MainWindow(root, ctrl)
            win.tabs.select_tab("Viewer")
            root.update()
            if _is_nifti(str(path)):
                res.update(_check_nifti(root, win, ctrl, path, out_dir, stem, args))
            else:
                res.update(_check_bruker(root, win, ctrl, path, out_dir, stem, args))
        finally:
            try:
                root.destroy()
            except Exception:
                pass
    except BaseException as exc:  # noqa: BLE001
        res["error"] = f"{type(exc).__name__}: {exc}"
        res["traceback"] = traceback.format_exc(limit=8)
    comps = []
    if "comparison" in res:
        comps.append(res["comparison"])
    comps.extend(s["comparison"] for s in res.get("scans", []) if "comparison" in s)
    bad = any(c.get("n_different", 0) != 0 for c in comps)
    scan_errs = any("error" in s for s in res.get("scans", []))
    state_errs = any(
        "error" in st for part in [res] + res.get("scans", []) for st in part.get("states", [])
    )
    res["passed"] = bool(comps) and not bad and "error" not in res and not scan_errs and not state_errs
    res["seconds"] = round(time.monotonic() - t0, 2)
    return res


def _maybe_reexec_under_xvfb(args: argparse.Namespace) -> None:
    if os.environ.get("DISPLAY") or os.environ.get(_REEXEC_ENV) or args.no_xvfb or sys.platform in ("darwin", "win32"):
        return
    xvfb = shutil.which("xvfb-run")
    if xvfb is None:
        raise SystemExit("error: no DISPLAY and xvfb-run not found; install xvfb or set DISPLAY")
    env = dict(os.environ, **{_REEXEC_ENV: "1"})
    os.execvpe(
        xvfb,
        [xvfb, "-a", "-s", f"-screen 0 {_SCREEN}", sys.executable, os.path.abspath(__file__), *sys.argv[1:]],
        env,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    chosen = select_inputs(args.inputs, args.task_index)
    _maybe_reexec_under_xvfb(args)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = [run_one(i, p, args) for i, p in chosen]
    summary = {
        "n_inputs": len(results),
        "n_passed": sum(1 for r in results if r.get("passed")),
        "results": results,
    }
    name = "summary.json" if len(chosen) == len(args.inputs) else f"summary_{chosen[0][0]:03d}.json"
    (out / name).write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"smoke_real_data: {summary['n_passed']}/{summary['n_inputs']} passed; summary: {out / name}")
    for r in results:
        print(f"  [{ 'PASS' if r.get('passed') else 'FAIL' }] {r['input']}")
    return 0 if summary["n_passed"] == summary["n_inputs"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
