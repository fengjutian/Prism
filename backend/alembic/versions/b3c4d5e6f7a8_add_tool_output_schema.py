"""Add optional output JSON schema to tool definitions."""

from alembic import op
import sqlalchemy as sa

revision = "b3c4d5e6f7a8"
down_revision = "f7a8b9c0d1e2"


def upgrade() -> None:
    op.add_column("tool_definitions", sa.Column("output_schema", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("tool_definitions", "output_schema")
