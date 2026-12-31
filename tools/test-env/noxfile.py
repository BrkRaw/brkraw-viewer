"""brkraw-viewer test sessions for the test image (viewer-test.def), covering the CI jobs of ci.yml.

``unit-<py>-pytest<major>`` is Python 3.9-3.12 x pytest 7.4.* and 8.* (no display, window tests skip);
``gui-3.11`` runs under xvfb with ``BRKRAW_VIEWER_SMOKE=1``, as groups of 10 test files, each in a fresh
pytest process (``VIEWER_TEST_JOBS`` groups at once, default 1).

The CI differs: its ``pytest`` job runs ``-m "not gui"`` in one, two or eight environments (the stage,
scripts/ci_stages.py), its ``gui`` job runs ``-m gui`` in four parts balanced by scripts/gui_seconds.json,
and ``gui-slow`` runs in the full stage only. The sessions here run the whole suite each, so they cover
more than the CI jobs of the same name. README.md says how to run one stage by hand.

Run with ``nox -f tools/test-env/noxfile.py -s unit-3.11-pytest8``;
run_suite.sh does that inside the image. brkraw is installed editable from ``$GILJOBY_SITE/modules/brkraw``
when GILJOBY_SITE is set, else from PyPI as pyproject.toml requires it.
The sessions on Python 3.10 and newer run with the Rust 3D engine: the one compiled file of the wheel in the
folder VIEWER_TEST_WHEELS, or, when that is not set, one built from src/accel here (needs Rust). It is put
into the wheel of this checkout, so the Python code under test is always that of the checkout.
"""
import os
import platform
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree

import nox

ROOT = Path(__file__).resolve().parents[2]
UNIT_TIMEOUT = "1800"  # seconds for the pytest run of a unit session
GROUP_TIMEOUT = "900"  # seconds for one group of the GUI session
GROUP_SIZE = 10  # test files per GUI group

nox.options.error_on_missing_interpreters = True


def _engine_wheel(session, work):
    """The wheel whose compiled file is the engine: the one given, or one built from src/accel."""
    given = os.environ.get("VIEWER_TEST_WHEELS")
    if not given:
        if not shutil.which("cargo"):
            session.error("no 3D engine: set VIEWER_TEST_WHEELS (README.md) or install Rust")
        session.run("uv", "build", "--wheel", "--python", "python", "--out-dir", str(work / "module"),
                    str(ROOT / "src" / "accel"), external=True)
        return next((work / "module").glob("*.whl"))
    version = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
    found = [path for name in ("brkraw_viewer", "brkraw_viewer_accel") for path in
             Path(given).glob("%s-%s-cp3*-abi3-*linux*_%s.whl" % (name, version, platform.machine()))]
    if len(found) != 1:
        session.error("%s has %d wheels with the engine of brkraw-viewer %s, expected one" % (given, len(found), version))
    return found[0].resolve()


def _wheel_with_engine(session):
    """The platform wheel of this checkout, made as a release makes it."""
    work = Path(session.create_tmp()).resolve() / "engine"
    shutil.rmtree(str(work), ignore_errors=True)
    session.run("uv", "build", "--wheel", "--out-dir", str(work / "general"), str(ROOT), external=True)
    general = next((work / "general").glob("*.whl"))
    session.run("python", "scripts/build_accel.py", "--into", str(general),
                "--from", str(_engine_wheel(session, work)), "--out", str(work / "platform"))
    return next((work / "platform").glob("*.whl"))


def _install(session, pytest, engine=True):
    # reinstall: never take a cached build of the viewer
    args = ["--refresh-package", "brkraw", "--reinstall-package", "brkraw-viewer"]
    site = os.environ.get("GILJOBY_SITE")
    if site:
        core = Path(site) / "modules" / "brkraw"
        if not core.is_dir():
            session.error("GILJOBY_SITE is set but %s is missing" % core)
        args += ["-e", str(core)]
    session.chdir(str(ROOT))
    session.install(*args, str(_wheel_with_engine(session)) if engine else str(ROOT), pytest)
    if engine:  # no test may skip because the engine is absent
        session.run("python", "-I", "tools/check_accel_engine.py")


def _pytest(session):
    python = os.path.join(session.virtualenv.location, "bin", "python")
    return [python, "-m", "pytest", "-q", "-rfE", "-o", "faulthandler_timeout=240", "-p", "no:cacheprovider"]


