"""Task entry templates API."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_principal, require_permission
from app.core.security import READ, Principal
from app.services.task_templates import TASK_TEMPLATES

router = APIRouter(prefix="/api/v1", tags=["tasks"], dependencies=[Depends(get_principal)])


@router.get("/task-templates")
def list_task_templates(_principal: Principal = Depends(require_permission(READ))):
    return {"items": TASK_TEMPLATES}
