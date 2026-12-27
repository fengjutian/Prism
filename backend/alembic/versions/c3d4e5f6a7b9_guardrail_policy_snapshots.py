"""Add guardrail policy snapshot versions."""

import sqlalchemy as sa

from alembic import op

revision = "c3d4e5f6a7b9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guardrail_policy_snapshots",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("policy_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "version", name="uq_guardrail_snapshot_version"),
    )
    # 模型上 tenant_id / created_at 都是 index=True——迁移必须把这两个索引建出来，
    # 否则迁移后的库结构与 ORM 漂移（见 tests/platform/test_migrations.py）。
    op.create_index("ix_guardrail_policy_snapshots_tenant_id", "guardrail_policy_snapshots", ["tenant_id"])
    op.create_index("ix_guardrail_policy_snapshots_created_at", "guardrail_policy_snapshots", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_guardrail_policy_snapshots_created_at", table_name="guardrail_policy_snapshots")
    op.drop_index("ix_guardrail_policy_snapshots_tenant_id", table_name="guardrail_policy_snapshots")
    op.drop_table("guardrail_policy_snapshots")
