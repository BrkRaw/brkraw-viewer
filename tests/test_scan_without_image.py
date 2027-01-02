"""A failed scan read distinguishes absent images from errors reading existing ones."""
from __future__ import annotations

from zipfile import ZipFile

import pytest

from brkraw_viewer.app.workers.protocol import LoadVolumeResult
from test_roi_timecourse import env  # noqa: F401
from test_underlay import uenv  # noqa: F401


@pytest.mark.parametrize("archive", [False, True], ids=["folder", "zip"])
@pytest.mark.parametrize("contents", ["no-reco", "metadata-only", "image"])
def test_scan_without_image(uenv, tmp_path, monkeypatch, archive, contents):
    members = ["39/acqp", "139/pdata/1/2dseq", "38/pdata/1/2dseq"]
    if contents != "no-reco":
        members.append("39/pdata/1/visu_pars")
    if contents == "image":
        members.append("39/pdata/1/2dseq")
    if archive:
        path = tmp_path / "study.zip"
        with ZipFile(path, "w") as study:
            for member in members:
                study.writestr("study/" + member, b"short")
    else:
        path = tmp_path / "study"
        for member in members:
            file = path / member
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"short")

    # A reader can offer R1 even when the scan has no pdata directory at all.
    uenv.state.dataset.path = path
    monkeypatch.setattr(uenv._worker, "submit", lambda request: None)
    uenv.action_select_scan(39)
    error = "'NoneType' object has no attribute 'get'"
    uenv._on_volume_result(LoadVolumeResult(
        job_id=uenv._viewer_job_id, shm_name=None, shape=(), dtype="", error=error))
    if contents == "image":
        assert uenv._view.status_text() == f"Load failed: {error}"
    else:
        assert uenv._view.status_text() == "Scan 39 has no image."
