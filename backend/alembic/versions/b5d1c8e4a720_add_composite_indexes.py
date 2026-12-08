"""Add composite indexes for tenant-scoped list queries.

Every SELECT is annotated with a tenant predicate by ``app/db/tenancy.py``, and
the API's list endpoints all filter by tenant and then *order* by a timestamp or
filter by a status column. Before this migration the only index on those tables
was the single-column ``tenant_id`` (plus whatever single-column ``index=True``
happened to exist), so MySQL/SQLite had to either filesort the result or scan
the whole run/event history.

The indexes here:

* ``conversations (tenant_id, updated_at)`` - conversation list, ordered by
  ``updated_at`` desc.
* ``messages (conversation_id, created_at)`` - message paging inside one
  conversation, ordered by ``created_at``.
* ``runs (tenant_id, started_at)`` and ``runs (tenant_id, status)`` - run list
  filters by status and orders by ``started_at``.
* ``run_events (run_id, seq)`` - the reconnect cursor query
  (``run_id = ? AND seq > ?``) which runs every 200ms per streaming client.
* ``audit_logs (tenant_id, created_at)`` - audit list and retention sweeps.

All of them are additive and reversible; nothing is dropped.
"""

from alembic import op

revision = "b5d1c8e4a720"
down_revision = "c9e4b2a7d610"
branch_labels = None
depends_on = None

_INDEXES = (
    ("ix_conversations_tenant_updated", "conversations", ["tenant_id", "updated_at"]),
    ("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"]),
    ("ix_runs_tenant_started", "runs", ["tenant_id", "started_at"]),
    ("ix_runs_tenant_status", "runs", ["tenant_id", "status"]),
    ("ix_run_events_run_seq", "run_events", ["run_id", "seq"]),
    ("ix_audit_logs_tenant_created", "audit_logs", ["tenant_id", "created_at"]),
)


def upgrade():
    for name, table, columns in _INDEXES:
        op.create_index(name, table, columns)


def downgrade():
    for name, table, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
