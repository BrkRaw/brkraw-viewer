"""The viewer's debug log: ``brkraw viewer --debug`` or ``BRKRAW_VIEWER_DEBUG=1`` (off by default).

On, the DEBUG lines of the viewer loggers go to the terminal and to a rotating file
``<brkraw config folder>/viewer/logs/viewer-debug.log``. ``event`` writes one line per decision about what is
drawn (``widget: what``); it builds no string while the line is disabled. A caller guards with ``on()`` only when
the arguments themselves cost something (a Tk query, a clock read). No image data, paths, subject or study names
go into a line: scan and reco numbers only. The formatter of the terminal and the file enforces it for paths:
an exception given as a log argument is written as its type name, a traceback ends with the type name, and an
absolute path that is not a brkraw, brkraw_viewer, Python library or site-packages source file is written as
``<path>`` (an unquoted one, which may hold spaces, takes the rest of its line). Only the start line names the
log file itself.
"""
from __future__ import annotations

import importlib.util
import logging
import logging.handlers
import os
import platform
import re
import sys
import sysconfig
import traceback
from pathlib import Path
from typing import Any, Optional

ENV_DEBUG = "BRKRAW_VIEWER_DEBUG"
LOGGERS = ("brkraw.viewer", "brkraw_viewer", "brkraw.manager")
LOG_NAME = "viewer-debug.log"
MAX_BYTES = 2 * 1024 * 1024
BACKUPS = 2  # with the current file: at most 3
FORMAT = "%(asctime)s.%(msecs)03d %(levelname).1s %(name)s: %(message)s"

_events = logging.getLogger("brkraw.viewer.event")
_handlers: list = []
_saved: dict = {}
_path: Optional[Path] = None


def on() -> bool:
    """True when ``event`` lines are written (the switch is on, or a test or config enabled DEBUG)."""
    return _events.isEnabledFor(logging.DEBUG)


def event(widget: str, what: str, *args: Any) -> None:
    """One DEBUG line ``widget: what % args``."""
    if _events.isEnabledFor(logging.DEBUG):
        _events.debug("%s: " + what, widget, *args)


def env_enabled() -> bool:
    return os.environ.get(ENV_DEBUG, "").strip() == "1"


_ABSOLUTE = re.compile(
    r"(?<![A-Za-z])[A-Za-z]:[\\/]"  # Windows drive
    r"|(?<![\w\\])\\{2,}(?=[^\s\\])"  # UNC
    r"|(?<![\w.\-/\\])/(?=\S)"  # POSIX (and the part of a URL after its scheme)
    r"|(?<![\w.\-])~[\w.\-]*[\\/]"  # home-relative
)
_BARE_SOURCE = re.compile(r"""[^\s"']*?\.pyw?(?=$|[\s:,;)\]])""")


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).replace("\\", "/")


def _library_roots() -> tuple:
    folders = [sysconfig.get_paths().get(key) for key in ("stdlib", "platstdlib", "purelib", "platlib")]
    folders.append(str(Path(__file__).parents[1]))  # brkraw_viewer
    try:
        spec = importlib.util.find_spec("brkraw")
        folders.extend(spec.submodule_search_locations or ())
    except Exception:
        pass
    return tuple({_norm(folder).rstrip("/") + "/" for folder in folders if folder})


def _is_source(path: str, roots: tuple) -> bool:
    """True for a Python source file of brkraw, brkraw_viewer, the Python library or site-packages."""
    if not path.endswith((".py", ".pyw")):
        return False
    norm = _norm(path)
    return norm.startswith(roots) or "/site-packages/" in norm or "/dist-packages/" in norm


def _hide_in_line(line: str, roots: tuple) -> str:
    out, done, pos = [], 0, 0
    while True:
        match = _ABSOLUTE.search(line, pos)
        if match is None:
            return "".join(out) + line[done:]
        start = match.start()
        quote = line[start - 1] if start and line[start - 1] in "\"'" else ""
        if quote:
            end = line.find(quote, start)
            if end >= 0 and _is_source(line[start:end], roots):
                pos = end + 1
                continue
            end = line.rfind(quote)  # a name may hold the quote character itself: take the last one
            if end < start:
                end = len(line)
        else:
            source = _BARE_SOURCE.match(line, start)
            if source is not None and _is_source(source.group(), roots):
                pos = source.end()
                continue
            end = len(line)
        out.append(line[done:start] + "<path>")
        done = pos = end


