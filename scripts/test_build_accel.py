"""Tests of the release files: the platform wheel of build_accel.py, the seven files, no compiled file elsewhere."""
import base64
import csv
import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import build_accel as ba  # noqa: E402
import check_release_files as crf  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
V = "9.8.7rc1"
INFO = f"brkraw_viewer-{V}.dist-info"
LINUX = "cp310-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64"
TAGS = [LINUX, "cp310-abi3-manylinux2014_aarch64.manylinux_2_17_aarch64", "cp310-abi3-macosx_10_12_x86_64",
        "cp310-abi3-macosx_11_0_arm64", "cp310-abi3-win_amd64"]


def write_zip(path, files):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(zipfile.ZipInfo(name, (2020, 2, 2, 0, 0, 0)), content)
    return path


def sha(content):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()


def general_wheel(folder, version=V, extra=None):
    info = f"brkraw_viewer-{version}.dist-info"
    files = {"brkraw_viewer/__init__.py": b"a = 1\n", "brkraw_viewer/docs.md": b"text\r\n" * 50,
             f"{info}/METADATA": f"Metadata-Version: 2.4\nName: brkraw-viewer\nVersion: {version}\n".encode(),
             f"{info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: hatchling 1\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    files.update(extra or {})
    rows = "".join(f"{name},{sha(content)},{len(content)}\n" for name, content in files.items())
    files[f"{info}/RECORD"] = (rows + f"{info}/RECORD,,\n").encode()
    return write_zip(folder / f"brkraw_viewer-{version}-py3-none-any.whl", files)


def module_wheel(folder, tag=LINUX, version=V, files=None):
    name = "_accel.pyd" if "win" in tag else "_accel.abi3.so"
    files = files or {"_accel/__init__.py": b"from ._accel import *\n", f"_accel/{name}": b"\x7fcompiled " + tag.encode()}
    return write_zip(folder / f"brkraw_viewer_accel-{version}-{tag}.whl", files)


def sdist(folder, version=V, leave_out=None, extra=()):
    path = folder / f"brkraw_viewer-{version}.tar.gz"
    names = ["PKG-INFO", "src/accel/Cargo.toml", "src/accel/pyproject.toml", "src/accel/src/lib.rs", "scripts/build_accel.py"]
    with tarfile.open(path, "w:gz") as archive:
        for name in [n for n in names if n != leave_out] + list(extra):
            content = f"Name: brkraw-viewer\nVersion: {version}\n".encode()
            entry = tarfile.TarInfo(f"brkraw_viewer-{version}/{name}")
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return path


@pytest.fixture
def seven(tmp_path, monkeypatch):
    monkeypatch.setattr(crf, "ROOT", tmp_path)  # a checkout without a Cargo.lock
    made = tmp_path / "made"
    made.mkdir()
    dist = tmp_path / "dist"
    dist.mkdir()
    general = general_wheel(dist)
    sdist(dist)
    for tag in TAGS:
        ba.platform_wheel(general, module_wheel(made, tag), dist)
    return dist


# --- way (b): the platform wheel ---

@pytest.mark.parametrize("tag", TAGS)
def test_the_platform_wheel_is_the_general_one_plus_the_module(tmp_path, tag):
    general, module = general_wheel(tmp_path), module_wheel(tmp_path, tag)
    assert ba.main(["--into", str(general), "--from", str(module), "--out", str(tmp_path / "out")]) == 0
    [made] = (tmp_path / "out").iterdir()
    assert made.name == f"brkraw_viewer-{V}-{tag}.whl"
    file = "_accel.pyd" if "win" in tag else "_accel.abi3.so"
    with zipfile.ZipFile(general) as a, zipfile.ZipFile(made) as b:
        old, new = {n: a.read(n) for n in a.namelist()}, {n: b.read(n) for n in b.namelist()}
        assert len(b.namelist()) == len(new)
    assert set(new) - set(old) == {f"brkraw_viewer/{file}"} and not set(old) - set(new)
    assert new[f"brkraw_viewer/{file}"] == b"\x7fcompiled " + tag.encode()
    assert {n for n in old if old[n] != new[n]} == {f"{INFO}/WHEEL", f"{INFO}/RECORD"}
    platforms = tag.split("-")[2].split(".")
    assert new[f"{INFO}/WHEEL"].decode().splitlines() == [
        "Wheel-Version: 1.0", "Generator: hatchling 1", "Root-Is-Purelib: false"] + [f"Tag: cp310-abi3-{p}" for p in platforms]
    rows = list(csv.reader(io.StringIO(new[f"{INFO}/RECORD"].decode())))
    assert sorted(r[0] for r in rows) == sorted(new)
    for name, digest, size in rows:
        assert (digest, size) == (("", "") if name.endswith("/RECORD") else (sha(new[name]), str(len(new[name]))))


def test_two_runs_give_the_same_bytes(tmp_path, monkeypatch):
    general, module = general_wheel(tmp_path), module_wheel(tmp_path)
    first = ba.platform_wheel(general, module, tmp_path / "a").read_bytes()
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 1e6)
    assert ba.platform_wheel(general, module, tmp_path / "b").read_bytes() == first
    assert ba.platform_wheel(general, module, tmp_path / "a").read_bytes() == first  # over an older one


