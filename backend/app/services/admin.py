"""平台超管的跨租户查询。

跨租户读**只有一种做法**：给查询显式加
`.execution_options(**{INCLUDE_ALL_TENANTS: True})`。
ORM 的租户过滤（`app/db/tenancy.py` 的 `with_loader_criteria`）只作用于
TenantScoped 子类，所以：

- `Tenant`（租户表本身）**不是** TenantScoped——它就是隔离边界，
  查租户列表天然跨租户，不需要这个开关；
- `Membership` / `ApiKey` / `Run` / `ToolDefinition` / `ToolArtifact` / `AuditLog`
  都是 TenantScoped，**必须**显式带上开关，否则平台超管只能看到自己租户的数据。

绕过隔离的行为集中在本文件里，路由层只负责参数与 DTO 转换。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import (
    ApiKey,
    AuditLog,
    Membership,
    Run,
    Tenant,
    ToolArtifact,
    ToolDefinition,
)

STATUS_ACTIVE = "active"
STATUS_DISABLED = "disabled"
VALID_STATUSES = (STATUS_ACTIVE, STATUS_DISABLED)


@dataclass(frozen=True)
class TenantSummary:
    """租户 + 它的成员数与密钥数。"""

    tenant: Tenant
    member_count: int = 0
    api_key_count: int = 0


class AdminService:
    """平台超管控制台的数据访问。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # 概览
    # ------------------------------------------------------------------

    def overview(self) -> dict[str, int]:
        """平台级计数（跨租户）。"""
        return {
            "tenants": self._count(Tenant),
            "active_tenants": self._count_where(Tenant, Tenant.status == STATUS_ACTIVE),
            "api_keys": self._count(ApiKey),
            "memberships": self._count(Membership),
            "tool_definitions": self._count(ToolDefinition),
            "runs": self._count(Run),
            "artifacts": self._count(ToolArtifact),
            "audit_logs": self._count(AuditLog),
        }

    # ------------------------------------------------------------------
    # 租户
    # ------------------------------------------------------------------

    def tenants(self) -> list[TenantSummary]:
        """全部租户 + 每个租户的成员数与密钥数。

        `Tenant` 本身不是 TenantScoped，所以这里**不需要** include_all_tenants：
        查租户列表天然就是跨租户的。
        """
        tenants = list(
            self._db.scalars(select(Tenant).order_by(Tenant.created_at, Tenant.id)).all()
        )
        member_counts = self._group_counts(Membership)
        key_counts = self._group_counts(ApiKey)
        return [
            TenantSummary(
                tenant=tenant,
                member_count=member_counts.get(tenant.id, 0),
                api_key_count=key_counts.get(tenant.id, 0),
            )
            for tenant in tenants
        ]

    def tenant_detail(self, tenant_id: str) -> TenantSummary:
        """单个租户 + 它的成员数与密钥数。租户不存在 → 404。"""
        tenant = self._require_tenant(tenant_id)
        return TenantSummary(
            tenant=tenant,
            member_count=self._count_where(Membership, Membership.tenant_id == tenant_id),
            api_key_count=self._count_where(ApiKey, ApiKey.tenant_id == tenant_id),
        )

    def set_tenant_status(self, tenant_id: str, status: str) -> tuple[Tenant, str]:
        """启用/停用租户，返回 (租户, 原状态)。

        **不提交**：调用方要在同一次事务里写审计记录再一起提交，
        否则「停用租户」与「记下这次停用」会分成两笔事务。
        """
        if status not in VALID_STATUSES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"未知租户状态 {status}（只能是 {STATUS_ACTIVE} 或 {STATUS_DISABLED}）",
                status_code=422,
            )
        tenant = self._require_tenant(tenant_id)
        before = tenant.status
        tenant.status = status
        self._db.flush()
        return tenant, before

    # ------------------------------------------------------------------
    # 成员与密钥
    # ------------------------------------------------------------------

    def members(self, tenant_id: str) -> list[Membership]:
        """某个租户的成员（跨租户读）。"""
        self._require_tenant(tenant_id)
        return list(
            self._db.scalars(
                select(Membership)
                .where(Membership.tenant_id == tenant_id)
                .order_by(Membership.created_at, Membership.id)
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )

    def api_keys(self, tenant_id: str) -> list[ApiKey]:
        """某个租户的密钥（跨租户读）。

        调用方只取摘要字段——库里本来就只有 SHA-256 摘要，没有明文。
        """
        self._require_tenant(tenant_id)
        return list(
            self._db.scalars(
                select(ApiKey)
                .where(ApiKey.tenant_id == tenant_id)
                .order_by(ApiKey.created_at, ApiKey.id)
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------

    def audit_logs(self, *, limit: int, offset: int) -> tuple[list[AuditLog], int]:
        """跨租户审计日志，按时间倒序。返回 (本页, 总条数)。"""
        total = self._count(AuditLog)
        items = list(
            self._db.scalars(
                select(AuditLog)
                .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                .limit(limit)
                .offset(offset)
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )
        return items, total

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _require_tenant(self, tenant_id: str) -> Tenant:
        """按 id 取租户。`Tenant` 不受租户过滤保护，所以这里天然跨租户。"""
        tenant = self._db.get(Tenant, tenant_id)
        if tenant is None:
            raise AppError(ErrorCode.NOT_FOUND, f"租户 {tenant_id} 不存在", status_code=404)
        return tenant

    def _count(self, model) -> int:
        """跨租户计数。

        `count()` 同样会被租户过滤影响（见 `app/db/tenancy.py` 的模块说明），
        所以这里必须显式带上 include_all_tenants。
        """
        total = self._db.scalar(
            select(func.count())
            .select_from(model)
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        return int(total or 0)

    def _count_where(self, model, *conditions) -> int:
        """带条件的跨租户计数。"""
        statement = select(func.count()).select_from(model)
        if conditions:
            statement = statement.where(*conditions)
        total = self._db.scalar(
            statement.execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        return int(total or 0)

    def _group_counts(self, model) -> dict[str, int]:
        """按 tenant_id 分组的跨租户计数。"""
        rows = self._db.execute(
            select(model.tenant_id, func.count())
            .group_by(model.tenant_id)
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        ).all()
        return {row[0]: int(row[1]) for row in rows}
