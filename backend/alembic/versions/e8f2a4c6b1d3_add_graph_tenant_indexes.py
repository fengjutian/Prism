"""add tenant indexes for graph tables

Revision ID: e8f2a4c6b1d3
Revises: d7e1f3a5b9c0
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "e8f2a4c6b1d3"
down_revision: str | None = "d7e1f3a5b9c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "knowledge_graph_documents",
    "knowledge_graph_entities",
    "knowledge_graph_relations",
    "knowledge_graph_jobs",
    "knowledge_graph_chunks",
    "knowledge_graph_aliases",
    "knowledge_graph_communities",
)


def upgrade() -> None:
    for table in _TABLES:
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"], unique=False)


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
