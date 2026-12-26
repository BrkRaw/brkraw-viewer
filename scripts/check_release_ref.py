#!/usr/bin/env python3
"""Refuse a release unless it comes from main or release/X.Y.Z (stdlib only, Python 3.9+).

Rules (main keeps only final releases):
  * a prerelease X.Y.Z(a|b|rc)N is accepted only on the release branch of its
    base version (<prefix>X.Y.Z); on main it is refused;
  * a final X.Y.Z is accepted on <prefix>X.Y.Z or on the main ref;
  * a final version X.Y.Z additionally needs a prerelease tag X.Y.Z(a|b|rc)N
    on an ancestor of, or equal to, the tag's commit, and (unless
    --skip-testpypi) that prerelease must be listed on TestPyPI.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.request

PROJECT = "brkraw-viewer"
FINAL_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")
BASE_RE = re.compile(r"^v?(\d+(?:\.\d+)*)(?:(?:a|b|rc)\d+)?$")


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def is_ancestor(rev: str, main_ref: str) -> bool:
    return git("merge-base", "--is-ancestor", f"{rev}^{{commit}}", main_ref).returncode == 0


def list_tags() -> list:
    return git("tag", "--list").stdout.split()


def testpypi_versions(project: str) -> set:
    url = f"https://test.pypi.org/pypi/{project}/json"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return set(json.loads(resp.read().decode("utf-8")).get("releases", {}))


def find_prerelease(tag: str, base: str, tags: list) -> list:
    pat = re.compile(r"^v?" + re.escape(base) + r"(?:a|b|rc)\d+$")
    return [t for t in tags if pat.match(t) and is_ancestor(t, tag)]


def ref_exists(ref: str) -> bool:
    return git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0


def check(tag: str, main_ref: str, skip_testpypi: bool, release_ref_prefix: str = "origin/release/") -> str:
    if git("rev-parse", "--verify", "--quiet", f"{tag}^{{commit}}").returncode != 0:
        raise SystemExit(f"tag {tag} not found")
    bm = BASE_RE.match(tag)
    is_final = bool(FINAL_RE.match(tag))
    rel_ref = f"{release_ref_prefix}{bm.group(1)}" if bm else None
    on_release = bool(rel_ref) and ref_exists(rel_ref) and is_ancestor(tag, rel_ref)
    if not is_final:
        # main-final-only rule: a prerelease lives on release/X.Y.Z, never on main.
        if on_release:
            return f"{tag} is a prerelease on {rel_ref}"
        if is_ancestor(tag, main_ref):
            raise SystemExit(
                f"prerelease {tag} is on {main_ref}; main keeps only final releases, "
                f"a prerelease is accepted only on {rel_ref or release_ref_prefix + 'X.Y.Z'}"
            )
        raise SystemExit(f"prerelease {tag} is not on {rel_ref or release_ref_prefix + 'X.Y.Z'}; only release/X.Y.Z carries prereleases")
    if on_release:
        matched = rel_ref
    elif is_ancestor(tag, main_ref):
        matched = main_ref
    else:
        tried = [main_ref] + ([rel_ref] if rel_ref else [])
        raise SystemExit(f"tag {tag} is on neither {' nor '.join(tried)}; only main or release/X.Y.Z is released")
    main_ref = matched
    m = FINAL_RE.match(tag)
    base = m.group(1)
    cands = find_prerelease(tag, base, list_tags())
    if not cands:
        raise SystemExit(f"final {tag} needs a prerelease tag {base}(a|b|rc)N before it on {main_ref}")
    if skip_testpypi:
        return f"{tag} accepted, prerelease {sorted(cands)[-1]} (TestPyPI not checked)"
    try:
        listed = testpypi_versions(PROJECT)
    except Exception as exc:  # network or JSON failure refuses the release
        raise SystemExit(f"cannot read TestPyPI listing for {PROJECT}: {exc}")
    for t in sorted(cands, reverse=True):
        if t.lstrip("v") in listed:
            return f"{tag} accepted, prerelease {t} is on TestPyPI"
    raise SystemExit(f"no prerelease of {base} ({', '.join(sorted(cands))}) is listed on TestPyPI")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--main-ref", default="origin/main")
    ap.add_argument("--release-ref-prefix", default="origin/release/")
    ap.add_argument("--skip-testpypi", action="store_true")
    a = ap.parse_args()
    print(check(a.tag, a.main_ref, a.skip_testpypi, a.release_ref_prefix))
    return 0


if __name__ == "__main__":
    sys.exit(main())
