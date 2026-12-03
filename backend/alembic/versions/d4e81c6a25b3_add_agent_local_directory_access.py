"""Add per-agent local directory access modes."""

import sqlalchemy as sa
from alembic import op

revision = "d4e81c6a25b3"
down_revision = "b9d52c7a41e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agents", sa.Column(
        "local_directory_access", sa.String(12), nullable=False, server_default="deny",
    ))
    op.add_column("agents", sa.Column("local_directory_grant_key", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("agents", "local_directory_grant_key")
    op.drop_column("agents", "local_directory_access")
