"""Layout sub-folders like the CLI; viewer_api.output_base / output_options (headless)."""
from types import SimpleNamespace

from brkraw.core import layout as layout_core

from brkraw_viewer.app.controller.dataset import DatasetController
from brkraw_viewer.app.controller.viewer_api import ViewerAPI

MAP_YAML = """\
__meta__:
  category: context_map
  layout_template: "%s"
bids:
  sub: {from: Subject.ID}
"""


def _controller(monkeypatch):
    controller = DatasetController()
    controller._loader = object()
    monkeypatch.setattr(
        layout_core,
        "load_layout_info_parts",
        lambda loader, scan_id, **kw: ({"Subject": {"ID": "s01"}}, {}),
    )
    return controller


def _render(monkeypatch, tmp_path, template):
    controller = _controller(monkeypatch)
    path = tmp_path / "m.yaml"
    path.write_text(MAP_YAML % template, encoding="utf-8")
    meta = controller.context_map_meta(str(path))["layout_template"]
    return controller.render_layout(1, 1, layout_entries=None, layout_template=meta, context_map=str(path))


def test_layout_template_keeps_subfolders(monkeypatch, tmp_path):
    assert _render(monkeypatch, tmp_path, "sub-{bids.sub}/func/sub-{bids.sub}_bold") == "sub-s01/func/sub-s01_bold"


def test_layout_template_rejects_parent_and_absolute(monkeypatch, tmp_path):
    assert _render(monkeypatch, tmp_path, "../x/{bids.sub}") == "_x_s01"
    assert _render(monkeypatch, tmp_path, "/abs/{bids.sub}") == "_abs_s01"


def test_convert_worker_creates_parent_folders(tmp_path):
    from brkraw_viewer.app.workers import convert_worker

    dest = tmp_path / "sub-01" / "func" / "a.nii.gz"
    assert not dest.parent.exists()
    # the saving loop creates the folder before to_filename; sidecar writer does too
    convert_worker._write_sidecars(
        SimpleNamespace(get_metadata=lambda *a, **k: {"k": 1}),
        scan_id=1, reco_id=1, output_paths=[str(dest)], sidecar_format="json", metadata_spec=None,
    )
    assert (tmp_path / "sub-01" / "func" / "a.json").exists()


class _Ds:
    selected_scan_id = 3
    selected_reco_id = 1


def _api(tmp_path, planned):
    ctl = SimpleNamespace(
        state=SimpleNamespace(dataset=_Ds()),
        dataset=SimpleNamespace(reco_entries=lambda sid: [(1, "r")]),
        _convert_output_dir=tmp_path,
        _convert_sidecar_enabled=True,
        _convert_sidecar_format="yaml",
        _refuse_external=lambda what: None,
    )
    calls = []

    def plan(**kw):
        calls.append(kw)
        return [str(kw["output_dir"] / planned)]

    ctl._plan_output_paths = plan
    api = ViewerAPI.__new__(ViewerAPI)
    api._ctl = ctl
    return api, calls


def test_output_base_default_and_subdir(tmp_path):
    api, calls = _api(tmp_path, "sub-01/func/a.nii.gz")
    assert api.output_base() == tmp_path / "sub-01" / "func" / "a"
    assert calls[-1]["scan_id"] == 3 and calls[-1]["reco_id"] == 1
    assert api.output_base(subdir="x") == tmp_path / "x" / "sub-01" / "func" / "a"
    abs_dir = tmp_path / "elsewhere"
    assert api.output_base(5, 2, subdir=str(abs_dir)) == abs_dir / "sub-01" / "func" / "a"
    assert calls[-1]["scan_id"] == 5 and calls[-1]["reco_id"] == 2


def test_output_options(tmp_path):
    api, _ = _api(tmp_path, "a.nii.gz")
    assert api.output_options() == {"sidecar": True, "sidecar_format": "yaml", "compress": True}
