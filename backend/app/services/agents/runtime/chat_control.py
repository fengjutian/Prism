"""Run-local control state. No tool arguments or unmoderated input go into events."""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from dataclasses import dataclass, field, replace
from hashlib import sha256

from prism_harness.types import ToolCall, ToolOutcome

from app.services.conversations.todos import normalize_todos


@dataclass
class Steering:
    text: str
    accepted: asyncio.Future[bool]
    model: str = ""
    goal: bool = False


# The run hub and its task live in this worker. Never send an instruction to another run.
pending: dict[str, Steering] = {}


async def submit(run_id: str, text: str, task: asyncio.Task, *, model="", goal=False) -> bool:
    if run_id in pending or task.done() or task.cancelling():
        return False
    item = Steering(text, asyncio.get_running_loop().create_future(), model, goal)
    pending[run_id] = item
    try:
        await asyncio.wait((item.accepted, task), timeout=25, return_when=asyncio.FIRST_COMPLETED)
        return item.accepted.done() and item.accepted.result()
    finally:
        if pending.get(run_id) is item:
            pending.pop(run_id, None)


def accept_steering(ctx, state) -> None:
    item = pending.pop(state.run_id, None)
    if item is None:
        return
    note = ("用户更新最终目标，替代原目标，仍遵守已有约束和授权：" if item.goal else "用户补充要求：") + item.text
    if item.model:
        state.agent = replace(state.agent, model=item.model)
        state.run.model = item.model
        state.recorder.event("task.model_changed", iteration=ctx.turn, model=item.model)
    d = ctx.data.get("delivery")
    if d is not None:
        for key in ("criteria", "question", "review", "missing", "gaps", "criteria_failed", "supplemented"):
            d.pop(key, None)
        if item.goal:
            d["goal"] = item.text[:4096]
            d["remaining"] = []
            d["strict"] = True
            d["goal_writes"] = d.get("writes", 0)
            d["test_evidence"] = False
            d["result"] = ""
            d["children"] = []
            for key in ("visual", "root", "failed_command", "stalled"):
                d.pop(key, None)
            work = ctx.data.get("work_check")
            if work:
                work.open_steps = 0
                work.corrected = False
            ctx.data.pop("validation_passed", None)
            state.recorder.event("task.goal_changed", iteration=ctx.turn)
        if re.search(r"不要修改|只读|不要执行|do not (?:edit|modify|run)", item.text, re.I):
            d["restricted"] = True
    ctx.append({"role": "user", "content": note})
    state.user_message.content += "\n\n" + note
    state.user_content += "\n\n" + note
    ctx.data["steered"] = True
    state.recorder.event("run.steered", iteration=ctx.turn, chars=len(item.text))
    item.accepted.set_result(True)


def signature(call: ToolCall) -> str:
    payload = json.dumps([call.name, call.arguments], sort_keys=True, ensure_ascii=False, default=str)
    return sha256(payload.encode()).hexdigest()


@dataclass
class WorkCheck:
    failures: deque[str] = field(default_factory=lambda: deque(maxlen=12))
    open_steps: int = 0
    failed_checks: set[str] = field(default_factory=set)
    corrected: bool = False
    blocked: int = 0
    receipts: set[str] = field(default_factory=set)
    failed_deliveries: set[str] = field(default_factory=set)
    deliveries: dict[str, str] = field(default_factory=dict)

    def blocked_reason(self, call: ToolCall) -> str:
        if self.failures.count(signature(call)) >= 3:
            self.blocked += 1
            return "repeated_failure"
        return ""

    def record(self, call: ToolCall, outcome: ToolOutcome) -> None:
        if outcome.error_code in {"repeated_failure", "user_steering", "capability_exhausted", "already_applied"}:
            return
        data = outcome.result if isinstance(outcome.result, dict) else {}
        failed = outcome.status != "succeeded" or data.get("ok") is False or data.get("matched") is False
        key = signature(call)
        if call.name in {"workspace.managed_run", "workspace.managed_deliver"}:
            if call.name == "workspace.managed_run":
                failed |= data.get("status") != "succeeded" or data.get("exit_code") != 0
                if call.arguments.get("output"):
                    failed |= data.get("output") != call.arguments["output"]
            else:
                artifact = data.get("artifact_id")
                failed |= (
                    not artifact
                    or data.get("download_url") != f"/api/v1/artifacts/{artifact}/download"
                    or not data.get("size")
                )
            if failed:
                self.failed_checks.add(key)
                self.failed_deliveries.add(key)
            else:
                self.failed_checks.discard(key)
                self.failed_deliveries.discard(key)
                if call.name == "workspace.managed_deliver":
                    self.deliveries[key] = data["artifact_id"]
        if (
            not failed
            and call.id
            and call.name
            in {
                "workspace.managed_write",
                "workspace.managed_edit",
                "workspace.managed_deliver",
                "workspace.managed_run",
                "spawn_subagent",
                "spawn_subagents",
                "local_directory.modify",
                "local_directory.edit",
                "local_directory.create",
                "local_directory.move",
                "local_directory.mkdir",
            }
        ):
            self.receipts.add(f"{call.id}:{key}")
        if failed:
            self.failures.append(key)
        else:
            self.failures = deque((s for s in self.failures if s != key), maxlen=12)
        if call.name == "write_todos" and not failed:
            self.open_steps = sum(t["status"] != "completed" for t in normalize_todos(data.get("todos")))
        if call.name in {"workspace.smoke_test", "workspace.compare_layout", "workspace.compare_interaction"}:
            if failed:
                self.failed_checks.add(key)
            elif data.get("ok") is True or data.get("matched") is True:
                self.failed_checks.discard(key)

    @property
    def outstanding(self) -> bool:
        return bool(self.open_steps or self.failed_checks)

    def conflicts(self, text: str) -> bool:
        if not self.outstanding:
            return False
        claim = (
            r"全部完成|全部通过|均已完成|所有[^。\n]{0,40}已完成|"
            r"\ball (?:done|tests passed|tasks (?:are )?complete)|everything is complete"
        )
        return any(
            not re.search(
                r"(?:未|尚未|没有|无法确认|不能确认|not |not yet )$",
                text[max(0, m.start() - 12) : m.start()],
                re.I,
            )
            for m in re.finditer(claim, text, re.I)
        )

    def instruction(self) -> str:
        if not self.outstanding:
            return ""
        return (
            f"运行自检：计划中仍有 {self.open_steps} 项未完成，{len(self.failed_checks)} 项检查未通过。"
            "根据实际结果继续处理或说明阻塞，不得笼统宣称全部完成。不得为了更新状态重复写入。"
        )
