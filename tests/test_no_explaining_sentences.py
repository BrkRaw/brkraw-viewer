"""Check fixed Tk label text throughout the viewer without starting Tk."""

import ast
import re
from pathlib import Path


UI = Path(__file__).resolve().parents[1] / "src" / "brkraw_viewer" / "ui"

ALLOWED = {
    # Label and ROI plot legends give the value and units of the shaded band.
    "Shaded band: mean +/- 1 SEM (SD / sqrt(n finite voxels))",
    # The plugin manager reports why the version check failed.
    "Newest versions: not checked (no answer from the network)",
}

# These former explanations can pass both general rules but still fail the test.
REFUSED = {
    "exact": {
        # The Settings button tooltip already explains which CLI plugins it manages.
        "CLI plugins installed in this environment.",
        # The label colors and drawing tools have their own tooltips.
        "each label takes one color, in index order",
        "Press again or Esc to leave",
    },
    # Convert appended this instruction to a variable hook name.
    "substring": "set in the top bar",
}


def _label_values(call):
    name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
    if name in {"Label", "Labelframe", "LabelFrame", "configure", "config"}:
        yield from (kw.value for kw in call.keywords if kw.arg == "text")
    elif name == "StringVar":
        yield from (kw.value for kw in call.keywords if kw.arg == "value")
        yield from call.args[1:2]
    elif name == "set" and len(call.args) == 1:
        yield call.args[0]


def _fixed_texts(node, assignments):
    """Follow named strings, conditional updates and lists of lines joined into a label."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.Name):
        for value in assignments.get(node.id, ()):
            yield from _fixed_texts(value, {})
    elif isinstance(node, ast.IfExp):
        yield from _fixed_texts(node.body, assignments)
        yield from _fixed_texts(node.orelse, assignments)
    elif isinstance(node, (ast.List, ast.Tuple, ast.BoolOp, ast.JoinedStr)):
        for part in ast.iter_child_nodes(node):
            yield from _fixed_texts(part, assignments)
    elif isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "join" and node.args:
        yield from _fixed_texts(node.args[0], assignments)


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _scope_nodes(scope):
    """Leave nested functions for their own pass."""
    for node in ast.iter_child_nodes(scope):
        yield node
        if not isinstance(node, _FUNCTIONS):
            yield from _scope_nodes(node)


def _labels(tree, module_assignments=None):
    """Resolve label names in the current function first, then at module level."""
    assignments = {}
    if module_assignments is not None:
        for arg in ast.iter_child_nodes(tree.args):
            if isinstance(arg, ast.arg):
                assignments[arg.arg] = []

    nodes = list(_scope_nodes(tree))
    for node in nodes:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.setdefault(target.id, []).append(node.value)

    if module_assignments is None:
        module_assignments = assignments
    else:
        assignments = {**module_assignments, **assignments}

    for node in nodes:
        if isinstance(node, _FUNCTIONS):
            yield from _labels(node, module_assignments)
        elif isinstance(node, ast.Call):
            for value in _label_values(node):
                for text in _fixed_texts(value, assignments):
                    yield node.lineno, text


def test_label_names_are_scoped_to_the_containing_function():
    tree = ast.parse("""
text = "Module label"

def set_status(text):
    status.set(text)

def confirm_large_load():
    text = "Loading keeps the data in memory. Load it anyway?"
    messagebox.askyesno("Large data", text)

def show_local():
    text = "Local label"
    Label(text=text)

def show_default():
    Label(text=text)
""")
    assert [text for _, text in _labels(tree)] == ["Local label", "Module label"]


def test_no_explaining_sentences():
    failures = []
    paths = sorted(UI.rglob("*.py"))
    assert paths, UI
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for line, text in _labels(tree):
            if text in ALLOWED:
                continue
            if (
                text in REFUSED["exact"]
                or REFUSED["substring"] in text
                or len(text) > 45
                or re.search(r"[.!?]\s+\S", text)
            ):
                failures.append(f"{path.relative_to(UI)}:{line}: {text!r}")
    assert not failures, "\n" + "\n".join(failures)
