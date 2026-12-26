"""Add rail kind and per-rail governance fields to guardrail policies."""

import sqlalchemy as sa

from alembic import op

revision = "c3d4e5f6a7b8"
down_revision = "c0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("guardrail_policies", schema=None) as batch:
        batch.add_column(sa.Column("kind", sa.String(16), nullable=False, server_default="regex"))
        batch.add_column(
            sa.Column("config", sa.JSON(), nullable=False, server_default=sa.text("('{}')"))
        )
        batch.add_column(sa.Column("model", sa.String(120), nullable=False, server_default=""))
        batch.add_column(sa.Column("timeout_seconds", sa.Float(), nullable=True))
        batch.add_column(sa.Column("failure_policy", sa.String(16), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("guardrail_policies", schema=None) as batch:
        batch.drop_column("failure_policy")
        batch.drop_column("timeout_seconds")
        batch.drop_column("model")
        batch.drop_column("config")
        batch.drop_column("kind")
