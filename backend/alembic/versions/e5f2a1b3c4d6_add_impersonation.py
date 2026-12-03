"""add impersonation grants and sessions

跨租户 impersonation 需要的两张表：

- `impersonation_grants`：平台超管的代操作授权（目标租户、原因、模式、有效期、撤销）；
- `impersonation_sessions`：一次会话的 `imp_` 令牌摘要（明文只在创建响应出现一次）。

Revision ID: e5f2a1b3c4d6
Revises: d4e1f7a92b30
Create Date: 2026-12-03 15:10:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "e5f2a1b3c4d6"
down_revision = "d4e1f7a92b30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "impersonation_grants",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("grantor", sa.String(length=120), nullable=False),
        sa.Column("target_user", sa.String(length=200), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False, server_default="read_only"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_impersonation_grants_tenant_id", "impersonation_grants", ["tenant_id"]
    )
    op.create_index(
        "ix_impersonation_grants_grantor", "impersonation_grants", ["grantor"]
    )

    op.create_table(
        "impersonation_sessions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("grant_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["grant_id"], ["impersonation_grants.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "tenant_id", "token_hash", name="uq_impersonation_sessions_tenant_token"
        ),
    )
    op.create_index(
        "ix_impersonation_sessions_tenant_id", "impersonation_sessions", ["tenant_id"]
    )
    op.create_index(
        "ix_impersonation_sessions_grant_id", "impersonation_sessions", ["grant_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_impersonation_sessions_grant_id", table_name="impersonation_sessions")
    op.drop_index("ix_impersonation_sessions_tenant_id", table_name="impersonation_sessions")
    op.drop_table("impersonation_sessions")
    op.drop_index("ix_impersonation_grants_grantor", table_name="impersonation_grants")
    op.drop_index("ix_impersonation_grants_tenant_id", table_name="impersonation_grants")
    op.drop_table("impersonation_grants")