def test_the_engine_may_come_from_a_platform_wheel(tmp_path):
    general = general_wheel(tmp_path)
    made = ba.platform_wheel(general, module_wheel(tmp_path), tmp_path / "a")
    assert ba.platform_wheel(general, made, tmp_path / "b").read_bytes() == made.read_bytes()


@pytest.mark.parametrize("general, module, words", [
    ({}, {"version": "9.8.7rc2"}, "versions differ"),
    ({}, {"tag": "cp311-cp311-linux_x86_64"}, "has the tag"),
    ({}, {"files": {"_accel/__init__.py": b""}}, "exactly one compiled file"),
    ({}, {"files": {"_accel/_accel.abi3.so": b"1", "x/_accel.abi3.so": b"2"}}, "exactly one compiled file"),
    ({}, {"files": {"_accel/_accel.pyd": b"1"}}, "exactly one compiled file"),
    # an engine built before 0.6.1, under its own top-level name
    ({}, {"files": {"brkraw_viewer_accel/brkraw_viewer_accel.abi3.so": b"1"}}, "exactly one compiled file"),
    ({"extra": {"brkraw_viewer/_accel.abi3.so": b"old"}}, {}, "already holds"),
])
def test_wheels_that_do_not_fit_are_refused(tmp_path, capsys, general, module, words):
    into, source = general_wheel(tmp_path, **general), module_wheel(tmp_path, **module)
    assert ba.main(["--into", str(into), "--from", str(source), "--out", str(tmp_path / "out")]) == 1
    assert words in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


# --- way (a): a checkout ---

def test_missing_tools_are_named_in_one_line(monkeypatch, capsys):
    monkeypatch.setattr(ba.shutil, "which", lambda name: None)
    monkeypatch.setattr(ba.sys, "executable", shutil.which("false") or "false")
    monkeypatch.setattr(ba.sys, "version_info", (3, 9, 1))
    assert ba.main([]) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "pip install maturin" in err and "rustup.rs" in err and "Python 3.10" in err


def test_the_module_is_put_into_the_checkout(tmp_path, monkeypatch):
    (tmp_path / ba.CRATE_DIR).mkdir(parents=True)
    (tmp_path / ba.PACKAGE_DIR).mkdir(parents=True)

    def maturin(command, cwd):
        assert Path(cwd) == tmp_path / ba.CRATE_DIR and "--release" in command
        module_wheel(Path(command[command.index("--out") + 1]), "cp310-abi3-linux_x86_64")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(ba, "_maturin", lambda: ["maturin"])
    monkeypatch.setattr(ba.subprocess, "run", maturin)
    ba.build_here(tmp_path)
    assert ba.build_here(tmp_path).read_bytes().startswith(b"\x7fcompiled")  # also over an older one
    assert [p.name for p in (tmp_path / ba.PACKAGE_DIR).iterdir()] == ["_accel.abi3.so"]


# --- the seven files ---

def test_the_seven_files_are_right(seven):
    assert len(list(seven.iterdir())) == 7
    assert crf.main(["--tag", V, "--dir", str(seven)]) == 0


@pytest.mark.parametrize("index", range(7))
def test_one_missing_file_is_refused(seven, index):
    sorted(seven.iterdir())[index].unlink()
    assert crf.main(["--tag", V, "--dir", str(seven)]) == 1


