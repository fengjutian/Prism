"""Evidence dependencies, human triage and quality report history."""

import sqlalchemy as sa
from alembic import op

revision = "c87f193bd2ac"
down_revision = "c87f193bd2ab"
branch_labels = None
depends_on = None


def upgrade():
    for table, columns in {
        "grounding_incidents": [
            sa.Column("run_id", sa.String(40), primary_key=True),
            sa.Column("outcome", sa.String(32), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("owner", sa.String(128), nullable=False),
            sa.Column("note", sa.Text(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
        ],
        "grounding_quality_reports": [
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("agent_id", sa.String(36), nullable=False, index=True),
            sa.Column("version_id", sa.String(36), nullable=False),
            sa.Column("counts", sa.JSON(), nullable=False),
        ],
        "grounding_sources": [
            sa.Column("run_id", sa.String(40), primary_key=True),
            sa.Column("conversation_id", sa.String(36), nullable=False, index=True),
            sa.Column("sources", sa.JSON(), nullable=False),
        ],
    }.items():
        op.create_table(
            table,
            *columns,
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", sa.String(36), nullable=False, index=True),
        )


def downgrade():
    for name in ("grounding_sources", "grounding_quality_reports", "grounding_incidents"):
        op.drop_table(name)
