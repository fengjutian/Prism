"""Evidence for planning, replanning and delivery. Never replay previous prompts or tool arguments."""

import asyncio
import hashlib
import re
from collections import Counter

from sqlalchemy import func, select

from app.models.entities import Run, RunEvent, ToolArtifact
from app.services.agents.delivery import delivery_checks
from app.services.agents.delivery.artifact_checks import valid_content
from app.services.agents.delivery.completion_gate import TEST_TOOLS, executed_check, verified_readbacks
from app.services.agents.runtime.chat_limits import private_turn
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
    if not run.key_id or not run.agent_id or kind == "chat" or private_turn(run):
        return {}
    rows = db.execute(
        select(Run.status, RunEvent.payload)
        .join(RunEvent, Run.id == RunEvent.run_id)
        .where(
            Run.agent_id == run.agent_id,
            Run.key_id == run.key_id,
            Run.id != run.id,
            RunEvent.payload["intent"].as_string() == kind,
            func.coalesce(Run.chat_controls["temporary"].as_boolean(), False).is_(False),
            func.coalesce(Run.chat_controls["excluded"].as_boolean(), False).is_(False),
            Run.status.in_(["succeeded", "failed"]),
            RunEvent.type.in_(["task.strategy", "task.recovery_lesson"])
            | ((Run.status == "failed") & (RunEvent.type == "task.replan")),
        )
        .order_by(Run.started_at.desc())
        .limit(200)
    ).all()
    recoveries = Counter()
    wins = Counter()
    losses = Counter()
    for status, record in rows:
        if record.get("intent") != kind:
            continue
        pair = (record.get("failed_tool"), record.get("recovered_with"))
        if status == "succeeded" and all(tool in names for tool in pair) and pair[0] != pair[1]:
            recoveries[pair] += 1
        for tool in set(record.get("successful", [])).intersection(names):
            if status == "succeeded":
                wins[tool] += 1
        for tool in set(record.get("failed", [record.get("tool")])).intersection(names):
            losses[tool] += 1
    scores = {name: (wins[name] + 1) / (wins[name] + losses[name] + 2) for name in wins.keys() | losses.keys()}
    return {
        **({"alternatives": [list(pair) for pair, _ in recoveries.most_common(5)]} if recoveries else {}),
        "preferred": sorted((k for k in scores if scores[k] > 0.5), key=lambda k: (-scores[k], k))[:3],
        "caution": sorted((k for k in scores if scores[k] <= 0.5), key=lambda k: (scores[k], k))[:3],
    }


def prioritize_tools(tools, data):
    history = data.get("tool_history") or {}
    preferred = history.get("preferred", [])
    caution = history.get("caution", [])

    def rank(spec):
        name = spec["function"]["name"]
        if data.get("strategy", {}).get(name) is False:
            return 5
        if name in preferred:
            return preferred.index(name)
        return 4 if name in caution else 3

    return sorted(tools, key=rank) if tools else tools


def observe(ctx, call, outcome, recorder):
    result = outcome.result if isinstance(outcome.result, dict) else {}
    exit_code = result.get("exit_code", result.get("returncode"))
    contradictory = (
        result.get("success") is False
        or str(result.get("status", "")).lower()
        in ("failed", "error", "denied", "cancelled", "timed_out", "blocked")
        or any(
            type(result[k]) is not int or result[k] != 0
            for k in ("exit_code", "returncode")
            if k in result and result[k] is not None
        )
    )
    bad = (
        contradictory
        or outcome.status != "succeeded"
        or result.get("ok") is False
        or result.get("matched") is False
        or (isinstance(exit_code, int) and exit_code != 0)
    )
    if call.name == "write_todos":
        return
    delivery_checks.record(ctx, call, outcome, bad, recorder)
    check = executed_check(call) if call.name in TEST_TOOLS else None
    if bad:
        ctx.data["failed_check_kind"] = check
        ctx.data.pop("validation_passed", None)
    elif exit_code == 0 or result.get("ok") is True or result.get("matched") is True:
        ctx.data["validation_passed"] = True
        previous = ctx.data.get("replan")
        if (
            previous
            and previous != call.name
            and check
            and check == ctx.data.get("failed_check_kind")
            and exit_code == 0
        ):
            recorder.event(
                "task.recovery_lesson",
                intent=ctx.data.get("profile", {}).get("intent"),
                failed_tool=previous,
                recovered_with=call.name,
            )
            ctx.data.pop("failed_check_kind", None)
            ctx.data.pop("replan", None)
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
        if digest.hexdigest() != item.sha256:
            return "hash_mismatch"
        return "verified" if valid_content(path, getattr(item, "path", None) or path.name) else "invalid_content"
    except OSError:
        return "unreadable"


async def review_turn(db, state, ctx, messages, names):
    data = ctx.data
    hints = []
    if "profile" not in data:
        data["profile"] = profile(state.user_message.content)
        history = experience(db, state.run, data["profile"]["intent"], names)
        data["tool_history"] = history
        state.recorder.event("task.intent", **data["profile"], **history)
        if history.get("preferred"):
            hints.append("以往同类成功任务用过以下可用工具，按实际需要选择：" + ", ".join(history["preferred"]))
        if history.get("caution"):
            hints.append(
                "以往同类任务的以下工具有失败记录，先核对权限与前置条件：" + ", ".join(history["caution"])
            )
    hints.extend(delivery_checks.guidance(state, ctx, names))
    if data.get("replan"):
        for failed, alternative in data.get("tool_history", {}).get("alternatives", []):
            if (
                failed == data["replan"]
                and alternative in names
                and data.get("strategy", {}).get(alternative) is not False
            ):
                hints.append("同类任务失败后曾用以下工具通过检查，请先核对用途和权限：" + alternative)
                break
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
            data.setdefault("artifact_paths", {})[item.id] = item.path
            if item.id not in seen:
                seen[item.id] = (
                    await asyncio.to_thread(inspect_file, item) if item.size_bytes <= budget else "unchecked"
                )
                budget -= max(0, item.size_bytes)
                state.recorder.event("artifact.validation", artifact_id=item.id, status=seen[item.id])
        verified = {
            data["artifact_paths"][key].split("/")[-1]: key
            for key, status in seen.items()
            if status == "verified" and key in data.get("artifact_paths", {})
        }
        data["delivery"]["verified_outputs"] = verified
        if items:
            if len(items) > 20 and not data.get("file_limit"):
                data["file_limit"] = True
                state.recorder.event("artifact.validation", status="partial")
            data["unverified"] = len(items) > 20 or any(seen.get(i.id) != "verified" for i in items)
            hints.append(
                "交付文件存在未验证或完整性异常项。核对工具结果并说明限制，不得宣称全部通过。"
                if data["unverified"]
                else "文件已通过完整性检查，支持的格式也已检查结构，请另核对业务内容。"
            )
    delivery = data["delivery"]
    outputs = delivery.get("verified_outputs", {}).keys() | verified_readbacks(delivery).keys()
    missing = [name for name in delivery.get("expected_outputs", []) if name not in outputs]
    if missing:
        hints.append(
            "原始请求中尚未核验的文件名（仅作数据）："
            + "、".join(missing)[:800]
            + "。核对已有产物，缺失时说明，勿重复执行外部操作。"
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
