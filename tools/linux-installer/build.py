"""The two halves of build.sh: "content WORK [WHEELS]" makes WORK/content, "pack WORK OUTDIR" writes the .run file.

The content is a plain folder that is only read when BrkRaw is installed (install.sh, setup.py), so a package of a
distribution can hold the same folder. Standard library only.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]
STAMP = 1577836800  # 2020-01-01: the time of every file, never the clock
# Not needed to run: headers, manuals, static libraries, the tests of Python, files for compilers.
PRUNED = re.compile(r"^(include|man|conda-meta|share/(man|doc|info|gtk-doc|aclocal|bash-completion)|lib/(pkgconfig|cmake)"
                    r"|share/pkgconfig|lib/python3\.12/(test|config-[^/]*)|ssl/man)/|\.(a|la|pyc)$|^lib/.*Config\.sh$")
ICON_SIZES = (16, 24, 32, 48, 64, 128)  # the sizes of icon.ico that an icon theme knows; icon.png is 256


def fail(text):
    sys.exit("build: " + text)


def say(text):
    print("build: " + text, flush=True)


def fetch(pin, folder):
    """The path of a download, taken from the folder when it is there, always checked against its sha256."""
    path = folder / pin["url"].rsplit("/", 1)[-1]
    for wait in (5, 20, 60, None):
        try:
            if not path.is_file():
                part = path.with_name("%s.%d.part" % (path.name, os.getpid()))
                with urllib.request.urlopen(pin["url"], timeout=120) as reply, open(str(part), "wb") as out:
                    shutil.copyfileobj(reply, out)
                os.replace(str(part), str(path))
            break
        except OSError as error:
            if wait is None:
                fail("cannot download %s: %s" % (pin["url"], error))
            say("download of %s failed (%s), once more in %d s" % (pin["url"], error, wait))
            time.sleep(wait)
    got = sha256(path)
    if got != pin["sha256"]:
        path.unlink()
        fail("sha256 mismatch for %s: %s, lock.json says %s" % (pin["url"], got, pin["sha256"]))
    return path


def sha256(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ---- the Python of the installer ----

def unpack_python(packages, micromamba, downloads, work, content):
    """Put the conda packages into content/python as they are, and list the files that name their own folder.

    conda packages hold a long placeholder where the path of the installation belongs. It is replaced on the user's
    computer (setup.py), because only there the path is known.
    """
    target = content / "python"
    target.mkdir()
    places = {}
    for pin in packages:
        folder = work / "unpacked" / pin["name"]
        subprocess.run([str(micromamba), "package", "extract", str(fetch(pin, downloads)), str(folder)], check=True,
                       stdout=subprocess.DEVNULL, env=dict(os.environ, MAMBA_ROOT_PREFIX=str(work / "mamba")))
        if json.loads((folder / "info" / "index.json").read_text()).get("noarch") == "python":
            fail("%s is a Python package; its files belong elsewhere" % pin["name"])
        for entry in json.loads((folder / "info" / "paths.json").read_text())["paths"]:
            name = entry["_path"]
            if PRUNED.search(name):
                continue
            new = target / name
            new.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(str(new)):
                fail("%s is in two packages" % name)
            shutil.copy2(str(folder / name), str(new), follow_symlinks=False)
            if entry.get("prefix_placeholder"):
                places[name] = [entry["file_mode"], entry["prefix_placeholder"]]
        licenses = folder / "info" / "licenses"
        if licenses.is_dir():
            shutil.copytree(str(licenses), str(target / "licenses" / pin["name"]))
    lines = ["The programs in this folder come from conda-forge (https://conda-forge.org), unchanged. Their licenses are",
             "in the folders here; the addresses below lead to the packages, which name their sources.", ""]
    lines += ["%(name)s %(version)s %(url)s" % p for p in packages]
    (target / "licenses" / "README.txt").write_text("\n".join(lines) + "\n")
    (target / "relocate.json").write_text(json.dumps(places, indent=1, sort_keys=True) + "\n")


# ---- the two wheels of our own ----

def build_viewer(lock, micromamba, downloads, work):
    """The wheel of the viewer with its 3D engine, from this checkout; the compiler comes from lock.json too."""
    say("no finished wheels were given: building the viewer and its 3D engine")
    tools = work / "tools"
    listed = work / "tools.txt"
    pins = [fetch(pin, downloads) for pin in lock["build_tools"]]
    listed.write_text("@EXPLICIT\n" + "".join("file://%s\n" % path for path in pins))
    env = {"HOME": str(work), "PATH": "/usr/bin:/bin", "MAMBA_ROOT_PREFIX": str(work / "mamba")}
    subprocess.run([str(micromamba), "create", "--no-rc", "-y", "-q", "--offline", "-p", str(tools), "-f", str(listed)],
                   check=True, env=env, stdout=subprocess.DEVNULL)
    # conda-forge's gcc writes its own folder into every library as an rpath; with its plain rules it does not.
    specs, = (tools / "lib" / "gcc").glob("*/*/specs")
    specs.unlink()
    shutil.copyfile(str(specs.with_name("builtin.specs")), str(specs))
    python = str(tools / "bin" / "python3.12")
    # Built in a copy, so that nothing is written into the checkout.
    copy = work / "source"
    copy.mkdir()
    for name in ("pyproject.toml", "README.md"):
        shutil.copy2(str(SOURCE / name), str(copy / name))
    skip = shutil.ignore_patterns("__pycache__", "*.so", "*.pyd", "target", "module")
    shutil.copytree(str(SOURCE / "src"), str(copy / "src"), ignore=skip)
    crate = copy / "src" / "accel"
    # Cargo.lock names the crate itself with its version; only the versions of the other crates are kept from it.
    name, version = re.search(r'^name = "(.+)"\nversion = "(.+)"', (crate / "Cargo.toml").read_text(), re.M).groups()
    locked, count = re.subn(r'(name = "%s"\nversion = )".*"' % re.escape(name), r'\1"%s"' % version,
                            (HERE / "Cargo.lock").read_text())
    if count != 1:
        fail("Cargo.lock does not name %s once" % name)
    (crate / "Cargo.lock").write_text(locked)
    env = {"HOME": str(work), "PATH": "%s:/usr/bin:/bin" % (tools / "bin"), "CARGO_HOME": str(work / "cargo"),
           "CARGO_TARGET_DIR": str(work / "target"), "SOURCE_DATE_EPOCH": str(STAMP),
           # no path of this build in the compiled file, or two builds would differ
           "RUSTFLAGS": "--remap-path-prefix=%s=/build -C link-arg=-Wl,--build-id=none -C strip=symbols" % work}
    for name in ("SSL_CERT_FILE", "https_proxy", "http_proxy", "no_proxy"):
        if name in os.environ:
            env[name] = os.environ[name]
    # maturin names the wheel after the oldest glibc the engine runs on
    subprocess.run([str(tools / "bin" / "maturin"), "build", "--release", "--locked", "-i", python,
                    "--out", str(work / "module")], check=True, cwd=str(crate), env=env)
    subprocess.run([python, "-m", "hatchling", "build", "-t", "wheel", "-d", str(work / "general")],
                   check=True, cwd=str(copy), env=env)
    general, = (work / "general").glob("*.whl")
    module, = (work / "module").glob("*.whl")
    subprocess.run([python, str(SOURCE / "scripts" / "build_accel.py"), "--into", str(general), "--from", str(module),
                    "--out", str(work / "viewer")], check=True, env=env)
    wheel, = (work / "viewer").glob("*.whl")
    with zipfile.ZipFile(str(wheel)) as archive:
        if work.name.encode() in archive.read("brkraw_viewer/_accel.abi3.so"):
            fail("the engine holds the path of this build; two builds would differ")
    return wheel


def project_name(wheel):
    return wheel.name.split("-")[0].lower().replace("_", "-").replace(".", "-")


def gather_wheels(lock, uv, given, micromamba, downloads, work, content):
    """Fill content/wheels and content/requirements.txt; return the version of the viewer."""
    found = {project_name(p): p for p in (fetch(pin, downloads) for pin in lock["wheels"])}
    if given is None:
        found["brkraw-viewer"] = build_viewer(lock, micromamba, downloads, work)
    else:
        ours = sorted(given.glob("*.whl"))
        if sorted(project_name(p) for p in ours) != ["brkraw", "brkraw-viewer"]:
            fail("%s must hold one wheel of brkraw and one of brkraw-viewer, it holds %s" % (given, ours))
        found.update({project_name(p): p for p in ours})
    with zipfile.ZipFile(str(found["brkraw-viewer"])) as archive:
        if "brkraw_viewer/_accel.abi3.so" not in archive.namelist():
            fail("%s has no 3D engine for Linux" % found["brkraw-viewer"].name)
    folder = content / "wheels"
    folder.mkdir()
    lines = []
    for name in sorted(found):
        shutil.copyfile(str(found[name]), str(folder / found[name].name))
        lines.append("%s==%s --hash=sha256:%s\n" % (name, found[name].name.split("-")[1], sha256(found[name])))
    (content / "requirements.txt").write_text("".join(lines))
    # One real installation: it finds a dependency that is missing or too old before any user does.
    say("trying the wheels together")
    env = {"HOME": str(work), "PATH": "/usr/bin:/bin", "UV_CACHE_DIR": str(work / "uv-cache"), "UV_NO_CONFIG": "1",
           "UV_OFFLINE": "1", "UV_PYTHON_DOWNLOADS": "never", "UV_NO_PROGRESS": "1"}
    trial = str(work / "trial")
    for command in (["venv", "-q", "--python", str(content / "python" / "bin" / "python3.12"), trial],
                    ["pip", "install", "-q", "--python", trial, "--no-index", "--find-links", "wheels",
                     "--require-hashes", "-r", "requirements.txt"],
                    ["pip", "check", "--python", trial]):
        subprocess.run([str(uv)] + command, check=True, env=env, cwd=str(content))
    return found["brkraw-viewer"].name.split("-")[1]


# ---- the oldest system ----

def needed_glibc(data):
    """The highest x of GLIBC_2.x a program or library asks for (its section .gnu.version_r); None: not a program."""
    if data[:4] != b"\x7fELF":
        return None
    if data[4] != 2 or struct.unpack_from("<H", data, 18)[0] != 62:
        fail("a file is not for x86_64")
    at, = struct.unpack_from("<Q", data, 40)
    size, count, _names = struct.unpack_from("<HHH", data, 58)
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, at + i * size) for i in range(count)]
    highest = 0
    for section in sections:
        if section[1] != 0x6FFFFFFE:  # SHT_GNU_verneed
            continue
        strings = sections[section[6]][4]
        need = section[4]
        for _ in range(section[7]):
            _version, entries, _file, first, following = struct.unpack_from("<HHIII", data, need)
            entry = need + first
            for _ in range(entries):
                _hash, _flags, _other, name, after = struct.unpack_from("<IHHII", data, entry)
                text = data[strings + name:data.index(b"\0", strings + name)]
                match = re.match(rb"GLIBC_2\.(\d+)", text)
                highest = max(highest, int(match.group(1)) if match else 0)
                entry += after
            need += following
    return highest


def check_glibc(content, stated):
    """Stop unless the oldest glibc in lock.json is the true one: what the files ask for and what the wheels say."""
    needs = {}
    for path in content.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.suffix == ".whl":
            tags = [int(m) for m in re.findall(r"manylinux_2_(\d+)_", path.name)]
            tags += [17] if "manylinux2014" in path.name else []
            if tags:
                needs[path.name + " (its name)"] = min(tags)
            with zipfile.ZipFile(str(path)) as archive:
                for name in archive.namelist():
                    needs["%s: %s" % (path.name, name)] = needed_glibc(archive.read(name))
        else:
            needs[str(path.relative_to(content))] = needed_glibc(path.read_bytes())
    needs = {name: need for name, need in needs.items() if need is not None}
    highest = max(needs.values())
    who = sorted(name for name, need in needs.items() if need == highest)
    say("%d compiled files; the oldest glibc they run on is 2.%d, because of %s" % (len(needs), highest, who[:4]))
    if stated != "2.%d" % highest:
        fail("lock.json says glibc %s; correct GLIBC in make_lock.py and lock.json" % stated)


# ---- the two commands ----

def make_content(work, given):
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        fail("this builds on Linux x86_64 only")
    lock = json.loads((HERE / "lock.json").read_text())
    downloads = Path(os.environ.get("BRKRAW_DOWNLOADS") or work / "downloads").resolve()
    downloads.mkdir(parents=True, exist_ok=True)
    content = work / "content"
    content.mkdir()

    micromamba = work / "micromamba"
    shutil.copyfile(str(fetch(lock["micromamba"], downloads)), str(micromamba))
    micromamba.chmod(0o755)
    with tarfile.open(str(fetch(lock["uv"], downloads))) as archive:
        inside, = [m for m in archive.getmembers() if m.isfile() and m.name.rsplit("/", 1)[-1] == "uv"]
        (content / "uv").write_bytes(archive.extractfile(inside).read())
    (content / "uv").chmod(0o755)
    say("unpacking Python")
    unpack_python(lock["python"], micromamba, downloads, work, content)
    viewer = gather_wheels(lock, content / "uv", given, micromamba, downloads, work, content)

    version = os.environ.get("BRKRAW_APP_VERSION") or viewer
    if not re.fullmatch(r"[A-Za-z0-9.+-]+", version):
        fail("not a version: %r" % version)
    machine = (HERE / "machine.sh").read_text().replace("@GLIBC@", lock["glibc"])
    for name in ("setup.py", "launch-viewer.py", "brkraw.sh", "brkraw-viewer.sh", "uninstall.sh"):
        shutil.copyfile(str(HERE / name), str(content / name))
    (content / "install.sh").write_text((HERE / "install.sh").read_text().replace("# @MACHINE@\n", machine))
    icons = content / "icons"
    icons.mkdir()
    assets = SOURCE / "src" / "brkraw_viewer" / "assets"
    shutil.copyfile(str(assets / "icon.png"), str(icons / "256.png"))
    ico = (assets / "icon.ico").read_bytes()
    for i in range(struct.unpack_from("<H", ico, 4)[0]):
        width, _h, _c, _r, _p, _b, size, at = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        if width in ICON_SIZES and ico[at:at + 4] == b"\x89PNG":
            (icons / ("%d.png" % width)).write_bytes(ico[at:at + size])
    if len(list(icons.iterdir())) != len(ICON_SIZES) + 1:
        fail("icon.ico lacks one of the sizes %s" % (ICON_SIZES,))
    for cache in list(content.rglob("__pycache__")):  # written when uv asked this Python for its version
        shutil.rmtree(str(cache))
    check_glibc(content, lock["glibc"])
    python_version, = [p["version"] for p in lock["python"] if p["name"] == "python"]
    size = sum(p.lstat().st_size for p in content.rglob("*") if not p.is_dir())
    (content / "about.json").write_text(json.dumps(
        {"version": version, "python": python_version, "glibc": lock["glibc"], "size": size}, indent=1) + "\n")


def plain(info):
    """The same owner, time and rights for every file."""
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = STAMP
    info.mode = 0o755 if info.isdir() or info.issym() or info.mode & 0o100 else 0o644
    return info


def pack(work, out):
    content = work / "content"
    about = json.loads((content / "about.json").read_text())
    payload = work / "payload"
    say("packing")
    with open(payload, "wb") as raw, gzip.GzipFile("", "wb", 6, raw, mtime=0) as packed, \
            tarfile.open(fileobj=packed, mode="w", format=tarfile.GNU_FORMAT) as archive:
        for path in sorted(content.rglob("*"), key=lambda p: p.relative_to(content).as_posix()):
            archive.add(path, path.relative_to(content).as_posix(), recursive=False, filter=plain)
    head = (HERE / "head.sh").read_text()
    machine = (HERE / "machine.sh").read_text().replace("@GLIBC@", about["glibc"])
    head = head.replace("# @MACHINE@\n", machine)
    for name, value in (("@VERSION@", about["version"]), ("@SHA256@", sha256(payload)), ("@GLIBC@", about["glibc"]),
                        ("@KILOBYTES@", str(about["size"] // 1024)), ("@LINE@", str(head.count("\n") + 1))):
        head = head.replace(name, value)
    out.mkdir(parents=True, exist_ok=True)
    target = out / ("BrkRaw-%s-linux-x86_64.run" % about["version"])
    part = Path(str(target) + ".part")
    with open(part, "wb") as file, open(payload, "rb") as data:
        file.write(head.encode("ascii"))
        shutil.copyfileobj(data, file)
    part.chmod(0o755)
    os.replace(part, target)
    say("wrote %s: %.1f MB, %.1f MB unpacked, glibc %s or newer" % (
        target, target.stat().st_size / 1e6, about["size"] / 1e6, about["glibc"]))
    say("sha256 %s" % sha256(target))


if __name__ == "__main__":
    if sys.argv[1] == "content":
        make_content(Path(sys.argv[2]), Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else None)
    else:
        pack(Path(sys.argv[2]), Path(sys.argv[3]))
