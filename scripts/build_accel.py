#!/usr/bin/env python3
"""The Rust 3D engine of the package: build it into a checkout, or put it into a platform wheel.

``python scripts/build_accel.py``
    builds src/accel with maturin and puts the compiled file into the package folder of this checkout.
    After that ``pip install -e .`` draws in Rust. Needs maturin, Rust and Python 3.10 or newer.

``python scripts/build_accel.py --into GENERAL.whl --from MODULE.whl --out DIR``
    writes the platform wheel: the general wheel (py3-none-any) plus the one compiled file of the wheel
    that maturin made from src/accel, with the platform tag of that wheel. Only WHEEL and RECORD change.
    The same two files give the same bytes every time. MODULE.whl may also be a platform wheel of the
    package itself: its compiled file is taken.

Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

# What another package has to change to use this script.
PACKAGE = "brkraw_viewer"  # the import package that takes the compiled file
PACKAGE_DIR = "src/brkraw_viewer"  # its folder in the checkout
CRATE_DIR = "src/accel"  # the Rust module, built with maturin
MODULE = "_accel"  # the name of the compiled module
MIN_PYTHON = (3, 10)  # abi3-py310 in src/accel/Cargo.toml

ROOT = Path(__file__).resolve().parents[1]
UNIX_FILE, WINDOWS_FILE = MODULE + ".abi3.so", MODULE + ".pyd"
GENERAL_TAG = "py3-none-any"
MODULE_TAG_RE = re.compile(r"^cp\d+-abi3-[A-Za-z0-9_.]+$")


class BuildError(Exception):
    pass


def _name_parts(wheel: Path) -> Tuple[str, str, str]:
    """(name, version, tag) of a wheel's file name."""
    parts = wheel.name[: -len(".whl")].split("-") if wheel.name.endswith(".whl") else []
    if len(parts) != 5:
        raise BuildError(f"{wheel.name} is not the name of a wheel (name-version-python-abi-platform.whl)")
    return parts[0], parts[1], "-".join(parts[2:])


def compiled_file(module: Path) -> Tuple[str, bytes]:
    """(file name, content) of the one compiled file in the wheel that maturin made."""
    tag = _name_parts(module)[2]
    if not MODULE_TAG_RE.match(tag):
        raise BuildError(f"{module.name} has the tag {tag}, expected cp3X-abi3-<platform>")
    want = WINDOWS_FILE if tag.split("-")[2].startswith("win") else UNIX_FILE
    with zipfile.ZipFile(module) as archive:
        found = [n for n in archive.namelist() if n.endswith((".so", ".pyd", ".dylib", ".dll"))]
        if len(found) != 1 or found[0].rsplit("/", 1)[-1] != want:
            raise BuildError(f"{module.name} must hold exactly one compiled file, {want}; it holds {found}")
        return want, archive.read(found[0])


