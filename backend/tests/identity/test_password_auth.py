"""用户名密码登录：登录、会话鉴权、退出吊销。"""

from __future__ import annotations

from app.core.security import hash_password
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Membership, User


def _create_local_admin(username: str = "alice", password: str = "correct-horse-1") -> str:
    token = set_tenant(DEFAULT_TENANT)
    try:
        with SessionLocal() as db:
            user = User(
                subject=f"local:{username}",
                display_name=username,
                auth_source="local",
                password_hash=hash_password(password),
                is_platform_admin=True,
                tenant_id=DEFAULT_TENANT,
            )
            db.add(user)
            db.flush()
            db.add(Membership(subject=user.subject, role="admin", tenant_id=DEFAULT_TENANT))
            db.commit()
            db.refresh(user)
            return user.id
    finally:
        reset_tenant(token)


def test_password_login_and_me(client):
    _create_local_admin()

    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "correct-horse-1"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    assert token.startswith("sess_")
    assert response.json()["token_type"] == "bearer"

    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["auth_method"] == "password"
    assert body["key_id"] == "local:alice"
    assert body["role"] == "admin"
    assert body["platform_admin"] is True


def test_password_auth_uses_sqlite_writer_for_stale_heartbeat(client, monkeypatch):
    _create_local_admin()
    login = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "correct-horse-1"},
    )
    token = login.json()["access_token"]

    from app.services.identity import password_auth

    touched: list[str] = []
    monkeypatch.setattr(
        password_auth,
        "touch_password_session_last_used",
        lambda session_id, _used_at: touched.append(session_id) or True,
    )

    response = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert len(touched) == 1


def test_password_auth_does_not_fail_when_heartbeat_fails(client, monkeypatch):
    _create_local_admin()
    login = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "correct-horse-1"},
    )
    token = login.json()["access_token"]

    from app.services.identity import password_auth

    def fail_heartbeat(_session_id, _used_at):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(password_auth, "touch_password_session_last_used", fail_heartbeat)

    response = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200


def test_password_login_rejects_wrong_password(client):
    _create_local_admin()

    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "wrong-password"},
    )
    assert response.status_code == 401
    assert "用户名或密码" in response.json()["error"]["message"]


def test_password_logout_revokes_session(client):
    _create_local_admin()
    login = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "correct-horse-1"},
    )
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/v1/me", headers=headers).status_code == 200
    assert client.post("/api/v1/auth/password/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/me", headers=headers).status_code == 401


def test_admin_can_reset_user_password(client):
    user_id = _create_local_admin()

    response = client.post(f"/api/v1/users/{user_id}/password", json={"password": "new-password-2"})
    assert response.status_code == 204, response.text

    old = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "correct-horse-1"},
    )
    assert old.status_code == 401
    new = client.post(
        "/api/v1/auth/password/login",
        json={"username": "alice", "password": "new-password-2"},
    )
    assert new.status_code == 200


def test_create_user_with_password_can_login(client):
    created = client.post(
        "/api/v1/users",
        json={"display_name": "Bob", "subject": "bob", "password": "bob-password-1"},
    )
    assert created.status_code == 201, created.text

    login = client.post(
        "/api/v1/auth/password/login",
        json={"username": "bob", "password": "bob-password-1"},
    )
    assert login.status_code == 200, login.text
