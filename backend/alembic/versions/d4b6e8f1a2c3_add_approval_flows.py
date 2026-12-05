"""add multi-level approval flows + approval timeout

- `approval_flows` / `approval_flow_steps`：串行审批链配置；
- `tool_approvals`：增加流程快照、当前步骤、超时时间；
- `tool_approval_decisions`：每一步的审批结论；
- `tool_definitions` / `policy_rules`：增加 `approval_flow_id` 引用。

Revision ID: d4b6e8f1a2c3
Revises: e1a8c3d5f742
Create Date: 2026-12-03 10:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "d4b6e8f1a2c3"
down_revision = "e1a8c3d5f742"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approval_flows",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_approval_flows_name"),
    )
    with op.batch_alter_table("approval_flows", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_approval_flows_tenant_id"), ["tenant_id"], unique=False
        )

    op.create_table(
        "approval_flow_steps",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("flow_id", sa.String(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("required_roles", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
        sa.Column(
            "required_user_ids", sa.JSON(), nullable=False, server_default=sa.text("('[]')")
        ),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "flow_id", "seq", name="uq_approval_flow_steps_seq"
        ),
    )
    with op.batch_alter_table("approval_flow_steps", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_approval_flow_steps_flow_id"), ["flow_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_approval_flow_steps_tenant_id"), ["tenant_id"], unique=False
        )

    with op.batch_alter_table("tool_approvals", schema=None) as batch_op:
        batch_op.add_column(sa.Column("flow_id", sa.String(length=36), nullable=True))
        batch_op.add_column(
            sa.Column("steps", sa.JSON(), nullable=False, server_default=sa.text("('[]')"))
        )
        batch_op.add_column(
            sa.Column("current_step", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_index(batch_op.f("ix_tool_approvals_flow_id"), ["flow_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_tool_approvals_expires_at"), ["expires_at"], unique=False
        )

    op.create_table(
        "tool_approval_decisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("approval_id", sa.String(length=36), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "approval_id", "step", name="uq_tool_approval_decisions_step"
        ),
    )
    with op.batch_alter_table("tool_approval_decisions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_tool_approval_decisions_approval_id"),
            ["approval_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_tool_approval_decisions_tenant_id"), ["tenant_id"], unique=False
        )

    with op.batch_alter_table("tool_definitions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("approval_flow_id", sa.String(length=36), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_tool_definitions_approval_flow_id"),
            ["approval_flow_id"],
            unique=False,
        )

    with op.batch_alter_table("policy_rules", schema=None) as batch_op:
        batch_op.add_column(sa.Column("approval_flow_id", sa.String(length=36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("policy_rules", schema=None) as batch_op:
        batch_op.drop_column("approval_flow_id")

    with op.batch_alter_table("tool_definitions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tool_definitions_approval_flow_id"))
        batch_op.drop_column("approval_flow_id")

    with op.batch_alter_table("tool_approval_decisions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tool_approval_decisions_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_tool_approval_decisions_approval_id"))
    op.drop_table("tool_approval_decisions")

    with op.batch_alter_table("tool_approvals", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tool_approvals_expires_at"))
        batch_op.drop_index(batch_op.f("ix_tool_approvals_flow_id"))
        batch_op.drop_column("expires_at")
        batch_op.drop_column("current_step")
        batch_op.drop_column("steps")
        batch_op.drop_column("flow_id")

    with op.batch_alter_table("approval_flow_steps", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_approval_flow_steps_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_approval_flow_steps_flow_id"))
    op.drop_table("approval_flow_steps")

    with op.batch_alter_table("approval_flows", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_approval_flows_tenant_id"))
    op.drop_table("approval_flows")
