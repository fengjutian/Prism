"""个人资料与个人头像：读取、改名/邮箱、上传/读取/删除头像与校验。

这一组端点的关键不变量是「只作用在自己身上」和「按人存，不按凭据存」：
同一个人换一把密钥登录，看到的必须是同一份资料和同一张脸。
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from app.core.config import settings


def _png(width: int = 2, height: int = 2) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (30, 120, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


def _upload(client, data: bytes, filename: str = "me.png", mime: str = "image/png"):
    return client.put("/api/v1/me/avatar", files={"file": (filename, data, mime)})


def _avatar_dir(user_id: str) -> Path:
    return Path(settings.artifact_dir) / "avatars" / "users" / "default" / user_id


def test_read_profile(client):
    body = client.get("/api/v1/me/profile").json()
    assert body["id"]
    assert body["name"]
    assert body["email"] == ""
    assert body["role"] == "admin"
    assert body["auth_method"] == "api_key"
    assert body["auth_source"] == "api_key"
    assert body["platform_admin"] is False
    assert body["avatar_sha256"] is None


def test_update_name_and_email(client):
    first = client.get("/api/v1/me/profile").json()

    response = client.patch("/api/v1/me/profile", json={"name": "冯工", "email": "feng@example.com"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "冯工"
    assert body["email"] == "feng@example.com"
    # 其它字段不受影响
    assert body["id"] == first["id"]
    assert body["role"] == first["role"]

    # 读回来是同一份（不是只改了响应）
    assert client.get("/api/v1/me/profile").json()["name"] == "冯工"


def test_partial_update_leaves_other_field_alone(client):
    client.patch("/api/v1/me/profile", json={"name": "冯工", "email": "feng@example.com"})
    body = client.patch("/api/v1/me/profile", json={"name": "Feng"}).json()
    assert body["name"] == "Feng"
    assert body["email"] == "feng@example.com"


def test_empty_email_clears_it(client):
    client.patch("/api/v1/me/profile", json={"email": "feng@example.com"})
    body = client.patch("/api/v1/me/profile", json={"email": ""}).json()
    assert body["email"] == ""


def test_empty_patch_is_a_noop(client):
    before = client.get("/api/v1/me/profile").json()
    response = client.patch("/api/v1/me/profile", json={})
    assert response.status_code == 200
    after = response.json()
    assert after["name"] == before["name"]
    assert after["email"] == before["email"]


def test_reject_invalid_profile_fields(client):
    assert client.patch("/api/v1/me/profile", json={"name": "   "}).status_code == 422
    assert client.patch("/api/v1/me/profile", json={"name": "x" * 121}).status_code == 422
    assert client.patch("/api/v1/me/profile", json={"email": "not-an-email"}).status_code == 422


def test_profile_update_is_audited(client):
    client.patch("/api/v1/me/profile", json={"name": "冯工"})
    logs = client.get("/api/v1/audit-logs", params={"action": "user.profile.update"}).json()
    assert logs["total"] == 1


def test_upload_and_read_avatar(client):
    me = client.get("/api/v1/me/profile").json()
    data = _png()
    response = _upload(client, data)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["avatar_sha256"]
    # 上传接口返回的就是最新资料，前端不必再读一次
    assert client.get("/api/v1/me/profile").json()["avatar_sha256"] == body["avatar_sha256"]

    fetched = client.get("/api/v1/me/avatar")
    assert fetched.status_code == 200
    assert fetched.content == data
    assert fetched.headers["content-type"] == "image/png"

    etag = fetched.headers["etag"]
    assert body["avatar_sha256"] in etag
    cached = client.get("/api/v1/me/avatar", headers={"If-None-Match": etag})
    assert cached.status_code == 304

    # 文件落在 users 前缀下，不会和 Agent 头像混在一起
    assert len(list(_avatar_dir(me["id"]).iterdir())) == 1


def test_replace_avatar_removes_old_file(client):
    me = client.get("/api/v1/me/profile").json()
    first, second = _png(2, 2), _png(3, 3)
    assert _upload(client, first).status_code == 200
    assert _upload(client, second).status_code == 200

    assert len(list(_avatar_dir(me["id"]).iterdir())) == 1, "换头像应删掉旧文件"
    assert client.get("/api/v1/me/avatar").content == second


def test_delete_avatar(client):
    assert _upload(client, _png()).status_code == 200
    assert client.delete("/api/v1/me/avatar").status_code == 204
    assert client.get("/api/v1/me/avatar").status_code == 404
    assert client.get("/api/v1/me/profile").json()["avatar_sha256"] is None
    # 没有头像时删除也是 204（幂等）
    assert client.delete("/api/v1/me/avatar").status_code == 204


def test_reject_svg_and_unknown_bytes(client):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert _upload(client, svg, "me.svg", "image/svg+xml").status_code == 415
    assert _upload(client, b"not an image").status_code == 415


def test_reject_oversized_file(client):
    oversized = b"\x89PNG\r\n\x1a\n" + b"0" * (settings.avatar_max_bytes + 10)
    assert _upload(client, oversized).status_code == 413


def test_reject_huge_dimensions(client):
    assert _upload(client, _png(5000, 1)).status_code == 422


def test_avatar_upload_is_audited(client):
    assert _upload(client, _png()).status_code == 200
    logs = client.get("/api/v1/audit-logs", params={"action": "user.avatar.update"}).json()
    assert logs["total"] == 1


def test_avatar_belongs_to_the_person_not_the_key(client, make_key):
    """换一把密钥 = 另一个人，不该看到我的头像。"""
    me = client.get("/api/v1/me/profile").json()
    assert _upload(client, _png()).status_code == 200

    other_key = make_key("admin")
    other_headers = {"Authorization": f"Bearer {other_key}"}

    other = client.get("/api/v1/me/profile", headers=other_headers).json()
    assert other["id"] != me["id"]
    assert other["avatar_sha256"] is None
    assert client.get("/api/v1/me/avatar", headers=other_headers).status_code == 404
