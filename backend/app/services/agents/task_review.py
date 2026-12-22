"""Evidence for planning, replanning and delivery. Never replay previous prompts or tool arguments."""

import asyncio
import hashlib
import re
from collections import Counter

from sqlalchemy import select

import app.services.agents.delivery_checks as _delivery_checks_module
from app.models.entities import Run, RunEvent, ToolArtifact
from app.services.artifacts.service import stored_path

INTENTS = (
    (
        "code",
        r"代码|开发|编程|修复|测试|重构|python|debug|coding|programming|developer|engineer|typescript|\b(code|implement|refactor|pytest)\b",
    ),
    ("research", r"调研|查找|搜索|检索|搜集|查询|research|search|browse"),
    ("document", r"文档|文件|表格|报告|幻灯片|写作|excel|pdf|ppt|docx|writer|report"),
    ("action", r"执行|启动|部署|修改|创建|运维|deploy|devops|shell|\b(run|create)\b"),
)


def profile(text):
    kinds = [k for k, p in INTENTS if re.search(p, text, re.I)]
    count = max(1, sum(bool(p.strip()) for p in re.split(r"\n|[;；]|然后|最后|\bthen\b", text, flags=re.I)))
    score = (
        min(3, count - 1)
        + len(kinds)
        + int(len(text) > 500)
        + int(bool(re.search("复杂|架构|多步骤|迁移|全面", text)))
    )
    return {
        "intent": kinds[0] if kinds else "chat",
        "complexity": "complex" if score >= 3 else "standard" if score else "simple",
        "steps": count,
    }


def experience(db, run, kind, names):
    if not run.key_id or not run.agent_id or kind == "chat":
        return {}
    rows = db.execute(
        select(Run.status, RunEvent.payload)
        .join(RunEvent, Run.id == RunEvent.run_id)
        .where(
            Run.agent_id == run.agent_id,
            Run.key_id == run.key_id,
            Run.id != run.id,
            Run.status.in_(["succeeded", "failed"]),
            (RunEvent.type == "task.strategy") | ((Run.status == "failed") & (RunEvent.type == "task.replan")),
        )
        .order_by(Run.started_at.desc())
        .limit(40)
    ).all()
    wins = Counter()
    losses = Counter()
    for status, record in rows:
        if record.get("intent") != kind:
            continue
        for tool in set(record.get("successful", [])).intersection(names):
            if status == "succeeded":
                wins[tool] += 1
        for tool in set(record.get("failed", [record.get("tool")])).intersection(names):
            losses[tool] += 1
    return {
        "preferred": [k for k, n in wins.most_common(5) if n > losses[k]][:3],
        "caution": [k for k, n in losses.most_common(5) if n >= wins[k]][:3],
    }


def observe(ctx, call, outcome, recorder):
    record = _delivery_checks_module.record

    result = outcome.result if isinstance(outcome.result, dict) else {}
    exit_code = result.get("exit_code", result.get("returncode"))
    bad = (
        outcome.status != "succeeded"
        or result.get("ok") is False
        or result.get("matched") is False
        or (isinstance(exit_code, int) and exit_code != 0)
    )
    if call.name == "write_todos":
        return
    record(ctx, call, outcome, bad, recorder)
    if not bad and (exit_code == 0 or result.get("ok") is True or result.get("matched") is True):
        ctx.data["validation_passed"] = True
    track = ctx.data.setdefault("strategy", {})
    track[call.name] = not bad
    if bad:
        ctx.data["replan"] = call.name
        recorder.event(
            "task.replan",
            iteration=ctx.turn,
            intent=ctx.data.get("profile", {}).get("intent"),
            tool=call.name,
            reason=outcome.error_code or "check_failed",
        )
    elif ctx.data.get("replan") == call.name:
        ctx.data.pop("replan", None)
    if isinstance(exit_code, int) or "ok" in result or "matched" in result:
        recorder.event("task.validation", iteration=ctx.turn, tool=call.name, passed=not bad)


def inspect_file(item):
    try:
        path = stored_path(item)
        if not path or not path.is_file():
            return "missing"
        size = path.stat().st_size
        if not size:
            return "empty"
        if size != item.size_bytes:
            return "size_mismatch"
        if size > 64 * 1024 * 1024:
            return "unchecked"
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(131072):
                digest.update(chunk)
        return "verified" if digest.hexdigest() == item.sha256 else "hash_mismatch"
    except OSError:
        return "unreadable"


async def review_turn(db, state, ctx, messages, names):
    data = ctx.data
    hints = []
    if "profile" not in data:
        data["profile"] = profile(state.user_message.content)
        history = experience(db, state.run, data["profile"]["intent"], names)
        state.recorder.event("task.intent", **data["profile"], **history)
        if history.get("preferred"):
            hints.append("以往同类成功任务用过以下可用工具，按实际需要选择：" + ", ".join(history["preferred"]))
        if history.get("caution"):
            hints.append(
                "以往同类任务的以下工具有失败记录，先核对权限与前置条件：" + ", ".join(history["caution"])
            )
    guidance = _delivery_checks_module.guidance

    hints.extend(guidance(state,ctx,names))
    if data.get("replan"):
        hints.append(
            "上一步工具失败。保留已成功步骤，更新剩余计划，先排查原因或改用已授权替代方法，不要重复有副作用的调用。"
        )
    if data.get("strategy"):
        items = db.scalars(
            select(ToolArtifact)
            .where(ToolArtifact.run_id == state.run_id)
            .order_by(ToolArtifact.created_at.desc())
            .limit(21)
        ).all()
        seen = data.setdefault("verified_files", {})
        budget = 128 * 1024 * 1024
        for item in items[:20]:
            if item.id not in seen:
                seen[item.id] = (
                    await asyncio.to_thread(inspect_file, item) if item.size_bytes <= budget else "unchecked"
                )
                budget -= max(0, item.size_bytes)
                state.recorder.event("artifact.validation", artifact_id=item.id, status=seen[item.id])
        if items:
            if len(items) > 20 and not data.get("file_limit"):
                data["file_limit"] = True
                state.recorder.event("artifact.validation", status="partial")
            data["unverified"] = len(items) > 20 or any(seen.get(i.id) != "verified" for i in items)
            hints.append(
                "交付文件存在未验证或完整性异常项。核对工具结果并说明限制，不得宣称全部通过。"
                if data["unverified"]
                else "文件仅通过非空、大小与 SHA-256 校验，请另核对内容。"
            )
    if data["profile"]["complexity"] == "complex":
        hints.append("交付前复查原始目标、遗漏、互相矛盾的结论与缺乏证据的断言。只提供结论、验证依据和剩余风险。")
    if hints and messages and messages[0].get("role") == "system":
        messages = [{**messages[0], "content": messages[0]["content"] + "\n" + "\n".join(hints)}, *messages[1:]]
    return messages


def reflect(text, data):
    if not (data.get("unverified") or data.get("replan")):
        return False
    return bool(
        re.search(r"全部完成|全部通过|所有.{0,20}成功|已全部|all (?:done|passed|complete)", text, re.I)
    ) and not re.search(r"未能|无法|尚未|未通过|失败|待确认|未验证|failed|unverified", text, re.I)
