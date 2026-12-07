"""首启向导。

守住四条边界：

1. **未初始化时能走通**：没有凭据也能设初始管理员并拿到会话；
2. **初始化后同一个端点必须拒绝**（409）——这是免认证端点，
   少判一次就是未授权提权；
3. **弱密码被拒**（≥8 位）；
4. **状态端点免认证**：没登录也要能问「初始化了没」。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import AuditLog, Membership, User


@pytest.fixture(autouse=True)
def _clean_setup_state():
    """每个用例前后把「未初始化」这个前提摆平。

    平台默认不再建引导账号（`BOOTSTRAP_ADMIN_PASSWORD` 默认为空），
    但测试库里可能残留别的用例建出来的 admin membership。
    """
    with SessionLocal() as db:
        db.query(Membership).filter(Membership.role == "admin").delete(synchronize_session=False)
        db.query(User).filter(User.subject.like("local:%")).delete(synchronize_session=False)
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(Membership).filter(Membership.role == "admin").delete(synchronize_session=False)
        db.query(User).filter(User.subject.like("local:%")).delete(synchronize_session=False)
        db.commit()


# ---------------------------------------------------------------------------
# 1. 状态
# ---------------------------------------------------------------------------


def test_status_is_readable_without_authentication(client):
    """状态端点免认证：没登录也要能问。"""
    response = client.get("/api/v1/setup/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["initialized"] is False
    assert "bootstrap_password_is_default" in body


def test_status_reports_initialized_after_setup(client):
    client.post("/api/v1/setup/admin", json={"username": "admin", "password": "sup3rsecret"})
    body = client.get("/api/v1/setup/status").json()
    assert body["initialized"] is True


def test_status_flags_the_default_password(client, monkeypatch):
    """显式把口令设成 admin 时要如实报出来。"""
    monkeypatch.setattr(settings, "bootstrap_admin_password", "admin")
    body = client.get("/api/v1/setup/status").json()
    assert body["bootstrap_password_is_default"] is True


# ---------------------------------------------------------------------------
# 2. 设置初始管理员
# ---------------------------------------------------------------------------


def test_creating_the_initial_admin_returns_a_usable_session(client):
    response = client.post("/api/v1/setup/admin", json={"username": "admin", "password": "sup3rsecret"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["access_token"].startswith("sess_")

    # 这个会话真的能用
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200, me.text


def test_creating_the_initial_admin_twice_is_refused(client):
    """⚠️ 免认证端点：初始化之后必须拒绝，否则是未授权提权。"""
    first = client.post("/api/v1/setup/admin", json={"username": "admin", "password": "sup3rsecret"})
    assert first.status_code == 201, first.text

    second = client.post("/api/v1/setup/admin", json={"username": "attacker", "password": "sup3rsecret"})
    assert second.status_code == 409, second.text


def test_concurrent_setup_creates_only_one_admin(client):
    def create(username: str) -> int:
        return client.post(
            "/api/v1/setup/admin", json={"username": username, "password": "sup3rsecret"}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(create, ("first-admin", "second-admin")))
    assert results == [201, 409]


def test_weak_password_is_rejected(client):
    response = client.post("/api/v1/setup/admin", json={"username": "admin", "password": "short"})
    assert response.status_code == 422, response.text


def test_empty_username_is_rejected(client):
    response = client.post("/api/v1/setup/admin", json={"username": "   ", "password": "sup3rsecret"})
    assert response.status_code == 422, response.text


def test_creating_the_initial_admin_is_audited(client):
    client.post("/api/v1/setup/admin", json={"username": "admin", "password": "sup3rsecret"})
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "setup.admin_created")).all()
        assert len(logs) == 1
        assert logs[0].decision == "allow"


def test_initial_admin_gets_admin_membership(client):
    client.post("/api/v1/setup/admin", json={"username": "admin", "password": "sup3rsecret"})
    with SessionLocal() as db:
        memberships = db.scalars(select(Membership)).all()
        assert any(item.role == "admin" for item in memberships)
