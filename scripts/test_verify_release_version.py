"""Tests of verify_release_version.py and of the versions release_prep.py sets (no network, no git)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_prep as rp  # noqa: E402
import verify_release_version as vrv  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
FILES = ("pyproject.toml", "README.md", "RELEASE_NOTES.md", "CITATION.cff",
         "src/accel/pyproject.toml", "src/accel/Cargo.toml",
         "src/accel/src/lib.rs", "scripts/update_readme_bibtex.py")


class Accel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for rel in FILES:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((REPO / rel).read_text(encoding="utf-8"), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def prepare(self, version):
        _previous, changes, _messages = rp.plan_release(self.root, version, date="2000-01-01")
        for rel, (_old, new) in changes.items():
            (self.root / rel).write_text(new, encoding="utf-8")

    def replace(self, rel, old, new):
        text = (self.root / rel).read_text(encoding="utf-8")
        self.assertIn(old, text)
        (self.root / rel).write_text(text.replace(old, new), encoding="utf-8")

    def test_cargo_version(self):
        for version, want in (("0.6.0b4", "0.6.0-beta.4"), ("1.2.3a1", "1.2.3-alpha.1"),
                              ("1.0.0rc2", "1.0.0-rc.2"), ("0.6.0", "0.6.0")):
            self.assertEqual(vrv.cargo_version(version), want)

    def test_release_prep_sets_the_accel_versions(self):
        for version, cargo in (("9.8.7b4", "9.8.7-beta.4"), ("9.8.7", "9.8.7")):
            self.prepare(version)
            self.assertIsNone(vrv.check(version, self.root))
            self.assertIn(f'\nversion = "{version}"\n', (self.root / "pyproject.toml").read_text())
            self.assertIn(f'version = "{version}"', (self.root / "src/accel/pyproject.toml").read_text())
            self.assertIn(f'm.add("__version__", "{version}")', (self.root / "src/accel/src/lib.rs").read_text())
            cargo_text = (self.root / "src/accel/Cargo.toml").read_text()
            self.assertIn(f'version = "{cargo}"', cargo_text)
            self.assertIn('pyo3 = { version = "0.22"', cargo_text)

    def test_the_name_of_the_separate_engine_package_is_refused(self):
        self.prepare("9.8.7b4")
        self.assertIsNone(vrv.check("9.8.7b4", self.root))
        for old, line in (
            ('  "pillow>=10.0",\n', '  "brkraw-viewer-accel==9.8.7b4; python_version >= \'3.10\'",\n'),
            ('  "pillow>=10.0",\n', "  'BrkRaw_Viewer.Accel',\n"),
            ("accel = []\n", 'accel = ["brkraw-viewer-accel>=0.6"]\n'),
            ('  "pillow>=10.0",\n', '  "brkraw_viewer_accel @ https://example.org/a.whl",\n'),
            ('  "pillow>=10.0",\n', '  """\\\nbrkraw-viewer-accel>=0.6""",\n'),
            ("accel = []\n", "# was: brkraw-viewer-accel\n"),
        ):
            with self.subTest(line=line):
                before = (self.root / "pyproject.toml").read_text(encoding="utf-8")
                self.replace("pyproject.toml", old, old + line if old.startswith(" ") else line)
                self.assertIn("names", vrv.check("9.8.7b4", self.root))
                self.assertEqual(vrv.main(["--tag", "9.8.7b4"], root=self.root), 1)
                with self.assertRaisesRegex(rp.ReleasePrepError, "inside the package"):
                    self.prepare("9.8.7")
                (self.root / "pyproject.toml").write_text(before, encoding="utf-8")

    def test_other_names_are_not_it(self):
        for text in ('"brkraw-viewer"', '"brkraw-viewer[accel]"', "accel = []"):
            self.assertIsNone(vrv.engine_name(text), text)

    def test_each_disagreement_is_refused(self):
        self.prepare("9.8.7b4")
        for rel, old, new in (
            ("src/accel/pyproject.toml", '"9.8.7b4"', '"9.8.7b3"'),
            ("src/accel/Cargo.toml", "9.8.7-beta.4", "9.8.7b4"),
            ("src/accel/src/lib.rs", '"9.8.7b4"', '"9.8.7b3"'),
            ("src/accel/src/lib.rs", '"__version__"', '"__other__"'),
        ):
            self.replace(rel, old, new)
            self.assertIn(rel, vrv.check("9.8.7b4", self.root))
            self.assertEqual(vrv.main(["--tag", "9.8.7b4"], root=self.root), 1)
            self.replace(rel, new, old)
        self.assertEqual(vrv.main(["--tag", "9.8.7b4"], root=self.root), 0)


if __name__ == "__main__":
    unittest.main()
