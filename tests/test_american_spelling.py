"""American spelling in the program and its tests (WI-0734), and files saved by earlier versions load."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# the folders and files that are checked
CHECKED = ("src", "tests", "docs", "scripts", "tools", "README.md")
TEXT_SUFFIXES = {".py", ".rs", ".toml", ".md", ".json", ".yaml", ".yml", ".txt", ".cfg", ".sh"}
SKIPPED_FOLDERS = {"__pycache__", "target"}

_ISE = ("normal|organ|initial|optim|visual|recogn|summar|general|minim|maxim|serial|synchron|"
        "util|custom|categor|random|"
        "penal|standard|token|real|final|vector|parametr|local|emphas|character|sanit|raster|quant")
BRITISH = re.compile(
    "colour|grey|centre|behaviour|neighbour|favourit|honour|labell|modell(ed|ing)|catalogue|licence|artefact|"
    r"analys(e|ed|er|ing)(?![a-z])|towards|afterwards|"
    rf"({_ISE})is(e|ed|es|er|ers|ing|ation|ations)(?![a-z])",
    re.IGNORECASE,
)
# path -> the exact text allowed there: the key of extension API 1.2, still read by plots.show
ALLOWED = {
    "src/brkraw_viewer/app/controller/viewer_api.py": '"colour"',
    "tests/test_viewer_api_plots.py": '"colour"',
    "docs/dev/viewer-api.md": '"colour"',
}
THIS = "tests/test_american_spelling.py"  # holds the list itself


def _files(root: Path):
    for top in CHECKED:
        start = root / top
        for path in [start] if start.is_file() else sorted(start.rglob("*")):
            parts = path.relative_to(root).parts
            if path.is_file() and not any(p in SKIPPED_FOLDERS or p.endswith(".egg-info") for p in parts):
                if path.suffix not in (".pyc", ".so", ".pyd"):
                    yield path


def british_spellings(root: Path) -> list:
    """``file:line: word`` for each British spelling in the checked folders (line 0: in the file name)."""
    found = []
    for path in _files(root):
        name = path.relative_to(root).as_posix()
        if name == THIS:
            continue
        found += [f"{name}:0: {m.group(0)}" for m in BRITISH.finditer(name)]
        if path.suffix not in TEXT_SUFFIXES:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if name in ALLOWED:
                line = line.replace(ALLOWED[name], "")
            found += [f"{name}:{number}: {m.group(0)}" for m in BRITISH.finditer(line)]
    return found


def test_no_british_spelling():
    found = british_spellings(ROOT)
    assert not found, "British spelling:\n" + "\n".join(found)


def test_a_planted_word_is_found(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n# the Colour of it\n", encoding="utf-8")
    (tmp_path / "tests" / "test_grey.py").write_text("def normalise_it():\n    pass\n", encoding="utf-8")
    assert british_spellings(tmp_path) == [
        "src/a.py:2: Colour", "tests/test_grey.py:0: grey", "tests/test_grey.py:1: normalise"]


# ---- V3: no key or value saved by 0.5.0 to 0.6.0b4 held a British word; files of those forms load ----

@pytest.fixture
def config(monkeypatch, tmp_path):
    from brkraw_viewer.core import colormaps

    root = tmp_path / "config"
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(root))
    colormaps.set_saved({})
    yield root
    colormaps.set_saved({})


def _put(path: Path, doc: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_saved_files_of_earlier_versions_load(config):
    from brkraw_viewer.app.services import colormap_store, look_store, viewer_config
    from brkraw_viewer.core import colormaps, labeltable

    maps = config / "viewer" / "colormaps"
    _put(maps / "ramp.json", {"version": 1, "stops": [[0.0, "#000000"], [1.0, "#ff0000"]], "low": "map",
                              "steps": None})
    _put(maps / "atlas.json", {"version": 1, "kind": "labels", "n": 2, "seed": 1,
                               "colors": ["#ff0000", "#00ff00"]})
    _put(maps / "act.pair.json", {"version": 1, "positive": "ramp", "negative": "ramp"})
    assert colormap_store.load_saved_maps() == ["atlas", "ramp"]
    assert colormaps.is_labels("atlas")

    look = {"crosshair": {"show": True, "style": {"color": [1, 2, 3], "width": 2, "style": "dashed", "gap": True}},
            "colorbar": True, "background": "white", "display": {"base": {"cmap": "ramp", "chosen": True}}}
    path = _put(look_store.preset_path("old"), {"version": 1, "look": look})
    got = look_store.read_look(path)
    assert got["colorbar"] is True and got["display"]["base"]["cmap"] == "ramp"
    assert got["crosshair"]["style"]["color"] == [1, 2, 3]

    _put(config / "label.labels.json", {"1": {"name": "wm", "rgb": [1, 2, 3]}})
    assert labeltable.read_sidecar(config / "label.nii.gz") == {1: {"name": "wm", "rgb": (1, 2, 3)}}

    (config / "config.yaml").write_text("viewer:\n  view3d:\n    background: gray\n", encoding="utf-8")
    assert viewer_config.load_viewer_config(config)["view3d"]["background"] == "gray"
