"""add persistent team runtime policy

Revision ID: b4d8a2c7e1f0
Revises: a3c9e1f5b7d2
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b4d8a2c7e1f0"
down_revision: str | None = "a3c9e1f5b7d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("teams") as batch:
        batch.add_column(sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="4"))
        batch.add_column(sa.Column("max_runs_per_batch", sa.Integer(), nullable=False, server_default="16"))
        batch.add_column(sa.Column("token_budget_per_batch", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("cost_budget_micros_per_batch", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column("aggregation_strategy", sa.String(24), nullable=False, server_default="coordinator")
        )


def downgrade() -> None:
    with op.batch_alter_table("teams") as batch:
        batch.drop_column("aggregation_strategy")
        batch.drop_column("cost_budget_micros_per_batch")
        batch.drop_column("token_budget_per_batch")
        batch.drop_column("max_runs_per_batch")
        batch.drop_column("max_concurrency")
