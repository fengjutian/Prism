"""Crash recovery for completed tool batches on a single host."""

import ctypes
import os
import socket
import time
from copy import deepcopy
from datetime import UTC, datetime
from functools import partial
from importlib import import_module
from uuid import uuid4

from sqlalchemy import func, select, update

from app.core import runtime_config
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.models.entities import Run, ToolInvocation
from app.services.agents.collaboration.team_runtime import launching
from app.services.agents.recovery.run_checkpoint import restore_run
from app.services.agents.runtime.chat_control import WorkCheck
from app.services.agents.runtime.chat_limits import ceiling, controls, private_turn
from app.services.agents.tools.tool_loading import checkpoint_tools
from app.services.execution.run_stream import get_run_hub
from app.services.execution.runs import RESUMABLE_MODEL_ERRORS

_load_agent_harness = partial(import_module, "app.services.agents.runtime.agent_harness")
_load_agent_runtime = partial(import_module, "app.services.agents.runtime.agent_runtime")

MARK = "_safe_model_boundary"


def dead_worker(host, pid):
    if host != socket.gethostname() or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        # OpenProcess 成功 **不代表进程还活着**：被强杀的进程只要还有句柄
        # 没被释放（比如它的父进程先死了），PID 就能继续被打开，而打开的是
        # 一个早就退出的进程。原来的写法因此永远判成「还活着」，
        # 崩溃恢复在 Windows 上等于没有——断点永远没人能接管。
        # 必须再问一次退出码：STILL_ACTIVE(259) 才说明它还在跑。
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if handle:
            try:
                code = ctypes.c_ulong()
                kernel.GetExitCodeProcess(handle, ctypes.byref(code))
                return code.value != 259
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
        # 87 = ERROR_INVALID_PARAMETER：这个 PID 根本不存在。
        return ctypes.get_last_error() == 87
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def _goal_boundary(data):
    plan = data.get("goal_plan")
    if not plan or not plan.get("stages"):
        return None
    saved = deepcopy(plan)
    now = time.monotonic()
    elapsed = max(0, now - (saved.pop("started_at", None) or now))
    return {"plan": saved, "elapsed": elapsed, "saved_at": time.time()}


def _restore_goal(data, boundary):
    if not boundary:
        return
    plan = deepcopy(boundary["plan"])
    plan["started_at"] = time.monotonic() - boundary["elapsed"] - max(0, time.time() - boundary["saved_at"])
    data.update(goal_plan=plan, goal_resumed=True)


def snapshot(state, ctx, tool_message=None):
    team = launching.get() is not None and not state.run.parent_run_id
    principal = principal_var.get()
    unattended = bool(
        controls(state.run).get("unattended")
        and not private_turn(state.run)
        and not team
        and not state.run.parent_run_id
        and principal
        and principal.key_id == state.run.key_id
    )
    if not state.messages or not (
        team
        or unattended
        or get_run_hub().get(state.run_id)
        or ctx.data.get("recovered")
        or (
            not private_turn(state.run)
            and state.run.key_id
            and not state.run.parent_run_id
            and (ctx.data.get("stop_reason") or ctx.data.get("delivery", {}).get("execution_plan"))
        )
    ):
        return
    if any(m.get("image_urls") or not isinstance(m.get("content", ""), str | None) for m in state.messages):
        return
    messages = list(state.messages)
    if tool_message is not None:
        messages.append(tool_message)
        # Close only the checkpoint copy of a partial batch. The live loop
        # continues normally and invalidates this snapshot before dispatch.
        batch = next((m for m in reversed(messages) if m.get("tool_calls")), None)
        if not batch:
            return
        completed = len(messages) - 1 - next(i for i, m in enumerate(messages) if m is batch)
        for call in batch["tool_calls"][completed:]:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": "进程在派发前中断，此调用未执行。请根据已经完成的结果重新规划。",
                }
            )
    elif ctx.turn > 1 and messages[-1].get("role") != "tool":
        return
    work = ctx.data["work_check"]
    marker = {
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "revision": uuid4().hex,
        "open": work.open_steps,
        "checks": list(work.failed_checks),
        "failures": list(work.failures),
        "corrected": work.corrected,
        "blocked": work.blocked,
        "estimated_tokens": state.estimated_tokens,
        "receipts": list(work.receipts),
        "delivery": deepcopy(ctx.data.get("delivery")),
        "goal_boundary": _goal_boundary(ctx.data),
        "failed_deliveries": list(work.failed_deliveries),
        "deliveries": work.deliveries.copy(),
    }
    if unattended:
        marker["resume_as"] = {"method": principal.auth_method, "user_id": principal.user_id or ""}
        state.recorder.event("task.checkpoint", iteration=ctx.turn, after_tool=tool_message is not None)
    first = {**state.messages[0], MARK: marker, "_checkpoint_user_message_id": state.user_message.id}
    checkpoint_tools(first, state)
    state.run.checkpoint = [first, *messages[1:]]
    state.run.checkpoint_iteration = ctx.turn if tool_message is not None else ctx.turn - 1
    state.run.prompt_tokens = state.prompt_tokens if state.tokens_complete else None
    state.run.completion_tokens = state.completion_tokens if state.tokens_complete else None
    ctx.data["safe_snapshot"] = True


