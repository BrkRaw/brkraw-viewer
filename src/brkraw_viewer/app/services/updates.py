"""Newest versions of the installed packages, and the plan of an update with a restart. No Tk here.

The index is asked with the standard library only and gets nothing but package names. What fits together is worked
out by the installer itself (uv or pip) in a dry run. The replacing is done by the ``updater`` module, which is
imported only when an update is started.
"""
from __future__ import annotations

import gzip
import importlib
import json
import logging
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from brkraw_viewer.app.services import plugins as svc

log = logging.getLogger(__name__)

SCHEMA = 1
CORE = ("brkraw", "brkraw-viewer")
INDEX_PAGES = {"pypi": "https://pypi.org/pypi/{}/json", "testpypi": "https://test.pypi.org/pypi/{}/json"}
INDEX_NAMES = {"pypi": "PyPI", "testpypi": "TestPyPI"}
PYPI_SIMPLE = "https://pypi.org/simple/"
CLIENT_NAME = "package-version-check"  # sent as the User-Agent: says nothing about the user or the program
CONNECT_SECONDS = 5.0
PAGE_SECONDS = 12.0  # the whole page; the one of uv is some megabytes long
PAGE_LIMIT = 40_000_000
RESOLVE_SECONDS = 600

UP_TO_DATE = "up to date"
UPDATE_AVAILABLE = "update available"
NOT_CHECKED = "not checked"
LOOKING = "looking up..."
SOURCE_CHECKOUT = "source checkout, not updated here"
FROM_REPOSITORY = "from a repository, not updated here"
INSTALLER_STAYS = "not updated here (shared tool)"
NOT_NEWEST = "Not updated, or not to the newest version:"

_NAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

Fetch = Callable[[str], Any]
Run = Callable[[Sequence[str], str], Tuple[int, str, str]]


class UpdateProblem(Exception):
    """An update that cannot be done; the text is plain and complete."""


class NotOnIndex(Exception):
    """The index has no package of this name."""


# -- the index ---------------------------------------------------------------------------------------------------


def fetch(url: str) -> bytes:
    """The body of ``url``; :class:`NotOnIndex` for a 404, any other error when it cannot be had in time."""
    request = urllib.request.Request(
        url, headers={"User-Agent": CLIENT_NAME, "Accept": "application/json", "Accept-Encoding": "gzip"})
    end = time.monotonic() + PAGE_SECONDS
    chunks: List[bytes] = []
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=CONNECT_SECONDS) as answer:  # noqa: S310 - fixed https addresses
            packed = str(answer.headers.get("Content-Encoding") or "").lower() == "gzip"
            while True:
                chunk = answer.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > PAGE_LIMIT or time.monotonic() > end:
                    raise TimeoutError(f"{url} took too long")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotOnIndex(url) from None
        raise
    body = b"".join(chunks)
    return gzip.decompress(body) if packed else body


@dataclass
class Page:
    """What the page of a package says, for this Python."""

    usable: List[str] = field(default_factory=list)  # not yanked and for this Python, oldest first
    files: Dict[str, str] = field(default_factory=dict)  # version -> address#sha256=, yanked ones too
    requires: Dict[str, List[str]] = field(default_factory=dict)


def _tag_ranks() -> Dict[Any, int]:
    return {tag: rank for rank, tag in enumerate(sys_tags())}


def _file_rank(info: Dict[str, Any], python: str, ranks: Dict[Any, int]) -> Optional[int]:
    """How well a file suits this Python (0 is best); None when it does not."""
    wanted = info.get("requires_python")
    if wanted:
        try:
            if not SpecifierSet(str(wanted)).contains(python, prereleases=True):
                return None
        except InvalidSpecifier:
            pass  # as the installers do: a rule nobody can read excludes nothing
    if info.get("packagetype") == "sdist":
        return len(ranks)
    try:
        tags = parse_wheel_filename(str(info.get("filename") or ""))[3]
    except (InvalidWheelFilename, InvalidVersion):
        return None
    found = [ranks[tag] for tag in tags if tag in ranks]
    return min(found) if found else None


def _address(info: Dict[str, Any]) -> Optional[str]:
    url = str(info.get("url") or "")
    digest = str((info.get("digests") or {}).get("sha256") or "").lower()
    if not url.startswith("https://") or "#" in url or any(c.isspace() for c in url) or not _SHA256.match(digest):
        return None
    return f"{url}#sha256={digest}"


def parse_page(data: Any, python: Optional[str] = None, ranks: Optional[Dict[Any, int]] = None) -> Page:
    """Read the JSON page of a package; versions without a file for this Python are left out."""
    if isinstance(data, (str, bytes)):
        data = json.loads(data)
    releases = data.get("releases") if isinstance(data, dict) else None
    if not isinstance(releases, dict):
        raise ValueError("not the page of a package")
    python = python or ".".join(str(n) for n in sys.version_info[:3])
    ranks = _tag_ranks() if ranks is None else ranks
    page = Page()
    usable: List[Tuple[Version, str]] = []
    for text, files in releases.items():
        try:
            version = Version(str(text))
        except InvalidVersion:
            continue
        suited = []
        for info in files or []:
            rank = _file_rank(info, python, ranks)
            if rank is not None:
                suited.append((bool(info.get("yanked")), rank, info))
        if not suited:
            continue
        suited.sort(key=lambda item: item[:2])
        address = _address(suited[0][2])
        if address:
            page.files[str(version)] = address
        if not suited[0][0]:
            usable.append((version, str(version)))
    page.usable = [text for _version, text in sorted(usable)]
    info = data.get("info") or {}
    if info.get("version"):
        page.requires[_canonical(str(info["version"]))] = [str(r) for r in info.get("requires_dist") or []]
    return page


