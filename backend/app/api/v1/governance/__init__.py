"""治理域：策略规则 + 审计。

后续可并入同名平级模块（`api/policy` 相关的 `governance_routes.py`、`abac_routes.py`、
`approval_routes.py`、`approval_flow_routes.py`）——那时这个包才名副其实。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import COMMON_ERRORS
from app.api.deps import get_principal
from app.api.v1.governance import audit, policy

router = APIRouter(
    prefix="/api/v1",
    responses=COMMON_ERRORS,
    dependencies=[Depends(get_principal)],
)

router.include_router(policy.router)
router.include_router(audit.router)
