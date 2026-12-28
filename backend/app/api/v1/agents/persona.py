"""MBTI 人设接口：档案浏览、预览、按人设创建 Agent，以及 28 题测评。

**人设只在创建时生效**：本版刻意不给 `agents` 表加 `persona_mbti` 列。
`POST /personas/{code}/instantiate` 走的是**普通 Agent 的创建路径**——渲染出
的人设正文当作 system prompt，建完存 v1、写审计；创建出来之后它就是一个
普通 Agent，可编辑、可绑技能、可被 `spawn_subagent` 派活。

见 docs/features/agents/persona-mbti.md。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.schemas.dto import ErrorEnvelope
from app.schemas.persona_dto import (
    PersonaBehaviorRead,
    PersonaDimensionsRead,
    PersonaInstantiate,
    PersonaInstantiateRead,
    PersonaListRead,
    PersonaPreviewRead,
    PersonaQuestionListRead,
    PersonaQuestionRead,
    PersonaRead,
    PersonaScoreRead,
    PersonaScoreRequest,
)
from app.services.agents.catalog import agent_versions
from app.services.audit.service import AuditService
from app.services.persona import (
    MBTIProfile,
    creator,
    get_all_profiles,
    get_questions,
    loader,
)

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

router = APIRouter(prefix="/api/v1", tags=["personas"], dependencies=[Depends(get_principal)])


def _profile_to_read(profile: MBTIProfile) -> PersonaRead:
    """档案 → DTO。"""
    return PersonaRead(
        code=profile.code,
        name_zh=profile.name_zh,
        name_en=profile.name_en,
        nickname_zh=profile.nickname_zh,
        summary_zh=profile.summary_zh,
        summary_en=profile.summary_en,
        descriptors_zh=profile.descriptors_zh,
        descriptors_en=profile.descriptors_en,
        dimensions=PersonaDimensionsRead(
            ei=list(profile.dimensions.ei),
            sn=list(profile.dimensions.sn),
            tf=list(profile.dimensions.tf),
            jp=list(profile.dimensions.jp),
        ),
        behavior=PersonaBehaviorRead(
            answer_style=profile.behavior.answer_style,
            casual_chat=profile.behavior.casual_chat,
            conflict=profile.behavior.conflict,
            creativity=profile.behavior.creativity,
            emotion=profile.behavior.emotion,
            planning=profile.behavior.planning,
            answer_style_zh=profile.behavior.answer_style_zh,
            casual_chat_zh=profile.behavior.casual_chat_zh,
            conflict_zh=profile.behavior.conflict_zh,
            creativity_zh=profile.behavior.creativity_zh,
            emotion_zh=profile.behavior.emotion_zh,
            planning_zh=profile.behavior.planning_zh,
        ),
        color=profile.color,
        symbol=profile.symbol,
    )


@router.get("/personas", response_model=PersonaListRead, responses=_ERRORS)
def list_personas(
    _principal: Principal = Depends(require_permission(READ)),
):
    """列出全部 16 型人设档案。"""
    personas = [_profile_to_read(profile) for profile in get_all_profiles()]
    return PersonaListRead(personas=personas, total=len(personas))


@router.get(
    "/personas/test/questions",
    response_model=PersonaQuestionListRead,
    responses=_ERRORS,
)
def list_test_questions(
    _principal: Principal = Depends(require_permission(READ)),
):
    """返回 28 道测评题（中英双语）。"""
    questions = [
        PersonaQuestionRead(
            id=question.id,
            dimension=question.dimension,
            a_pole=question.a_pole,
            b_pole=question.b_pole,
            question_zh=question.question_zh,
            option_a_zh=question.option_a_zh,
            option_b_zh=question.option_b_zh,
            question_en=question.question_en,
            option_a_en=question.option_a_en,
            option_b_en=question.option_b_en,
        )
        for question in get_questions()
    ]
    return PersonaQuestionListRead(questions=questions, total=len(questions))


@router.post("/personas/test/score", response_model=PersonaScoreRead, responses=_ERRORS)
def score_test(
    payload: PersonaScoreRequest,
    _principal: Principal = Depends(require_permission(READ)),
):
    """给答案打分，返回四字母代号与对应档案。

    答满的题才计入；某个维度两个极点票数相同时取**题序在前的一极**
    （规则见 `app/services/persona/loader.py` 的 `score_answers`）。
    """
    code, dimensions = loader.score_answers(payload.answers)
    profile = loader.require_profile(code)
    return PersonaScoreRead(
        code=code,
        profile=_profile_to_read(profile),
        dimensions=PersonaDimensionsRead(
            ei=list(dimensions["EI"]),
            sn=list(dimensions["SN"]),
            tf=list(dimensions["TF"]),
            jp=list(dimensions["JP"]),
        ),
    )


# ---------------------------------------------------------------------------
# 单个人设：详情 / 预览 / 创建
#
# 这几个路由带 `{code}` 路径参数，必须排在上面的字面量路径**之后**：
# FastAPI 按注册顺序匹配，具体路径要先注册（见 app/main.py 的同类约定）。
# ---------------------------------------------------------------------------


@router.get("/personas/{code}", response_model=PersonaRead, responses=_ERRORS)
def get_persona(
    code: str,
    _principal: Principal = Depends(require_permission(READ)),
):
    """人设详情；不存在返回 404。"""
    return _profile_to_read(loader.require_profile(code))


@router.get("/personas/{code}/preview", response_model=PersonaPreviewRead, responses=_ERRORS)
def preview_persona(
    code: str,
    agent_name: str = Query(default="Your Agent", max_length=120),
    principal: Principal = Depends(require_permission(READ)),
):
    """预览渲染后的人设正文（不落库）。

    `agent_name` 缺省是 "Your Agent"；`user_display` 取当前身份的显示名。
    """
    profile = loader.require_profile(code)
    preview = loader.PersonaLoader().render(
        mbti=profile.code,
        agent_name=agent_name,
        user_display=principal.name or "User",
        custom="",
    )
    return PersonaPreviewRead(code=profile.code, preview=preview)


@router.post(
    "/personas/{code}/instantiate",
    response_model=PersonaInstantiateRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def instantiate_persona(
    code: str,
    payload: PersonaInstantiate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """按人设创建一个 Agent。

    走的是**普通 Agent 的创建路径**：人设正文直接作为 system prompt；
    建完存 v1、写审计。超出上限时截断并在响应里说明。
    """
    profile = loader.require_profile(code)
    agent, truncated = creator.instantiate_agent(
        db,
        profile,
        name=payload.name,
        description=payload.description,
        model=payload.model,
        skill_names=payload.skill_names,
        secret_names=payload.secret_names,
        user_display=principal.name or "User",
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
        reason="从 MBTI 人设创建 Agent",
        detail={"name": agent.name, "model": agent.model, "persona": profile.code},
    )
    db.commit()
    db.refresh(agent)
    return PersonaInstantiateRead.model_validate(
        {
            "agent": agent,
            "truncated": truncated,
            "system_prompt_max_chars": creator.system_prompt_limit(),
        }
    )
