"""Settings form for the Config tab (spec section K).

The module has two parts: pure helpers (field definitions, defaults, value-shape inference,
extension schemas, comment-preserving save) that need no display, and ``SettingsForm``, the Tk form.

Field format (also used by ``settings_schema`` of extensions, hooks and CLI plugins)::

    {"key": "viewer.myext.max_items",   # dotted path in config.yaml
     "type": "int",                      # bool | int | float | str | choice | table
     "description": "...", "default": 10,
     "range": [0, 100],                  # int / float only
     "choices": ["a", "b"],              # choice only
     "columns": ["key", "entry"]}        # table only (optional)

A schema is a list of such mappings; an extension may also give ``{"section": "Name", "fields": [...]}``.
"""

from __future__ import annotations

import copy
import datetime as dt
import io
import logging
import shutil
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from brkraw.core import config as config_core
from brkraw_viewer.app.services.viewer_config import default_viewer_config, yes_or_no
from brkraw_viewer.ui.components.tooltip import Tooltip

logger = logging.getLogger("brkraw.viewer")

# Keys the viewer never read: not listed, and ignored (kept as they are) in a config.yaml that still has them.
REMOVED_KEYS = frozenset({"viewer.cache.enabled", "viewer.cache.max_items"})
UNDOCUMENTED = "Not documented"
OTHER_SECTION = "Other"
SECTIONS: List[str] = [
    "General", "Output", "Viewer > Display", "Viewer > 3D view", "Viewer > Scan list", "Viewer > Cache", "Viewer > Work", "Registry", "Packages",
]
# Longest matching prefix decides the section of a key with no definition.
SECTION_PREFIXES: Dict[str, str] = {
    "editor": "General", "logging": "General", "cache": "General", "config_version": "General",
    "output": "Output",
    "viewer.display": "Viewer > Display", "viewer.hook": "Viewer > Display", "viewer.worker": "Viewer > Display", "viewer.view": "Viewer > Display",
    "viewer.view3d": "Viewer > 3D view",
    "viewer.scan_list": "Viewer > Scan list",
    "viewer.cache": "Viewer > Cache",
    "viewer.work": "Viewer > Work",
    "viewer.registry": "Registry", "registry": "Registry",
}


@dataclass
class Field:
    key: str
    type: str = "str"
    section: str = "General"
    description: str = ""
    default: Any = None
    range: Optional[Tuple[float, float]] = None
    choices: Optional[List[str]] = None
    columns: Optional[List[str]] = None
    documented: bool = True

    @property
    def label(self) -> str:
        return self.key.split(".")[-1]


def _f(key: str, type: str, section: str, description: str, **kw: Any) -> Field:
    return Field(key=key, type=type, section=section, description=description, **kw)


def builtin_fields() -> List[Field]:
    """Field definitions of the viewer; defaults are filled from the config defaults."""
    return [
        _f("editor", "str", "General", "Editor command used by brkraw config/addon edit (empty: $VISUAL / $EDITOR)."),
        _f("logging.level", "choice", "General", "Log level.", choices=["DEBUG", "INFO", "WARNING", "ERROR"]),
        _f("logging.print_width", "int", "General", "Width of printed tables.", range=(40, 400)),
        _f("cache.warn_size_gb", "float", "General", "Warn before a command when the cache is larger than this (GB; 0 = off).", range=(0, 100000)),
        _f("output.layout_entries", "table", "Output", "How NIfTI file names are built: one row per name part.", columns=["key", "entry", "hide"]),
        _f("output.layout_template", "str", "Output", "Layout template; empty uses layout_entries."),
        _f("output.slicepack_suffix", "str", "Output", "Suffix for slice packs; {index} is the pack number."),
        _f("output.float_decimals", "int", "Output", "Decimals of floats in sidecars.", range=(0, 12)),
        _f("viewer.worker.popup", "bool", "Viewer > Display", "Show the worker log window when a background task starts."),
        _f("viewer.hook.auto_apply", "bool", "Viewer > Display", "Turn the hook's Apply on when a scan with a converter hook is opened (off: turn it on per scan)."),
        _f("viewer.view.flatten_frame_groups", "bool", "Viewer > Display", "Scans with several frame axes (5 or more dimensions): one frame slider over all frames in the order of brkraw convert -F (off: one slider per frame group)."),
        _f("viewer.view3d.step", "float", "Viewer > 3D view", "Ray step of the 3D view in voxels (smaller is finer and slower).", range=(0.25, 8), default=1.0),
        _f("viewer.view3d.ambient", "float", "Viewer > 3D view", "Ambient light share of the shaded 3D surfaces (0 to 1).", range=(0, 1), default=0.35),
        _f("viewer.view3d.background", "choice", "Viewer > 3D view", "Background color of the 3D view while the Control box is on Black (White there wins).", choices=["black", "gray", "white"], default="black"),
        _f("viewer.cache.memory_limit_mb", "str", "Viewer > Cache", "Ask before a load larger than this (MB; \"auto\" = 16 % of memory; 0 = never ask)."),
        _f("viewer.cache.hook_memory_percent", "int", "Viewer > Cache", "Ask when a hook's peak passes this percent of memory (0 = off).", range=(0, 100)),
        _f("viewer.work.keep", "bool", "Viewer > Work", "Keep ROIs, labels and layers of each study and put them back when it is opened again"),
        _f("viewer.registry.path", "str", "Registry", "Registry file (relative to the config folder)."),
        _f("viewer.registry.columns", "table", "Registry", "Registry columns.", columns=["key", "title", "width"]),
    ]


