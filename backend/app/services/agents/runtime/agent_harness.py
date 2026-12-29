"""把平台状态接到 `prism_harness` 上。

分层约定
--------
* `prism_harness` 只认识「消息 / 工具调用 / 事件」，不认识 ORM、DB、SSE；
* 本文件负责翻译：ORM 状态 → `RunContext`，`ModelPort`/`ToolPort` → 网关与工具链，
  循环事件 → RunEvent + SSE 帧；
* **策略不在这里**：预算、轮次、审批仍然是平台的规则，只是从循环体挪进了钩子。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from uuid import uuid4

from prism_harness import (
    BudgetInfo,
    Hooks,
    LimitReached,
    LoopConfig,
    ModelDelta,
    ModelDone,
    ModelReasoningDelta,
    ReasoningDelta,
    Reply,
    RunContext,
    RunFinished,
    RunStarted,
    ToolApprovalInterrupt,
    ToolFinished,
    ToolStarted,
    TurnStarted,
    agent_loop,
    limit_reached_message,
)
from prism_harness import (
    TextDelta as HarnessDelta,
)
from prism_harness import (
    ToolCall as HarnessToolCall,
)
from prism_harness import (
    ToolOutcome as HarnessOutcome,
)
from prism_harness.events import ModelRetry
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_key_id_var, run_id_var
from app.core.telemetry import span
from app.models.entities import Message, ToolArtifact
from app.schemas.dto import MessageRead
from app.services.agents.collaboration.team_runtime import launching
from app.services.agents.delivery.delivery_checks import complete_plan, delivery_report, needs_repair, next_check
from app.services.agents.delivery.feature_audit import next_flow, repair_arguments
from app.services.agents.delivery.online_review import buffer_for_review, reviewer_for, verify_response
from app.services.agents.delivery.project_watch import explore
from app.services.agents.delivery.task_review import inspect_file, observe, prioritize_tools, reflect, review_turn
from app.services.agents.models import semantic_cache
from app.services.agents.models.execution_policy import complex_request, select_model
from app.services.agents.planning import goal_loop, goal_plan
from app.services.agents.planning.continuation import check_draft, inject_handoff, plan_for_run, shrink
from app.services.agents.planning.delivery_plan import (
    accept_delivery,
    advance_plan,
    delivery_plan,
    next_delivery_call,
)
from app.services.agents.planning.work_handoff import capture, evidence_notice, handoff, unsupported, visual_check
from app.services.agents.recovery.run_checkpoint import pause_for_approval
from app.services.agents.recovery.run_pause import pause_boundary
from app.services.agents.recovery.task_recovery import MARK, invalidate, recoverable, snapshot
from app.services.agents.runtime import agent_runtime, run_focus
from app.services.agents.runtime.chat_control import WorkCheck, accept_steering, pending, signature
from app.services.agents.runtime.chat_limits import ceiling, private_turn, unavailable
from app.services.agents.runtime.run_context import repeated_tool_content, run_context_breakdown, trim_context
from app.services.agents.runtime.run_finalization import fail_run, finish_run, save_stream_draft
from app.services.agents.runtime.run_state import RunState, accumulate_usage
from app.services.agents.runtime.task_assist import assess_criteria, criteria_count, guide_task, retry_stream
from app.services.agents.tools import risk_gate
from app.services.agents.tools.capability_plan import DISCOVERY, CapabilityPlan
from app.services.agents.tools.run_tool_execution import (
    assistant_tool_call_message,
    attach_workspace_images,
    run_tool,
)
from app.services.agents.tools.run_tools import amoderated_tool_result_message, directory_messages
from app.services.computer import vision as computer_vision
from app.services.conversations.context import context_breakdown
from app.services.execution.code_mode import CODE_MODE_TOOL_NAME
from app.services.governance import guardrails
from app.services.governance.approvals import ApprovalRequired
from app.services.grounding.checks import collect_receipt
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_connection import require_vision_route
from app.services.model_providers.model_gateway import (
    ModelReply,
    StreamDone,
    TextDelta,
    ToolCall,
)
from app.services.model_providers.model_gateway import (
    ReasoningDelta as GatewayReasoningDelta,
)
from app.services.model_providers.provider_errors import RetryWait
from app.services.tooling.core.gateway import ToolCallOutcome
from app.services.tooling.workspace.move_policy import move_error
from app.services.usage_reporting.quota import estimate_tokens

logger = logging.getLogger(__name__)

#: 屏幕视觉理解的提示词（backlog 234）。
#:
#: 只描述**看得见**的东西，不猜、不补全——看不清就写进 `uncertain`。
#: 这一点比「尽量多识别」重要：模型编出来的控件会让后续的键鼠操作打空。
_SCREEN_VISION_PROMPT = (
    "你是屏幕阅读助手。只描述截图里看得见的内容，不要猜测、不要补全看不清的部分。"
    "逐项给出：text（屏幕上的文字）、controls（可交互控件及其位置）、"
    "tables（表格结构与行列）、anomalies（报错、异常、明显的布局问题）、"
    "uncertain（看不清或无法确定的部分）。"
    '只输出 JSON：{"text":[],"controls":[],"tables":[],"anomalies":[],"uncertain":[]}'
)


def _strip_code_fence(text: str) -> str:
    """去掉模型偶尔加上的 ```json 围栏。"""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    body = stripped[3:]
    if "\n" in body:
        head, _, tail = body.partition("\n")
        # 第一行是语言标记（json / ```），不是内容。
        return tail.rsplit("```", 1)[0].strip() if head.strip().lower() in {"json", ""} else body.strip()
    return body.rsplit("```", 1)[0].strip()


def _parse_vision_reply(text: str) -> dict[str, Any]:
    """把视觉模型的回复收口成固定结构。

    没按 JSON 返回时**不丢内容**：原文进 `text`，并在 `uncertain` 里标明
    「未经结构化」——模型描述的内容通常仍然有用，谎称「没有内容」才是错的。
    """
    raw = (text or "").strip()
    if not raw:
        result = computer_vision.normalize_analysis({})
        result["error"] = "empty_analysis"
        return result
    try:
        payload = json.loads(_strip_code_fence(raw))
    except (ValueError, TypeError):
        payload = None
    if isinstance(payload, dict):
        return computer_vision.normalize_analysis(payload)
    result = computer_vision.normalize_analysis({})
    result["text"] = [raw[:4000]]
    result["uncertain"] = ["模型没有按约定返回 JSON，这里是原文，未经结构化"]
    result["raw"] = raw[:4000]
    return result


def _to_harness_reply(reply: ModelReply) -> Reply:
    return Reply(
        text=reply.text,
        tool_calls=tuple(
            HarnessToolCall(id=call.id, name=call.name, arguments=call.arguments) for call in reply.tool_calls
        ),
        prompt_tokens=reply.prompt_tokens,
        completion_tokens=reply.completion_tokens,
        provider_id=reply.provider_id,
        usage_source=reply.usage_source,
    )


