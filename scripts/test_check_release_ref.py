"""Tests for check_release_ref.py using a temporary git repository (no network)."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_release_ref as crr  # noqa: E402


def run(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        run(self.d, "init", "-q", "-b", "main")
        run(self.d, "config", "user.email", "t@example.com")
        run(self.d, "config", "user.name", "t")
        run(self.d, "config", "commit.gpgsign", "false")
        self.commit("base")
        run(self.d, "update-ref", "refs/remotes/origin/main", "HEAD")
        self._cwd = os.getcwd()
        os.chdir(self.d)

    def tearDown(self):
        os.chdir(self._cwd)
        self.tmp.cleanup()

    def commit(self, msg):
        run(self.d, "commit", "-q", "--allow-empty", "-m", msg)
        return run(self.d, "rev-parse", "HEAD")

    def branch(self, name):
        run(self.d, "checkout", "-q", "-b", name)

    def publish_branch(self, name):
        run(self.d, "update-ref", f"refs/remotes/origin/{name}", "HEAD")

    def check(self, tag, **kw):
        return crr.check(tag, "origin/main", True, **kw)


class CheckReleaseRef(Base):
    def test_prerelease_on_release_branch_only(self):
        self.branch("release/0.5.0")
        self.commit("pre")
        run(self.d, "tag", "0.5.0b2")
        self.publish_branch("release/0.5.0")
        self.assertIn("origin/release/0.5.0", self.check("0.5.0b2"))

    def test_final_on_release_branch_with_prerelease(self):
        self.branch("release/0.5.0")
        self.commit("pre")
        run(self.d, "tag", "0.5.0b1")
        self.commit("final")
        run(self.d, "tag", "0.5.0")
        self.publish_branch("release/0.5.0")
        self.assertIn("accepted", self.check("0.5.0"))

    def test_neither_ref_names_both(self):
        self.branch("other")
        self.commit("x")
        run(self.d, "tag", "0.5.0b1")
        self.publish_branch("release/0.5.0")
        run(self.d, "checkout", "-q", "main")
        run(self.d, "branch", "-q", "-D", "other")
        # release branch ref points elsewhere: move it back to main's commit
        run(self.d, "update-ref", "refs/remotes/origin/release/0.5.0", "main")
        with self.assertRaises(SystemExit) as cm:
            self.check("0.5.0b1")
        self.assertIn("origin/release/0.5.0", str(cm.exception))

    def test_wrong_release_branch_refused(self):
        self.branch("release/0.6.0")
        self.commit("x")
        run(self.d, "tag", "0.5.0b1")
        self.publish_branch("release/0.6.0")
        with self.assertRaises(SystemExit):
            self.check("0.5.0b1")

    def test_prerelease_on_main_refused(self):
        run(self.d, "tag", "0.5.0b1")
        with self.assertRaises(SystemExit) as cm:
            self.check("0.5.0b1")
        self.assertIn("main keeps only final releases", str(cm.exception))

    def test_final_on_main_accepted(self):
        self.branch("release/0.5.0")
        self.commit("pre")
        run(self.d, "tag", "0.5.0b1")
        self.commit("final")
        run(self.d, "tag", "0.5.0")
        run(self.d, "checkout", "-q", "main")
        run(self.d, "merge", "-q", "--ff-only", "release/0.5.0")
        run(self.d, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertIn("accepted", self.check("0.5.0"))

    def test_missing_release_ref_checks_main_only(self):
        self.commit("m")
        run(self.d, "tag", "0.5.0b1")
        with self.assertRaises(SystemExit) as cm:
            self.check("0.5.0b1")
        self.assertIn("origin/release/0.5.0", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
