"""Persist knowledge indexing input independently of staging file cleanup."""

import sqlalchemy as sa
from alembic import op

revision = "a6e9c2f1b430"
down_revision = "b5d1c8e4a720"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("index_jobs", sa.Column("input_source", sa.String(20), nullable=True))


def downgrade():
    op.drop_column("index_jobs", "input_source")
