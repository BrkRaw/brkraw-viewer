"""The arguments release_pr.py gives release_prep.py are ones it accepts (no network, no git)."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import release_pr  # noqa: E402
import release_prep  # noqa: E402


class ReleasePrepCall(unittest.TestCase):
    def arguments(self, dry_run):
        done = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with mock.patch.object(release_pr, "run_cmd", return_value=done) as run_cmd:
            release_pr.run_release_prep("9.8.7b4", dry_run=dry_run)
        command = run_cmd.call_args[0][0]
        self.assertEqual(command[1], str(release_pr.RELEASE_PREP_SCRIPT))
        return command[2:]

    def test_release_prep_accepts_the_arguments(self):
        for dry_run in (False, True):
            args = self.arguments(dry_run)
            self.assertIn("--skip-contributors", args)
            self.assertEqual("--dry-run" in args, dry_run)
            # A refused argument makes argparse exit; a dry run writes nothing.
            args = args if dry_run else args + ["--dry-run"]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(release_prep.main(args), 0)
            self.assertIn("-> 9.8.7b4", out.getvalue())


if __name__ == "__main__":
    unittest.main()
