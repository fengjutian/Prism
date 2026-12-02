"""add run token counters

Revision ID: c41d8e7a9b02
Revises: 07071e214cd4
Create Date: 2026-11-30 23:30:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'c41d8e7a9b02'
down_revision = '07071e214cd4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # token 口径：模型上报才写数，没上报留 NULL。
    # NULL 与 0 必须能区分——前者是缺数据，后者是真的没消耗。
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('prompt_tokens', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('completion_tokens', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_column('completion_tokens')
        batch_op.drop_column('prompt_tokens')
