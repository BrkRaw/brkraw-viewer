import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import gui_test_parts


class GuiTestPartsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tests").mkdir()
        # 43 files: with 2 parts each part needs three groups.
        self.files = ["tests/test_{:02d}.py".format(n) for n in range(43)]
        for name in self.files + ["tests/conftest.py", "tests/synth.py"]:
            (self.root / name).write_text("")
        self.calls = []

    def run_main(self, part, parts, codes=(), extra=()):
        """Run main with a replaced runner; `codes` are the exit codes by call."""

        def run(command, cwd):
            self.assertEqual(command[:4], [sys.executable, "-m", "pytest", "-q"])
            self.assertEqual(cwd, str(self.root))
            self.calls.append(command[4:])
            index = len(self.calls) - 1
            return codes[index] if index < len(codes) else 0

        out = io.StringIO()
        argv = ["--part", str(part), "--parts", str(parts), *extra]
        with contextlib.redirect_stdout(out):
            code = gui_test_parts.main(argv, root=self.root, run=run)
        return code, out.getvalue()

    def test_parts_hold_every_file_exactly_once(self):
        for parts in (1, 2, 4, 7):
            listed = []
            for part in range(1, parts + 1):
                code, out = self.run_main(part, parts, extra=["--list"])
                self.assertEqual(code, 0)
                self.assertEqual(out.splitlines(), self.files[part - 1 :: parts])
                listed += out.splitlines()
            self.assertEqual(sorted(listed), self.files)
        self.assertEqual(self.calls, [])

    def test_no_group_is_larger_than_eight(self):
        code, _ = self.run_main(1, 2)
        self.assertEqual(code, 0)
        self.assertEqual([len(group) for group in self.calls], [8, 8, 6])
        self.assertEqual(sum(self.calls, []), self.files[0::2])

    def test_failed_group_gives_exit_1_and_later_groups_run(self):
        code, out = self.run_main(1, 2, codes=(0, 1, 0))
        self.assertEqual(code, 1)
        self.assertEqual(len(self.calls), 3)
        self.assertIn("group 2/3 failed (pytest exit code 1)", out)
        self.assertNotIn("group 1/3 failed", out)
        self.assertNotIn("group 3/3 failed", out)

    def test_crashed_group_is_a_failure(self):
        code, _ = self.run_main(1, 2, codes=(-11,))
        self.assertEqual(code, 1)
        self.assertEqual(len(self.calls), 3)

    def test_exit_code_5_counts_as_passed(self):
        code, out = self.run_main(1, 2, codes=(5, 5, 5))
        self.assertEqual(code, 0)
        self.assertNotIn("failed", out)

    def write_seconds(self, seconds):
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "gui_seconds.json").write_text(json.dumps(seconds))

    def listed(self, parts):
        return [self.run_main(part, parts, extra=["--list"])[1].splitlines() for part in range(1, parts + 1)]

    def test_marker_is_handed_to_pytest(self):
        code, _ = self.run_main(1, 2, extra=["-m", "not gui"])
        self.assertEqual(code, 0)
        self.assertEqual([call[:2] for call in self.calls], [["-m", "not gui"]] * 3)
        self.assertEqual(sum((call[2:] for call in self.calls), []), self.files[0::2])

    def test_part_without_a_selected_test_passes_with_a_marker(self):
        code, _ = self.run_main(1, 2, codes=(5, 5, 5), extra=["-m", "gui"])
        self.assertEqual(code, 0)

    def test_parts_are_balanced_by_seconds(self):
        self.write_seconds({self.files[0]: 30.0, self.files[1]: 10.0, self.files[2]: 10.0, "tests/test_gone.py": 99.0})
        parts = self.listed(2)
        # The long file against the two of 10 s; the unlisted ones, at 0.5 s each, fill up.
        self.assertIn(self.files[0], parts[0])
        self.assertIn(self.files[1], parts[1])
        self.assertIn(self.files[2], parts[1])
        self.assertEqual([len(part) for part in parts], [11, 32])
        self.assertEqual(sorted(parts[0] + parts[1]), self.files)
        self.assertEqual(parts, self.listed(2))

    def test_parts_of_this_repository(self):
        root = Path(__file__).resolve().parents[1]
        seconds = gui_test_parts.file_seconds(root)
        self.assertTrue(seconds)
        every = gui_test_parts.test_files(root)
        for parts in (4, 8):
            listed = [gui_test_parts.part_files(every, part, parts, seconds) for part in range(1, parts + 1)]
            self.assertEqual(sorted(sum(listed, [])), every)
            if parts == 4:
                loads = [sum(seconds.get(name, 0.5) for name in part) for part in listed]
                self.assertLessEqual(max(loads), 1.15 * sum(loads) / parts)

    def test_part_out_of_range_is_an_argument_error(self):
        for part, parts in ((0, 4), (5, 4), (1, 0)):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    self.run_main(part, parts)
            self.assertEqual(raised.exception.code, 2)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
