"""The volume TR: cycles as brkraw's resolver gives them; NPro x TR for SORDINO and ZTE, never the spoke TR.

The resolver is the real ``brkraw.api.shape_resolver``; only the dataset nodes it reads are made here.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from brkraw import api as brkapi
from brkraw.core.parameters import Parameters

from test_hook_frames import env  # noqa: F401  (fixture: controller + worker)
from brkraw_viewer.app.controller.dataset import DatasetController
from brkraw_viewer.core import volume_tr as volume_tr_mod
from brkraw_viewer.core.volume_tr import SOURCE_CYCLES, SOURCE_NPRO, SOURCE_NPRO_OLD, volume_tr


class _Node:
    """A scan or reco node as brkraw's resolver reads it: parsed parameter files by name."""

    def __init__(self, **files):
        self._cache = {}
        for name, params in files.items():
            setattr(self, name, True)
            setattr(self, "file_" + name, params)

    def _full_path(self, name):
        return name


def _scan(method=None, scan_time=860000.0, cycles=430, spoke=0.625):
    visu = {"VisuAcqScanTime": scan_time, "VisuAcqRepetitionTime": spoke, "VisuFGOrderDescDim": 0}
    if cycles is not None:
        visu.update(VisuFGOrderDescDim=1, VisuFGOrderDesc=[(cycles, "FG_CYCLE", "<>", 0, 0)])
    scan = _Node() if method is None else _Node(method=method)
    scan.avail = {1: _Node(visu_pars=visu)}
    return scan


EPI = {"Method": "Bruker:EPI", "PVM_RepetitionTime": 2000.0}
SORDINO = {"Method": "<User:sordino>", "NPro": 3200, "PVM_RepetitionTime": 0.625}


def test_the_resolver_gives_the_cycle_as_a_mapping():
    cycle = brkapi.shape_resolver.resolve(_scan(EPI), reco_id=1)["objs"].cycle
    assert cycle == {"num_cycles": 430, "time_step": 2000.0, "unit": "msec"}


def test_epi_volume_tr_is_scan_time_over_cycles():
    assert volume_tr(_scan(EPI), 1) == (pytest.approx(2.0), SOURCE_CYCLES, False)


def test_segmented_epi_is_not_the_tr_of_one_shot():
    scan = _scan({"Method": "Bruker:EPI", "PVM_RepetitionTime": 500.0}, spoke=500.0)
    assert volume_tr(scan, 1)[:2] == (pytest.approx(2.0), SOURCE_CYCLES)


def test_sordino_volume_tr_is_npro_times_tr_from_parsed_parameters():
    method = Parameters(b"##TITLE=Parameter List\n##JCAMPDX=4.24\n##$Method=<User:sordino>\n"
                        b"##$NPro=3200\n##$PVM_RepetitionTime=0.625\n##END=\n")
    assert volume_tr(_scan(method), 1) == (pytest.approx(2.0), SOURCE_NPRO, True)


def test_zte_volume_tr_without_cycles():
    scan = _scan({"Method": "Bruker:ZTE", "NPro": 2000, "PVM_RepetitionTime": 1.0}, cycles=None)
    assert volume_tr(scan, 1) == (pytest.approx(2.0), SOURCE_NPRO, True)


def test_old_scan_with_repetition_time_only():
    scan = _scan({"Method": "<User:SORDINO>", "NPro": 1000, "RepetitionTime": 1.5}, cycles=None)
    assert volume_tr(scan, 1) == (pytest.approx(1.5), SOURCE_NPRO_OLD, True)
    assert SOURCE_NPRO_OLD == "NPro x RepetitionTime"


def test_pvm_repetition_time_counts_over_repetition_time():
    scan = _scan(dict(SORDINO, RepetitionTime=9.0))
    assert volume_tr(scan, 1)[:2] == (pytest.approx(2.0), SOURCE_NPRO)


def test_missing_npro_takes_the_cycle_rule_and_else_none():
    method = {"Method": "Bruker:ZTE", "PVM_RepetitionTime": 0.625}
    assert volume_tr(_scan(method), 1) == (pytest.approx(2.0), SOURCE_CYCLES, True)
    assert volume_tr(_scan(method, cycles=None), 1) == (None, None, True)


def test_a_scan_without_the_information_is_silent(caplog):
    with caplog.at_level(logging.WARNING):
        assert volume_tr(_scan(EPI, cycles=None), 1) == (None, None, False)
        assert volume_tr(_scan(None), 1) == (None, None, False)  # no method file
    assert not caplog.records


def test_an_error_of_the_code_is_logged(monkeypatch, caplog):
    def broken(scan, reco_id):
        return {"objs": SimpleNamespace(cycle={"wrong": 1})}

    monkeypatch.setattr(volume_tr_mod.brkapi.shape_resolver, "resolve", broken)
    with caplog.at_level(logging.WARNING):
        assert volume_tr(_scan(EPI), 1)[0] is None
    assert "cycles" in caplog.text


def _show(env, scan):  # noqa: F811
    env.dataset.get_scan = lambda sid: scan
    env._volume_tr_cache = {}


@pytest.mark.parametrize("method, source", [(EPI, SOURCE_CYCLES), (SORDINO, SOURCE_NPRO)])
def test_controller_and_info_panel(env, method, source):  # noqa: F811
    _show(env, _scan(method, spoke=method["PVM_RepetitionTime"]))
    assert env.viewer_api.repetition_time == pytest.approx(2.0)
    assert env.viewer_api.repetition_time_source() == source
    assert env._tr_status() == ("2000 ms", source)


def test_family_without_volume_tr_never_shows_the_spoke_tr(env):  # noqa: F811
    _show(env, _scan({"Method": "Bruker:ZTE", "PVM_RepetitionTime": 0.625}, cycles=None))
    assert env.viewer_api.repetition_time is None
    assert env._tr_status() == ("-", "")


@pytest.mark.parametrize("method, listed, shown", [
    (SORDINO, [0.625], "2000"),
    ({"Method": "Bruker:ZTE", "PVM_RepetitionTime": 0.625}, [0.625], "-"),
    (EPI, [2000.0], "2000"),
])
def test_scan_tree_tr_column(method, listed, shown):
    ctrl = DatasetController()
    ctrl._loader = object()
    ctrl._scans[1] = _scan(method, cycles=None)
    assert ctrl._tree_tr(1, method["Method"], listed) == shown


@pytest.mark.parametrize("method, shown", [
    (SORDINO, "2000"),
    ({"Method": "Bruker:ZTE", "PVM_RepetitionTime": 0.625}, "-"),
    (EPI, 2000.0),
])
def test_params_tab_tr(method, shown, monkeypatch):
    listed = method["PVM_RepetitionTime"]
    monkeypatch.setattr(brkapi.info_resolver, "scan",
                        lambda scan: {"Method": method["Method"], "TR (ms)": listed})
    ctrl = DatasetController()
    ctrl._loader = object()
    ctrl._scans[1] = _scan(method, cycles=None)
    assert ctrl.params_summary(1)["TR (ms)"] == shown