class _ModelPort:
    """模型端口：**永远走流式**，非流式由 `run_loop` 把流收干。"""

    def __init__(
        self,
        gateway: Gateway,
        runtime: agent_runtime.AgentRuntime,
        ctx: RunContext,
        state: RunState,
        db: Session,
        *,
        check_output: bool = False,
    ) -> None:
        self._gateway = gateway
        self._runtime = runtime
        self._ctx = ctx
        self._state = state
        self._db = db
        self._check_output = check_output

    def stream(self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None):
        return self._stream(messages=messages, tools=tools)

    async def _stream(self, *, messages, tools):
        state = self._state
        turn = self._ctx.turn
        plan = self._ctx.data["plan"]
        kind = self._ctx.data.get("document_kind")
        tools = run_focus.focus_tools(plan.offered(tools), kind) or None
        names = [spec["function"]["name"] for spec in tools or []]
        messages = directory_messages(self._db, state.agent.id, messages, names)
        messages = plan.guide(messages, names)
        work = self._ctx.data.setdefault("work_check", WorkCheck())
        messages = guide_task(messages, names, state, work, turn)
        messages = await review_turn(self._db, state, self._ctx, messages, names)
        messages, tools = run_focus.review_focus(self._ctx.data, kind, turn, messages, tools, state.recorder)
        names = [spec["function"]["name"] for spec in tools or []]
        tools = prioritize_tools(tools, self._ctx.data)
        delivery = self._ctx.data["delivery"]
        if "execution_plan" not in delivery and not delivery["restricted"] and not state.run.parent_run_id:
            delivery["execution_plan"] = delivery_plan(state.user_message.content)
        execution = delivery.get("execution_plan")
        if execution and (self._ctx.data.get("steered") or self._ctx.run_id in pending):
            execution["blocked"] = "steered"
        if execution and plan.phase != "fallback":
            call = next_delivery_call(execution, names)
            if call:
                planned = ModelReply(text="", tool_calls=(call,))
                self._ctx.data["app_reply"] = planned
                yield ModelDone(_to_harness_reply(planned))
                return
        messages = handoff(self._ctx, state, messages)
        if (
            names
            and not run_focus.ready(self._ctx.data, kind)
            and plan.phase != "fallback"
            and self._ctx.run_id not in pending
        ):
            scan = explore(self._ctx, names)
            if scan:
                self._ctx.data["app_reply"] = scan
                yield ModelDone(_to_harness_reply(scan))
                return
        if work.outstanding:
            messages[0]["content"] += "\n" + work.instruction()
        deferred = {spec["function"]["name"] for spec in state.deferred_specs}
        model_trace = {
            "trace_id": state.run_id,
            "parent_span_id": state.run_id,
            "span_id": uuid4().hex,
        }
        model_started = time.monotonic_ns()
        state.recorder.event(
            "model.request",
            **model_trace,
            iteration=turn,
            message_count=len(messages),
            tools=names,
            deferred_tools=[name for name in names if name in deferred],
            # `context` 是**预算口径**的占用分解（契约字段）：字符口径 + 可选的
            # token 估算口径（`CONTEXT_TOKEN_BREAKDOWN_ENABLED` 打开时才有）。
            #
            # `context_breakdown` 是**旧口径**的 5 段字符统计（system /
            # conversation / tool_calls / tool_results / tool_definitions）：
            # 与上面的 `context` 是两套口径，不能互相比较。它只为兼容历史
            # 事件而保留——token 口径不挂在它上面（多一个字段就会破坏
            # `backend/tests/execution/test_runs.py` 里「各字段之和 == total_chars」的断言）。
            context=run_context_breakdown(state).to_dict(),
            repeated_tool_content=repeated_tool_content(messages),
            context_breakdown=context_breakdown(messages, tools or []),
            capabilities=self._ctx.data["capabilities"],
            streaming=True,
        )
        reply = ModelReply()
        reviewer = reviewer_for(state.agent.id)
        delivery = self._ctx.data["delivery"]
        explicit = bool((getattr(state.run, "chat_controls", None) or {}).get("independent_review"))
        delivery["auto_review"] = bool(
            not reviewer
            and not explicit
            and not state.run.parent_run_id
            and delivery.get("actionable")
            and not delivery.get("restricted")
            and complex_request(delivery.get("goal") or state.user_message.content)
        )
        independent = (explicit or delivery["auto_review"]) and not reviewer
        # 跨会话交接（backlog 232）：这个会话里若有一份还没做完的计划，
        # 先把它接回来——新会话继承的是「同一个目标的进度」，不是从零重来。
        resumed = goal_loop.resume_for_run(state, self._ctx)
        if resumed:
            delivery["criteria"] = delivery.get("criteria") or goal_loop.criteria_of(resumed)
            delivery.setdefault("question", "")
            delivery["handoff"] = True
            messages = inject_handoff(messages, resumed, delivery)
        # 有计划就按分阶段推进（阶段验收说了算），这是接回来的计划唯一的走法。
        staged = bool(goal_loop.plan_of(self._ctx).get("stages"))
        independent = independent or (staged and not reviewer)
        if independent and not staged:
            messages = await plan_for_run(self._gateway, state, self._ctx, messages)
        # 分阶段推进时，把「当前阶段 + 它的验收条件」摆到模型面前。
        # 没有阶段就退回原来的一次性复核路径（goal_loop.plan_of 返回空）。
        stage_text = goal_loop.stage_prompt(goal_loop.plan_of(self._ctx))
        if stage_text and messages and messages[0]["role"] == "system":
            messages[0]["content"] += "\n" + stage_text
        fallback = plan.phase == "fallback"
        criteria = criteria_count(self._ctx.data["delivery"].get("goal") or state.user_message.content)
        review = bool(self._ctx.data.get("replan") or self._ctx.data.get("unverified"))
        review = review or bool((delivery["script"] or delivery["requested"]) and delivery["writes"])
        buffer_output = (
            # Only the coordinator applies the final evidence check below.
            (delivery.get("strict") and not state.run.parent_run_id)
            or delivery.get("visual")
            or delivery.get("failed_command")
            or delivery.get("children")
            or delivery.get("project")
            or self._check_output
            or bool(reviewer)
            or independent
            or fallback
            or work.outstanding
            or bool(criteria)
            or review
        )
        buffered: list[str] = []
        buffered_reasoning: list[str] = []
        reasoning_chars = 0
        execution_model = select_model(state, delivery, "execution")
        with span("model.request", iteration=turn, model=execution_model, streaming=True) as model_span:
            events = retry_stream(
                lambda: self._gateway.stream(
                    model=execution_model,
                    messages=messages,
                    tools=tools,
                    **(
                        {"failover_on_timeout": True, "notify_retry": True}
                        if isinstance(self._gateway, Gateway)
                        else {}
                    ),
                ),
                state.recorder,
                turn,
                notify_retry=True,
                overflow=lambda: shrink(messages, state.recorder, turn),
                extend=lambda prefix: self._gateway.stream(
                    model=execution_model,
                    messages=[
                        *messages,
                        {"role": "assistant", "content": prefix},
                        {"role": "user", "content": "输出因长度限制截断。只续写正文，不重复前文，不调用工具。"},
                    ],
                    tools=None,
                ),
                resume=None
                if buffer_output
                else lambda prefix: self._gateway.stream(
                    model=execution_model,
                    messages=[
                        *messages,
                        {"role": "assistant", "content": prefix},
                        {
                            "role": "user",
                            "content": "上一段回复因连接中断。只续写未完成的正文，不重复已有内容，不调用工具。",
                        },
                    ],
                    tools=None,
                ),
            )
            async for event in buffer_for_review(events) if reviewer else events:
                if isinstance(event, RetryWait):
                    state.recorder.event("model.retry_wait", iteration=turn, reason=event.kind)
                    yield ModelRetry(event.kind, event.until_ms)
                elif isinstance(event, TextDelta):
                    if buffer_output:
                        # 输出审核必须先收全再发给客户端：否则违规内容已经流到屏幕上，
                        # 事后再报错只能算「事后通知」。只有存在 output 策略时才缓冲。
                        buffered.append(event.text)
                    else:
                        yield ModelDelta(event.text)
                elif isinstance(event, GatewayReasoningDelta):
                    # 思考过程同样受输出审核约束：存在 output 策略时先缓冲，
                    # 审核通过后再与正文一起按顺序放行。无论如何先累计，最终回答落库。
                    if event.text:
                        reasoning_chars += len(event.text)
                        state.reasoning_chunks.append(event.text)
                    if buffer_output:
                        buffered_reasoning.append(event.text)
                    else:
                        yield ModelReasoningDelta(event.text)
                elif isinstance(event, StreamDone):
                    reply = repair_arguments(event.reply, tools, state.recorder, turn)
                    if not reply.tool_calls and not fallback and self._ctx.run_id not in pending:
                        if (
                            delivery.get("project")
                            and delivery["writes"]
                            and not delivery["restricted"]
                            and not delivery.get("test_written")
                            and not delivery.get("test_prompted")
                            and not delivery["failures"]
                        ):
                            delivery["test_prompted"] = True
                            delivery["gaps"] = ["生成本次修改的单元测试，若不适用或未获授权请说明原因"]
                            self._ctx.data["correcting"] = True
                            accumulate_usage(state, reply)
                            state.estimated_tokens += estimate_tokens(messages)
                            yield ModelDone(_to_harness_reply(replace(reply, text="")))
                            continue
                        check = (
                            visual_check(delivery, names)
                            or next_check(self._ctx, names)
                            or next_flow(delivery, names)
                        )
                        if check:
                            buffered.clear()
                            buffered_reasoning.clear()
                            reply = replace(reply, text="", tool_calls=(check,))
                        elif (repair := needs_repair(self._ctx)) or complete_plan(self._ctx, state, work):
                            if repair:
                                state.recorder.event("task.repair", iteration=turn, attempt=delivery["repairs"])
                            buffered.clear()
                            buffered_reasoning.clear()
                            self._ctx.data["correcting"] = True
                            accumulate_usage(state, reply)
                            state.estimated_tokens += estimate_tokens(messages)
                            yield ModelDone(_to_harness_reply(replace(reply, text="")))
                            continue
                    if (
                        not reply.tool_calls
                        and delivery["script"]
                        and delivery["writes"]
                        and (delivery["dirty"] or delivery["result"] != "passed")
                    ):
                        buffered.clear()
                        buffered_reasoning.clear()
                        reply = replace(
                            reply,
                            text="自动验收未通过或无法运行，不能确认任务完成。请查看运行记录中的检查结果。\n"
                            + reply.text,
                        )
                        buffered.append(reply.text)
                    conflict = not reply.tool_calls and reflect(reply.text, self._ctx.data)
                    if conflict:
                        state.recorder.event("task.reflection", iteration=turn, reason="unsupported_success")
                    missing = False
                    if criteria and not reply.tool_calls:
                        assessment = assess_criteria(reply.text, criteria)
                        delivery["criteria_failed"] = assessment["passed"] < criteria
                        if delivery["criteria_failed"]:
                            state.recorder.event("task.drift", iteration=turn, reason="criteria_gap")
                        state.recorder.event("task.criteria", iteration=turn, **assessment)
                        missing = assessment["reported"] < criteria
                    if not reply.tool_calls and (
                        work.conflicts(reply.text)
                        or conflict
                        or (
                            (work.failed_checks or missing)
                            and not work.corrected
                            and not fallback
                            and turn < runtime_config.get_setting("max_tool_iterations")
                        )
                    ):
                        buffered.clear()
                        buffered_reasoning.clear()
                        state.recorder.event(
                            "run.self_check",
                            iteration=turn,
                            pending_steps=work.open_steps,
                            failed_checks=len(work.failed_checks),
                        )
                        if (
                            not work.corrected
                            and not fallback
                            and turn < runtime_config.get_setting("max_tool_iterations")
                        ):
                            work.corrected = True
                            self._ctx.data["correcting"] = True
                            accumulate_usage(state, reply)
                            state.estimated_tokens += estimate_tokens(messages)
                            yield ModelDone(_to_harness_reply(replace(reply, text="")))
                            continue
                        reply = replace(
                            reply,
                            text=(
                                f"未能确认全部完成。计划未完成 {work.open_steps} 项，"
                                f"尚未通过的检查 {len(work.failed_checks)} 项。"
                            ),
                        )
                        if conflict:
                            reply = replace(
                                reply,
                                text="执行或文件校验仍有未确认项，无法确认全部完成。请查看任务轨迹中的失败记录和交付文件。",
                            )
                        buffered.append(reply.text)
                    if fallback:
                        # A text-only final turn cannot carry out promised follow-up work.
                        progress = re.search(
                            r"(?:我(?:正在|将继续|会继续|马上)|稍后我|随后直接|接下来我会|"
                            r"\bI(?:'m| am) (?:checking|working|preparing)|\bI'll (?:now|continue))"
                            r"[^。！？!?\n]*[。！？!?]?\s*$",
                            reply.text,
                            re.IGNORECASE,
                        )
                        if reply.tool_calls or not reply.text.strip() or progress:
                            message = {
                                "denied": (
                                    "任务未完成。这次操作没有获得授权。"
                                    "请点击「检查工具」，查看哪些工具受限以及原因。"
                                ),
                                "unavailable": (
                                    "任务未完成。我没找到能完成下一步的工具。"
                                    "请点击「检查工具」确认所需工具是否可用，或让我先整理已有进展。"
                                ),
                                "probe_limit": (
                                    "任务未完成。我尝试了几次，仍没找到合适的工具。"
                                    "你可以告诉我想先完成哪一步，我再单独试试。"
                                ),
                            }.get(
                                plan.reason,
                                "任务未完成。当前没有可用的工具，请点击「检查工具」查看工具状态。",
                            )
                            raise AppError(
                                ErrorCode.TOOL_EXECUTION_FAILED,
                                message.replace("任务未完成。", "任务未完成，本次运行已停止，不会自动继续。", 1),
                                status_code=422,
                            )
                    if independent and not reply.tool_calls and not fallback and self._ctx.run_id not in pending:
                        buffered.clear()
                        buffered_reasoning.clear()
                        goal = goal_loop.plan_of(self._ctx)
                        if goal.get("stages"):
                            # 分阶段推进：阶段验收说了算。没通过就在预算内再补一轮，
                            # 挡住了或撞到上限就停下来，并说清为什么停。
                            decision = await goal_loop.advance(self._gateway, state, self._ctx, reply)
                            if decision.get("action") == "continue":
                                self._ctx.data["correcting"] = True
                                accumulate_usage(state, reply)
                                state.estimated_tokens += estimate_tokens(messages)
                                yield ModelDone(_to_harness_reply(replace(reply, text="")))
                                continue
                            reason = str(decision.get("reason") or "")
                            if reason not in ("all_passed", "no_plan"):
                                self._ctx.data["stop_reason"] = reason
                                reply = replace(reply, text=reply.text + "\n\n" + goal_loop.stop_notice(reason))
                        else:
                            checked = await check_draft(self._gateway, state, self._ctx, reply)
                            if checked is None:
                                self._ctx.data["correcting"] = True
                                accumulate_usage(state, reply)
                                state.estimated_tokens += estimate_tokens(messages)
                                yield ModelDone(_to_harness_reply(replace(reply, text="")))
                                continue
                            reply = checked
                        buffered.append(reply.text)
                    if reviewer:
                        buffered_reasoning.clear()
                        buffered.clear()
                        safe_text = ""
                        if not reply.tool_calls:
                            safe_text = await verify_response(
                                self._gateway, state, reviewer, reply.text, db=self._db
                            )
                            buffered.append(safe_text)
                        reply = replace(reply, text=safe_text)
                    if (
                        not reply.tool_calls
                        and buffer_output
                        and not reviewer
                        # Child JSON is evaluated by the coordinator's structured quality checks.
                        and not state.run.parent_run_id
                        and unsupported(reply.text, delivery, work, self._ctx.data)
                    ):
                        delivery["unsupported"] = True
                        state.recorder.event("task.evidence_gap", iteration=turn)
                        reply = replace(reply, text=evidence_notice(reply.text, delivery, work, self._ctx.data))
                        buffered[:] = [reply.text]
                        buffered_reasoning.clear()
                    if self._check_output and not reply.tool_calls:
                        result = await guardrails.acheck(
                            self._db,
                            reply.text,
                            "output",
                            run_id=state.run_id,
                            evidence=state.review_evidence,
                            question=state.user_content,
                        )
                        if result.blocked:
                            state.recorder.event(
                                "guardrail.blocked",
                                direction="output",
                                action="block",
                                rules=sorted({hit.rule for hit in result.hits}),
                            )
                            # `_fail` 会 rollback 未提交的写入；命中事件必须先落库，
                            # 否则「为什么被拦」在事件表里查不到。
                            self._db.commit()
                            raise AppError(
                                ErrorCode.GUARDRAIL_BLOCKED,
                                "回复被内容审核拦截",
                                status_code=400,
                                details={"rules": sorted({hit.rule for hit in result.hits})},
                            )
                        for chunk in buffered_reasoning:
                            yield ModelReasoningDelta(chunk)
                        if result.text != reply.text:
                            if state.verification:
                                state.verification["outcome"] = "redacted"
                            reply.text = result.text
                            yield ModelDelta(reply.text)
                        else:
                            for chunk in buffered:
                                yield ModelDelta(chunk)
                    else:
                        for chunk in buffered_reasoning:
                            yield ModelReasoningDelta(chunk)
                        for chunk in buffered:
                            yield ModelDelta(chunk)
                    model_span.set_attribute("reply.text_chars", len(reply.text))
                    model_span.set_attribute("reply.tool_calls", len(reply.tool_calls))
                    accumulate_usage(state, reply)
                    state.estimated_tokens += estimate_tokens(messages)
                    self._ctx.data["app_reply"] = reply
                    yield ModelDone(_to_harness_reply(reply))
        state.recorder.event(
            "model.response",
            **model_trace,
            model=execution_model,
            duration_ms=(time.monotonic_ns() - model_started) // 1_000_000,
            iteration=turn,
            text_chars=len(reply.text),
            reasoning_chars=reasoning_chars,
            tool_calls=[call.name for call in reply.tool_calls],
        )