@pytest.mark.parametrize("name", [
    f"brkraw_viewer-{V}-cp310-abi3-musllinux_1_2_x86_64.whl", f"brkraw_viewer_accel-{V}-{LINUX}.whl", "notes.txt",
    f"brkraw_viewer-{V}-cp310-abi3-manylinux_2_28_x86_64.whl"])
def test_one_file_too_many_is_refused(seven, name):
    shutil.copy(seven / f"brkraw_viewer-{V}-{LINUX}.whl", seven / name)
    assert crf.check(seven, V)


def test_a_wrong_version_is_refused(seven):
    assert crf.check(seven, "9.8.7")
    path = seven / f"brkraw_viewer-{V}.tar.gz"  # the right name, the wrong content
    sdist(seven, "9.8.6").replace(path)
    assert any("cannot be read" in p for p in crf.check(seven, V))


@pytest.mark.parametrize("tag", ["cp310-abi3-linux_x86_64", "cp39-abi3-manylinux_2_17_x86_64", "py3-none-manylinux_2_17_x86_64"])
def test_a_wrong_tag_in_the_name_is_refused(seven, tag):
    (seven / f"brkraw_viewer-{V}-{LINUX}.whl").rename(seven / f"brkraw_viewer-{V}-{tag}.whl")
    assert crf.check(seven, V)


@pytest.mark.parametrize("platform, right", [
    ("manylinux_2_17_x86_64.manylinux2014_x86_64", True),
    ("manylinux_2_28_x86_64", True),
    ("manylinux_2_5_x86_64.manylinux1_x86_64", True),
    ("manylinux_2_12_x86_64.manylinux2010_x86_64", True),
    ("manylinux_2_17_aarch64.manylinux2014_aarch64", True),
    ("manylinux_2_28_aarch64", True),
    ("manylinux2014_x86_64.manylinux_2_17_x86_64", True),
    ("manylinux1_x86_64.manylinux_2_5_x86_64", True),
    ("manylinux2010_x86_64.manylinux_2_12_x86_64", True),
    ("manylinux2014_aarch64.manylinux_2_17_aarch64", True),
    ("macosx_10_12_x86_64", True),
    ("macosx_11_0_arm64", True),
    ("win_amd64", True),
    ("manylinux_bad_x86_64", False),
    ("manylinux2014_x86_64", False),
    ("manylinux_2_17_x86_64.manylinux_bad_x86_64", False),
    ("manylinux_2_17_x86_64.manylinux2014_aarch64", False),
    ("manylinux_2_28_x86_64.manylinux2014_x86_64", False),
    ("manylinux_2_17_x86_64.manylinux_2_28_x86_64", False),
    ("manylinux2014_x86_64.manylinux_2_28_x86_64", False),
    ("manylinux2014_aarch64.manylinux_2_17_x86_64", False),
    ("linux_x86_64", False),
    ("linux_aarch64", False),
    ("musllinux_1_2_x86_64", False),
    ("macosx_11_0_universal2", False),
    ("win32", False),
    ("win_arm64", False),
])
def test_the_platform_tags_are_a_closed_list(tmp_path, platform, right):
    # WHEEL and the file name agree here, so only the list can refuse.
    made = ba.platform_wheel(general_wheel(tmp_path), module_wheel(tmp_path, f"cp310-abi3-{platform}"), tmp_path / "out")
    problems = crf.check_wheel(made, V)
    if right:
        assert problems == []
    else:
        assert any("of the file name is not on the list" in p for p in problems)
        assert any("of WHEEL are not on the list" in p for p in problems)


@pytest.mark.parametrize("index", range(5))
def test_a_system_that_comes_twice_is_refused(seven, index):
    tag = TAGS[index]
    # For Linux the newer number alone: the last name of the pair.
    again = "cp310-abi3-" + tag.replace("2_17", "2_28").split(".")[-1] if "linux" in tag else tag.replace("_1", "_2", 1)
    # Windows has one tag only, so its second file differs in the build number.
    name = f"1-{tag}" if tag == again else again
    shutil.copy(seven / f"brkraw_viewer-{V}-{tag}.whl", seven / f"brkraw_viewer-{V}-{name}.whl")
    assert crf.check(seven, V)


