"""The ParaVision query (core/pvsession.py) with a fake PV folder and a fake ``pvcmd``; no ParaVision."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from brkraw_viewer.core import pvsession

pytestmark = pytest.mark.skipif(sys.platform.startswith("win"), reason="the fake pvcmd is a shell script")

LIST_TWO = (
    "REQUEST_ATTR;1;/data/mouse one/20240101_a/3/pdata/1\n"
    "REQUEST_ATTR;2;/data/20240101_b/12/pdata/2\n"
)


@pytest.fixture(autouse=True)
def _no_real_processes(tmp_path, monkeypatch):
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(pvsession, "PROC_DIR", tmp_path / "proc")


def _fake_pvcmd(
    folder: Path, *, probe: int = 0, listing: str = "", list_code: int = 0, sleep: int = 0, need: str = "",
) -> Path:
    """A ``pvcmd`` in ``folder``: records its environment and arguments, then answers."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "listing.txt").write_text(listing, encoding="utf-8")
    script = folder / "pvcmd"
    wait = f"sleep {sleep}\n" if sleep else ""
    if need:  # works only with this variable set, and says so with a value of its environment
        wait += f'if [ -z "${need}" ]; then echo first; echo "Cannot look up $HOME" >&2; exit 1; fi\n'
    script.write_text(
        "#!/bin/sh\n"
        f'env > "{folder}/env.txt"\n'
        f'echo "$@" >> "{folder}/calls.txt"\n'
        f"{wait}"
        f'if [ "$1" = "-e" ]; then exit {probe}; fi\n'
        f'cat "{folder}/listing.txt"\n'
        f"exit {list_code}\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install(opt: Path, name: str, **kwargs) -> Path:
    _fake_pvcmd(opt / name / "prog" / "bin", **kwargs)
    return opt / name


def _environ(tmp_path: Path, **extra: str) -> dict:
    return {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"), **extra}


def _child_env(home: Path) -> dict:
    lines = (home / "prog" / "bin" / "env.txt").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def test_no_paravision(tmp_path):
    (tmp_path / "opt" / "PV-empty").mkdir(parents=True)  # a folder without pvcmd is no installation
    result = pvsession.query(_environ(tmp_path), opt_dir=tmp_path / "opt")
    assert result.status == pvsession.NO_PARAVISION and result.datasets == ()


@pytest.mark.parametrize("kwargs", [{"probe": 1}, {"list_code": 1}])
def test_found_but_not_reachable(tmp_path, kwargs):
    _install(tmp_path / "opt", "PV-7.0.0", **kwargs)
    result = pvsession.query(_environ(tmp_path), opt_dir=tmp_path / "opt")
    assert result.status == pvsession.UNREACHABLE
    assert result.user


def test_reachable_without_a_dataset(tmp_path):
    home = _install(tmp_path / "opt", "PV-7.0.0", listing="nothing here\n")
    result = pvsession.query(_environ(tmp_path), opt_dir=tmp_path / "opt")
    assert result.status == pvsession.NO_DATASET
    calls = (home / "prog" / "bin" / "calls.txt").read_text(encoding="utf-8").splitlines()
    assert calls == ["-e ParxServer", "-a ParxServer -r ListPs -csv"]


def test_datasets(tmp_path):
    _install(tmp_path / "opt", "PV-7.0.0", listing=LIST_TWO)
    result = pvsession.query(_environ(tmp_path), opt_dir=tmp_path / "opt")
    assert result.status == pvsession.DATASETS
    assert result.datasets == (
        pvsession.PvDataset("/data/mouse one/20240101_a", 3, 1),
        pvsession.PvDataset("/data/20240101_b", 12, 2),
    )


@pytest.mark.parametrize("before", [None, "/present/libs"])
def test_child_environment_and_os_environ_unchanged(tmp_path, before):
    home = _install(tmp_path / "opt", "PV-7.0.0")
    environ = _environ(tmp_path, OMNIORB_CONFIG="/elsewhere")
    if before:
        environ["LD_LIBRARY_PATH"] = before
    given, process_env = dict(environ), dict(os.environ)
    result = pvsession.query(environ, opt_dir=tmp_path / "opt")
    assert dict(os.environ) == process_env and environ == given
    env = _child_env(home)
    assert env["XWINNMRHOME"] == str(home)
    assert env["CORBA_CLIENT"] == "y"
    assert env["OMNIORB_CONFIG"] == f"{home}/prog/server/omniorb.conf"
    assert env["USE_VARPATH"] == "1"
    assert env["JAVA_LOGDIR"] == f"{home}/prog/curdir/{result.user}"
    assert env["USERHOME_DOT_TOPSPIN"] == f"{tmp_path}/home/.topspin1"
    libraries = f"{home}/prog/pvshlib:{home}/prog/shlib"
    assert env["LD_LIBRARY_PATH"] == (f"{libraries}:{before}" if before else libraries)


def test_query_of_the_real_environment_leaves_it_unchanged(tmp_path, monkeypatch):
    _install(tmp_path / "opt", "PV-7.0.0")
    monkeypatch.delenv("XWINNMRHOME", raising=False)
    before = dict(os.environ)
    assert pvsession.query(opt_dir=tmp_path / "opt").status == pvsession.NO_DATASET
    assert dict(os.environ) == before


def test_of_several_installations_the_one_that_answers(tmp_path):
    opt = tmp_path / "opt"
    newest = _install(opt, "PV-360.3.5", probe=1)
    answering = _install(opt, "PV-7.0.0", listing=LIST_TWO)
    oldest = _install(opt, "PV-6.0.1", listing="")
    found = [home for home, _ in pvsession.find_installations(_environ(tmp_path), opt)]
    assert found == [newest, answering, oldest]
    assert pvsession.query(_environ(tmp_path), opt_dir=opt).status == pvsession.DATASETS
    assert _child_env(answering)["XWINNMRHOME"] == str(answering)
    assert not (oldest / "prog" / "bin" / "calls.txt").exists()


def test_xwinnmrhome_wins_over_opt(tmp_path):
    opt = tmp_path / "opt"
    other = _install(opt, "PV-7.0.0")
    named = _install(tmp_path / "elsewhere", "PV-6.0.1", listing=LIST_TWO)
    result = pvsession.query(_environ(tmp_path, XWINNMRHOME=str(named)), opt_dir=opt)
    assert result.status == pvsession.DATASETS
    assert not (other / "prog" / "bin" / "calls.txt").exists()


@pytest.mark.parametrize("exists", [True, False])
def test_xwinnmrhome_without_pvcmd_falls_back_to_opt(tmp_path, exists):
    opt = tmp_path / "opt"
    installed = _install(opt, "PV-7.0.0", listing=LIST_TWO)
    named = tmp_path / "elsewhere"
    if exists:
        (named / "prog" / "bin").mkdir(parents=True)  # no pvcmd in it
    environ = _environ(tmp_path, XWINNMRHOME=str(named))
    assert [home for home, _ in pvsession.find_installations(environ, opt)] == [installed]
    assert pvsession.query(environ, opt_dir=opt).status == pvsession.DATASETS
    assert _child_env(installed)["XWINNMRHOME"] == str(installed)


def test_pvcmd_on_path_when_no_folder_is_found(tmp_path):
    _fake_pvcmd(tmp_path / "bin", listing=LIST_TWO)
    environ = _environ(tmp_path, PATH=f"{tmp_path / 'bin'}:/usr/bin:/bin")
    result = pvsession.query(environ, opt_dir=tmp_path / "opt")
    assert result.status == pvsession.DATASETS


def test_a_command_that_hangs_is_stopped(tmp_path):
    _install(tmp_path / "opt", "PV-7.0.0", sleep=30)  # the shell's sleep is a child of pvcmd
    began = time.monotonic()
    result = pvsession.query(_environ(tmp_path), opt_dir=tmp_path / "opt", timeout=0.5)
    assert result.status == pvsession.UNREACHABLE
    assert time.monotonic() - began < 10.0


def test_the_limit_of_each_call_is_ten_seconds():
    assert pvsession.TIMEOUT == 10.0


def _running_env(home: Path, **extra: str) -> dict:
    return {
        "PATH": "/usr/bin:/bin",
        "XWINNMRHOME": str(home),
        "OMNIORB_CONFIG": f"{home}/prog/server/omniorb.conf",
        "CORBA_CLIENT": "y",
        "LD_LIBRARY_PATH": f"{home}/prog/shlib",
        **extra,
    }


def _process(tmp_path: Path, pid: int, env=None, *, command: str = "") -> Path:
    """A folder of the fake /proc."""
    folder = tmp_path / "proc" / str(pid)
    folder.mkdir()
    if env is not None:
        raw = env if isinstance(env, bytes) else "".join(f"{k}={v}\0" for k, v in env.items()).encode()
        (folder / "environ").write_bytes(raw)
    (folder / "cmdline").write_bytes(command.encode() + b"\0-x\0")
    return folder


def _calls(home: Path) -> list:
    path = home / "prog" / "bin" / "calls.txt"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _query(tmp_path: Path, **kwargs):
    kwargs.setdefault("proc_dir", tmp_path / "proc")  # also where the system has no /proc
    return pvsession.query(_environ(tmp_path), opt_dir=tmp_path / "opt", **kwargs)


def test_the_running_paravision_supplies_the_unknown_variable(tmp_path):
    home = _install(tmp_path / "opt", "PV-360.3.6", listing=LIST_TWO, need="PV_UNKNOWN")
    without = _query(tmp_path)
    assert without.status == pvsession.UNREACHABLE and without.running is False
    _process(tmp_path, 4000001, _running_env(home, PV_UNKNOWN="secret-value-1"))
    result = _query(tmp_path)
    assert result.status == pvsession.DATASETS and result.running is True
    assert "(running ParaVision), probe: exit code 0" in result.details
    assert "secret-value-1" not in result.details


def test_processes_that_do_not_count_are_passed_over(tmp_path):
    home = _install(tmp_path / "opt", "PV-7.0.0", listing=LIST_TWO, need="PV_UNKNOWN")
    no_libraries = _running_env(home)
    del no_libraries["LD_LIBRARY_PATH"]
    _process(tmp_path, 4000001, no_libraries)
    (_process(tmp_path, 4000002) / "environ").mkdir()  # cannot be read
    _process(tmp_path, 4000003)  # ended: no environ any more
    (tmp_path / "proc" / "4000004").symlink_to(tmp_path / "gone")  # ended: no folder any more
    _process(tmp_path, 4000005, b"XWINNMRHOME=\xff\xfe\0")
    _process(tmp_path, 4000006, _running_env(tmp_path / "no-pvcmd"))
    _process(tmp_path, 4000007, _running_env(home, PV_UNKNOWN="1"))
    assert _query(tmp_path).status == pvsession.DATASETS
    assert len(_calls(home)) == 2


def test_a_process_of_another_owner_is_not_used(tmp_path, monkeypatch):
    home = _install(tmp_path / "opt", "PV-7.0.0", listing=LIST_TWO, need="PV_UNKNOWN")
    _process(tmp_path, 4000001, _running_env(home, PV_UNKNOWN="1"))
    monkeypatch.setattr(pvsession, "_owner_uid", lambda folder: os.getuid() + 1)
    result = _query(tmp_path)
    assert result.status == pvsession.UNREACHABLE and result.running is False


def test_the_account_of_another_paravision_is_named(tmp_path, monkeypatch):
    home = _install(tmp_path / "opt", "PV-7.0.0", probe=1)
    _process(tmp_path, 4000001, command=f"{home}/prog/bin/ParxServer")
    _process(tmp_path, 4000002, command="/usr/bin/bash")
    monkeypatch.setattr(pvsession, "_owner_uid", lambda folder: os.getuid() + 1)
    monkeypatch.setattr(pvsession, "_account_name", lambda uid: "operator")
    assert _query(tmp_path).others == ("operator",)


def test_equal_environments_are_asked_once_and_at_most_six(tmp_path):
    home = _install(tmp_path / "opt", "PV-7.0.0", probe=1)
    for pid in (4000001, 4000002):
        _process(tmp_path, pid, _running_env(home))
    assert _query(tmp_path).status == pvsession.UNREACHABLE
    assert len(_calls(home)) == 2  # once as running, once as installed
    (home / "prog" / "bin" / "calls.txt").unlink()
    for number in range(8):
        _process(tmp_path, 4000010 + number, _running_env(home, USE_VARPATH=str(number)))
    _query(tmp_path)
    assert len(_calls(home)) == pvsession.MAX_RUNNING + 1


def test_the_child_gets_nothing_of_the_viewers_environment(tmp_path, monkeypatch):
    home = _install(tmp_path / "opt", "PV-7.0.0", listing=LIST_TWO)
    running = _running_env(home)
    _process(tmp_path, 4000001, running)
    monkeypatch.setenv("VIEWER_ONLY", "1")
    before = dict(os.environ)
    environ = _environ(tmp_path, VIEWER_GIVEN="1")
    assert pvsession.query(environ, opt_dir=tmp_path / "opt", proc_dir=tmp_path / "proc").status == pvsession.DATASETS
    assert dict(os.environ) == before
    child = _child_env(home)
    assert set(child) - {"PWD", "SHLVL", "_", "OLDPWD"} == set(running)


def test_the_running_version_wins_over_a_newer_installed_one(tmp_path):
    newer = _install(tmp_path / "opt", "PV-360.3.7", listing=LIST_TWO)
    older = _install(tmp_path / "opt", "PV-360.3.6", listing=LIST_TWO)
    _process(tmp_path, 4000001, _running_env(older))
    assert _query(tmp_path).status == pvsession.DATASETS
    assert _calls(older) and not _calls(newer)


def test_a_failed_list_goes_on_to_the_next(tmp_path):
    _install(tmp_path / "opt", "PV-360.3.7", list_code=1)
    _install(tmp_path / "opt", "PV-360.3.6", listing=LIST_TWO)
    result = _query(tmp_path)
    assert result.status == pvsession.DATASETS
    assert "PV-360.3.7 (installed), list: exit code 1" in result.details


def test_no_dataset_ends_the_search_unless_a_later_running_one_has_some(tmp_path):
    installed = _install(tmp_path / "opt", "PV-360.3.7", listing=LIST_TWO)
    empty = _install(tmp_path / "a", "PV-1")
    full = _install(tmp_path / "b", "PV-2", listing=LIST_TWO)
    _process(tmp_path, 4000001, _running_env(empty))
    assert _query(tmp_path).status == pvsession.NO_DATASET
    assert not _calls(installed)
    _process(tmp_path, 4000002, _running_env(full))
    assert _query(tmp_path).status == pvsession.DATASETS
    assert not _calls(installed)


def test_the_time_limit_of_the_whole_query(tmp_path):
    for name in ("PV-1", "PV-2", "PV-3"):
        _install(tmp_path / "opt", name, sleep=30)
    began = time.monotonic()
    result = _query(tmp_path, timeout=10.0, limit=1.0)
    assert time.monotonic() - began < 8.0
    assert result.status == pvsession.UNREACHABLE
    assert "no answer within" in result.details and "time limit" in result.details
    assert pvsession.LIMIT == 30.0


def test_details_hold_the_code_and_last_line_but_no_value(tmp_path):
    home = _install(tmp_path / "opt", "PV-7.0.0", need="PV_UNKNOWN")
    result = _query(tmp_path)
    assert result.details == f"{home} (installed), probe: exit code 1: Cannot look up $HOME"
    assert str(tmp_path / "home") not in result.details


def test_a_listing_line_of_paravision_360():
    line = (
        "2;1.2.3;GUI;;MR;2;NOTIFY;/data/study one/12/pdata/1;2026-01-01T00:00:00,000-0500;"
        "LICENSE_ATTRIBUTE REQUEST_ATTR SysInfoClient\n"
    )
    assert pvsession.parse_ps_entries(line) == [{"path": "/data/study one", "scan_id": "12", "reco_id": "1"}]


def test_processes_that_differ_only_in_an_unknown_variable_are_both_asked(tmp_path):
    home = _install(tmp_path / "opt", "PV-360.3.6", listing=LIST_TWO, need="PV_UNKNOWN")
    _process(tmp_path, 4000001, _running_env(home))
    _process(tmp_path, 4000002, _running_env(home, PV_UNKNOWN="1"))
    result = _query(tmp_path)
    assert result.status == pvsession.DATASETS
    assert result.details.count("(running ParaVision), probe") == 2


def test_the_order_of_the_running_processes(tmp_path):
    home = _install(tmp_path / "opt", "PV-360.3.6")
    commands = {
        4000001: "-bash",
        4000002: "/usr/bin/xterm",
        4000003: "/usr/bin/java",
        4000004: f"{home}/prog/bin/scripts/tool",
        4000005: "parxserver",
        4000006: "/bin/tcsh",
        4000007: "",
    }
    for pid, command in commands.items():
        _process(tmp_path, pid, _running_env(home, PV_PID=str(pid)), command=command)
    found = pvsession._running_candidates(tmp_path / "proc")
    assert [int(c.env["PV_PID"]) - 4000000 for c in found] == [4, 5, 3, 7, 1, 2, 6]
