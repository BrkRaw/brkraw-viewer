"""The volume TR: cycles as brkraw's resolver gives them; NPro x TR for SORDINO and ZTE, never the spoke TR.

The resolver is the real ``brkraw.api.shape_resolver``; only the dataset nodes it reads are made here.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pytest
from brkraw import api as brkapi
from brkraw.core.parameters import Parameters

from test_hook_frames import env  # noqa: F401  (fixture: controller + worker)
from test_paint_tool_gui import gui  # noqa: F401  (real Tk window)
from brkraw_viewer.app.controller.dataset import DatasetController
from brkraw_viewer.core import niftiinfo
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
EPI_METHODS = ("EPI", "Bruker:EPI", "User:v1_EPI_fMRI_2stim")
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


@pytest.mark.parametrize("name", EPI_METHODS)
@pytest.mark.parametrize("cycles, seconds, shown", [(None, None, "-"), (1, None, "-"), (430, 2.0, "2000")])
def test_segmented_epi_volume_timing(env, monkeypatch, name, cycles, seconds, shown):  # noqa: F811
    method = Parameters(
        (f"##TITLE=Parameter List\n##JCAMPDX=4.24\n##$Method=<{name}>\n"
         "##$NSegments=4\n##$PVM_RepetitionTime=450\n##END=\n").encode("ascii")
    )
    scan = _scan(method, cycles=cycles, spoke=450.0)
    _show(env, scan)
    source = SOURCE_CYCLES if seconds is not None else None
    assert env.viewer_api.repetition_time == seconds
    assert env.viewer_api.repetition_time_source() == source
    assert env._tr_status() == (("2000 ms", source) if seconds else ("-", ""))

    listed = {"Method": name, "TR (ms)": 450.0}
    monkeypatch.setattr(brkapi.info_resolver, "scan", lambda scan: listed)
    env.dataset._scan_info = {1: listed}
    env.dataset._loader = object()
    assert env.dataset.scan_rows()[0]["tr"] == shown
    assert env.dataset.params_summary(1)["TR (ms)"] == shown


@pytest.mark.parametrize("method", [
    *(dict(EPI, Method=name, NSegments=1) for name in EPI_METHODS),
    {"Method": "Bruker:RARE", "NSegments": 4},
    None,
])
def test_ordinary_single_volume_keeps_listed_tr(env, method):  # noqa: F811
    _show(env, _scan(method, cycles=None, spoke=1500.0))
    assert env.viewer_api.repetition_time == pytest.approx(1.5)
    assert env.dataset._tree_tr(1, method["Method"] if method else "Bruker:EPI", [1500.0]) == "1500"


def test_unreadable_method_keeps_existing_fallbacks(env, monkeypatch):  # noqa: F811
    def unreadable(scan):
        raise OSError("unreadable method")

    scan = _scan(cycles=None, spoke=1500.0)
    monkeypatch.setattr(_Node, "file_method", property(unreadable), raising=False)
    _show(env, scan)
    assert env.viewer_api.repetition_time is None
    assert env.dataset._tree_tr(1, "Bruker:EPI", [1500.0]) == "1500"


def _nifti(path, unit, spacing):
    img = nib.Nifti1Image(np.zeros((6, 5, 4, 3), dtype=np.float32), np.eye(4))
    img.header.set_zooms((1, 1, 1, spacing))
    img.header.set_xyzt_units("mm", unit)
    nib.save(img, str(path))


@pytest.mark.parametrize("unit, spacing", [("sec", 1.5), ("msec", 1500), ("usec", 1500000), ("unknown", 1.5)])
def test_nifti_time_in_seconds(tmp_path, unit, spacing):
    path = tmp_path / "series.nii"
    _nifti(path, unit, spacing)
    info = niftiinfo.read_info(path)
    assert info.tr == pytest.approx(1.5)
    assert info.tr_source == "pixdim[4]"


@pytest.mark.parametrize("unit", ["hz", "ppm", "rads"])
def test_frequency_has_no_tr_but_a_sidecar_still_wins(tmp_path, unit):
    path = tmp_path / "spectrum.nii"
    _nifti(path, unit, 42)
    info = niftiinfo.read_info(path)
    assert info.tr is None and info.tr_source is None
    path.with_suffix(".json").write_text('{"RepetitionTime": 2.5}')
    info = niftiinfo.read_info(path)
    assert info.tr == 2.5 and info.tr_source == "sidecar"


def test_nifti_timing_in_the_window_and_api(gui, tmp_path):  # noqa: F811
    ctrl = gui.ctrl
    for unit, spacing in [("sec", 1.5), ("msec", 1500), ("usec", 1500000), ("hz", 42)]:
        path = tmp_path / f"{unit}.nii"
        _nifti(path, unit, spacing)
        ctrl.open_nifti_file(path)
        ctrl.nifti_show(path)
        gui.root.update()
        if unit == "hz":
            assert gui.win.nifti_nav.status_panel.value_of("TR") == "-"
            assert ctrl.viewer_api.repetition_time is None
        else:
            assert gui.win.nifti_nav.status_panel.value_of("TR") == "1.5 s"
            assert ctrl.viewer_api.repetition_time == pytest.approx(1.5)


@pytest.mark.parametrize("image", ["nifti", "derived"])
def test_template_without_timing_clears_the_scan_tr(gui, tmp_path, image):  # noqa: F811
    ctrl = gui.ctrl
    _show(ctrl, _scan(EPI))
    assert ctrl.viewer_api.repetition_time == pytest.approx(2.0)
    data = np.ones((6, 5, 4))
    if image == "nifti":
        path = tmp_path / "template.nii"
        nib.save(nib.Nifti1Image(data, np.eye(4)), str(path))
        ctrl.open_nifti_file(path)
        ctrl.nifti_show(path)
    else:
        ctrl.viewer_api.show_derived(data, np.eye(4), name="Template")
    gui.root.update()
    assert gui.win.sidebar.status_panel.value_of("TR") == "-"
    assert ctrl.viewer_api.repetition_time is None
    assert ctrl.viewer_api.repetition_time_source() is None
