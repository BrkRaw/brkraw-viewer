#!/usr/bin/env python3
"""Choose the newest downloads of the Linux installer again and write them into lock.json. Run by hand, never by a build.

    python3 make_lock.py        (Python 3.11 or newer, with uv, micromamba and the network)

lock.json then holds every file a build downloads, with its address and sha256: uv, micromamba (it unpacks conda
packages), the Python of the installer from conda-forge, the wheels of the dependencies from PyPI, and the build tools
of the 3D engine (used only when no finished wheel of the viewer is given to build.sh). Look at the difference, build,
and run test.sh before you commit it. The versions of uv and micromamba are set below.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
UV = "0.9.5"  # the same as in the other two installers
MICROMAMBA = "2.10.0-1"
# "tk=*=xft_*": the solver takes the build without Xft by itself, and that one has rough bitmap fonts.
# X11, Xft and fontconfig are only "constrains" of tk, and numpy takes libstdc++ from the system, so they are named here:
RUNTIME = ["python=3.12", "tk=8.6.*=xft_*", "xorg-libx11", "xorg-libxft", "fontconfig", "libstdcxx"]
UNUSED = {"pip", "setuptools", "wheel", "packaging", "ld_impl_linux-64"}  # uv does their work
# The old sysroot keeps the engine usable on old systems.
BUILD_TOOLS = ["python=3.12", "rust", "maturin", "c-compiler", "hatchling", "sysroot_linux-64=2.17"]
LEAVING_PATHS = {"conda-gcc-specs"}  # makes gcc write the folder of the build into the engine as an rpath
GLIBC = "2.17"  # CentOS 7, which ParaVision consoles run; build.py checks that every file keeps to it

def sha256_beside(url: str) -> str:
    return urllib.request.urlopen(url + ".sha256").read().decode().split()[0]

def pinned(version: str, url: str) -> dict:
    return {"version": version, "url": url, "sha256": sha256_beside(url)}

def conda(specs, drop=()) -> list:
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run(
            ["micromamba", "create", "--dry-run", "--json", "--no-rc", "--override-channels", "-c", "conda-forge",
             "--platform", "linux-64", "-p", folder + "/env", *specs],
            check=True, stdout=subprocess.PIPE, env=dict(os.environ, CONDA_OVERRIDE_GLIBC=GLIBC))
    packages = json.loads(done.stdout)["actions"]["LINK"]
    return [{"name": p["name"], "version": p["version"], "url": p["url"], "sha256": p["sha256"]}
            for p in sorted(packages, key=lambda p: p["name"]) if p["name"] not in drop]

def wheels() -> list:
    project = tomllib.loads((HERE.parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = []
    for line in project["dependencies"]:  # brkraw: the lowest version the viewer allows, as the other installers do
        match = re.match(r"brkraw\s*>=\s*([^,;\s]+)", line)
        wanted.append("brkraw==" + match.group(1) if match else line)
    done = subprocess.run(
        ["uv", "pip", "compile", "-", "--no-config", "--format", "pylock.toml", "--python-version", "3.12",
         "--python-platform", "x86_64-manylinux_" + GLIBC.replace(".", "_"), "--only-binary", ":all:", "-q"],
        check=True, input="\n".join(wanted), stdout=subprocess.PIPE, text=True)
    found = []
    for package in tomllib.loads(done.stdout)["packages"]:
        # uv lists every wheel of the package; choose() takes the one for this Python and GLIBC
        found.append({"name": package["name"], "version": package["version"], "wheels": package["wheels"]})
    return [choose(p) for p in found]

def choose(package: dict) -> dict:
    def rank(wheel: dict) -> int:
        python, abi, platform = wheel["url"].rsplit("/", 1)[-1][: -len(".whl")].split("-")[-3:]
        if (python, abi, platform) in (("py3", "none", "any"), ("py2.py3", "none", "any")):
            return 1
        glibc = [int(m) for m in re.findall(r"manylinux_2_(\d+)_x86_64", platform)]
        glibc += [17] if "manylinux2014_x86_64" in platform else []
        if python == "cp312" and abi in ("cp312", "abi3") and glibc and min(glibc) <= int(GLIBC.split(".")[1]):
            return 2
        return 0
    best = max(package["wheels"], key=rank)
    if not rank(best):
        sys.exit("no wheel of %(name)s %(version)s fits" % package)
    return {"name": package["name"], "version": package["version"], "url": best["url"],
            "sha256": best["hashes"]["sha256"]}

def main() -> None:
    github = "https://github.com/%s/releases/download/%s/%s"
    lock = {
        "glibc": GLIBC,
        "uv": pinned(UV, github % ("astral-sh/uv", UV, "uv-x86_64-unknown-linux-gnu.tar.gz")),
        "micromamba": pinned(MICROMAMBA, github % ("mamba-org/micromamba-releases", MICROMAMBA, "micromamba-linux-64")),
        "python": conda(RUNTIME, UNUSED),
        "wheels": wheels(),
        "build_tools": conda(BUILD_TOOLS, LEAVING_PATHS),
    }
    (HERE / "lock.json").write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
    print("wrote lock.json: %d packages, %d wheels, %d build packages"
          % (len(lock["python"]), len(lock["wheels"]), len(lock["build_tools"])))

if __name__ == "__main__":
    main()