def _canonical(version: str) -> str:
    try:
        return str(Version(version))
    except InvalidVersion:
        return version


def _is_newer(new: Optional[str], old: str) -> bool:
    if not new:
        return False
    try:
        return Version(new) > Version(old)
    except InvalidVersion:
        return False


def newest_version(page: Page, installed: str, prerelease: bool = False) -> Optional[str]:
    """The newest usable version; a pre-release counts only when ``prerelease`` or the installed version is one."""
    try:
        prerelease = prerelease or Version(installed).is_prerelease
    except InvalidVersion:
        pass
    fit = [v for v in page.usable if prerelease or not Version(v).is_prerelease]
    return fit[-1] if fit else None


# -- what is installed -------------------------------------------------------------------------------------------


@dataclass
class Package:
    """One row of the list "Installed"."""

    name: str
    version: str
    role: str = "plugin"  # core | plugin | installer
    kinds: List[str] = field(default_factory=list)
    entry_points: List[str] = field(default_factory=list)
    index: str = "pypi"
    prerelease: bool = False
    fixed: str = ""  # why it is not updated here
    extras: List[str] = field(default_factory=list)  # extras that name brkraw or the viewer and are met now
    page: Optional[Page] = None
    newest: Optional[str] = None
    checked: Optional[bool] = None  # None: not asked yet; False: asked without an answer
    missing: bool = False  # the index does not have it

    @property
    def key(self) -> str:
        return svc._norm(self.name)

    @property
    def update_known(self) -> bool:
        return _is_newer(self.newest, self.version)

    def status(self) -> str:
        if self.fixed:
            return self.fixed
        if self.checked is None:
            return LOOKING
        if self.missing:
            return f"not on {INDEX_NAMES[self.index]}"
        if not self.checked:
            return NOT_CHECKED
        if self.newest is None:
            return "no version for this Python"
        return UPDATE_AVAILABLE if self.update_known else UP_TO_DATE


def _distribution(name: str) -> Optional[Any]:
    try:
        return metadata.distribution(name)
    except Exception:  # noqa: BLE001 - not installed, or unreadable metadata
        return None


def why_fixed(name: str) -> str:
    """Why an installed package is not updated from the index: a source checkout or a repository; else ''."""
    dist = _distribution(name)
    if dist is None:
        return ""
    try:
        direct = json.loads(dist.read_text("direct_url.json") or "{}")
    except Exception:  # noqa: BLE001
        direct = {}
    if isinstance(direct, dict):
        if (direct.get("dir_info") or {}).get("editable"):
            return SOURCE_CHECKOUT
        if direct.get("vcs_info"):
            return FROM_REPOSITORY
    try:  # `setup.py develop`, or a checkout on the path
        place = Path(str(dist.locate_file("")))
        if any((folder / f).is_file() for folder in (place, place.parent) for f in ("pyproject.toml", "setup.py")):
            return SOURCE_CHECKOUT
    except Exception:  # noqa: BLE001
        pass
    return ""


def _requirements(lines: Sequence[str]) -> List[Requirement]:
    out = []
    for line in lines:
        try:
            out.append(Requirement(line))
        except InvalidRequirement:
            continue
    return out


def _applies(requirement: Requirement, extras: Sequence[str]) -> bool:
    if requirement.marker is None:
        return True
    try:
        return any(requirement.marker.evaluate({"extra": extra}) for extra in ("", *extras))
    except Exception:  # noqa: BLE001 - a marker this Python cannot judge
        return False


def _allows(requirement: Requirement, version: str) -> bool:
    try:
        return requirement.specifier.contains(version, prereleases=True)
    except InvalidVersion:
        return False


def extras_in_use(name: str) -> List[str]:
    """Extras of a plugin that name brkraw or the viewer and are met by what is installed.

    A plugin may say only there which viewer it works with; asked for with the extra, the installer keeps to it.
    """
    dist = _distribution(name)
    if dist is None:
        return []
    out = []
    try:
        extras = dist.metadata.get_all("Provides-Extra") or []
        lines = _requirements(dist.requires or [])
    except Exception:  # noqa: BLE001
        return []
    for extra in extras:
        own = [r for r in lines if _applies(r, [extra]) and not _applies(r, [])]
        if not any(svc._norm(r.name) in CORE for r in own):
            continue
        if all((d := _distribution(r.name)) is not None and _allows(r, str(d.version)) for r in own):
            out.append(str(extra))
    return out


def installed_packages(
    plugins: Sequence[svc.InstalledPlugin], catalog: Sequence[svc.CatalogEntry], env: "Environment",
    installer: svc.InstallerPlan,
) -> List[Package]:
    """brkraw, brkraw-viewer, every plugin and the installer, in this order."""
    by_name = {svc._norm(p.name): p for p in plugins}
    entries = {svc._norm(e.pypi): e for e in catalog}
    rows: List[Package] = []
    for name in CORE:
        dist, plugin = _distribution(name), by_name.pop(name, None)
        version = str(dist.version) if dist is not None else plugin.version if plugin is not None else ""
        rows.append(Package(name, version or "-", "core", ["viewer" if name == "brkraw-viewer" else "library"],
                            fixed=why_fixed(name) if version else SOURCE_CHECKOUT))
    for plugin in by_name.values():
        entry = entries.get(svc._norm(plugin.name))
        rows.append(Package(
            plugin.name, plugin.version, "plugin", list(plugin.kinds), list(plugin.entry_points),
            index=entry.index if entry else "pypi", prerelease=bool(entry and entry.prerelease),
            fixed=why_fixed(plugin.name), extras=extras_in_use(plugin.name)))
    rows.append(Package(installer.installer, "-", "installer", ["installer"],
                        fixed="not found" if installer.problem else "" if env.app else INSTALLER_STAYS))
    return rows


