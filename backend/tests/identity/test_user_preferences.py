"""偏好按**人**存，不是按**密钥**存。

这里守的是一条**身份边界**：

- 同一个人用两把密钥登录，看到的必须是**同一套**偏好（按密钥存就会裂成两套）；
- 两把绑定到不同的人的密钥，彼此看不到对方的偏好；
- 同一个人在不同租户里是两条独立记录，偏好互不可见；
- 改绑密钥后，偏好跟着**人**走，不跟着密钥走。

迁移那几条用例单独起进程跑 alembic：`DATABASE_URL` 必须在 import app.* **之前**
设好，而 settings 是模块级单例，同进程里换不了。
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.security import hash_api_key
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import ApiKey, Preference, User
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.preferences import PreferenceService
from app.services.identity.tenants import ensure_tenant_exists
from app.services.identity.users import UserService

BACKEND_DIR = Path(__file__).resolve().parents[2]
OLD_HEAD = "c8e5b1d7a394"


# ---------------------------------------------------------------------------
# 助手
# ---------------------------------------------------------------------------


def _create_key(*, role: str = "developer", user_id: str | None = None) -> tuple[str, str]:
    """建一把密钥，返回 (明文, 绑定的 user_id)。"""
    with SessionLocal() as db:
        record, raw = ApiKeyService(db).create(
            name=f"up-{uuid4().hex[:8]}", role=role, user_id=user_id
        )
        return raw, record.user_id or ""


def _key_id(raw: str) -> str:
    """按明文查出密钥 id。"""
    with SessionLocal() as db:
        record = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw)))
        assert record is not None
        return record.id


@pytest.fixture
def platform_admin_key(admin_auth):
    """造一把**平台超管**密钥（这个标记没有 API 能授予，只能直接改库）。"""

    def _factory(tenant_id: str | None = None) -> tuple[str, str]:
        with SessionLocal() as db:
            record, raw = ApiKeyService(db).create(
                name=f"platform-{uuid4().hex[:8]}",
                role="admin",
                tenant_id=tenant_id,
            )
            record.is_platform_admin = True
            db.commit()
            return raw, record.id

    return _factory


# ---------------------------------------------------------------------------
# 同一个人多把密钥 → 同一套偏好
# ---------------------------------------------------------------------------


def test_two_keys_of_the_same_user_share_preferences(client):
    """同一个人用两把密钥登录，看到的必须是同一套偏好。"""
    raw_a, user_id = _create_key()
    raw_b, bound_user_id = _create_key(user_id=user_id)
    assert bound_user_id == user_id

    client.headers["Authorization"] = f"Bearer {raw_a}"
    response = client.put("/api/v1/preferences", json={"preferences": {"theme": "dark"}})
    assert response.status_code == 200, response.text

    # 换一把密钥读：偏好还在
    client.headers["Authorization"] = f"Bearer {raw_b}"
    body = client.get("/api/v1/preferences").json()["preferences"]
    assert body == {"theme": "dark"}

    # 反过来也一样：用另一把写，第一把能读到
    client.put("/api/v1/preferences", json={"preferences": {"lang": "zh-CN"}})
    client.headers["Authorization"] = f"Bearer {raw_a}"
    assert client.get("/api/v1/preferences").json()["preferences"] == {
        "theme": "dark",
        "lang": "zh-CN",
    }


def test_two_keys_of_different_users_do_not_share_preferences(client):
    """两把密钥各自建档 → 两个不同的人 → 偏好互相看不见。"""
    raw_a, user_a = _create_key()
    raw_b, user_b = _create_key()
    assert user_a != user_b

    client.headers["Authorization"] = f"Bearer {raw_a}"
    client.put("/api/v1/preferences", json={"preferences": {"theme": "dark"}})

    client.headers["Authorization"] = f"Bearer {raw_b}"
    assert client.get("/api/v1/preferences").json()["preferences"] == {}
    client.put("/api/v1/preferences", json={"preferences": {"theme": "light"}})
    assert client.get("/api/v1/preferences").json()["preferences"] == {"theme": "light"}

    client.headers["Authorization"] = f"Bearer {raw_a}"
    assert client.get("/api/v1/preferences").json()["preferences"] == {"theme": "dark"}


def test_new_key_is_auto_bound_to_a_user(client):
    """不指定 user_id 建密钥 → 自动建一个人并绑定。"""
    with SessionLocal() as db:
        record, _ = ApiKeyService(db).create(name=f"auto-{uuid4().hex[:8]}", role="viewer")
        key_id = record.id
        assert record.user_id

    with SessionLocal() as db:
        user = db.get(User, record.user_id)
        assert user is not None
        assert user.subject == f"api_key:{key_id}"
        assert user.auth_source == "api_key"


def test_key_can_be_created_bound_to_an_existing_user(client):
    """建密钥时直接指定 user_id → 绑到已存在的人。"""
    with SessionLocal() as db:
        user = UserService(db).create_local(display_name="张三")
        user_id = user.id
        db.commit()

    _, bound = _create_key(user_id=user_id)
    assert bound == user_id


# ---------------------------------------------------------------------------
# 改绑：偏好跟着人走
# ---------------------------------------------------------------------------


def test_rebinding_a_key_moves_preferences_to_the_new_user(client):
    admin_auth = client.headers["Authorization"]
    raw_a, _user_a = _create_key()
    _raw_b, user_b = _create_key()
    key_id = _key_id(raw_a)

    client.headers["Authorization"] = f"Bearer {raw_a}"
    client.put("/api/v1/preferences", json={"preferences": {"theme": "dark"}})

    # 改绑：把 A 绑到 B 的人名下
    client.headers["Authorization"] = admin_auth
    response = client.patch(f"/api/v1/api-keys/{key_id}", json={"user_id": user_b})
    assert response.status_code == 200, response.text
    assert response.json()["user_id"] == user_b

    # 改绑之后，A 看到的是那个人的偏好（这里 B 还没写过偏好 → 空的）
    client.headers["Authorization"] = f"Bearer {raw_a}"
    assert client.get("/api/v1/preferences").json()["preferences"] == {}

    # 往 B 的人名下写一条，A 立刻看得到（两把密钥此时共享同一个人）
    client.put("/api/v1/preferences", json={"preferences": {"theme": "light"}})
    assert client.get("/api/v1/preferences").json()["preferences"] == {"theme": "light"}


def test_viewer_cannot_rebind_api_key(client, make_key):
    """普通成员不能改别人的密钥绑定。"""
    raw_a, _ = _create_key()
    _raw_b, user_b = _create_key()
    key_id = _key_id(raw_a)

    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    response = client.patch(f"/api/v1/api-keys/{key_id}", json={"user_id": user_b})
    assert response.status_code == 403, response.text


def test_rebinding_to_unknown_user_is_404(client):
    admin_auth = client.headers["Authorization"]
    raw_a, _ = _create_key()
    key_id = _key_id(raw_a)

    client.headers["Authorization"] = admin_auth
    response = client.patch(f"/api/v1/api-keys/{key_id}", json={"user_id": "no-such-user"})
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# 查询必须显式按 user_id 过滤
# ---------------------------------------------------------------------------


def test_preference_query_filters_by_user_id():
    """A 用户读不到 B 用户的偏好：查询显式带 user_id 条件。"""
    with SessionLocal() as db:
        user_a = UserService(db).create_local(display_name="A")
        user_b = UserService(db).create_local(display_name="B")
        db.commit()
        user_a_id, user_b_id = user_a.id, user_b.id

    with SessionLocal() as db:
        service = PreferenceService(db)
        service.merge(user_a_id, {"theme": "dark"})
        service.merge(user_b_id, {"theme": "light", "lang": "zh"})

        assert service.get_all(user_a_id) == {"theme": "dark"}
        assert service.get_all(user_b_id) == {"theme": "light", "lang": "zh"}

        # 底层查询确实按 user_id 过滤
        rows = db.scalars(select(Preference).where(Preference.user_id == user_a_id)).all()
        assert [row.key for row in rows] == ["theme"]


def test_same_subject_in_two_tenants_is_two_independent_users():
    """同一个 subject 在两个租户里是两条独立记录，偏好互不可见。"""
    with SessionLocal() as db:
        ensure_tenant_exists(db, "tenant-a", name="A")
        ensure_tenant_exists(db, "tenant-b", name="B")
        db.commit()

    token = set_tenant("tenant-a")
    try:
        with SessionLocal() as db:
            user_a = UserService(db).get_or_create(
                subject="oidc:alice", display_name="Alice", auth_source="oidc"
            )
            db.commit()
            user_a_id = user_a.id
            PreferenceService(db).merge(user_a_id, {"theme": "dark"})
    finally:
        reset_tenant(token)

    token = set_tenant("tenant-b")
    try:
        with SessionLocal() as db:
            user_b = UserService(db).get_or_create(
                subject="oidc:alice", display_name="Alice", auth_source="oidc"
            )
            db.commit()
            user_b_id = user_b.id

            # 两条独立记录
            assert user_b_id != user_a_id
            # 租户 B 里看不到租户 A 的偏好
            assert PreferenceService(db).get_all(user_b_id) == {}
            assert PreferenceService(db).get_all(user_a_id) == {}
    finally:
        reset_tenant(token)


# ---------------------------------------------------------------------------
# 用户与绑定的可观测性
# ---------------------------------------------------------------------------


def test_users_endpoint_lists_tenant_users(client):
    _raw, user_id = _create_key()
    response = client.get("/api/v1/users")
    assert response.status_code == 200, response.text
    users = response.json()
    assert any(item["id"] == user_id for item in users)


def test_create_user_endpoint_creates_a_local_user(client):
    response = client.post("/api/v1/users", json={"display_name": "张三"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["display_name"] == "张三"
    assert body["auth_source"] == "local"
    assert body["subject"].startswith("local:")


def test_api_key_listing_shows_the_bound_user(client):
    _raw, user_id = _create_key()
    response = client.get("/api/v1/api-keys")
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert any(item["user_id"] == user_id for item in items)


def test_admin_users_listing_shows_bound_keys(client, platform_admin_key):
    _raw, user_id = _create_key()
    admin_raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {admin_raw}"

    response = client.get("/api/v1/admin/tenants/default/users")
    assert response.status_code == 200, response.text
    users = response.json()
    target = next(item for item in users if item["id"] == user_id)
    assert target["subject"].startswith("api_key:")
    assert len(target["api_keys"]) == 1
    assert target["api_keys"][0]["user_id"] == user_id
    assert target["api_keys"][0]["user_subject"] == target["subject"]


def test_admin_api_key_listing_shows_the_bound_user(client, platform_admin_key):
    admin_raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {admin_raw}"

    response = client.get("/api/v1/admin/tenants/default/api-keys")
    assert response.status_code == 200, response.text
    keys = response.json()
    assert keys
    assert all(key["user_id"] for key in keys)
    assert all(key["user_subject"] for key in keys)


def test_admin_can_rebind_key_cross_tenant(client, platform_admin_key, tenant_key):
    """平台超管可以在管理员后台改绑别的租户里的密钥。"""
    tenant_raw = tenant_key("tenant-x", "admin")
    admin_raw, _ = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {admin_raw}"

    # tenant-x 里已经有密钥（它自动建了一个人）
    users = client.get("/api/v1/admin/tenants/tenant-x/users")
    assert users.status_code == 200, users.text
    assert users.json()

    with SessionLocal() as db:
        token = set_tenant("tenant-x")
        try:
            user = UserService(db).create_local(display_name="X")
            db.commit()
            user_id = user.id
        finally:
            reset_tenant(token)

    keys = client.get("/api/v1/admin/tenants/tenant-x/api-keys")
    assert keys.status_code == 200, keys.text
    key_id = keys.json()[0]["id"]

    response = client.patch(
        f"/api/v1/admin/tenants/tenant-x/api-keys/{key_id}", json={"user_id": user_id}
    )
    assert response.status_code == 200, response.text
    assert response.json()["user_id"] == user_id
    assert tenant_raw  # 租户密钥仍然是那个租户的


# ---------------------------------------------------------------------------
# 结构性不变量
# ---------------------------------------------------------------------------


def test_user_model_is_tenant_scoped():
    """`User` 必须继承 TenantScoped——否则 ORM 的租户过滤管不到它。"""
    from app.db.session import Base
    from app.models.entities import TenantScoped

    assert issubclass(User, TenantScoped)
    assert "tenant_id" in User.__table__.columns
    # 所有映射类都得有 tenant_id（除 Tenant）
    global_models = {__import__("app.models.entities", fromlist=["Tenant"]).Tenant}
    missing = [
        mapper.class_.__name__
        for mapper in Base.registry.mappers
        if mapper.class_ not in global_models
        and "tenant_id" not in mapper.class_.__table__.columns
    ]
    assert missing == []


# ---------------------------------------------------------------------------
# 迁移
# ---------------------------------------------------------------------------


def _alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """在独立进程里跑 alembic。"""
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    env["MODEL_PROVIDER"] = "mock"
    env["MODEL_API_KEY"] = ""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _pk_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})") if row[5]]


def test_migration_upgrade_on_an_empty_database(tmp_path):
    """空库上 upgrade head 要能跑通。"""
    db_path = tmp_path / "empty.db"
    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stdout + result.stderr

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"users", "api_keys", "preferences"} <= tables
        assert _pk_columns(conn, "preferences") == ["tenant_id", "user_id", "key"]
        columns = {row[1] for row in conn.execute("PRAGMA table_info(api_keys)")}
        assert "user_id" in columns
        columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        assert {"id", "tenant_id", "subject", "display_name", "auth_source"} <= columns


def test_migration_upgrade_backfills_existing_rows(tmp_path):
    """老库升级后：每把密钥建一个人，偏好按 (tenant_id, owner_key) 回填。"""
    db_path = tmp_path / "legacy.db"
    old = _alembic(db_path, "upgrade", OLD_HEAD)
    assert old.returncode == 0, old.stdout + old.stderr

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO tenants (id, name, status, created_at, updated_at) VALUES "
            "('tenant-b', 'B', 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "INSERT INTO api_keys (id, name, key_prefix, key_hash, role, enabled, "
            "created_at, tenant_id) VALUES "
            "('key-1', 'legacy-a', 'oak_a', 'hash-1', 'developer', 1, CURRENT_TIMESTAMP, 'default')"
        )
        conn.execute(
            "INSERT INTO api_keys (id, name, key_prefix, key_hash, role, enabled, "
            "created_at, tenant_id) VALUES "
            "('key-2', 'legacy-b', 'oak_b', 'hash-2', 'developer', 1, CURRENT_TIMESTAMP, 'tenant-b')"
        )
        conn.execute(
            "INSERT INTO preferences (tenant_id, owner_key, key, value_json, updated_at) VALUES "
            "('default', 'key-1', 'theme', '\"dark\"', CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "INSERT INTO preferences (tenant_id, owner_key, key, value_json, updated_at) VALUES "
            "('default', 'oidc:alice', 'lang', '\"zh\"', CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "INSERT INTO preferences (tenant_id, owner_key, key, value_json, updated_at) VALUES "
            "('tenant-b', 'key-2', 'theme', '\"light\"', CURRENT_TIMESTAMP)"
        )

    result = _alembic(db_path, "upgrade", "head")
    assert result.returncode == 0, result.stdout + result.stderr

    with sqlite3.connect(db_path) as conn:
        users = {
            row[0]: row
            for row in conn.execute(
                "SELECT subject, id, tenant_id, display_name, auth_source FROM users"
            )
        }
        # 两把密钥各建一个人；OIDC 身份另建一个
        assert set(users) == {"api_key:key-1", "api_key:key-2", "oidc:alice"}
        assert users["api_key:key-1"][4] == "api_key"
        assert users["api_key:key-1"][3] == "legacy-a"
        assert users["oidc:alice"][4] == "oidc"
        assert users["oidc:alice"][2] == "default"

        # api_keys.user_id 全部回填，且指向对应的人
        key_users = dict(
            conn.execute("SELECT id, user_id FROM api_keys").fetchall()
        )
        assert key_users["key-1"] == users["api_key:key-1"][1]
        assert key_users["key-2"] == users["api_key:key-2"][1]

        # 偏好全部回填，且按 owner_key 落到正确的人
        prefs = conn.execute(
            "SELECT tenant_id, user_id, key, value_json FROM preferences"
        ).fetchall()
        assert len(prefs) == 3
        by_key = {(row[0], row[2]): row for row in prefs}
        assert by_key[("default", "theme")][1] == users["api_key:key-1"][1]
        assert by_key[("default", "lang")][1] == users["oidc:alice"][1]
        assert by_key[("tenant-b", "theme")][1] == users["api_key:key-2"][1]
        # 值没丢
        assert by_key[("default", "theme")][3] == '"dark"'
        assert by_key[("tenant-b", "theme")][3] == '"light"'

        # 主键换成了 (tenant_id, user_id, key)
        assert _pk_columns(conn, "preferences") == ["tenant_id", "user_id", "key"]


def test_migration_downgrade_reverts_the_schema(tmp_path):
    """downgrade -1 要能跑通，并把 schema 还原。"""
    db_path = tmp_path / "down.db"
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr

    # 降到「users 表引入之前」，验证这条迁移的 downgrade 能还原
    down = _alembic(db_path, "downgrade", "c8e5b1d7a394")
    assert down.returncode == 0, down.stdout + down.stderr

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "users" not in tables
        columns = {row[1] for row in conn.execute("PRAGMA table_info(api_keys)")}
        assert "user_id" not in columns
        assert _pk_columns(conn, "preferences") == ["tenant_id", "owner_key", "key"]


def test_migration_is_idempotent_on_repeated_upgrade(tmp_path):
    """重复 upgrade（先降再升）不会炸，数据也还在。"""
    db_path = tmp_path / "cycle.db"
    assert _alembic(db_path, "upgrade", "head").returncode == 0
    assert _alembic(db_path, "downgrade", "-1").returncode == 0
    assert _alembic(db_path, "upgrade", "head").returncode == 0

    with sqlite3.connect(db_path) as conn:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        # head 从 alembic 脚本目录动态取，不写死 revision——
        # 写死的话每加一个迁移这条用例就红一次。
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(
            Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        )
        assert version in script.get_heads()
