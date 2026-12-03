import os

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.tooling.local_directory import modify_local_file, read_local_file


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    config = tmp_path / "local-directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    return root


def test_reads_text_from_selected_directory(folder):
    (folder / "docs").mkdir()
    (folder / "docs" / "note.md").write_text("你好", encoding="utf-8")
    assert read_local_file({"path": "docs/note.md"})["text"] == "你好"


@pytest.mark.parametrize("path", ["../outside.txt", r"..\outside.txt", "/outside.txt", "C:/outside.txt", "file.txt:stream", "NUL.txt"])
def test_rejects_paths_outside_directory(folder, path):
    (folder.parent / "outside.txt").write_text("secret", encoding="utf-8")
    with pytest.raises(AppError):
        read_local_file({"path": path})


def test_rejects_hard_link_to_external_file(folder):
    external = folder.parent / "outside.txt"
    external.write_text("secret", encoding="utf-8")
    os.link(external, folder / "alias.txt")
    with pytest.raises(AppError):
        read_local_file({"path": "alias.txt"})
    with pytest.raises(AppError):
        modify_local_file({"path": "alias.txt", "text": "changed"})
    assert external.read_text(encoding="utf-8") == "secret"


def test_modify_existing_text_file(folder):
    target = folder / "note.md"
    target.write_text("original text", encoding="utf-8")
    assert modify_local_file({"path": "note.md", "text": "更新"})["bytes_written"] == 6
    assert target.read_text(encoding="utf-8") == "更新"


def test_modify_does_not_create_file(folder):
    with pytest.raises(AppError):
        modify_local_file({"path": "missing.txt", "text": "new"})
    assert not (folder / "missing.txt").exists()


def test_gateway_requires_agent_specific_read_grant(client, agent, folder):
    from app.services.tooling.local_directory import TOOL_NAME

    (folder / "note.txt").write_text("workspace", encoding="utf-8")
    created = client.post("/api/v1/tools", json={
        "name": TOOL_NAME, "execution_type": "builtin", "read_only": True,
        "input_schema": {
            "type": "object", "properties": {"path": {"type": "string"}},
            "required": ["path"], "additionalProperties": False,
        },
    })
    assert created.status_code == 201, created.text
    endpoint = f"/api/v1/agents/{agent['id']}/tools/{TOOL_NAME}/invoke"
    payload = {"arguments": {"path": "note.txt"}}
    assert client.post(endpoint, json=payload).json()["error_code"] == "policy_denied"
    assert client.patch(
        f"/api/v1/agents/{agent['id']}", json={"directory_guard_enabled": True},
    ).status_code == 200
    grant = client.post("/api/v1/policy-rules", json={
        "agent_id": agent["id"], "tool_name": TOOL_NAME, "effect": "allow",
    })
    assert grant.status_code == 201, grant.text
    outcome = client.post(endpoint, json=payload).json()
    assert outcome["status"] == "succeeded", outcome
    assert outcome["result"]["text"] == "workspace"
