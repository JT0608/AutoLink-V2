import pytest


@pytest.fixture(autouse=True)
def isolate_sessions(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOLINK_DB", str(tmp_path / "isolated.sqlite"))
