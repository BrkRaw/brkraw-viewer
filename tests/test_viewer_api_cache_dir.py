"""viewer_api.cache_dir(name): a validated sub-folder of the viewer cache folder."""

import pytest

from brkraw_viewer.app.controller.viewer_api import ViewerAPI
from brkraw_viewer.app.services import viewer_config


def _api():
    return ViewerAPI(None)


def _use_cache(monkeypatch, tmp_path):
    root = tmp_path / "cfg"
    root.mkdir()
    (root / "config.yaml").write_text("viewer:\n  cache:\n    path: mycache\n", encoding="utf-8")
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(root))
    return root


def test_cache_dir_is_created_inside_cache_folder(monkeypatch, tmp_path):
    root = _use_cache(monkeypatch, tmp_path)
    path = _api().cache_dir("fmri")
    assert path == viewer_config.resolve_cache_dir() / "fmri"
    assert path == root / "mycache" / "fmri"
    assert path.is_dir()
    assert _api().cache_dir("fmri") == path


@pytest.mark.parametrize("bad", ["", "a/b", "..", "a b", "x.y", "../x", 3, None])
def test_cache_dir_rejects_bad_names(monkeypatch, tmp_path, bad):
    root = _use_cache(monkeypatch, tmp_path)
    with pytest.raises(ValueError):
        _api().cache_dir(bad)
    assert not (root / "mycache").exists()
