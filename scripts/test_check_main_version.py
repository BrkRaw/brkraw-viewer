"""Tests for check_main_version.py."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_main_version as cmv  # noqa: E402


class CheckMainVersion(unittest.TestCase):
    def test_final_passes(self):
        self.assertEqual(cmv.main(["--version", "0.5.0"]), 0)

    def test_not_final_fail(self):
        for v in ("0.5.0a1", "0.5.0b2", "0.5.0rc1", "0.5.0.dev1", "0.5.0.post1", "0.5.0+local"):
            with self.subTest(v=v):
                self.assertEqual(cmv.main(["--version", v]), 1)

    def test_reads_pyproject(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "pyproject.toml").write_text('[project]\nversion = "0.5.0b1"\n', encoding="utf-8")
            self.assertEqual(cmv.main([], root=Path(d)), 1)
            Path(d, "pyproject.toml").write_text('[project]\nversion = "0.5.0"\n', encoding="utf-8")
            self.assertEqual(cmv.main([], root=Path(d)), 0)


if __name__ == "__main__":
    unittest.main()
