"""成员邀请：创建、列表、撤销、接受，以及权限/过期/一次性边界。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.security import hash_password
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Membership, MembershipInvitation, User

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


def _create_user(username: str, password: str = "correct-horse-1") -> str:
    token = set_tenant(DEFAULT_TENANT)
    try:
        with SessionLocal() as db:
            user = User(
                subject=f"local:{username}",
                display_name=username,
                auth_source="local",
                password_hash=hash_password(password),
                tenant_id=DEFAULT_TENANT,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            return user.id
    finally:
        reset_tenant(token)


def _login(client, username: str, password: str = "correct-horse-1") -> str:
    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_create_and_list_invitation(client):
    response = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "bob@example.com", "role": "developer"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token"].startswith("inv_")
    assert body["status"] == "pending"
    assert body["role"] == "developer"
    assert body["provider"] == "oidc"

    listing = client.get("/api/v1/memberships/invitations")
    assert listing.status_code == 200
    items = listing.json()
    assert len(items) == 1
    assert items[0]["email"] == "bob@example.com"
    # 列表永远不回传令牌
    assert "token" not in items[0]


def test_accept_invitation_grants_the_role(client):
    _create_user("bob")
    invite = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "bob@example.com", "role": "developer"},
    ).json()

    token = _login(client, "bob")
    accepted = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": invite["token"]},
        headers=H(token),
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["subject"] == "local:bob"
    assert body["role"] == "developer"

    # 成员关系生效：同一个人的下一次请求拿到 developer
    me = client.get("/api/v1/me", headers=H(token))
    assert me.status_code == 200
    assert me.json()["role"] == "developer"

    # 一次性：重复接受被拒
    again = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": invite["token"]},
        headers=H(token),
    )
    assert again.status_code == 422


def test_accepting_does_not_escalate_an_existing_member(client):
    _create_user("carol")
    with SessionLocal() as db:
        db.add(Membership(subject="local:carol", role="viewer", tenant_id=DEFAULT_TENANT))
        db.commit()

    invite = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "carol@example.com", "role": "admin"},
    ).json()
    token = _login(client, "carol")
    response = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": invite["token"]},
        headers=H(token),
    )
    assert response.status_code == 200
    # 已有角色不被邀请提升
    assert response.json()["role"] == "viewer"


def test_expired_invitation_is_rejected(client):
    _create_user("dave")
    invite = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "dave@example.com", "role": "viewer"},
    ).json()
    with SessionLocal() as db:
        row = db.get(MembershipInvitation, invite["id"])
        row.expires_at = datetime.now(UTC) - timedelta(hours=1)
        db.commit()

    token = _login(client, "dave")
    response = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": invite["token"]},
        headers=H(token),
    )
    assert response.status_code == 422
    assert "过期" in response.json()["error"]["message"]


def test_revoked_invitation_cannot_be_accepted(client):
    _create_user("erin")
    invite = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "erin@example.com", "role": "viewer"},
    ).json()
    assert client.delete(f"/api/v1/memberships/invitations/{invite['id']}").status_code == 204

    token = _login(client, "erin")
    response = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": invite["token"]},
        headers=H(token),
    )
    assert response.status_code == 404


def test_api_key_cannot_accept_an_invitation(client):
    invite = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "frank@example.com", "role": "viewer"},
    ).json()
    # 共用 client 走的是 admin API Key
    response = client.post(
        "/api/v1/auth/invitations/accept", json={"token": invite["token"]},
    )
    assert response.status_code == 422
    assert "登录身份" in response.json()["error"]["message"]


def test_viewer_cannot_create_invitations(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/memberships/invitations",
        json={"email": "x@example.com", "role": "viewer"},
        headers=H(viewer),
    )
    assert response.status_code == 403


def test_invitation_actions_are_audited(client):
    client.post(
        "/api/v1/memberships/invitations",
        json={"email": "audit@example.com", "role": "viewer"},
    )
    logs = client.get("/api/v1/audit-logs", params={"action": "membership.invitation"}).json()
    assert logs["total"] >= 1
    assert logs["items"][0]["action"] == "membership.invitation.created"
    # 审计里不出现令牌明文
    assert "inv_" not in str(logs["items"][0])