def default_values() -> Dict[str, Any]:
    """brkraw core defaults with the viewer's own defaults under ``viewer``."""
    data = copy.deepcopy(config_core.default_config())
    viewer = data.setdefault("viewer", {})
    if not isinstance(viewer, dict):
        viewer = data["viewer"] = {}
    for k, v in default_viewer_config().items():
        cur = viewer.get(k)
        if isinstance(cur, dict) and isinstance(v, dict):
            merged = copy.deepcopy(v)
            merged.update(cur)
            viewer[k] = merged
        else:
            viewer.setdefault(k, copy.deepcopy(v))
    for key in REMOVED_KEYS:  # brkraw's own defaults may still carry them
        _remove(data, key)
    return data


def get_path(data: Any, key: str, missing: Any = None) -> Any:
    cur = data
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return missing
        cur = cur[part]
    return cur


def set_path(data: Dict[str, Any], key: str, value: Any) -> None:
    cur = data
    parts = key.split(".")
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def section_for(key: str) -> str:
    best, best_len = OTHER_SECTION, -1
    for prefix, sec in SECTION_PREFIXES.items():
        if (key == prefix or key.startswith(prefix + ".")) and len(prefix) > best_len:
            best, best_len = sec, len(prefix)
    return best


def infer_type(value: Any) -> str:
    """Field type by value shape: bool, int, float, str, table (list of same-shape mappings), group, list."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, dict):
        return "group"
    if isinstance(value, list):
        if value and all(isinstance(v, dict) for v in value):
            first = list(value[0].keys())
            if all(list(v.keys()) == first for v in value):
                return "table"
        return "list"
    return "str"


def fields_from_schema(schema: Any, section: str = OTHER_SECTION) -> List[Field]:
    """Parse a ``settings_schema`` (list of field mappings, or ``{"section", "fields"}``)."""
    if isinstance(schema, dict) and "fields" in schema:
        section = str(schema.get("section") or section)
        schema = schema["fields"]
    out: List[Field] = []
    if not isinstance(schema, (list, tuple)):
        return out
    for raw in schema:
        if not isinstance(raw, dict) or not isinstance(raw.get("key"), str) or not raw["key"]:
            continue
        rng = raw.get("range")
        out.append(Field(
            key=raw["key"],
            type=str(raw.get("type") or "str"),
            section=str(raw.get("section") or section),
            description=str(raw.get("description") or ""),
            default=raw.get("default"),
            range=(float(rng[0]), float(rng[1])) if isinstance(rng, (list, tuple)) and len(rng) == 2 else None,
            choices=[str(c) for c in raw["choices"]] if isinstance(raw.get("choices"), (list, tuple)) else None,
            columns=[str(c) for c in raw["columns"]] if isinstance(raw.get("columns"), (list, tuple)) else None,
        ))
    return out


def collect_schema_fields(objects: Iterable[Any]) -> List[Field]:
    """Fields declared by extensions, converter hooks or CLI plugins through ``settings_schema``.

    Each object may carry ``settings_schema`` as a list or a callable returning one. The section is the
    object's ``name`` (or ``tab_title``) unless the schema names one.
    """
    out: List[Field] = []
    for obj in objects:
        schema = getattr(obj, "settings_schema", None)
        if callable(schema):
            try:
                schema = schema()
            except Exception as exc:
                logger.warning("settings_schema failed: %s", exc)
                continue
        if not schema:
            continue
        name = str(getattr(obj, "name", None) or getattr(obj, "tab_title", None) or OTHER_SECTION)
        out.extend(fields_from_schema(schema, name))
    return out


def discover_schema_fields() -> List[Field]:
    """Schema fields of the installed viewer extensions (entry points); never raises."""
    try:
        from brkraw_viewer.app.services.hooks import load_viewer_hooks
        return collect_schema_fields(load_viewer_hooks())
    except Exception as exc:
        logger.warning("Could not collect extension settings: %s", exc)
        return []


def undocumented_fields(values: Dict[str, Any], known: Iterable[str]) -> List[Field]:
    """Fields for keys of ``values`` with no definition, typed by value shape."""
    known_set = set(known)
    out: List[Field] = []

    def walk(prefix: str, node: Dict[str, Any]) -> None:
        for k, v in node.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if key in known_set or key in REMOVED_KEYS:
                continue
            kind = infer_type(v)
            if kind == "group":
                if any(kk == key or kk.startswith(key + ".") for kk in known_set):
                    walk(key, v)
                elif not v:
                    out.append(Field(key, "group", section_for(key), UNDOCUMENTED, v, documented=False))
                else:
                    walk(key, v)
                continue
            if key == "config_version":
                continue
            cols = list(v[0].keys()) if kind == "table" else None
            out.append(Field(key, kind, section_for(key), UNDOCUMENTED, None, columns=cols, documented=False))

    walk("", values)
    return out


def build_fields(values: Dict[str, Any], extra: Sequence[Field] = ()) -> List[Field]:
    """All fields: built-in definitions, extension fields, then undocumented keys; defaults filled."""
    defaults = default_values()
    fields = builtin_fields() + list(extra)
    for fld in fields:
        if fld.default is None:
            fld.default = copy.deepcopy(get_path(defaults, fld.key))
    merged = copy.deepcopy(defaults)
    for fld in fields:
        v = get_path(values, fld.key, None)
        if v is not None:
            set_path(merged, fld.key, v)
    fields.extend(undocumented_fields(_overlay(defaults, values), (f.key for f in fields)))
    for fld in fields:
        if not fld.documented and fld.default is None:
            fld.default = copy.deepcopy(get_path(defaults, fld.key))
    return fields


def _overlay(base: Dict[str, Any], top: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in top.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _overlay(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def sections_of(fields: Sequence[Field]) -> List[str]:
    """Section list: the fixed sections, then extension sections, then Other when used."""
    used = {f.section for f in fields}
    extra = sorted(s for s in used if s not in SECTIONS and s != OTHER_SECTION)
    out = list(SECTIONS) + extra
    if OTHER_SECTION in used:
        out.append(OTHER_SECTION)
    return out


def is_modified(value: Any, default: Any) -> bool:
    if value in ("", None) and default in ("", None):
        return False
    return value != default


def search_fields(fields: Sequence[Field], text: str) -> List[Field]:
    q = text.strip().lower()
    if not q:
        return list(fields)
    return [f for f in fields if q in f.key.lower() or q in f.description.lower()]


# ---- YAML (comment preserving) ------------------------------------------------------------------

def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 120
    y.preserve_quotes = True
    return y


def parse_yaml(text: str) -> Any:
    """Load YAML text; raises ``ValueError("line N: ...")`` with the error line, or when not a mapping."""
    try:
        data = _yaml().load(text)
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = f"line {mark.line + 1}: " if mark is not None else ""
        problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        raise ValueError(f"{line}{problem}") from None
    if data is None:
        return _yaml().load("{}")
    if not isinstance(data, dict):
        raise ValueError("line 1: config.yaml must hold a mapping at the top level")
    return data


def dump_yaml(doc: Any) -> str:
    buf = io.StringIO()
    _yaml().dump(doc, buf)
    return buf.getvalue()


def to_plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    return value


def _assign(doc: Any, key: str, value: Any) -> None:
    cur = doc
    parts = key.split(".")
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def _remove(doc: Any, key: str) -> None:
    cur = doc
    parts = key.split(".")
    for part in parts[:-1]:
        cur = cur.get(part) if isinstance(cur, dict) else None
        if not isinstance(cur, dict):
            return
    cur.pop(parts[-1], None)


def apply_edits(text: str, edits: Dict[str, Any], removals: Iterable[str] = ()) -> str:
    """Return ``text`` with ``edits`` set and ``removals`` deleted; comments and unknown keys are kept."""
    doc = parse_yaml(text)
    for key, value in edits.items():
        _assign(doc, key, value)
    for key in removals:
        _remove(doc, key)
    return dump_yaml(doc)


def coerce(fld: Field, raw: Any) -> Any:
    """Convert the text of an entry to the field's type; raises ValueError."""
    if fld.type == "bool":
        return bool(raw)
    if fld.type in ("int", "float"):
        text = str(raw).strip()
        num = int(float(text)) if fld.type == "int" else float(text)
        if fld.range is not None and not (fld.range[0] <= num <= fld.range[1]):
            raise ValueError(f"{fld.key}: {num} is outside {fld.range[0]:g}..{fld.range[1]:g}")
        return num
    if fld.type == "str":
        text = str(raw)
        if fld.default is None and text == "":
            return None
        return text
    return raw


