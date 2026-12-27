"""治理域：策略规则 + 审计。

同包的 ABAC、审批和策略管理路由由 `app.api.router` 单独注册，以保留全局注册顺序。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import COMMON_ERRORS
from app.api.deps import get_principal
from app.api.v1.governance import audit, egress_command_rules, network_events, policy

router = APIRouter(
    prefix="/api/v1",
    responses=COMMON_ERRORS,
    dependencies=[Depends(get_principal)],
)

router.include_router(policy.router)
router.include_router(audit.router)
router.include_router(network_events.router)
router.include_router(egress_command_rules.router)
