"""Network egress denial event queries."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import count_rows
from app.api.pagination import PageParams
from app.api.sse import sse_event
from app.core.security import READ, Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal, get_db
from app.models.entities import NetworkEgressEvent, now_utc
from app.schemas.dto import NetworkEgressEventRead, Page, as_read

router = APIRouter()


def _event_conditions(
    *,
    run_id: str | None,
    tool_name: str | None,
    host: str | None,
) -> list:
    conditions = []
    if run_id:
        conditions.append(NetworkEgressEvent.run_id == run_id)
    if tool_name:
        conditions.append(NetworkEgressEvent.tool_name == tool_name)
    if host:
        conditions.append(NetworkEgressEvent.host == host)
    return conditions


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
    conditions = _event_conditions(run_id=run_id, tool_name=tool_name, host=host)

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


def _cursor_for_event(event_id: str) -> tuple[datetime, str] | None:
    """Resolve an SSE Last-Event-ID to a keyset cursor for this tenant."""
    with SessionLocal() as db:
        row = db.scalar(select(NetworkEgressEvent).where(NetworkEgressEvent.id == event_id))
        if row is None:
            return None
        return row.created_at, row.id


def _fetch_events(
    cursor_time: datetime,
    cursor_id: str,
    *,
    run_id: str | None = None,
    tool_name: str | None = None,
    host: str | None = None,
) -> tuple[list[dict[str, object]], datetime, str]:
    """Read a batch of events after the composite cursor.

    The SSE loop polls this in a worker thread so a slow database query does
    not block other streaming clients.
    """
    conditions = _event_conditions(run_id=run_id, tool_name=tool_name, host=host)
    with SessionLocal() as db:
        rows = db.scalars(
            select(NetworkEgressEvent)
            .where(
                or_(
                    NetworkEgressEvent.created_at > cursor_time,
                    and_(
                        NetworkEgressEvent.created_at == cursor_time,
                        NetworkEgressEvent.id > cursor_id,
                    ),
                ),
                *conditions,
            )
            .order_by(NetworkEgressEvent.created_at.asc(), NetworkEgressEvent.id.asc())
            .limit(100)
        ).all()
        if not rows:
            return [], cursor_time, cursor_id
        payloads = [NetworkEgressEventRead.model_validate(row).model_dump(mode="json") for row in rows]
        last = rows[-1]
        return payloads, last.created_at, last.id


@router.get("/network-egress-events/stream")
async def stream_network_egress_events(
    request: Request,
    run_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    host: str | None = Query(default=None),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    principal: Principal = Depends(require_permission(READ)),
):
    """Server-Sent Events stream of newly inserted network deny events.

    New events are polled from the database every second, so the same stream
    works across multiple API workers. A client may send ``Last-Event-ID`` to
    resume after that event; otherwise the stream starts at connection time.
    Historical rows are available through the list endpoint.
    """

    async def generate():
        tenant_token = set_tenant(principal.tenant_id)
        cursor_time = now_utc()
        cursor_id = ""
        if last_event_id:
            resumed = await asyncio.to_thread(_cursor_for_event, last_event_id)
            if resumed is not None:
                cursor_time, cursor_id = resumed
        last_keepalive = time.monotonic()
        try:
            while not await request.is_disconnected():
                payloads, cursor_time, cursor_id = await asyncio.to_thread(
                    _fetch_events,
                    cursor_time,
                    cursor_id,
                    run_id=run_id,
                    tool_name=tool_name,
                    host=host,
                )
                for payload in payloads:
                    yield sse_event(
                        {"type": "network.egress.denied", **payload},
                        event_id=str(payload.get("id", "")),
                    )
                if time.monotonic() - last_keepalive >= 15:
                    yield ": keep-alive\n\n"
                    last_keepalive = time.monotonic()
                await asyncio.sleep(1)
        finally:
            reset_tenant(tenant_token)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
