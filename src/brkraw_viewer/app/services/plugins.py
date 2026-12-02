"""Plugin manager logic: catalog, installed discovery, install commands. No Tk here."""
from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlparse
from dataclasses import dataclass, field
from importlib import metadata, resources
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_CATALOG_URL = "https://raw.githubusercontent.com/BrkRaw/brkraw-viewer/main/src/brkraw_viewer/resources/plugins_catalog.json"
ENTRY_POINT_GROUPS = {
    "brkraw.viewer.hook": "viewer-extension",
    "brkraw.cli": "cli",
    "brkraw.converter_hook": "hook",
}
TESTPYPI_ARGS = ("--index-url", "https://pypi.org/simple/", "--extra-index-url", "https://test.pypi.org/simple/")

log = logging.getLogger(__name__)

Runner = Callable[[Sequence[str], Callable[[str], None]], int]


@dataclass
class CatalogEntry:
    name: str
    pypi: str
    kinds: List[str] = field(default_factory=list)
    brkraw: str = ""
    description: str = ""
    homepage: str = ""
    index: str = "pypi"
    prerelease: bool = False
    user: bool = False


@dataclass
class InstalledPlugin:
    name: str
    version: str
    kinds: List[str]
    entry_points: List[str]


def _parse_entry(raw: Any, *, user: bool = False) -> Optional[CatalogEntry]:
    if not isinstance(raw, dict) or not raw.get("name") or not isinstance(raw.get("name"), str):
        return None
    name = str(raw["name"])
    kinds = raw.get("kinds") or []
    if not isinstance(kinds, (list, tuple)):
        return None
    index = str(raw.get("index") or "pypi").lower()
    return CatalogEntry(
        name=name,
        pypi=str(raw.get("pypi") or name),
        kinds=[str(k) for k in kinds],
        brkraw=str(raw.get("brkraw") or ""),
        description=str(raw.get("description") or ""),
        homepage=str(raw.get("homepage") or ""),
        index=index if index in ("pypi", "testpypi") else "pypi",
        prerelease=bool(raw.get("prerelease", False)),
        user=user,
    )


def parse_catalog(data: Any) -> List[CatalogEntry]:
    if isinstance(data, (str, bytes)):
        data = json.loads(data)
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("unsupported catalog schema")
    items = data.get("plugins")
    if not isinstance(items, list):
        raise ValueError("catalog has no plugin list")
    out: List[CatalogEntry] = []
    for raw in items:
        entry = _parse_entry(raw)
        if entry is not None:
            out.append(entry)
    return out


def parse_extra_entries(raw_entries: Any) -> List[CatalogEntry]:
    """User entries from the config; invalid ones are skipped with a log line."""
    if not isinstance(raw_entries, (list, tuple)):
        if raw_entries:
            log.warning("viewer.plugins.extra must be a list; ignored")
        return []
    out: List[CatalogEntry] = []
    for raw in raw_entries:
        try:
            entry = _parse_entry(raw, user=True)
        except Exception:
            entry = None
        if entry is None:
            log.warning("skipping invalid viewer.plugins.extra entry: %r", raw)
            continue
        out.append(entry)
    return out


def merge_extra(catalog: Sequence[CatalogEntry], extra: Sequence[CatalogEntry]) -> List[CatalogEntry]:
    """Same normalized name replaces the catalog entry in place; others are appended."""
    out = list(catalog)
    for e in extra:
        key = _norm(e.name)
        for i, c in enumerate(out):
            if _norm(c.name) == key:
                out[i] = e
                break
        else:
            out.append(e)
    return out


def load_bundled_catalog() -> List[CatalogEntry]:
    text = resources.files("brkraw_viewer").joinpath("resources/plugins_catalog.json").read_text(encoding="utf-8")
    return parse_catalog(text)


def load_catalog(
    url: Optional[str] = None,
    fetch: Optional[Callable[[str], str]] = None,
    extra: Optional[Any] = None,
) -> Tuple[List[CatalogEntry], str]:
    """Return (entries, source); source is the url, or 'bundled' after a network or parse error."""
    entries, source = _load_base_catalog(url, fetch)
    if extra:
        entries = merge_extra(entries, parse_extra_entries(extra))
    return entries, source


def _local_catalog_path(u: str) -> Optional[str]:
    if u.lower().startswith("file:"):
        parsed = urlparse(u)
        return unquote(parsed.path) if not parsed.netloc else unquote(parsed.netloc + parsed.path)
    if "://" not in u:
        return os.path.expanduser(u)
    return None


