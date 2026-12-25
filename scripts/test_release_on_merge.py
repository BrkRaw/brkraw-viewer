"""Tests for release_on_merge.yml (unittest and pyyaml: the CI runs no pytest here)."""
import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release_on_merge.yml"


class NotesBeforeTagTest(unittest.TestCase):
    def setUp(self):
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        self.steps = workflow["jobs"]["tag_release"]["steps"]

    def index_of(self, command):
        found = [i for i, step in enumerate(self.steps) if command in step.get("run", "")]
        self.assertEqual(len(found), 1, command)
        return found[0]

    def test_version_then_notes_then_tag(self):
        version = self.index_of("scripts/verify_release_version.py")
        notes = self.index_of("scripts/release_notes_section.py")
        tag = self.index_of('git tag "$tag"')
        self.assertLess(version, notes)
        self.assertLess(notes, tag)

    def test_notes_step_stops_the_run_before_the_tag(self):
        version = self.steps[self.index_of("scripts/verify_release_version.py")]
        notes = self.steps[self.index_of("scripts/release_notes_section.py")]
        self.assertEqual(notes["if"], version["if"])
        self.assertEqual(notes["env"]["TAG"], version["env"]["TAG"])
        self.assertIn('--tag "$TAG"', notes["run"])
        self.assertIn('--output "$RUNNER_TEMP/', notes["run"])
        self.assertFalse(notes.get("continue-on-error"))


if __name__ == "__main__":
    unittest.main()
