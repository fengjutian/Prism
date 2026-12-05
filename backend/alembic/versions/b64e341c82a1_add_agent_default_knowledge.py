"""Add per-Agent default knowledge bases."""

import sqlalchemy as sa
from alembic import op

revision = "b64e341c82a1"
down_revision = "a84c6522f9de"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "agents",
        sa.Column("default_knowledge_base_ids", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
    )


def downgrade():
    op.drop_column("agents", "default_knowledge_base_ids")
