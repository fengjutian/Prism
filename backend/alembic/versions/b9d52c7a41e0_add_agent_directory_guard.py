"""Add the per-agent directory isolation guard."""

import sqlalchemy as sa
from alembic import op

revision = "b9d52c7a41e0"
down_revision = "a7c3e9f2b815"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column(
        "directory_guard_enabled", sa.Boolean(), nullable=False, server_default=sa.false(),
    ))


def downgrade() -> None:
    op.drop_column("agents", "directory_guard_enabled")
