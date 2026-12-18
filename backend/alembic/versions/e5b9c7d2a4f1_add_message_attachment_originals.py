"""add message attachment originals

Revision ID: e5b9c7d2a4f1
Revises: d4a7e2b91c60
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5b9c7d2a4f1"
down_revision: str | None = "d4a7e2b91c60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "message_attachments",
        sa.Column("original_key", sa.String(length=1024), nullable=False, server_default=""),
    )
    op.add_column(
        "message_attachments",
        sa.Column("original_sha256", sa.String(length=64), nullable=False, server_default=""),
    )
    op.add_column(
        "message_attachments",
        sa.Column("content_type", sa.String(length=120), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("message_attachments", "content_type")
    op.drop_column("message_attachments", "original_sha256")
    op.drop_column("message_attachments", "original_key")
