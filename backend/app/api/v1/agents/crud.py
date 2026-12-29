"""Agent 资源本体：增删改查。

校验、授权、审计各归各的位置：`assert_*_exist` 是服务层的「引用完整性」校验，
`abac.enforce` 是资源级授权，审计只记**改了哪些字段**（不记值）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.contracts import NOT_FOUND_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.pagination import PageParams
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, KnowledgeBase
from app.schemas.agents import ToolSyncPlan
from app.schemas.dto import AgentCapabilityReadinessRead, AgentCreate, AgentRead, AgentUpdate, Page, as_read
from app.services.agents.catalog import agent_templates, agent_versions, tool_sync
from app.services.agents.catalog.default_agent import ensure_default_agent
from app.services.agents.catalog.template_state import snapshot
from app.services.agents.tools.capability_readiness import inspect_capability_readiness
from app.services.artifacts.deletion import delete_conversation_artifacts
from app.services.audit.service import AuditService
from app.services.conversations.conversation_settings import normalize_knowledge_base_ids
from app.services.governance import abac
from app.services.governance.secrets import assert_secrets_exist
from app.services.identity import user_groups
from app.services.model_providers.local_catalog import effective_default_model
from app.services.persona.loader import validate_persona_code
from app.services.skills_catalog.skills import assert_skills_exist
from app.services.tooling.core.catalog import assert_tools_exist
from app.services.tooling.workspace.default_directory import resolve_directory
from app.services.tooling.workspace.local_directory import local_directory_grant_key

router = APIRouter()


def _default_knowledge_ids(db: Session, principal: Principal, values: list[str]) -> list[str]:
    ids = normalize_knowledge_base_ids(db, values)
    for base_id in ids:
        base = db.scalar(select(KnowledgeBase).where(KnowledgeBase.id == base_id))
        if base is None or base.is_system:
            raise AppError(ErrorCode.VALIDATION_ERROR, "不可设置该默认知识库", status_code=422)
        abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    return ids


@router.post("/agents", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def create_agent(
    payload: AgentCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    assert_skills_exist(db, payload.skill_names)
    assert_secrets_exist(db, payload.secret_names)
    data = payload.model_dump()
    data["default_knowledge_base_ids"] = _default_knowledge_ids(db, principal, payload.default_knowledge_base_ids)
    data["model"] = data["model"] or effective_default_model()
    # 资源级授权的归属人：登录人优先，没有登录人时用凭据。
    data["owner_id"] = abac.owner_of(principal)
    item = Agent(**data)
    db.add(item)
    db.flush()
    # 建完就存 v1：版本列表要是一条完整的状态序列，第一版就是初始状态。
    agent_versions.create_version(
        db,
        item,
        source=agent_versions.SOURCE_AUTO,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="agent.create",
        actor=principal_actor(principal),
        resource=f"agent:{item.id}",
        decision="allow",
        reason="创建 Agent",
        detail={"name": item.name, "model": item.model},
    )
    db.commit()
    db.refresh(item)
    return item


@router.get("/agents", response_model=Page[AgentRead])
def list_agents(
    page: PageParams = Depends(),
    ensure_default: bool = Query(
        False,
        description="该租户还没有任何 Agent 时，按需建一个默认 Agent",
    ),
    eval_only: bool = False,
    include_eval: bool = Query(
        False,
        description=(
            "是否包含评测自动创建的 Agent（source=eval）。"
            "默认不含：每跑一次评测就会多出几条这样的记录，混在真实 Agent 里会让工作区看着像被污染。"
            "要看它们（或清理）时显式传 true。"
        ),
    ),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    # 空租户按需建一个默认 Agent——空列表对新用户是死路。
    #
    # **必须显式传参才建**，不能无条件建：
    # ① GET 不该隐式创建资源（列表接口的语义是「列出有什么」）；
    # ② 「这个租户一个 Agent 都没有」是租户隔离测试要断言的事实，
    #    无条件建会把空租户变成非空，破坏隔离语义。
    # 建不出来也不报错（见 ensure_default_agent）：进工作区不该被默认 Agent 卡住。
    if ensure_default:
        ensure_default_agent(db)
    # 评测 Agent 的过滤条件在两条取数路径（直接分页 / ABAC 先取全量再切页）上
    # 必须一致，否则总数和列表会对不上，所以只在这里构造一次。
    conditions = [] if include_eval else [Agent.source != "eval"]
    if eval_only:
        conditions = [Agent.source == "eval"]
    total = db.scalar(select(func.count()).select_from(Agent).where(*conditions)) or 0
    items = db.scalars(
        # 用 id 兜底排序，保证分页边界稳定（created_at 可能相同）。
        select(Agent)
        .where(*conditions)
        .order_by(Agent.created_at.desc(), Agent.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    if abac.has_rules(db, resource_type="agent"):
        # 规则可以匹配任意资源属性，只能在应用层逐行判定。
        # 代价是「先取全量再分页」；Agent 数量在这个量级下可接受。
        all_items = db.scalars(select(Agent).where(*conditions).order_by(Agent.created_at.desc(), Agent.id)).all()
        allowed = abac.visible(db, _principal, action="read", resource_type="agent", items=all_items)
        total = len(allowed)
        items = allowed[page.offset : page.offset + page.limit]
    return Page[AgentRead](items=as_read(AgentRead, items), total=total, limit=page.limit, offset=page.offset)


@router.get("/agents/{agent_id}", response_model=AgentRead, responses=NOT_FOUND_ERRORS)
def get_agent(
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=item)
    return item


@router.get(
    "/agents/{agent_id}/capability-readiness",
    response_model=AgentCapabilityReadinessRead,
    response_model_exclude_unset=True,
    responses=NOT_FOUND_ERRORS,
)
def get_agent_capability_readiness(
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=item)
    report = inspect_capability_readiness(db, item)
    payload: dict[str, Any] = {
        "status": report.status,
        "active_skills": list(report.active_skills),
        "missing_skills": list(report.missing_skills),
        "disabled_skills": list(report.disabled_skills),
        "available_tools": list(report.available_tools),
        "denied_tools": list(report.denied_tools),
        "unavailable_tools": list(report.unavailable_tools),
        "missing_secrets": list(report.missing_secrets),
        "tool_scope": report.tool_scope,
    }
    # 本接口开了 response_model_exclude_unset=True：空集合不传，响应里就不出现这个键。
    # 所以这里不能无条件传值，只能按需塞进 payload。
    if report.tool_issues:
        payload["tool_issues"] = report.tool_issues
    if report.approval_tools:
        payload["approval_tools"] = list(report.approval_tools)
    return AgentCapabilityReadinessRead(**payload)


@router.post("/agents/{agent_id}/capability-plan", responses=NOT_FOUND_ERRORS)
def preview_agent_capabilities(
    agent_id: str,
    payload: ToolSyncPlan,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=item)
    return tool_sync.preview(db, item, payload)


@router.get("/agents/{agent_id}/directory-grant", responses=NOT_FOUND_ERRORS)
def directory_grant_valid(
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> bool:
    """Check the saved grant without listing files or exposing the directory key."""
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=item)
    return bool(
        item.local_directory_access in {"read", "edit"}
        and item.local_directory_grant_key
        and item.local_directory_grant_key == local_directory_grant_key(agent_id)
    )


@router.post("/agents/{agent_id}/directory-grant", responses=NOT_FOUND_ERRORS)
def prepare_directory_grant(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> dict:
    """Restore the default workspace only for an already authorized agent."""
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=item)
    state = resolve_directory(db, item)
    if state["changed"]:
        db.commit()
    return state


@router.patch("/agents/{agent_id}", response_model=AgentRead, responses=NOT_FOUND_ERRORS)
def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=item)
    access_changed = (
        payload.local_directory_access is not None
        and payload.local_directory_access != item.local_directory_access
    )
    wants_grant = payload.local_directory_access in {"read", "edit"} or (
        payload.refresh_local_directory_grant and item.local_directory_access in {"read", "edit"}
    )
    requested_grant_key = local_directory_grant_key(agent_id) if wants_grant else None
    grant_refresh = (
        payload.refresh_local_directory_grant
        and not access_changed
        and item.local_directory_access in {"read", "edit"}
        and (requested_grant_key is None or requested_grant_key != item.local_directory_grant_key)
    )
    if (access_changed or grant_refresh) and not principal.can(WRITE_POLICY):
        raise AppError(ErrorCode.POLICY_DENIED, "修改本地目录权限需要 write:policy 权限", status_code=403)
    if access_changed or grant_refresh:
        grant_key = None if payload.local_directory_access == "deny" else requested_grant_key
        if payload.local_directory_access != "deny" and grant_key is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "无法校验工作目录，请确认桌面端连接的是本机服务，并重新选择可用目录。",
                status_code=422,
            )
        item.local_directory_grant_key = grant_key
    if "skill_names" in payload.model_fields_set:
        assert_skills_exist(db, payload.skill_names)
    if "secret_names" in payload.model_fields_set:
        assert_secrets_exist(db, payload.secret_names or [])
    if "tool_names" in payload.model_fields_set:
        assert_tools_exist(db, payload.tool_names)
        if payload.tool_scope is None and item.tool_scope != "none":
            payload.tool_scope = "allowlist" if payload.tool_names else item.tool_scope
    if payload.tool_scope == "all_allowed":
        payload.tool_names = []
    # 人设代号：写了就必须是**存在**的人设（否则 422），显式 null 表示清掉人设。
    # 校验在写入前做——不存在的代号不该先进库再报错。
    if "persona_code" in payload.model_fields_set and payload.persona_code is not None:
        payload.persona_code = validate_persona_code(payload.persona_code)
    before = agent_versions.snapshot_of(item)
    before_persona = item.persona_code
    knowledge_changed = payload.default_knowledge_base_ids is not None and payload.default_knowledge_base_ids != (
        item.default_knowledge_base_ids or []
    )
    if knowledge_changed:
        payload.default_knowledge_base_ids = _default_knowledge_ids(
            db, principal, payload.default_knowledge_base_ids or []
        )
    if payload.tool_sync:
        if (payload.tool_scope or item.tool_scope) != "allowlist" or "tool_names" in payload.model_fields_set:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "同步工具包需要指定工具范围，且不能同时覆盖绑定列表。", status_code=422
            )
        assert_tools_exist(db, sorted(set(payload.tool_sync.tool_names or []) - set(item.tool_names or [])))
        tool_sync.apply_sync(db, item, payload.tool_sync)
    if sync := payload.template_sync:
        template = agent_templates.require_template(sync.slug, locale=sync.locale)
        state = snapshot(template)
        if state["version"] != sync.version:
            raise AppError(ErrorCode.VALIDATION_ERROR, "模板已更新，请重新检查后再保存。", status_code=409)
        previous = (item.template_state or {}).get("tool_sync")
        if previous:
            state["tool_sync"] = previous
        else:
            state["tool_sync"] = {"managed": (item.template_state or {}).get("baseline", {}).get("tool_names", [])}
        item.template_state = state
    for key, value in payload.model_dump(
        exclude_unset=True, exclude={"refresh_local_directory_grant", "template_sync", "tool_sync"}
    ).items():
        setattr(item, key, value)
    if item.local_directory_access in {"read", "edit"}:
        item.directory_guard_enabled = True
    db.flush()
    # 保存**之后**存一版：这样最后一版就是当前状态，回滚目标就是"第 N 版"。
    # 真的没改就不存——否则一次误触的重复保存会在历史里留下一条噪声版本。
    after = agent_versions.snapshot_of(item)
    changed = agent_versions.changed_fields(before, after)
    audit_changed = [*changed, "local_directory_access"] if access_changed else changed
    audit_changed = [
        *audit_changed,
        *sorted(payload.model_fields_set & {"tool_names", "tool_scope", "template_sync", "tool_sync"}),
    ]
    if grant_refresh:
        audit_changed = [*audit_changed, "local_directory_grant"]
    if knowledge_changed:
        audit_changed = [*audit_changed, "default_knowledge_base_ids"]
    if changed:
        agent_versions.create_version(
            db,
            item,
            source=agent_versions.SOURCE_AUTO,
            actor=principal_actor(principal),
        )
    AuditService(db).record(
        action="agent.update",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="修改 Agent 配置",
        # 只记改了哪些字段，不记值：审计里不该躺着完整的 prompt 正文
        detail={"changed_fields": audit_changed},
    )
    # 切换人设会**改变 Agent 的行为**，单独留一条审计：
    # 只记代号（那是公开的分类名），不记人设正文。
    if item.persona_code != before_persona:
        AuditService(db).record(
            action="agent.persona.changed",
            actor=principal_actor(principal),
            resource=f"agent:{agent_id}",
            decision="allow",
            reason="切换 Agent 人设",
            detail={
                "from": before_persona or "",
                "to": item.persona_code or "",
                # 人设只影响**之后**的消息，历史里的旧人设产物不动。
                "scope": "future-messages-only",
            },
        )
    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/agents/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=NOT_FOUND_ERRORS,
)
def delete_agent(
    agent_id: str,
    eval_only: bool = False,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=item)
    if eval_only and item.source != "eval":
        raise AppError(ErrorCode.VALIDATION_ERROR, "仅可清理评测 Agent", status_code=422)
    AuditService(db).record(
        action="agent.delete",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="删除 Agent",
        detail={"name": item.name},
    )
    # 资源没了，共享记录跟着回收：留着只会让「共享给谁」的列表指向幽灵。
    user_groups.revoke_resource(db, resource_type="agent", resource_id=agent_id)
    conversation_ids = list(db.scalars(select(Conversation.id).where(Conversation.agent_id == agent_id)))
    delete_conversation_artifacts(db, conversation_ids)
    db.delete(item)
    db.commit()
