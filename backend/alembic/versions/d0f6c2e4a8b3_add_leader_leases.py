"""add leader leases

Revision ID: d0f6c2e4a8b3
Revises: c9e5b1d3f7a2
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d0f6c2e4a8b3"
down_revision: str | None = "c9e5b1d3f7a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "leader_leases",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("holder", sa.String(length=200), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_leader_leases_tenant_name"),
        sa.Index("ix_leader_leases_tenant_id", "tenant_id"),
        sa.Index("ix_leader_leases_expires_at", "expires_at"),
    )


def downgrade() -> None:
    op.drop_table("leader_leases")
