import logging

from app.core import runtime_config
from app.core.config import settings
from app.core.logging import log_event
from app.services.agents.runtime.run_state import RunState
from app.services.agents.runtime.task_assist import compact_history
from app.services.conversations.context import (
    ContextBreakdown,
    build_breakdown,
    measure_tool_specs,
    tokens_for_parts,
    trim_to_budget,
)
from app.services.usage_reporting.quota import estimate_tokens_from_chars

logger = logging.getLogger(__name__)


def repeated_tool_content(messages: list[dict]) -> dict[str, int]:
    """Count extra copies of identical tool text within one request without retaining it."""
    seen: set[str] = set()
    count = chars = 0
    for message in messages:
        content = message.get("content")
        if message.get("role") != "tool" or not isinstance(content, str) or not content.strip():
            continue
        if content in seen:
            count += 1
            chars += len(content)
        else:
            seen.add(content)
    return {"count": count, "chars": chars}


def run_context_breakdown(state: RunState) -> ContextBreakdown:
    """算当前这一次请求的上下文占用分解。

    量的是**即将发给模型的消息**（`state.messages`），不是历史装载结果——
    工具循环会往里追加 assistant 工具调用消息和工具结果消息，
    这些东西从来不受 `CONTEXT_MAX_CHARS` 约束——不量出来就看不见。

    token 侧（`CONTEXT_TOKEN_BREAKDOWN_ENABLED`，默认关）：把同一份占用
    换算成 token 估算值。system 内部的 5 项（agent / skills / mode /
    memory / summary）由 `tokens_for_parts` 从字符分项折算——与消息侧
    同一个系数（3.2 字符/token），所以两边对得上。
    """
    token_enabled = settings.context_token_breakdown_enabled
    budget_chars = runtime_config.get_setting("context_max_chars")
    return build_breakdown(
        budget_chars=budget_chars,
        messages=state.messages,
        parts=state.context_parts,
        tool_spec_chars=measure_tool_specs(state.tool_specs),
        dropped_messages=state.context.dropped_messages,
        truncated_newest=state.context.truncated_newest,
        budget_tokens=(estimate_tokens_from_chars(budget_chars) if token_enabled else 0),
        parts_tokens=tokens_for_parts(state.context_parts) if token_enabled else None,
        token_breakdown_enabled=token_enabled,
    )


def _compact_and_trim(state: RunState, budget: int, stage: str):
    if budget > 0 and sum(len(str(m.get("content") or "")) for m in state.messages) > budget:
        compact, saved = compact_history(state.messages)
        if saved:
            state.messages[:] = compact
            state.recorder.event("context.compressed", stage=stage, saved_chars=saved)
    outcome = trim_to_budget(state.messages, budget_chars=budget)
    if not outcome.changed:
        return outcome
    # 就地替换：检查点（state.run.checkpoint）引用的是同一个列表，
    # 续跑时拿到的就是裁剪后的合法序列。
    state.messages[:] = outcome.messages
    state.recorder.event(
        "context.trimmed",
        stage=stage,
        dropped_tool_groups=outcome.dropped_tool_groups,
        truncated_tool_results=outcome.truncated_tool_results,
        dropped_history_messages=outcome.dropped_history_messages,
        saved_chars=outcome.saved_chars,
        used_chars=outcome.used_chars,
        max_chars=budget,
        still_over_budget=outcome.still_over_budget,
    )
    log_event(
        logger,
        "context trimmed in tool loop",
        run_id=state.run_id,
        stage=stage,
        dropped_tool_groups=outcome.dropped_tool_groups,
        truncated_tool_results=outcome.truncated_tool_results,
        dropped_history_messages=outcome.dropped_history_messages,
        saved_chars=outcome.saved_chars,
        used_chars=outcome.used_chars,
        max_chars=budget,
    )
    if outcome.still_over_budget:
        log_event(
            logger,
            "context still over budget after trimming",
            level=logging.WARNING,
            run_id=state.run_id,
            stage=stage,
            used_chars=outcome.used_chars,
            max_chars=budget,
        )
    return outcome


def trim_context(state: RunState, turn: int | None = None) -> None:
    """请求前把上下文裁回预算内。

    `CONTEXT_MAX_CHARS` 只管**初始装载**——工具循环里累积的工具结果
    从来不受它约束（它们不是历史，是本次运行新产生的），
    一次大结果就能把实际请求撑到模型窗口之外。

    这里补上那道闸：超了就裁，裁完再发。裁剪的合法性由
    `trim_to_budget` 保证——assistant 的工具调用消息与它的 tool 结果
    **成对**处理，不会拆散成非法序列。

    另外按 `context_compact_interval_turns` 周期性先压到软预算，避免
    上下文一路膨胀到硬上限才处理。裁剪是不可逆的，所以只压缩真正
    超过对应预算的部分；裁掉的工具结果模型还能通过 artifact.read 取回。
    """
    if not settings.context_tool_loop_trim_enabled:
        return
    budget = runtime_config.get_setting("context_max_chars")
    interval = int(runtime_config.get_setting("context_compact_interval_turns"))
    if budget > 0 and interval > 0 and turn and turn % interval == 0:
        ratio = runtime_config.get_setting("context_summary_trigger_ratio")
        _compact_and_trim(state, max(1, int(budget * ratio)), "periodic")
    _compact_and_trim(state, budget, "tool_loop")
