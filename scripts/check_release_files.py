#!/usr/bin/env python3
"""Check the files of a release before the upload: exactly the seven that belong to it.

``python scripts/check_release_files.py --tag 0.6.1 --dir dist``

One general wheel (py3-none-any), one sdist and five platform wheels with the Rust 3D engine, all with the
version of the tag, with the right contents, and nothing else in the folder. Exit 0 when they are right,
1 otherwise. Standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
import tarfile
import zipfile
from email.parser import Parser
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_accel import CRATE_DIR, GENERAL_TAG, PACKAGE, ROOT, UNIX_FILE, WINDOWS_FILE, _wheel_text  # noqa: E402

COMPILED = (".so", ".pyd", ".dylib", ".dll")
PYTHON_TAG = "cp310-abi3"


def _manylinux(arch: str, older: str) -> str:
    """manylinux_2_<number>_<arch>, alone or joined by "." with the older name of the same number, in either order."""
    forms = [rf"manylinux_2_[0-9]+_{arch}"]
    for number, name in (pair.split(":") for pair in older.split()):
        new, old = rf"manylinux_2_{number}_{arch}", rf"{name}_{arch}"
        forms += [rf"{new}\.{old}", rf"{old}\.{new}"]
    return "(?:" + "|".join(forms) + ")"


# The closed list: system of the wheel -> the exact forms of its platform tag.
PLATFORMS: Dict[str, str] = {
    "Linux x86_64": _manylinux("x86_64", "5:manylinux1 12:manylinux2010 17:manylinux2014"),
    "Linux aarch64": _manylinux("aarch64", "17:manylinux2014"),
    "macOS x86_64": r"macosx_[0-9]+_[0-9]+_x86_64",
    "macOS arm64": r"macosx_[0-9]+_[0-9]+_arm64",
    "Windows AMD64": r"win_amd64",
}


def _listed(tag: str) -> bool:
    """Whether a full tag (python-abi-platform) is that of a platform wheel on the closed list."""
    return any(re.fullmatch(rf"{PYTHON_TAG}-(?:{platform})", tag) for platform in PLATFORMS.values())


def _version_problem(name: str, metadata: str, version: str) -> List[str]:
    found = Parser().parsestr(metadata, headersonly=True)["Version"]
    return [] if found == version else [f"{name}: its metadata has the version {found}, expected {version}"]


def check_wheel(path: Path, version: str) -> List[str]:
    tag = path.name[: -len(".whl")].split("-", 2)[2]
    if tag == GENERAL_TAG:
        compiled, pure = [], "Root-Is-Purelib: true"
    else:
        compiled = [f"{PACKAGE}/{WINDOWS_FILE if tag.endswith('win_amd64') else UNIX_FILE}"]
        pure = "Root-Is-Purelib: false"
    info_dir = f"{PACKAGE}-{version}.dist-info"
    with zipfile.ZipFile(path) as archive:
        found = [n for n in archive.namelist() if n.endswith(COMPILED)]
        wheel = archive.read(f"{info_dir}/WHEEL").decode("utf-8")
        metadata = archive.read(f"{info_dir}/METADATA").decode("utf-8")
    problems = _version_problem(path.name, metadata, version)
    if tag != GENERAL_TAG and not _listed(tag):
        problems.append(f"{path.name}: the tag {tag} of the file name is not on the list of the five systems")
    if found != compiled:
        problems.append(f"{path.name}: compiled files {found}, expected {compiled}")
    want = {pure} | {line for line in _wheel_text("", tag).splitlines() if line.startswith("Tag:")}
    got = {line for line in wheel.splitlines() if line.startswith(("Root-Is-Purelib:", "Tag:"))}
    if got != want:
        problems.append(f"{path.name}: WHEEL says {sorted(got)}, expected {sorted(want)}")
    if tag != GENERAL_TAG:
        # A compressed tag is one Tag line per name in WHEEL; joined again it has to be a listed form.
        names = [line.rsplit("-", 1)[-1] for line in wheel.splitlines() if line.startswith(f"Tag: {PYTHON_TAG}-")]
        if not _listed(f"{PYTHON_TAG}-" + ".".join(names)):
            problems.append(f"{path.name}: the platform tags {names} of WHEEL are not on the list of the five systems")
    return problems


def check_sdist(path: Path, version: str) -> List[str]:
    top = f"{PACKAGE}-{version}/"
    with tarfile.open(path) as archive:
        names = archive.getnames()
        info = archive.extractfile(top + "PKG-INFO")
        metadata = info.read().decode("utf-8") if info else ""
    problems = _version_problem(path.name, metadata, version)
    needed = [f"{CRATE_DIR}/Cargo.toml", f"{CRATE_DIR}/pyproject.toml", f"{CRATE_DIR}/src/lib.rs", "scripts/build_accel.py"]
    if (ROOT / CRATE_DIR / "Cargo.lock").is_file():
        needed.append(f"{CRATE_DIR}/Cargo.lock")
    for rel in needed:
        if top + rel not in names:
            problems.append(f"{path.name}: {rel} is missing")
    found = [n for n in names if n.endswith(COMPILED)]
    if found:
        problems.append(f"{path.name}: compiled files {found}, expected none")
    return problems


def check(folder: Path, version: str) -> List[str]:
    """What is wrong with the files in ``folder``; an empty list when all is right."""
    start = re.escape(f"{PACKAGE}-{version}")
    expected = {"the general wheel": rf"{start}-{GENERAL_TAG}\.whl", "the sdist": rf"{start}\.tar\.gz"}
    expected.update({f"the wheel for {name}": rf"{start}-{PYTHON_TAG}-{tag}\.whl" for name, tag in PLATFORMS.items()})
    files = sorted(folder.iterdir())
    problems, known = [], []
    for what, pattern in expected.items():
        hits = [f for f in files if re.fullmatch(pattern, f.name)]
        known += hits
        if len(hits) != 1:
            problems.append(f"{what} of {version}: {len(hits)} files, expected one")
    problems += [f"{f.name} does not belong to release {version}" for f in files if f not in known]
    for path in known:
        try:
            problems += check_wheel(path, version) if path.suffix == ".whl" else check_sdist(path, version)
        except (KeyError, OSError, zipfile.BadZipFile, tarfile.TarError) as error:
            problems.append(f"{path.name}: cannot be read ({error})")
    return problems


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", required=True, help="the release tag, which is the version")
    parser.add_argument("--dir", type=Path, required=True, help="the folder with the files")
    args = parser.parse_args(argv)
    if not args.dir.is_dir():
        print(f"error: no folder {args.dir}", file=sys.stderr)
        return 1
    problems = check(args.dir, args.tag)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"The seven files of {args.tag} are right.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
