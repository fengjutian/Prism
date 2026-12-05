"""实例互联（Bridge）连接表。

一条连接 = 双方各一行，`connection_id` 相同。outbound 行带 `secret_ct`
（对端签发的 API Key 密文），inbound 行不带凭据。

默认关闭（`BRIDGE_ENABLED=false`）：不建连、不读表，既有行为逐字节不变。
"""

import sqlalchemy as sa
from alembic import op

revision = "e2b7c4d9f1a3"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bridge_connections",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("connection_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False, server_default=""),
        sa.Column("peer_base_url", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("peer_instance_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("peer_user_id", sa.String(length=36), nullable=False, server_default=""),
        sa.Column("direction", sa.String(length=16), nullable=False, server_default="outbound"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="disconnected"),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("secret_ct", sa.Text(), nullable=True),
        sa.Column("capabilities", sa.JSON(), nullable=False, server_default=sa.text("('[]')")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("connection_id", name="uq_bridge_connections_connection"),
    )
    op.create_index("ix_bridge_connections_tenant_id", "bridge_connections", ["tenant_id"])
    op.create_index("ix_bridge_connections_connection_id", "bridge_connections", ["connection_id"])


def downgrade():
    op.drop_index("ix_bridge_connections_connection_id", table_name="bridge_connections")
    op.drop_index("ix_bridge_connections_tenant_id", table_name="bridge_connections")
    op.drop_table("bridge_connections")
