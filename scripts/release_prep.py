#!/usr/bin/env python3
"""Prepare a brkraw-viewer release locally: bump the version files, keep the release notes.

What it changes (and nothing else):

- ``pyproject.toml``: ``version``, the ``Development Status`` classifier (if present) and
  both engine pins ``brkraw-viewer-accel==<version>`` (``[project].dependencies``,
  whose environment marker is kept, and the ``[accel]`` extra)
- ``src/accel/pyproject.toml`` and ``src/accel/Cargo.toml``: the accelerator version
  (Cargo form in ``Cargo.toml``: 0.6.0b4 -> 0.6.0-beta.4)
- ``src/accel/src/lib.rs``: the engine's ``__version__`` line
- ``src/brkraw_viewer/__init__.py``: ``__version__`` (only if the file defines it)
- ``CITATION.cff``: ``version:`` and ``date-released:`` (only if the file exists)
- ``README.md``: ``brkraw-viewer (vX)`` and the BibTeX block made from CITATION.cff
  (each only when the marker is present)
- ``docs/index.md``: the "current pre-release / current release" line (only if present)
- ``RELEASE_NOTES.md``: the first heading (``# Release vX``) and the ``Date:`` line;
  a leading ``## Unreleased`` heading becomes the ``# Release vX`` heading.

It runs no Git command and uses no network. Every check runs before the first file
is written, so a refused run leaves the tree unchanged. ``--dry-run`` prints the
changes as a diff and writes nothing.

After the version files it refreshes ``docs/dev/contributors.md`` with
``scripts/update_contributors.py`` (local git history, no network);
``--skip-contributors`` leaves that page alone.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]

INIT_REL = "src/brkraw_viewer/__init__.py"
README_REL = "README.md"
CITATION_REL = "CITATION.cff"
PYPROJECT_REL = "pyproject.toml"
DOCS_INDEX_REL = "docs/index.md"
NOTES_REL = "RELEASE_NOTES.md"
CONTRIBUTORS_REL = "docs/dev/contributors.md"

# Versions: X.Y.Z or X.Y.Z{a,b,rc}N, no leading "v" (tags use the same text).
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
PYPROJECT_VERSION_RE = re.compile(r"^version\s*=\s*['\"]([^'\"]+)['\"]\s*$", re.MULTILINE)
INIT_VERSION_RE = re.compile(r"^__version__\s*=\s*['\"][^'\"]+['\"]\s*$", re.MULTILINE)
DOCS_LINE_RE = re.compile(
    r"This documentation describes brkraw-viewer \d+\.\d+ \(current (?:pre-release|release): [^)]+\)\."
)


def _load_verify_module():
    """verify_release_version.py next to this file (shared names and the Cargo version form)."""
    path = Path(__file__).resolve().parent / "verify_release_version.py"
    spec = importlib.util.spec_from_file_location("_viewer_verify_release_version", path)
    module = importlib.util.module_from_spec(spec)
    old_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # no __pycache__ in the tree, also in --dry-run
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = old_flag
    return module


_verify = _load_verify_module()

BRKRAW_REQ_RE = re.compile(r"""(?P<q>["'])brkraw\s*(?:[<>=!~][^"']*)?(?P=q)""")


class ReleasePrepError(Exception):
    pass


def parse_version(version: str) -> Tuple[str, Optional[str]]:
    """Return (major.minor, pre-release kind or None); refuse other forms."""
    match = VERSION_RE.match(version)
    if not match:
        raise ReleasePrepError(
            f"Version {version!r} is not X.Y.Z or X.Y.Z(a|b|rc)N (no leading 'v')."
        )
    return f"{match.group(1)}.{match.group(2)}", match.group(4)


def development_status(version: str) -> str:
    _, pre = parse_version(version)
    if pre == "a":
        return "3 - Alpha"
    if pre in ("b", "rc"):
        return "4 - Beta"
    return "5 - Production/Stable"


def _sub_once(pattern: str, repl: str, text: str, what: str, flags: int = 0) -> str:
    new_text, count = re.subn(pattern, lambda _m: repl, text, count=1, flags=flags)
    if count != 1:
        raise ReleasePrepError(f"Could not find {what}.")
    return new_text


def update_pyproject(text: str, version: str) -> str:
    text = _sub_once(
        PYPROJECT_VERSION_RE.pattern, f'version = "{version}"', text,
        f"version in {PYPROJECT_REL}", flags=re.MULTILINE,
    )
    classifier = r"^\s*[\"']Development Status :: [^\"']+[\"'],?\s*$"
    if re.search(classifier, text, re.MULTILINE):
        text = _sub_once(
            classifier, f"    'Development Status :: {development_status(version)}',", text,
            f"the Development Status classifier in {PYPROJECT_REL}", flags=re.MULTILINE,
        )
    return text


def update_accel_pin(text: str, version: str) -> str:
    """Write ``version`` into both engine pins; refuse when one of them is missing."""
    pins = _verify.find_accel_pins(text)
    for what, span in pins:
        if span is None:
            raise ReleasePrepError(f"Could not find {what}.")
    # From the end of the file, so that the earlier span stays valid.
    for _what, (start, end) in sorted(pins, key=lambda pin: pin[1], reverse=True):
        text = text[:start] + version + text[end:]
    return text


def update_accel_pyproject(text: str, version: str) -> str:
    return _sub_once(
        r"""^version\s*=\s*['"][^'"]+['"][ \t]*$""", f'version = "{version}"', text,
        f"version in {_verify.ACCEL_PYPROJECT_REL}", flags=re.MULTILINE,
    )


def update_accel_cargo(text: str, version: str) -> str:
    new_text, count = _verify.CARGO_VERSION_RE.subn(
        lambda m: f'{m.group(1)}"{_verify.cargo_version(version)}"', text, count=1
    )
    if count != 1:
        raise ReleasePrepError(f"Could not find the [package] version in {_verify.ACCEL_CARGO_REL}.")
    return new_text


def update_accel_lib(text: str, version: str) -> str:
    new_text, count = _verify.LIB_VERSION_RE.subn(lambda m: f"{m.group(1)}{version}", text, count=1)
    if count != 1:
        raise ReleasePrepError(f"Could not find the __version__ line in {_verify.ACCEL_LIB_REL}.")
    return new_text


def brkraw_range(brkraw: str) -> str:
    """Return ``brkraw>=X.Y.Z,<X.(Y+1)`` for X.Y.Z or X.Y.ZrcN."""
    match = VERSION_RE.match(brkraw)
    if not match:
        raise ReleasePrepError(
            f"--brkraw {brkraw!r} is not X.Y.Z or X.Y.Z(a|b|rc)N (no leading 'v')."
        )
    return f"brkraw>={brkraw},<{match.group(1)}.{int(match.group(2)) + 1}"


def update_brkraw_requirement(text: str, brkraw: str) -> str:
    """Rewrite the brkraw entry of ``[project].dependencies``; [tool.uv] is not touched."""
    req = brkraw_range(brkraw)
    start = re.search(r"^dependencies\s*=\s*\[", text, re.MULTILINE)
    if not start:
        raise ReleasePrepError(f"Could not find [project].dependencies in {PYPROJECT_REL}.")
    end = text.index("\n]", start.end())
    block = text[start.end():end]
    new_block, count = BRKRAW_REQ_RE.subn(
        lambda m: f"{m.group('q')}{req}{m.group('q')}", block, count=1
    )
    if count != 1:
        raise ReleasePrepError(f"Could not find the brkraw requirement in {PYPROJECT_REL}.")
    return text[:start.end()] + new_block + text[end:]


def update_init(text: str, version: str) -> str:
    return _sub_once(
        INIT_VERSION_RE.pattern, f"__version__ = '{version}'", text,
        f"__version__ in {INIT_REL}", flags=re.MULTILINE,
    )


def update_citation(text: str, version: str, date: str) -> str:
    text = _sub_once(
        r"^version:\s*\"?[0-9A-Za-z.\-]+\"?\s*$", f'version: "{version}"', text,
        f"version: in {CITATION_REL}", flags=re.MULTILINE,
    )
    new_text, count = re.subn(
        r"^date-released:\s*.*$", lambda _m: f'date-released: "{date}"', text,
        count=1, flags=re.MULTILINE,
    )
    return new_text if count else text


def update_docs_index(text: str, version: str) -> str:
    major_minor, pre = parse_version(version)
    kind = "pre-release" if pre else "release"
    return _sub_once(
        DOCS_LINE_RE.pattern,
        f"This documentation describes brkraw-viewer {major_minor} (current {kind}: {version}).",
        text, f"the 'This documentation describes brkraw-viewer ...' line in {DOCS_INDEX_REL}",
    )


def _load_bibtex_module(root: Path):
    path = root / "scripts" / "update_readme_bibtex.py"
    spec = importlib.util.spec_from_file_location("_viewer_update_readme_bibtex", path)
    if spec is None or spec.loader is None:
        raise ReleasePrepError(f"Cannot load {path}.")
    module = importlib.util.module_from_spec(spec)
    old_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # no __pycache__ in the tree, also in --dry-run
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = old_flag
    return module


def update_readme(text: str, version: str, citation_text: Optional[str], root: Path) -> str:
    text = re.sub(
        r"brkraw-viewer\s+\(v[0-9A-Za-z.\-]+\)", lambda _m: f"brkraw-viewer (v{version})",
        text, count=1,
    )
    if citation_text is None:
        return text
    bib = _load_bibtex_module(root)
    if bib.BEGIN not in text:
        return text
    import yaml

    cff = yaml.safe_load(citation_text)
    if not isinstance(cff, dict):
        raise ReleasePrepError(f"{CITATION_REL} is not a mapping.")
    block = f"{bib.BEGIN}\n```biblatex\n{bib.cff_to_biblatex(cff)}```\n{bib.END}"
    pattern = re.escape(bib.BEGIN) + r".*?" + re.escape(bib.END)
    new_text, count = re.subn(pattern, lambda _m: block, text, count=1, flags=re.DOTALL)
    if count != 1:
        raise ReleasePrepError(f"Could not find the BibTeX block markers in {README_REL}.")
    return new_text


def add_requires_line(text: str, brkraw: str) -> str:
    """Add one 'Requires brkraw ...' line after the heading/Date block."""
    line = f"Requires {brkraw_range(brkraw).replace('brkraw', 'brkraw ', 1)}"
    lines = [l for l in text.splitlines(keepends=True) if not l.startswith("Requires brkraw ")]
    for i, l in enumerate(lines):
        if l.startswith("Date:"):
            lines[i + 1:i + 1] = [f"\n{line}\n"]
            return "".join(lines)
    lines[1:1] = [f"\n{line}\n"]
    return "".join(lines)


def update_release_notes(text: str, version: str, date: str) -> str:
    """Set the first heading and Date line; a leading '## Unreleased' becomes the heading."""
    lines = text.splitlines(keepends=True)
    if lines and re.match(r"^# Release v\S+", lines[0]):
        lines[0] = f"# Release v{version}\n"
        first_section = next((i for i, l in enumerate(lines) if l.startswith("## ")), len(lines))
        for i in range(1, first_section):
            if lines[i].startswith("Date:"):
                lines[i] = f"Date: {date}\n"
                break
        else:
            lines[1:1] = [f"\nDate: {date}\n"]
        return "".join(lines)
    if lines and re.match(r"^## Unreleased\s*$", lines[0], re.IGNORECASE):
        lines[0] = f"# Release v{version}\n\nDate: {date}\n"
        return "".join(lines)
    raise ReleasePrepError(
        f"{NOTES_REL} must start with '# Release vX' or '## Unreleased'; nothing was changed."
    )


def plan_release(
    root: Path, version: str, *, date: str, docs_index: bool = True,
    brkraw: Optional[str] = None,
) -> Tuple[str, Dict[str, Tuple[str, str]], List[str]]:
    """Compute every change in memory. Returns (previous version, {rel: (old, new)}, notes)."""
    parse_version(version)
    messages: List[str] = []

    def read(rel: str) -> str:
        path = root / rel
        if not path.is_file():
            raise ReleasePrepError(f"Missing {rel}.")
        return path.read_text(encoding="utf-8")

    def optional(rel: str) -> Optional[str]:
        path = root / rel
        if path.is_file():
            return path.read_text(encoding="utf-8")
        messages.append(f"Note: {rel} not found; skipped.")
        return None

    old: Dict[str, str] = {rel: read(rel) for rel in (README_REL, PYPROJECT_REL, NOTES_REL)}
    match = PYPROJECT_VERSION_RE.search(old[PYPROJECT_REL])
    if not match:
        raise ReleasePrepError(f"No version line in {PYPROJECT_REL}.")
    previous = match.group(1)
    if previous == version:
        raise ReleasePrepError(f"The version is already {version}.")

    new: Dict[str, str] = {
        PYPROJECT_REL: update_accel_pin(update_pyproject(old[PYPROJECT_REL], version), version),
        NOTES_REL: update_release_notes(old[NOTES_REL], version, date),
    }
    for rel, update in (
        (_verify.ACCEL_PYPROJECT_REL, update_accel_pyproject),
        (_verify.ACCEL_CARGO_REL, update_accel_cargo),
        (_verify.ACCEL_LIB_REL, update_accel_lib),
    ):
        old[rel] = read(rel)
        new[rel] = update(old[rel], version)

    if brkraw is not None:
        new[PYPROJECT_REL] = update_brkraw_requirement(new[PYPROJECT_REL], brkraw)
        new[NOTES_REL] = add_requires_line(new[NOTES_REL], brkraw)

    init_text = optional(INIT_REL)
    if init_text is not None:
        if INIT_VERSION_RE.search(init_text):
            old[INIT_REL] = init_text
            new[INIT_REL] = update_init(init_text, version)
        else:
            messages.append(f"Note: {INIT_REL} defines no __version__; skipped.")

    citation_text = optional(CITATION_REL)
    new_citation = None
    if citation_text is not None:
        old[CITATION_REL] = citation_text
        new_citation = update_citation(citation_text, version, date)
        new[CITATION_REL] = new_citation
    new[README_REL] = update_readme(old[README_REL], version, new_citation, root)

    if docs_index:
        index_text = optional(DOCS_INDEX_REL)
        if index_text is not None:
            old[DOCS_INDEX_REL] = index_text
            try:
                new[DOCS_INDEX_REL] = update_docs_index(index_text, version)
            except ReleasePrepError as exc:
                messages.append(f"Note: {exc} {DOCS_INDEX_REL} left unchanged.")
                new[DOCS_INDEX_REL] = index_text

    changes = {rel: (old[rel], new[rel]) for rel in new if new[rel] != old[rel]}
    return previous, changes, messages


def main(argv: Optional[List[str]] = None, root: Optional[Path] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version_pos", nargs="?", metavar="VERSION", help="Release version (same as --version)")
    parser.add_argument("--version", default=None, help="Release version, e.g. 0.5.0 or 0.5.0rc1 (no leading v)")
    parser.add_argument("--date", default=None, help="Date for the release notes (default: today, YYYY-MM-DD)")
    parser.add_argument("--skip-docs-index", action="store_true", help="Leave docs/index.md unchanged")
    parser.add_argument("--skip-contributors", action="store_true", help="Do not refresh docs/dev/contributors.md")
    parser.add_argument("--brkraw", default=None, metavar="X.Y.Z",
                        help="Set the brkraw requirement to brkraw>=X.Y.Z,<X.(Y+1) (default: unchanged)")
    parser.add_argument("--dry-run", action="store_true", help="Print the changes as a diff; write nothing")
    args = parser.parse_args(argv)
    if args.version and args.version_pos:
        parser.error("give the version either as VERSION or --version, not both")
    version = args.version or args.version_pos
    if not version:
        parser.error("a version is required (VERSION or --version)")
    root = root or REPO_ROOT
    date = args.date or dt.date.today().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        print(f"error: --date must be YYYY-MM-DD, got {date!r}", file=sys.stderr)
        return 2

    try:
        previous, changes, messages = plan_release(
            root, version, date=date, docs_index=not args.skip_docs_index,
            brkraw=args.brkraw,
        )
    except ReleasePrepError as exc:
        print(f"error: {exc} Nothing was written.", file=sys.stderr)
        return 1

    for message in messages:
        print(message)
    if args.dry_run:
        print(f"[dry-run] {previous} -> {version}; would update {len(changes)} file(s):")
        for rel, (old_text, new_text) in changes.items():
            sys.stdout.writelines(
                difflib.unified_diff(
                    old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                    fromfile=f"a/{rel}", tofile=f"b/{rel}", n=0,
                )
            )
        if not args.skip_contributors:
            print(f"[dry-run] would refresh {CONTRIBUTORS_REL} with scripts/update_contributors.py")
        return 0

    for rel, (_old_text, new_text) in changes.items():
        (root / rel).write_text(new_text, encoding="utf-8")
    print(f"{previous} -> {version}")
    for rel in changes:
        print(f"Updated {rel}")
    if not args.skip_contributors:
        cmd = [
            sys.executable, str(root / "scripts" / "update_contributors.py"),
            "--source", "git", "--output", str(root / CONTRIBUTORS_REL),
        ]
        if subprocess.run(cmd, cwd=str(root), check=False).returncode != 0:
            print("error: contributor refresh failed.", file=sys.stderr)
            return 1
        print(f"Updated {CONTRIBUTORS_REL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
