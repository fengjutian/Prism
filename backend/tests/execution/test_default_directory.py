import json

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.tooling.workspace import default_directory
from app.services.tooling.workspace.local_directory import authorized_local_directory


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    config = tmp_path / "local-directory.txt"
    root = tmp_path / ".prism"
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(default_directory, "default_path", lambda: root)
    return config, root


def test_unrelated_missing_folder_does_not_block_default(client, agent, desktop, tmp_path):
    config, root = desktop
    config.write_text(json.dumps({"other": str(tmp_path / "gone")}), encoding="utf-8")
    with SessionLocal() as db:
        item = db.get(Agent, agent["id"])
        item.local_directory_access = "read"
        db.commit()
    assert client.post(f"/api/v1/agents/{agent['id']}/directory-grant").json()["valid"]
    with SessionLocal() as db:
        key = db.get(Agent, agent["id"]).local_directory_grant_key
        assert authorized_local_directory(key) == root


@pytest.mark.parametrize("access", ["read", "edit"])
def test_default_and_recreation(client, agent, desktop, access):
    config, root = desktop
    url = f"/api/v1/agents/{agent['id']}/directory-grant"
    with SessionLocal() as db:
        item = db.get(Agent, agent["id"])
        item.local_directory_access = access
        db.commit()
    config.write_text(json.dumps({"other": "D:/other"}), encoding="utf-8")
    assert client.post(url).json() == {"valid": True, "changed": True, "default": True, "path": str(root)}
    assert json.loads(config.read_text(encoding="utf-8"))["other"] == "D:/other"
    assert client.post(url).json()["changed"] is False
    root.rmdir()
    assert client.post(url).json()["valid"] is True
    assert root.is_dir()
    assert client.get(url).json() is True
    with SessionLocal() as db:
        assert db.get(Agent, agent["id"]).local_directory_access == access


def test_deny_never_creates_directory(client, agent, desktop):
    config, root = desktop
    assert not client.post(f"/api/v1/agents/{agent['id']}/directory-grant").json()["valid"]
    assert not config.exists() and not root.exists()


def test_expired_custom_directory_is_not_replaced(client, agent, desktop, tmp_path):
    config, root = desktop
    custom = tmp_path / "work"
    custom.mkdir()
    config.write_text(json.dumps({agent["id"]: str(custom)}), encoding="utf-8")
    url = f"/api/v1/agents/{agent['id']}"
    assert client.patch(url, json={"local_directory_access": "read"}).status_code == 200
    assert client.post(url + "/directory-grant").json()["valid"]
    custom.rmdir()
    assert client.post(url + "/directory-grant").json() == {
        "path": str(custom),
        "default": False,
        "changed": False,
        "valid": False,
    }
    assert not custom.exists() and not root.exists()