def _unit_session(version, major, pytest):
    name = "unit-%s-pytest%s" % (version, major)

    @nox.session(name=name, python="/usr/bin/python" + version, venv_backend="uv")
    def unit(session):
        _install(session, "pytest==" + pytest, engine=version != "3.9")  # abi3-py310: 3.9 draws with numpy
        session.run("env", "-u", "DISPLAY", "-u", "WAYLAND_DISPLAY", "-u", "BRKRAW_VIEWER_SMOKE",
                    "timeout", UNIT_TIMEOUT, *_pytest(session), external=True)


for _version in ("3.9", "3.10", "3.11", "3.12"):
    for _major, _pytest_version in (("7", "7.4.*"), ("8", "8.*")):
        _unit_session(_version, _major, _pytest_version)


def _counts(report):
    """(passed, failed, skipped) from a junit report, or None when pytest did not write it."""
    try:
        suites = list(ElementTree.parse(str(report)).getroot().iter("testsuite"))
    except (OSError, ElementTree.ParseError):
        return None
    total, failures, errors, skipped = (
        sum(int(s.get(key, 0)) for s in suites) for key in ("tests", "failures", "errors", "skipped"))
    return total - failures - errors - skipped, failures + errors, skipped


@nox.session(name="gui-3.11", python="/usr/bin/python3.11", venv_backend="uv")
def gui(session):
    jobs = os.environ.get("VIEWER_TEST_JOBS") or "1"
    if not jobs.isdigit() or int(jobs) < 1:
        session.error("VIEWER_TEST_JOBS must be a positive integer, not %r" % jobs)
    jobs = int(jobs)
    _install(session, "pytest")
    files = sorted(path.relative_to(ROOT).as_posix() for path in ROOT.glob("tests/test_*.py"))
    if not files:
        session.error("no tests/test_*.py files under %s" % ROOT)
    groups = [files[i:i + GROUP_SIZE] for i in range(0, len(files), GROUP_SIZE)]
    env = dict(os.environ, BRKRAW_VIEWER_SMOKE="1", VIRTUAL_ENV=session.virtualenv.location)
    env["PATH"] = os.pathsep.join(list(session.virtualenv.bin_paths) + [env["PATH"]])
    out = Path(session.create_tmp()).resolve()
    lock = threading.Lock()

    def run(number, group):
        name = "group %02d/%02d" % (number, len(groups))
        report = out / ("group-%02d.xml" % number)
        log = out / ("group-%02d.log" % number)
        if report.exists():
            report.unlink()
        # a separate start number per group: concurrent "xvfb-run -a" calls can pick the same display
        command = ["timeout", "-k", "30", GROUP_TIMEOUT, "xvfb-run", "-n", str(100 + 10 * number), "-a",
                   *_pytest(session), "--junitxml=%s" % report, *group]
        title = "---- %s: %s .. %s" % (name, group[0], group[-1])
        if jobs == 1:  # stream, so a killed job still shows how far it got
            print(title, flush=True)
            code = subprocess.call(command, cwd=str(ROOT), env=env)
        else:  # keep the output of concurrent groups apart
            with log.open("wb") as stream:
                code = subprocess.call(command, cwd=str(ROOT), env=env, stdout=stream, stderr=subprocess.STDOUT)
            with lock:
                print(title, log.read_text(errors="replace"), sep="\n", flush=True)
        return name, code, _counts(report)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(run, range(1, len(groups) + 1), groups))

    print("---- gui summary: %d test files in %d groups" % (len(files), len(groups)))
    for name, code, counts in results:
        text = "no result (pytest wrote no report)" if counts is None else "%d passed, %d failed, %d skipped" % counts
        print("%s: exit %d, %s" % (name, code, text))
    sums = [sum(column) for column in zip((0, 0, 0), *(counts for _, _, counts in results if counts))]
    bad = sum(code != 0 for _, code, _ in results)
    missing = sum(counts is None for _, _, counts in results)
    print("total: %d passed, %d failed (with errors), %d skipped; %d of %d groups failed, %d without a report"
          % (*sums, bad, len(groups), missing), flush=True)
    if bad:
        session.error("%d of %d GUI groups failed" % (bad, len(groups)))
