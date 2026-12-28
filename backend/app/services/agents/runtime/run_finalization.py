import logging
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.logging import log_event
from app.core.request_context import principal_var
from app.models.entities import (
    Conversation,
    Message,
    now_utc,
)
from app.models.grounding_records import GroundingIncident, SourceLink
from app.services.agents.recovery.file_compensation import compensate_failure
from app.services.agents.runtime.chat_limits import private_turn
from app.services.agents.runtime.run_state import RunState
from app.services.conversations import conversation_history
from app.services.conversations.word_export import requests_word, word_delivery_link
from app.services.execution.code_mode_snapshot import release_snapshot
from app.services.execution.runs import (
    finalize_failure,
)
from app.services.memory_store import extract_worker
from app.services.memory_store.library import capture_turn

logger = logging.getLogger(__name__)


def save_stream_draft(db: Session, state: RunState, text: str) -> None:
    """Checkpoint only public answer deltas, never reasoning or tool data."""
    if not text.strip() or not state.run.conversation_id:
        return
    draft = db.get(Message, state.run_id)
    if draft is None:
        draft = Message(id=state.run_id, conversation_id=state.run.conversation_id, role="assistant")
        db.add(draft)
    if draft.conversation_id != state.run.conversation_id or draft.role != "assistant":
        return
    draft.content = text + "\n\n> 回复未完成，以上为已生成的内容。"
    db.commit()