def test_a_wrong_tag_or_no_module_inside_is_refused(seven):
    shutil.copy(seven / f"brkraw_viewer-{V}-{TAGS[1]}.whl", seven / f"brkraw_viewer-{V}-{LINUX}.whl")
    assert any("WHEEL says" in p for p in crf.check(seven, V))
    shutil.copy(seven / f"brkraw_viewer-{V}-py3-none-any.whl", seven / f"brkraw_viewer-{V}-{LINUX}.whl")
    assert any("compiled files []" in p for p in crf.check(seven, V))


def test_a_compiled_file_in_the_general_files_or_a_missing_source_is_refused(seven):
    general_wheel(seven, extra={"brkraw_viewer/_accel.abi3.so": b"1"})
    assert len(crf.check(seven, V)) == 1
    general_wheel(seven)
    sdist(seven, leave_out="src/accel/src/lib.rs", extra=["src/brkraw_viewer/_accel.abi3.so"])
    assert len(crf.check(seven, V)) == 2


def test_the_lock_of_the_checkout_has_to_be_in_the_sdist(seven, tmp_path):
    (tmp_path / "src/accel").mkdir(parents=True)
    (tmp_path / "src/accel/Cargo.lock").write_text("")
    assert [p for p in crf.check(seven, V) if "Cargo.lock is missing" in p]
    sdist(seven, extra=["src/accel/Cargo.lock"])
    assert crf.check(seven, V) == []


# --- the real general wheel and sdist ---

def test_a_built_checkout_gives_a_wheel_and_an_sdist_without_the_module(tmp_path, monkeypatch):
    if shutil.which("uv"):
        build = ["uv", "build", "--out-dir"]
    elif subprocess.run([sys.executable, "-c", "import build"], stderr=subprocess.DEVNULL).returncode == 0:
        build = [sys.executable, "-m", "build", "--outdir"]
    else:
        pytest.skip("neither uv nor build is installed")
    root = tmp_path / "checkout"
    skip = shutil.ignore_patterns("__pycache__", "target", "Cargo.lock", "*.so", "*.pyd", "*.part", "*.egg-info")
    for rel in ("src", "scripts", "tests"):
        shutil.copytree(REPO / rel, root / rel, ignore=skip)
    for rel in ("pyproject.toml", "README.md"):
        shutil.copy(REPO / rel, root / rel)
    package = {p.relative_to(root / "src").as_posix() for p in (root / "src/brkraw_viewer").rglob("*")
               if p.is_file() and p.name != ".gitignore"}
    # What way (a) leaves behind, on Linux or macOS and on Windows. No .gitignore helps here.
    for rel in ("src/brkraw_viewer/_accel.abi3.so", "src/brkraw_viewer/_accel.pyd", "src/brkraw_viewer/_accel.pyd.part",
                "src/accel/target/release/lib_accel.so", "src/accel/Cargo.lock"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"compiled")
    monkeypatch.setattr(crf, "ROOT", root)
    # from the sdist, as pip does it, and straight from the checkout
    for out, options in ((tmp_path / "both", []), (tmp_path / "direct", ["--wheel"])):
        subprocess.run(build + [str(out)] + options + [str(root)], check=True)
        [wheel] = out.glob("*.whl")
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            metadata = archive.read([n for n in names if n.endswith("/METADATA")][0]).decode()
        assert wheel.name.endswith("-py3-none-any.whl")
        assert {n for n in names if ".dist-info/" not in n} == package  # every file of the package, no other
        assert crf.check_wheel(wheel, wheel.name.split("-")[1]) == []
        assert metadata.startswith("Metadata-Version: 2.4\n")
        # The extra stays, so that an old install line works; nothing asks for the old package.
        assert "Provides-Extra: accel\n" in metadata and "brkraw-viewer-accel" not in metadata.split("\n\n")[0]
    [source] = (tmp_path / "both").glob("*.tar.gz")
    with tarfile.open(source) as archive:
        names = archive.getnames()
    assert crf.check_sdist(source, source.name[len("brkraw_viewer-"):-len(".tar.gz")]) == []
    assert not [n for n in names if "/_accel." in n or "/target" in n]
