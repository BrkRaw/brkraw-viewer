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


def _fake_pvcmd(folder: Path, *, probe: int = 0, listing: str = "", list_code: int = 0, sleep: int = 0) -> Path:
    """A ``pvcmd`` in ``folder``: records its environment and arguments, then answers."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "listing.txt").write_text(listing, encoding="utf-8")
    script = folder / "pvcmd"
    wait = f"sleep {sleep}\n" if sleep else ""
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
