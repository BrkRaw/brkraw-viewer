"""The work of build.sh: "package.py OUTDIR CONTENT" writes the .deb and the .rpm. Standard library and rpmbuild.

What the package puts on a computer (all of it owned by root, nothing runs while it is installed):
    /opt/brkraw                 the content of the installer, and the starter's program (package-start.py)
    /usr/bin/brkraw-viewer      the starter (starter.sh)
    /usr/share                  a menu entry, icons and a copyright file
"""
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAMP = 1577836800  # 2020-01-01, as in the installer: the time of every file
NAME = "brkraw-viewer"
ENTRY = "org.brkraw.viewer"
SUMMARY = "Look at Bruker ParaVision data and convert it"
DESCRIPTION = ("BrkRaw Viewer for Bruker ParaVision data. The first start installs it for the user who starts it,",
               "without network and without administrator rights.")
HOMEPAGE = "https://github.com/BrkRaw/brkraw-viewer"
COPYRIGHT = """BrkRaw Viewer (%s): MIT license.

The package holds other programs as well. The licenses of Python and of the libraries beside it are in
/opt/brkraw/python/licenses; each wheel in /opt/brkraw/wheels holds its own license.
""" % HOMEPAGE
DESKTOP = """[Desktop Entry]
Type=Application
Version=1.0
Name=BrkRaw Viewer
GenericName=MRI Data Viewer
Comment=%s
Exec=/usr/bin/%s --from-menu
Icon=%s
Terminal=false
Categories=Science;MedicalSoftware;
Keywords=Bruker;ParaVision;MRI;NIfTI;
""" % (SUMMARY, NAME, ENTRY)


def package_version(version):
    """The version as dpkg and rpm sort it: a pre-release before the final one ("~")."""
    release, pre, rest = re.fullmatch(r"(\d+(?:\.\d+)*)((?:a|b|rc)\d+)?(.*)", version).groups()
    text = release + ("~" + pre if pre else "")
    if rest:  # a development build of a branch ("-dev.<commit>"), or ".postN", "+local"
        rest = rest.lstrip("-.")
        text += "~" + rest if rest.startswith("dev") else "+" + rest.lstrip("+")
    return re.sub(r"[^A-Za-z0-9.+~]", ".", text)


def write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


