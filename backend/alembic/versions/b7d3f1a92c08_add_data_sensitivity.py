"""add data sensitivity (L1-L4)

数据分级 V0.5 的第一批列：资源级级别、Agent 能力上限、成员可读上限。

全部 `nullable=False` + `server_default`，原因与 `test_migrations.py` 里那条回归测试一致：
存量库里有数据，新增非空列必须在升级时给出默认值，否则 SQLite/PostgreSQL 都会失败。

Revision ID: b7d3f1a92c08
Revises: c4a71f9d3e28
Create Date: 2026-12-04 23:55:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "b7d3f1a92c08"
down_revision = "c4a71f9d3e28"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 资源级级别：默认 L1（不额外限制），打开总开关后未标级别才按租户默认值解释。
    op.add_column(
        "knowledge_bases",
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("sensitivity_source", sa.String(length=12), nullable=False, server_default="inherited"),
    )
    op.add_column(
        "conversations",
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
    )
    op.add_column(
        "memories",
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
    )
    op.add_column(
        "tool_artifacts",
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
    )
    # 上限：默认 L4（不限制），配置后才收紧。
    op.add_column(
        "agents",
        sa.Column("sensitivity_cap", sa.String(length=2), nullable=False, server_default="L4"),
    )
    op.add_column(
        "memberships",
        sa.Column("max_sensitivity", sa.String(length=2), nullable=False, server_default="L4"),
    )


def downgrade() -> None:
    op.drop_column("memberships", "max_sensitivity")
    op.drop_column("agents", "sensitivity_cap")
    op.drop_column("tool_artifacts", "sensitivity")
    op.drop_column("memories", "sensitivity")
    op.drop_column("conversations", "sensitivity")
    op.drop_column("knowledge_documents", "sensitivity_source")
    op.drop_column("knowledge_documents", "sensitivity")
    op.drop_column("knowledge_bases", "sensitivity")
