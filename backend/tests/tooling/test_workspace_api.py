"""工作目录浏览接口：列目录、内联图片、下载、授权边界。"""

from __future__ import annotations

import base64

import pytest

from app.core.config import settings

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
    response = client.get(
        f"/api/v1/agents/{granted_agent['id']}/workspace", params={"path": "assets"}
    )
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
