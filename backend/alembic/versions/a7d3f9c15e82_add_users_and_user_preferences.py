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

回填全部写成**纯 SQL**（不是 Python 逐行处理）：`alembic upgrade --sql` 的
离线模式没有连接可读，纯 SQL 才能被渲染成 PG 能直接执行的脚本。

为什么 `preferences` 是「建新表 → 拷数据 → 删旧表 → 改名」而不是 `ALTER`：
SQLite 根本不支持改主键，PostgreSQL 改主键得按名字删旧约束（而旧约束是
匿名的，名字不可知）。重建表在两边都成立，也不依赖方言分支。

Revision ID: a7d3f9c15e82
Revises: c8e5b1d7a394
Create Date: 2026-12-02 21:40:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import context, op

revision = "a7d3f9c15e82"
down_revision = "c8e5b1d7a394"
branch_labels = None
depends_on = None


# ---------------------------------------------------------------------------
# 回填助手
# ---------------------------------------------------------------------------


def _new_id_sql(dialect_name: str) -> str:
    """新 id 的 SQL 表达式（32 位十六进制串）。

    三种方言各给一种：PG 有 `md5()`（不需要 pgcrypto 扩展），SQLite 有
    `randomblob()`，MySQL 有 `UUID()`（去掉连字符就是 32 位十六进制）。
    离线模式一次只渲染一个方言，所以按方言取表达式即可。
    """
    if dialect_name == "postgresql":
        return "md5(random()::text || clock_timestamp()::text)"
    if dialect_name in ("mysql", "mariadb"):
        return "replace(uuid(), '-', '')"
    return "lower(hex(randomblob(16)))"


def _concat(dialect_name: str, left: str, right: str) -> str:
    """字符串拼接：MySQL 默认把 `||` 当逻辑或，必须用 CONCAT()。"""
    if dialect_name in ("mysql", "mariadb"):
        return f"CONCAT({left}, {right})"
    return f"{left} || {right}"


def _q(dialect_name: str, name: str) -> str:
    """标识符引用：`key` 在 MySQL 是保留字，裸写会 1064。"""
    if dialect_name in ("mysql", "mariadb"):
        return f"`{name}`"
    return f'"{name}"'


def _backfill(dialect_name: str) -> None:
    """建人 + 回填。全部是纯 SQL，在线执行与离线渲染走同一条路径。"""
    new_id = _new_id_sql(dialect_name)
    api_key_subject = _concat(dialect_name, "'api_key:'", "k.id")
    api_key_subject_for_keys = _concat(dialect_name, "'api_key:'", "api_keys.id")
    orphan_subject = _concat(dialect_name, "'api_key:'", "p.owner_key")
    oidc_subject = _concat(dialect_name, "'api_key:'", "preferences.owner_key")

    # A. 每把密钥建一个人（subject = api_key:<key_id>）
    op.execute(
        "INSERT INTO users "
        "(id, tenant_id, subject, display_name, auth_source, created_at, updated_at) "
        f"SELECT {new_id}, k.tenant_id, {api_key_subject}, k.name, 'api_key', "
        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
        "FROM api_keys k"
    )
    op.execute(
        "UPDATE api_keys SET user_id = ("
        "SELECT u.id FROM users u "
        f"WHERE u.tenant_id = api_keys.tenant_id AND u.subject = {api_key_subject_for_keys})"
    )

    # B. OIDC 身份：偏好里的 owner_key 就是 oidc:<sub>
    op.execute(
        "INSERT INTO users "
        "(id, tenant_id, subject, display_name, auth_source, created_at, updated_at) "
        f"SELECT {new_id}, p.tenant_id, p.owner_key, p.owner_key, 'oidc', "
        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
        "FROM (SELECT DISTINCT tenant_id, owner_key FROM preferences "
        "WHERE owner_key LIKE 'oidc:%') p"
    )

    # C. 孤儿偏好：owner_key 既不是 OIDC 身份，对应的密钥也不在这个租户里
    op.execute(
        "INSERT INTO users "
        "(id, tenant_id, subject, display_name, auth_source, created_at, updated_at) "
        f"SELECT {new_id}, p.tenant_id, {orphan_subject}, {orphan_subject}, "
        "'api_key', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
        "FROM (SELECT DISTINCT tenant_id, owner_key FROM preferences) p "
        "WHERE p.owner_key NOT LIKE 'oidc:%' "
        "AND NOT EXISTS (SELECT 1 FROM api_keys k "
        "WHERE k.id = p.owner_key AND k.tenant_id = p.tenant_id)"
    )

    # D. 偏好按 subject 落到对应的人（租户内唯一，所以最多命中一条）
    op.execute(
        "UPDATE preferences SET user_id = ("
        "SELECT u.id FROM users u "
        "WHERE u.tenant_id = preferences.tenant_id "
        "AND u.subject = CASE WHEN preferences.owner_key LIKE 'oidc:%' "
        f"THEN preferences.owner_key ELSE {oidc_subject} END)"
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
    _backfill(context.get_context().dialect.name)
    key = _q(context.get_context().dialect.name, "key")

    # 5. preferences 换主键：建新表 → 拷数据 → 删旧表 → 改名
    op.create_table(
        "preferences_new",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False, server_default=sa.text("('null')")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "key"),
    )
    op.execute(
        f"INSERT INTO preferences_new (tenant_id, user_id, {key}, value_json, updated_at) "
        f"SELECT tenant_id, user_id, {key}, value_json, updated_at FROM preferences"
    )
    op.drop_table("preferences")
    op.rename_table("preferences_new", "preferences")
    op.create_index("ix_preferences_tenant_id", "preferences", ["tenant_id"], unique=False)


def downgrade() -> None:
    # preferences：user_id → owner_key（老代码按 key_id / oidc:<sub> 归属）
    key = _q(context.get_context().dialect.name, "key")
    op.create_table(
        "preferences_old",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("owner_key", sa.String(length=200), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False, server_default=sa.text("('null')")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "owner_key", "key"),
    )
    op.execute(
        f"INSERT INTO preferences_old (tenant_id, owner_key, {key}, value_json, updated_at) "
        f"SELECT tenant_id, user_id, {key}, value_json, updated_at FROM preferences"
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