def _load_base_catalog(
    url: Optional[str], fetch: Optional[Callable[[str], str]]
) -> Tuple[List[CatalogEntry], str]:
    url = url or DEFAULT_CATALOG_URL

    def _default_fetch(u: str) -> str:
        local = _local_catalog_path(u)
        if local is not None:
            return Path(local).read_text(encoding="utf-8")
        with urllib.request.urlopen(u, timeout=8) as resp:  # noqa: S310
            return resp.read().decode("utf-8")

    try:
        return parse_catalog((fetch or _default_fetch)(url)), url
    except Exception:
        try:
            return load_bundled_catalog(), "bundled"
        except Exception:
            return [], "none"


def configured_catalog_url() -> Optional[str]:
    try:
        from brkraw.core import config as config_core

        data = config_core.load_config(root=None) or {}
        value = ((data.get("viewer") or {}).get("plugins") or {}).get("catalog_url")
        return str(value) if value else None
    except Exception:
        return None


def configured_extra_entries() -> List[Any]:
    try:
        from brkraw.core import config as config_core

        data = config_core.load_config(root=None) or {}
        value = ((data.get("viewer") or {}).get("plugins") or {}).get("extra")
        return list(value) if isinstance(value, (list, tuple)) else []
    except Exception:
        return []


def _norm(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def discover_installed(
    distributions: Optional[Iterable[Any]] = None,
    catalog: Optional[Sequence[CatalogEntry]] = None,
) -> List[InstalledPlugin]:
    """Distributions with brkraw entry points, plus installed catalog packages without any."""
    dists = metadata.distributions() if distributions is None else distributions
    if catalog is None:
        try:
            catalog = load_bundled_catalog()
        except Exception:
            catalog = []
    catalog_kinds = {_norm(e.pypi): list(e.kinds) for e in catalog}
    found: Dict[str, InstalledPlugin] = {}
    for dist in dists:
        try:
            eps = list(dist.entry_points)
            name = str(dist.metadata["Name"])
            version = str(dist.version)
        except Exception:
            continue
        kinds: List[str] = []
        names: List[str] = []
        for ep in eps:
            kind = ENTRY_POINT_GROUPS.get(getattr(ep, "group", ""))
            if kind is None:
                continue
            if kind not in kinds:
                kinds.append(kind)
            names.append(str(ep.name))
        if kinds and _norm(name) != "brkraw-viewer":
            found[_norm(name)] = InstalledPlugin(name, version, kinds, names)
        elif _norm(name) in catalog_kinds and _norm(name) != "brkraw-viewer":
            found[_norm(name)] = InstalledPlugin(name, version, catalog_kinds[_norm(name)], [])
    return sorted(found.values(), key=lambda p: p.name.lower())


def _version_key(v: str) -> Tuple[Any, ...]:
    try:
        from packaging.version import Version

        return (0, Version(v))
    except Exception:
        return (1, v)


def entry_status(entry: CatalogEntry, installed: Sequence[InstalledPlugin], latest: Optional[str] = None) -> str:
    """'', 'installed x.y' or 'update available' (the latter only when a newer version is known)."""
    for plugin in installed:
        if _norm(plugin.name) == _norm(entry.pypi):
            if latest and _version_key(latest) > _version_key(plugin.version):
                return "update available"
            return f"installed {plugin.version}"
    return ""


def find_uv(
    which: Callable[[str], Optional[str]] = shutil.which,
    env: Optional[Dict[str, str]] = None,
    platform: Optional[str] = None,
    exists: Optional[Callable[[str], bool]] = None,
    executable: Optional[str] = None,
    home: Optional[str] = None,
) -> Optional[str]:
    """Full path of a usable uv: BRKRAW_UV, PATH, installer locations, next to the interpreter."""
    env = os.environ if env is None else env
    platform = platform or sys.platform
    executable = executable or sys.executable
    home = home or os.path.expanduser("~")
    exists = exists or (lambda q: os.path.isfile(q))
    explicit = env.get("BRKRAW_UV")
    if explicit and exists(explicit):
        return explicit
    found = which("uv")
    if found:
        return found
    cands: List[str] = []
    if platform.startswith("win"):
        local = env.get("LOCALAPPDATA")
        if local:
            cands.append(local + "\\BrkRaw\\uv.exe")
        exe = ".exe"
    else:
        exe = ""
    if platform == "darwin":
        cands.append(os.path.join(home, "Library", "Application Support", "BrkRaw", "uv"))
        parts = os.path.abspath(executable).split(os.sep)
        for i, part in enumerate(parts):
            if part.endswith(".app"):
                cands.append(os.sep.join(parts[: i + 1] + ["Contents", "Resources", "uv"]))
                break
    exe_dir = os.path.dirname(os.path.abspath(executable))
    cands.append(os.path.join(exe_dir, "uv" + exe))
    cands.append(os.path.join(os.path.dirname(exe_dir), "uv" + exe))
    for cand in cands:
        if exists(cand):
            return cand
    return None


def pip_missing_message(
    python: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    probe: Optional[Callable[[Sequence[str]], int]] = None,
    uv: Optional[str] = None,
) -> Optional[str]:
    """None when an installer (uv or pip) is usable, else a clear message."""
    python = python or sys.executable
    if uv or find_uv(which=which):
        return None

    def _probe(cmd: Sequence[str]) -> int:
        try:
            return subprocess.run(list(cmd), capture_output=True, timeout=60).returncode
        except Exception:
            return 1

    if (probe or _probe)([python, "-m", "pip", "--version"]) == 0:
        return None
    return (
        f"Cannot install plugins: the interpreter {python} has no pip and no uv was found.\n"
        "Fix: reinstall the viewer with the installer, or run\n"
        f"  uv pip install --python {python} <package>\n"
        "(set BRKRAW_UV to the path of uv if it is installed elsewhere)."
    )


def build_command(
    action: str,
    spec: str,
    *,
    index: str = "pypi",
    prerelease: bool = False,
    python: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> List[str]:
    """Command for action install | update | remove, using a found uv (full path), else pip."""
    if action not in ("install", "update", "remove"):
        raise ValueError(f"unknown action: {action}")
    python = python or sys.executable
    uv = find_uv(which=which)
    use_uv = bool(uv)
    if uv:
        base, pre, py = [uv, "pip"], ["--prerelease", "allow"], ["--python", python]
    else:
        base, pre, py = [python, "-m", "pip"], ["--pre"], []
    if action == "remove":
        return [*base, "uninstall", *py, spec] if use_uv else [*base, "uninstall", "-y", spec]
    cmd = [*base, "install", *py]
    if action == "update":
        cmd.append("--upgrade")
    if index == "testpypi":
        cmd.extend(TESTPYPI_ARGS)
    if prerelease:
        cmd.extend(pre)
    cmd.append(spec)
    return cmd


def format_command(cmd: Sequence[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)


def subprocess_runner(cmd: Sequence[str], emit: Callable[[str], None]) -> int:
    proc = subprocess.Popen(list(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        emit(line.rstrip("\n"))
    return proc.wait()


def status_message(
    action: str, name: str, returncode: int, output: Sequence[str], *, viewer_extension: bool = False
) -> str:
    if returncode != 0:
        tail = "\n".join(list(output)[-8:])
        return f"{action.capitalize()} of {name} failed (exit {returncode}).\n{tail}".rstrip()
    done = {"install": "Installed", "update": "Updated", "remove": "Removed"}[action]
    return f"{done} {name}."


RESTART_NOTE = "Restart the viewer to use the updated or removed extension."


def _norm(name: str) -> str:
    return name.replace("_", "-").replace(".", "-").lower()


def is_extension_loaded(spec: str, dists: Optional[Iterable[Any]] = None) -> bool:
    """True when a viewer-extension module of distribution ``spec`` is already imported here."""
    want = _norm(spec)
    for dist in (metadata.distributions() if dists is None else dists):
        try:
            name = str(dist.metadata["Name"] or "")
        except Exception:
            continue
        if _norm(name) != want:
            continue
        for ep in dist.entry_points or []:
            if ep.group != "brkraw.viewer.hook":
                continue
            module = str(getattr(ep, "value", "") or "").split(":")[0].strip()
            if module and module in sys.modules:
                return True
    return False


def run_in_thread(
    cmd: Sequence[str],
    on_line: Callable[[str], None],
    on_done: Callable[[int, List[str]], None],
    runner: Runner = subprocess_runner,
) -> threading.Thread:
    """Run cmd in a worker thread; callbacks run in that thread (the UI marshals to Tk)."""
    lines: List[str] = []

    def _emit(line: str) -> None:
        lines.append(line)
        on_line(line)

    def _work() -> None:
        try:
            code = runner(cmd, _emit)
        except Exception as exc:  # noqa: BLE001
            _emit(str(exc))
            code = 1
        on_done(code, lines)

    thread = threading.Thread(target=_work, daemon=True)
    thread.start()
    return thread


def run_action(
    cmd: Sequence[str],
    confirm: Callable[[str], bool],
    on_line: Callable[[str], None],
    on_done: Callable[[int, List[str]], None],
    runner: Runner = subprocess_runner,
) -> Optional[threading.Thread]:
    """Ask confirm(exact command text); run only when it returns True."""
    if not confirm(format_command(cmd)):
        return None
    return run_in_thread(cmd, on_line, on_done, runner)