class _ToolPort:
    """工具端口：治理链（Schema/Policy/Audit/审批）原样留在 `_run_tool` 里。"""

    def __init__(self, db: Session, runtime: agent_runtime.AgentRuntime, state: RunState) -> None:
        self._db = db
        self._runtime = runtime
        self._state = state

    async def invoke(self, call: HarnessToolCall, *, turn: int) -> HarnessOutcome:
        app_call = ToolCall(id=call.id, name=call.name, arguments=call.arguments)
        try:
            outcome, offloaded = await run_tool(self._db, self._state, app_call, turn)
        except ApprovalRequired as exc:
            # 挂起不是「失败」：转成 harness 的中断信号，由消费者保存检查点。
            raise ToolApprovalInterrupt(turn=turn, tool_name=call.name, payload=exc) from exc
        extra_calls = 0
        if call.name == CODE_MODE_TOOL_NAME and isinstance(outcome.result, dict):
            raw_calls = outcome.result.get("tool_calls", 0)
            if isinstance(raw_calls, int) and raw_calls > 0:
                extra_calls = raw_calls
        return HarnessOutcome(
            status=outcome.status,
            result=outcome.result,
            error_code=outcome.error_code,
            error_message=outcome.error_message,
            data={
                "renderer": outcome.renderer,
                "offloaded": offloaded,
                "raw": outcome,
                "extra_tool_calls": extra_calls,
            },
        )


