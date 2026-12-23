# Test environment (Apptainer + nox)

A reproducible image for the brkraw-viewer test suite, so results do not depend on what a cluster node
has installed.

## What the image holds, and why

| Part | Version |
| --- | --- |
| Base | `ubuntu:22.04`, the OS of the PR CI jobs, pinned by digest |
| Python 3.10 | Ubuntu `python3`, `python3-tk`, `python3.10-venv` |
| Python 3.9, 3.11, 3.12 | deadsnakes PPA `python3.X`, `-tk`, `-venv`, `-dev` (signing key fingerprint pinned) |
| Tk | the system Tk 8.6 (Xft), linked by all four interpreters; the build checks this |
| X and fonts | `xvfb`, `xauth`, `fontconfig`, `fonts-dejavu-core` |
| Tools | `git`, `uv` 0.11.7 (binary sha256 checked), `nox` 2025.11.12 (own environment) |

No project code is in the image. The exact Python and Tk package versions of a build are in
`/opt/viewer-test/versions.txt` inside it (`apptainer exec IMAGE cat /opt/viewer-test/versions.txt`);
compare that file after a rebuild. Apt versions, nox's dependencies and the test dependencies are not
pinned: the `.sif` file and its sha256 are the record of what ran.

Why a distribution Tk: of the measured options only it gives the CI default font (Xft, DejaVu Sans 10,
linespace 17). uv-managed Pythons use core X11 fonts (helvetica 9, linespace 14), and a conda-forge Xft Tk
gives DejaVu Sans 9, linespace 15. The comparison is `notes/G-beta/env-compare/comparison.md` in the
brkraw team site; the choice (option C) is office#429, https://github.com/BrkRaw/office/issues/429.

## Build

On a node that can reach Docker Hub, the Ubuntu archive, the deadsnakes PPA, keyserver.ubuntu.com, GitHub
and PyPI, as a scheduler job, from the repository root:

```bash
mkdir -p "$GILJOBY_SITE/cache/test-env"
apptainer build --fakeroot "$GILJOBY_SITE/cache/test-env/viewer-test-YYYYMMDD.sif" tools/test-env/viewer-test.def
sha256sum "$GILJOBY_SITE/cache/test-env/viewer-test-YYYYMMDD.sif"
```

## Run the sessions

From a worktree, on a compute node:

```bash
GILJOBY_SITE=/path/to/site tools/test-env/run_suite.sh unit-3.11-pytest8
GILJOBY_SITE=/path/to/site tools/test-env/run_suite.sh \
  unit-3.9-pytest7 unit-3.9-pytest8 unit-3.10-pytest7 unit-3.10-pytest8 \
  unit-3.11-pytest7 unit-3.11-pytest8 unit-3.12-pytest7 unit-3.12-pytest8 gui-3.11
```

| Session | Interpreter | CI job (`ci.yml`) | What runs | Measured |
| --- | --- | --- | --- | --- |
| `unit-3.X-pytest7`, `unit-3.X-pytest8` (X: 9, 10, 11, 12; 8 sessions) | `/usr/bin/python3.X` | `pytest` matrix: Python x pytest 7.4.* and 8.* | full suite without `DISPLAY` and `BRKRAW_VIEWER_SMOKE`; GUI tests skip | about 1.5 min each |
| `gui-3.11` | `/usr/bin/python3.11` | `gui` | full suite under xvfb with `BRKRAW_VIEWER_SMOKE=1`, in groups of 10 test files | about 4.5 min of tests (1980 tests, one CPU), plus the install |

A unit session's pytest run is stopped after 1800 s, a `gui-3.11` group after 900 s. Allow the scheduler job
at least the sum of its sessions.

### The GUI session runs in groups

`gui-3.11` takes every `tests/test_*.py` in name order, in groups of 10 files. Each group is a fresh pytest
process under its own `xvfb-run`. Groups run one after another; `VIEWER_TEST_JOBS=N` (default 1) runs N at
once (give the job N CPUs; with N above 1 a group's output is printed when the group ends). Every group runs
even when an earlier one failed, and the session fails when any group does, including exit code 5 (no tests
collected). The summary names each group with its exit code and counts, then the sums of passed, failed
(errors included) and skipped; a group that was stopped has no counts.

Why: in one process the suite passes 60 min and was cut at 77 % (job 14179450); as 14 groups in fresh
processes the same 1980 tests take 270 s in total on one CPU each (job 14183452). CI still runs one process,
so an effect of one group on a later one is seen only there.

The runner tests the committed `HEAD` (`git archive`), including its `noxfile.py`. `brkraw` is editable from
`$GILJOBY_SITE/modules/brkraw` (the viewer itself is installed non-editable, as in CI), or comes from PyPI when `GILJOBY_SITE` is unset (then set
`VIEWER_TEST_SIF`; this works only while PyPI has the brkraw version `pyproject.toml` requires). The image is `VIEWER_TEST_SIF`, else the newest
`$GILJOBY_SITE/cache/test-env/viewer-test-*.sif`. Packages are cached in
`$GILJOBY_SITE/cache/test-env/uv-cache` (`VIEWER_TEST_UV_CACHE`).

Exit status 2 is a wrong session name or `VIEWER_TEST_JOBS` value. Exit status 3 with `ENVIRONMENT:` means the suite did not start (no
image, a missing tool or interpreter, no Tk window, fonts that differ from CI): it says nothing about the
code. Any other status is nox's; a failure while nox installs packages (for example no network) also ends
there, so read the log before blaming the code.

`tkprobe.py` prints the Tk facts of one interpreter as a JSON line (`xvfb-run -a python3 tkprobe.py`); with
`--require-ci-fonts` it fails when the fonts differ from the values above.

## Difference to CI

None expected in OS, Tk and fonts; this is to be confirmed by running `tkprobe.py` on the CI runner. Python
patch versions differ (deadsnakes and Ubuntu here, `actions/setup-python` there), packages are installed with
uv instead of pip, and the GUI tests run in groups (above). CI's
`ecosystem-contract` and `windows-shm` jobs have no session here.

## Fallback (described only, not built)

If the deadsnakes build fails or the PPA stops serving a version: keep the image, and create the
interpreters with micromamba from conda-forge (`python=3.X tk=*=xft*`). Its fonts are close to CI but not
equal (DejaVu Sans 9 instead of 10), so the preflight values would have to change with it.

## Bump the pins

- **Base:** put the current digest of the `ubuntu:22.04` image index after `@sha256:` in `viewer-test.def`,
  for example from `skopeo inspect --raw docker://ubuntu:22.04 | sha256sum`.
- **deadsnakes key:** `PPA_KEY`, only after checking the new fingerprint on the PPA's Launchpad page.
- **uv:** `UV_VERSION`, the label and `UV_SHA256` (the sha256 of the `uv` binary inside the release tarball
  `uv-x86_64-unknown-linux-gnu.tar.gz`).
- **nox:** the version in `uv pip install` and the label.

Then build an image with a new date and run all sessions.
