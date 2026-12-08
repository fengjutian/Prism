"""工作目录浏览接口：列目录、内联图片、下载、授权边界、运行期间的本地改动。"""

from __future__ import annotations

import base64
import os
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Run

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "selected"
    root.mkdir()
    config = tmp_path / "local-directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    (root / "assets").mkdir()
    (root / "assets" / "base.css").write_text("body{}", encoding="utf-8")
    (root / "home.txt").write_text("home", encoding="utf-8")
    (root / "shot.png").write_bytes(PNG_1PX)
    return root


@pytest.fixture
def granted_agent(client, agent, folder):
    response = client.patch(f"/api/v1/agents/{agent['id']}", json={"local_directory_access": "read"})
    assert response.status_code == 200, response.text
    assert response.json()["local_directory_access"] == "read"
    return agent


def test_lists_root_with_directories_first(client, folder, granted_agent):
    response = client.get(f"/api/v1/agents/{granted_agent['id']}/workspace")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["root"] == "selected"
    assert body["path"] == "."
    names = [item["name"] for item in body["entries"]]
    assert names == ["assets", "home.txt", "shot.png"]
    assert body["entries"][0]["type"] == "dir"
    assert body["entries"][1]["size"] == 4


def test_lists_subdirectory(client, folder, granted_agent):
    response = client.get(f"/api/v1/agents/{granted_agent['id']}/workspace", params={"path": "assets"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] == "assets"
    assert [item["path"] for item in body["entries"]] == ["assets/base.css"]


def test_serves_image_inline(client, folder, granted_agent):
    response = client.get(
        f"/api/v1/agents/{granted_agent['id']}/workspace/content",
        params={"path": "shot.png"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == PNG_1PX


def test_non_image_is_attachment(client, folder, granted_agent):
    response = client.get(
        f"/api/v1/agents/{granted_agent['id']}/workspace/content",
        params={"path": "home.txt"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.content == b"home"


def test_download_flag_forces_attachment(client, folder, granted_agent):
    response = client.get(
        f"/api/v1/agents/{granted_agent['id']}/workspace/content",
        params={"path": "shot.png", "download": "true"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")


def test_rejects_path_traversal(client, folder, granted_agent):
    for path in ("../outside.txt", "C:/Windows/win.ini", "assets/../../outside.txt"):
        response = client.get(
            f"/api/v1/agents/{granted_agent['id']}/workspace/content",
            params={"path": path},
        )
        assert response.status_code == 422, (path, response.text)


def test_agent_without_grant_is_refused(client, folder, agent):
    response = client.get(f"/api/v1/agents/{agent['id']}/workspace")
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "policy_denied"


def test_grant_mismatch_is_conflict(client, folder, granted_agent, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    config = tmp_path / "local-directory.txt"
    config.write_text(str(other), encoding="utf-8")
    response = client.get(f"/api/v1/agents/{granted_agent['id']}/workspace")
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "conflict"


def _make_conversation(client, agent_id: str) -> str:
    response = client.post(f"/api/v1/agents/{agent_id}/conversations", json={"title": "本地改动"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _make_run(conversation_id: str, started: datetime, finished: datetime | None) -> str:
    run_id = f"run_{conversation_id[-8:]}"
    with SessionLocal() as db:
        db.add(
            Run(
                id=run_id,
                conversation_id=conversation_id,
                status="running" if finished is None else "succeeded",
                started_at=started,
                finished_at=finished,
            )
        )
        db.commit()
    return run_id


def test_lists_files_touched_during_latest_run(client, folder, granted_agent):
    conversation = _make_conversation(client, granted_agent["id"])
    started = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    run_id = _make_run(conversation, started, started + timedelta(seconds=30))

    inside = (started + timedelta(seconds=10)).timestamp()
    outside = (started - timedelta(hours=2)).timestamp()
    os.utime(folder / "home.txt", (inside, inside))
    os.utime(folder / "assets" / "base.css", (outside, outside))
    os.utime(folder / "shot.png", (outside, outside))

    response = client.get(
        f"/api/v1/agents/{granted_agent['id']}/workspace/changes",
        params={"conversation_id": conversation},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == run_id
    assert [item["path"] for item in body["entries"]] == ["home.txt"]
    assert body["entries"][0]["size"] == 4
    assert body["truncated"] is False


def test_changes_empty_without_a_run(client, folder, granted_agent):
    conversation = _make_conversation(client, granted_agent["id"])
    response = client.get(
        f"/api/v1/agents/{granted_agent['id']}/workspace/changes",
        params={"conversation_id": conversation},
    )
    assert response.status_code == 200, response.text
    assert response.json()["entries"] == []
    assert response.json()["run_id"] is None