def _record_row(name: str, content: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode("ascii")
    return f"{name},sha256={digest},{len(content)}\n"


def _wheel_text(text: str, tag: str) -> str:
    """The WHEEL file for ``tag``, one Tag line per platform of a compressed tag."""
    python, abi, platforms = tag.split("-")
    lines = [line for line in text.splitlines() if line and not line.startswith(("Root-Is-Purelib:", "Tag:"))]
    lines.append("Root-Is-Purelib: false")
    lines += [f"Tag: {python}-{abi}-{platform}" for platform in platforms.split(".")]
    return "\n".join(lines) + "\n"


def platform_wheel(general: Path, module: Path, out: Path) -> Path:
    """Write the platform wheel made of the general wheel and the compiled file; return its path."""
    name, version, general_tag = _name_parts(general)
    _crate, module_version, tag = _name_parts(module)
    if name != PACKAGE or general_tag != GENERAL_TAG:
        raise BuildError(f"{general.name} is not the general wheel {PACKAGE}-<version>-{GENERAL_TAG}.whl")
    if module_version != version:
        raise BuildError(f"the versions differ: {general.name} and {module.name}")
    file_name, content = compiled_file(module)
    added = f"{PACKAGE}/{file_name}"
    info_dir = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(general) as archive:
        entries = [(info, archive.read(info)) for info in archive.infolist()]
    names = [info.filename for info, _content in entries]
    if any(n.endswith((".so", ".pyd")) for n in names):
        raise BuildError(f"{general.name} already holds a compiled file")
    contents = {info.filename: data for info, data in entries}
    wheel_name, record_name = f"{info_dir}/WHEEL", f"{info_dir}/RECORD"
    if wheel_name not in contents or record_name not in contents:
        raise BuildError(f"{general.name} has no {wheel_name} or no {record_name}")

    wheel = _wheel_text(contents[wheel_name].decode("utf-8"), tag).encode("utf-8")
    rows = contents[record_name].decode("utf-8").splitlines(keepends=True)
    at = [i for i, row in enumerate(rows) if row.startswith(wheel_name + ",")]
    if len(at) != 1:
        raise BuildError(f"{record_name} of {general.name} has no single line for {wheel_name}")
    rows[at[0]] = _record_row(wheel_name, wheel)
    rows.insert(0, _record_row(added, content))
    changed = {wheel_name: wheel, record_name: "".join(rows).encode("utf-8")}

    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{name}-{version}-{tag}.whl"
    part = target.with_name(target.name + ".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
        # The time of the added file is that of the general wheel's WHEEL, never the clock.
        stamp = next(info.date_time for info, _content in entries if info.filename == wheel_name)
        files = [(added, stamp, 0o100755 << 16, content)]
        files += [(info.filename, info.date_time, info.external_attr, changed.get(info.filename, data))
                  for info, data in entries]
        for file, date_time, attributes, data in files:
            info = zipfile.ZipInfo(file, date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = attributes
            archive.writestr(info, data)
    os.replace(part, target)
    return target


def _maturin() -> List[str]:
    """The command that starts maturin; a BuildError says what to install."""
    missing = []
    if sys.version_info < MIN_PYTHON:
        missing.append("Python %d.%d or newer (an older one draws with numpy)" % MIN_PYTHON)
    command = [shutil.which("maturin") or ""]
    if not command[0]:
        command = [sys.executable, "-m", "maturin"]
        if subprocess.run(command + ["--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            missing.append("maturin (python -m pip install maturin)")
    if not shutil.which("cargo"):
        missing.append("Rust (https://rustup.rs; afterward open a new terminal)")
    if missing:
        raise BuildError("please install " + " and ".join(missing))
    return command


def build_here(root: Path = ROOT) -> Path:
    """Build the module and put the compiled file into the package folder of the checkout; return its path."""
    command = _maturin()
    with tempfile.TemporaryDirectory() as folder:
        # "off": this file stays on this machine, so it needs no portable Linux tag.
        # No --locked: Cargo.lock is not kept in the repository.
        command += ["build", "--release", "--manylinux", "off", "-i", sys.executable, "--out", folder]
        if subprocess.run(command, cwd=str(root / CRATE_DIR)).returncode:
            raise BuildError("maturin could not build the module; its messages are above")
        wheels = list(Path(folder).glob("*.whl"))
        if len(wheels) != 1:
            raise BuildError(f"maturin made {len(wheels)} wheels, expected one")
        name, content = compiled_file(wheels[0])
    target = root / PACKAGE_DIR / name
    part = target.with_name(name + ".part")
    part.write_bytes(content)
    try:
        os.replace(part, target)  # a running Python keeps the old file
    except OSError as error:
        part.unlink()
        raise BuildError(f"cannot replace {target}; close every Python that uses it ({error})")
    return target


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--into", type=Path, metavar="GENERAL.whl", help="the general wheel of the package")
    parser.add_argument("--from", type=Path, dest="module", metavar="MODULE.whl", help="the wheel maturin made")
    parser.add_argument("--out", type=Path, metavar="DIR", help="folder for the platform wheel")
    args = parser.parse_args(argv)
    given = [args.into, args.module, args.out]
    if any(given) and not all(given):
        parser.error("--into, --from and --out go together")
    try:
        done = platform_wheel(args.into, args.module, args.out) if args.into else build_here()
    except (BuildError, OSError, zipfile.BadZipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {done}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
