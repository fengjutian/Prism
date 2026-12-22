"""多 Agent 协作：团队与派发边界（V0.4）。

## 为什么不是「工作流引擎」

现有子代理（`subagents.py`）已经能派生**完整子运行**：自己的会话、自己的 Run、
自己的上下文预算。团队不需要重造执行器，只需要补两件事：

1. **成员边界**：协调者只能派给团队成员，不能随手把任务丢给租户里任意 Agent；
2. **成员清单**：协调者要看得见「谁擅长什么」，否则派活全靠猜名字。

## 边界写在哪一层

写在**网关**（`tool_gateway._invoke`）而不是提示词里：提示词是建议，
网关是强制。协调者模型完全可以生成一个不在团队里的 `agent_id`——
那种请求必须在派生运行之前被拒掉。

## 团队不改 Agent 配置

团队只存「谁 + 角色说明」，不复制 system prompt。成员改了自己的提示词，
下一次派发自然生效；把配置复制进团队会让两处漂移。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, Team, TeamMember, now_utc

MAX_MEMBERS = 8
MAX_NAME = 120
MAX_ROLE = 120
MAX_DESCRIPTION = 2000


def _agent_or_422(db: Session, agent_id: str, label: str) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"{label}不存在：{agent_id}", status_code=422)
    return agent


def _validate_members(db: Session, supervisor_id: str, members: list[dict[str, Any]]) -> None:
    if len(members) > MAX_MEMBERS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"团队成员最多 {MAX_MEMBERS} 个", status_code=422)
    if not members:
        raise AppError(ErrorCode.VALIDATION_ERROR, "团队至少需要一个成员", status_code=422)

    seen: set[str] = set()
    for item in members:
        agent_id = str(item.get("agent_id") or "")
        if not agent_id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "成员缺少 agent_id", status_code=422)
        if agent_id in seen:
            raise AppError(ErrorCode.VALIDATION_ERROR, "同一个 Agent 不能重复入队", status_code=422)
        if agent_id == supervisor_id:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "协调者不能同时是团队成员（它会派活给自己，无法形成分工）",
                status_code=422,
            )
        if len(str(item.get("role") or "")) > MAX_ROLE:
            raise AppError(ErrorCode.VALIDATION_ERROR, "成员角色说明过长", status_code=422)
        if len(str(item.get("description") or "")) > MAX_DESCRIPTION:
            raise AppError(ErrorCode.VALIDATION_ERROR, "成员描述过长", status_code=422)
        _agent_or_422(db, agent_id, "成员 Agent")
        seen.add(agent_id)


def list_teams(db: Session) -> list[Team]:
    return list(db.scalars(select(Team).order_by(Team.created_at.desc())).all())


def get_team(db: Session, team_id: str) -> Team | None:
    return db.get(Team, team_id)


def members_of(db: Session, team_id: str) -> list[TeamMember]:
    return list(
        db.scalars(
            select(TeamMember)
            .where(TeamMember.team_id == team_id)
            .order_by(TeamMember.position, TeamMember.created_at)
        ).all()
    )


def member_agent_ids(db: Session, team_id: str) -> set[str]:
    return set(db.scalars(select(TeamMember.agent_id).where(TeamMember.team_id == team_id)).all())


def member_agents(db: Session, team_id: str) -> list[tuple[TeamMember, Agent]]:
    result: list[tuple[TeamMember, Agent]] = []
    for member in members_of(db, team_id):
        agent = db.get(Agent, member.agent_id)
        if agent is not None:
            result.append((member, agent))
    return result


def _replace_members(db: Session, team: Team, members: list[dict[str, Any]]) -> None:
    existing = members_of(db, team.id)
    for member in existing:
        db.delete(member)
    db.flush()
    for index, item in enumerate(members):
        db.add(
            TeamMember(
                team_id=team.id,
                agent_id=str(item["agent_id"]),
                role=str(item.get("role") or ""),
                description=str(item.get("description") or ""),
                position=index,
            )
        )
    db.flush()


def create_team(
    db: Session,
    *,
    name: str,
    description: str,
    supervisor_agent_id: str,
    members: list[dict[str, Any]],
    actor: str | None = None,
    max_concurrency: int = 4,
    max_runs_per_batch: int = 16,
    token_budget_per_batch: int | None = None,
    cost_budget_micros_per_batch: int | None = None,
    aggregation_strategy: str = "coordinator",
) -> Team:
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise AppError(ErrorCode.VALIDATION_ERROR, "团队名称长度必须是 1..120", status_code=422)
    if len(description) > MAX_DESCRIPTION:
        raise AppError(ErrorCode.VALIDATION_ERROR, "团队描述过长", status_code=422)
    _agent_or_422(db, supervisor_agent_id, "协调者 Agent")
    _validate_members(db, supervisor_agent_id, members)

    if db.scalars(select(Team).where(Team.name == name)).first() is not None:
        raise AppError(ErrorCode.CONFLICT, f"团队名称 {name} 已存在", status_code=409)

    team = Team(
        name=name,
        description=description,
        supervisor_agent_id=supervisor_agent_id,
        created_by=actor,
        max_concurrency=max_concurrency,
        max_runs_per_batch=max_runs_per_batch,
        token_budget_per_batch=token_budget_per_batch,
        cost_budget_micros_per_batch=cost_budget_micros_per_batch,
        aggregation_strategy=aggregation_strategy,
        created_at=now_utc(),
        updated_at=now_utc(),
    )
    db.add(team)
    db.flush()
    _replace_members(db, team, members)
    return team


def update_team(
    db: Session,
    team: Team,
    *,
    name: str | None = None,
    description: str | None = None,
    supervisor_agent_id: str | None = None,
    members: list[dict[str, Any]] | None = None,
    max_concurrency: int | None = None,
    max_runs_per_batch: int | None = None,
    token_budget_per_batch: int | None = None,
    cost_budget_micros_per_batch: int | None = None,
    aggregation_strategy: str | None = None,
) -> Team:
    if name is not None:
        name = name.strip()
        if not name or len(name) > MAX_NAME:
            raise AppError(ErrorCode.VALIDATION_ERROR, "团队名称长度必须是 1..120", status_code=422)
        duplicate = db.scalars(select(Team).where(Team.name == name, Team.id != team.id)).first()
        if duplicate is not None:
            raise AppError(ErrorCode.CONFLICT, f"团队名称 {name} 已存在", status_code=409)
        team.name = name
    if description is not None:
        if len(description) > MAX_DESCRIPTION:
            raise AppError(ErrorCode.VALIDATION_ERROR, "团队描述过长", status_code=422)
        team.description = description
    if supervisor_agent_id is not None:
        _agent_or_422(db, supervisor_agent_id, "协调者 Agent")
        team.supervisor_agent_id = supervisor_agent_id
    if members is not None:
        _validate_members(db, team.supervisor_agent_id, members)
        _replace_members(db, team, members)
    elif supervisor_agent_id is not None and member_agent_ids(db, team.id) & {supervisor_agent_id}:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "协调者不能同时是团队成员",
            status_code=422,
        )
    if max_concurrency is not None:
        team.max_concurrency = max_concurrency
    if max_runs_per_batch is not None:
        team.max_runs_per_batch = max_runs_per_batch
    if token_budget_per_batch is not None:
        team.token_budget_per_batch = token_budget_per_batch
    if cost_budget_micros_per_batch is not None:
        team.cost_budget_micros_per_batch = cost_budget_micros_per_batch
    if aggregation_strategy is not None:
        team.aggregation_strategy = aggregation_strategy
    team.updated_at = now_utc()
    db.flush()
    return team


def delete_team(db: Session, team: Team) -> None:
    for member in members_of(db, team.id):
        db.delete(member)
    db.delete(team)
    db.flush()


def context_block(db: Session, team: Team) -> str:
    """给协调者的成员清单。

    成员看不到主对话的上下文，所以这里明确要求 task 自包含——
    否则协调者会写一句「按刚才说的做」，子运行完全不知道「刚才」是什么。
    """
    lines = [
        f"你是团队「{team.name}」的协调者。{team.description}".strip(),
        (
            f"团队运行策略：并发≤{team.max_concurrency}，批次运行次数≤{team.max_runs_per_batch}，"
            f"汇总方式={team.aggregation_strategy}。"
        ),
        "团队成员：",
    ]
    for member, agent in member_agents(db, team.id):
        role = f"；角色：{member.role}" if member.role else ""
        detail = f"：{member.description}" if member.description else ""
        lines.append(f"- {agent.name}（agent_id={agent.id}{role}）{detail}")
    lines.extend(
        [
            "把单个子任务用 spawn_subagent 派给成员；多个独立子任务优先用 spawn_subagents 并行派发。",
            "agent_id 只能从上面的列表里选；批量结果可能部分失败，整合时要明确说明。",
            "每个成员只能看到你写的 task，看不到这段对话，所以 task 必须自包含。",
            "派工时写清交付物、验收条件和文件分工。若提供 workspace.managed_*，同一团队会话共享托管文件，"
            "为各成员分配不同相对路径，禁止传递私人目录或凭据。",
            "按验收条件核对成员结果，列出已完成项、证据与未完成项。没有实际派工时明确说明由协调者独立回答。",
            "成员的回答会作为工具结果返回；最后请把结果整合成对用户的回复。",
        ]
    )
    return "\n".join(lines)
