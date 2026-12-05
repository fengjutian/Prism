"""add retention policies

按数据类别的留存策略（V0.5 P1）。默认全关，开通留存是显式动作。

Revision ID: d4b8e2f6a1c7
Revises: 9b2e4c71d3a8
Create Date: 2026-12-05 12:55:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "d4b8e2f6a1c7"
down_revision = "9b2e4c71d3a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retention_policies",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("data_class", sa.String(length=20), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "data_class", name="uq_retention_policies_scope"),
    )
    with op.batch_alter_table("retention_policies", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_retention_policies_tenant_id"), ["tenant_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("retention_policies", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_retention_policies_tenant_id"))
    op.drop_table("retention_policies")
