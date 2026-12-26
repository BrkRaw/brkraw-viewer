#!/usr/bin/env python3
"""Refuse a prerelease package version on main (stdlib only).

main keeps only final releases: the version must be X.Y.Z. Reads
``version`` from pyproject.toml unless ``--version V`` is given.
Exit 0 when final, 1 otherwise (a, b, rc, dev, post and local versions are not final).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
FINAL_RE = re.compile(r"^\d+(?:\.\d+)*$")


def read_version(root: Path) -> Optional[str]:
    text = (root / "pyproject.toml").read_text(encoding="utf-8").lstrip("\ufeff")
    match = re.search(r"^version\s*=\s*[\"']([^\"']+)[\"']", text, re.MULTILINE)
    return match.group(1) if match else None


def is_final(version: str) -> bool:
    return bool(FINAL_RE.match(version.strip()))


def main(argv: Optional[List[str]] = None, root: Optional[Path] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", default=None, help="Version to check instead of reading pyproject.toml")
    args = ap.parse_args(argv)
    version = args.version or read_version(root or REPO_ROOT)
    if not version:
        print("main-final-only: no version found in pyproject.toml.", file=sys.stderr)
        return 1
    if not is_final(version):
        print(
            f"main-final-only: version {version!r} is not a final release; "
            "main keeps only final X.Y.Z, merge the final release/X.Y.Z branch instead.",
            file=sys.stderr,
        )
        return 1
    print(f"main-final-only: version {version} is final")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
