"""add workflow claim fencing and cancellation

Revision ID: d6f0c4e9a3b2
Revises: c5e9b3d8f2a1
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d6f0c4e9a3b2"
down_revision: str | None = "c5e9b3d8f2a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("workflow_node_claims") as batch:
        batch.add_column(sa.Column("fence", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("workflow_node_claims") as batch:
        batch.drop_column("cancel_requested")
        batch.drop_column("fence")
