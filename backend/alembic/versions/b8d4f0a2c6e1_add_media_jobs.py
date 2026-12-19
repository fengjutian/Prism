"""add media jobs

Revision ID: b8d4f0a2c6e1
Revises: a7c3e9f1d2b4
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8d4f0a2c6e1"
down_revision: str | None = "a7c3e9f1d2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "media_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("provider_job_id", sa.String(length=200), nullable=True),
        sa.Column("run_id", sa.String(length=40), nullable=True),
        sa.Column("agent_id", sa.String(length=36), nullable=True),
        sa.Column("conversation_id", sa.String(length=36), nullable=True),
        sa.Column("invocation_id", sa.String(length=36), nullable=True),
        sa.Column("sensitivity", sa.String(length=2), nullable=False, server_default="L1"),
        sa.Column("artifact_id", sa.String(length=36), nullable=True),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("result", sa.JSON(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_media_jobs_tenant_id", "tenant_id"),
        sa.Index("ix_media_jobs_tenant_status", "tenant_id", "status"),
        sa.Index("ix_media_jobs_status", "status"),
        sa.Index("ix_media_jobs_run_id", "run_id"),
    )


def downgrade() -> None:
    op.drop_table("media_jobs")
