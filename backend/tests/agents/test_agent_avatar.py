"""Agent 自定义头像：上传、读取、替换、删除与校验。"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from app.core.config import settings


def _png(width: int = 2, height: int = 2) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (30, 120, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


def _upload(client, agent_id: str, data: bytes, filename: str = "a.png", mime: str = "image/png"):
    return client.put(
        f"/api/v1/agents/{agent_id}/avatar",
        files={"file": (filename, data, mime)},
    )


def _avatar_dir(agent_id: str) -> Path:
    return Path(settings.artifact_dir) / "avatars" / "default" / agent_id


def test_upload_and_read_avatar(client, agent):
    data = _png()
    response = _upload(client, agent["id"], data)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["avatar_sha256"]
    assert body["avatar_content_type"] == "image/png"

    fetched = client.get(f"/api/v1/agents/{agent['id']}/avatar")
    assert fetched.status_code == 200
    assert fetched.content == data
    assert fetched.headers["content-type"] == "image/png"
    etag = fetched.headers["etag"]
    assert body["avatar_sha256"] in etag

    cached = client.get(
        f"/api/v1/agents/{agent['id']}/avatar", headers={"If-None-Match": etag}
    )
    assert cached.status_code == 304

    assert len(list(_avatar_dir(agent["id"]).iterdir())) == 1


def test_replace_avatar_removes_old_file(client, agent):
    first = _png(2, 2)
    second = _png(3, 3)
    assert _upload(client, agent["id"], first).status_code == 200
    assert _upload(client, agent["id"], second).status_code == 200

    files = list(_avatar_dir(agent["id"]).iterdir())
    assert len(files) == 1, "换头像应删掉旧文件，而不是越堆越多"
    assert client.get(f"/api/v1/agents/{agent['id']}/avatar").content == second


def test_delete_avatar(client, agent):
    assert _upload(client, agent["id"], _png()).status_code == 200
    assert client.delete(f"/api/v1/agents/{agent['id']}/avatar").status_code == 204
    assert client.get(f"/api/v1/agents/{agent['id']}/avatar").status_code == 404
    # 没有头像时列表里 avatar_sha256 为空
    agent_body = client.get(f"/api/v1/agents/{agent['id']}").json()
    assert agent_body["avatar_sha256"] is None


def test_reject_svg_and_unknown_bytes(client, agent):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert _upload(client, agent["id"], svg, "a.svg", "image/svg+xml").status_code == 415
    assert _upload(client, agent["id"], b"not an image").status_code == 415


def test_reject_oversized_file(client, agent):
    oversized = b"\x89PNG\r\n\x1a\n" + b"0" * (settings.avatar_max_bytes + 10)
    assert _upload(client, agent["id"], oversized).status_code == 413


def test_reject_huge_dimensions(client, agent):
    # 小体积、超大边长：解压炸弹的典型形态
    data = _png(5000, 1)
    response = _upload(client, agent["id"], data)
    assert response.status_code == 422


def test_avatar_requires_write_permission(client, agent, make_key):
    viewer = make_key("viewer")
    response = client.put(
        f"/api/v1/agents/{agent['id']}/avatar",
        files={"file": ("a.png", _png(), "image/png")},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403

    # 读只需要 read
    assert _upload(client, agent["id"], _png()).status_code == 200
    assert (
        client.get(
            f"/api/v1/agents/{agent['id']}/avatar",
            headers={"Authorization": f"Bearer {viewer}"},
        ).status_code
        == 200
    )


def test_avatar_is_tenant_scoped(client, agent, tenant_key):
    assert _upload(client, agent["id"], _png()).status_code == 200
    other = tenant_key("tenant-avatar")
    assert (
        client.get(
            f"/api/v1/agents/{agent['id']}/avatar",
            headers={"Authorization": f"Bearer {other}"},
        ).status_code
        == 404
    )


def test_avatar_upload_is_audited(client, agent):
    assert _upload(client, agent["id"], _png()).status_code == 200
    logs = client.get("/api/v1/audit-logs", params={"action": "agent.avatar.update"}).json()
    assert logs["total"] == 1
