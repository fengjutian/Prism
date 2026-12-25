from pathlib import Path

from app.core.config import Settings
from app.core.runtime_paths import default_database_url


def test_fresh_database_and_legacy_precedence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings().database_url == "sqlite:///./.runtime/database/agent_platform.db"
    assert Path(".runtime/database").is_dir()
    Path(".runtime/database/agent_platform.db").touch()
    Path("agent_platform.db").touch()
    assert default_database_url() == "sqlite:///./agent_platform.db"
    assert Settings().database_url == "sqlite:///./agent_platform.db"


def test_explicit_url_does_not_create_runtime(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    assert Settings().database_url == "sqlite:///:memory:"
    assert not Path(".runtime").exists()
