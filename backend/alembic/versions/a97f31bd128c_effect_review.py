"""Record a human verdict separately from the execution outcome."""

import sqlalchemy as sa

from alembic import op

revision = "a97f31bd128c"
down_revision = "ed4e28390ac1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tool_receipts", sa.Column("review", sa.String(20), nullable=True))


def downgrade():
    op.drop_column("tool_receipts", "review")