def invalidate(db, state, ctx):
    if ctx.data.pop("safe_snapshot", False):
        state.run.checkpoint = None
        state.run.checkpoint_iteration = None
        db.commit()


def recoverable(run):
    if not run or not run.checkpoint or run.checkpoint_iteration is None:
        return False
    if run.checkpoint[0].get("_user_paused"):
        return False
    marker = run.checkpoint[0].get(MARK, {})
    if run.status == "failed":
        if marker and run.error_code == "budget_exhausted" and run.checkpoint[0].get("_budget_stop"):
            return True
        return bool(marker) and run.error_code in RESUMABLE_MODEL_ERRORS
    return run.status == "running" and dead_worker(marker.get("host"), marker.get("pid"))


def remote_boundary(run, host, revision):
    if (
        not run
        or run.status != "running"
        or run.parent_run_id
        or private_turn(run)
        or not controls(run).get("unattended")
    ):
        return False
    if (
        not run.checkpoint
        or run.checkpoint_iteration is None
        or not host
        or host == socket.gethostname()
        or not revision
    ):
        return False
    first = run.checkpoint[0]
    marker = first.get(MARK) or {}
    return bool(
        not first.get("_user_paused")
        and not first.get("_budget_stop")
        and marker.get("resume_as")
        and marker.get("host") == host
        and marker.get("revision") == revision
        and marker.get("pid")
    )


