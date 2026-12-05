"""add workflows and node-level execution state

Revision ID: 9c1e4b7a2d30
Revises: f5c18e3a7b90
Create Date: 2026-12-02 10:52:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "9c1e4b7a2d30"
down_revision = "f5c18e3a7b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflows",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("spec", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("workflows", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_workflows_name"), ["name"], unique=False)
        batch_op.create_index(batch_op.f("ix_workflows_tenant_id"), ["tenant_id"], unique=False)

    # 节点图执行需要三个字段：指认定义、记录当前节点、保存每个节点的产出。
    # `payload` 已经存了输入与快照，这里不再重复。
    with op.batch_alter_table("workflow_executions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("workflow_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("current_node", sa.String(length=80), nullable=True))
        batch_op.add_column(
            sa.Column("node_outputs", sa.JSON(), nullable=False, server_default=sa.text("('{}')"))
        )
        batch_op.create_index(
            batch_op.f("ix_workflow_executions_workflow_id"), ["workflow_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("workflow_executions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_workflow_executions_workflow_id"))
        batch_op.drop_column("node_outputs")
        batch_op.drop_column("current_node")
        batch_op.drop_column("workflow_id")

    with op.batch_alter_table("workflows", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_workflows_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_workflows_name"))
    op.drop_table("workflows")
