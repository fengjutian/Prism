"""成员邀请：创建 / 接受 / 撤销 / 过期 / 幂等 / 跨租户 / 审计。

外加「移除最后一个 admin 成员」的拦截（改在 api/v1/identity/tenant_routes.py 里）。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.security import hash_password
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import Membership, MembershipInvitation, User
from app.services.identity.membership_invitations import hash_token


def _create_local_user(client, *, username: str, email: str, password: str = "correct-horse-1"):
    """管理员建一个带邮箱的本地账号（邀请流程靠邮箱认领身份）。"""
    response = client.post(
        "/api/v1/users",
        json={
            "display_name": username,
            "subject": username,
            "email": email,
            "password": password,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login(client, username: str, password: str = "correct-horse-1") -> str:
    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _invite(client, email: str, role: str = "viewer") -> dict:
    response = client.post("/api/v1/invitations", json={"email": email, "role": role})
    assert response.status_code == 201, response.text
    return response.json()


def _accept(client, token: str, *, with_auth: bool = True):
    """接受邀请。默认摘掉 Authorization——这个端点不要求登录态。"""
    if not with_auth:
        client.headers.pop("authorization", None)
    return client.post("/api/v1/invitations/accept", json={"token": token})


# ---------------------------------------------------------------------------
# 创建与列表
# ---------------------------------------------------------------------------


def test_create_invitation_returns_the_plaintext_token_once(client):
    response = client.post(
        "/api/v1/invitations",
        json={"email": "bob@example.com", "role": "developer", "provider": "oidc"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token"].startswith("inv_")
    assert body["status"] == "pending"
    assert body["role"] == "developer"
    assert body["provider"] == "oidc"
    assert body["email"] == "bob@example.com"

    # 库里只存摘要
    with SessionLocal() as db:
        row = db.get(MembershipInvitation, body["id"])
        assert row is not None
        assert row.token_hash == hash_token(body["token"])
        assert body["token"] not in row.token_hash

    # 列表不再出现明文
    listing = client.get("/api/v1/invitations").json()
    assert listing["total"] == 1
    assert "token" not in listing["items"][0]
    assert body["token"] not in str(listing)
    assert hash_token(body["token"]) not in str(listing)


def test_invitation_rejects_a_bad_email_or_role(client):
    assert client.post("/api/v1/invitations", json={"email": "not-an-email"}).status_code == 422
    assert (
        client.post("/api/v1/invitations", json={"email": "x@example.com", "role": "root"}).status_code
        == 422
    )
    assert (
        client.post("/api/v1/invitations", json={"email": "x@example.com", "provider": "sso"}).status_code
        == 422
    )


def test_viewer_can_read_invitations_but_not_create_or_revoke(client, make_key):
    viewer = make_key("viewer")
    client.headers["Authorization"] = f"Bearer {viewer}"

    assert client.get("/api/v1/invitations").status_code == 200
    assert client.post("/api/v1/invitations", json={"email": "x@example.com"}).status_code == 403


def test_revoke_requires_write_members(client, make_key):
    invite = _invite(client, "bob@example.com")
    viewer = make_key("viewer")
    client.headers["Authorization"] = f"Bearer {viewer}"
    assert client.post(f"/api/v1/invitations/{invite['id']}/revoke").status_code == 403


# ---------------------------------------------------------------------------
# 接受
# ---------------------------------------------------------------------------


def test_accept_invitation_needs_no_login_state(client):
    """接受邀请靠一次性令牌自证身份——这是唯一不需要登录态的端点。"""
    _create_local_user(client, username="bob", email="bob@example.com")
    invite = _invite(client, "bob@example.com", role="developer")

    response = _accept(client, invite["token"], with_auth=False)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subject"] == "local:bob"
    assert body["role"] == "developer"
    assert body["tenant_id"] == DEFAULT_TENANT


def test_accepted_membership_takes_effect_at_login(client):
    """接受后建的 Membership.subject 必须与登录时的 Principal.key_id 字面一致。"""
    _create_local_user(client, username="bob", email="bob@example.com")
    invite = _invite(client, "bob@example.com", role="developer")
    assert _accept(client, invite["token"]).status_code == 200

    # 令牌不再回传
    token = _login(client, "bob")
    client.headers["Authorization"] = f"Bearer {token}"
    me = client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "developer"


def test_accept_is_one_shot(client):
    _create_local_user(client, username="bob", email="bob@example.com")
    invite = _invite(client, "bob@example.com")

    assert _accept(client, invite["token"]).status_code == 200
    again = _accept(client, invite["token"])
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "conflict"


def test_expired_invitation_is_rejected(client):
    _create_local_user(client, username="bob", email="bob@example.com")
    invite = _invite(client, "bob@example.com")
    with SessionLocal() as db:
        row = db.get(MembershipInvitation, invite["id"])
        row.expires_at = datetime.now(UTC) - timedelta(hours=1)
        db.commit()

    response = _accept(client, invite["token"])
    assert response.status_code == 422
    assert "过期" in response.json()["error"]["message"]


def test_revoked_invitation_cannot_be_accepted(client):
    _create_local_user(client, username="bob", email="bob@example.com")
    invite = _invite(client, "bob@example.com")
    assert client.post(f"/api/v1/invitations/{invite['id']}/revoke").status_code == 204

    response = _accept(client, invite["token"])
    assert response.status_code == 404


def test_unknown_token_is_rejected(client):
    response = _accept(client, "inv_totally-made-up-token")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_accept_needs_a_known_identity(client):
    """平台从没见过的邮箱：明确 4xx，不猜一个对不上的 subject。"""
    invite = _invite(client, "stranger@example.com")
    response = _accept(client, invite["token"])
    assert response.status_code == 409
    assert "身份" in response.json()["error"]["message"]


def test_accept_does_not_escalate_an_existing_member(client):
    _create_local_user(client, username="carol", email="carol@example.com")
    with SessionLocal() as db:
        db.add(Membership(subject="local:carol", role="viewer", tenant_id=DEFAULT_TENANT))
        db.commit()

    invite = _invite(client, "carol@example.com", role="admin")
    response = _accept(client, invite["token"])
    # 已经是成员：明确的冲突，不是 500
    assert response.status_code == 409

    with SessionLocal() as db:
        membership = db.query(Membership).filter(Membership.subject == "local:carol").one()
        assert membership.role == "viewer"


# ---------------------------------------------------------------------------
# 跨租户
# ---------------------------------------------------------------------------


def test_accept_only_joins_the_inviting_tenant(client, tenant_key):
    other = tenant_key("other-tenant")
    client.headers["Authorization"] = f"Bearer {other}"
    invite = _invite(client, "bob@example.com", role="developer")
    assert invite["id"]

    # 换回默认租户：本租户看不到别的租户的邀请
    client.headers["Authorization"] = f"Bearer {tenant_key(DEFAULT_TENANT)}"
    listing = client.get("/api/v1/invitations").json()
    assert all(item["id"] != invite["id"] for item in listing["items"])

    # 撤销别的租户的邀请 → 404
    assert client.post(f"/api/v1/invitations/{invite['id']}/revoke").status_code == 404


def test_accept_creates_the_membership_in_the_inviting_tenant(client, tenant_key):
    # 身份是全局的：先在默认租户里有这个账号
    _create_local_user(client, username="bob", email="bob@example.com")

    other = tenant_key("other-tenant")
    client.headers["Authorization"] = f"Bearer {other}"
    invite = _invite(client, "bob@example.com", role="developer")

    # 接受的人没有登录态：租户由邀请自己决定
    response = _accept(client, invite["token"], with_auth=False)
    assert response.status_code == 200, response.text
    assert response.json()["tenant_id"] == "other-tenant"

    # 成员关系落在邀请自己的租户里（ORM 的租户过滤会把别的租户的行挡掉，
    # 所以这里要切到那个租户再查）。
    tenant_ctx = set_tenant("other-tenant")
    try:
        with SessionLocal() as db:
            membership = db.query(Membership).filter(Membership.subject == "local:bob").one()
            assert membership.tenant_id == "other-tenant"
            assert membership.role == "developer"
    finally:
        reset_tenant(tenant_ctx)


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------


def test_invitation_actions_are_audited(client):
    _create_local_user(client, username="bob", email="bob@example.com")
    invite = _invite(client, "bob@example.com")
    _accept(client, invite["token"])

    logs = client.get("/api/v1/audit-logs", params={"action": "membership.invite"}).json()
    actions = [item["action"] for item in logs["items"]]
    assert "membership.invite" in actions
    assert "membership.invite_accept" in actions
    # 审计里不出现令牌明文
    assert invite["token"] not in str(logs)


def test_failed_accept_leaves_a_trace(client):
    _accept(client, "inv_totally-made-up-token")
    logs = client.get("/api/v1/audit-logs", params={"action": "membership.invite"}).json()
    assert any(item["decision"] == "deny" for item in logs["items"])


# ---------------------------------------------------------------------------
# 移除最后一个 admin 成员
# ---------------------------------------------------------------------------


def _make_admin_member(client, subject: str = "local:boss"):
    with SessionLocal() as db:
        db.add(Membership(subject=subject, role="admin", tenant_id=DEFAULT_TENANT))
        db.commit()
        return db.query(Membership).filter(Membership.subject == subject).one().id


def test_cannot_remove_the_last_admin_member(client):
    membership_id = _make_admin_member(client)
    response = client.delete(f"/api/v1/memberships/{membership_id}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"

    with SessionLocal() as db:
        assert db.get(Membership, membership_id) is not None

    # 拒绝也要留痕
    logs = client.get("/api/v1/audit-logs", params={"action": "membership.delete"}).json()
    assert any(item["decision"] == "deny" for item in logs["items"])


def test_cannot_demote_the_last_admin_member(client):
    membership_id = _make_admin_member(client)
    response = client.patch(f"/api/v1/memberships/{membership_id}", json={"role": "viewer"})
    assert response.status_code == 409

    with SessionLocal() as db:
        assert db.get(Membership, membership_id).role == "admin"


def test_admin_member_can_be_removed_when_another_admin_exists(client):
    first = _make_admin_member(client, "local:boss")
    _make_admin_member(client, "local:boss2")

    assert client.delete(f"/api/v1/memberships/{first}").status_code == 204


def test_non_admin_member_can_always_be_removed(client):
    with SessionLocal() as db:
        db.add(Membership(subject="local:guest", role="viewer", tenant_id=DEFAULT_TENANT))
        db.commit()
        membership_id = db.query(Membership).filter(Membership.subject == "local:guest").one().id

    assert client.delete(f"/api/v1/memberships/{membership_id}").status_code == 204


# ---------------------------------------------------------------------------
# 身份认领
# ---------------------------------------------------------------------------


def test_identity_is_claimed_by_email_across_tenants(client, tenant_key):
    """同一个人在别的租户登录过，邮箱认领得到同一个 subject。"""
    other = tenant_key("other-tenant")
    client.headers["Authorization"] = f"Bearer {other}"
    created = client.post(
        "/api/v1/users",
        json={"display_name": "dave", "subject": "dave", "email": "dave@example.com"},
    )
    assert created.status_code == 201, created.text

    client.headers["Authorization"] = f"Bearer {tenant_key(DEFAULT_TENANT)}"
    invite = _invite(client, "dave@example.com")
    response = _accept(client, invite["token"])
    assert response.status_code == 200, response.text
    assert response.json()["subject"] == "local:dave"


def test_oidc_login_records_the_email_for_invitation_matching(client):
    """OIDC 登录时记下 email claim，之后就能按邮箱邀请这个人。"""
    from app.core import oidc

    principal = oidc._principal_from_claims(
        {"sub": "user-1", "email": "einstein@example.com", "preferred_username": "einstein"}
    )
    assert principal.key_id == "oidc:user-1"
    assert principal.email == "einstein@example.com"

    token = set_tenant(DEFAULT_TENANT)
    try:
        with SessionLocal() as db:
            from app.services.identity.users import resolve_principal_user

            resolved = resolve_principal_user(db, principal)
            db.commit()
            assert resolved.email == "einstein@example.com"
            with SessionLocal() as db2:
                user = db2.query(User).filter(User.subject == "oidc:user-1").one()
                assert user.email == "einstein@example.com"
    finally:
        reset_tenant(token)


def test_password_hash_of_a_new_user_is_stored(client):
    """建人时给的密码能真的登录（邀请认领身份的前提是这个人是个账号）。"""
    _create_local_user(client, username="erin", email="erin@example.com")
    assert _login(client, "erin")
    with SessionLocal() as db:
        user = db.query(User).filter(User.subject == "local:erin").one()
        assert user.password_hash
        assert user.password_hash != hash_password("correct-horse-1")
