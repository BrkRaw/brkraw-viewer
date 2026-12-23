#!/usr/bin/env python3
"""Check that a release tag is exactly the package version, accelerator included.

Used by the release workflows before tagging, releasing and publishing:
the tag must be X.Y.Z or X.Y.Z(a|b|rc)N, with no leading "v", and equal to
``project.version`` in ``pyproject.toml`` of the checked-out commit.
The accelerator (brkraw-viewer-accel) is released with the viewer, so
``src/accel/pyproject.toml``, ``src/accel/Cargo.toml`` (Cargo form of the
version), the ``__version__`` line of ``src/accel/src/lib.rs`` and the
``[accel]`` extra pin must carry the same version.
Exit 0 when they match, 1 otherwise. The tag comes from ``--tag`` or the
``TAG`` environment variable.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?$")
ACCEL_PYPROJECT_REL = "src/accel/pyproject.toml"
ACCEL_CARGO_REL = "src/accel/Cargo.toml"
ACCEL_LIB_REL = "src/accel/src/lib.rs"
CARGO_PRE = {"a": "alpha", "b": "beta", "rc": "rc"}
ACCEL_PIN_RE = re.compile(r"""["']brkraw-viewer-accel\s*==\s*([^"'\s;,]+)\s*["']""")
# The ``version`` line of the [package] table (dependency versions are not at a line start).
CARGO_VERSION_RE = re.compile(
    r"""(^\[package\][^\n]*\n(?:(?!\[)[^\n]*\n)*?version\s*=\s*)["']([^"']+)["']""", re.MULTILINE
)
# The line that sets the engine's own ``__version__`` (PEP 440 form).
LIB_VERSION_RE = re.compile(
    r"""(^[ \t]*m\.add\(\s*"__version__"\s*,\s*")([^"\n]*)(?="\s*\))""", re.MULTILINE
)


def cargo_version(version: str) -> str:
    """PEP 440 release version in Cargo (SemVer) form: 0.6.0b4 -> 0.6.0-beta.4."""
    match = re.match(r"^(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?$", version)
    if not match:
        raise ValueError(f"{version!r} is not X.Y.Z or X.Y.Z(a|b|rc)N")
    base, pre, number = match.groups()
    return base if pre is None else f"{base}-{CARGO_PRE[pre]}.{number}"


def read_version(root: Path) -> Optional[str]:
    text = (root / "pyproject.toml").read_text(encoding="utf-8").lstrip("﻿")
    match = re.search(r"^version\s*=\s*[\"']([^\"']+)[\"']", text, re.MULTILINE)
    return match.group(1) if match else None


def _search(root: Path, rel: str, pattern: "re.Pattern[str]", group: int = 1) -> Optional[str]:
    path = root / rel
    if not path.is_file():
        return None
    match = pattern.search(path.read_text(encoding="utf-8").lstrip("\ufeff"))
    return match.group(group) if match else None


def check_accel(version: str, root: Path) -> Optional[str]:
    """Return None when the accelerator versions and the extra pin agree with ``version``."""
    project_version = re.compile(r"""^version\s*=\s*["']([^"']+)["']""", re.MULTILINE)
    found = (
        ("the version in " + ACCEL_PYPROJECT_REL, version,
         _search(root, ACCEL_PYPROJECT_REL, project_version)),
        ("the version in " + ACCEL_CARGO_REL, cargo_version(version),
         _search(root, ACCEL_CARGO_REL, CARGO_VERSION_RE, 2)),
        ("the __version__ line in " + ACCEL_LIB_REL, version,
         _search(root, ACCEL_LIB_REL, LIB_VERSION_RE, 2)),
        ("the brkraw-viewer-accel== pin of the [accel] extra in pyproject.toml", version,
         _search(root, "pyproject.toml", ACCEL_PIN_RE)),
    )
    wrong = [f"{what} is {got!r}, expected {want!r}" for what, want, got in found if got != want]
    return "; ".join(wrong) or None


def check(tag: str, root: Path) -> Optional[str]:
    """Return None when the tag matches, otherwise the reason."""
    if not VERSION_RE.match(tag):
        return f"tag {tag!r} is not X.Y.Z or X.Y.Z(a|b|rc)N without a leading 'v'"
    version = read_version(root)
    if not version:
        return "no version in pyproject.toml"
    if version != tag:
        return f"tag {tag!r} does not match version {version!r} in pyproject.toml"
    return check_accel(tag, root)


def main(argv: Optional[List[str]] = None, root: Optional[Path] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", default=os.environ.get("TAG", ""), help="Tag to check (default: $TAG)")
    args = parser.parse_args(argv)
    reason = check(args.tag.strip(), root or REPO_ROOT)
    if reason:
        print(f"Release version check failed: {reason}.", file=sys.stderr)
        return 1
    print(f"Release version check passed: {args.tag.strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
