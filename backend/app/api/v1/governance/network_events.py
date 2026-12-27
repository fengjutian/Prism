"""Network egress denial event queries."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import count_rows
from app.api.pagination import PageParams
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import NetworkEgressEvent
from app.schemas.dto import NetworkEgressEventRead, Page, as_read

router = APIRouter()


@router.get("/network-egress-events", response_model=Page[NetworkEgressEventRead])
def list_network_egress_events(
    run_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    host: str | None = Query(default=None),
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """List structured network deny events, newest first.

    These rows are derived from the tool result's violations and link back to
    the aggregate audit record via ``audit_log_id``. The audit chain remains
    the authoritative record.
    """
    conditions = []
    if run_id:
        conditions.append(NetworkEgressEvent.run_id == run_id)
    if tool_name:
        conditions.append(NetworkEgressEvent.tool_name == tool_name)
    if host:
        conditions.append(NetworkEgressEvent.host == host)

    total = count_rows(db, NetworkEgressEvent, *conditions)
    statement = select(NetworkEgressEvent)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(NetworkEgressEvent.created_at.desc(), NetworkEgressEvent.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return Page[NetworkEgressEventRead](
        items=as_read(NetworkEgressEventRead, items),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )
