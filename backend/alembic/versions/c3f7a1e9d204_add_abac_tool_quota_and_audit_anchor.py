"""add ABAC rules, per-tool call quota, and audit anchors

- `agents` / `knowledge_bases` 增加 `owner_id` 与 `labels`，作为资源级授权属性；
- `abac_rules`：资源级授权规则；
- `tool_quota_limits` / `tool_quota_usages` / `tool_quota_charges`：按工具调用次数配额；
- `audit_anchors`：审计哈希链的外部锚定记录。

Revision ID: c3f7a1e9d204
Revises: b7e2f4a9c311
Create Date: 2026-12-03 09:10:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "c3f7a1e9d204"
down_revision = "b7e2f4a9c311"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- 资源属性：归属人 + 自由标签 ----
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("labels", sa.JSON(), nullable=False, server_default=sa.text("('{}')"))
        )
        batch_op.create_index(batch_op.f("ix_agents_owner_id"), ["owner_id"], unique=False)

    with op.batch_alter_table("knowledge_bases", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("labels", sa.JSON(), nullable=False, server_default=sa.text("('{}')"))
        )
        batch_op.create_index(
            batch_op.f("ix_knowledge_bases_owner_id"), ["owner_id"], unique=False
        )

    # ---- ABAC 规则 ----
    op.create_table(
        "abac_rules",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("effect", sa.String(length=10), nullable=False, server_default="allow"),
        sa.Column("resource_type", sa.String(length=40), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False, server_default="*"),
        sa.Column("subject_roles", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
        sa.Column(
            "subject_user_ids", sa.JSON(), nullable=False, server_default=sa.text("('[]')")
        ),
        sa.Column("match", sa.JSON(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_abac_rules_name"),
    )
    with op.batch_alter_table("abac_rules", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_abac_rules_resource_type"), ["resource_type"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_abac_rules_tenant_id"), ["tenant_id"], unique=False
        )

    # ---- 按工具调用次数配额 ----
    op.create_table(
        "tool_quota_limits",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("scope_type", sa.String(length=20), nullable=False),
        sa.Column("scope_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("tool_name", sa.String(length=120), nullable=False, server_default="*"),
        sa.Column("window_kind", sa.String(length=10), nullable=False),
        sa.Column("limit_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "scope_type",
            "scope_id",
            "tool_name",
            "window_kind",
            name="uq_tool_quota_limits_scope",
        ),
    )
    with op.batch_alter_table("tool_quota_limits", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_tool_quota_limits_scope_type"), ["scope_type"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_tool_quota_limits_tool_name"), ["tool_name"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_tool_quota_limits_tenant_id"), ["tenant_id"], unique=False
        )

    op.create_table(
        "tool_quota_usages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("scope_type", sa.String(length=20), nullable=False),
        sa.Column("scope_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("tool_name", sa.String(length=120), nullable=False, server_default="*"),
        sa.Column("window_kind", sa.String(length=10), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "scope_type",
            "scope_id",
            "tool_name",
            "window_kind",
            "window_start",
            name="uq_tool_quota_usages_window",
        ),
    )
    with op.batch_alter_table("tool_quota_usages", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_tool_quota_usages_scope_type"), ["scope_type"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_tool_quota_usages_tenant_id"), ["tenant_id"], unique=False
        )

    op.create_table(
        "tool_quota_charges",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("invocation_id", sa.String(length=36), nullable=False),
        sa.Column("usage_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "invocation_id",
            "usage_id",
            name="uq_tool_quota_charges_invocation_usage",
        ),
    )
    with op.batch_alter_table("tool_quota_charges", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_tool_quota_charges_invocation_id"),
            ["invocation_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_tool_quota_charges_usage_id"), ["usage_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_tool_quota_charges_tenant_id"), ["tenant_id"], unique=False
        )

    # ---- 审计外部锚定 ----
    op.create_table(
        "audit_anchors",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("entry_hash", sa.String(length=64), nullable=False),
        sa.Column("prev_anchor_hash", sa.String(length=64), nullable=True),
        sa.Column("anchor_hash", sa.String(length=64), nullable=False),
        sa.Column("backend", sa.String(length=20), nullable=False, server_default="db"),
        sa.Column("external_ref", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(length=80), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "seq", "entry_hash", name="uq_audit_anchors_head"
        ),
    )
    with op.batch_alter_table("audit_anchors", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_audit_anchors_seq"), ["seq"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_audit_anchors_status"), ["status"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_audit_anchors_created_at"), ["created_at"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_audit_anchors_tenant_id"), ["tenant_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("audit_anchors", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_audit_anchors_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_audit_anchors_created_at"))
        batch_op.drop_index(batch_op.f("ix_audit_anchors_status"))
        batch_op.drop_index(batch_op.f("ix_audit_anchors_seq"))
    op.drop_table("audit_anchors")

    with op.batch_alter_table("tool_quota_charges", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tool_quota_charges_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_tool_quota_charges_usage_id"))
        batch_op.drop_index(batch_op.f("ix_tool_quota_charges_invocation_id"))
    op.drop_table("tool_quota_charges")

    with op.batch_alter_table("tool_quota_usages", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tool_quota_usages_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_tool_quota_usages_scope_type"))
    op.drop_table("tool_quota_usages")

    with op.batch_alter_table("tool_quota_limits", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_tool_quota_limits_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_tool_quota_limits_tool_name"))
        batch_op.drop_index(batch_op.f("ix_tool_quota_limits_scope_type"))
    op.drop_table("tool_quota_limits")

    with op.batch_alter_table("abac_rules", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_abac_rules_tenant_id"))
        batch_op.drop_index(batch_op.f("ix_abac_rules_resource_type"))
    op.drop_table("abac_rules")

    with op.batch_alter_table("knowledge_bases", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_knowledge_bases_owner_id"))
        batch_op.drop_column("labels")
        batch_op.drop_column("owner_id")

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_agents_owner_id"))
        batch_op.drop_column("labels")
        batch_op.drop_column("owner_id")