def backup_file(path: Path) -> Path:
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = Path(f"{path}.bak-{ts}")
    shutil.copy2(path, dst)
    return dst


# ---- the form -----------------------------------------------------------------------------------

class _Row:
    """One field row: widget, variable, modified marker and reset button."""

    def __init__(self, fld: Field, var: Optional[tk.Variable], widgets: List[tk.Widget]) -> None:
        self.fld = fld
        self.var = var
        self.widgets = widgets
        self.marker: Optional[ttk.Label] = None
        self.table: Optional[ttk.Treeview] = None
        self.rows: List[Dict[str, Any]] = []


class SettingsForm(ttk.Frame):
    """Search box, section list and typed fields; Save, Backup, Reset and Edit as YAML."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        callbacks: Any = None,
        extra_fields: Optional[Sequence[Field]] = None,
        output_preview: Optional[Callable[[List[Dict[str, Any]]], str]] = None,
        open_manager: Optional[Callable[[tk.Misc], Any]] = None,
    ) -> None:
        super().__init__(parent)
        self._cb = callbacks
        self._extra = list(extra_fields) if extra_fields is not None else discover_schema_fields()
        self._preview_fn = output_preview or getattr(callbacks, "output_preview", None) or getattr(callbacks, "on_output_preview", None)
        self._open_manager = open_manager
        self._rows: Dict[str, _Row] = {}
        self._fields: List[Field] = []
        self._values: Dict[str, Any] = {}
        self._section = "General"
        self._path_var = tk.StringVar(master=self, value="")
        self._search_var = tk.StringVar(master=self, value="")
        self._preview_var = tk.StringVar(master=self, value="")
        self._status_var = tk.StringVar(master=self, value="")
        self._build()
        self.reload()

    # -- construction
    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        bar = ttk.Frame(self, padding=(6, 6))
        bar.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Button(bar, text="Save", command=self.save).pack(side=tk.LEFT)
        ttk.Button(bar, text="Backup", command=self.backup).pack(side=tk.LEFT, padx=(6, 0))
        self._reset_btn = ttk.Menubutton(bar, text="Reset")
        rmenu = tk.Menu(self._reset_btn, tearoff=False)
        rmenu.add_command(label="All", command=self.reset_all)
        rmenu.add_command(label="This section", command=self.reset_section)
        self._reset_btn.configure(menu=rmenu)
        self._reset_btn.pack(side=tk.LEFT, padx=(6, 0))
        self._more_btn = ttk.Menubutton(bar, text="...")
        mmenu = tk.Menu(self._more_btn, tearoff=False)
        mmenu.add_command(label="Edit as YAML...", command=self.edit_as_yaml)
        self._more_btn.configure(menu=mmenu)
        self._more_btn.pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(bar, text="Search").pack(side=tk.LEFT, padx=(12, 2))
        entry = ttk.Entry(bar, textvariable=self._search_var, width=24)
        entry.pack(side=tk.LEFT)
        self._search_var.trace_add("write", lambda *_: self._render())
        ttk.Label(bar, textvariable=self._path_var).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Label(bar, textvariable=self._status_var, foreground="#a00").pack(side=tk.LEFT, padx=(12, 0))

        self._section_list = tk.Listbox(self, exportselection=False, width=22)
        self._section_list.grid(row=1, column=0, sticky="ns", padx=(6, 0), pady=6)
        self._section_list.bind("<<ListboxSelect>>", self._on_section)
        right = ttk.Frame(self)
        right.grid(row=1, column=1, sticky="nsew", padx=6, pady=6)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        self._canvas = tk.Canvas(right, highlightthickness=0)
        sb = ttk.Scrollbar(right, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self._body = ttk.Frame(self._canvas)
        self._body.columnconfigure(1, weight=1)
        self._canvas.create_window((0, 0), window=self._body, anchor="nw")
        self._body.bind("<Configure>", lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")))

    # -- data
    def _config_path(self) -> Path:
        paths = config_core.ensure_initialized(root=None, create_config=True, exist_ok=True)
        return paths.config_file

    def reload(self) -> None:
        try:
            path = self._config_path()
            self._path_var.set(str(path))
            self._values = to_plain(parse_yaml(path.read_text(encoding="utf-8")))
            self._status_var.set("")
        except Exception as exc:
            logger.error("Failed to load config.yaml: %s", exc)
            self._values = {}
            self._status_var.set(f"Failed to load config.yaml: {exc}")
        self._fields = build_fields(self._values, copy.deepcopy(self._extra))
        self._current: Dict[str, Any] = {}
        for fld in self._fields:
            v = get_path(self._values, fld.key, None)
            if fld.type == "bool" and isinstance(v, str):  # "no" is not a true value
                v = yes_or_no(v)
            self._current[fld.key] = copy.deepcopy(fld.default if v is None else v)
        self._section_list.delete(0, tk.END)
        secs = sections_of(self._fields)
        for s in secs:
            self._section_list.insert(tk.END, s)
        if self._section not in secs:
            self._section = secs[0]
        self._section_list.selection_clear(0, tk.END)
        self._section_list.selection_set(secs.index(self._section))
        self._render()

    def field(self, key: str) -> Optional[Field]:
        return next((f for f in self._fields if f.key == key), None)

    def value(self, key: str) -> Any:
        """Current value of ``key`` (from the widget when it is shown)."""
        self._harvest()
        return self._current.get(key)

    def set_value(self, key: str, value: Any) -> None:
        self._harvest()
        self._current[key] = value
        self._render()

    def modified_keys(self) -> List[str]:
        self._harvest()
        return [f.key for f in self._fields if is_modified(self._current.get(f.key), f.default)]

    # -- rendering
    def _on_section(self, _event: object = None) -> None:
        sel = self._section_list.curselection()
        if sel:
            self._harvest()
            self._section = self._section_list.get(sel[0])
            self._render()

    def select_section(self, name: str) -> None:
        secs = sections_of(self._fields)
        if name in secs:
            self._harvest()
            self._section = name
            self._section_list.selection_clear(0, tk.END)
            self._section_list.selection_set(secs.index(name))
            self._render()

    def _harvest(self) -> None:
        for key, row in list(self._rows.items()):
            try:
                self._current[key] = self._read_row(row)
            except ValueError:
                pass

    def _read_row(self, row: _Row) -> Any:
        fld = row.fld
        if fld.type == "table":
            return copy.deepcopy(row.rows)
        if fld.type == "list":
            return list(row.rows)
        if row.var is None:
            return self._current.get(fld.key)
        raw = row.var.get()
        if fld.type == "choice":
            return str(raw)
        return coerce(fld, raw)

    def _clear(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()
        self._rows = {}

    def _render(self) -> None:
        if not hasattr(self, "_current"):
            return
        self._clear()
        query = self._search_var.get()
        if query.strip():
            shown = search_fields(self._fields, query)
        else:
            shown = [f for f in self._fields if f.section == self._section]
        r = 0
        if self._section == "Output" and not query.strip():
            ttk.Label(self._body, textvariable=self._preview_var, foreground="#555").grid(
                row=r, column=0, columnspan=4, sticky="w", pady=(0, 6))
            r += 1
        groups: Dict[str, List[Field]] = {}
        for fld in shown:
            groups.setdefault(self._group_of(fld), []).append(fld)
        for group, flds in groups.items():
            parent: tk.Misc = self._body
            grow = r
            if group:
                parent = self._foldable(group, r)
                grow = 0
                r += 1
            for fld in flds:
                self._add_row(parent, fld, grow)
                grow += 1
            if not group:
                r = grow
        if self._section == "Packages" and not query.strip():
            self._build_packages(r)
        self._update_preview()
        self._update_markers()

    @staticmethod
    def _group_of(fld: Field) -> str:
        parts = fld.key.split(".")
        return ".".join(parts[:-1]) if len(parts) > 2 and not fld.documented else ""

    def _foldable(self, title: str, row: int) -> ttk.Frame:
        outer = ttk.Frame(self._body)
        outer.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        outer.columnconfigure(0, weight=1)
        inner = ttk.Frame(outer, padding=(14, 0, 0, 0))
        inner.columnconfigure(1, weight=1)
        state = {"open": True}

        def toggle() -> None:
            state["open"] = not state["open"]
            btn.configure(text=("v " if state["open"] else "> ") + title)
            if state["open"]:
                inner.grid(row=1, column=0, sticky="ew")
            else:
                inner.grid_remove()

        btn = ttk.Button(outer, text="v " + title, command=toggle, style="Toolbutton")
        btn.grid(row=0, column=0, sticky="w")
        inner.grid(row=1, column=0, sticky="ew")
        return inner

    def _add_row(self, parent: tk.Misc, fld: Field, r: int) -> None:
        cur = self._current.get(fld.key)
        ttk.Label(parent, text=fld.key if self._search_var.get().strip() or not fld.documented else fld.label).grid(
            row=r, column=0, sticky="nw", padx=(0, 8), pady=2)
        var: Optional[tk.Variable] = None
        widgets: List[tk.Widget] = []
        row = _Row(fld, None, widgets)
        if fld.type == "bool":
            var = tk.BooleanVar(master=self, value=bool(cur))
            w: tk.Widget = ttk.Checkbutton(parent, variable=var)
        elif fld.type == "choice":
            var = tk.StringVar(master=self, value="" if cur is None else str(cur))
            w = ttk.Combobox(parent, textvariable=var, values=fld.choices or [], state="readonly", width=20)
        elif fld.type in ("int", "float"):
            var = tk.StringVar(master=self, value="" if cur is None else str(cur))
            lo, hi = fld.range if fld.range else (-1e12, 1e12)
            w = ttk.Spinbox(parent, textvariable=var, from_=lo, to=hi, increment=1 if fld.type == "int" else 0.1, width=14)
        elif fld.type in ("table", "list"):
            w = self._build_table(parent, row, fld, cur)
        elif fld.type == "group":
            var = None
            w = ttk.Label(parent, text="(empty group)")
        else:
            var = tk.StringVar(master=self, value="" if cur is None else str(cur))
            w = ttk.Entry(parent, textvariable=var, width=40)
        row.var = var
        w.grid(row=r, column=1, sticky="ew", pady=2)
        widgets.append(w)
        if var is not None:
            var.trace_add("write", lambda *_: self._on_edit())
        row.marker = ttk.Label(parent, text="", foreground="#b60", width=9)
        row.marker.grid(row=r, column=2, padx=4)
        reset = ttk.Button(parent, text="Reset", width=6, command=lambda k=fld.key: self.reset_field(k))
        reset.grid(row=r, column=3, padx=(0, 2))
        info = ttk.Label(parent, text="(i)", foreground="#06a")
        info.grid(row=r, column=4)
        default_txt = "" if fld.default is None else f"\nDefault: {fld.default}"
        Tooltip(info, f"{fld.description or UNDOCUMENTED}{default_txt}")
        if not fld.documented:
            ttk.Label(parent, text=UNDOCUMENTED, foreground="#888").grid(row=r, column=5, padx=4)
        self._rows[fld.key] = row

    def _build_table(self, parent: tk.Misc, row: _Row, fld: Field, cur: Any) -> tk.Widget:
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        items = copy.deepcopy(cur) if isinstance(cur, list) else []
        row.rows = items
        cols = fld.columns or (list(items[0].keys()) if items and isinstance(items[0], dict) else ["value"])
        tree = ttk.Treeview(frame, columns=cols, show="headings", height=min(max(len(items), 3), 8), selectmode="browse")
        for c in cols:
            tree.heading(c, text=c)
            tree.column(c, width=110)
        tree.grid(row=0, column=0, sticky="ew")
        row.table = tree

        def fill() -> None:
            tree.delete(*tree.get_children())
            for i, it in enumerate(row.rows):
                vals = [it.get(c, "") if isinstance(it, dict) else it for c in cols]
                tree.insert("", tk.END, iid=str(i), values=vals)

        def sel() -> Optional[int]:
            s = tree.selection()
            return int(s[0]) if s else None

        def add() -> None:
            row.rows.append({c: "" for c in cols} if cols != ["value"] else "")
            fill()
            self._on_edit()

        def remove() -> None:
            i = sel()
            if i is not None:
                del row.rows[i]
                fill()
                self._on_edit()

        def move(d: int) -> None:
            i = sel()
            if i is None or not 0 <= i + d < len(row.rows):
                return
            row.rows[i], row.rows[i + d] = row.rows[i + d], row.rows[i]
            fill()
            tree.selection_set(str(i + d))
            self._on_edit()

        def edit(event: Any) -> None:
            iid = tree.identify_row(event.y)
            col = tree.identify_column(event.x)
            if not iid or not col:
                return
            i, c = int(iid), cols[int(col[1:]) - 1]
            it = row.rows[i]
            old = it.get(c, "") if isinstance(it, dict) else it
            new = simpledialog.askstring(fld.key, f"{c}:", initialvalue=str(old), parent=self)
            if new is None:
                return
            val: Any = new
            if isinstance(old, bool):
                val = new.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(old, int):
                try:
                    val = int(new)
                except ValueError:
                    val = new
            if isinstance(it, dict):
                it[c] = val
            else:
                row.rows[i] = val
            fill()
            self._on_edit()

        tree.bind("<Double-1>", edit)
        btns = ttk.Frame(frame)
        btns.grid(row=0, column=1, sticky="n", padx=(4, 0))
        for text, cmd in (("Add", add), ("Remove", remove), ("Up", lambda: move(-1)), ("Down", lambda: move(1))):
            ttk.Button(btns, text=text, width=7, command=cmd).pack(pady=1)
        row._fill = fill  # type: ignore[attr-defined]
        row._add = add  # type: ignore[attr-defined]
        row._remove = remove  # type: ignore[attr-defined]
        row._move = move  # type: ignore[attr-defined]
        fill()
        return frame

    def table_op(self, key: str, op: str, index: Optional[int] = None, *, delta: int = 0) -> None:
        """Edit a table field in code (what the buttons do): ``add``, ``remove`` or ``move``."""
        row = self._rows.get(key)
        if row is None or row.table is None:
            raise KeyError(key)
        if op == "add":
            row._add()  # type: ignore[attr-defined]
        else:
            if index is not None:
                row.table.selection_set(str(index))
            row._remove() if op == "remove" else row._move(delta)  # type: ignore[attr-defined]

    def _build_packages(self, r: int) -> None:
        box = ttk.Frame(self._body)
        box.grid(row=r, column=0, columnspan=4, sticky="w")
        ttk.Label(box, text="CLI plugins installed in this environment.").pack(anchor="w")
        ttk.Button(box, text="Manage packages...", command=self.open_packages).pack(anchor="w", pady=4)

    def open_packages(self) -> Any:
        if self._open_manager is not None:
            return self._open_manager(self)
        from brkraw_viewer.ui.windows.plugin_manager import open_plugin_manager
        return open_plugin_manager(self, on_changed=lambda _a, _m: None, kinds=["cli"])

    # -- state
    def _on_edit(self) -> None:
        self._harvest()
        self._update_markers()
        self._update_preview()

    def _update_markers(self) -> None:
        for key, row in self._rows.items():
            fld = row.fld
            mod = is_modified(self._current.get(key), fld.default)
            if row.marker is not None:
                row.marker.configure(text="modified" if mod else "")

    def _update_preview(self) -> None:
        if self._section != "Output":
            return
        entries = self._current.get("output.layout_entries")
        text = ""
        if callable(self._preview_fn):
            try:
                text = str(self._preview_fn(copy.deepcopy(entries if isinstance(entries, list) else [])) or "")
            except Exception as exc:
                text = f"(preview failed: {exc})"
        self._preview_var.set(f"File name preview: {text}" if text else "File name preview: open a scan to see it")

    # -- actions
    def reset_field(self, key: str) -> None:
        self._harvest()
        fld = self.field(key)
        if fld is not None:
            self._current[key] = copy.deepcopy(fld.default)
            self._render()

    def reset_section(self) -> None:
        self._harvest()
        for fld in self._fields:
            if fld.section == self._section:
                self._current[fld.key] = copy.deepcopy(fld.default)
        self._render()

    def reset_all(self) -> None:
        for fld in self._fields:
            self._current[fld.key] = copy.deepcopy(fld.default)
        self._render()

    def save(self) -> bool:
        """Write modified values into config.yaml (comments and unknown keys are kept)."""
        try:
            self._harvest()
            for key, row in self._rows.items():
                self._read_row(row)
            path = self._config_path()
            text = path.read_text(encoding="utf-8")
            edits: Dict[str, Any] = {}
            removals: List[str] = []
            for fld in self._fields:
                cur = self._current.get(fld.key)
                existing = get_path(self._values, fld.key, None)
                if is_modified(cur, fld.default):
                    if cur != existing:
                        edits[fld.key] = cur
                elif existing is not None and fld.documented:
                    removals.append(fld.key)
            path.write_text(apply_edits(text, edits, removals), encoding="utf-8")
            logger.info("Saved config.yaml: %s", path)
        except Exception as exc:
            logger.error("Failed to save config.yaml: %s", exc)
            self._status_var.set(f"Save failed: {exc}")
            messagebox.showerror("Save error", f"Failed to save config.yaml:\n{exc}")
            return False
        self.reload()
        return True

    def backup(self) -> Optional[Path]:
        try:
            path = self._config_path()
            dst = backup_file(path)
            logger.info("Backed up config.yaml: %s", dst)
            messagebox.showinfo("Backup", f"Created backup:\n{dst}")
            return dst
        except Exception as exc:
            logger.error("Failed to back up config.yaml: %s", exc)
            messagebox.showerror("Backup error", f"Failed to back up config.yaml:\n{exc}")
            return None

    def edit_as_yaml(self) -> tk.Toplevel:
        """Raw YAML in a separate window; validated before save, the error line is shown."""
        win = tk.Toplevel(self)
        from brkraw_viewer.ui.assets import apply_window_icon
        apply_window_icon(win)
        win.title("Edit config.yaml")
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        text = tk.Text(win, wrap="none", width=100, height=30)
        text.grid(row=0, column=0, sticky="nsew")
        err = tk.StringVar(master=win, value="")
        ttk.Label(win, textvariable=err, foreground="#a00").grid(row=1, column=0, sticky="w")
        try:
            text.insert("1.0", self._config_path().read_text(encoding="utf-8"))
        except Exception as exc:
            err.set(f"Failed to load: {exc}")

        def save_yaml() -> bool:
            content = text.get("1.0", "end-1c")
            try:
                parse_yaml(content)
            except ValueError as exc:
                err.set(str(exc))
                m = str(exc)
                if m.startswith("line "):
                    try:
                        n = int(m.split(":")[0].split()[1])
                        text.tag_remove("err", "1.0", tk.END)
                        text.tag_add("err", f"{n}.0", f"{n}.end")
                        text.tag_configure("err", background="#fcc")
                    except ValueError:
                        pass
                return False
            self._config_path().write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")
            self.reload()
            win.destroy()
            return True

        ttk.Button(win, text="Save", command=save_yaml).grid(row=2, column=0, sticky="e", padx=6, pady=6)
        win._yaml_text = text  # type: ignore[attr-defined]
        win._yaml_error = err  # type: ignore[attr-defined]
        win._yaml_save = save_yaml  # type: ignore[attr-defined]
        return win
