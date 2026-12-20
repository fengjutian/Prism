"""add job heartbeats

Revision ID: e1a7d3f5b9c4
Revises: d0f6c2e4a8b3
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e1a7d3f5b9c4"
down_revision: str | None = "d0f6c2e4a8b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("index_jobs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "model_download_jobs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("model_download_jobs", "heartbeat_at")
    op.drop_column("index_jobs", "heartbeat_at")
