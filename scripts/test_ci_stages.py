"""Tests for ci_stages.py and its use in ci.yml (unittest and pyyaml: the CI runs no pytest here)."""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

import yaml

import ci_stages

CI = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"

EVERY_STAGE = {"pytest", "gui", "release-tools"}
FROM_MIDDLE = EVERY_STAGE | {"accel", "ecosystem-contract", "windows-shm"}
TABLE = {
    "small": (EVERY_STAGE, [("3.12", "8.*")]),
    "middle": (FROM_MIDDLE, [("3.9", "7.4.*"), ("3.12", "8.*")]),
    "full": (
        FROM_MIDDLE | {"gui-slow"},
        [(python, pytest) for python in ("3.9", "3.10", "3.11", "3.12") for pytest in ("7.4.*", "8.*")],
    ),
}
# event, base branch, labels as the CI passes them, stage
RUNS = [
    ("push", "", "null", "small"),
    ("push", "", "", "small"),
    ("pull_request", "release/0.6.0", "[]", "middle"),
    ("pull_request", "fix/x", '["bug"]', "middle"),
    ("pull_request", "release/0.6.0", '["bug", "release"]', "full"),
    ("pull_request", "main", "[]", "full"),
    ("workflow_dispatch", "", "null", "full"),
]


def plan(event, base, labels):
    """The outputs of the plan job, as GitHub reads them."""
    env = {"EVENT_NAME": event, "BASE_REF": base, "PR_LABELS": labels}
    out = io.StringIO()
    with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
        assert ci_stages.main(["plan"]) == 0
    return dict(line.split("=", 1) for line in out.getvalue().splitlines())


def gate(needs):
    out = io.StringIO()
    with mock.patch.dict(os.environ, {"NEEDS": json.dumps(needs)}), contextlib.redirect_stderr(out):
        return ci_stages.main(["gate"]), out.getvalue()


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.data = yaml.safe_load(CI.read_text(encoding="utf-8"))
        # YAML 1.1 reads the key `on` as True.
        self.triggers = self.data.get("on", self.data.get(True))
        self.jobs = self.data["jobs"]
        self.tested = set(self.jobs) - {"plan", "tests-ok"}

    def commands(self, job):
        return "\n".join(step.get("run", "") for step in self.jobs[job]["steps"])

    def test_triggers(self):
        pull = self.triggers["pull_request"]
        self.assertEqual(pull["types"], ["opened", "synchronize", "reopened", "labeled", "edited"])
        self.assertEqual(pull["paths"], self.triggers["push"]["paths"])
        self.assertIn(".github/workflows/ci.yml", pull["paths"])
        self.assertIn("workflow_dispatch", self.triggers)

    def test_every_job_is_chosen_by_the_plan(self):
        self.assertEqual(set(ci_stages.JOBS), set(self.jobs) - {"tests-ok"})
        for job in self.tested:
            with self.subTest(job=job):
                self.assertEqual(self.jobs[job]["needs"], ["plan"])
                self.assertEqual(
                    self.jobs[job]["if"],
                    "${{ github.repository == 'BrkRaw/brkraw-viewer' && "
                    "contains(fromJSON(needs.plan.outputs.jobs), '" + job + "') }}",
                )

    def test_each_run_has_the_jobs_and_environments_of_its_stage(self):
        for event, base, labels, stage in RUNS:
            with self.subTest(event=event, base=base, labels=labels):
                outputs = plan(event, base, labels)
                expected, environments = TABLE[stage]
                self.assertEqual(outputs["stage"], stage)
                chosen = json.loads(outputs["jobs"])
                self.assertEqual({job for job in self.tested if job in chosen}, expected)
                include = json.loads(outputs["matrix"])["include"]
                self.assertEqual([(e["python-version"], e["pytest-version"]) for e in include], environments)

    def test_plan_outputs_reach_the_jobs(self):
        job = self.jobs["plan"]
        for name in ("stage", "jobs", "matrix"):
            self.assertEqual(job["outputs"][name], "${{ steps.plan.outputs." + name + " }}")
        step = job["steps"][-1]
        self.assertEqual(step["id"], "plan")
        # `shell: bash` sets pipefail: a failing script is not hidden by tee.
        self.assertEqual(step["shell"], "bash")
        self.assertEqual(step["run"], 'python3 scripts/ci_stages.py plan | tee -a "$GITHUB_OUTPUT"')
        self.assertEqual(
            self.jobs["pytest"]["strategy"]["matrix"], "${{ fromJSON(needs.plan.outputs.matrix) }}"
        )

    def test_the_tests_of_each_job(self):
        self.assertIn('pytest -q -m "not gui"', self.commands("pytest"))
        for job, parts in (("gui", 4), ("gui-slow", 12)):
            with self.subTest(job=job):
                self.assertEqual(self.jobs[job]["strategy"]["matrix"]["part"], list(range(1, parts + 1)))
                self.assertIn(
                    "scripts/gui_test_parts.py --part ${{ matrix.part }} --parts " + str(parts) + " -m gui",
                    self.commands(job),
                )

    def test_tests_ok_always_runs_and_needs_every_job(self):
        ok = self.jobs["tests-ok"]
        self.assertEqual(ok["if"], "${{ always() && github.repository == 'BrkRaw/brkraw-viewer' }}")
        self.assertEqual(set(ok["needs"]), set(self.jobs) - {"tests-ok"})
        step = ok["steps"][-1]
        self.assertEqual(step["env"]["NEEDS"], "${{ toJSON(needs) }}")
        self.assertEqual(step["run"], "python3 scripts/ci_stages.py gate")


class GateTest(unittest.TestCase):
    def needs(self, stage):
        """The needs context of a green run of `stage`."""
        ran = TABLE[stage][0] | {"plan"}
        needs = {job: {"result": "success" if job in ran else "skipped"} for job in ci_stages.JOBS}
        needs["plan"]["outputs"] = {"stage": stage}
        return needs

    def gate_with(self, stage, job, result):
        needs = self.needs(stage)
        needs[job]["result"] = result
        return gate(needs)

    def test_green_runs_pass(self):
        for stage in TABLE:
            with self.subTest(stage=stage):
                self.assertEqual(gate(self.needs(stage)), (0, ""))

    def test_a_failed_job_fails(self):
        self.assertEqual(self.gate_with("middle", "pytest", "failure"), (1, "not green: pytest: failure\n"))

    def test_a_cancelled_job_fails(self):
        self.assertEqual(self.gate_with("full", "gui-slow", "cancelled"), (1, "not green: gui-slow: cancelled\n"))

    def test_a_failed_job_outside_the_stage_fails(self):
        self.assertEqual(self.gate_with("small", "accel", "failure")[0], 1)

    def test_a_job_the_stage_needs_must_not_be_skipped(self):
        for stage, (ran, _) in TABLE.items():
            for job in ran | {"plan"}:
                with self.subTest(stage=stage, job=job):
                    self.assertEqual(
                        self.gate_with(stage, job, "skipped"), (1, "not green: " + job + ": skipped\n")
                    )

    def test_a_job_missing_from_needs_fails(self):
        needs = self.needs("small")
        del needs["gui"]
        self.assertEqual(gate(needs), (1, "not green: gui: missing\n"))

    def test_without_a_stage_nothing_may_be_skipped(self):
        needs = self.needs("small")
        del needs["plan"]["outputs"]
        code, err = gate(needs)
        self.assertEqual(code, 1)
        self.assertIn("plan: no stage", err)
        self.assertIn("accel: skipped", err)


if __name__ == "__main__":
    unittest.main()
