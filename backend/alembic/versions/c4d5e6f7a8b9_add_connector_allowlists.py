"""Connector-level tool allowlist and per-agent restriction.

``allowed_tools`` 决定同步哪些远程工具；``allowed_agent_ids`` 决定谁能用。
两者都为空表示不限制（与既有行为一致）。
"""

import sqlalchemy as sa
from alembic import op

revision = "c4d5e6f7a8b9"
down_revision = "f1c2d3e4a5b6"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("connector_instances") as batch:
        batch.add_column(
            sa.Column(
                "allowed_tools",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("('[]')"),
            )
        )
        batch.add_column(
            sa.Column(
                "allowed_agent_ids",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("('[]')"),
            )
        )


def downgrade():
    with op.batch_alter_table("connector_instances") as batch:
        batch.drop_column("allowed_agent_ids")
        batch.drop_column("allowed_tools")
