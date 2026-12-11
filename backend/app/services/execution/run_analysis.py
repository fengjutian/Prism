"""Conversation-scoped analysis of recorded tool invocations."""

import json
from collections import Counter
from itertools import zip_longest

from sqlalchemy import select

from app.models.entities import Run, RunEvent, ToolInvocation


def milliseconds(start, end):
    if start is None or end is None or end < start:
        return None
    return round((end - start).total_seconds() * 1000)


def timeline(db, run):
    calls = db.execute(
        select(
            ToolInvocation.tool_name,
            ToolInvocation.status,
            ToolInvocation.arguments,
            ToolInvocation.started_at,
            ToolInvocation.finished_at,
        )
        .where(ToolInvocation.run_id == run.id)
        .order_by(ToolInvocation.started_at, ToolInvocation.id)
    )
    steps, signatures, reads = [], [], Counter()
    covered = 0
    cursor = run.started_at
    for name, status, arguments, start, end in calls:
        data = arguments if isinstance(arguments, dict) else {}
        signatures.append((name, status, json.dumps(data, sort_keys=True)))
        duration = milliseconds(start, end)
        steps.append(
            {
                "step": len(steps) + 1,
                "tool": name,
                "status": status,
                "duration_ms": duration,
                "started_at": start.isoformat() if start else None,
            }
        )
        if duration is not None and run.finished_at and cursor:
            left, right = max(start, cursor), min(end, run.finished_at)
            covered += milliseconds(left, right) or 0
            cursor = max(cursor, right)
        if name == "local_directory.read" and isinstance(data.get("path"), str):
            reads[(data["path"], 1, None)] += 1
        if name == "local_directory.read_many" and isinstance(data.get("files"), list):
            for item in data["files"]:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                    continue
                first, last = item.get("start_line", 1), item.get("end_line")
                if type(first) is int and (last is None or type(last) is int):
                    reads[(item["path"], first, last)] += 1
    repeats = [
        {"path": path, "start_line": first, "end_line": last, "count": n}
        for (path, first, last), n in reads.most_common()
        if n > 1
    ]
    total = milliseconds(run.started_at, run.finished_at)
    summary = {
        "run_id": run.id,
        "status": run.status,
        "duration_ms": total,
        "tool_calls": len(steps),
        "unattributed_ms": max(0, total - covered) if total is not None else None,
        "repeated_reads": sum(row["count"] - 1 for row in repeats),
    }
    return summary, steps, repeats, signatures


def tool_snapshot(db, run_id):
    payload = (
        db.scalar(
            select(RunEvent.payload)
            .where(RunEvent.run_id == run_id, RunEvent.type == "model.request")
            .order_by(RunEvent.seq.desc())
            .limit(1)
        )
        or {}
    )
    if "deferred_tools" not in payload or "tools" not in payload:
        return {"run_id": run_id, "known": False}
    deferred = set(payload["deferred_tools"])
    return {
        "run_id": run_id,
        "known": True,
        "iteration": payload.get("iteration"),
        "direct": sorted(set(payload["tools"]) - deferred),
        "deferred": sorted(deferred),
    }


def analyze(db, name, args, current_id, agent_id, conversation_id):
    missing = {"found": False, "reason": "当前会话中未找到对应运行"}
    if not agent_id or not conversation_id:
        return missing
    scope = select(Run).where(Run.agent_id == agent_id, Run.conversation_id == conversation_id)

    def lookup(run_id):
        query = scope.where(Run.id == run_id) if run_id else scope.where(Run.id != current_id)
        return db.scalar(query.order_by(Run.started_at.desc(), Run.id.desc()).limit(1))

    if name == "run.timeline":
        run = lookup(args.get("run_id"))
        if run is None:
            return missing
        summary, steps, repeats, _ = timeline(db, run)
        timed = [row for row in steps if row["duration_ms"] is not None]
        return {
            "found": True,
            **summary,
            "steps": steps,
            "repeat_groups": repeats,
            "slowest_call": max(timed, key=lambda row: row["duration_ms"], default=None),
        }

    before, after = lookup(args["before"]), lookup(args["after"])
    if before is None or after is None:
        return missing
    if name == "run.compare_tools":
        first, second = tool_snapshot(db, before.id), tool_snapshot(db, after.id)
        changes = None
        if first["known"] and second["known"]:

            def states(item):
                return {tool: kind for kind in ("direct", "deferred") for tool in item[kind]}

            left, right = states(first), states(second)
            changes = [
                {"tool": tool, "before": left.get(tool, "absent"), "after": right.get(tool, "absent")}
                for tool in sorted(left.keys() | right.keys())
                if left.get(tool) != right.get(tool)
            ]
        return {"found": True, "before": first, "after": second, "changes": changes}
    a, a_steps, _, a_keys = timeline(db, before)
    b, b_steps, _, b_keys = timeline(db, after)
    difference = None
    for i, (left, right) in enumerate(zip_longest(a_keys, b_keys)):
        if left != right:
            difference = {
                "step": i + 1,
                "before": a_steps[i] if left else None,
                "after": b_steps[i] if right else None,
                "arguments_changed": left[2] != right[2] if left and right else None,
            }
            break
    return {
        "found": True,
        "before": a,
        "after": b,
        "first_different_call": difference,
        "duration_delta_ms": b["duration_ms"] - a["duration_ms"]
        if None not in (a["duration_ms"], b["duration_ms"])
        else None,
    }
