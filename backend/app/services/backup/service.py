"""备份与恢复：把**当前租户**的配置与数据导出成一份 JSON，可从 JSON 恢复。

刻意只导出"可重建业务"的东西，不导出：

- **API Key**（只存哈希，导出无意义且是秘密）；
- 运行记录 / 事件 / 工具调用 / 审计（体积大，属于历史观测数据而非配置，
  且审计链是有意不可迁移的——迁移会破坏哈希链的自洽性）。

导入策略是 **merge**：所有实体分配新 id，用映射表修复关联；
名称唯一的实体（技能、工具）遇到同名就跳过并计入 `skipped`，不覆盖现有数据——
"导入一份备份"不应该悄悄改掉线上正在用的技能。

知识库只导出文档原文，导入时**重新切块与向量化**：向量维度取决于当时的 embedding
实现，直接搬向量在换模型后必然失效。
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import (
    Agent,
    Conversation,
    CronJob,
    KnowledgeBase,
    KnowledgeDocument,
    Message,
    PolicyRule,
    Skill,
    ToolDefinition,
    now_utc,
)
from app.services.knowledge_base.knowledge import add_document
from app.services.memory_store.library import LibraryStore
from app.services.scheduling.cron import CronError, next_run, parse_schedule

logger = logging.getLogger(__name__)

FORMAT = "agent-platform-backup"
VERSION = 1

MAX_IMPORT_AGENTS = 500
MAX_IMPORT_CONVERSATIONS = 2000


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_time(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


def export_tenant(db: Session) -> dict[str, Any]:
    agents = db.scalars(select(Agent)).all()
    skills = db.scalars(select(Skill)).all()
    tools = db.scalars(select(ToolDefinition)).all()
    rules = db.scalars(select(PolicyRule)).all()
    conversations = db.scalars(select(Conversation)).all()
    messages = db.scalars(select(Message)).all()
    memories = LibraryStore(db, current_tenant()).list_memories(agent_id=None, limit=5000)[0]
    bases = db.scalars(select(KnowledgeBase)).all()
    documents = db.scalars(select(KnowledgeDocument)).all()
    jobs = db.scalars(select(CronJob)).all()

    data: dict[str, list[dict[str, Any]]] = {
        "agents": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "system_prompt": item.system_prompt,
                "model": item.model,
                "skill_names": list(item.skill_names or []),
            }
            for item in agents
        ],
        "skills": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "instructions": item.instructions,
                "enabled": item.enabled,
            }
            for item in skills
        ],
        "tools": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "input_schema": item.input_schema or {},
                "output_schema": item.output_schema,
                "permissions": list(item.permissions or []),
                "timeout_seconds": item.timeout_seconds,
                "execution_type": item.execution_type,
                "config": item.config,
                "enabled": item.enabled,
                "read_only": item.read_only,
                "requires_approval": item.requires_approval,
            }
            for item in tools
        ],
        "policy_rules": [
            {
                "id": item.id,
                "agent_id": item.agent_id,
                "tool_name": item.tool_name,
                "effect": item.effect,
                "priority": item.priority,
                "enabled": item.enabled,
                "note": item.note,
            }
            for item in rules
        ],
        "conversations": [
            {
                "id": item.id,
                "agent_id": item.agent_id,
                "title": item.title,
                "mode": item.mode,
                # 知识库 id 不导出：跨租户导入时它们没有对应物，带过去只会是悬空引用
                "model": item.model,
                "summary": item.summary,
                "summary_message_count": item.summary_message_count,
            }
            for item in conversations
        ],
        "messages": [
            {
                "id": item.id,
                "conversation_id": item.conversation_id,
                "role": item.role,
                "content": item.content,
                "reasoning": item.reasoning,
                "created_at": _iso(item.created_at),
            }
            for item in messages
        ],
        "memories": [
            {
                "id": item.id,
                "agent_id": item.agent_id,
                "content": item.content,
                "tags": list(item.tags),
                "sensitivity": item.sensitivity,
            }
            for item in memories
        ],
        "knowledge_bases": [
            {
                "id": item.id,
                "name": item.name,
                "description": item.description,
            }
            for item in bases
        ],
        "knowledge_documents": [
            {
                "id": item.id,
                "knowledge_base_id": item.knowledge_base_id,
                "name": item.name,
                "content": item.content,
            }
            for item in documents
        ],
        "cron_jobs": [
            {
                "id": item.id,
                "agent_id": item.agent_id,
                "conversation_id": item.conversation_id,
                "name": item.name,
                "prompt": item.prompt,
                "schedule": item.schedule,
                "enabled": item.enabled,
            }
            for item in jobs
        ],
    }

    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": now_utc().isoformat(),
        "tenant_id": current_tenant(),
        "counts": {name: len(items) for name, items in data.items()},
        "data": data,
    }


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------


def _require_list(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key) or []
    if not isinstance(value, list):
        raise AppError(ErrorCode.VALIDATION_ERROR, f"备份里的 {key} 不是数组", status_code=422)
    return [item for item in value if isinstance(item, dict)]


async def import_payload(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "备份格式错误：顶层不是对象", status_code=422)
    if payload.get("format") != FORMAT:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"不是本平台的备份文件（format 应为 {FORMAT}）",
            status_code=422,
        )
    version = payload.get("version")
    if version != VERSION:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"备份版本不支持：{version}（当前支持 {VERSION}）",
            status_code=422,
        )

    data = payload.get("data")
    if not isinstance(data, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "备份缺少 data 字段", status_code=422)

    if len(_require_list(data, "agents")) > MAX_IMPORT_AGENTS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "备份里的 Agent 数量过多", status_code=422)
    if len(_require_list(data, "conversations")) > MAX_IMPORT_CONVERSATIONS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "备份里的会话数量过多", status_code=422)

    created: Counter[str] = Counter()
    skipped: Counter[str] = Counter()

    agent_ids: dict[str, str] = {}
    conversation_ids: dict[str, str] = {}
    base_ids: dict[str, str] = {}

    # ---- 技能（名称唯一，同名跳过）----
    existing_skills = {item.name for item in db.scalars(select(Skill)).all()}
    for item in _require_list(data, "skills"):
        name = str(item.get("name") or "").strip()
        if not name or name in existing_skills:
            skipped["skills"] += 1
            continue
        db.add(
            Skill(
                name=name,
                description=str(item.get("description") or ""),
                instructions=str(item.get("instructions") or ""),
                enabled=bool(item.get("enabled", True)),
            )
        )
        existing_skills.add(name)
        created["skills"] += 1

    # ---- Agent ----
    prompt_limit = settings.system_prompt_limit
    for item in _require_list(data, "agents"):
        prompt = str(item.get("system_prompt") or "You are a helpful assistant.")
        if len(prompt) > prompt_limit:
            # 超限的 Agent 不导进来：导进来也是「改不动」的坏数据
            # （编辑接口按同一个上限校验，超限的 Agent 连改名都改不了）。
            # 它的策略规则、会话与消息会跟着被跳过——级联跳过是既有机制。
            logger.warning(
                "备份里的 Agent 系统提示词超限，已跳过",
                extra={
                    "fields": {
                        "name": str(item.get("name") or ""),
                        "chars": len(prompt),
                        "limit": prompt_limit,
                    }
                },
            )
            skipped["agents"] += 1
            continue
        agent = Agent(
            name=str(item.get("name") or "imported agent")[:120],
            description=item.get("description"),
            system_prompt=prompt,
            model=str(item.get("model") or "gpt-4o-mini"),
            skill_names=[str(name) for name in (item.get("skill_names") or []) if str(name) in existing_skills],
        )
        db.add(agent)
        db.flush()
        old_id = item.get("id")
        if isinstance(old_id, str):
            agent_ids[old_id] = agent.id
        created["agents"] += 1

    # ---- 工具（名称唯一）----
    existing_tools = {item.name for item in db.scalars(select(ToolDefinition)).all()}
    for item in _require_list(data, "tools"):
        name = str(item.get("name") or "").strip()
        if not name or name in existing_tools:
            skipped["tools"] += 1
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=str(item.get("description") or ""),
                input_schema=item.get("input_schema") or {},
                output_schema=item.get("output_schema"),
                permissions=[str(value) for value in (item.get("permissions") or [])],
                timeout_seconds=float(item.get("timeout_seconds") or 10.0),
                execution_type=str(item.get("execution_type") or "builtin"),
                config=item.get("config"),
                enabled=bool(item.get("enabled", True)),
                read_only=bool(item.get("read_only", False)),
                requires_approval=bool(item.get("requires_approval", False)),
            )
        )
        existing_tools.add(name)
        created["tools"] += 1

    # ---- 策略规则（agent 需能映射到新 id；全局规则 agent_id 为空）----
    for item in _require_list(data, "policy_rules"):
        old_agent = item.get("agent_id")
        if old_agent:
            new_agent = agent_ids.get(str(old_agent))
            if new_agent is None:
                skipped["policy_rules"] += 1
                continue
        else:
            new_agent = None
        db.add(
            PolicyRule(
                agent_id=new_agent,
                tool_name=str(item.get("tool_name") or "*"),
                effect=str(item.get("effect") or "allow"),
                priority=int(item.get("priority") or 100),
                enabled=bool(item.get("enabled", True)),
                note=item.get("note"),
            )
        )
        created["policy_rules"] += 1

    # ---- 会话 ----
    for item in _require_list(data, "conversations"):
        new_agent = agent_ids.get(str(item.get("agent_id")))
        if new_agent is None:
            skipped["conversations"] += 1
            continue
        conversation = Conversation(
            agent_id=new_agent,
            title=str(item.get("title") or "Imported conversation")[:200],
            mode=str(item.get("mode") or "craft"),
            # 备份里可能没有这个字段（旧导出），缺省就是跟随 Agent
            model=str(item.get("model") or "")[:120] or None,
            summary=item.get("summary"),
            summary_message_count=int(item.get("summary_message_count") or 0),
        )
        db.add(conversation)
        db.flush()
        old_id = item.get("id")
        if isinstance(old_id, str):
            conversation_ids[old_id] = conversation.id
        created["conversations"] += 1

    # ---- 消息 ----
    for item in _require_list(data, "messages"):
        new_conversation = conversation_ids.get(str(item.get("conversation_id")))
        if new_conversation is None:
            skipped["messages"] += 1
            continue
        message = Message(
            conversation_id=new_conversation,
            role=str(item.get("role") or "user"),
            content=str(item.get("content") or ""),
            reasoning=str(item.get("reasoning") or ""),
        )
        created_at = _parse_time(item.get("created_at"))
        if created_at is not None:
            message.created_at = created_at
        db.add(message)
        created["messages"] += 1

    # ---- 长期记忆 ----
    memory_store = LibraryStore(db, current_tenant())
    for item in _require_list(data, "memories"):
        old_agent = item.get("agent_id")
        new_agent = agent_ids.get(str(old_agent)) if old_agent else None
        if old_agent and new_agent is None:
            skipped["memories"] += 1
            continue
        await memory_store.asave(
            str(item.get("content") or "")[:1000],
            agent_id=new_agent,
            tags=[str(tag) for tag in (item.get("tags") or [])][:10],
            level=str(item.get("sensitivity") or "") or None,
        )
        created["memories"] += 1

    # ---- 知识库：只导文档原文，导入时重新切块与向量化 ----
    for item in _require_list(data, "knowledge_bases"):
        base = KnowledgeBase(
            name=str(item.get("name") or "Imported knowledge base")[:120],
            description=str(item.get("description") or ""),
        )
        db.add(base)
        db.flush()
        old_id = item.get("id")
        if isinstance(old_id, str):
            base_ids[old_id] = base.id
        created["knowledge_bases"] += 1

    for item in _require_list(data, "knowledge_documents"):
        new_base_id = base_ids.get(str(item.get("knowledge_base_id")))
        if new_base_id is None:
            skipped["knowledge_documents"] += 1
            continue
        target_base = db.get(KnowledgeBase, new_base_id)
        if target_base is None:
            skipped["knowledge_documents"] += 1
            continue
        try:
            add_document(
                db,
                knowledge_base=target_base,
                name=str(item.get("name") or "imported document")[:200],
                content=str(item.get("content") or ""),
            )
        except AppError:
            skipped["knowledge_documents"] += 1
            continue
        created["knowledge_documents"] += 1

    # ---- 定时任务（排期按当前时间重算，避免恢复出一堆"立刻到期"）----
    for item in _require_list(data, "cron_jobs"):
        new_agent = agent_ids.get(str(item.get("agent_id")))
        if new_agent is None:
            skipped["cron_jobs"] += 1
            continue
        schedule = str(item.get("schedule") or "").strip()
        try:
            next_run_at = next_run(parse_schedule(schedule), now_utc())
        except CronError:
            skipped["cron_jobs"] += 1
            continue
        old_conversation = item.get("conversation_id")
        db.add(
            CronJob(
                agent_id=new_agent,
                conversation_id=conversation_ids.get(str(old_conversation)) if old_conversation else None,
                name=str(item.get("name") or "imported job")[:120],
                prompt=str(item.get("prompt") or ""),
                schedule=schedule,
                enabled=bool(item.get("enabled", True)),
                next_run_at=next_run_at,
            )
        )
        created["cron_jobs"] += 1

    db.commit()
    return {"created": dict(created), "skipped": dict(skipped)}
