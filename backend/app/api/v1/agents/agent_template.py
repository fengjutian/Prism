"""Agent 模板：浏览角色模板，并按模板创建一个 Agent。

模板是**只读目录**（随代码发布的内容），创建出来的 Agent 是普通的 Agent 行——
可编辑、可绑技能、可被 `spawn_subagent` 派活。模板本身不产生任何执行能力。

见 docs/features/agents/agent-templates.md。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.schemas.dto import (
    AgentRead,
    AgentTemplateDefaultsRead,
    AgentTemplateDetailRead,
    AgentTemplateDivisionRead,
    AgentTemplateInstallDefaults,
    AgentTemplateInstantiate,
    AgentTemplateInstantiateRead,
    AgentTemplateListRead,
    AgentTemplateRead,
    ErrorEnvelope,
    QuickPromptRead,
)
from app.services.agents.catalog.template_state import snapshot
from app.services.agents.catalog import agent_templates, agent_versions
from app.services.audit.service import AuditService

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

router = APIRouter(prefix="/api/v1", tags=["agent-templates"], dependencies=[Depends(get_principal)])


@router.get("/agent-templates", response_model=AgentTemplateListRead)
def list_agent_templates(
    locale: str = Query(agent_templates.DEFAULT_LOCALE, max_length=16),
    division: str | None = Query(default=None, max_length=64),
    q: str | None = Query(default=None, max_length=100),
    _principal: Principal = Depends(require_permission(READ)),
):
    """列出角色模板。

    `locale` 决定用哪一语言的名字与正文；**没有对应语言的角色不回落**，
    所以中文下会多出 54 个只有中文的角色。
    """
    catalog = agent_templates.get_catalog()
    normalized = agent_templates.normalize_locale(locale)
    templates = catalog.list_templates(locale=normalized, division=division, query=q)
    divisions = catalog.list_divisions(locale=normalized)
    return AgentTemplateListRead(
        templates=[
            AgentTemplateRead(
                slug=item.slug,
                division=item.division,
                name=item.name,
                description=item.description,
                emoji=item.emoji,
                color=item.color,
                vibe=item.vibe,
                welcome_message=item.expert.welcome_message if item.expert else "",
                quick_prompts=[
                    QuickPromptRead(
                        title=prompt.title,
                        prompt=prompt.prompt,
                        icon=prompt.icon,
                        color=prompt.color,
                    )
                    for prompt in (item.expert.quick_prompts if item.expert else ())
                ],
                bundled_skills=list(item.expert.skills if item.expert else ()),
                bundled_tools=list(item.expert.tools if item.expert else ()),
                bundled_subagents=[spec.name for spec in (item.expert.subagents if item.expert else ())],
                default_expert=bool(item.expert and item.expert.default_expert),
            )
            for item in templates
        ],
        divisions=[
            AgentTemplateDivisionRead(id=item.id, label=item.label, icon=item.icon, color=item.color)
            for item in divisions
        ],
        locale=normalized,
        total=len(templates),
    )


@router.get("/agent-templates/{slug}", response_model=AgentTemplateDetailRead)
def get_agent_template(
    slug: str,
    locale: str = Query(agent_templates.DEFAULT_LOCALE, max_length=16),
    _principal: Principal = Depends(require_permission(READ)),
):
    """模板详情：含正文，供创建前预览。"""
    template = agent_templates.require_template(slug, locale=locale)
    expert = template.expert
    return AgentTemplateDetailRead(
        version=snapshot(template)["version"],
        slug=template.slug,
        division=template.division,
        name=template.name,
        description=template.description,
        emoji=template.emoji,
        color=template.color,
        vibe=template.vibe,
        welcome_message=expert.welcome_message if expert else "",
        quick_prompts=[
            QuickPromptRead(
                title=prompt.title,
                prompt=prompt.prompt,
                icon=prompt.icon,
                color=prompt.color,
            )
            for prompt in (expert.quick_prompts if expert else ())
        ],
        bundled_skills=list(expert.skills if expert else ()),
        bundled_tools=list(expert.tools if expert else ()),
        bundled_subagents=[spec.name for spec in (expert.subagents if expert else ())],
        default_expert=bool(expert and expert.default_expert),
        content=template.content,
        locale=template.locale,
    )


@router.post(
    "/agent-templates/{slug}/instantiate",
    response_model=AgentTemplateInstantiateRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def instantiate_agent_template(
    slug: str,
    payload: AgentTemplateInstantiate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """按模板创建一个 Agent。

    走的是**普通 Agent 的创建路径**：建完存 v1、写审计。
    模板正文直接作为 system prompt；超出上限时截断并在响应里说明。
    """
    template = agent_templates.require_template(slug, locale=payload.locale)
    agent, truncated = agent_templates.instantiate_agent(
        db,
        template,
        name=payload.name,
        description=payload.description,
        model=payload.model,
        skill_names=payload.skill_names,
        secret_names=payload.secret_names,
    )
    agent_versions.create_version(
        db,
        agent,
        source=agent_versions.SOURCE_AUTO,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="agent.create",
        actor=principal_actor(principal),
        resource=f"agent:{agent.id}",
        decision="allow",
        reason="从模板创建 Agent",
        detail={"name": agent.name, "model": agent.model, "template": template.slug},
    )
    db.commit()
    db.refresh(agent)
    return AgentTemplateInstantiateRead(
        agent=AgentRead.model_validate(agent, from_attributes=True),
        truncated=truncated,
        system_prompt_max_chars=agent_templates.system_prompt_limit(),
    )


@router.post(
    "/agent-templates/install-defaults",
    response_model=AgentTemplateDefaultsRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def install_default_experts(
    payload: AgentTemplateInstallDefaults,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """一键安装默认专家。

    「哪些是默认专家」由模板库的 `default_expert` 决定，接口只负责装——
    新增一个默认专家只需要改 `experts.json`，不用动接口和前端。

    同名 Agent 已存在就跳过（`skipped`），所以重复调用是安全的、幂等的补齐动作。
    """
    created, skipped, truncated = agent_templates.install_defaults(db, locale=payload.locale)
    for agent in created:
        agent_versions.create_version(
            db,
            agent,
            source=agent_versions.SOURCE_AUTO,
            actor=principal_actor(principal),
        )
        AuditService(db).record(
            action="agent.create",
            actor=principal_actor(principal),
            resource=f"agent:{agent.id}",
            decision="allow",
            reason="安装默认专家",
            detail={"name": agent.name, "model": agent.model},
        )
    db.commit()
    for agent in created:
        db.refresh(agent)
    return AgentTemplateDefaultsRead(
        created=[AgentRead.model_validate(agent, from_attributes=True) for agent in created],
        skipped=skipped,
        truncated=truncated,
    )
