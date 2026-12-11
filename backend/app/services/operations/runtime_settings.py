"""租户级运行时配置的读写服务。

## 三条不变量

1. **值加密落库**：复用 `services/governance/secrets.py` 的 AES-256-GCM 基建（密钥是
   `settings.secrets_key`），AAD 绑定「租户 + 键」——把 A 租户的密文搬到
   B 租户的同名条目下会解密失败，而不是悄悄生效。
2. **列表接口不给明文**：只给 `has_value` 布尔（照
   `services/model_providers/local_catalog.py` 的 `has_key` 做法）。
3. **先审计后执行**：改运行时配置是敏感操作，审计独立落库，
   写操作失败也留痕。

## 租户隔离

所有查询都显式带 `tenant_id == current_tenant()`；`RuntimeSetting` 本身是
`TenantScoped`，ORM 的租户过滤也会生效。两道过滤缺一不可。
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import RuntimeSetting, now_utc
from app.services.audit.service import AuditService
from app.services.governance.secrets import decrypt_for_aad, encrypt_for_aad

logger = logging.getLogger(__name__)

# 审计动作名
ACTION_UPDATE = "runtime_settings.update"
ACTION_DELETE = "runtime_settings.delete"

# 改完要立刻重扫工具注册表的键：否则配好了也要等重启，工具页看不见。
# 值 = (模块, 函数名)；函数内部自己判定条件（配置不全时就是空操作）。
TOOL_SYNC_TARGETS: dict[str, tuple[str, str]] = {
    "web_search_provider": ("app.services.tooling.builtin.web", "ensure_web_tools"),
    "web_search_endpoint": ("app.services.tooling.builtin.web", "ensure_web_tools"),
    "browser_enabled": ("app.services.browser.tools", "ensure_browser_tools"),
    "skill_manager_tools_enabled": ("app.services.tooling.builtin.skills", "ensure_skill_tools"),
}


def aad_for(tenant_id: str, key: str) -> bytes:
    """AAD 绑定「租户 + 键」。

    与 Secret 的 `secret:租户:名称`、渠道的 `channel:租户:渠道:字段` 同一思路：
    密文不能从一个作用域搬到另一个作用域。
    """
    return f"runtime-setting:{tenant_id}:{key}".encode()


def encode_value(value: Any, value_type: str) -> str:
    """把值转成存进密文里的文本。"""
    if value_type == "bool":
        return "true" if value else "false"
    return str(value)


def decode_value(text: str, value_type: str) -> Any:
    """把密文里的文本转回值。类型由 `value_type` 决定。"""
    if value_type == "int":
        return int(text)
    if value_type == "float":
        return float(text)
    if value_type == "bool":
        return text.strip().lower() == "true"
    return text


def read_tenant_values(db: Session, keys: list[str]) -> dict[str, Any]:
    """一次读完当前租户在若干键上的覆盖值；没有覆盖的键不出现。

    只读当前租户：调用方必须已经处在对应的租户上下文里
    （`app/core/runtime_config.py` 的 `_read_tenant_values` 会先做一次比对）。

    **类型对不上就当没有覆盖**：白名单里某个键的类型改了之后，
    旧行里的值不能按新类型去解释（也不该悄悄换个类型生效）——
    回落到环境变量 / 默认值才对。
    """
    if not keys:
        return {}
    tenant_id = current_tenant()
    rows = db.scalars(
        select(RuntimeSetting).where(
            RuntimeSetting.tenant_id == tenant_id,
            RuntimeSetting.key.in_(list(keys)),
        )
    ).all()
    values: dict[str, Any] = {}
    for row in rows:
        spec = runtime_config.WHITELIST.get(row.key)
        if spec is None or spec.value_type != row.value_type:
            continue
        plaintext = decrypt_for_aad(row.value, aad_for(tenant_id, row.key), label=f"运行时配置 {row.key}")
        values[row.key] = decode_value(plaintext, row.value_type)
    return values


class RuntimeSettingService:
    """租户级运行时配置的读写。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    # -- 读 ---------------------------------------------------------------

    def list_rows(self) -> list[RuntimeSetting]:
        """当前租户已配置的全部键（按键名排序）。"""
        tenant_id = current_tenant()
        return list(
            self._db.scalars(
                select(RuntimeSetting).where(RuntimeSetting.tenant_id == tenant_id).order_by(RuntimeSetting.key)
            ).all()
        )

    def get_row(self, key: str) -> RuntimeSetting | None:
        """当前租户某个键的配置行；没有则 `None`。"""
        tenant_id = current_tenant()
        return self._db.scalars(
            select(RuntimeSetting).where(
                RuntimeSetting.tenant_id == tenant_id,
                RuntimeSetting.key == key,
            )
        ).first()

    # -- 写 ---------------------------------------------------------------

    def upsert(self, *, key: str, value: Any, actor: str) -> RuntimeSetting:
        """写入（或覆盖）一个租户级运行时配置。

        白名单外的键、类型不对、越界的值一律 422，并且**留一条 deny 审计**——
        「谁试图把凭据写进这条路」本身就是需要留痕的事。
        """
        spec = self._require_allowed_audited(key, actor)
        try:
            typed = runtime_config.coerce(spec, value)
        except AppError as exc:
            self._audit(
                ACTION_UPDATE,
                actor=actor,
                key=key,
                decision="deny",
                reason=exc.message,
                detail={"key": key[:120], "value_type": spec.value_type},
            )
            raise

        tenant_id = current_tenant()
        # 先审计后执行：审计先独立落库，之后写操作失败也留痕。
        self._audit(
            ACTION_UPDATE,
            actor=actor,
            key=key,
            decision="allow",
            reason="修改租户级运行时配置",
            detail={"key": key, "value_type": spec.value_type},
        )

        ciphertext = encrypt_for_aad(encode_value(typed, spec.value_type), aad_for(tenant_id, key))
        row = self.get_row(key)
        if row is None:
            row = RuntimeSetting(
                id=str(uuid4()),
                tenant_id=tenant_id,
                key=key,
                value=ciphertext,
                value_type=spec.value_type,
                updated_by=actor,
                created_at=now_utc(),
                updated_at=now_utc(),
            )
            self._db.add(row)
        else:
            row.value = ciphertext
            row.value_type = spec.value_type
            row.updated_by = actor
            row.updated_at = now_utc()
        try:
            self._db.commit()
        except IntegrityError as exc:
            # 并发写同一个键：(tenant_id, key) 唯一约束兜底。
            self._db.rollback()
            raise AppError(ErrorCode.CONFLICT, "该租户的同名运行时配置已存在", status_code=409) from exc
        # 立刻失效缓存：改完就要生效，不必重启，也不必等缓存过期。
        runtime_config.invalidate_tenant(tenant_id)
        self._sync_tools(key)
        return row

    def _sync_tools(self, key: str) -> None:
        """配置改完立刻补注册：不用重启，工具页马上能看到对应工具。

        只「补」不「改」：已存在的行一律不动（管理员停用过就不该被改回来）；
        条件不满足时对应 `ensure_*` 自然什么都不做。
        """
        target = TOOL_SYNC_TARGETS.get(key)
        if target is None:
            return
        # 技能工具没有自带的开关判断（由调用方决定要不要叫它），这里补上
        if key == "skill_manager_tools_enabled" and not settings.skill_manager_tools_enabled:
            return
        module_name, func_name = target
        try:
            from importlib import import_module

            ensure = getattr(import_module(module_name), func_name)
            ensure(self._db)
            self._db.commit()
        except Exception:  # 配置已经写成功，工具扫描失败不该把它一起回滚
            self._db.rollback()
            logger.warning(
                "sync tools after runtime setting failed",
                extra={"fields": {"key": key}},
                exc_info=True,
            )

    def delete(self, *, key: str, actor: str) -> None:
        """删除一个租户级覆盖（回到环境变量 / 默认值）。不存在也算成功（幂等）。"""
        self._require_allowed_audited(key, actor, action=ACTION_DELETE)
        tenant_id = current_tenant()
        self._audit(
            ACTION_DELETE,
            actor=actor,
            key=key,
            decision="allow",
            reason="删除租户级运行时配置",
            detail={"key": key},
        )
        row = self.get_row(key)
        if row is not None:
            self._db.delete(row)
        self._db.commit()
        runtime_config.invalidate_tenant(tenant_id)

    # -- 内部 -------------------------------------------------------------

    def _require_allowed_audited(
        self,
        key: str,
        actor: str,
        *,
        action: str = ACTION_UPDATE,
    ) -> runtime_config.SettingSpec:
        """白名单校验；被拒时留一条 deny 审计再抛 422。"""
        try:
            return runtime_config.require_allowed(key)
        except AppError as exc:
            self._audit(
                action,
                actor=actor,
                key=key,
                decision="deny",
                reason=exc.message,
                detail={"key": key[:120], "value_type": None},
            )
            raise

    def _audit(
        self,
        action: str,
        *,
        actor: str,
        key: str,
        decision: str,
        reason: str,
        detail: dict[str, Any],
    ) -> None:
        """写一条审计并**立即提交**。

        单独提交是为了让「审计」与「写操作」分成两笔事务：
        写操作随后失败时，审计仍然在库里（失败也要留痕）。
        """
        AuditService(self._db).record(
            action=action,
            actor=actor,
            resource=f"runtime-setting:{key[:120]}",
            decision=decision,
            reason=reason,
            # 只记键与类型，**不记值**。
            detail=detail,
        )
        self._db.commit()


def require_enabled() -> None:
    """开关没开就当功能不存在（404）。

    默认关闭是这个仓的硬约束：新能力不许在没显式打开的情况下改变现有行为。
    """
    if not runtime_config.enabled():
        raise AppError(
            ErrorCode.NOT_FOUND,
            "运行时配置管理未启用（需要 RUNTIME_SETTINGS_ENABLED=true）",
            status_code=404,
        )