def installer_version(installer: svc.InstallerPlan) -> str:
    """Version of the uv or pip in use, '-' when it does not say."""
    if installer.installer == "pip":
        dist = _distribution("pip") if installer.python == sys.executable else None
        return str(dist.version) if dist is not None else "-"
    if not installer.uv:
        return "-"
    try:
        done = subprocess.run([installer.uv, "--version"], capture_output=True, text=True, timeout=30,
                              **_quiet_window())
        found = re.match(r"uv\s+(\S+)", done.stdout.strip())
        return found.group(1) if found else "-"
    except Exception:  # noqa: BLE001
        return "-"


def _came_from_pypi(row: Package, ask: Fetch) -> bool:
    """True when only PyPI has the installed version of a package the catalog places on TestPyPI.

    The catalog may be older than the first release on PyPI. ``row.page`` is the page of the right index after this.
    """
    pages: Dict[str, Page] = {}
    for index in ("testpypi", "pypi"):
        try:
            pages[index] = parse_page(ask(INDEX_PAGES[index].format(row.key)))
        except NotOnIndex:
            continue
        if _canonical(row.version) in pages[index].files:
            row.page = pages[index]
            return index == "pypi"
    if "testpypi" not in pages:
        raise NotOnIndex(row.name)
    row.page = pages["testpypi"]
    return False


def look_up(row: Package, ask: Optional[Fetch] = None) -> Package:
    """Ask the index of ``row`` for its newest version; never raises."""
    row.page, row.newest, row.missing, row.checked = None, None, False, False
    if not _NAME.match(row.name):
        return row
    ask = ask or fetch
    try:
        if row.index == "testpypi" and row.version != "-" and _came_from_pypi(row, ask):
            row.index = "pypi"
        row.page = row.page or parse_page(ask(INDEX_PAGES[row.index].format(row.key)))
        row.newest = newest_version(row.page, row.version, row.prerelease)
        row.checked = True
    except NotOnIndex:
        row.missing = row.checked = True
    except Exception as exc:  # noqa: BLE001 - no network, a proxy page, a time-out
        log.info("The newest version of %s could not be looked up: %s", row.name, exc)
    return row


# -- the environment ---------------------------------------------------------------------------------------------


@dataclass
class Environment:
    """Where the viewer runs. ``app`` is the BrkRaw folder of our installers, None for any other environment."""

    python: str
    prefix: str
    base_python: str
    app: Optional[str] = None
    problem: str = ""  # why nothing can be updated here
    managed: bool = False

    @property
    def mode(self) -> str:
        return "app" if self.app else "own"