def _blocked_outcome(call: HarnessToolCall, reason: str, message: str) -> HarnessOutcome:
    raw = ToolCallOutcome(
        invocation_id="",
        tool_name=call.name,
        status="error",
        allowed=False,
        reason=reason,
        error_code=reason,
        error_message=message,
    )
    return HarnessOutcome(status=raw.status, error_code=reason, error_message=message, data={"raw": raw})


class _Hooks(Hooks):
    def __init__(self, db: Session, runtime: agent_runtime.AgentRuntime, ctx: RunContext, state: RunState) -> None:
        self._db = db
        self._runtime = runtime
        self._ctx = ctx
        self._state = state

    async def prepare_request(self, ctx: RunContext) -> None:
        await pause_boundary(self._db, self._state, ctx.turn, "model")
        # 流式与非流式共用这一个钩子：不会再出现「只有一条路径记得裁剪」。
        steering = ctx.run_id in pending
        accept_steering(ctx, self._state)
        capture(self._state, ctx)
        trim_context(self._state, ctx.turn)
        ctx.data.setdefault("work_check", WorkCheck())
        plan = ctx.data.setdefault("plan", CapabilityPlan())
        if steering:
            ctx.data.pop("observations", None)
            ctx.data.pop("last_evidence_turn", None)
            ctx.data["document_kind"] = None
        if "document_kind" not in ctx.data:
            ctx.data["document_kind"] = run_focus.document_kind(self._state.user_message.content)
        ctx.data["capabilities"] = plan.snapshot(run_focus.focus_tools(ctx.tools, ctx.data["document_kind"]))
        snapshot(self._state, ctx)

    async def before_tool_call(self, ctx: RunContext, call: HarnessToolCall) -> HarnessOutcome | None:
        invalidate(self._db, self._state, ctx)
        await pause_boundary(self._db, self._state, ctx.turn, "tool")
        # 主动风险干预（backlog 231）：权限变了、要做的动作不可逆或对外、
        # 或者预算快用完了——都在**执行之前**停下来，把原因和处置选项交给人。
        # 停下来走的是既有 HITL 审批链：批准后续跑并执行这次调用，
        # 拒绝则把「被拒绝」回灌给模型。现场与审计因此不用另造一套。
        if call.name == "local_directory.move" and (error := move_error(call.arguments, require_purpose=True)):
            self._state.recorder.event("tool.move_blocked", iteration=ctx.turn, tool=call.name, reason=error.code)
            return _blocked_outcome(call, error.code, error.message)
        risk = risk_gate.inspect(
            ctx, self._state, call.name, plan=goal_loop.plan_of(ctx), defer_move_to_gateway=True
        )
        if risk.get("risk"):
            approval_id = risk_gate.request_approval(
                self._db,
                ctx,
                self._state,
                call.name,
                risk,
                arguments=call.arguments,
                call_id=call.id,
            )
            stage = goal_plan.current_stage(goal_loop.plan_of(ctx))
            risk_gate.acknowledge(
                ctx,
                stage_id=str(stage.get("id")) if stage else "",
                tool_name=call.name,
            )
            raise ToolApprovalInterrupt(
                turn=ctx.turn,
                tool_name=call.name,
                payload=ApprovalRequired(
                    run_id=ctx.run_id,
                    approval_id=approval_id,
                    tool_name=call.name,
                    iteration=ctx.turn,
                ),
            )
        plan = ctx.data["plan"]
        work = ctx.data["work_check"]
        if unavailable(self._state.run, call.name):
            reason = "memory_disabled"
            message = "当前会话已禁用长期记忆工具。"
        elif ctx.run_id in pending:
            reason = "user_steering"
            message = "用户已补充要求，旧计划中的本次操作未执行。请按更新后的要求重新规划。"
        elif block := run_focus.blocked(ctx.data, call):
            reason = block
            message = (
                AppError(block, "该文件是二进制格式，请使用文档工具或已有的文件校验结果。").message
                if block == "binary_read"
                else AppError(
                    block, "相同调用已两次返回相同结果，本次已跳过。请使用已有证据，重新评估剩余任务。"
                ).message
            )
            self._state.recorder.event(
                "tool.duplicate_skipped" if block == "repeated_failure" else "tool.binary_skipped",
                tool=call.name,
                iteration=ctx.turn,
            )
        elif work.receipts and (
            f"{call.id}:{signature(call)}" in work.receipts
            or (ctx.turn == ctx.start_turn and signature(call) in ctx.data.get("resume_signatures", ()))
        ):
            reason = "already_applied"
            message = "该调用已成功执行，已跳过重复操作。请参考先前结果或重新读取当前状态。"
            self._state.recorder.event("tool.duplicate_skipped", tool=call.name, iteration=ctx.turn)
        elif (
            call.name
            in {
                "local_directory.create",
                "local_directory.edit",
                "local_directory.modify",
                "workspace.managed_edit",
                "workspace.managed_write",
            }
            and isinstance(call.arguments.get("path"), str)
            and ctx.data.get("delivery", {}).get("last_write", {}).get(call.arguments.get("path"))
            == signature(call)
        ):
            reason = "already_applied"
            message = "本轮已写入相同内容，跳过重复写入。请读取当前文件确认状态。"
            self._state.recorder.event("tool.duplicate_skipped", tool=call.name, iteration=ctx.turn)
        elif ctx.data.get("delivery", {}).get("stalled") and signature(call) == ctx.data["delivery"].get(
            "last_stall"
        ):
            reason = "repeated_failure"
            message = "同一操作多次未提供新证据，已暂停该工具一次，请重新规划。"
            ctx.data["delivery"]["stalled"] = False
        elif work.blocked_reason(call):
            reason = "repeated_failure"
            message = "相同参数已失败三次，本次未执行。请核实失败原因并更换方案，不能绕过权限。"
            if work.blocked >= 2:
                plan.phase = "fallback"
                plan.reason = reason
        elif plan.replan_turn and call.name in DISCOVERY:
            reason = "capability_exhausted"
            message = "本次能力探测已结束，请使用已提供的工具或直接交付可行部分。"
        else:
            return None
        return _blocked_outcome(call, reason, message)

    async def after_tool_call(
        self, ctx: RunContext, call: HarnessToolCall, outcome: HarnessOutcome
    ) -> HarnessOutcome:
        run_focus.track(ctx.data, call, outcome, ctx.turn)
        if outcome.error_code in {"binary_read", "repeated_failure"}:
            return outcome
        if outcome.status in {"failed", "error"} and run_focus.optional_check(
            ctx.data, call, self._state.user_message.content
        ):
            self._state.recorder.event("task.optional_check_failed", tool=call.name, iteration=ctx.turn)
            return outcome
        ctx.data["work_check"].record(call, outcome)
        if call.name == CODE_MODE_TOOL_NAME:
            if outcome.error_code == "code_mode_type_error":
                ctx.data["code_mode_type_error"] = outcome.error_message or "Code Mode 类型检查失败"
            else:
                ctx.data.pop("code_mode_type_error", None)
        if outcome.error_code != "already_applied":
            observe(ctx, call, outcome, self._state.recorder)
        if (
            outcome.status == "succeeded"
            and isinstance(call.arguments.get("path"), str)
            and call.name
            in {
                "local_directory.create",
                "local_directory.edit",
                "local_directory.modify",
                "workspace.managed_edit",
                "workspace.managed_write",
            }
        ):
            ctx.data["delivery"].setdefault("last_write", {})[call.arguments["path"]] = signature(call)
        if call.name == "write_todos" and outcome.status == "succeeded" and isinstance(outcome.result, dict):
            todos = outcome.result.get("todos")
            if isinstance(todos, list):
                # Keep the full plan out of the bounded model handoff.
                ctx.data["report_todos"] = todos
                ctx.data["delivery"]["remaining"] = [
                    str(t.get("content", ""))[:160]
                    for t in todos
                    if isinstance(t, dict) and t.get("status") != "completed"
                ][:12]
                ctx.data["planned"] = True
                self._state.recorder.event(
                    "task.progress",
                    total=len(todos),
                    pending=ctx.data["work_check"].open_steps,
                    iteration=ctx.turn,
                )
        if outcome.error_code not in {"user_steering", "repeated_failure", "already_applied"}:
            ctx.data["plan"].observe(ctx.turn, call.name, outcome)
        return outcome

    async def finish_turn(self, ctx: RunContext, reply: Reply) -> str:
        invalidate(self._db, self._state, ctx)
        await pause_boundary(self._db, self._state, ctx.turn, "finish")
        if ctx.data.pop("correcting", False) or ctx.run_id in pending:
            return "continue"
        type_error = ctx.data.pop("code_mode_type_error", None)
        if type_error:
            retries = int(ctx.data.get("code_mode_type_retries", 0))
            limit = int(settings.code_mode_type_retry_limit)
            if retries < limit:
                ctx.data["code_mode_type_retries"] = retries + 1
                self._state.recorder.event(
                    "code_mode.type_retry",
                    iteration=ctx.turn,
                    attempt=retries + 1,
                    error=str(type_error)[:2000],
                )
                ctx.append(
                    {
                        "role": "user",
                        "content": (
                            "上一次 code_mode.run 因类型检查失败，代码没有执行。"
                            "请根据下面的诊断修正代码，然后重新调用 code_mode.run：\n" + str(type_error)
                        ),
                    }
                )
                return "continue"
        return "end"

    def budget_exhausted(self, ctx: RunContext) -> BudgetInfo | None:
        state = self._state
        if not self._runtime._budget_exhausted(state):
            return None
        used = self._runtime._budget_used_tokens(state)
        limit = runtime_config.get_setting("max_tokens_per_run")
        ctx.data["stop_reason"] = "tokens"
        snapshot(state, ctx)
        state.recorder.event("run.budget_exhausted", iteration=ctx.turn, used_tokens=used, limit=limit)
        return BudgetInfo(used=used, limit=limit, message=agent_runtime.budget_exhausted_message(limit))

    def max_turns_message(self, limit: int) -> str:
        return agent_runtime.max_iterations_message(limit)

    def tool_budget_outcome(self, call: HarnessToolCall, *, limit: int) -> HarnessOutcome:
        """工具调用次数超上限：造一条与 `_ToolPort.invoke` 同形的结果。

        必须带 `data["raw"]`——下游 `build_tool_message` 走的是与真实工具结果
        同一条转换，缺了它整次运行会在收尾时 KeyError（这正是第一版踩到的坑）。
        """
        raw = ToolCallOutcome(
            invocation_id="",
            tool_name=call.name,
            status="error",
            allowed=False,
            reason="tool_call_budget_exhausted",
            error_code="tool_call_budget_exhausted",
            error_message=f"已达到单次运行的工具调用次数上限 {limit} 次，这次调用未执行。",
        )
        return HarnessOutcome(
            status=raw.status,
            error_code=raw.error_code,
            error_message=raw.error_message,
            data={"renderer": "", "offloaded": None, "raw": raw},
        )

    def limit_reached(self, ctx: RunContext, *, reason: str, used: float, limit: float) -> str:
        """硬上限截断：先落审计事件，再把话术交给循环当最终回答。

        `used` / `limit` 原样进事件：只写「被截断了」查不出是「时长」还是
        「工具次数」卡住的，而这两者的调参方向完全相反。
        """
        ctx.data["stop_reason"] = reason
        if not ctx.data.get("safe_snapshot") and ctx.data.get("work_check") is not None:
            snapshot(self._state, ctx)
        self._state.recorder.event(
            "run.limit_reached",
            iteration=ctx.turn,
            reason=reason,
            used=round(used, 3),
            limit=limit,
        )
        return limit_reached_message(reason, limit)

    def build_assistant_message(self, reply: Reply) -> dict[str, Any]:
        return assistant_tool_call_message(self._ctx.data["app_reply"])

    async def build_tool_message(self, call: HarnessToolCall, outcome: HarnessOutcome) -> dict[str, Any]:
        app_call = ToolCall(id=call.id, name=call.name, arguments=call.arguments)
        message = await amoderated_tool_result_message(
            self._db, app_call, outcome.data["raw"], outcome.data.get("offloaded")
        )
        delivery = self._ctx.data.get("delivery", {})
        if outcome.error_code != "tool_call_budget_exhausted" and (execution := delivery.get("execution_plan")):
            try:
                safe = json.loads(message["content"])
            except (ValueError, TypeError):
                safe = None
            if (
                not isinstance(safe, dict)
                or safe.get("status") != outcome.status
                or safe.get("result") != outcome.result
            ):
                execution["blocked"] = "result_unavailable"
            else:
                advance_plan(execution, call, outcome, self._state.recorder)
        if delivery.get("criteria"):
            records = delivery.setdefault("review_records", [])
            records.append(
                {
                    "tool": call.name,
                    "call_id": call.id,
                    "turn": self._ctx.turn,
                    "result": str(message["content"])[:800],
                }
            )
            del records[:-12]
        if reviewer_for(self._state.agent.id):
            collect_receipt(self._state, outcome.data["raw"], message["content"])
        snapshot(self._state, self._ctx, message)
        if self._ctx.data.get("safe_snapshot"):
            self._db.commit()
        return message

    async def after_tools(self, ctx: RunContext, outcomes: list[HarnessOutcome]) -> None:
        raw = [outcome.data["raw"] for outcome in outcomes if "raw" in outcome.data]
        if not raw:
            return
        # 按「整批结果」做事：工作区产出的图片要在下一轮请求前回灌给模型。
        await attach_workspace_images(self._db, self._state, raw, iteration=ctx.turn)

    async def on_finish(self, ctx: RunContext, result: Any) -> None:
        if strategy := ctx.data.get("strategy"):
            self._state.recorder.event(
                "task.strategy",
                intent=ctx.data["profile"]["intent"],
                successful=[n for n, passed in strategy.items() if passed],
                failed=[n for n, passed in strategy.items() if not passed],
            )
        work = ctx.data.get("work_check")
        if work and (
            work.failed_checks or work.open_steps or work.corrected or work.blocked or ctx.data.get("planned")
        ):
            self._state.recorder.event(
                "task.assessment",
                pending_steps=work.open_steps,
                failed_checks=len(work.failed_checks),
                repair_attempted=work.corrected,
                blocked_calls=work.blocked,
                remaining_issues=work.outstanding,
            )
        if work and work.deliveries:
            for key, artifact_id in work.deliveries.items():
                item = self._db.get(ToolArtifact, artifact_id, populate_existing=True)
                status = "missing"
                if item and item.run_id == self._state.run_id:
                    status = await asyncio.to_thread(inspect_file, item)
                self._state.recorder.event("artifact.validation", artifact_id=artifact_id, status=status)
                if item and item.run_id == self._state.run_id:
                    outputs = ctx.data.get("delivery", {}).setdefault("verified_outputs", {})
                    filename = item.path.split("/")[-1]
                    if status == "verified":
                        outputs[filename] = item.id
                    elif outputs.get(filename) == item.id:
                        outputs.pop(filename, None)
                if status != "verified":
                    work.failed_deliveries.add(key)
        reason = accept_delivery(ctx.data, work)
        if reason:
            ctx.data["incomplete_reason"] = reason
        delivery_report(ctx, self._state, work)
        if reason in {"artifact_validation", "project_check"}:
            message = "工作区验收未通过，请检查脚本退出状态、输出路径及交付文件是否为空。"
            self._db.commit()
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, message, status_code=422)
        if ctx.data.get("recovered"):
            draft = self._db.get(Message, self._state.run_id)
            if (
                draft
                and draft.role == "assistant"
                and draft.conversation_id == self._state.run.conversation_id
                and draft.content.removesuffix("\n\n> 回复未完成，以上为已生成的内容。") not in result.answer
            ):
                # finish_run replaces the live draft. Keep interrupted prose
                # that the replacement answer did not reproduce.
                self._db.add(
                    Message(
                        conversation_id=draft.conversation_id,
                        role="assistant",
                        content=draft.content,
                        created_at=draft.created_at,
                    )
                )
        budget = reason in {"tokens", "iterations", "tool_calls", "duration"}
        run = self._state.run
        if (
            budget
            and ctx.data.get("safe_snapshot")
            and run.checkpoint
            and not private_turn(run)
            and not run.parent_run_id
        ):
            first, *rest = run.checkpoint
            run.checkpoint = [
                {
                    **first,
                    "_budget_stop": reason,
                    MARK: {**first[MARK], "spent_estimate": self._state.estimated_tokens},
                },
                *rest,
            ]
            run.checkpoint_iteration = result.turns
        else:
            run.checkpoint = None
            run.checkpoint_iteration = None
        failure = None
        answer = result.answer
        if reason:
            failure = "budget_exhausted" if budget else "delivery_incomplete"
            if not ctx.data.get("stop_reason"):
                answer = AppError(failure, "交付验收未通过，请查看运行记录中的未完成项。").message
                # 模型自己给出的「未能确认」结论比通用话术有用，不能被门禁吃掉。
                # 措辞有两种：验收标准逐项汇报里的「待确认」，自检纠正里的「未能确认」。
                if reason == "pending_criteria" and any(
                    marker in result.answer for marker in ("待确认", "未能确认", "无法确认", "不能确认")
                ):
                    answer += "\n" + result.answer
            elif reason == "tokens":
                answer = agent_runtime.budget_exhausted_message(runtime_config.get_setting("max_tokens_per_run"))
        notices: list[str] = []
        plan = ctx.data.get("plan")
        notice_method = getattr(plan, "user_notice", None)
        runtime_notice = notice_method() if callable(notice_method) else ""
        if runtime_notice:
            notices.append(runtime_notice)
        elif (
            failure
            and self._state.capability_notice
            and getattr(plan, "recovery_code", "") != "tool_arguments_invalid"
        ):
            notices.append(self._state.capability_notice)
        if notices:
            quoted = "\n".join(f"> {notice}" for notice in notices)
            answer = f"{answer}\n\n{quoted}" if answer else quoted
        self._ctx.data["messages"] = finish_run(
            self._db,
            self._state,
            answer=answer,
            reasoning="".join(self._state.reasoning_chunks),
            failure=failure,
            iterations=result.turns,
            tool_calls=result.tool_calls + ctx.data.get("prior_calls", 0),
        )
        # 只缓存「本轮无工具调用、回答来自模型」的确定性结果。
        # `_finish` 已经提交；缓存写失败不该影响这次已经成功的运行。
        if (
            not failure
            and not ctx.data.get("steered")
            and not ctx.data.get("delivery", {}).get("auto_review")
            and not (getattr(self._state.run, "chat_controls", None) or {}).get("independent_review")
            and not (getattr(self._state.run, "chat_controls", None) or {}).get("project_mode")
            and not (getattr(self._state.run, "chat_controls", None) or {}).get("temporary")
            and not (getattr(self._state.run, "chat_controls", None) or {}).get("excluded")
            and "remaining_turns" not in ctx.data
            and result.tool_calls == 0
            and self._runtime._cache_eligible(self._db, self._state)
        ):
            try:
                semantic_cache.store(
                    self._db,
                    agent_id=self._state.agent.id,
                    model=self._state.agent.model,
                    config_hash=self._state.config_hash,
                    prompt=self._state.user_content,
                    response=result.answer,
                )
                self._state.recorder.event(
                    "cache.store",
                    model=self._state.agent.model,
                    answer_chars=len(result.answer),
                )
                self._db.commit()
            except Exception:
                logger.exception(
                    "semantic cache store failed",
                    extra={"fields": {"run_id": self._state.run_id}},
                )
                self._db.rollback()


