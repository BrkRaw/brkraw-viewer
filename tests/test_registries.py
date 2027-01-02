"""Opening registry files while another viewer changes the record."""
from contextlib import contextmanager

import pytest

from brkraw_viewer.app.services import registry
from brkraw_viewer.app.services.registries import Registries
from brkraw_viewer.app.services.viewer_config import REGISTRY_PATH_ENV, registries_record_path


def _remove_at_record_lock(monkeypatch, file):
    record = registries_record_path()
    lock = registry.file_lock

    @contextmanager
    def after_removal(path, **kwargs):
        assert path == record
        with lock(path, **kwargs) as locked:
            # The other viewer removed the file just before handing over the lock.
            file.unlink()
            yield locked

    monkeypatch.setattr(registry, "file_lock", after_removal)


def test_record_chosen_keeps_waiting_if_file_disappears_before_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    file = tmp_path / "Lab.jsonl"
    monkeypatch.setenv(REGISTRY_PATH_ENV, str(file))
    lists = Registries()
    lists.switch(str(file))
    assert lists.waits_for_file

    file.touch()
    with monkeypatch.context() as patch:
        _remove_at_record_lock(patch, file)
        lists.record_chosen()
    assert not file.exists() and not registries_record_path().exists()
    assert lists.waits_for_file

    file.touch()
    lists.record_chosen()
    assert not lists.waits_for_file
    assert lists.current().name == "Lab"


@pytest.mark.parametrize("listed", [False, True])
def test_open_file_rechecks_before_recording_or_switching(tmp_path, monkeypatch, listed):
    monkeypatch.setenv("BRKRAW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv(REGISTRY_PATH_ENV, raising=False)
    file = tmp_path / "Lab.jsonl"
    file.write_bytes(b'{"path": "/study"}\n')
    lists = Registries()
    if listed:
        lists.open_file(file)
    current = lists.create("Original")
    record = registries_record_path()
    before = record.read_bytes()
    _remove_at_record_lock(monkeypatch, file)
    with pytest.raises(registry.RegistryUnusable) as error:
        lists.open_file(file)
    assert error.value.look.state == (registry.AWAY if listed else registry.NEW)
    assert not file.exists() and record.read_bytes() == before
    assert lists.current() == Registries().current() == current