def finish_run(
    db: Session,
    state: RunState,
    *,
    answer: str,
    iterations: int,
    tool_calls: int,
    reasoning: str = "",
    failure: str | None = None,
) -> tuple[Message, Message]:
    """Commit the assistant message and successful run before post-run hooks."""
    # 消息顺序依赖 created_at：Mock provider 几乎无耗时，两条消息可能落在同一微秒，
    # 导致用户消息与回复的顺序不稳定。这里强制让回复的时间戳严格晚于用户消息。
    assistant_created_at = now_utc()
    if assistant_created_at <= state.user_created_at:
        assistant_created_at = state.user_created_at + timedelta(microseconds=1)

    message_id = str(uuid4())
    conversation_id = state.run.conversation_id
    # Replace the checkpoint atomically with the final answer, including after approval.
    db.execute(
        delete(Message).where(
            Message.id == state.run_id, Message.conversation_id == conversation_id, Message.role == "assistant"
        )
    )
    word_link = (
        word_delivery_link(conversation_id, message_id)
        if not failure and conversation_id and answer.strip() and requests_word(state.user_content)
        else ""
    )
    assistant_message = Message(
        id=message_id,
        conversation_id=state.run.conversation_id,
        role="assistant",
        content=answer + word_link,
        reasoning=reasoning,
        verification=state.verification,
        citations=[
            citation for citation in state.run.knowledge_citations or [] if f"[{citation['label']}]" in answer
        ],
        created_at=assistant_created_at,
    )
    db.add(assistant_message)
    if state.verification:
        outcome = state.verification["outcome"]
        if outcome in {"rejected", "corrected", "unavailable", "stale"}:
            db.add(GroundingIncident(run_id=state.run_id, outcome=outcome))
        if outcome in {"verified", "corrected"} and conversation_id:
            links = [state.source_links[k] for k in state.verification["sources"] if k in state.source_links]
            if links:
                db.add(SourceLink(run_id=state.run_id, conversation_id=conversation_id, sources=links))
    # onupdate 只在 conversations 行本身被 UPDATE 时触发，而发消息只写 messages 表，
    # 因此必须显式推进 updated_at，否则会话列表按 updated_at 的排序永远反映不出新活动。
    conversation = db.get(Conversation, state.run.conversation_id)
    if conversation is not None:
        conversation.updated_at = now_utc()

    # 实际服务这次运行的上游与 token 来源。
    # provider_id 与 model 分开记：model 是**逻辑**模型 id（报表口径不变），
    # provider_id 是这次实际打到谁——换路由不会污染历史报表。
    # 续跑时只在拿到新值时覆盖：挂起前那一段的上游信息要留着。
    if state.provider_id:
        state.run.provider_id = state.provider_id
    if state.usage_source:
        state.run.usage_source = state.usage_source
    # 运行结束（成功或失败）后不再需要 Code Mode 的审批快照。
    release_snapshot(state.run.code_mode_state)
    state.run.code_mode_state = None

    if failure:
        run = state.run
        run.status = "failed"
        run.error_code = failure
        run.error_message = answer.split("\n", 1)[0][:500]
        run.iterations, run.tool_calls = iterations, tool_calls
        run.finished_at = now_utc()
        run.prompt_tokens = state.prompt_tokens if state.tokens_complete else None
        run.completion_tokens = state.completion_tokens if state.tokens_complete else None
        state.recorder.event(
            "run.failed", error_code=failure, error_message=run.error_message, resumable=bool(run.checkpoint)
        )
        db.commit()
        return state.user_message, assistant_message
    state.recorder.succeed(
        iterations=iterations,
        tool_calls=tool_calls,
        answer_chars=len(answer),
        prompt_chars=state.context.used_chars,
        prompt_tokens=state.prompt_tokens if state.tokens_complete else None,
        completion_tokens=state.completion_tokens if state.tokens_complete else None,
    )
    db.commit()
    db.refresh(state.user_message)
    db.refresh(assistant_message)

    # 长期记忆捕获：这一轮写成 L0 证据；提炼交给后台线程。
    # 捕获失败只记日志——记忆坏了不能影响回复。
    memory_allowed = not private_turn(state.run) and (
        not state.verification or state.verification["outcome"] in {"verified", "corrected"}
    )
    if state.verification and any(k not in state.source_links for k in state.verification["sources"]):
        memory_allowed = False
    if memory_allowed and runtime_config.get_setting("memory_capture_enabled") and conversation is not None:
        try:
            captured = capture_turn(
                tenant_id=conversation.tenant_id,
                agent_id=conversation.agent_id,
                session_id=conversation.id,
                user=state.user_content,
                assistant=answer,
            )
            model = str(runtime_config.get_setting("memory_extract_model") or "") or str(
                getattr(state.agent, "model", "") or ""
            )
            if captured and runtime_config.get_setting("memory_extract_enabled") and model:
                principal = principal_var.get()
                extract_worker.enqueue(
                    tenant_id=conversation.tenant_id,
                    agent_id=conversation.agent_id,
                    session_id=conversation.id,
                    model=model,
                    user_id=principal.user_id if principal is not None else "",
                )
        except Exception:
            logger.warning("memory capture hook failed", exc_info=True)

    # 一轮对话完成：存一版会话快照。版本化失败不能把已成功的运行带崩。
    try:
        conversation_history.auto_version(
            db,
            conversation,
            run_id=state.run.id,
            created_by="system",
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("conversation version snapshot failed", exc_info=True)

    log_event(
        logger,
        "agent run completed",
        agent_id=state.agent.id,
        conversation_id=state.run.conversation_id,
        model=state.agent.model,
        answer_chars=len(answer),
        iterations=iterations,
        tool_calls=tool_calls,
    )
    return state.user_message, assistant_message


def fail_run(db: Session, state: RunState, code: str, message: str, *, discard_user_message: bool = False) -> None:
    """Roll back in-flight work and persist a failed or cancelled run."""
    finalize_failure(
        db,
        run_id=state.run_id,
        error_code=code,
        error_message=message,
        fallback=state.fallback,
        discard_message_id=state.user_message.id if discard_user_message else None,
    )
    try:
        controls = getattr(getattr(state, "run", None), "chat_controls", None)
        if (controls or {}).get("rollback_files_on_failure"):
            compensate_failure(db, state.run_id, principal_var.get())
    except Exception:
        db.rollback()
        logger.exception("File compensation did not complete for run %s", state.run_id)
