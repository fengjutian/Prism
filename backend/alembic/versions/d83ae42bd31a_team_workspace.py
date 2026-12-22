"""Pin desktop grants to a team conversation."""

import sqlalchemy as sa
from alembic import op

revision = "d83ae42bd31a"
down_revision = "c87f193bd2ac"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversations", sa.Column("workspace_grants", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("conversations", "workspace_grants")
