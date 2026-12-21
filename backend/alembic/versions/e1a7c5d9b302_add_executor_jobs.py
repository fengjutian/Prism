"""add persistent executor jobs

Revision ID: e1a7c5d9b302
Revises: a9c3e7b1d5f0
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1a7c5d9b302"
down_revision: str | None = "a9c3e7b1d5f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "executor_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(80), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=sa.text("('')")),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("disconnect_policy", sa.String(16), nullable=False, server_default="continue"),
        sa.Column("owner", sa.String(200), nullable=False, server_default=""),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_executor_jobs_tenant_id", "executor_jobs", ["tenant_id"])
    op.create_index("ix_executor_jobs_status", "executor_jobs", ["status"])
    op.create_index("ix_executor_jobs_owner", "executor_jobs", ["owner"])
    op.create_index("ix_executor_jobs_lease_expires_at", "executor_jobs", ["lease_expires_at"])


def downgrade() -> None:
    op.drop_table("executor_jobs")
