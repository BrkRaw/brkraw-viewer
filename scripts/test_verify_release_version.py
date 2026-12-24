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
            pyproject = (self.root / "pyproject.toml").read_text()
            self.assertIn(f'"brkraw-viewer-accel=={version}; implementation_name', pyproject)
            self.assertIn(f'"brkraw-viewer-accel=={version}"', pyproject)
            self.assertIn(f'version = "{version}"', (self.root / "src/accel/pyproject.toml").read_text())
            self.assertIn(f'm.add("__version__", "{version}")', (self.root / "src/accel/src/lib.rs").read_text())
            cargo_text = (self.root / "src/accel/Cargo.toml").read_text()
            self.assertIn(f'version = "{cargo}"', cargo_text)
            self.assertIn('pyo3 = { version = "0.22"', cargo_text)

    def test_a_wrong_or_missing_pin_is_named(self):
        self.prepare("9.8.7b4")
        dependency, extra = "[project].dependencies", "[accel] extra"
        for old, new, named, other in (
            ('accel==9.8.7b4;', 'accel==9.8.7b3;', dependency, extra),
            ('accel==9.8.7b4"', 'accel==9.8.7b3"', extra, dependency),
            ('"brkraw-viewer-accel==9.8.7b4;', '"other==9.8.7b4;', dependency, extra),
            ('"brkraw-viewer-accel==9.8.7b4"', '"other==9.8.7b4"', extra, dependency),
        ):
            self.replace("pyproject.toml", old, new)
            reason = vrv.check("9.8.7b4", self.root)
            self.assertIn(named, reason)
            self.assertNotIn(other, reason)
            self.replace("pyproject.toml", new, old)
        self.assertIsNone(vrv.check("9.8.7b4", self.root))

    def test_release_prep_refuses_a_missing_pin(self):
        text = (self.root / "pyproject.toml").read_text(encoding="utf-8")
        start = text.index('  "brkraw-viewer-accel==')
        end = text.index("\n", start) + 1
        (self.root / "pyproject.toml").write_text(text[:start] + text[end:], encoding="utf-8")
        with self.assertRaisesRegex(rp.ReleasePrepError, "dependencies"):
            self.prepare("9.8.7b4")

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
