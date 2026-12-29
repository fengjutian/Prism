"""唯一的那条循环。

形态照抄 pi 的 `agentLoop`：一个 **async generator**，事件是唯一出口。
非流式不是另一条循环，而是「把这条流跑到头、只取结果」。
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
import time
import unicodedata
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from .context import RunContext
from .events import (
    BudgetExhausted,
    Event,
    LimitReached,
    ModelRetry,
    ReasoningDelta,
    ReplyReceived,
    RunFinished,
    RunStarted,
    TextDelta,
    ToolFinished,
    ToolStarted,
    TurnFinished,
    TurnStarted,
)
from .hooks import Hooks
from .ports import ModelDelta, ModelDone, ModelPort, ModelReasoningDelta, ToolPort
from .types import Reply, RunResult, ToolCall, ToolOutcome

_REPEAT_WARNING_TURNS = 4
_REPEAT_STOP_TURNS = 8
_EXPLORATION_WARNING_TURNS = 12
_EXPLORATION_STOP_TURNS = 1000
# `agent.explain_tool_access` 是只读的能力诊断，和列目录/读文件同一性质，
# 必须计入重复检查与探索预算，否则模型可以无限探测工具注册表。
_INSPECTION_TOOLS = frozenset(
    {
        "agent.explain_tool_access",
        "artifact.read",
        "browser.capture_layout",
        "browser.dom_tree",
        "local_directory.glob",
        "local_directory.grep",
        "local_directory.list",
        "local_directory.read",
        "local_directory.read_many",
        "local_directory.stat",
    }
)
_EXPLORATION_TOOLS = _INSPECTION_TOOLS | {
    "artifact.files",
    "artifact.list",
    "browser.capture_state",
    "browser.navigate",
    "browser.screenshot",
    "browser.set_viewport",
    "web_fetch",
    "web_search",
    "workspace.preview.status",
}

_ACCESS_TOOL = "agent.explain_tool_access"


def _denial_keys(call: ToolCall, outcome: ToolOutcome) -> set[str]:
    """一次工具调用带来的「被拒绝」标识。

    网关直接拒绝（status=denied / policy_denied）算一组；`agent.explain_tool_access`
    的诊断结论同样算——它报告相关工具未注册或策略不放行时，模型继续探测其他工具
    名也不会有新结果，应当直接收尾。
    """
    if outcome.error_code == "tool_arguments_invalid":
        return set()
    if outcome.status in {"denied", "rejected"} or outcome.error_code == "policy_denied":
        return {call.name}
    if call.name == _ACCESS_TOOL and isinstance(outcome.result, dict):
        target = str(outcome.result.get("tool_name") or call.arguments.get("tool_name") or "")
        if target and (outcome.result.get("policy_allowed") is False or outcome.result.get("registered") is False):
            return {f"{call.name}:{target}"}
    return set()


@dataclass
class LoopConfig:
    model: ModelPort
    tools: ToolPort
    hooks: Hooks = field(default_factory=Hooks)
    # 一轮 = 一次模型请求 + 它请求的全部工具。
    max_turns: int = 4
    # 整次运行的墙钟上限（秒）。None / <=0 = 不限。
    # 超时**不算失败**：用已有文本收尾（与轮次耗尽同一语义）。
    max_duration_seconds: float | None = None
    # 整次运行允许执行多少次工具调用。None / <=0 = 不限。
    # 超出的调用**不执行**，但仍要回一条 error 结果——工具调用的 id 必须成对出现，
    # 否则下一轮请求会因为「assistant 发了 tool_calls 但缺 tool 消息」被上游拒绝。
    max_tool_calls: int | None = None
    # 连续相同调用或周期为 2～4 的循环调用总数上限。None / <=0 = 关闭。
    # 与 `max_tool_calls` 的区别：后者管总量，这里只抓「原地打转」。
    repeated_tool_call_limit: int | None = 40


def _positive_float(value: float | int | None) -> float | None:
    if value is None:
        return None
    parsed = float(value)
    return parsed if parsed > 0 else None


def _positive_int(value: int | None) -> int | None:
    if value is None:
        return None
    parsed = int(value)
    return parsed if parsed > 0 else None


def _tool_call_signature(call: ToolCall) -> str:
    """一次工具调用的稳定身份：工具名 + 规范化的参数。"""
    payload = json.dumps(call.arguments, sort_keys=True, ensure_ascii=False, default=str)
    return f"{call.name}\n{payload}"


def _check_cancellation() -> None:
    # A provider or hook may swallow CancelledError while cleaning up.
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError


def _search_observation(call: ToolCall, outcome: ToolOutcome) -> bytes | None:
    """Match paraphrased searches only when the returned evidence is unchanged."""
    if call.name not in {"web_search", "knowledge_search", "memory_search"}:
        return None
    if outcome.status not in {"ok", "succeeded"}:
        return None
    args = dict(call.arguments)
    query = args.pop("query", None)
    if not isinstance(query, str) or not query.strip():
        return None
    query = unicodedata.normalize("NFKC", query).casefold().strip()
    query = re.sub(r"^(?:请帮我|帮我|请)?(?:搜索一下|查询一下|查找一下|搜索|查询|查找)\s*", "", query)
    query = re.sub(r"^(?:please\s+)?(?:search for|look up|find)\s+", "", query)
    # Preserve operators, numbers, word order, filters and page cursors.
    query = " ".join(query.rstrip("?？。").split())
    if not query:
        return None
    evidence = outcome.result
    if isinstance(evidence, dict):
        evidence = {k: v for k, v in evidence.items() if k not in {"request_id", "elapsed_ms", "query"}}
    payload = json.dumps([call.name, query, args, evidence], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode()).digest()


class _ToolCycles:
    """Track periodic calls without retaining the full tool history."""

    def __init__(self) -> None:
        self.history: list[str] = []
        self.matches = dict.fromkeys(range(2, 5), 0)

    def observe(self, signature: str) -> int:
        longest = 0
        for period in self.matches:
            if len(self.history) >= period and self.history[-period] == signature:
                self.matches[period] += 1
                # Require three complete cycles to avoid short incidental matches.
                if self.matches[period] >= 2 * period:
                    longest = max(longest, period + self.matches[period])
            else:
                self.matches[period] = 0
        self.history.append(signature)
        self.history = self.history[-4:]
        return longest


async def agent_loop(ctx: RunContext, cfg: LoopConfig) -> AsyncIterator[Event]:
    """模型 ⇄ 工具循环。

    产出的最后一件事一定是 `RunFinished`；中途挂起由 `ToolApprovalInterrupt`
    抛出，此时不会产出 `RunFinished`。
    """
    hooks = cfg.hooks
    limit = max(1, cfg.max_turns)
    duration_limit = _positive_float(cfg.max_duration_seconds)
    tool_limit = _positive_int(cfg.max_tool_calls)
    repeated_limit = _positive_int(cfg.repeated_tool_call_limit)
    started = time.monotonic()
    answer = ""
    tool_call_count = 0
    finished = False
    seen_inspections: set[tuple[str, str]] = set()
    repeated_turns = 0
    exploration_turns = 0
    last_denied: frozenset[str] = frozenset()
    last_text = ""
    last_tool_signature = ""
    same_tool_calls = 0
    cycles = _ToolCycles()
    last_observation = None
    stagnant = 0

    async def _limit_stop(reason: str, used: float, cap: float, text: str) -> str:
        """硬上限截断的统一收尾：问上层要话术，把已有文本接在前面。"""
        message = hooks.limit_reached(ctx, reason=reason, used=used, limit=cap)
        return f"{text}\n\n{message}" if text else message

    yield RunStarted(ctx.run_id)

    for offset in range(limit):
        _check_cancellation()
        turn = ctx.start_turn + offset
        ctx.turn = turn

        # 时长上限：进轮次之前先看一眼。放在最前面，是因为「上一轮的工具特别慢」
        # 与「模型特别慢」都会把预算用光，不能只在模型返回后检查。
        if duration_limit is not None and time.monotonic() - started >= duration_limit:
            elapsed = time.monotonic() - started
            answer = await _limit_stop("duration", elapsed, duration_limit, "")
            yield LimitReached(turn, "duration", elapsed, duration_limit)
            finished = True
            break

        # 请求前重建上下文：裁剪、注入、去重都在这一个钩子里。
        await hooks.prepare_request(ctx)
        yield TurnStarted(turn)
        _check_cancellation()

        # 流式输出直接透传；完整回复以 ModelDone 为准。
        deltas: list[str] = []
        reply = Reply()
        async for event in cfg.model.stream(messages=ctx.messages, tools=ctx.tools or None):
            if isinstance(event, ModelRetry):
                yield event
            elif isinstance(event, ModelDelta):
                deltas.append(event.text)
                yield TextDelta(event.text)
            elif isinstance(event, ModelReasoningDelta):
                # 思考过程不进入 deltas / 最终回答，只作为独立事件透传。
                yield ReasoningDelta(event.text)
            elif isinstance(event, ModelDone):
                reply = event.reply
        _check_cancellation()
        text = reply.text or "".join(deltas)
        last_text = text or last_text
        yield ReplyReceived(turn, reply)

        # 时长上限：模型这一轮就可能耗尽预算，此时不应再去跑工具。
        if duration_limit is not None and time.monotonic() - started >= duration_limit:
            elapsed = time.monotonic() - started
            answer = await _limit_stop("duration", elapsed, duration_limit, text)
            yield LimitReached(turn, "duration", elapsed, duration_limit)
            finished = True
            break

        # 预算保险丝：软上限，不算失败，用已有文本收尾。
        info = hooks.budget_exhausted(ctx)
        if info is not None:
            yield BudgetExhausted(turn, info.used, info.limit)
            answer = text or info.message
            finished = True
            break

        if not reply.tool_calls:
            repeated_turns = 0
            exploration_turns = 0
            seen_inspections.clear()
            last_denied = frozenset()
            last_tool_signature = ""
            same_tool_calls = 0
            cycles = _ToolCycles()
            last_observation = None
            stagnant = 0
            decision = await hooks.finish_turn(ctx, reply)
            yield TurnFinished(turn, reply)
            if decision == "end":
                answer = text
                finished = True
                break
            # "continue"：再发一轮请求（消耗一次轮次配额）。
            continue

        if repeated_limit is not None:
            projected_signature = last_tool_signature
            projected_count = same_tool_calls
            exceeded_count = 0
            for call in reply.tool_calls:
                signature = _tool_call_signature(call)
                if signature == projected_signature:
                    projected_count += 1
                else:
                    projected_signature = signature
                    projected_count = 1
                streak = max(projected_count, cycles.observe(signature))
                if streak > repeated_limit:
                    exceeded_count = streak
                    break
            if exceeded_count:
                answer = await _limit_stop("repeated_tool_call", exceeded_count, repeated_limit, last_text)
                yield LimitReached(turn, "repeated_tool_call", exceeded_count, repeated_limit)
                finished = True
                break
            last_tool_signature = projected_signature
            same_tool_calls = projected_count

        if all(call.name in _EXPLORATION_TOOLS for call in reply.tool_calls):
            exploration_turns += 1
        else:
            exploration_turns = 0

        if all(call.name in _INSPECTION_TOOLS for call in reply.tool_calls):
            inspections = {(call.name, json.dumps(call.arguments, sort_keys=True)) for call in reply.tool_calls}
            repeated_turns = repeated_turns + 1 if inspections <= seen_inspections else 0
            seen_inspections.update(inspections)
        else:
            repeated_turns = 0
            seen_inspections.clear()

        if repeated_turns >= _REPEAT_STOP_TURNS:
            answer = await _limit_stop("repeated_tool_calls", repeated_turns, _REPEAT_STOP_TURNS, last_text)
            yield LimitReached(turn, "repeated_tool_calls", repeated_turns, _REPEAT_STOP_TURNS)
            finished = True
            break
        if exploration_turns > _EXPLORATION_STOP_TURNS:
            answer = await _limit_stop(
                "exploration_turns", _EXPLORATION_STOP_TURNS, _EXPLORATION_STOP_TURNS, last_text
            )
            yield LimitReached(turn, "exploration_turns", _EXPLORATION_STOP_TURNS, _EXPLORATION_STOP_TURNS)
            finished = True
            break

        ctx.append(hooks.build_assistant_message(reply))
        outcomes = []
        hit_limit: int | None = None
        denied_now: set[str] = set()
        for call in reply.tool_calls:
            if tool_limit is not None and tool_call_count >= tool_limit:
                # 超出上限：不执行，但要回一条 error 结果，保证 tool_calls 成对。
                hit_limit = tool_limit
                outcome = hooks.tool_budget_outcome(call, limit=int(tool_limit))
                yield ToolStarted(turn, call)
                yield ToolFinished(turn, call, outcome)
                message = hooks.build_tool_message(call, outcome)
                if inspect.isawaitable(message):
                    message = await message
                ctx.append(message)
                continue

            tool_call_count += 1
            yield ToolStarted(turn, call)
            _check_cancellation()
            blocked = await hooks.before_tool_call(ctx, call)
            _check_cancellation()
            if blocked is not None:
                outcome = blocked
            else:
                outcome = await cfg.tools.invoke(call, turn=turn)
            _check_cancellation()
            outcome = await hooks.after_tool_call(ctx, call, outcome)
            _check_cancellation()
            # 工具内部可能产生额外的工具调用（Code Mode 的嵌套 call_tool）。
            # 这些也应计入整次运行的工具调用预算，否则一次编排就能绕过上限。
            extra = outcome.data.get("extra_tool_calls", 0) if isinstance(outcome.data, dict) else 0
            if isinstance(extra, int) and extra > 0:
                tool_call_count += extra
            denied_now |= _denial_keys(call, outcome)
            outcomes.append(outcome)
            yield ToolFinished(turn, call, outcome)
            message = hooks.build_tool_message(call, outcome)
            if inspect.isawaitable(message):
                message = await message
            ctx.append(message)
        await hooks.after_tools(ctx, outcomes)
        _check_cancellation()
        # Count complete single-search turns. Never interrupt an outstanding batch.
        observation = None
        if repeated_limit is not None and len(outcomes) == len(reply.tool_calls) == 1:
            observation = _search_observation(reply.tool_calls[0], outcomes[0])
        stagnant = stagnant + 1 if observation is not None and observation == last_observation else 0
        last_observation = observation
        if stagnant == _REPEAT_WARNING_TURNS:
            ctx.append({"role": "user", "content": "连续搜索未获得新信息。请调整检索范围或根据已有证据回答。"})
        if stagnant >= _REPEAT_STOP_TURNS:
            answer = await _limit_stop("repeated_tool_calls", stagnant, _REPEAT_STOP_TURNS, last_text)
            yield LimitReached(turn, "repeated_tool_calls", stagnant, _REPEAT_STOP_TURNS)
            finished = True
            break
        # 连续两轮拿到同一套「被拒绝」结论：模型已经知道这些工具不可用，
        # 再继续探测其他工具名也没有意义，直接收尾并让它按 reason 说明阻塞。
        denied_signature = frozenset(denied_now)
        if denied_signature and denied_signature == last_denied:
            answer = await _limit_stop("repeated_denied_tools", 2, 2, last_text)
            yield LimitReached(turn, "repeated_denied_tools", 2, 2)
            finished = True
            break
        last_denied = denied_signature
        if repeated_turns == _REPEAT_WARNING_TURNS:
            ctx.append(
                {
                    "role": "user",
                    "content": (
                        "运行时检测到连续重复检查。请使用已取得的信息推进任务。"
                        "如果无法继续，请给出已完成的工作和具体阻塞，结束本次运行。"
                    ),
                }
            )
        elif exploration_turns == _EXPLORATION_WARNING_TURNS:
            ctx.append(
                {
                    "role": "user",
                    "content": (
                        "运行时检测到连续多轮都在浏览或读取。若任务需要交付产物，请用现有信息开始实现"
                        "最小可交付版本；若任务仅需调研，请汇总已取得的证据。"
                        "如果仍有缺口，请明确说明阻塞，避免继续扩大探索范围。"
                    ),
                }
            )
        yield TurnFinished(turn, reply)
        if hit_limit is not None:
            answer = await _limit_stop("tool_calls", tool_call_count, hit_limit, text)
            yield LimitReached(turn, "tool_calls", tool_call_count, hit_limit)
            finished = True
            break

    if not finished:
        # 轮次耗尽：暂停并发出结构化事件，让客户端明确提醒用户确认后再继续。
        # 这不是错误，当前运行仍正常收尾；确认继续会开启一条新的运行。
        answer = hooks.max_turns_message(limit)
        hooks.limit_reached(ctx, reason="iterations", used=limit, limit=limit)
        yield LimitReached(ctx.turn, "iterations", limit, limit)

    _check_cancellation()
    result = RunResult(answer=answer, turns=ctx.turn, tool_calls=tool_call_count)
    # 收尾在 RunFinished 之前 await 完：消费者收到「完成」时，库已经落好了。
    await hooks.on_finish(ctx, result)
    yield RunFinished(result)


async def run_loop(ctx: RunContext, cfg: LoopConfig) -> RunResult:
    """非流式用法：把流跑到头，只取结果。"""
    async for event in agent_loop(ctx, cfg):
        if isinstance(event, RunFinished):
            return event.result
    raise RuntimeError("agent_loop finished without RunFinished")
