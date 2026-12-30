"""add voice profiles

Revision ID: f2b8e4a6c0d1
Revises: e1a7d3f5b9c4
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f2b8e4a6c0d1"
down_revision: str | None = "e1a7d3f5b9c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "voice_profiles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("provider_voice", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("language", sa.String(length=20), nullable=False, server_default=""),
        # 必须写 sa.false()（渲染成 DEFAULT false），不能写 sa.text("0")：
        # 后者渲染成 DEFAULT 0，是**整数**字面量，PostgreSQL 严格类型系统直接
        # 拒绝——「column "is_default" is of type boolean but default expression
        # is of type integer」。SQLite 宽松所以本地测不出来，真 PG 一升级就炸。
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_voice_profiles_tenant_name"),
        sa.Index("ix_voice_profiles_tenant_id", "tenant_id"),
    )


def downgrade() -> None:
    op.drop_table("voice_profiles")
