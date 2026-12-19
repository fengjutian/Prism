"""add task budgets

Revision ID: c9e5b1d3f7a2
Revises: b8d4f0a2c6e1
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9e5b1d3f7a2"
down_revision: str | None = "b8d4f0a2c6e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "task_budgets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("template_id", sa.String(length=64), nullable=False),
        sa.Column("max_searches", sa.Integer(), nullable=False),
        sa.Column("max_images", sa.Integer(), nullable=False),
        sa.Column("max_video_seconds", sa.Integer(), nullable=False),
        sa.Column("used_searches", sa.Integer(), nullable=False),
        sa.Column("used_images", sa.Integer(), nullable=False),
        sa.Column("used_video_seconds", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "conversation_id", name="uq_task_budgets_tenant_conversation"),
        sa.Index("ix_task_budgets_tenant_id", "tenant_id"),
        sa.Index("ix_task_budgets_conversation_id", "conversation_id"),
    )


def downgrade() -> None:
    op.drop_table("task_budgets")