def hide_paths(text: str) -> str:
    """``text`` with every absolute path other than a library source file replaced by ``<path>``."""
    if _ABSOLUTE.search(text) is None:
        return text
    roots = _library_roots()
    return "\n".join(_hide_in_line(line, roots) for line in text.split("\n"))


def _type_name(value: Any) -> Any:
    return type(value).__name__ if isinstance(value, BaseException) else value


class _Formatter(logging.Formatter):
    """What the debug log writes: no exception message and no dataset path."""

    def format(self, record: logging.LogRecord) -> str:
        clean = logging.makeLogRecord(record.__dict__)  # other handlers keep the record as it was
        clean.exc_text = None  # another handler may have cached a traceback with its message
        clean.msg = _type_name(clean.msg)
        if isinstance(clean.args, dict):
            clean.args = {key: _type_name(value) for key, value in clean.args.items()}
        elif clean.args:
            clean.args = tuple(_type_name(value) for value in clean.args)
        text = super().format(clean)
        keep = getattr(record, "viewer_keep", None)  # the start line: the log file's own path
        if not keep:
            return hide_paths(text)
        return hide_paths(text.replace(keep, "\0")).replace("\0", keep)

    def formatException(self, ei) -> str:
        frames = "".join(traceback.format_tb(ei[2]))
        return f"Traceback:\n{frames}{getattr(ei[0], '__name__', 'Exception')}"


def enable(
    root: Optional[Path] = None,
    *,
    stream: Any = None,
    max_bytes: int = MAX_BYTES,
    backups: int = BACKUPS,
) -> Optional[Path]:
    """Switch the log on (once) and return the file path; None when only the terminal can be written."""
    global _path
    if _handlers:
        return _path
    _handlers.append(logging.StreamHandler(stream if stream is not None else sys.stderr))
    _path = None
    try:
        from brkraw.core.config import resolve_root

        folder = resolve_root(root) / "viewer" / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        _handlers.append(
            logging.handlers.RotatingFileHandler(
                folder / LOG_NAME, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
            )
        )
        _path = folder / LOG_NAME
    except Exception as exc:
        print(f"brkraw viewer: the debug log file cannot be written ({type(exc).__name__})", file=sys.stderr)
    formatter = _Formatter(FORMAT, "%H:%M:%S")
    for handler in _handlers:
        handler.setFormatter(formatter)
    for name in LOGGERS:
        logger = logging.getLogger(name)
        _saved[name] = (logger.level, logger.propagate)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False  # the root handler brkraw configures would print each line a second time
        for handler in _handlers:
            logger.addHandler(handler)
    return _path


def disable() -> None:
    """Undo ``enable``."""
    global _path
    for name, (level, propagate) in _saved.items():
        logger = logging.getLogger(name)
        for handler in _handlers:
            logger.removeHandler(handler)
        logger.setLevel(level)
        logger.propagate = propagate
    for handler in _handlers:
        handler.close()
    _handlers.clear()
    _saved.clear()
    _path = None


def _version(dist: str) -> str:
    try:
        from importlib.metadata import version

        return version(dist)
    except Exception:
        return "unknown"


def _tk_text(root: Any, *command: str) -> str:
    try:
        return str(root.tk.call(*command))
    except Exception:
        return "unknown"


def start_line(root: Any, path: Optional[Path]) -> None:
    """The first line of a run: versions, font system, screen size and where the file is."""
    if not on():
        return
    fonts = _tk_text(root, "::tk::pkgconfig", "get", "fontsystem")
    if fonts == "unknown":  # Windows and macOS builds have no such key: the windowing system names it
        fonts = _tk_text(root, "tk", "windowingsystem")
    try:
        screen = f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}"
    except Exception:
        screen = "unknown"
    where = str(path) if path is not None else "terminal only"
    _events.debug(
        "%s: viewer=%s brkraw=%s python=%s tk=%s fonts=%s screen=%s log=%s",
        "start",
        _version("brkraw-viewer"),
        _version("brkraw"),
        platform.python_version(),
        _tk_text(root, "info", "patchlevel"),
        fonts,
        screen,
        where,
        extra={"viewer_keep": where},
    )
