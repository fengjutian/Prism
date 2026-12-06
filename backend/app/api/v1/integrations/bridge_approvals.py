"""远程审批：把「对端在等谁批」搬到发起侧。

单独成模块的两个理由：

1. `bridge.py` 已经贴着仓库 400 行的端点模块上限；
2. 审批是**写操作**（批准/拒绝会推进对端的运行），和「读远程 Agent」不是
   同一类风险，放在一起容易在 review 时被当成只读代理放过。

隧道白名单里只放行 `GET /approvals*` 与 `POST /approvals/{id}/(approve|reject|answer)`；
审批流定义、策略、配额一律不过隧道——远程只能「批」，不能「改怎么批」。
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.v1.integrations import bridge_common as common
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.schemas.bridge_dto import BridgeApprovalGroup
from app.services.bridge import service
from app.services.bridge.client import BridgeError
from app.services.bridge.manager import get_bridge_manager

router = APIRouter(prefix="/api/v1", tags=["bridge"])

_ALLOWED_ACTIONS = {"approve", "reject", "answer"}


def _items(body: bytes) -> list[dict]:
    try:
        data = json.loads(body or b"null")
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return [item for item in data["items"] if isinstance(item, dict)]
    return []


@router.get("/bridge/approvals", response_model=list[BridgeApprovalGroup])
async def list_remote_approvals(
    status: str = "pending",
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> list[BridgeApprovalGroup]:
    """把所有出站连接上「待批」的审批单聚成一组，供审批页直接渲染。"""
    common.ensure_enabled()
    manager = get_bridge_manager()
    groups: list[BridgeApprovalGroup] = []
    for record in service.list_connections(db, direction=service.DIRECTION_OUTBOUND):
        if not manager.is_connected(record.connection_id):
            groups.append(
                BridgeApprovalGroup(
                    connection_id=record.connection_id,
                    connection_name=record.name,
                    peer_instance_id=record.peer_instance_id,
                    connected=False,
                    error="连接未建立",
                )
            )
            continue
        try:
            code, _, body = await manager.request(
                record.connection_id,
                "GET",
                "/api/v1/approvals",
                query=f"status={status}",
            )
        except BridgeError as exc:
            groups.append(
                BridgeApprovalGroup(
                    connection_id=record.connection_id,
                    connection_name=record.name,
                    peer_instance_id=record.peer_instance_id,
                    connected=False,
                    error=str(exc),
                )
            )
            continue
        groups.append(
            BridgeApprovalGroup(
                connection_id=record.connection_id,
                connection_name=record.name,
                peer_instance_id=record.peer_instance_id,
                connected=True,
                approvals=_items(body) if code == 200 else [],
                error=None if code == 200 else f"对端返回 {code}",
            )
        )
    return groups


@router.get("/bridge/connections/{connection_ident}/approvals")
async def list_connection_approvals(
    connection_ident: str,
    status: str = "pending",
    limit: int = 50,
    offset: int = 0,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    common.ensure_enabled()
    record = common.resolve(db, connection_ident)
    code, headers, body = await common.proxy(
        record,
        "GET",
        "/api/v1/approvals",
        query=f"status={status}&limit={limit}&offset={offset}",
    )
    return common.passthrough(code, headers, body)


@router.post("/bridge/connections/{connection_ident}/approvals/{approval_id}/{action}")
async def decide_remote_approval(
    connection_ident: str,
    approval_id: str,
    action: str,
    request: Request,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> Response:
    common.ensure_enabled()
    if action not in _ALLOWED_ACTIONS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "只支持 approve / reject / answer", status_code=422)
    record = common.resolve(db, connection_ident)
    body = await common.read_body(request)
    code, headers, payload = await common.proxy(
        record,
        "POST",
        f"/api/v1/approvals/{approval_id}/{action}",
        headers={"content-type": "application/json"},
        body=body,
    )
    return common.passthrough(code, headers, payload)
