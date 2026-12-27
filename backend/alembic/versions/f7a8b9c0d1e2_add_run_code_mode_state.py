"""Persist Code Mode snapshot state for approval resume."""

from alembic import op
import sqlalchemy as sa

revision = "f7a8b9c0d1e2"
down_revision = "d4e5f6a7b8c9"


def upgrade() -> None:
    op.add_column("runs", sa.Column("code_mode_state", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "code_mode_state")
