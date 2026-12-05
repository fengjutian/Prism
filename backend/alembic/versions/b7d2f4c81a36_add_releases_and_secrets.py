"""add agent releases and encrypted secrets

Revision ID: b7d2f4c81a36
Revises: a1c7e4b90d21
Create Date: 2026-12-02 10:40:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'b7d2f4c81a36'
down_revision = 'a1c7e4b90d21'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- Agent 发布 ----
    op.create_table(
        'agent_releases',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('agent_id', sa.String(length=36), nullable=False),
        sa.Column('version_id', sa.String(length=36), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('channel', sa.String(length=16), nullable=False, server_default='stable'),
        sa.Column('traffic_percent', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='active'),
        sa.Column('label', sa.String(length=120), nullable=True),
        sa.Column('snapshot', sa.JSON(), nullable=False, server_default=sa.text("('{}')")),
        sa.Column('published_by', sa.String(length=120), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('agent_releases', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_agent_releases_agent_id'), ['agent_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_agent_releases_tenant_id'), ['tenant_id'], unique=False)

    # ---- 加密凭据 ----
    op.create_table(
        'secrets',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('ciphertext', sa.Text(), nullable=False),
        sa.Column('key_version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_by', sa.String(length=120), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.String(length=36), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'name', name='uq_secrets_tenant_name'),
    )
    with op.batch_alter_table('secrets', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_secrets_tenant_id'), ['tenant_id'], unique=False)

    # ---- Agent 绑定的 secret 名称 ----
    with op.batch_alter_table('agents', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'secret_names', sa.JSON(), nullable=False, server_default=sa.text("('[]')")
            )
        )

    # ---- Run 记录生效的发布 ----
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('release_id', sa.String(length=36), nullable=True))
        batch_op.create_index(batch_op.f('ix_runs_release_id'), ['release_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_runs_release_id'))
        batch_op.drop_column('release_id')

    with op.batch_alter_table('agents', schema=None) as batch_op:
        batch_op.drop_column('secret_names')

    with op.batch_alter_table('secrets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_secrets_tenant_id'))
    op.drop_table('secrets')

    with op.batch_alter_table('agent_releases', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_agent_releases_tenant_id'))
        batch_op.drop_index(batch_op.f('ix_agent_releases_agent_id'))
    op.drop_table('agent_releases')
