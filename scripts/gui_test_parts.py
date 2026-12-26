#!/usr/bin/env python3
"""Run one part of the test files in short pytest processes.

Every GUI window opened and closed in a process makes the next one slower, so
the files of a part run in small groups, each group in its own pytest process.

    python scripts/gui_test_parts.py --part I --parts N [-m EXPR] [--list]

The files are tests/test_*.py. The parts are balanced by the measured seconds
of each file (scripts/gui_seconds.json; 0.5 s for a file it does not list): the
longest files first, each to the part with the fewest seconds so far. A part
runs its files sorted by name. ``-m`` is handed to pytest. A failed group does
not stop the later ones; the exit code is 1 if any group failed. Stdlib only,
Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
GROUP_SIZE = 8
SECONDS_FILE = "scripts/gui_seconds.json"
# A file that SECONDS_FILE does not list.
DEFAULT_SECONDS = 0.5
# pytest: no test collected, or every test deselected.
NO_TESTS_COLLECTED = 5


def test_files(root: Path) -> List[str]:
    """Return every tests/test_*.py below root, relative to it, sorted by name."""
    return sorted(path.relative_to(root).as_posix() for path in root.glob("tests/test_*.py"))


def file_seconds(root: Path) -> Dict[str, float]:
    """Return the measured seconds by file name; empty without SECONDS_FILE."""
    path = root / SECONDS_FILE
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def part_files(
    files: Sequence[str], part: int, parts: int, seconds: Optional[Dict[str, float]] = None
) -> List[str]:
    """Return the files of part `part` (from 1) of `parts`, sorted by name."""
    seconds = seconds or {}
    loads = [0.0] * parts
    chosen: List[List[str]] = [[] for _ in range(parts)]
    for name in sorted(files, key=lambda name: (-seconds.get(name, DEFAULT_SECONDS), name)):
        lightest = loads.index(min(loads))
        chosen[lightest].append(name)
        loads[lightest] += seconds.get(name, DEFAULT_SECONDS)
    return sorted(chosen[part - 1])


def groups(files: Sequence[str], size: int = GROUP_SIZE) -> List[List[str]]:
    """Split files into consecutive groups of at most `size`."""
    return [list(files[start : start + size]) for start in range(0, len(files), size)]


def run_groups(
    files: Sequence[str], root: Path, run: Callable[..., int], marker: Optional[str] = None
) -> int:
    """Run each group in its own pytest process; return 1 if any group failed."""
    batches = groups(files)
    failed = []
    select = [] if marker is None else ["-m", marker]
    for number, batch in enumerate(batches, start=1):
        label = "group {}/{}".format(number, len(batches))
        # Flushed so the line stays ahead of the child's output in the CI log.
        print("== {}: {}".format(label, " ".join(batch)), flush=True)
        code = run([sys.executable, "-m", "pytest", "-q", *select, *batch], cwd=str(root))
        if code not in (0, NO_TESTS_COLLECTED):
            message = "{} failed (pytest exit code {}): {}".format(label, code, " ".join(batch))
            print(message, flush=True)
            failed.append(message)
    if failed:
        print("{} of {} groups failed:".format(len(failed), len(batches)))
        for message in failed:
            print("  " + message)
        return 1
    return 0


def main(
    argv: Optional[Sequence[str]] = None,
    root: Path = ROOT,
    run: Callable[..., int] = subprocess.call,
) -> int:
    parser = argparse.ArgumentParser(description="Run one part of the test files in short pytest processes.")
    parser.add_argument("--part", type=int, required=True, help="the part to run, from 1")
    parser.add_argument("--parts", type=int, required=True, help="the number of parts")
    parser.add_argument("-m", dest="marker", metavar="EXPR", help="run only the tests matching EXPR (pytest -m)")
    parser.add_argument("--list", action="store_true", help="print the files of the part and run nothing")
    args = parser.parse_args(argv)
    if args.parts < 1 or not 1 <= args.part <= args.parts:
        parser.error("part {} of {} is out of range".format(args.part, args.parts))

    every = test_files(root)
    if not every:
        print("no tests/test_*.py below {}".format(root), file=sys.stderr)
        return 1
    files = part_files(every, args.part, args.parts, file_seconds(root))
    if args.list:
        for name in files:
            print(name)
        return 0
    return run_groups(files, root, run, args.marker)


if __name__ == "__main__":
    sys.exit(main())
