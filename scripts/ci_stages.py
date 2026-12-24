#!/usr/bin/env python3
"""The stages of ci.yml: which jobs a run needs, and whether it passed.

``plan`` prints three lines for GITHUB_OUTPUT: ``stage=``, ``jobs=`` (the jobs
this run needs) and ``matrix=`` (the environments of the pytest job). A push is
``small``. A pull request is ``full`` with the label ``release`` or when its
base is main, else ``middle``. A run by hand (and any other event) is ``full``.

``gate`` reads the ``needs`` context of the ``tests-ok`` job (environment
variable NEEDS, JSON) and fails unless every job of the stage that ``plan``
chose is green. Standard library only.
"""
import argparse
import json
import os
import sys

SMALL, MIDDLE, FULL = "small", "middle", "full"
STAGES = (SMALL, MIDDLE, FULL)

# The jobs of ci.yml (tests-ok aside) and the stages that need each of them.
JOBS = {
    "plan": STAGES,
    "pytest": STAGES,
    "gui": STAGES,
    "release-tools": STAGES,
    "accel": (MIDDLE, FULL),
    "ecosystem-contract": (MIDDLE, FULL),
    "windows-shm": (MIDDLE, FULL),
    "gui-slow": (FULL,),
}

# (Python, pytest) of the pytest job.
ENVIRONMENTS = {
    SMALL: [("3.12", "8.*")],
    MIDDLE: [("3.9", "7.4.*"), ("3.12", "8.*")],
    FULL: [
        (python, pytest)
        for python in ("3.9", "3.10", "3.11", "3.12")
        for pytest in ("7.4.*", "8.*")
    ],
}


def stage(event, base_ref, labels):
    if event == "push":
        return SMALL
    if event == "pull_request" and base_ref != "main" and "release" not in labels:
        return MIDDLE
    return FULL


def jobs(name):
    """Return the jobs stage `name` needs."""
    return [job for job, stages in JOBS.items() if name in stages]


def matrix(name):
    include = [
        {"python-version": python, "pytest-version": pytest}
        for python, pytest in ENVIRONMENTS[name]
    ]
    return {"include": include}


def not_green(needs):
    """Return ``job: result`` for every job that keeps the run from passing."""
    name = (needs.get("plan", {}).get("outputs") or {}).get("stage")
    bad = []
    if name not in STAGES:
        bad.append("plan: no stage")
    # Without a stage every job is needed; so is a job that JOBS does not know.
    needed = set(jobs(name) if name in STAGES else JOBS)
    needed.update(job for job in needs if job not in JOBS)
    for job in sorted(set(needs) | needed):
        result = needs.get(job, {}).get("result", "missing")
        if result == "success" or (result == "skipped" and job not in needed):
            continue
        bad.append("{}: {}".format(job, result))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["plan", "gate"])
    args = ap.parse_args(argv)
    if args.command == "plan":
        labels = json.loads(os.environ.get("PR_LABELS") or "null") or []
        name = stage(os.environ["EVENT_NAME"], os.environ.get("BASE_REF", ""), labels)
        print("stage=" + name)
        print("jobs=" + json.dumps(jobs(name), separators=(",", ":")))
        print("matrix=" + json.dumps(matrix(name), separators=(",", ":")))
        return 0
    bad = not_green(json.loads(os.environ["NEEDS"]))
    for line in bad:
        print("not green: " + line, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
