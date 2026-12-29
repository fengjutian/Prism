"""工具目录（catalog）：按场景把工具名打包。

## 目录是什么，不是什么

**是**：一个**工具名的有序集合** + 一句描述。
**不是**：执行语义、权限、审批规则的另一套实现。

目录不引入任何新的执行路径。应用目录时，它做的事就是把一批工具名
写进 `agents.tool_names`——与 `agents.skill_names` 同构。
运行时仍然是原来那条路：

    Agent 绑定了哪些工具 → 工具网关校验 → 审计 → 执行

## 为什么 `tool_names` 为空 = 不限制

现有 Agent（绝大多数）没有绑定任何工具，但它们**照常能用全部已启用工具**——
工具的放行与否由 `PolicyEngine` 按策略决定（`services/governance/policy.py`）。

所以 `tool_names` 为空必须解释成「**不额外限制**」，
而不是「一个工具都不能用」——否则给老 Agent 加一列就把它们全打瞎了。
目录没应用过、字段没碰过时，运行行为与从前**逐字节一致**。

## 目录里不存在的工具名

建目录 / 应用目录时，引用了注册表里没有的工具名 → **422**，
不静默忽略：静默忽略会让「目录里少了一个工具」这件事永远没人知道。

## 出厂目录

内置几个随代码发布的目录（研发 / 数据 / 办公 / 通用），
照 `services/agents/catalog/agent_templates.py` 的做法：随代码发布、首次使用时播种。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tool_bindings import check_binding_count
from app.core.tenancy import reset_tenant, set_tenant
from app.models.entities import Agent, ToolCatalog, ToolCatalogItem, ToolDefinition
from app.services.audit.service import AuditService

logger = logging.getLogger(__name__)

# 出厂目录：随代码发布，随代码走。
# 工具名必须是注册表里真实存在的名字，否则播种时会 422（见 _builtin_catalogs）。
BUILTIN_CATALOGS: tuple[dict[str, Any], ...] = (
    {
        "name": "研发",
        "description": "代码库与版本控制：读写仓库、提交改动。",
        "tools": ("git.status", "git.diff", "git.log", "git.stage", "git.unstage", "git.commit"),
    },
    {
        "name": "数据",
        "description": "知识检索与文档读取：从知识库里找答案。",
        "tools": ("knowledge_search",),
    },
    {
        "name": "联网",
        "description": "公网检索与网页读取：知识库里没有答案时去外面找。",
        "tools": ("web_search", "web_fetch"),
    },
    {
        "name": "办公",
        "description": "办公文档处理：解析、抽取、转换文档。",
        "tools": ("office.exec",),
    },
    {
        "name": "通用",
        "description": "所有场景都该有的基础能力。",
        "tools": ("current_time", "echo", "artifact.read", "artifact.list"),
    },
)


def assert_tools_exist(db: Session, names: list[str] | None) -> None:
    """校验引用的工具名都在注册表里（建目录 / 应用目录时用）。"""
    if not names:
        return
    check_binding_count(names)
    found = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(names))).all())
    missing = [name for name in names if name not in found]
    if missing:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"工具不存在: {', '.join(missing)}",
            status_code=422,
            details={"missing": missing},
        )


def _items_of(db: Session, catalog_id: str) -> list[ToolCatalogItem]:
    return list(
        db.scalars(
            select(ToolCatalogItem)
            .where(ToolCatalogItem.catalog_id == catalog_id)
            .order_by(ToolCatalogItem.position, ToolCatalogItem.tool_name)
        ).all()
    )


def catalog_tool_names(db: Session, catalog_id: str) -> list[str]:
    return [item.tool_name for item in _items_of(db, catalog_id)]


def list_catalogs(db: Session) -> list[ToolCatalog]:
    return list(db.scalars(select(ToolCatalog).order_by(ToolCatalog.is_builtin.desc(), ToolCatalog.name)).all())


def get_catalog(db: Session, catalog_id: str) -> ToolCatalog:
    catalog = db.get(ToolCatalog, catalog_id)
    if catalog is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"工具目录不存在：{catalog_id}",
            status_code=404,
            details={"id": catalog_id},
        )
    return catalog


def create_catalog(
    db: Session,
    *,
    name: str,
    description: str,
    tool_names: list[str],
    actor: str,
) -> ToolCatalog:
    """建一个自定义目录。"""
    cleaned = [item for item in dict.fromkeys(tool_names) if item]
    assert_tools_exist(db, cleaned)

    catalog = ToolCatalog(name=name, description=description, is_builtin=False)
    db.add(catalog)
    db.flush()
    for position, tool_name in enumerate(cleaned):
        db.add(ToolCatalogItem(catalog_id=catalog.id, tool_name=tool_name, position=position))
    db.flush()
    AuditService(db).record(
        action="tool_catalog.create",
        actor=actor,
        resource=f"tool-catalog:{catalog.id}",
        decision="allow",
        reason="创建工具目录",
        detail={"name": name, "tools": cleaned},
    )
    return catalog


def apply_catalog(
    db: Session,
    *,
    catalog_id: str,
    agent_id: str,
    actor: str,
) -> tuple[Agent, list[str]]:
    """把目录里的工具一次性绑定到某个 Agent。

    **覆盖**语义：绑定后该 Agent 的 `tool_names` 就是目录里的这批工具
    （不是追加）——「应用目录」的意思是「就用这一套」。
    """
    catalog = get_catalog(db, catalog_id)
    names = catalog_tool_names(db, catalog.id)
    assert_tools_exist(db, names)

    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"Agent 不存在：{agent_id}",
            status_code=404,
            details={"id": agent_id},
        )

    before = list(agent.tool_names or [])
    agent.tool_names = names
    if agent.tool_scope != "none":
        agent.tool_scope = "allowlist"
    db.flush()
    AuditService(db).record(
        action="tool_catalog.apply",
        actor=actor,
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="应用工具目录",
        detail={
            "catalog_id": catalog.id,
            "catalog_name": catalog.name,
            "from": before,
            "to": names,
        },
    )
    return agent, names


def ensure_builtin_catalogs(db: Session, tenant_id: str | None = None) -> int:
    """播种出厂目录到某个租户。已存在就跳过。

    照 `services/skills_catalog/builtin_skills.py` 的做法：随代码发布，
    第一次用到时播种，不做 Alembic 迁移。

    跨租户播种时**必须切上下文**：目录是租户作用域的行，
    「是否已存在」的查询与写入都得落在同一个租户。
    """
    token = set_tenant(tenant_id) if tenant_id else None
    try:
        return _seed_current_tenant(db)
    finally:
        if token is not None:
            reset_tenant(token)


def _seed_current_tenant(db: Session) -> int:
    existing = set(db.scalars(select(ToolCatalog.name)).all())
    created = 0
    for spec in BUILTIN_CATALOGS:
        name = str(spec["name"])
        if name in existing:
            continue
        tools = [str(item) for item in spec["tools"]]
        # 出厂目录只收录注册表里**此刻存在**的工具：
        # 某个内建工具下线时不该让整个播种失败。
        available = set(db.scalars(select(ToolDefinition.name)).all())
        tools = [item for item in tools if item in available]
        if not tools:
            logger.warning(
                "出厂工具目录没有可用工具，已跳过",
                extra={"fields": {"catalog": name}},
            )
            continue
        catalog = ToolCatalog(
            name=name,
            description=str(spec["description"]),
            is_builtin=True,
        )
        db.add(catalog)
        db.flush()
        for position, tool_name in enumerate(tools):
            db.add(ToolCatalogItem(catalog_id=catalog.id, tool_name=tool_name, position=position))
        created += 1
    if created:
        db.flush()
    return created


def delete_catalog(db: Session, *, catalog_id: str, actor: str) -> None:
    """删一个自定义目录（出厂目录不可删）。"""
    catalog = get_catalog(db, catalog_id)
    if catalog.is_builtin:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "出厂工具目录不可删除",
            status_code=422,
            details={"id": catalog_id},
        )
    db.execute(delete(ToolCatalogItem).where(ToolCatalogItem.catalog_id == catalog.id))
    db.delete(catalog)
    db.flush()
    AuditService(db).record(
        action="tool_catalog.delete",
        actor=actor,
        resource=f"tool-catalog:{catalog_id}",
        decision="allow",
        reason="删除工具目录",
        detail={"name": catalog.name},
    )