class HarnessRun:
    """一次运行的适配器：`run()` 非流式，`stream()` 出 SSE 帧。

    两条入口跑的是同一个 `agent_loop`；差异只在消费方式与错误的表现形式。
    """

    def __init__(self, runtime: agent_runtime.AgentRuntime, db: Session, state: RunState) -> None:
        self._runtime = runtime
        self._db = db
        self._state = state
        self._ctx = RunContext(
            run_id=state.run_id,
            messages=state.messages,
            tools=state.tool_specs,
            start_turn=state.start_iteration,
        )
        self._hooks = _Hooks(db, runtime, self._ctx, state)

    def _config(self) -> LoopConfig:
        state = self._state
        gateway = self._runtime._build_gateway(
            self._db,
            run_id=state.run_id,
            agent_id=state.agent.id if state.agent else None,
            key_id=principal_key_id_var.get(),
        )
        self._register_screen_analyzer(gateway)
        return LoopConfig(
            model=_ModelPort(
                gateway,
                self._runtime,
                self._ctx,
                state,
                self._db,
                check_output=(settings.guardrail_enabled and guardrails.has_policies(self._db, "output")),
            ),
            tools=_ToolPort(self._db, self._runtime, state),
            hooks=self._hooks,
            max_turns=self._ctx.data.get(
                "remaining_turns", ceiling(state.run, "turns", runtime_config.get_setting("max_tool_iterations"))
            ),
            # 0 / 负数 = 关闭（循环里再兜一次），所以老部署行为零变化。
            max_duration_seconds=self._ctx.data.get(
                "remaining_seconds",
                ceiling(state.run, "seconds", float(runtime_config.get_setting("max_run_seconds"))),
            ),
            max_tool_calls=self._ctx.data.get(
                "remaining_calls",
                ceiling(state.run, "calls", int(runtime_config.get_setting("max_tool_calls_per_run"))),
            ),
            repeated_tool_call_limit=int(runtime_config.get_setting("max_repeated_tool_calls")),
        )

    def _register_screen_analyzer(self, gateway: Gateway) -> None:
        """把屏幕分析器注册进 `services/computer/vision.py`。

        模型网关在 harness 里，工具层拿不到——所以视觉理解用**回调注入**：
        工具层把 PNG 与提示词交给这里注册的分析器，它去调模型。

        能力总开关关着时不注册：没有 `computer.analyze` 这个工具，
        注册一个分析器纯属浪费。
        """
        if not settings.computer_enabled:
            return

        async def analyzer(png: bytes, prompt: str) -> dict[str, Any]:
            return await self._screen_analyzer(gateway, png, prompt)

        computer_vision.register_analyzer(analyzer)

    async def _screen_analyzer(self, gateway: Gateway, png: bytes, prompt: str) -> dict[str, Any]:
        """屏幕视觉理解：把截图交给视觉模型，返回结构化观察。"""
        state = self._state
        if run_id_var.get() != state.run_id:
            # 分析器是**全局一个槽位**：别的运行占着的时候宁可明确失败，
            # 也不能拿错模型去看这张屏幕。
            return {"error": "run_mismatch"}
        delivery = self._ctx.data.get("delivery") or {}
        model = select_model(state, delivery, "vision")
        try:
            require_vision_route(model)
        except AppError as exc:
            return {"error": "vision_unavailable", "raw": exc.message}
        data_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": _SCREEN_VISION_PROMPT},
            {"role": "user", "content": prompt or _SCREEN_VISION_PROMPT, "image_urls": [data_uri]},
        ]
        reply = await gateway.generate(model=model, messages=messages, tools=None)
        return _parse_vision_reply(getattr(reply, "text", "") or "")

    def _cache_hit(self):
        if complex_request(self._state.user_message.content):
            return None
        if (getattr(self._state.run, "chat_controls", None) or {}).get("project_mode"):
            return None
        if private_turn(self._state.run) or (getattr(self._state.run, "chat_controls", None) or {}).get(
            "independent_review"
        ):
            return None
        if "remaining_turns" in self._ctx.data:
            return None
        if not self._runtime._cache_eligible(self._db, self._state):
            return None
        return semantic_cache.lookup(
            self._db,
            agent_id=self._state.agent.id,
            model=self._state.agent.model,
            config_hash=self._state.config_hash,
            prompt=self._state.user_content,
        )

    def _finish_cache(self, hit: Any) -> tuple[Message, Message]:
        self._state.recorder.event(
            "cache.hit",
            entry_id=hit.entry_id,
            score=round(hit.score, 4),
            answer_chars=len(hit.response),
        )
        return finish_run(
            self._db,
            self._state,
            answer=hit.response,
            iterations=0,
            tool_calls=0,
        )

    # ------------------------------------------------------------------
    # 非流式
    # ------------------------------------------------------------------

    async def run(self) -> tuple[Message, Message]:
        job = launching.get()
        chunks = []
        next_save = 0.0
        hit = self._cache_hit()
        if hit is not None:
            return self._finish_cache(hit)
        try:
            async for event in agent_loop(self._ctx, self._config()):
                if isinstance(event, TurnStarted):
                    # Release writes from preparation and the previous tool turn before model I/O.
                    self._db.commit()
                    if job is not None and not job.done():
                        job.set_result(self._state.run_id)
                elif job is not None and isinstance(event, HarnessDelta) and event.text:
                    chunks.append(event.text)
                    if time.monotonic() >= next_save:
                        save_stream_draft(self._db, self._state, "".join(chunks))
                        next_save = time.monotonic() + 0.5
                elif (
                    job is not None
                    and isinstance(event, ToolFinished)
                    and event.call.name in {"spawn_subagent", "spawn_subagents"}
                ):
                    self._state.recorder.event(
                        "team.callback", tool=event.call.name, status=event.outcome.status, turn=self._ctx.turn
                    )
        except ToolApprovalInterrupt as exc:
            self._pause(exc)
            if exc.payload is None:
                raise
            raise exc.payload from exc
        except asyncio.CancelledError:
            fail_run(self._db, self._state, "run_cancelled", "任务已停止")
            raise
        except Exception as exc:
            self._fail(exc, discard_unconfigured_input=True)
            if chunks:
                save_stream_draft(self._db, self._state, "".join(chunks))
            raise
        return self._ctx.data["messages"]

    # ------------------------------------------------------------------
    # 流式
    # ------------------------------------------------------------------

    async def stream(self) -> AsyncIterator[dict[str, Any]]:
        hit = self._cache_hit()
        if hit is not None:
            user_message, assistant_message = self._finish_cache(hit)
            yield {"type": "run.started", "run_id": self._state.run_id, "user_message_id": user_message.id}
            yield {"type": "delta", "text": hit.response}
            yield {
                "type": "completed",
                "run_id": self._state.run_id,
                "user_message": MessageRead.model_validate(user_message).model_dump(mode="json"),
                "assistant_message": MessageRead.model_validate(assistant_message).model_dump(mode="json"),
            }
            return
        chunks: list[str] = []
        next_save = 0.0
        try:
            async for event in agent_loop(self._ctx, self._config()):
                if isinstance(event, TurnStarted):
                    self._db.commit()
                frame = self._frame(event)
                if isinstance(event, RunFinished):
                    chunks.clear()
                if frame and frame["type"] == "delta" and frame["text"]:
                    chunks.append(frame["text"])
                    if time.monotonic() >= next_save:
                        save_stream_draft(self._db, self._state, "".join(chunks))
                        next_save = time.monotonic() + 1
                if frame is not None:
                    yield frame
        except ToolApprovalInterrupt as exc:
            self._pause(exc)
            approval = exc.payload
            assert isinstance(approval, ApprovalRequired)
            yield {
                "type": "run.waiting_approval",
                "run_id": self._state.run_id,
                "approval_id": approval.approval_id,
                "tool": approval.tool_name,
            }
        except asyncio.CancelledError:
            fail_run(self._db, self._state, "run_cancelled", "任务已停止")
            save_stream_draft(self._db, self._state, "".join(chunks))
            raise
        except GeneratorExit:
            # 客户端中途断开：把运行标记出来，避免永远停留在 running。
            fail_run(self._db, self._state, "client_disconnected", "客户端在流式中断开了连接")
            save_stream_draft(self._db, self._state, "".join(chunks))
            raise
        except Exception as exc:
            self._fail(exc)
            save_stream_draft(self._db, self._state, "".join(chunks))
            code = getattr(exc, "code", "internal_error")
            message = getattr(exc, "message", "服务器内部错误")
            yield {
                "type": "error",
                "code": code,
                "message": message,
                "resumable": recoverable(self._state.run),
            }

    def _frame(self, event: Any) -> dict[str, Any] | None:
        state = self._state
        if isinstance(event, RunStarted):
            return {"type": "run.started", "run_id": event.run_id, "user_message_id": state.user_message.id}
        if isinstance(event, TurnStarted):
            return {
                "type": "model.turn_started",
                "turn": event.turn,
                "capabilities": self._ctx.data["capabilities"],
            }
        if isinstance(event, ModelRetry):
            return {"type": "model.retry_wait", "kind": event.kind, "until_ms": event.until_ms}
        if isinstance(event, HarnessDelta):
            return {"type": "delta", "text": event.text}
        if isinstance(event, ReasoningDelta):
            return {"type": "reasoning.delta", "text": event.text}
        if isinstance(event, LimitReached):
            # 运行被硬上限截断：前端据此给一行提示（最终回答里也带了话术）。
            return {
                "type": "run.limit_reached",
                "reason": event.reason,
                "used": event.used,
                "limit": event.limit,
            }
        if isinstance(event, ToolStarted):
            return {"type": "tool.call", "tool": event.call.name, "arguments": event.call.arguments}
        if isinstance(event, ToolFinished):
            outcome = event.outcome
            result = outcome.result
            if (
                event.call.name == "local_directory.move"
                and outcome.status == "succeeded"
                and isinstance(result, dict)
            ):
                result = {**result, "purpose": event.call.arguments.get("purpose")}
            return {
                "type": "tool.result",
                "tool": event.call.name,
                "status": outcome.status,
                "error_code": outcome.error_code,
                "error_message": outcome.error_message,
                # SSE 保持全量：帧不占上下文预算，调试时也能看到原始结果。
                # 旁路只影响「给模型看什么」。
                "result": result,
                # 插件声明的前端渲染器名（空串 = 前端用默认渲染器）。
                "renderer": outcome.data.get("renderer", ""),
            }
        if isinstance(event, RunFinished):
            user_message, assistant_message = self._ctx.data["messages"]
            if state.run.status == "failed":
                return {
                    "type": "error",
                    "code": state.run.error_code,
                    "message": assistant_message.content,
                    "resumable": recoverable(state.run),
                }
            return {
                "type": "completed",
                "run_id": state.run_id,
                "user_message": MessageRead.model_validate(user_message).model_dump(mode="json"),
                "assistant_message": MessageRead.model_validate(assistant_message).model_dump(mode="json"),
            }
        return None

    # ------------------------------------------------------------------
    # 收尾与失败（与旧实现同一套语义）
    # ------------------------------------------------------------------

    def _pause(self, exc: ToolApprovalInterrupt) -> None:
        approval = exc.payload
        assert isinstance(approval, ApprovalRequired)
        pause_for_approval(self._db, self._state, approval)

    def _fail(self, exc: Exception, *, discard_unconfigured_input: bool = False) -> None:
        state = self._state
        if isinstance(exc, AppError):
            logger.warning(
                "agent run failed",
                extra={
                    "fields": {
                        "run_id": state.run_id,
                        "agent_id": state.agent.id,
                        "error_code": exc.code,
                        "error_message": exc.message,
                        "exception_type": type(exc).__name__,
                    }
                },
                exc_info=True,
            )
            # The first turn commits before model I/O to release database locks.
            # Undo the submitted input when the synchronous request cannot start a model.
            discard = (
                discard_unconfigured_input
                and exc.code == ErrorCode.MODEL_NOT_CONFIGURED
                and bool(state.fallback)
                and "app_reply" not in self._ctx.data
            )
            fail_run(self._db, state, exc.code, exc.message, discard_user_message=discard)
            return
        logger.exception("agent run crashed", extra={"fields": {"run_id": state.run_id}})
        fail_run(self._db, state, ErrorCode.INTERNAL_ERROR, type(exc).__name__)