def app_folder(prefix: str, platform: Optional[str] = None, environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """``<app>`` when ``prefix`` is the environment ``<app>/tools/brkraw`` made by our installers."""
    platform = platform or sys.platform
    environ = dict(os.environ) if environ is None else environ
    if platform.startswith("win"):
        base = environ.get("LOCALAPPDATA")
        app = os.path.join(base, "BrkRaw") if base else None
    elif platform == "darwin":
        home = environ.get("HOME") or os.path.expanduser("~")
        app = os.path.join(home, "Library", "Application Support", "BrkRaw")
    elif platform.startswith("linux"):
        app = _linux_app_folder(environ)
    else:
        app = None
    if not app:
        return None
    own = os.path.join(app, "tools", "brkraw")
    if os.path.islink(own) or os.path.islink(os.path.dirname(own)):
        return None  # it leads out of the folder: not ours to replace
    try:
        return app if os.path.samefile(own, prefix) else None
    except OSError:
        return None


def _linux_app_folder(environ: Dict[str, str]) -> Optional[str]:
    """``<data>/BrkRaw`` by the rule of ``find_app`` in ``tools/linux-installer/machine.sh``."""
    data = environ.get("XDG_DATA_HOME") or ""
    if not data.startswith("/"):
        home = environ.get("HOME") or ""
        if not home.startswith("/"):
            return None
        data = home.removesuffix("/") + "/.local/share"
    return data.removesuffix("/") + "/BrkRaw"


def base_python(prefix: str) -> str:
    """The Python the environment was made from; it goes on when the environment is replaced."""
    if sys.prefix == sys.base_prefix:
        return sys.executable
    names = ["python.exe"] if os.name == "nt" else [f"python3.{sys.version_info[1]}", "python3", "python"]
    folder = sys.base_prefix if os.name == "nt" else os.path.join(sys.base_prefix, "bin")
    inside = os.path.normcase(os.path.abspath(prefix)) + os.sep
    for path in (getattr(sys, "_base_executable", None) or "", *(os.path.join(folder, n) for n in names)):
        if path and os.path.isfile(path) and not os.path.normcase(os.path.abspath(path)).startswith(inside):
            return path
    return os.path.realpath(sys.executable)


def _can_write(folder: str) -> bool:
    if not os.path.isdir(folder) or not os.access(folder, os.W_OK):
        return False
    if os.name != "nt":
        return True
    try:  # os.access says nothing about the rights of a folder on Windows
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def is_managed() -> bool:
    """True for a Python of the system that asks installers to keep out (EXTERNALLY-MANAGED)."""
    return sys.prefix == sys.base_prefix and os.path.isfile(
        os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED"))


def environment() -> Environment:
    env = Environment(sys.executable, sys.prefix, base_python(sys.prefix), app_folder(sys.prefix))
    folders = [sysconfig.get_path("purelib"), sysconfig.get_path("scripts")]
    if env.app:
        folders += [env.app, os.path.join(env.app, "tools")]
    if is_managed():
        env.managed = True
        env.problem = "This Python is managed by the system, so BrkRaw does not change it."
    elif not all(_can_write(f) for f in folders if f):
        env.problem = f"BrkRaw may not write to {env.prefix}, so nothing is changed here."
    return env


def pick_installer(choice: str, env: Environment) -> svc.InstallerPlan:
    """The installer of this environment; the one of our installers always goes with its own uv."""
    if not env.app:
        return svc.plan_installer(choice)
    own = os.path.join(env.app, "uv.exe" if os.name == "nt" else "uv")
    explicit = os.environ.get("BRKRAW_UV")
    uv = explicit if explicit and os.path.isfile(explicit) else own if os.path.isfile(own) else None
    return svc.plan_installer("uv", uv=uv or svc.find_uv(which=lambda _name: None) or svc.find_uv())


def blocked_text(
    rows: Sequence[Package], env: Environment, installer: svc.InstallerPlan, action: str = "update"
) -> str:
    """The plain line for an environment that is not changed, and the command that does the same elsewhere.

    A package of TestPyPI is never named without its address: PyPI may have another one of that name.
    """
    wanted = [r for r in rows if r.role != "installer" and (action == "remove" or not r.fixed)]
    if not wanted:
        return env.problem
    python: List[str] = []
    if env.managed:  # for an environment of the user's own, not for this Python
        base = ["python3", "-m", "pip"]
    elif installer.installer == "uv":
        base, python = [installer.uv or "uv", "pip"], ["--python", env.python]
    else:
        base = [env.python, "-m", "pip"]
    where = "In an environment of your own, run:" if env.managed else "Someone who may write there can run:"
    if action == "remove":
        return f"{env.problem} {where}\n{svc.format_command([*base, 'uninstall', *python, *(r.name for r in wanted)])}"
    names: List[str] = []
    lines: List[str] = []
    unknown: List[str] = []
    for r in [r for r in wanted if r.update_known] or wanted:
        if r.index == "testpypi":
            address = r.page.files.get(r.newest or "") if r.page is not None else None
            if address:
                lines.append(f"{r.name} @ {address}")
            else:
                unknown.append(r.name)
        else:  # a pre-release is only taken when it is named
            names.append(f"{r.name}=={r.newest}" if r.newest and Version(r.newest).is_prerelease else r.name)
    text = env.problem
    if unknown:
        text += f" TestPyPI gave no file for {', '.join(unknown)}, so there is no command for it."
    if not names and not lines:
        return text
    if lines:  # in a file, because uv may not check the checksum of an address in the command itself
        text += "\nSave this as requirements.txt:\n" + "\n".join(lines) + "\n"
        names += ["-r", "requirements.txt"]
    else:
        text += " "
    upgrade = ["--upgrade"] if action == "update" else []
    return f"{text}{where}\n{svc.format_command([*base, 'install', *python, *upgrade, *names])}"


def in_use(row: Package) -> bool:
    """True when this program already runs code of the package."""
    if row.role == "core" or svc.is_extension_loaded(row.name):
        return True
    return any(module in sys.modules for module in _entry_modules(row.name))


# -- what fits together ------------------------------------------------------------------------------------------


@dataclass
class Change:
    name: str
    old: str  # '' for a new package
    new: str  # '' for one that goes


@dataclass
class Outcome:
    """What an update would do, as the installer resolved it."""

    changes: List[Change] = field(default_factory=list)  # brkraw, the viewer, plugins and the installer
    others: List[Change] = field(default_factory=list)  # what these need
    stays: List[Tuple[str, str, str]] = field(default_factory=list)  # name, version, why
    packages: List[Dict[str, str]] = field(default_factory=list)  # as in the plan
    installer_new: str = ""


def _quiet_window() -> Dict[str, Any]:
    """No console window beside the viewer on Windows."""
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}


def installer_environ(environ: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The surroundings of the installer without any setting that adds an index or changes what it picks."""
    keep = {"UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "UV_LINK_MODE", "UV_NATIVE_TLS", "UV_SYSTEM_CERTS",
            "UV_HTTP_TIMEOUT", "UV_CONCURRENT_DOWNLOADS", "PIP_CACHE_DIR", "PIP_CERT", "PIP_PROXY"}
    environ = dict(os.environ) if environ is None else environ
    out = {k: v for k, v in environ.items() if k in keep or not k.upper().startswith(("UV_", "PIP_"))}
    out["PIP_CONFIG_FILE"] = os.devnull  # pip then reads no settings file at all
    return out


def write_requirements(text: str) -> str:
    """A temporary requirements file; the caller removes it with :func:`remove_requirements`."""
    handle, path = tempfile.mkstemp(prefix="requirements-", suffix=".txt")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    return path


def remove_requirements(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        log.info("%s could not be removed", path)


def run_installer(cmd: Sequence[str], text: str) -> Tuple[int, str, str]:
    """Run ``cmd``. ``-r -`` at its end stands for a file with ``text`` (pip reads none from its standard input)."""
    cmd, path = list(cmd), ""
    if cmd[-2:] == ["-r", "-"]:
        path = cmd[-1] = write_requirements(text)
        text = ""
    try:
        done = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=RESOLVE_SECONDS, env=installer_environ(), **_quiet_window())
    finally:
        if path:
            remove_requirements(path)
    return done.returncode, done.stdout, done.stderr


def typed_entry(text: str, catalog: Sequence[svc.CatalogEntry]) -> Tuple[Optional[svc.CatalogEntry], bool]:
    """The catalog entry on TestPyPI that a typed requirement names, and True when only its name was typed."""
    try:
        asked = Requirement(text)
    except InvalidRequirement:
        return None, False
    name = canonicalize_name(asked.name)
    entry = next((e for e in catalog if e.index == "testpypi" and canonicalize_name(e.pypi) == name), None)
    return entry, text.strip() == asked.name


def file_line(row: Package) -> str:
    """The requirement for the newest file of a looked-up package of TestPyPI: its address with the checksum."""
    if row.missing:
        raise UpdateProblem(f"{row.name} is not on TestPyPI. Nothing was changed.")
    if not row.checked or row.page is None:
        raise UpdateProblem(f"{row.name} could not be looked up on TestPyPI (no network?). Nothing was changed.")
    if row.newest is None:
        raise UpdateProblem(f"TestPyPI has no version of {row.name} for this Python. Nothing was changed.")
    if row.version != "-" and not row.update_known:
        raise UpdateProblem(f"Nothing to update for {row.name}. It is up to date.")
    address = row.page.files.get(row.newest)
    if address is None:
        raise UpdateProblem(f"TestPyPI gives no file with a checksum for {row.name} {row.newest}. "
                            "Nothing was changed.")
    return f"{row.name} @ {address}"


def file_command(action: str, installer: svc.InstallerPlan, path: str) -> List[str]:
    """Install or update from the requirements file ``path``; everything else can only come from PyPI."""
    if installer.installer == "uv":
        cmd = [str(installer.uv), "--no-config", "pip", "install", "--python", installer.python]
    else:
        cmd = [installer.python, "-m", "pip", "install"]
    return [*cmd, *(["--upgrade"] if action == "update" else []), "--index-url", PYPI_SIMPLE, "-r", path]


def resolve_command(
    env: Environment, installer: svc.InstallerPlan, lines: Sequence[str], upgrade: Sequence[str]
) -> Tuple[List[str], str]:
    """The dry run for the requirement ``lines`` and its text for :func:`run_installer`. Only PyPI is ever an index.

    The lines go in a file: uv may not check the checksum of an address given in the command. Only wheels count, as
    in the updater: a version this computer would have to build is never offered.
    """
    text = "\n".join(lines) + "\n"
    if installer.installer == "uv":
        base = [str(installer.uv), "--no-config", "pip"]
        if env.app:  # a new environment is built: everything is resolved from nothing
            return [*base, "compile", "--python", env.python, "--index-url", PYPI_SIMPLE,
                    "--only-binary", ":all:", "--no-header", "--no-annotate", "-"], text
        picks = [part for name in upgrade for part in ("--upgrade-package", name)]
        return [*base, "install", "--dry-run", "--python", env.python, "--index-url", PYPI_SIMPLE,
                "--only-binary", ":all:", *picks, "-r", "-"], text
    return [env.python, "-m", "pip", "install", "--dry-run", "--quiet", "--disable-pip-version-check", "--no-input",
            "--report", "-", "--index-url", PYPI_SIMPLE, "--only-binary=:all:", "--upgrade", "-r", "-"], text


_PINNED = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(?:==\s*([^\s;]+)|@\s*(\S+))")


def _pinned(line: str, given: Dict[str, str]) -> Optional[Tuple[str, str]]:
    """(name, version) of ``name==version`` or ``name @ address``; ``given`` has the versions of the addresses."""
    found = _PINNED.match(line.strip())
    if not found:
        return None
    key = svc._norm(found.group(1))
    version = found.group(2) or given.get(key)
    return (key, version) if version else None


def read_result(
    env: Environment, installer: svc.InstallerPlan, out: str, err: str, given: Dict[str, str]
) -> Dict[str, str]:
    """name -> version of what the dry run would install (for APP: of the whole new environment)."""
    if installer.installer == "pip":
        report = json.loads(out[out.index("{"):])
        items = [i["metadata"] for i in report.get("install") or []]
        return {svc._norm(str(m["name"])): str(m["version"]) for m in items}
    if env.app:
        lines = out.splitlines()
    else:
        lines = [text[1:] for text in (line.strip() for line in f"{err}\n{out}".splitlines()) if text[:2] == "+ "]
    return dict(p for p in (_pinned(line, given) for line in lines) if p is not None)


class _NoWay(Exception):
    """One try did not work out; the text says why when it is known."""


def _wheel_address(row: Package, version: str) -> Optional[str]:
    """Address with checksum of the wheel of ``version`` for this computer; None when the index gave none."""
    address = row.page.files.get(_canonical(version)) if row.page is not None else None
    return address if address and address.split("#")[0].endswith(".whl") else None


def _origin(row: Package) -> str:
    return "is a source checkout" if row.fixed == SOURCE_CHECKOUT else "was installed from a repository"


class Resolver:
    """Works out how far the packages can go together. ``emit`` gets one plain line per step."""

    def __init__(
        self, rows: Sequence[Package], env: Environment, installer: svc.InstallerPlan, *,
        run: Optional[Run] = None, ask: Optional[Fetch] = None, emit: Callable[[str], None] = lambda _line: None,
        installed: Optional[Callable[[], Dict[str, str]]] = None,
    ) -> None:
        self.rows = [r for r in rows if r.role != "installer"]
        self.tool = next((r for r in rows if r.role == "installer"), None)
        self.env, self.installer, self.emit = env, installer, emit
        self._run, self._ask = run or run_installer, ask or fetch
        self._installed = installed or installed_versions
        self._said = ""  # the last words of the installer

    # -- one try
    def _unnamed(self, row: Package) -> bool:
        """True for a package of TestPyPI that has to stay and has no file to name it by.

        Its name alone would mean whatever PyPI has under it, so the installer is only told what it needs.
        """
        return row.index == "testpypi" and not self.env.app and (
            bool(row.fixed) or _wheel_address(row, row.version) is None)

    def _needs(self, row: Package) -> List[Requirement]:
        """What the installed version of ``row`` needs and has now."""
        out = []
        for r in self._requires(row, row.version):
            dist = _distribution(r.name) if _applies(r, row.extras) else None
            if dist is not None and _allows(r, str(dist.version)):
                out.append(r)
        return out

    def _line(self, row: Package, how: str) -> Tuple[str, str]:
        """The requirement for a row, and the version when it is a file.

        ``how``: ``free`` (up to the newest), ``newest`` (exactly that), ``needed`` (moves when another package
        needs it) or ``held``. A package of TestPyPI is always a file.
        """
        name = row.name + (f"[{','.join(row.extras)}]" if row.extras else "")
        old, files = _canonical(row.version), row.page.files if row.page is not None else {}
        goes = how != "held" and not row.fixed and row.update_known
        if row.index == "testpypi":
            version = str(row.newest) if how in ("free", "newest") and goes else old
            address = _wheel_address(row, version)
            if address is None:
                raise _NoWay(f"TestPyPI gives no wheel with a checksum for {row.name} {version}")
            return f"{name} @ {address}", version
        if goes:
            if how == "newest":
                return f"{name}=={row.newest}", ""
            public = Version(old).public
            return f"{name}>={public},<={row.newest}", ""
        elif self.env.app and old not in files:
            raise _NoWay(f"{row.name} {row.version} is not on PyPI")
        return f"{name}=={old}", ""

    def _attempt(self, free: Set[str], how: str = "free", rest: str = "held") -> Dict[str, str]:
        """name -> version of every row and of every other package that changes; :class:`_NoWay` when it fails."""
        lines, given = [], {}
        unnamed = [r for r in self.rows if self._unnamed(r) and not (r.key in free and r.update_known)]
        by_name = {r.key for r in self.rows if r.index != "testpypi"}
        for row in self.rows:
            if row.version == "-":  # runs from a folder without being installed: nothing to name
                continue
            if row in unnamed:
                lines += [f"{r.name}{r.specifier}" for r in self._needs(row)
                          if r.specifier and svc._norm(r.name) in by_name]
                continue
            line, version = self._line(row, how if row.key in free else rest)
            lines.append(line)
            if version:
                given[row.key] = version
        cmd, text = resolve_command(self.env, self.installer, lines,
                                    [r.name for r in self.rows if r.key in free and r.index != "testpypi"])
        code, out, err = self._run(cmd, text)
        if code != 0:
            self._said = (err.strip() or out.strip())[-2000:]
            log.info("The installer found no way: %s", self._said)
            raise _NoWay("")
        try:
            found = read_result(self.env, self.installer, out, err, given)
        except (ValueError, KeyError, TypeError) as exc:
            raise _NoWay(f"the answer of {self.installer.installer} could not be read") from exc
        for row in unnamed:
            if row.key in found:
                raise _NoWay(f"{row.name} {row.version} would be replaced by a package of PyPI")
            for r in self._needs(row):
                new = found.get(svc._norm(r.name))
                if new and not _allows(r, new):
                    raise _NoWay(f"{row.name} {row.version} does not allow {r.name} {new}")
        for row in self.rows:
            if self.env.app and row.key not in found and row.version != "-":
                raise _NoWay(f"the answer of {self.installer.installer} does not name {row.name}")
            new = found.setdefault(row.key, row.version)
            if row.fixed and _canonical(new) != _canonical(row.version):
                raise _NoWay(f"{row.name} would have to change, and it {_origin(row)}")
        return found

    def _moved(self, found: Dict[str, str]) -> Set[str]:
        return {r.key for r in self.rows if _canonical(found[r.key]) != _canonical(r.version)}

    # -- as far as it goes
    def _search(self, wanted: List[str], only: bool) -> Dict[str, str]:
        why: List[str] = []

        def attempt(free: Set[str], how: str = "free", rest: str = "held") -> Optional[Dict[str, str]]:
            try:
                return self._attempt(free, how, rest)
            except _NoWay as exc:
                if str(exc) and str(exc) not in why:
                    why.append(str(exc))
                return None

        found = attempt(set(wanted))
        if only and wanted:
            # alone it does not go: the others may follow as far as it needs them. Its newest version is asked for
            # exactly, else the installer would rather keep all as it is.
            if found is None or not self._moved(found):
                found = attempt(set(wanted), "newest", "needed") or found
        elif found is None and len(wanted) > 1:
            self.emit("Not everything fits together; looking for what does...")
            for name in reversed(wanted):  # plugins first: brkraw and the viewer matter most
                found = attempt(set(wanted) - {name})
                if found is not None:
                    break
            else:
                free: Set[str] = set()
                for name in wanted:
                    more = attempt(free | {name})
                    if more is not None:
                        free.add(name)
                        found = more
        if found is None and wanted:
            found = attempt(set())  # nothing moves and the reasons are named, unless the installer itself fails
        if found is None:
            said = " ".join(line.strip() for line in self._said.splitlines()[-4:])
            raise UpdateProblem("The installer could not work out the update, so nothing was changed. "
                                f"Its reason: {'; '.join(why) or said or 'it gave none'}")
        return found

    def resolve(self, only: Optional[str] = None) -> Outcome:
        """Resolve all rows, or the one named ``only`` with as little else as possible."""
        only = svc._norm(only) if only else None
        if self.env.app:
            for row in self.rows:
                if row.fixed:
                    raise UpdateProblem(f"{row.name} {_origin(row)}, so it cannot be carried into the new version of "
                                        "BrkRaw. Remove it first, then update. Nothing was changed.")
        out = Outcome()
        tool = self.tool
        if tool is not None and self.env.app and not tool.fixed and tool.update_known and only in (None, tool.key):
            out.installer_new = str(tool.newest)
        wanted = [r.key for r in self.rows if not r.fixed and r.update_known and only in (None, r.key)]
        # the viewer first: with it goes what the user sees
        wanted.sort(key=lambda key: {"brkraw-viewer": 0, "brkraw": 1}.get(key, 2))
        if wanted or out.installer_new:
            self.emit("Asking the installer which versions fit together...")
            found = self._search(wanted, only is not None)
        else:
            found = {r.key: r.version for r in self.rows}
        for row in self.rows:
            new = found[row.key]
            if _canonical(new) != _canonical(row.version):
                out.changes.append(Change(row.name, row.version, new))
            if only in (None, row.key):
                reason = self._why_stays(row, new, found)
                if reason:
                    out.stays.append((row.name, new, reason))
        if out.installer_new and tool is not None:
            out.changes.append(Change(tool.name, tool.version, out.installer_new))
        elif tool is not None and only is None and tool.update_known:
            out.stays.append((tool.name, tool.version, INSTALLER_STAYS))
        if out.changes:
            out.others = self._others(found)
            out.packages = [{"name": r.name, "old": r.version, "new": found[r.key], "spec": self._spec(r, found[r.key])}
                            for r in self.rows if not r.fixed and not (
                                self._unnamed(r) and _canonical(found[r.key]) == _canonical(r.version))]
        return out

    def _spec(self, row: Package, new: str) -> str:
        if row.index == "testpypi":
            address = _wheel_address(row, new)
            if address is None:
                raise UpdateProblem(f"TestPyPI gives no wheel with a checksum for {row.name} {new}. "
                                    "Nothing was changed.")
            return address
        return f"{row.name}=={new}"

    def _others(self, found: Dict[str, str]) -> List[Change]:
        have, own = self._installed(), {r.key for r in self.rows}
        out = [Change(name, have.get(name, ""), new) for name, new in sorted(found.items())
               if name not in own and _canonical(have.get(name, "")) != _canonical(new)]
        if self.env.app:
            out += [Change(name, old, "") for name, old in sorted(have.items()) if name not in found]
        return out

    # -- why something stays
    def _requires(self, row: Package, version: str) -> List[Requirement]:
        version = _canonical(version)
        if version == _canonical(row.version):
            dist = _distribution(row.name)
            if dist is not None:
                return _requirements(dist.requires or [])
        if row.page is None:
            return []
        if version not in row.page.requires:
            try:
                url = INDEX_PAGES[row.index].format(f"{row.key}/{version}")
                body = self._ask(url)
                data = json.loads(body) if isinstance(body, (str, bytes)) else body
                row.page.requires[version] = [str(r) for r in (data.get("info") or {}).get("requires_dist") or []]
            except Exception:  # noqa: BLE001 - only the reason gets less exact
                row.page.requires[version] = []
        return _requirements(row.page.requires[version])

    def _blockers(self, row: Package, version: str, found: Dict[str, str]) -> List[str]:
        """Packages that do not allow ``version`` of ``row``."""
        out = []
        for other in self.rows:
            if other is row:
                continue
            for r in self._requires(other, found[other.key]):
                if svc._norm(r.name) == row.key and _applies(r, other.extras) and not _allows(r, version):
                    out.append(f"{other.name} {found[other.key]}")
                    break
        return out

    def _why_stays(self, row: Package, new: str, found: Dict[str, str]) -> str:
        if row.fixed:
            return row.fixed
        if not row.checked:
            return "its newest version could not be looked up"
        if not _is_newer(row.newest, new):
            return ""
        newest = str(row.newest)
        if _wheel_address(row, newest) is None:
            return f"{newest} has no wheel (a ready-made file) for this computer"
        names = self._blockers(row, newest, found)
        if names:
            return f"{' and '.join(names)} {'does' if len(names) == 1 else 'do'} not allow {row.name} {newest}"
        for r in self._requires(row, newest):
            other = next((o for o in self.rows if o.key == svc._norm(r.name)), None)
            if other is None or not _applies(r, row.extras) or _allows(r, found[other.key]):
                continue
            text = f"{row.name} {newest} needs {other.name} {r.specifier}"
            names = [n for n in self._blockers(other, str(other.newest), found)] if other.newest else []
            return text + (f", which {' and '.join(names)} {'does' if len(names) == 1 else 'do'} not allow"
                           if names else "")
        return f"{newest} does not fit with the other packages"


def installed_versions() -> Dict[str, str]:
    """name -> version of everything in the environment itself."""
    out: Dict[str, str] = {}
    for dist in metadata.distributions():
        try:
            out.setdefault(svc._norm(str(dist.metadata["Name"])), str(dist.version))
        except Exception:  # noqa: BLE001
            continue
    return out


# -- what the user is told ---------------------------------------------------------------------------------------


def _stays_lines(outcome: Outcome) -> List[str]:
    return [f"  {name} {version}: {why}" for name, version, why in outcome.stays]


def nothing_text(outcome: Outcome, rows: Sequence[Package], only: Optional[str] = None) -> str:
    """Why there is nothing to update."""
    asked = [r for r in rows if only is None or r.key == svc._norm(only)]
    open_rows = [r for r in asked if not r.fixed]
    if open_rows and not any(r.checked for r in open_rows):
        return "The newest versions could not be looked up (no network?). Nothing was updated."
    first = f"Nothing to update for {only}." if only else "Nothing to update."
    if not outcome.stays:
        return f"{first} {'It is' if only else 'Everything is'} up to date."
    return "\n".join([first, NOT_NEWEST, *_stays_lines(outcome)])


def question_text(outcome: Outcome, env: Environment) -> str:
    """The one question before an update: every change, what stays and why, and what follows.

    Only an environment of our installers is replaced with a restart; any other one is updated by hand.
    """
    lines = ["These are updated:" if env.app else "These can be updated:"]
    lines += [f"  {c.name} {c.old} -> {c.new}" for c in outcome.changes]
    changed = [f"{c.name} {c.old} -> {c.new}" for c in outcome.others if c.old and c.new]
    added = [f"{c.name} {c.new}" for c in outcome.others if not c.old]
    gone = [f"{c.name} {c.old}" for c in outcome.others if not c.new]
    for title, names in (("They also change", changed), ("They also add", added),
                         ("Not kept, because nothing here needs it", gone)):
        if names:
            lines += ["", f"{title}: {', '.join(names)}"]
    if outcome.stays:
        lines += ["", NOT_NEWEST, *_stays_lines(outcome)]
    lines.append("")
    if env.app:
        lines.append("BrkRaw first builds and tries the new version beside this one. You can go on working meanwhile.")
        lines.append("The viewer then closes and starts again. Continue?")
    else:
        lines.append("BrkRaw does not install them here itself. If you continue, the command to run after closing "
                     "BrkRaw follows. Continue?")
    return "\n".join(lines)


# -- the plan ----------------------------------------------------------------------------------------------------


def _entry_modules(name: str) -> List[str]:
    dist = _distribution(name)
    out: List[str] = []
    try:
        for ep in (dist.entry_points if dist is not None else []) or []:
            module = str(ep.value).split(":")[0].split("[")[0].strip()
            if ep.group in svc.ENTRY_POINT_GROUPS and module and module not in out:
                out.append(module)
    except Exception:  # noqa: BLE001
        pass
    return out


def import_names(rows: Sequence[Package]) -> List[str]:
    """The modules that show whether the viewer and every plugin can be imported."""
    out = ["brkraw", "brkraw_viewer"]
    for row in rows:
        if row.role != "plugin":
            continue
        names = _entry_modules(row.name)
        if not names:
            dist = _distribution(row.name)
            files = (dist.files if dist is not None else None) or []
            names = sorted({f.parts[0] for f in files if len(f.parts) == 2 and f.name == "__init__.py"})[:1]
        out += [n for n in names if n not in out]
    return out


def restart_command() -> List[str]:
    """The command line this viewer was started with, with the Python of the environment."""
    given = list(getattr(sys, "orig_argv", None) or [])
    if given:
        return [sys.executable, *given[1:]]
    if os.path.basename(sys.argv[0]) == "__main__.py":  # Python 3.9, started with -m
        spec = getattr(sys.modules.get("__main__"), "__spec__", None)
        if spec is not None and spec.parent:
            return [sys.executable, "-m", spec.parent, *sys.argv[1:]]
    return [sys.executable, *sys.argv]


def _folder_now() -> str:
    try:
        return os.getcwd()
    except OSError:
        return os.path.expanduser("~")


def work_folder(env: Environment) -> Path:
    """Where the plan and the log go: inside what is updated, nowhere else."""
    return Path(env.app, "update") if env.app else Path(env.prefix, "brkraw-update")


def make_plan(
    outcome: Outcome, rows: Sequence[Package], env: Environment, installer: svc.InstallerPlan
) -> Dict[str, Any]:
    tool = next((r for r in rows if r.role == "installer"), None)
    version = tool.version if tool is not None else "-"
    return {
        "schema": SCHEMA,
        "mode": env.mode,
        "python": env.python,
        "base_python": env.base_python,
        # The updater takes only <app>/tools/brkraw by this name. On Linux sys.prefix may name the same folder by
        # another one: the starter resolves links, for example one on the way to the home folder.
        "prefix": (os.path.join(env.app, "tools", "brkraw")
                   if env.app and sys.platform.startswith("linux") else env.prefix),
        "app": env.app,
        "installer": {
            "kind": installer.installer,
            "path": installer.uv if installer.installer == "uv" else installer.python,
            "version": version,
            "new_version": outcome.installer_new or version,
        },
        "packages": [dict(p) for p in outcome.packages],
        "imports": import_names(rows),
        "restart": {"argv": restart_command(), "cwd": _folder_now()},
        "viewer_pid": os.getpid(),
        "log": str(work_folder(env) / "update.log"),
    }


def write_plan(plan: Dict[str, Any], folder: Path) -> Path:
    """Write the plan as ``plan.json`` into ``folder``, whole or not at all."""
    folder = Path(folder)
    if folder.is_symlink():
        raise UpdateProblem(f"{folder} is a link to another place, so BrkRaw does not write there.")
    folder.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix="plan-", suffix=".tmp", dir=str(folder))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(plan, out, indent=2, ensure_ascii=False)
        path = folder / "plan.json"
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return path


def load_updater() -> Any:
    """The module that replaces the packages; imported only when an update is started."""
    return importlib.import_module("brkraw_viewer.app.services.updater")


def failure_text(exc: BaseException) -> str:
    """Plain words for an update that stopped before anything was changed."""
    if isinstance(exc, UpdateProblem) or type(exc).__name__ == "UpdateFailed":
        return str(exc)
    log.warning("The update stopped", exc_info=exc)
    return f"The update stopped before anything was changed: {exc or type(exc).__name__}"
