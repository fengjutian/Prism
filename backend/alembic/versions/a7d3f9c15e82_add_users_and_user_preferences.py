"""add users and user-scoped preferences

偏好从「按**密钥**存」改成「按**人**存」：

- 新表 `users`（租户作用域）：一个人一份档案，`subject` 租户内唯一
  （OIDC → `oidc:<sub>`；密钥自动建档 → `api_key:<key_id>`；手工建人 → `local:<任意>`）；
- `api_keys` 加 `user_id`：多把密钥可以绑到同一个人，共享同一套偏好；
- `preferences` 的归属键从 `owner_key` 换成 `user_id`，主键改为
  `(tenant_id, user_id, key)`。

回填规则：

- 每把已存在的密钥 → 建一个 `api_key:<key_id>` 的人，并回填 `api_keys.user_id`；
- 偏好按 `(tenant_id, owner_key)` 分组回填：owner_key 是 `oidc:` 开头 → 建
  `oidc:<sub>` 的人；否则优先复用对应密钥的人，没有对应密钥就建
  `api_key:<owner_key>` 的人。

为什么 `preferences` 是「建新表 → 拷数据 → 删旧表 → 改名」而不是 `ALTER`：
SQLite 根本不支持改主键，PostgreSQL 改主键得按名字删旧约束（而旧约束是
匿名的，名字不可知）。重建表在两边都成立，也不依赖方言分支。

Revision ID: a7d3f9c15e82
Revises: c8e5b1d7a394
Create Date: 2026-12-02 21:40:00.000000
"""

from __future__ import annotations

from uuid import uuid4

import sqlalchemy as sa

from alembic import op

revision = "a7d3f9c15e82"
down_revision = "c8e5b1d7a394"
branch_labels = None
depends_on = None


# ---------------------------------------------------------------------------
# 回填助手
# ---------------------------------------------------------------------------


def _insert_user(
    bind,
    *,
    user_id: str,
    tenant_id: str,
    subject: str,
    display_name: str,
    auth_source: str,
) -> None:
    bind.execute(
        sa.text(
            "INSERT INTO users "
            "(id, tenant_id, subject, display_name, auth_source, created_at, updated_at) "
            "VALUES (:id, :tenant_id, :subject, :display_name, :auth_source, "
            "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ),
        {
            "id": user_id,
            "tenant_id": tenant_id,
            "subject": subject,
            "display_name": display_name,
            "auth_source": auth_source,
        },
    )


def _backfill_api_key_users(bind) -> None:
    """每把已存在的密钥建一个人，并回填 `api_keys.user_id`。"""
    rows = bind.execute(sa.text("SELECT id, name, tenant_id FROM api_keys")).fetchall()
    for key_id, name, tenant_id in rows:
        user_id = str(uuid4())
        subject = f"api_key:{key_id}"
        _insert_user(
            bind,
            user_id=user_id,
            tenant_id=tenant_id,
            subject=subject,
            display_name=name or subject,
            auth_source="api_key",
        )
        bind.execute(
            sa.text("UPDATE api_keys SET user_id = :user_id WHERE id = :key_id"),
            {"user_id": user_id, "key_id": key_id},
        )


def _backfill_preference_users(bind) -> None:
    """按 `(tenant_id, owner_key)` 给偏好回填 `user_id`。"""
    # 密钥 id → (user_id, tenant_id)：老偏好的 owner_key 就是密钥 id
    key_users = {
        row[0]: (row[1], row[2])
        for row in bind.execute(
            sa.text("SELECT id, user_id, tenant_id FROM api_keys")
        ).fetchall()
    }
    pairs = bind.execute(
        sa.text("SELECT DISTINCT tenant_id, owner_key FROM preferences")
    ).fetchall()
    for tenant_id, owner_key in pairs:
        entry = key_users.get(owner_key)
        user_id: str | None = None
        if entry is not None and entry[1] == tenant_id:
            # 偏好属于这把密钥：直接复用它的人
            user_id = entry[0]
        else:
            # 孤儿偏好（密钥已删）或 OIDC 身份：各自建一个人
            user_id = str(uuid4())
            if owner_key.startswith("oidc:"):
                subject = owner_key
                auth_source = "oidc"
            else:
                subject = f"api_key:{owner_key}"
                auth_source = "api_key"
            _insert_user(
                bind,
                user_id=user_id,
                tenant_id=tenant_id,
                subject=subject,
                display_name=subject,
                auth_source=auth_source,
            )
        bind.execute(
            sa.text(
                "UPDATE preferences SET user_id = :user_id "
                "WHERE tenant_id = :tenant_id AND owner_key = :owner_key"
            ),
            {"user_id": user_id, "tenant_id": tenant_id, "owner_key": owner_key},
        )


# ---------------------------------------------------------------------------
# upgrade / downgrade
# ---------------------------------------------------------------------------


def upgrade() -> None:
    # 1. users 表
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("auth_source", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "subject", name="uq_users_tenant_subject"),
    )
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_users_subject"), ["subject"], unique=False)
        batch_op.create_index(batch_op.f("ix_users_tenant_id"), ["tenant_id"], unique=False)

    # 2. api_keys 挂人
    with op.batch_alter_table("api_keys", schema=None) as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.String(length=36), nullable=True))
    op.create_index("ix_api_keys_user_id", "api_keys", ["user_id"], unique=False)

    # 3. preferences 换成按人归属（先加可空列，回填完再收紧）
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.String(length=36), nullable=True))

    # 4. 回填
    bind = op.get_bind()
    _backfill_api_key_users(bind)
    _backfill_preference_users(bind)

    # 5. preferences 换主键：建新表 → 拷数据 → 删旧表 → 改名
    op.create_table(
        "preferences_new",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False, server_default=sa.text("'null'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "key"),
    )
    op.execute(
        "INSERT INTO preferences_new (tenant_id, user_id, key, value_json, updated_at) "
        "SELECT tenant_id, user_id, key, value_json, updated_at FROM preferences"
    )
    op.drop_table("preferences")
    op.rename_table("preferences_new", "preferences")
    op.create_index("ix_preferences_tenant_id", "preferences", ["tenant_id"], unique=False)


def downgrade() -> None:
    # preferences：user_id → owner_key（老代码按 key_id / oidc:<sub> 归属）
    op.create_table(
        "preferences_old",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("owner_key", sa.String(length=200), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False, server_default=sa.text("'null'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "owner_key", "key"),
    )
    op.execute(
        "INSERT INTO preferences_old (tenant_id, owner_key, key, value_json, updated_at) "
        "SELECT tenant_id, user_id, key, value_json, updated_at FROM preferences"
    )
    op.drop_table("preferences")
    op.rename_table("preferences_old", "preferences")
    op.create_index("ix_preferences_tenant_id", "preferences", ["tenant_id"], unique=False)

    # api_keys 去掉 user_id
    op.drop_index("ix_api_keys_user_id", table_name="api_keys")
    with op.batch_alter_table("api_keys", schema=None) as batch_op:
        batch_op.drop_column("user_id")

    # users 表
    op.drop_index("ix_users_subject", table_name="users")
    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_table("users")
