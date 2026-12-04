"""Tenant-scoped gate for requests carrying agent data."""

import logging
from hashlib import sha256

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var, run_id_var
from app.core.tenancy import current_tenant

logger = logging.getLogger(__name__)


def check_destination(kind: str, destination: str) -> None:
    if not settings.data_egress_enabled:
        return

    tenant_id = current_tenant()
    entry = f"{kind}:{destination}"
    allowed = entry in settings.data_egress_allowlist.get(tenant_id, ())
    principal = principal_var.get()
    logger.info(
        "data egress policy decision",
        extra={"fields": {
            "tenant_id": tenant_id,
            "run_id": run_id_var.get(),
            "actor": (principal.user_id or principal.key_id) if principal else None,
            "kind": kind,
            "destination_hash": sha256(entry.encode()).hexdigest(),
            "decision": "allow" if allowed else "deny",
        }},
    )
    if not allowed:
        raise AppError(ErrorCode.POLICY_DENIED, "数据外发目的地未获授权", status_code=403)
