"""add username/password login

- `users` 增加 `password_hash` 与 `is_platform_admin`；
- 新表 `password_sessions` 存登录会话的 token 摘要与过期时间。

Revision ID: d9f2a7c41e60
Revises: a7d3f9c15e82
Create Date: 2026-12-02 22:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "d9f2a7c41e60"
down_revision = "a7d3f9c15e82"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(length=255), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "is_platform_admin",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_table(
        "password_sessions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_password_sessions_token_hash"),
    )
    op.create_index("ix_password_sessions_tenant_id", "password_sessions", ["tenant_id"])
    op.create_index("ix_password_sessions_user_id", "password_sessions", ["user_id"])
    op.create_index(
        "ix_password_sessions_token_hash", "password_sessions", ["token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_password_sessions_token_hash", table_name="password_sessions")
    op.drop_index("ix_password_sessions_user_id", table_name="password_sessions")
    op.drop_index("ix_password_sessions_tenant_id", table_name="password_sessions")
    op.drop_table("password_sessions")
    op.drop_column("users", "is_platform_admin")
    op.drop_column("users", "password_hash")