async def recover(db, run, *, isolated_source=None):
    HarnessRun = _load_agent_harness().HarnessRun
    AgentRuntime = _load_agent_runtime().AgentRuntime
    if isolated_source is not None:
        if not remote_boundary(run, *isolated_source):
            raise AppError(ErrorCode.CONFLICT, "无法接管此运行，请核对源主机和断点版本", status_code=409)
    elif not recoverable(run):
        raise AppError(ErrorCode.CONFLICT, "没有可恢复的安全断点", status_code=409)
    iteration = run.checkpoint_iteration
    state = restore_run(db, run)
    state.user_content = state.user_message.content
    stopped = state.messages[0].pop("_budget_stop", None)
    info = state.messages[0].pop(MARK)
    state.estimated_tokens = max(info.get("estimated_tokens", 0), info.get("spent_estimate", 0))
    if AgentRuntime()._budget_exhausted(state):
        raise AppError(ErrorCode.CONFLICT, "运行令牌预算已耗尽，请先提高预算。", status_code=409)
    harness = HarnessRun(AgentRuntime(), db, state)
    work = WorkCheck(
        open_steps=info["open"],
        failed_checks=set(info["checks"]),
        corrected=info["corrected"],
        blocked=info["blocked"],
    )
    work.failures.extend(info["failures"])
    work.receipts.update(info.get("receipts", []))
    # Providers may regenerate call IDs on resume. Only guard the last batch
    # for one turn, so later intentional repetitions remain possible.
    batch = next((m["tool_calls"] for m in reversed(state.messages) if m.get("tool_calls")), [])
    batch_ids = {call["id"] for call in batch}
    harness._ctx.data["resume_signatures"] = {
        digest
        for receipt in work.receipts
        for call_id, _, digest in [receipt.rpartition(":")]
        if call_id in batch_ids
    }
    work.failed_deliveries.update(info.get("failed_deliveries", []))
    work.deliveries.update(info.get("deliveries", {}))
    harness._ctx.data["recovered"] = True
    _restore_goal(harness._ctx.data, info.get("goal_boundary"))
    if info.get("delivery"):
        harness._ctx.data["delivery"] = info["delivery"]
    harness._ctx.data["work_check"] = work
    remaining = ceiling(run, "turns", runtime_config.get_setting("max_tool_iterations")) - iteration
    if remaining <= 0:
        raise AppError(ErrorCode.CONFLICT, "运行轮次已耗尽", status_code=409)
    harness._ctx.data["remaining_turns"] = remaining
    duration = ceiling(run, "seconds", float(runtime_config.get_setting("max_run_seconds")))
    if duration > 0:
        started = run.started_at
        elapsed = (
            datetime.now(UTC) - (started if started.tzinfo else started.replace(tzinfo=UTC))
        ).total_seconds()
        if elapsed >= duration:
            raise AppError(ErrorCode.CONFLICT, "运行时间预算已耗尽", status_code=409)
        harness._ctx.data["remaining_seconds"] = duration - max(0, elapsed)
    limit = ceiling(run, "calls", int(runtime_config.get_setting("max_tool_calls_per_run")))
    used = max(
        run.tool_calls or 0,
        db.scalar(select(func.count()).select_from(ToolInvocation).where(ToolInvocation.run_id == run.id)) or 0,
    )
    harness._ctx.data["prior_calls"] = used
    if limit > 0:
        if used >= limit:
            raise AppError(ErrorCode.CONFLICT, "工具预算已耗尽", status_code=409)
        harness._ctx.data["remaining_calls"] = limit - used
    # Transfer ownership atomically without losing the last safe boundary
    # if the new worker crashes before preparing its first model request.
    checkpoint = list(run.checkpoint)
    # A worker can publish multiple boundaries at the same iteration and PID.
    # Missing revisions match only legacy checkpoints, upgraded on first claim.
    owner = {**info, "pid": os.getpid(), "host": socket.gethostname(), "revision": uuid4().hex}
    checkpoint[0] = {**checkpoint[0], MARK: owner}
    checkpoint[0].pop("_budget_stop", None)
    claim_status = "failed" if (stopped or run.status == "failed") else "running"
    claimed = db.execute(
        update(Run)
        .where(
            Run.id == run.id,
            Run.status == claim_status,
            Run.checkpoint_iteration == iteration,
            Run.checkpoint[0][MARK]["pid"].as_integer() == info["pid"],
            Run.checkpoint[0][MARK]["host"].as_string() == info.get("host"),
            Run.checkpoint[0][MARK]["revision"].as_string() == info.get("revision"),
        )
        .values(checkpoint=checkpoint, status="running", finished_at=None, error_code=None, error_message=None)
        .execution_options(synchronize_session="fetch")
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, "断点已被领取", status_code=409)
    if isolated_source is not None:
        state.recorder.event(
            "run.remote_takeover",
            iteration=iteration,
            source_host=info["host"],
            destination_host=owner["host"],
            source_revision=info["revision"],
        )
    state.recorder.event("run.recovered", iteration=iteration)
    db.commit()
    harness._ctx.data["safe_snapshot"] = True
    await harness.run()