def stage(content, root):
    """The files of the package below root, with the rights and times they have on a computer."""
    opt = root / "opt" / "brkraw"
    opt.parent.mkdir(parents=True)
    shutil.copytree(str(content), str(opt), symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
    write(opt / "package-start.py", (HERE / "start.py").read_bytes())
    about = json.loads((content / "about.json").read_text())
    machine = (HERE.parent / "machine.sh").read_text().replace("@GLIBC@", about["glibc"])
    starter = (HERE / "starter.sh").read_text().replace("# @MACHINE@\n", machine)
    write(root / "usr" / "bin" / NAME, starter.encode("ascii"), 0o755)
    share = root / "usr" / "share"
    write(share / "applications" / (ENTRY + ".desktop"), DESKTOP.encode("ascii"))
    for icon in sorted((content / "icons").iterdir()):
        size = icon.name.split(".")[0]
        write(share / "icons" / "hicolor" / ("%sx%s" % (size, size)) / "apps" / (ENTRY + ".png"), icon.read_bytes())
    write(share / "doc" / NAME / "copyright", COPYRIGHT.encode("ascii"))
    paths = [root] + list(root.rglob("*"))
    for path in paths:
        if not path.is_symlink():
            mode = path.stat().st_mode
            path.chmod(0o755 if path.is_dir() or mode & 0o100 else 0o644)
    for path in sorted(paths, reverse=True):
        os.utime(str(path), (STAMP, STAMP), follow_symlinks=False)
    return about


# ---- .deb: an ar archive of debian-binary, control.tar.gz and data.tar.gz ----

def plain(info):
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = STAMP
    return info


def tar_gz(target, fill):
    with open(str(target), "wb") as raw, gzip.GzipFile("", "wb", 6, raw, mtime=0) as packed, \
            tarfile.open(fileobj=packed, mode="w", format=tarfile.GNU_FORMAT) as archive:
        fill(archive)


def member(archive, name, data):
    info = tarfile.TarInfo(name)
    info.size, info.mode = len(data), 0o644
    archive.addfile(plain(info), io.BytesIO(data))


def deb(target, root, work, version, glibc):
    paths = sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix())
    files = [p for p in paths if p.is_file() and not p.is_symlink()]

    def data(archive):
        for path in [root] + paths:
            name = "." if path == root else "./" + path.relative_to(root).as_posix()
            archive.add(str(path), name, recursive=False, filter=plain)

    control = "\n".join((
        "Package: " + NAME, "Version: " + version, "Architecture: amd64", "Maintainer: BrkRaw",
        "Installed-Size: %d" % ((sum(p.stat().st_size for p in files) + 1023) // 1024),
        "Depends: libc6 (>= %s)" % glibc, "Section: science", "Priority: optional", "Homepage: " + HOMEPAGE,
        "Description: " + SUMMARY, *(" " + line for line in DESCRIPTION), ""))
    sums = []
    for path in files:
        digest = hashlib.md5()
        with open(str(path), "rb") as file:
            for block in iter(lambda: file.read(1 << 20), b""):
                digest.update(block)
        sums.append("%s  %s\n" % (digest.hexdigest(), path.relative_to(root).as_posix()))

    def meta(archive):
        member(archive, "./control", control.encode("ascii"))
        member(archive, "./md5sums", "".join(sums).encode("utf-8"))

    tar_gz(work / "control.tar.gz", meta)
    tar_gz(work / "data.tar.gz", data)
    (work / "debian-binary").write_bytes(b"2.0\n")
    with open(str(target), "wb") as out:
        out.write(b"!<arch>\n")
        for name in ("debian-binary", "control.tar.gz", "data.tar.gz"):
            size = (work / name).stat().st_size
            out.write(("%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name, STAMP, 0, 0, "100644", size)).encode("ascii"))
            with open(str(work / name), "rb") as file:
                shutil.copyfileobj(file, out)
            out.write(b"\n" * (size % 2))


# ---- .rpm ----

def rpm(target, root, work, version, glibc):
    icons = sorted("/" + p.relative_to(root).as_posix() for p in (root / "usr" / "share" / "icons").rglob("*.png"))
    spec = "\n".join((
        "Name: " + NAME, "Version: " + version, "Release: 1", "Summary: " + SUMMARY, "License: MIT",
        "URL: " + HOMEPAGE, "AutoReqProv: no", "Requires: glibc >= %s" % glibc,
        "", "%description", *DESCRIPTION,
        "", "%install", 'mkdir -p "%{buildroot}"', 'cp -a "%{_stage}/." "%{buildroot}/"',
        "", "%files", "%defattr(-,root,root,-)", "/opt/brkraw", "/usr/bin/" + NAME,
        "/usr/share/applications/%s.desktop" % ENTRY, *icons, "/usr/share/doc/" + NAME, ""))
    (work / "package.spec").write_text(spec)
    for folder in ("out", "rpm/BUILD", "rpm/BUILDROOT", "rpm/RPMS", "rpm/SOURCES", "rpm/SPECS", "rpm/SRPMS"):
        (work / folder).mkdir(parents=True, exist_ok=True)
    # The files go in as they are (nothing is stripped, compiled or rewritten), and nothing of this computer or of
    # the clock goes into the header.
    defines = {
        "_topdir": str(work / "rpm"), "_tmppath": str(work), "_stage": str(root), "_rpmdir": str(work / "out"),
        "_rpmfilename": target.name, "_buildhost": "brkraw", "use_source_date_epoch_as_buildtime": "1",
        "source_date_epoch_from_changelog": "0", "clamp_mtime_to_source_date_epoch": "1",
        "build_mtime_policy": "clamp_to_source_date_epoch", "_binary_payload": "w6.gzdio",
        "_build_id_links": "none", "debug_package": "%{nil}", "__os_install_post": "%{nil}",
        "__arch_install_post": "%{nil}"}
    command = ["rpmbuild", "-bb", "--target", "x86_64"]
    for name, value in defines.items():
        command += ["--define", "%s %s" % (name, value)]
    env = {"HOME": str(work), "PATH": "/usr/bin:/bin", "LC_ALL": "C", "SOURCE_DATE_EPOCH": str(STAMP)}
    done = subprocess.run(command + [str(work / "package.spec")], env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    if done.returncode:
        sys.exit("packages: rpmbuild failed\n" + done.stdout.decode("utf-8", "replace")[-4000:])
    shutil.move(str(work / "out" / target.name), str(target))


def main(out, content):
    os.umask(0o022)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="brkraw-package.") as folder:
        work = Path(folder)
        root = work / "root"
        about = stage(content, root)
        version = package_version(about["version"])
        for target, build in ((out / ("%s_%s_amd64.deb" % (NAME, version)), deb),
                              (out / ("%s-%s-1.x86_64.rpm" % (NAME, version)), rpm)):
            print("packages: writing %s ..." % target.name, flush=True)
            build(target, root, work, version, about["glibc"])
            print("packages: %s, %.1f MB" % (target, target.stat().st_size / 1e6), flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
