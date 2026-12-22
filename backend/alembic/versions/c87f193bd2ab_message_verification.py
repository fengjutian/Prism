"""Store the redacted delivery verdict with its message."""
import sqlalchemy as sa
from alembic import op

revision = "c87f193bd2ab"
down_revision = "e1a7c5d9b302"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("verification", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "verification")
